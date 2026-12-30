"""2026-12-28 會員不下載站主專用的程式；送出前去掉註解與縮排（page_slim.py）。"""
import gzip
import re
import shutil
import subprocess

import pytest

import assets
import page_slim

SRC = open(assets.SRC, encoding="utf-8").read()
MEM = assets.strip_owner_only(SRC)
TOP = re.compile(r"^(?:async\s+)?(?:function\s*\*?\s*|const |let |var |class )([A-Za-z_$][\w$]*)", re.M)
# 會員版仍寫著名字、但只有站主頁會走到的地方：換頁 go()。STI 是新加坡指數的標示文字，不是程式
OWNER_ENTRY = {"STI", "adminTool", "au9Load", "b7Load", "h8Load", "hi9Draw", "p9Load", "renderPortfolioRisk", "rk9Load", "runBacktest", "s8Load"}


def test_member_script_does_not_call_removed_functions():
    gone = set(TOP.findall(SRC)) - set(TOP.findall(MEM))
    assert len(gone) > 200
    body = page_slim.js(max((MEM[b[2]:b[3]] for b in assets._blocks(MEM) if b[0] == "script"), key=len))
    used = {w for w in set(re.findall(r"(?<![\w$.\-'\"])[A-Za-z_$][\w$]*(?![\w$\-])", body)) if w in gone}
    assert used <= OWNER_ENTRY, used - OWNER_ENTRY


def test_owner_marks_are_paired():
    for a, z in (("<!--owner-only:start", "<!--owner-only:end-->"), ("/*owner-only:start", "/*owner-only:end*/")):
        assert SRC.count(a) == SRC.count(z) > 0
    assert "owner-only:" not in MEM and MEM.count("</head>") == 1
    body = lambda h: re.sub(r"<script.*?</script>", "", h[h.find("<body"):], flags=re.S)
    d = lambda h: body(h).count("<div") - body(h).count("</div>")
    assert d(MEM) == d(SRC) == 0                                        # 外框成對：多一層會把後面的頁面包進前一頁而看不到


def test_member_page_weight():
    """會員第一次打開要下載的量（gzip）：之後加東西超過就要先想清楚。"""
    shell, files = assets.split(MEM)
    first = [v[0] for v in files.values() if b"const LV_IX" not in (v[0] if isinstance(v[0], bytes) else v[0].encode())]
    assert len(first) == len(files) - 1      # 即時報價那一檔只有站主開放、會員自己接上行情帳戶才下載，不算第一次打開的量
    n = len(gzip.compress(shell.encode())) + sum(len(gzip.compress(v, 6)) for v in first)
    assert n < 530_000, n


@pytest.mark.parametrize("src,want", [
    ("a=1; // 註解\nb=2;", "a=1;\nb=2;\n"),
    ("a/* x */b", "a b\n"),
    ("return/* 換行\n */x", "return\nx\n"),
    ("u='http://a//b';", "u='http://a//b';\n"),
    ('s="/* 不是註解 */";', 's="/* 不是註解 */";\n'),
    ("r=/[/*]\\/\\/x/g;y=a/b/c; // z", "r=/[/*]\\/\\/x/g;y=a/b/c;\n"),
    ("if(a)/x\\/*/.test(b)", "if(a)/x\\/*/.test(b)\n"),
    ("(a+b)/2/* 半 */", "(a+b)/2\n"),
    ("t=`  // 保留 ${f({a:`/* ${1/* 去掉 */} */`})}\n   行首 `;", "t=`  // 保留 ${f({a:`/* ${1 } */`})}\n   行首 `;\n"),
    ("x.return/2/3", "x.return/2/3\n"),
    ("    a();\n\n\n    b();", "a();\nb();\n"),
])
def test_js_comments_only(src, want):
    assert page_slim.js(src) == want


@pytest.mark.parametrize("bad", ["a='沒有結束\n'", "a=`沒有結束", "/* 沒有結束", "f((1)"])
def test_js_unsure_raises_and_page_falls_back(bad):
    with pytest.raises(page_slim.Unsure):
        page_slim.js(bad)
    assert assets._slim("js", bad) == bad


def test_css_comments_only():
    s = 'a{b:url(data:image/svg+xml;utf8,/*x*/)}/* 說明 */\n  c::after{content:"/* 字 */"}\n'
    assert page_slim.css(s) == 'a{b:url(data:image/svg+xml;utf8,/*x*/)}\nc::after{content:"/* 字 */"}\n'


def test_switch_off_sends_original(monkeypatch):
    monkeypatch.setenv("DASH_SLIM", "0")
    assert assets._slim("js", "a // b") == "a // b"


@pytest.mark.skipif(not shutil.which("node"), reason="需要 node")
@pytest.mark.parametrize("html", [SRC, MEM], ids=["站主", "會員"])
def test_sent_script_parses_and_has_no_notes(html, tmp_path):
    files = assets.split(html)[1]
    js = next(v[0] for k, v in files.items() if k.endswith(".js")).decode()
    f = tmp_path / "x.js"
    f.write_text(js, encoding="utf-8")
    assert subprocess.run(["node", "--check", str(f)], capture_output=True).returncode == 0
    assert "\n//" not in js and "稽核" not in js[:2000]
    assert len(js) < len(html)


def test_member_files_have_no_owner_wording():
    """12/31：會員與沒登入的人拿到的首頁和程式、樣式檔，不含後台入口、設定名稱與維運說明，也不帶站主版檔名。"""
    ms, mf = assets.split(MEM)
    text = {k: (v[0] if isinstance(v[0], str) else v[0].decode()) for k, v in mf.items()}
    text["首頁"] = ms
    bad = re.compile(r"/api/admin/|ADMIN_PASSWORD|OWNER_[A-Z]+|\bRender\b|Telegram|Gemini|Groq|Claude|Codex|GitHub|管理密碼|後台登入|\b[a-z_]+\.py\b|<!--")
    for k, t in text.items():
        assert not bad.search(t), (k, bad.search(t).group(0))
    only_owner = set(assets.split(SRC)[1]) - set(mf)
    assert only_owner and not any(k in t for k in only_owner for t in text.values())


def test_owner_marks_in_scripts_stand_alone():
    """腳本裡的標記要自己一行，否則不會被拿掉。"""
    for ln in re.findall(r"^.*/\*owner-only:(?:start|end)\*/.*$", SRC, re.M):
        assert re.fullmatch(r"/\*owner-only:(?:start|end)\*/", ln), ln[:80]
