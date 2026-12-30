"""各頁每天被打開幾次的總數（站主 12/29 核准）。

只存「日期 → 頁面 → 會員次數、站主次數」：不存帳號、IP、時間點，也不存查了哪一檔股票。
- 前端 POST /api/my/page_use：{"p": {"overview": 2}}，離開或切到背景時一次送出（30-core.js pvHit）
- 站主 GET /api/admin/page_use：最近 30 天
- 先累加在記憶體，每 5 分鐘併進資料庫 meta；程式意外中止時最多少算這幾分鐘
"""
import logging
import threading
from datetime import timedelta

from flask import Blueprint, jsonify

import members
from request_safety import json_body

logger = logging.getLogger(__name__)
bp = Blueprint("page_use", __name__)

META = "page_use"
KEEP_DAYS = 90
PAGES = frozenset("overview watchlist marketoverview rank etf market calendar radar compare news report perf positions risk history "
                  "freshness settings method guide events backtest diag signals instrument learning health audit feedback fbadmin members".split())
_MAX_EACH = 50              # 一次最多算這麼多，避免有人灌數字
_lock = threading.Lock()
_wait: dict = {}            # {日期: {頁: [會員, 站主]}}，還沒寫進資料庫的


def _today() -> str:
    from freshness import now_tpe
    return now_tpe().strftime("%Y-%m-%d")


def _load() -> dict:
    """資料庫裡的紀錄；讀取失敗要丟例外，不可當成沒有紀錄（不然下一次寫入會把舊的蓋掉）。"""
    from state_store import store
    st, v = store.read_meta(META)
    if st == "error":
        raise RuntimeError("page_use 讀取失敗")
    return v if isinstance(v, dict) else {}


def _merge(into: dict, add: dict) -> dict:
    for day, pages in add.items():
        d = into.setdefault(day, {})
        for p, (m, o) in pages.items():
            a = d.get(p) or [0, 0]
            d[p] = [a[0] + m, a[1] + o]
    return into


def add(pages: dict, owner: bool) -> int:
    n = 0
    with _lock:
        d = _wait.setdefault(_today(), {})
        for p, c in pages.items():
            if p in PAGES and type(c) is int and c > 0:
                a = d.setdefault(p, [0, 0])
                c = min(c, _MAX_EACH)
                a[1 if owner else 0] += c
                n += c
    return n


def flush() -> None:
    """併進資料庫；寫不進去就留在記憶體，下次再試。"""
    from freshness import now_tpe
    from state_store import store
    with _lock:
        if not any(_wait.values()):
            return
        cut = (now_tpe() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        if store.set_meta(META, {k: v for k, v in _merge(_load(), _wait).items() if k >= cut}):
            _wait.clear()


@bp.route("/api/my/page_use", methods=["POST"])
@members.login_required
def hit():
    p = json_body().get("p")
    if not isinstance(p, dict) or len(p) > len(PAGES):
        return jsonify({"error": "格式不正確"}), 400
    add(p, members.viewer_is_owner())
    return jsonify({"ok": True})


@bp.route("/api/admin/page_use", methods=["GET"])
def report():
    if not members.viewer_is_owner():
        return members._forbid()
    try:
        with _lock:
            d = _merge(_load(), _wait)
    except RuntimeError:
        return jsonify({"error": "使用次數暫時無法讀取，請稍後再試"}), 503
    days = sorted(d)[-30:]
    return jsonify({"days": [{"date": k, "pages": d[k]} for k in days], "today": _today()})
