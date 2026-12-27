"""2026-12-05 首頁拆檔：templates/dashboard.html 必須等於 templates/dashboard/ 分段檔依序串接的結果。"""
import os
import re
import shutil
import importlib.util
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("build_dashboard", os.path.join(ROOT, "scripts", "build_dashboard.py"))
bd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bd)


def test_dashboard_html_matches_parts():
    assert bd.build() == bd.current(), (
        "templates/dashboard.html 和分段檔不一致。首頁要改 templates/dashboard/ 底下的檔案，"
        "再執行 python scripts/build_dashboard.py 重新產生。")


def test_parts_cover_expected_sections():
    names = bd.part_names()                  # 與建置共用同一套檢查（命名、一般檔案、序號不重複、必要段落）
    assert names[0].startswith("00-") and any(n.startswith("90-") for n in names)
    assert len(names) == len(os.listdir(bd.PARTS_DIR))
    body = [n for n in names if n[:2] == "20"]   # 12/20：20 版面可接續切成 20a～20e，<script> 在最後一段
    assert open(os.path.join(bd.PARTS_DIR, body[-1]), encoding="utf-8").read().rstrip().endswith("<script>")
    tail = open(os.path.join(bd.PARTS_DIR, [n for n in names if n.startswith("90-")][0]), encoding="utf-8").read()
    assert tail.startswith("</script>")             # 90 關閉主程式；之後可再接 91～99
    # 主程式 = 20 版面結尾的 <script> 到 90 結尾的 </script> 之間，恰好是全部 .js 分段
    html = bd.build()
    a = html.index("".join(open(os.path.join(bd.PARTS_DIR, n), encoding="utf-8").read() for n in names
                           if n.endswith(".js")))
    assert html[:a].rstrip().endswith("<script>")
    # 瀏覽器實際拿到的主程式：用 HTML 解析器取出最大的 <script> 內文（註解裡的不算），
    # 逐字等於「20 版面結尾 <script> 之後的換行＋全部 .js 分段」（Codex 12/05 第4、5輪）
    tail20 = open(os.path.join(bd.PARTS_DIR, body[-1]), encoding="utf-8").read()
    lead = tail20[tail20.rindex("<script>") + len("<script>"):]
    assert _main_script_parsed(html) == lead + bd.main_script()


def _main_script_parsed(html):
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.cur, self.scripts = None, []

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.cur = []

        def handle_endtag(self, tag):
            if tag == "script" and self.cur is not None:
                self.scripts.append("".join(self.cur))
                self.cur = None

        def handle_data(self, data):
            if self.cur is not None:
                self.cur.append(data)
    p = P()
    p.feed(html)
    p.close()
    return max(p.scripts, key=len) if p.scripts else ""


def _node():
    node = shutil.which("node")
    if not node:
        if os.getenv("CI"):
            pytest.fail("CI 環境必須有 node 才能做首頁主程式語法檢查")
        pytest.skip("沒有 node")
    return node


def test_each_js_part_parses_alone(tmp_path):
    """每段 .js 都能單獨通過語法檢查＝切點落在最上層敘述之間（之後新增分段也要守這條）。"""
    node = _node()
    for n in bd.part_names():
        if not n.endswith(".js"):
            continue
        p = tmp_path / n
        shutil.copy(os.path.join(bd.PARTS_DIR, n), p)
        r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"{n}: {r.stderr[:500]}"


def test_full_main_script_parses(tmp_path):
    """各段單獨可解析不代表串起來可解析（例如兩段宣告同名 const）；整段主程式也要過 node --check。"""
    node = _node()
    p = tmp_path / "main.js"
    p.write_text(bd.main_script(), encoding="utf-8")
    r = subprocess.run([node, "--check", str(p)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr[:800]


def test_main_script_cannot_close_early():
    """主程式字串裡出現 </script 或 <!-- 會讓瀏覽器提早結束 <script>（node 檢查不出來）。"""
    import re
    js = bd.main_script()
    assert not re.search(r"</script", js, re.I) and "<!--" not in js


def test_check_mode_reports_drift(tmp_path, monkeypatch):
    out = tmp_path / "dashboard.html"
    out.write_text(bd.build() + "x", encoding="utf-8")
    monkeypatch.setattr(bd, "OUT", str(out))
    assert bd.main(["--check"]) == 1
    assert bd.main([]) == 0 and bd.main(["--check"]) == 0


def _parts(tmp_path, monkeypatch, files):
    d = tmp_path / "parts"
    d.mkdir()
    for n, t in files.items():
        (d / n).write_text(t, encoding="utf-8", newline="")
    monkeypatch.setattr(bd, "PARTS_DIR", str(d))
    return d


_OK = {"00-head.html": "<html>\n", "20-body.html": "<script>\n", "30-a.js": "var a=1;\n", "90-tail.html": "</script>\n"}


def test_bom_crlf_empty_rejected(tmp_path, monkeypatch):
    for i, bad in enumerate(("\ufeff<p>x</p>\n", "<p>x</p>\r\n", "", "<p>x</p>")):
        (tmp_path / str(i)).mkdir()
        _parts(tmp_path / str(i), monkeypatch, {**_OK, "10-x.html": bad})
        with pytest.raises(bd.PartsError):
            bd.build()


def test_parts_validator_rejects_bad_layout(tmp_path, monkeypatch):
    cases = [
        {**_OK, "README.md": "x\n"},                         # 不會被串接的檔案
        {**_OK, "30-b.js": "var b=1;\n"},                    # 序號重複
        {k: v for k, v in _OK.items() if k != "20-body.html"},  # 缺版面
        {k: v for k, v in _OK.items() if k != "30-a.js"},     # 缺主程式
        {**_OK, "50-late.js": "var c;\n"},                   # 主程式序號超出 30～49
        {**_OK, "50-extra.html": "const = ;\n"},             # .html 落在 <script> 內、躲過 JS 檢查
        {**_OK, "35-x.html": "<p>\n"},
        {**_OK, "21-x.html": "const = ;\n"},                # 20 版面已開啟 <script>，21～29 也在主程式裡
        {**_OK, "50-extra.html\n": "const = ;\n"},          # 檔名結尾換行不可繞過命名規則（Codex 12/05 第4輪）
    ]
    for i, files in enumerate(cases):
        (tmp_path / str(i)).mkdir()
        _parts(tmp_path / str(i), monkeypatch, files)
        with pytest.raises(bd.PartsError):
            bd.part_names()
    # 結構：主程式前一段要以 <script> 結尾、後一段要以 </script> 開頭；<script> 不可落在沒關閉的註解裡
    for j, files in enumerate(({**_OK, "20-body.html": "<div>\n"}, {**_OK, "90-tail.html": "<p></p>\n</script>\n"},
                               {**_OK, "20-body.html": "<!-- <script>\n", "90-tail.html": "</script> -->\n"},
                               {**_OK, "20-body.html": "<template><script>\n", "90-tail.html": "</script></template>\n"},
                               {**_OK, "20-body.html": "<noscript>\n<script>\n", "90-tail.html": "</script></noscript>\n"},
                               {**_OK, "00-head.html": "<html><script>var x;</script>\n", "20-body.html": "<!--\n<script>\n",
                                "90-tail.html": "</script>-->\n"})):          # 前面已有別的 <script>，主程式那個在註解裡
        (tmp_path / f"s{j}").mkdir()
        _parts(tmp_path / f"s{j}", monkeypatch, files)
        bd.part_names()
        with pytest.raises(bd.PartsError):
            bd.build()
    # <script> 之後多留空白行（含縮排）仍是合法分段（Codex 12/05 第7輪）
    for k, body in enumerate(("<div>\n<script>\n\n", "<div>\n  <script>\n   \n")):
        (tmp_path / f"w{k}").mkdir()
        _parts(tmp_path / f"w{k}", monkeypatch, {**_OK, "20-body.html": body})
        assert _main_script_parsed(bd.build()).strip() == bd.main_script().strip()
    # 90 關閉主程式後可以接 91～99 的 .html 結尾段
    (tmp_path / "tail").mkdir()
    _parts(tmp_path / "tail", monkeypatch, {**_OK, "91-extra.html": "<p>x</p>\n"})
    assert bd.build().endswith("</script>\n<p>x</p>\n")
    assert _main_script_parsed(bd.build()) == "\n" + bd.main_script()
    (tmp_path / "ok").mkdir()
    d = _parts(tmp_path / "ok", monkeypatch, _OK)
    (d / "15-dir.html").mkdir()                              # 資料夾不可冒充分段
    with pytest.raises(bd.PartsError):
        bd.part_names()


def test_cli_unknown_args_and_missing_output(tmp_path, monkeypatch, capsys):
    assert bd.main(["--chek"]) == 2
    monkeypatch.setattr(bd, "OUT", str(tmp_path / "none.html"))
    assert bd.main(["--check"]) == 1 and "不存在" in capsys.readouterr().out


def test_write_uses_unique_temp_and_cleans_up(tmp_path, monkeypatch):
    out = tmp_path / "dashboard.html"
    monkeypatch.setattr(bd, "OUT", str(out))
    made = []
    _real = bd.tempfile.mkstemp
    monkeypatch.setattr(bd.tempfile, "mkstemp", lambda **k: made.append(k) or _real(**k))
    assert bd.main([]) == 0 and bd.main([]) == 0
    assert len(made) == 2 and all(m["dir"] == str(tmp_path) for m in made)   # 每次都取唯一暫存檔、同目錄
    assert bd.main([]) == 0 and out.read_text(encoding="utf-8") == bd.build()
    assert [p.name for p in tmp_path.iterdir()] == ["dashboard.html"]     # 沒有殘留暫存檔

    def _fail(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(bd.os, "replace", _fail)
    with pytest.raises(OSError):
        bd.main([])
    assert [p.name for p in tmp_path.iterdir()] == ["dashboard.html"]


def test_top_level_names_are_unique():
    """同一個最上層名稱寫兩次，後面的會悄悄蓋掉前面的（12/28：設定頁的 stDraw 蓋掉個股走勢圖）。"""
    seen, dup = {}, []
    d = os.path.join(ROOT, "templates", "dashboard")
    for f in sorted(x for x in os.listdir(d) if x.endswith(".js")):
        with open(os.path.join(d, f), encoding="utf-8") as fh:
            s = fh.read()
        for m in re.finditer(r"^(?:async )?function (\w+)|^(?:const|let|var) (\w+)\s*=", s, re.M):
            n = m[1] or m[2]
            if n in seen:
                dup.append(f"{n}：{seen[n]}、{f}")
            seen[n] = f
    assert not dup, dup


def test_owner_pages_show_taipei_time_not_utc():
    """站主頁的時間一律台北時間（投遞帳本與登入紀錄在資料庫存的是 UTC）。"""
    from tests._appsrc import dashboard_part
    misc, mem = dashboard_part("38-misc-fundamentals.js"), dashboard_part("37-members-watchlist.js")
    assert misc.count("toTaipeiStr(r.updated_at)") == 2 and "（UTC）" not in misc
    assert "toTaipeiStr(e.at)" in mem and "new Date(e.at).toLocaleString" not in mem


def test_owner_member_numbers_have_their_style():
    """會員數字與說明分兩行；這組樣式曾被清理工具誤刪。"""
    from tests._appsrc import dashboard_part
    css = dashboard_part("16g-style-owner.html")
    assert ".mem-k b{display:block" in css and ".mem-k.warn b" in css and 'class="mem-k' in dashboard_part("37-members-watchlist.js")
