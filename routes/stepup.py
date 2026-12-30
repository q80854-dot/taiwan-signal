"""重大操作兩步驟驗證的端點（2026-12-27 站主決定 C1）：/api/admin/stepup/*。規則見根目錄 stepup.py。

· 只有站主＋後台登入看得到；寫入一律要 X-TS 標頭、JSON 內容、來源與本站相同。
· 回應含設定金鑰或備援碼的只有綁定那兩步，一律不快取、日誌不記內容（protect._PRIVATE_PREFIXES）。
"""
import sys as _sys
if "app" not in _sys.modules:   # 先匯入本模組會讓 app 載入到一半就回頭讀本模組而失敗，所以直接拒絕
    raise ImportError("routes.* 只能由 app.py 載入：請先 import app")
import app as _core  # noqa: E402
from flask import jsonify, request  # noqa: E402

__all__ = ['api_admin_stepup_status', 'api_admin_stepup_verify', 'api_admin_stepup_enroll_start',
           'api_admin_stepup_enroll_confirm', 'api_admin_stepup_reset', 'op_confirm_page']


def _run(fn, write=True):
    from urllib.parse import urlparse
    su = _core.stepup
    idn = su.identity()
    if not idn:
        return jsonify({"error": "沒有權限"}), 403
    try:
        if write:
            same = urlparse(request.headers.get("Origin") or "").netloc == request.host
            if request.headers.get("X-TS") != "1" or not request.is_json or not same \
                    or request.headers.get("Sec-Fetch-Site") not in (None, "same-origin"):
                return jsonify({"error": "請求來源不正確", "code": "bad_origin"}), 403
            if not su.on() or su.problems():
                return jsonify({"error": "兩步驟驗證還沒在 Render 設定完成", "code": "stepup_setup"}), 409
            su.env_reset(idn[0])
        b = request.get_json(silent=True) if write else None
        return jsonify(fn(su, idn, {k: str(v) for k, v in b.items()} if isinstance(b, dict) else {}))
    except su.Denied as e:
        return jsonify({"error": e.msg, "code": e.code, **({"wait": e.extra["wait"]} if "wait" in e.extra else {})}), e.status
    except Exception as e:
        _core.logger.error(f"stepup {request.path}: {type(e).__name__}")
        return jsonify({"error": "暫時無法處理，請稍後再試", "code": "stepup_unavailable"}), 503


@_core.app.route("/api/admin/stepup/status")
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_stepup_status():
    if not _core.stepup.on():
        return jsonify({"on": False})
    return _run(lambda su, idn, b: su.status(*idn), write=False)


@_core.app.route("/api/admin/stepup/verify", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_stepup_verify():
    """後台密碼＋6 位數（或一組備援碼）→ 這次登入 10 分鐘內的重大操作不用再輸入。"""
    return _run(lambda su, idn, b: {"ok": True, "pass_left": su.verify(*idn, b.get("password", ""), b.get("code", ""), b.get("recovery", ""))})


@_core.app.route("/api/admin/stepup/enroll/start", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_stepup_enroll_start():
    return _run(lambda su, idn, b: su.enroll_start(idn[0], b.get("password", "")))


@_core.app.route("/api/admin/stepup/enroll/confirm", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_stepup_enroll_confirm():
    out = _core.op_confirm.confirmed("綁定手機驗證器", _run(lambda su, idn, b: {"ok": True, "recovery_codes": su.enroll_confirm(idn[0], b.get("code", ""), b.get("eid", ""))}))
    r = _core.app.make_response(out)
    if r.status_code == 200:
        _core.members.mark_login(r)      # 剛用驗證器確認過：這次登入直接算通過第二關，不會在抄備援碼時被登出
    return r


@_core.app.route("/api/admin/stepup/reset", methods=["POST"])
@_core.members.owner_required
@_core.admin_auth.admin_required
def api_admin_stepup_reset():
    """換手機：用一組備援碼作廢舊的驗證器。"""
    return _core.op_confirm.confirmed("用備援碼重設手機驗證器", _run(lambda su, idn, b: su.reset(idn[0], b.get("password", ""), b.get("recovery", "")) or {"ok": True}))


@_core.app.route("/op/<tok>", methods=["GET", "POST"])
def op_confirm_page(tok):
    """重大操作本人確認（op_confirm）：信裡的專用連結，不用登入。GET 只顯示，按下按鈕（POST）才算數。"""
    from flask import render_template
    try:
        oc = _core.op_confirm
        ans = request.form.get("ans") if request.method == "POST" else None
        v = oc.answer(tok, ans == "yes") if ans in ("yes", "no") else oc.view(tok)
        body, code = render_template("op_confirm.html", v=v), 200 if v else 404
    except Exception as e:
        _core.logger.error(f"op_confirm page: {type(e).__name__}")
        body, code = ("暫時無法處理，沒有確認你的回覆有沒有存好。請馬上再試一次；仍然不行，請登入 Render 更換 ADMIN_PASSWORD，"
                      "並到 Google 帳戶登出所有裝置。"), 503
    r = _core.app.make_response((body, code))
    r.headers.update({"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex, nofollow, noarchive",
                      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"})
    return r
