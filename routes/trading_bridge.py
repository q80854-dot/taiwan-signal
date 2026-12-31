"""券商執行端連線的端點（2026-12-31）。規則在 trading_bridge.py。

· /bridge/sync 給站主電腦上的執行端用：只認簽章，沒有會員登入。沒啟用、簽章不對、重複的請求一律同樣的 404。
· /api/trading/live、/api/trading/watch 給站主的交易頁用：站主本人＋已解鎖才有內容。券商報價與帳務只從這裡出去。
"""
import sys as _sys
if "app" not in _sys.modules:   # 先匯入本模組會讓 app 載入到一半就回頭讀本模組而失敗，所以直接拒絕
    raise ImportError("routes.* 只能由 app.py 載入：請先 import app")
import app as _core  # noqa: E402
from flask import jsonify, request  # noqa: E402

__all__ = ['bridge_sync', 'api_trading_live', 'api_trading_watch']


def _no():
    r = _core.app.response_class("Not Found", status=404, mimetype="text/plain")
    r.headers["Cache-Control"] = "no-store"
    return r


@_core.app.route("/bridge/sync", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def bridge_sync():
    import json
    import time
    import request_safety
    import trading_bridge as tb
    src = request_safety.rate_key()
    if not tb.enabled() or tb.throttled(src):
        return _no()
    try:
        ts, nonce, sig = (request.headers.get(k, "") for k in ("X-Bridge-Time", "X-Bridge-Nonce", "X-Bridge-Sign"))
        body = b""
        ok = request.method == "POST" and not request.query_string and tb.fresh(ts, nonce, sig) and 0 < (request.content_length or 0) <= tb.BODY_MAX and tb.ensure()
        if ok:
            body = request.get_data(cache=False)
            ok = tb.accept(ts, nonce, sig, f"POST {tb.PATH}", body)
        if not ok:
            tb.failed(src)
            return _no()
        d = json.loads(body)
        import order_desk
        order_desk._bk()                     # 剛重新啟動也先把「交出前再檢查一次」接上，才處理佇列
        out = json.dumps(tb.sync(d if isinstance(d, dict) else {}, int(ts)), ensure_ascii=False, separators=(",", ":")).encode()
    except Exception as e:
        _core.logger.warning(f"trading bridge: {type(e).__name__}")
        return _no()
    r = _core.app.response_class(out, mimetype="application/json")
    at = str(int(time.time()))
    r.headers.update({"Cache-Control": "no-store", "X-Bridge-Time": at, "X-Bridge-Sign": tb.sign("resp", at, nonce, "200", out)})
    return r


@_core.app.route("/api/trading/live")
def api_trading_live():
    """執行端狀態、帳務快照、訂閱中的報價、還沒有結果的指令。"""
    import routes.trading as rt
    import trading_bridge as tb
    idn = rt._identity()
    if not idn or not tb.enabled():
        return _no()
    if not rt._unlocked(rt._ta(), *idn, touch=False):
        r = jsonify({"error": "請先解鎖", "code": "locked_out"})
        r.status_code = 401
    else:
        tb.keep()
        r = jsonify({"health": tb.health(), "account": tb.account(), "quotes": {k: tb.quote(k) for k in sorted(list(tb._watch))}, "pending": tb.pending()})
    r.headers["Cache-Control"] = "no-store"
    return r


@_core.app.route("/api/trading/watch", methods=["POST"])
def api_trading_watch():
    """{codes: [...]}：要看哪幾檔的券商報價；持股與未結束的委託會自動加上。"""
    import routes.trading as rt
    import trading_bridge as tb

    def run(ta, sub, mtok, asid):
        if not tb.enabled():
            return _no()
        if not rt._unlocked(ta, sub, mtok, asid):
            raise ta.Denied("locked_out", "請先解鎖。", 401)
        b = rt._json()
        codes = b.get("codes") if isinstance(b, dict) else None
        r = jsonify({"ok": True, "codes": tb.watch((codes[:200] if isinstance(codes, list) else []) + tb.held())})
        r.headers["Cache-Control"] = "no-store"
        return r
    r = _core.app.make_response(rt._guarded(run))
    r.headers["Cache-Control"] = "no-store"
    return r
