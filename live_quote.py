"""盤中即時報價的開關（站主 12/30：開放給受邀會員，還沒確認授權的真實行情用開關管理）。

做法：每個人用自己的富果行情帳戶，瀏覽器直接連到富果；金鑰只存在那台裝置，行情不經過本站伺服器，
本站也不記錄誰連了什麼。原因：證交所與櫃買的管理辦法禁止把行情再轉給別人，找不到小規模或免費的例外
（DECISION_LOG OWNER-1230-LIVE-OWN-KEY）；本站自己抓的盤中資料仍照 intraday_access 只給站主。

開關有三段，存在 meta，預設關閉，讀不到也當成關閉：off 關閉｜owner 只有站主｜all 站主與會員。
開著的人，網頁的安全標頭才允許連到富果；關著時和原本完全一樣。
"""
import logging
import os

from flask import Blueprint, jsonify, request

import members
import owner_audit
import stepup
from request_safety import json_body

logger = logging.getLogger(__name__)
bp = Blueprint("live_quote", __name__)
KEY = "live_quote_mode"
MODES = ("off", "owner", "all")
WS = "wss://api.fugle.tw/marketdata/v1.0/stock/streaming"


def mode() -> str:
    try:
        v = members._store().get_meta(KEY, "off")
    except Exception as e:
        logger.warning(f"live_quote.mode: {type(e).__name__}")
        return "off"
    return v if v in MODES else "off"


def url() -> str:
    """測試機可以改連模擬伺服器；正式環境一律連富果。"""
    return WS if members._in_production() else os.environ.get("LIVE_WS_URL", WS)


def url_for(owner: bool, signed_in: bool) -> str:
    """這個人可以用就回連線網址，不能用回空字串。"""
    if not (owner or signed_in):
        return ""
    m = mode()
    return url() if m == "all" or (m == "owner" and owner) else ""


def csp_source() -> str:
    """目前這個網頁請求要多允許的連線來源（沒有就是空字串）。判斷失敗當成不能用。"""
    try:
        m = mode()
        if m == "off" or not (members.viewer_is_owner() if m == "owner" else (members.viewer_is_owner() or members.current_member())):
            return ""
        return "/".join(url().split("/")[:3])
    except Exception as e:
        logger.warning(f"live_quote.csp_source: {type(e).__name__}")
        return ""


@bp.route("/api/admin/live_quote", methods=["POST"])
@owner_audit.kept("live_quote_mode")
@stepup.required("變更盤中即時報價開放對象")
def admin_live_quote():
    if not members.viewer_is_owner():
        return members._forbid()
    if request.headers.get("X-TS") != "1":
        return jsonify({"error": "請求來源不正確"}), 403
    m = json_body().get("mode")
    if m not in MODES:
        return jsonify({"error": "沒有這個選項"}), 400
    if not members._store().set_meta(KEY, m):
        return jsonify({"error": "設定沒有存成功，請再試一次"}), 503
    return jsonify({"ok": True, "mode": m})
