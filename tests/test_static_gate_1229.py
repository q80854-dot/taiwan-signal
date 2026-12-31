"""靜態資安檢查：新增的危險寫法直接讓測試不通過（2026-12-29）。

bandit 只產報告、不擋合併，新的問題會混在舊的筆數裡看不出來。這裡只擋「新增」的：
- 動態組 SQL：能內插的只有「?」佔位符，或下面已經逐一核對過的名稱（程式內寫死的欄位、表名、條件）。
  新的名稱要先確認不含使用者輸入，再把訊息裡的指紋加進 REVIEWED。
- 雜湊 sha1／md5 沒有標明非安全用途、對外連線沒有逾時、關閉憑證檢查、執行外部字串、不安全的反序列化。
"""
import ast
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted(p for d in ("", "crawler", "engine", "routes") for p in (ROOT / d).glob("*.py"))
SQL = re.compile(r"\b(select\s.*\bfrom\b|delete\s+from\b|insert\s+into\b|update\s.*\bset\b)", re.I | re.S)
HTTP = {"get", "post", "put", "delete", "head", "patch", "request"}
# 舊檔只拿來比對內容有沒有變，且該檔不在本次變更範圍
HASH_OK = {"fund_score.py"}

REVIEWED = set("""
0132679ce3a6 04ce51af9f05 070937f045a3 073d0ac8ab59 08b0c420ecd4 0bfc17853baa 0d241c2d4952 14e8eacbd058
1a8e548fb648 246b30292a79 28aa31daf617 318a81ae52a9 3b91e5c2c11d 3c58ee457dec 3e7fe190f400 42c4d68b9eed
3f306d68c4f2 537d634fb4a5 57da83b2863d 59f133f74555 5bf726c97618 5d89fd7dfaec 5fd0a565a5e2 660c8f291e41 6612fef2e60c
6b189ae23170 6b28761017c8 6fdfa43b9988 775692fa9cb3 77e753a42ab8 79622c1da467 7b4f862ae409 8a32b609b77b
8b06fd8ddcf4 91ff2ddc36bb 961c844fa9bf 97b5fb716125 a4a5ed80fe3b ac38bf55f026 aeeb49d55240 afbd1b9628e8
003caa3de56e b1b7c94e5331 828064f3685e 7dcee681204f 3dd3f957b0ff 7ee04bf93af3 d2a3bd498fb7 b4586e4f58b6 b53ed7e6e0c2 b8e7cb57a7ba b9e02e2bfaab ba6c9a0a0218 bb4b2fedcdad c56897e100c5
c5e33d186a47 c8ccad0d56db c9bce685818d cdb45b17efc4 d0dbfd76a43d d9a27e3d3864 ddd87cc451b5 deaa14d61ec8
e082af325696 ea5b11860b48 ea6c1d7add06 ed051e4f4689 f0d9f89eee16 f4a1ef182859 f53683cd2387 f588cb382e8a
f8f6d4b47992 fa8923d3e687 0aca4e820be4
""".split())


def _digest(rel, expr):
    return hashlib.sha256(f"{rel}|{expr}".encode()).hexdigest()[:12]


def _only_marks(node):
    """內插的內容只由字面值「?」「,」「(」這類符號與長度組成。"""
    text = [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    if not text or any(re.search(r"[^?,() ]", t) for t in text):
        return False
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "join"
            and isinstance(node.func.value, ast.Constant) and len(node.args) == 1):
        return False
    a = node.args[0]
    return isinstance(a, ast.BinOp) and isinstance(a.op, ast.Mult) and isinstance(a.left, (ast.Constant, ast.List))


def _parts(node):
    """(字面文字, 內插的運算式)；處理 f 字串、相加、% 與 .format。"""
    if isinstance(node, ast.Constant):
        return (node.value, []) if isinstance(node.value, str) else ("", [node])
    if isinstance(node, ast.JoinedStr):
        lit = "".join(v.value for v in node.values if isinstance(v, ast.Constant))
        return lit, [v.value for v in node.values if isinstance(v, ast.FormattedValue)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _parts(node.left), _parts(node.right)
        return a[0] + b[0], a[1] + b[1]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        lit, ex = _parts(node.left)
        return lit, ex + [node.right]
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        lit, ex = _parts(node.func.value)
        return lit, ex + list(node.args) + [k.value for k in node.keywords]
    return "", [node]


def dynamic_sql(src, rel):
    out, inner = [], set()
    for node in ast.walk(ast.parse(src)):       # 由外往內走：外層算過的內層不重複算
        if id(node) in inner or not isinstance(node, (ast.JoinedStr, ast.BinOp, ast.Call)):
            continue
        lit, ex = _parts(node)
        if not ex or not SQL.search(lit):
            continue
        inner.update(id(n) for n in ast.walk(node))
        out += [(node.lineno, ast.unparse(e), _digest(rel, ast.unparse(e))) for e in ex if not _only_marks(e)]
    return out


def risky_calls(src, rel):
    out = []
    for n in ast.walk(ast.parse(src)):
        if not isinstance(n, ast.Call):
            continue
        name = ast.unparse(n.func)
        kw = {k.arg: k.value for k in n.keywords}
        false = lambda k: isinstance(kw.get(k), ast.Constant) and kw[k].value is False
        true = lambda k: isinstance(kw.get(k), ast.Constant) and kw[k].value is True
        if name in ("hashlib.sha1", "hashlib.md5") and not false("usedforsecurity") and rel not in HASH_OK:
            out.append((n.lineno, f"{name} 要標明 usedforsecurity=False；密碼或簽章改用更強的雜湊"))
        if name in {f"requests.{m}" for m in HTTP} and "timeout" not in kw and None not in kw:
            out.append((n.lineno, "對外連線沒有設逾時"))
        if false("verify"):
            out.append((n.lineno, "關閉了憑證檢查"))
        if true("shell") or name in ("eval", "exec", "os.system", "pickle.loads", "pickle.load", "marshal.loads"):
            out.append((n.lineno, f"{name}：執行外部字串或不安全的反序列化"))
        if name == "yaml.load":
            out.append((n.lineno, "yaml.load 要改用 safe_load"))
    return out


def _rel(p):
    return p.relative_to(ROOT).as_posix()


def test_no_new_dynamic_sql():
    seen, new = set(), []
    for p in FILES:
        for line, expr, d in dynamic_sql(p.read_text(encoding="utf-8"), _rel(p)):
            seen.add(d)
            if d not in REVIEWED or re.search(r"\brequest\b|\bargs\.get\b", expr):
                new.append(f"{_rel(p)}:{line} 內插 {expr[:80]}（指紋 {d}）")
    assert not new, "動態 SQL 有沒核對過的內插：\n" + "\n".join(new)
    assert not REVIEWED - seen, f"清單裡有已經不存在的項目，請移除：{sorted(REVIEWED - seen)}"


def test_no_risky_calls():
    bad = [f"{_rel(p)}:{line} {why}" for p in FILES for line, why in risky_calls(p.read_text(encoding="utf-8"), _rel(p))]
    assert not bad, "\n".join(bad)


def test_gate_really_catches():
    """檢查本身要抓得到，否則全部通過沒有意義。"""
    sql = lambda s: [e for _, e, _ in dynamic_sql(s, "x.py")]
    assert sql('c.execute(f"SELECT a FROM t WHERE b={x}")') == ["x"]
    assert sql('c.execute("DELETE FROM t WHERE b=" + x)') == ["x"]
    assert sql('c.execute("UPDATE t SET a=%s" % x)') == ["x"]
    assert sql('c.execute("SELECT a FROM {}".format(x))') == ["x"]
    assert sql("""c.execute(f"SELECT a FROM t WHERE b IN ({','.join('?' * len(x))})")""") == []
    assert sql("""c.execute(f"SELECT a FROM t WHERE b IN ({','.join(x)})")""") == ["','.join(x)"]
    assert sql('c.execute("SELECT a FROM t WHERE b=?", (x,))') == []
    for s in ("hashlib.sha1(x)", "requests.get(u)", "requests.get(u, timeout=5, verify=False)",
              "subprocess.run(x, shell=True)", "eval(x)", "pickle.loads(x)", "yaml.load(x)"):
        assert len(risky_calls(s, "x.py")) == 1, s
    for s in ("hashlib.sha1(x, usedforsecurity=False)", "requests.get(u, timeout=5)", "hashlib.sha256(x)"):
        assert not risky_calls(s, "x.py"), s
