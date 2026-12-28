"""呼叫專案內的函式時，參數要和函式的定義對得上（12/29）。

正式環境出過的事：排行整理時多傳了一個不存在的參數，每次都失敗，畫面一直沒有資料；測試把那支函式換成
什麼參數都收的替身，所以沒發現。這裡直接讀程式碼比對：只看模組最上層的函式，有裝飾器或用 *、** 傳參數的略過。
"""
import ast
import glob
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FN = (ast.FunctionDef, ast.AsyncFunctionDef)


def _problem(fn, call):
    a = fn.args
    if fn.decorator_list or any(isinstance(x, ast.Starred) for x in call.args) or any(k.arg is None for k in call.keywords):
        return None
    pos = [x.arg for x in a.posonlyargs + a.args]
    names = pos + [x.arg for x in a.kwonlyargs]
    extra = [k.arg for k in call.keywords if k.arg not in names]
    if extra and not a.kwarg:
        return f"沒有參數 {extra}"
    if len(call.args) > len(pos) and not a.vararg:
        return f"給了 {len(call.args)} 個，最多 {len(pos)} 個"
    got = set(pos[:len(call.args)]) | {k.arg for k in call.keywords}
    need = pos[:len(pos) - len(a.defaults)] + [x.arg for x, d in zip(a.kwonlyargs, a.kw_defaults) if d is None]
    miss = [x for x in need if x not in got]
    return f"少了 {miss}" if miss else None


def _scope(node):
    """這一層自己的內容，不進到裡面的函式。"""
    out, todo = [], list(node.body)
    while todo:
        x = todo.pop()
        out.append(x)
        if not isinstance(x, _FN + (ast.Lambda,)):
            todo.extend(ast.iter_child_nodes(x))
    return out


def scan(sources):
    """sources：{模組名: 程式碼}。回傳（檢查了幾個呼叫, 對不上的清單）。"""
    trees = {m: ast.parse(t) for m, t in sources.items()}
    tops = {m: {n.name: n for n in t.body if isinstance(n, _FN)} for m, t in trees.items()}
    count, bad = 0, []

    def visit(mod, node, env):
        nonlocal count
        env, items = dict(env), _scope(node)
        if isinstance(node, _FN):
            a = node.args
            for x in a.posonlyargs + a.args + a.kwonlyargs + [y for y in (a.vararg, a.kwarg) if y]:
                env.pop(x.arg, None)
        for x in items:                                   # 區域裡重新指定的名稱、巢狀函式：不是模組那一支
            if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                env.pop(x.id, None)
            elif isinstance(x, _FN) and not isinstance(node, ast.Module):
                env.pop(x.name, None)
        for x in items:
            if isinstance(x, ast.ImportFrom) and x.module in tops and not x.level:
                for al in x.names:
                    if al.name in tops[x.module]:
                        env[al.asname or al.name] = tops[x.module][al.name]
            elif isinstance(x, ast.Import):
                for al in x.names:
                    if al.name in tops and (al.asname or "." not in al.name):
                        env[al.asname or al.name] = al.name
        for x in items:
            if isinstance(x, _FN):
                visit(mod, x, env)
            if not isinstance(x, ast.Call):
                continue
            f, fn = x.func, None
            if isinstance(f, ast.Name):
                fn = env.get(f.id)
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and isinstance(env.get(f.value.id), str):
                fn = tops[env[f.value.id]].get(f.attr)
            if isinstance(fn, _FN):
                count += 1
                why = _problem(fn, x)
                if why:
                    bad.append(f"{mod}:{x.lineno} {ast.unparse(f)}：{why}")

    for m, t in trees.items():
        visit(m, t, tops[m])
    return count, sorted(bad)


def test_calls_match_definitions():
    src = {}
    for pat in ("*.py", "routes/*.py", "crawler/*.py", "engine/*.py", "scripts/*.py"):
        for p in glob.glob(os.path.join(ROOT, pat)):
            m = os.path.relpath(p, ROOT)[:-3].replace(os.sep, ".")
            with open(p, encoding="utf-8") as f:
                src[m[:-9] if m.endswith(".__init__") else m] = f.read()
    n, bad = scan(src)
    assert n > 5000                      # 掃描真的有在看呼叫，不是空跑
    assert not bad, "\n".join(bad)


def test_scan_catches_wrong_calls():
    lib = "def f(a, b=1, *, c=2):\n    return a\n"
    ok = "import lib\nfrom lib import f\nf(1)\nlib.f(1, 2, c=3)\nf(*[1])\ndef g(f):\n    f(x=1)\ndef h():\n    def f(z): pass\n    f(z=1)\n"
    assert scan({"lib": lib, "use": ok}) == (2 + 1, [])
    for call in ("f(1, d=2)", "lib.f(1, 2, 3)", "f(b=2)"):
        assert len(scan({"lib": lib, "use": f"import lib\nfrom lib import f\ndef k():\n    {call}\n"})[1]) == 1, call
