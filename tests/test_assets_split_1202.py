"""2026-12-02 Codex 實作規劃 P2：首頁拆檔（CSS／主程式抽成帶雜湊、可長期快取的檔案）。"""
import re

import pytest

import assets


def test_split_keeps_order_and_content():
    html = open(assets.SRC, encoding="utf-8").read()
    shell, files = assets.split(html)
    names = list(files)
    css = [n for n in names if n.endswith(".css")][0]
    js = [n for n in names if n.endswith(".js")][0]
    assert f'<link rel="stylesheet" href="/assets/{css}">' in shell and f'<script src="/assets/{js}"></script>' in shell
    assert len(shell) < len(html) * 0.2                                    # 殼至少小 80%
    # 拆出去的內容＝原本的區塊（依序串接），殼裡不再有這些 style
    blocks = assets._blocks(html)
    head_end = html.find("</head>")
    st = [b for b in blocks if b[0] == "style" and b[1] < head_end][1:]
    assert files[css][0].decode() == "\n".join(html[b[2]:b[3]] for b in st)
    assert shell[:shell.find("</head>")].count("<style") == 1                # head 只剩最前面的小樣式
    # 主題初始化腳本、尾端小腳本都保留在殼裡且順序不變；Chart.js 12/27 起用到才載入（含 SRI），不在殼裡
    assert "chart.umd.js" not in shell and "chart.umd.js" in files[js][0].decode() and "e.integrity='sha512-" in files[js][0].decode()
    assert shell.find(f"/assets/{css}") < shell.find("</head>") < shell.find(f"/assets/{js}")
    assert re.fullmatch(r"dash\.[0-9a-f]{12}\.js", js)


def test_split_refuses_unsafe_input():
    s = "<html><head><style>a{}</style></head><body><script>x()</script></body></html>"
    assert assets.split(s) == (s, {})


@pytest.fixture()
def client():
    import app as app_module
    return app_module.app.test_client()


def test_asset_route_headers_and_404(client):
    st = assets._load()
    name = next(iter(st["assets"]))
    r = client.get(f"/assets/{name}")
    assert r.status_code == 200 and "immutable" in r.headers["Cache-Control"]
    assert r.headers["Content-Type"].startswith(("text/css", "text/javascript"))
    r = client.get("/assets/dash.000000000000.js")
    assert r.status_code == 404 and r.headers["Cache-Control"] == "no-store"
    assert client.get("/assets/..%2Fapp.py").status_code == 404


def test_other_version_served_from_db(client):
    """部署交接：舊頁面打到新實例（或反過來）時，從資料庫取另一版的檔案。"""
    from state_store import store
    assets._ensure_db()
    with store._conn() as conn:
        conn.execute("DELETE FROM static_assets WHERE name='dash.aaaaaaaaaaaa.js'")
        conn.execute("INSERT INTO static_assets (name, ctype, body, created_at) VALUES (?,?,?,?)",
                     ("dash.aaaaaaaaaaaa.js", assets.CTYPES["js"], "console.log('old')", 9_999_999_999))
    assets._db_cache.clear()
    r = client.get("/assets/dash.aaaaaaaaaaaa.js")
    assert r.status_code == 200 and r.get_data(as_text=True) == "console.log('old')"


def test_persist_writes_current_version():
    assert assets.persist() >= 0
    from state_store import store
    names = set(assets._load()["assets"])
    with store._conn() as conn:
        got = {dict(r)["name"] for r in conn.execute("SELECT name FROM static_assets").fetchall()}
    assert names <= got


def test_index_shell_switch_and_304(client, monkeypatch):
    monkeypatch.setenv("DASH_SPLIT_SHELL", "0")
    full = client.get("/")
    assert full.status_code == 200 and b"/assets/dash." not in full.data           # 回滾開關：整份內嵌版
    monkeypatch.delenv("DASH_SPLIT_SHELL")
    r = client.get("/")                                                             # P2b：預設送殼
    assert r.status_code == 200 and b"/assets/dash." in r.data and len(r.data) < len(full.data) * 0.2
    # 12/20：首頁依身分不同（站主專屬段落只給站主）→ private，仍每次重新驗證
    assert r.headers["Cache-Control"] == "private, no-cache" and r.headers.get("ETag")
    r2 = client.get("/", headers={"If-None-Match": r.headers["ETag"]})
    assert r2.status_code == 304
