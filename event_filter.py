"""事件濾網（2026-11-04）：把「重大訊息風險」與「近日除權息」接進訊號產生，自動影響訊號。

設計：
- 這兩類事件的名單由既有來源建立（fundamentals.fetch_material_news_risk_map 已過濾風險關鍵字、
  calendar_events.get_ex_dividend 官方預告），本模組只做「每次掃描建一次代號集合、全程重用」的
  TTL 快取，避免 generate_signal_tw 每檔都重抓。
- fail-soft：來源抓取失敗時沿用上一份、否則回空集合——寧可「這次沒擋到」也不要因為抓不到事件
  資料就把所有訊號都擋掉（事件濾網是加分保護，不是唯一風控）。
"""
import logging
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

_TPE = timezone(timedelta(hours=8))
_cache = {}
_TTL = 600          # 10 分鐘：一次全市場掃描期間共用同一份名單


def _today_iso() -> str:
    return datetime.now(_TPE).strftime("%Y-%m-%d")


def _get(key, builder):
    now = time.time()
    c = _cache.get(key)
    if c and now - c[0] < _TTL:
        return c[1]
    try:
        v = builder()
    except Exception as e:
        logger.warning(f"event_filter {key}: {e}")
        v = c[1] if c else set()        # fail-soft：沿用上一份或回空，不因抓取失敗而擋掉所有訊號
        if key.startswith("exdiv_") and not c:
            _EXDIV_STATUS[int(key.split("_")[1])] = "unavailable"
    _cache[key] = (now, v)
    return v


_EXDIV_STATUS = {}


def exdiv_status(within_days: int = 2) -> str:
    """★ 2026-11-29 資料源備援 B3：本次除權息名單的可信度。ok＝兩個市場都即時取得；stale＝部分市場沿用
    前次成功的預告表；unavailable＝至少一個市場完全沒有資料（該市場的除權息未經檢查）。"""
    imminent_exdiv_codes(within_days)
    return _EXDIV_STATUS.get(within_days, "unavailable")


def _window_end(within_days: int, now=None) -> datetime:
    """★ 2026-11-29（使用者核准）：除權息擋單窗改用「交易日」：今天起往後第 within_days 個交易日。
    原本是日曆天，週四、週五掃描看不到下週一（正好是進場日）的除權息；連假前同理。"""
    import freshness
    d = now or datetime.now(_TPE)
    n = 0
    for _ in range(within_days + 20):
        if n >= within_days:
            break
        d = d + timedelta(days=1)
        if freshness.is_trading_day(d):
            n += 1
    return d


def imminent_exdiv_codes(within_days: int = 2) -> set:
    """今天起至往後第 within_days 個交易日（含）除權息的代號集合。"""
    def build():
        import calendar_events
        now = datetime.now(_TPE)
        end = _window_end(within_days, now)
        d = calendar_events.get_ex_dividend(days=(end.date() - now.date()).days + 1) or {}
        _EXDIV_STATUS[within_days] = ("unavailable" if (d.get("unavailable_markets") or d.get("error"))
                                      else "stale" if d.get("stale_markets") else "ok")
        lo = _today_iso()
        hi = end.strftime("%Y-%m-%d")
        return {str(x.get("code")) for x in (d.get("items") or [])
                if x.get("code") and lo <= str(x.get("date") or "") <= hi}
    return _get(f"exdiv_{within_days}", build)


def material_news_codes() -> set:
    """命中重大訊息風險關鍵字的代號集合（僅上市涵蓋）。"""
    def build():
        from fundamentals import fetch_material_news_risk_map
        m = fetch_material_news_risk_map() or {}
        return {str(k) for k, v in m.items() if v}
    return _get("news", build)


def check(code, within_days: int = 2) -> dict:
    """回傳某代號目前的事件風險：{exdiv, news}。"""
    c = str(code)
    return {"exdiv": c in imminent_exdiv_codes(within_days), "news": c in material_news_codes()}
