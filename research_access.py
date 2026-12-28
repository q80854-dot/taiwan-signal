"""研究級資料來源誰看得到（站主 2026-12-26：OWNER-1226-DATA-SCOPE）。

規則（站主原話的整理）：站主收集的資料可以全部拿來分析與訓練，但只供自己使用；會員只看得到公開資料與
有開放授權的資料。抓取監控登錄表（crawler/registry.py 的 LICENCE）把每個來源分成 A（開放授權）、
B（官方公開資料，待改用開放管道）、C（只做站主研究）；本模組擋的是 C 級來源直接顯示出來的內容。

· 排程、掃描、開機預熱（不是網頁請求）照舊使用全部資料——結果只進站主端（訊號、告警、研究）。
· 網頁請求：站主看得到；會員與未登入訪客拿到的是「這一項只供站主研究」的標記，不是空值也不是假值。
· 「誰是站主」和盤中即時資料用同一個判斷（intraday_access：請求一開始就記在 contextvar，
  背景組裝工作沿用同一個值；判斷失敗一律當成看不到），所以依身分分開存的快取不用另外加鍵。
本模組不 import app。
"""
import intraday_access

NOTE = "這項資料的來源條款不開放對外提供，目前只供站主研究使用。"
SHORT = "僅供站主研究"

# 市場總覽 index 裡來自 C 級來源的報價（Yahoo；VIX 備援 Cboe；比特幣優先 CoinGecko、取不到時 Yahoo）。
# 加權指數、櫃買指數是官方資料，不在這裡。
INDEX_KEYS = ("vix", "dxy", "sp500", "nasdaq", "gold", "btc")


def allowed() -> bool:
    """目前的呼叫看不看得到研究級來源的內容。"""
    return intraday_access.allowed()


def restricted_payload(**extra) -> dict:
    """會員與訪客拿到的回應本體：不含任何數值。"""
    return {"ok": False, "research_only": True, "error": NOTE, **extra}


# 官方來源讀不到時，抓取端會改用研究級來源補位；補位的數字只給站主，會員端留空（畫面顯示「—」）
_FALLBACK_SRC = ("yfinance", "yahoo", "finmind", "cboe", "coingecko")


def _from_fallback(d) -> bool:
    return isinstance(d, dict) and str(d.get("source") or "").lower().startswith(_FALLBACK_SRC)


def _blank(d) -> dict:
    """只留非數值的說明欄位，數值與日期一律 None。"""
    return {k: None for k in d if k != "source"} | {"source": "research_only"}


def strip_market(market):
    """市場總覽給會員與訪客的版本：拿掉 index 裡的研究級報價，並列出拿掉了哪幾項（畫面據此顯示說明，不顯示成缺值）。
    回傳新的 dict，不改傳入的物件。"""
    if not isinstance(market, dict):
        return market
    m = dict(market)
    ix = dict(m.get("index") or {})
    gone = [k for k in INDEX_KEYS if k in ix]
    for k in gone:
        ix.pop(k, None)
    ix.pop("vix_unavailable", None)
    back = [k for k in ("twii", "tpex") if _from_fallback(ix.get(k))]
    for k in back:
        ix[k] = _blank(ix[k])
    for k in ("margin", "foreign"):
        if _from_fallback(m.get(k)):
            m[k] = _blank(m[k])
            back.append(k)
    m["index"] = ix
    # 12/28 找錯 B3：單日情緒分數的組成含美國 VIX（研究級，會員看不到），分數本身也不給會員
    if "sentiment_score" in m or "sentiment_zh" in m:
        for k in ("sentiment_score", "sentiment_zh", "sentiment_missing"):
            m.pop(k, None)
        m["sentiment_hidden"] = True
    m["research_only"] = list(INDEX_KEYS) + back
    m["research_only_note"] = NOTE
    return m
