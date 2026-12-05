"""測試用：讀「app.py 的程式原始碼」。

2026-12-05 起排程工作本體拆到 scheduled_jobs.py。原本直接讀 app.py 做字串比對的測試改用這裡，
一次讀兩個檔：正向斷言（某段程式存在）找得到搬走的程式，反向斷言（某字串不可出現）也不會因為
程式搬到別的檔案而失效。之後 app.py 再拆出新模組時，把檔名加進 _FILES 即可。
"""
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FILES = ("app.py", "scheduled_jobs.py")
# 2026-12-05 第 3 階段：路由搬到 routes/。搬移時唯一的改寫是在 app 全域名稱前加上 `_core.`，
# 讀取時拿掉這個前綴，字串比對就與拆分前的 app.py 原文一致（例如 `@app.route(...)`、`@_shared_cache(`）。
_ROUTE_FILES = ("routes/admin.py", "routes/learning.py", "routes/backtest.py", "routes/diagnostics.py")


def app_source() -> str:
    out = []
    for n in _FILES:
        with open(os.path.join(_ROOT, n), encoding="utf-8") as f:
            out.append(f.read())
    for n in _ROUTE_FILES:
        with open(os.path.join(_ROOT, n), encoding="utf-8") as f:
            out.append(f.read().replace("_core.", ""))
    return "\n".join(out)
