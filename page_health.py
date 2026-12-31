"""畫面出錯與實際載入秒數（1/1）：只收站主自己的裝置，用來發現手機上才會出現的問題。

只存「日期 → 裝置大小 → 載入秒數」與「日期 → 錯誤種類、發生位置、頁名 → 次數」；不存錯誤訊息原文、網址、股票代號、IP。
- 前端 POST /api/admin/page_health：切到背景時一次送出（40r-page-health.js）
- 站主 GET 同一路徑：最近 14 天
- 先放在記憶體，每 5 分鐘併進資料庫 meta；寫不進去就留著下次再試
"""
import logging
import re
import threading
from datetime import timedelta

from flask import Blueprint, jsonify, request

import members
import page_use
from request_safety import json_body

logger = logging.getLogger(__name__)
bp = Blueprint("page_health", __name__)

META = "page_health"
KEEP_DAYS, SHOW_DAYS = 60, 14
DEVICES = ("phone", "tablet", "desktop")
_MAX_LOADS, _MAX_ERRS, _MAX_N = 100, 40, 999          # 每天每種裝置幾次、每天幾種錯誤、每種最多算幾次
_NAME = re.compile(r"[A-Za-z]{1,40}")
_AT = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,60}:[0-9]{1,7}:[0-9]{1,7}")
_lock = threading.Lock()
_wait: dict = {}


def _load() -> dict:
    """讀取失敗要丟例外，不可當成沒有紀錄（不然下一次寫入會蓋掉舊的）。"""
    from state_store import store
    st, v = store.read_meta(META)
    if st == "error":
        raise RuntimeError("page_health 讀取失敗")
    return v if isinstance(v, dict) else {}


def _merge(into: dict, more: dict) -> dict:
    for day, x in more.items():
        d = into.setdefault(day, {"load": {}, "err": {}})
        for dev, rows in x["load"].items():
            d["load"][dev] = (d["load"].get(dev, []) + rows)[-_MAX_LOADS:]
        for k, n in x["err"].items():
            if k in d["err"] or len(d["err"]) < _MAX_ERRS:
                d["err"][k] = min(_MAX_N, d["err"].get(k, 0) + n)
    return into


def _ms(v):
    return v if type(v) is int and 0 < v < 120_000 else None


def add(p: dict) -> bool:
    """收一次回報；格式不對的欄位直接丟掉。有收下任何一項回 True。"""
    x = {"load": {}, "err": {}}
    a, b, dev = _ms(p.get("ttfb")), _ms(p.get("lcp")), p.get("dev")
    if a and b and a <= b and dev in DEVICES:
        x["load"][dev] = [[a, b]]
    errs = p.get("errs")
    for e in errs[:20] if isinstance(errs, list) else []:
        if (isinstance(e, dict) and isinstance(e.get("name"), str) and _NAME.fullmatch(e["name"]) and isinstance(e.get("at"), str) and _AT.fullmatch(e["at"])
                and e.get("page") in page_use.PAGES):
            k = f"{e['name']}|{e['at']}|{e['page']}"
            x["err"][k] = min(20, x["err"].get(k, 0) + 1)
    if not (x["load"] or x["err"]):
        return False
    with _lock:
        _merge(_wait, {page_use._today(): x})
    return True


def flush() -> None:
    from freshness import now_tpe
    from state_store import store
    with _lock:
        if not _wait:
            return
        cut = (now_tpe() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
        if store.set_meta(META, {k: v for k, v in _merge(_load(), _wait).items() if k >= cut}):
            _wait.clear()


def _pct(xs: list, q: float) -> int:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))]


def view() -> dict:
    """最近 14 天：各裝置的載入次數、一半與四分之三的次數在幾毫秒內看到主要內容，以及錯誤清單（最近的在前）。"""
    from freshness import now_tpe
    cut = (now_tpe() - timedelta(days=SHOW_DAYS - 1)).strftime("%Y-%m-%d")
    with _lock:
        d = {k: v for k, v in _merge(_load(), _wait).items() if k >= cut}
    loads, errs = [], {}
    for dev in DEVICES:
        rows = [r for k in sorted(d) for r in d[k]["load"].get(dev, [])]
        if rows:
            lcp = [r[1] for r in rows]
            loads.append({"dev": dev, "n": len(rows), "p50": _pct(lcp, .5), "p75": _pct(lcp, .75), "ttfb": _pct([r[0] for r in rows], .5)})
    for day in sorted(d):
        for k, n in d[day]["err"].items():
            e = errs.setdefault(k, {"n": 0, "day": day})
            e["n"], e["day"] = e["n"] + n, day
    out = [dict(zip(("name", "at", "page"), k.split("|")), **e) for k, e in errs.items()]
    return {"loads": loads, "errs": sorted(out, key=lambda e: (e["day"], e["n"]), reverse=True)[:20], "since": min(d) if d else None, "days": SHOW_DAYS}


@bp.route("/api/admin/page_health", methods=["GET", "POST"])
@members.owner_required
def page_health():
    if request.method == "POST":
        if request.headers.get("X-TS") != "1":              # 跨站的網頁帶不了這個標頭
            return jsonify({"error": "請求來源不正確"}), 403
        p = json_body()
        if not isinstance(p, dict):
            return jsonify({"error": "格式不正確"}), 400
        add(p)
        return jsonify({"ok": True})
    try:
        return jsonify(view())
    except RuntimeError:
        return jsonify({"error": "畫面紀錄暫時無法讀取，請稍後再試"}), 503
