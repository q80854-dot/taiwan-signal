"""2026-12-28 載入速度：個股、市場、日曆的程式第一次用到才載入（assets.lazy_parts、30-core.js 的 lzDo）。"""
import gzip
import json
import re

import pytest

import assets
import page_slim

SRC = open(assets.SRC, encoding="utf-8").read()
HTML = {"站主": SRC, "會員": assets.strip_owner_only(SRC)}
TOP = re.compile(r"^(?:async\s+)?(?:function\s*\*?\s*|const |let |var |class )([A-Za-z_$][\w$]*)", re.M)
# 別頁寫著名字、但已確認那一刻檔案一定在（或先用 typeof 確認過）：
#   f7MapDraw（切換深淺色時重畫）先判斷 typeof；v5Draw／v5Chart／v5Keep／klvRpStop 只由個股頁上的按鈕走到，或先判斷 typeof；其餘同理
KNOWN = {"stk": {"v5Keep", "v5Draw", "v5Chart", "klvRpStop", "cpDraw", "v5DrClear", "_lay"}, "mkt": {"f7SvDraw", "M6_SRC", "f7Hash", "f7MapDraw"}, "cal": set(), "lv": set()}


def main_js(html):
    return max((html[b[2]:b[3]] for b in assets._blocks(html) if b[0] == "script"), key=len)


def names(js):
    """最上層宣告的名稱（一行宣告多個的也算）。"""
    out = set(TOP.findall(js))
    for line in re.findall(r"^(?:const|let|var) (.*)$", js, re.M):
        flat = re.sub(r"\{[^{}]*\}|\[[^\[\]]*\]|\([^()]*\)|'[^']*'|\"[^\"]*\"", "", line)
        out |= set(re.findall(r",([A-Za-z_$][\w$]*)=(?!=)", flat))
    return {n for n in out if len(n) > 2}


@pytest.mark.parametrize("who", HTML)
def test_nothing_reaches_into_a_file_that_may_not_be_loaded(who):
    js = main_js(HTML[who])
    core, parts = assets.lazy_parts(js)
    assert set(parts) == {"stk", "mkt", "cal", "lv"}
    entry = {k: set(n.split()) for k, n in assets._ENTRY_RX.findall(core)}
    page = re.sub(r"<script.*?</script>|<style.*?</style>", "", HTML[who], flags=re.S)
    slim = {"core": re.sub(r"^function \w+\(\)\{return lzStub.*$", "", page_slim.js(core), flags=re.M) + page, **{k: page_slim.js(v) for k, v in parts.items()}}
    for k, v in parts.items():
        mine = {n for n in names(v) if re.search(r"^(?:async )?(?:function\*?|const|let|var)\b", v, re.M)}
        for other, body in slim.items():
            if other == k:
                continue
            used = {w for w in re.findall(r"(?<![\w$.\-'\"#])[A-Za-z_$][\w$]*(?=\()", body) if w in mine and not re.search(r"(?:function|const|let|var) " + re.escape(w) + r"\b", body)}
            assert used <= entry[k] | KNOWN[k], (who, other, "用到", k, used - entry[k] - KNOWN[k])


def test_entries_exist_and_are_plain_functions():
    core, parts = assets.lazy_parts(main_js(SRC))
    n = 0
    for k, ns in assets._ENTRY_RX.findall(core):
        for f in ns.split():
            assert re.search(r"^(?:async )?function " + f + r"\(", parts[k], re.M), f
            assert core.count(f'function {f}(){{return lzStub("{k}","{f}",arguments);}}') == 1
            n += 1
    assert n >= 14
    assert "b7Load" not in "".join(assets.lazy_parts(main_js(HTML["會員"]))[1].values())      # 站主專用的不進會員版，也不補接頭
    assert 'lzStub("mkt","b7Load"' not in assets.lazy_parts(main_js(HTML["會員"]))[0]


@pytest.mark.parametrize("who", HTML)
def test_map_points_to_files_of_the_same_version(who):
    shell, files = assets.split(HTML[who])
    js = files[re.search(r'<script src="/assets/(dash\.[0-9a-f]{12}\.js)">', shell)[1]][0].decode()
    m = json.loads(re.search(r"const LZ_SRC=(\{.*?\});", js)[1])
    assert set(m) == {"stk", "mkt", "cal", "lv"} and all(u[8:] in files and re.fullmatch(r"/assets/dash\.[0-9a-f]{12}\.js", u) for u in m.values())
    assert len(files) == 6 and "lazy:" not in js


def test_first_visit_weight():
    """會員第一次打開要下載的量（gzip）：上限 350 KB，超過就要先想清楚。"""
    shell, files = assets.split(HTML["會員"])
    first = [files[n][0] for n in re.findall(r"/assets/(dash\.[0-9a-f]{12}\.(?:js|css))", shell)]
    n = len(gzip.compress(shell.encode())) + sum(len(gzip.compress(b, 6)) for b in first)
    assert len(first) == 2 and n < 350_000, n


def test_switch_off_or_broken_marks_load_everything_at_once(monkeypatch):
    js = main_js(SRC)
    assert assets.lazy_parts(js.replace("/*lazy:end*/", "", 1))[1] == {}
    assert assets.lazy_parts(js.replace("/*lazy:start cal*/", "", 1))[1] == {}
    monkeypatch.setenv("DASH_LAZY", "0")
    assert assets.lazy_parts(js) == (js, {})
    shell, files = assets.split(SRC)
    assert len(files) == 2 and any(b"const LZ_SRC={};" in v[0] for v in files.values())
