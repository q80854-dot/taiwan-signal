"""盤中即時資料（證交所 MIS 快照與其衍生值）誰看得到（2026-12-22 站主核准：取得授權前只給站主）。

依據：證交所 FAQ「基本市況報導提供之交易資訊免費提供各界瀏覽；加值後提供他人使用，應取得同意並簽書面契約」，
以及網站使用條款第 6、8 點（見 docs/ai-governance/DECISION_LOG.md OWNER-1222-MIS-OWNER-ONLY）。

規則：
· 排程、掃描、開機暖機（不是網頁請求）照舊使用即時資料——它們本來就只給站主（訊號、告警）。
· 網頁請求：站主看得到；會員與未登入訪客看不到，改顯示官方盤後資料（照實標資料日期）並附證交所基本市況報導連結。
· 替網頁請求在背景組裝回應的工作（req_budget.web_job）會帶著呼叫當下的 contextvars，所以在請求一開始就把
  「這個請求看不看得到」記在 contextvar（bind_request），背景工作沿用同一個值，不在背景執行緒重新判斷身分。
· 判斷失敗一律當成看不到（寧可少給）。
本模組不 import app。
"""
import contextvars

MIS_PAGE = "https://mis.twse.com.tw/stock/index.jsp"
NOTE = "盤中即時行情目前僅站主可見；請至證交所「基本市況報導」網站查看。"

_LIVE = contextvars.ContextVar("intraday_live_ok", default=None)


def _viewer_is_owner() -> bool:
    try:
        import members
        return bool(members.viewer_is_owner())
    except Exception:
        return False


def bind_request():
    """before_request：記下這個請求看不看得到盤中即時資料（回傳 token 供 reset）。"""
    return _LIVE.set(_viewer_is_owner())


def reset(token):
    try:
        _LIVE.reset(token)
    except Exception:
        _LIVE.set(None)


def allowed() -> bool:
    """目前的呼叫看不看得到盤中即時資料。"""
    try:
        import req_budget
        if not req_budget.in_request():
            return True              # 排程、掃描：照舊（先判斷這個，執行緒上殘留的綁定值不影響排程）
    except Exception:
        return False
    v = _LIVE.get()
    if v is not None:
        return bool(v)
    return _viewer_is_owner()        # 網頁請求但沒綁定（不應發生）：當下判斷，失敗當成看不到


def role_tag() -> str:
    """快取鍵用：看得到＝"o"，看不到＝"m"（內容依看的人不同的快取必須分開存）。"""
    return "o" if allowed() else "m"


def restricted_payload(**extra) -> dict:
    """會員與訪客拿到的回應本體：不含任何即時數值。"""
    return {"ok": False, "restricted": True, "error": NOTE, "link": MIS_PAGE, **extra}
