"""會員個人事件與通知的路由（2026-12-27），掛在 members.bp 上。身分只取 request.member（登入工作階段），不收前端傳來的帳號。"""
import logging
import threading
import time

from flask import Response, jsonify, request

import my_feed
import webpush
from members import bp, json_body, login_required

logger = logging.getLogger(__name__)


def _private(payload, code: int = 200):
    r = jsonify(payload)
    r.status_code = code
    r.headers["Cache-Control"] = "no-store"
    return r


def _fail(where: str, e: Exception, msg: str):
    logger.warning(f"{where}: {type(e).__name__}")              # 不記內容與代號
    return _private({"error": msg, "load_failed": True}, 503)


@bp.route("/api/my/feed", methods=["GET"])
@login_required
def my_feed_get():
    """登入者自己的事件清單；通知頁、通知面板、鈴鐺未讀數都用這一份。"""
    days = request.args.get("days", "30")
    if not (days.isascii() and days.isdigit() and 1 <= int(days) <= my_feed.LOOK_AHEAD):
        return _private({"error": f"天數要在 1 到 {my_feed.LOOK_AHEAD} 之間"}, 400)
    try:
        return _private(my_feed.feed(request.member, int(days)))
    except Exception as e:
        return _fail("my_feed_get", e, "與你相關的事件暫時無法讀取")


@bp.route("/api/my/feed/read", methods=["POST"])
@login_required
def my_feed_read():
    """標為已讀，回傳更新後的清單。沒給 ids＝目前的全部標；有給就必須是清單，不在自己清單上的編號忽略。"""
    j = json_body()
    ids = j.get("ids")
    if "ids" in j and not (isinstance(ids, list) and len(ids) <= 500):
        return _private({"error": "格式不正確"}, 400)
    if not _rate("read", request.member["sub"], 120, 600):
        return _private({"error": "操作太頻繁，請稍後再試"}, 429)
    try:
        my_feed.mark_read(request.member, ids)
        return _private(my_feed.feed(request.member))
    except Exception as e:
        return _fail("my_feed_read", e, "沒有標成已讀，請稍後再試")


@bp.route("/api/my/notify", methods=["GET"])
@login_required
def my_notify_get():
    """自己的通知偏好。"""
    try:
        p = my_feed.prefs_of(request.member["sub"])
        return _private({"prefs": {k: v for k, v in p.items() if k != "on"}, "kinds": my_feed.kind_list(p), "move_choices": my_feed.MOVE_CHOICES, "day_cap": my_feed.DAY_CAP})
    except Exception as e:
        return _fail("my_notify_get", e, "通知設定暫時無法讀取")


@bp.route("/api/my/notify", methods=["PUT"])
@login_required
def my_notify_put():
    """只改有送來的項目；不認得的鍵忽略。"""
    j = json_body()
    if not j or not _rate("prefs", request.member["sub"], 60, 600):
        return _private({"error": "沒有要變更的內容" if not j else "變更太頻繁，請稍後再試"}, 400 if not j else 429)
    try:
        p = my_feed.save_prefs(request.member["sub"], j)
        return _private({"ok": True, "prefs": {k: v for k, v in p.items() if k != "on"}, "kinds": my_feed.kind_list(p)})
    except Exception as e:
        return _fail("my_notify_put", e, "沒有存成功，請稍後再試")


# ───────── 手機與瀏覽器通知 ─────────
_hits: dict = {}
_hits_lock = threading.Lock()


def _rate(what: str, sub: str, limit: int, window: int) -> bool:
    """每個帳號的頻率上限（全站每 IP 上限之外再一層）。"""
    now = time.time()
    with _hits_lock:
        if len(_hits) > 5000:
            for k in [k for k, v in _hits.items() if now - v[-1] > 3600]:
                _hits.pop(k)
        q = [t for t in _hits.get((what, sub), []) if now - t < window]
        ok = len(q) < limit
        _hits[(what, sub)] = q + [now] if ok else (q or [now])
        return ok


@bp.route("/api/my/push", methods=["GET"])
@login_required
def my_push_get():
    """站主還沒設定金鑰時 enabled=False，畫面整塊不顯示。"""
    if not webpush.enabled():
        return _private({"enabled": False})
    try:
        return _private({"enabled": True, "public_key": webpush.key()["pub"], "max": webpush.MAX_DEVICES, "devices": webpush.devices(request.member["sub"], request)})
    except Exception as e:
        return _fail("my_push_get", e, "已開啟通知的裝置暫時無法讀取")


@bp.route("/api/my/push", methods=["POST"])
@login_required
def my_push_post():
    if not webpush.enabled():
        return _private({"error": "手機通知還沒有開放"}, 503)
    if not _rate("push", request.member["sub"], 10, 600):
        return _private({"error": "操作太頻繁，請稍後再試"}, 429)
    j = json_body()
    keys = j.get("keys") if isinstance(j.get("keys"), dict) else {}
    vals = [j.get("endpoint"), keys.get("p256dh"), keys.get("auth")]
    if not all(isinstance(v, str) and 0 < len(v) <= 1024 for v in vals):
        return _private({"error": "瀏覽器給的訂閱資料不完整"}, 400)
    try:
        webpush.subscribe(request.member["sub"], request, *vals)
        return _private({"ok": True, "devices": webpush.devices(request.member["sub"], request)})
    except ValueError as e:
        return _private({"error": str(e)}, 400)
    except Exception as e:
        return _fail("my_push_post", e, "沒有開啟成功，請稍後再試")


@bp.route("/api/my/push", methods=["DELETE"])
@login_required
def my_push_delete():
    try:
        n = webpush.remove(request.member["sub"], str(json_body().get("id") or "")[:40])
        return _private({"ok": True, "removed": n, "devices": webpush.devices(request.member["sub"], request)})
    except Exception as e:
        return _fail("my_push_delete", e, "沒有移除成功，請稍後再試")


@bp.route("/api/my/push/test", methods=["POST"])
@login_required
def my_push_test():
    if not webpush.enabled():
        return _private({"error": "手機通知還沒有開放"}, 503)
    if not _rate("push_test", request.member["sub"], 3, 600):
        return _private({"error": "10 分鐘內最多測試 3 次"}, 429)
    try:
        r = webpush.send_test(request.member["sub"], request)
    except Exception as e:
        return _fail("my_push_test", e, "測試沒有送出，請稍後再試")
    msg = {"none": "這台裝置還沒有開啟通知", "gone": "這台裝置的訂閱已失效，請重新開啟", "error": "推播服務沒有收下，請稍後再試"}.get(r)
    return _private({"ok": True} if not msg else {"error": msg}, 200 if not msg else 409 if r != "error" else 502)


@bp.route("/sw.js", methods=["GET"])
def service_worker():
    """推播用的背景程式：內容固定、不含任何人的資料。站主沒設定金鑰時不存在（已開啟過的裝置會因此自動移除它）。"""
    if not webpush.enabled():
        return Response("", status=404, headers={"Cache-Control": "no-store"})
    return Response(webpush.SW_JS, mimetype="text/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})
