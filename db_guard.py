"""網頁請求使用資料庫的時間上限（2026-12-27 穩定度）。

實測（本機臨時 Postgres，資料庫接受連線但不回應）：網頁執行緒一路陪等，12 條執行緒約 10 秒內占滿，
連 /healthz 都排不到。原因是資料庫端的等待只有「開連線 10 秒」「等連線空位 15 秒」，送出查詢之後沒有上限。

本模組只管「網頁請求」（req_budget.in_request()）；排程、掃描、開機建表一律照原本的規則，不受影響：
- web_limits()：這次請求的查詢上限。由資料庫端取消（SET LOCAL statement_timeout），另有本機看門狗處理
  「資料庫完全沒有回應、連取消都做不到」的情況：到期就切斷那條連線，等待中的執行緒立刻收到連線錯誤。
- 斷路（gate）：剛確認連不上或沒有回應時，接下來幾秒的網頁請求直接失敗（端點回 503、前端自動再試），
  每隔 WEB_BREAK_S 秒只放一個請求去試；成功就立刻恢復。
- 站主的維運／學習／回測頁有較長的合法查詢，上限另外放寬；背景組裝（web_job）不占網頁執行緒，也放寬。
- 租約與推播去重（state_store._critical）不套用：那些路徑「出錯就放行」，多出來的逾時反而有風險。
"""
import logging
import os
import socket
import threading
import time

logger = logging.getLogger(__name__)


def _env(name, default, lo, hi):
    try:
        return max(lo, min(hi, float(os.environ.get(name, default))))
    except Exception:
        return default


WEB_CONNECT_S = int(_env("PG_WEB_CONNECT_S", 3, 2, 10))      # 開新連線（libpq 最小 2 秒）
WEB_OPEN_WAIT_S = _env("PG_WEB_OPEN_WAIT_S", 3, 0.5, 15)     # 連線數滿了時等空位
WEB_STMT_S = _env("PG_WEB_STMT_S", 5, 1, 60)                 # 一般網頁請求，單一查詢
WEB_STMT_OWNER_S = _env("PG_WEB_STMT_OWNER_S", 60, 5, 110)   # 站主維運、學習、回測、備份頁
WEB_STMT_BG_S = _env("PG_WEB_STMT_BG_S", 20, 5, 110)         # 替網頁在背景組裝（不占網頁執行緒）
WEB_PING_S = _env("PG_WEB_PING_S", 2, 0.5, 10)               # 取用閒置連線時的存活檢查
WEB_GRACE_S = 1.0                                            # 看門狗比資料庫端的上限晚這麼久，讓資料庫先自己取消
WEB_BREAK_S = _env("PG_WEB_BREAK_S", 3, 0.5, 30)
_LONG_PREFIXES = ("/api/admin/", "/api/learning", "/api/diagnostics", "/api/backtest", "/api/health", "/api/backfill",
                  "/api/report/", "/api/trading/")


def web_limits():
    """這條執行緒目前是網頁請求就回單一查詢上限（秒），否則回 None（排程、掃描、開機：不設限）。"""
    try:
        import req_budget
        if not req_budget.in_request():
            return None
        from flask import has_request_context, request
        base = WEB_STMT_S
        if req_budget._WEB.get():          # 替網頁在背景組裝（web_job）：不占網頁執行緒，上限放寬；它也帶著請求情境，要先判斷
            base = WEB_STMT_BG_S
        elif not has_request_context():
            return WEB_STMT_BG_S
        if has_request_context() and request.path.startswith(_LONG_PREFIXES):
            return max(base, WEB_STMT_OWNER_S)
        return base
    except Exception:
        return None


# 開機重試的起點（整個程序共用一個）。state_store 匯入失敗後，別處的 try/except 會再匯入一次、從頭執行；
# 起點若記在 state_store 裡就會重新起算，實測總時間變成好幾個 70 秒。
_boot = {"t0": None}


def boot_started() -> float:
    if _boot["t0"] is None:
        _boot["t0"] = time.monotonic()
    return _boot["t0"]


# ── 斷路：只影響網頁請求 ──
_lock = threading.Lock()
_state = {"until": 0.0, "since": 0.0, "opened": 0, "refused": 0, "cut": 0}


def refuse_now() -> bool:
    """網頁請求要用資料庫前問一次。True＝剛確認資料庫沒有回應，這次直接失敗。
    到期後第一個來問的請求放行去試，同時把期限往後延，其他請求繼續直接失敗，直到有人成功（ok()）。"""
    now = time.monotonic()
    with _lock:
        if not _state["until"]:
            return False
        if now < _state["until"]:
            _state["refused"] += 1
            return True
        _state["until"] = now + WEB_BREAK_S
        return False


def failed(why: str) -> None:
    """網頁請求確認「連不上」或「沒有回應」時呼叫。單一查詢太久被資料庫取消、連線數滿都不算。"""
    now = time.monotonic()
    with _lock:
        first = not _state["until"]
        if first:
            _state["since"] = now
            _state["opened"] += 1
        _state["until"] = now + WEB_BREAK_S
    if first:
        logger.error(f"資料庫沒有回應（{why}）：網頁請求先回「稍後再試」，每 {WEB_BREAK_S:.0f} 秒試一次；排程照原本的方式重試")


def ok() -> None:
    if not _state["until"]:
        return
    with _lock:
        if not _state["until"]:
            return
        secs = time.monotonic() - _state["since"]
        _state["until"] = 0.0
    logger.warning(f"資料庫恢復回應（網頁中斷約 {secs:.0f} 秒）")


def status() -> dict:
    with _lock:
        return {"open": bool(_state["until"]), **{k: _state[k] for k in ("opened", "refused", "cut")}}


# ── 同一個請求裡已經有查詢逾時或連不上：後面的查詢不再逐一等滿 ──
def mark_slow() -> None:
    try:
        from flask import g, has_request_context
        if has_request_context():
            g._db_slow = True
    except Exception:
        pass


def mark_down() -> None:
    """這個請求用不到資料庫（連不上、斷線、沒有回應）：端點若因此回 500，改成 503＋Retry-After（app._db_down_503）。"""
    try:
        from flask import g, has_request_context
        if has_request_context():
            g._db_down = True
    except Exception:
        pass


def is_down_error(e) -> bool:
    """這個例外是不是「資料庫用不了」（連不上、斷線、查詢逾時），不含 SQL 寫錯之類的程式錯誤。"""
    try:
        import psycopg2
        if isinstance(e, (psycopg2.OperationalError, psycopg2.InterfaceError)):
            return True
    except Exception:
        pass
    import sqlite3
    return isinstance(e, sqlite3.OperationalError) and any(
        k in str(e) for k in ("locked", "unable to open", "disk I/O"))


def request_gave_up() -> bool:
    try:
        from flask import g, has_request_context
        return bool(has_request_context() and (getattr(g, "_db_slow", False) or getattr(g, "_db_down", False)))
    except Exception:
        return False


# ── 看門狗 ──
class _Watch:
    __slots__ = ("conn", "due", "fired")

    def __init__(self, conn, due):
        self.conn, self.due, self.fired = conn, due, False


_wcv = threading.Condition()
_watches: set = set()
_wthread = None
_wake = 0.0            # 看門狗下次自己會醒的時間；新的期限比它早才需要叫醒（平常每次查詢不必多一次切換）


def _cut(conn) -> bool:
    """切斷這條連線的網路端（不碰 libpq 物件）：正在等回應的執行緒會立刻收到連線中斷。
    用 dup 的描述符 shutdown，不會關掉 libpq 自己那一個。"""
    try:
        s = socket.socket(fileno=os.dup(conn.fileno()))
    except Exception:
        return False
    try:
        s.shutdown(socket.SHUT_RDWR)
        return True
    except OSError:
        return False
    finally:
        s.close()


def _loop():
    global _wthread, _wake
    with _wcv:
        while True:
            now = time.monotonic()
            for w in [w for w in _watches if w.due <= now]:
                _watches.discard(w)
                w.fired = True
                _cut(w.conn)            # 在鎖內做：watch() 結束前一定先拿到鎖，連線不會在這時被還回去給別人用
                _state["cut"] += 1
            if not _watches:
                _wake = now + 30
                if not _wcv.wait(30) and not _watches:
                    _wthread = None     # 閒置就結束，下次需要再開
                    return
                continue
            _wake = min(w.due for w in _watches)
            _wcv.wait(max(0.01, _wake - time.monotonic()))


class watch:
    """with watch(conn, 秒數) as w：區塊內超過時間就切斷 conn；w.fired 表示有沒有切。秒數 None＝不看。"""

    def __init__(self, conn, secs):
        self._w = _Watch(conn, time.monotonic() + secs) if secs else None

    @property
    def fired(self):
        return bool(self._w and self._w.fired)

    def __enter__(self):
        global _wthread
        if self._w:
            with _wcv:
                _watches.add(self._w)
                if _wthread is None or not _wthread.is_alive():
                    _wthread = threading.Thread(target=_loop, daemon=True, name="db-watch")
                    _wthread.start()
                elif self._w.due < _wake:
                    _wcv.notify()
        return self

    def __exit__(self, *a):
        if self._w:
            with _wcv:
                _watches.discard(self._w)
        return False


def _after_fork():
    global _wcv, _wthread, _lock
    _wcv, _lock = threading.Condition(), threading.Lock()
    _watches.clear()
    _wthread = None
    _boot["t0"] = None             # 新的 worker 有自己的開機期限


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)


def quiet(conn) -> bool:
    """不送任何查詢，只看這條閒置連線的網路端有沒有動靜：沒有＝對方沒有關閉它。
    看不出來（例如沒有 fileno）一律回 False，由呼叫端做完整檢查。"""
    try:
        import select
        p = select.poll()
        p.register(conn.fileno(), select.POLLIN | select.POLLPRI | select.POLLHUP | select.POLLERR)
        return not p.poll(0)
    except Exception:
        return False
