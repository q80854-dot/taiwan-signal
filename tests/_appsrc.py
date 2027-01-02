"""測試用：讀「app.py 的程式原始碼」。

2026-12-05 起排程工作本體拆到 scheduled_jobs.py。原本直接讀 app.py 做字串比對的測試改用這裡，
一次讀兩個檔：正向斷言（某段程式存在）找得到搬走的程式，反向斷言（某字串不可出現）也不會因為
程式搬到別的檔案而失效。之後 app.py 再拆出新模組時，把檔名加進 _FILES 即可。
"""
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_FILES = ("app.py", "scheduled_jobs.py", "market_rankings.py")      # 2027-01-02 排行計算也搬出去了
# 2026-12-05 第 3 階段：路由搬到 routes/。搬移時唯一的改寫是在 app 全域名稱前加上 `_core.`，
# 讀取時拿掉這個前綴，字串比對就與拆分前的 app.py 原文一致（例如 `@app.route(...)`、`@_shared_cache(`）。
_ROUTE_FILES = ("routes/admin.py", "routes/learning.py", "routes/backtest.py", "routes/diagnostics.py",
                "routes/market.py", "routes/research.py", "routes/public.py", "routes/trading.py", "routes/trading_bridge.py", "routes/stepup.py")   # 12/20 再拆三個


def app_source() -> str:
    out = []
    for n in _FILES:
        with open(os.path.join(_ROOT, n), encoding="utf-8") as f:
            out.append(f.read())
    for n in _ROUTE_FILES:
        with open(os.path.join(_ROOT, n), encoding="utf-8") as f:
            out.append(f.read().replace("_core.", ""))
    return "\n".join(out)


def dashboard_part(name: str) -> str:
    """讀前端分段檔，連同 12/20 起接續切出的同號字母段（例如 35-research-v5.js 會連同 35a-、35b- 一起讀），
    字串比對不會因為程式被切到下一段而失效。"""
    import re
    d = os.path.join(_ROOT, "templates", "dashboard")
    num = name.split("-", 1)[0]
    ext = os.path.splitext(name)[1]
    out = []
    for n in sorted(os.listdir(d)):
        if n.endswith(ext) and re.fullmatch(re.escape(num) + "[a-z]?", n.split("-", 1)[0]):
            with open(os.path.join(d, n), encoding="utf-8") as f:
                out.append(f.read())
    return "".join(out)
