"""全球市場重大波動公告（2026-12-03 使用者要求）。

使用者：「全球市場裡面如果有什麼重大的…暴跌…在全球市場或者是全球的金融相關或者是台股的，這種就可以做一個
站主以及會員都可以收得到的系統公告」「相關加密貨幣，像剛剛暴跌10%這種」「美股有什麼緊急狀況」。

做法：
- 跟著首頁全球看板的預熱排程（每 10 分鐘）檢查一次；看板已抓的標的直接用快取，看板沒有的（台股加權、比特幣、以太幣）
  另外各抓一次（每 10 分鐘 3 個請求）。
- 漲跌幅是「最新一根日線相對前一日收盤」，與看板顯示的數字同一個來源（Yahoo Finance）；資料日期太舊、漲跌幅超出
  合理範圍（疑似資料錯誤）一律不發，不猜。
- 2026-12-27 OWNER-1227-MEMBER-VIEW（B6）：全球標的（Yahoo Finance）只通知站主——站內通知用 OWNER_KIND，另送站主 Telegram。
  會員只收到加權指數的公告，而且用證交所官方收盤價算（member_twii_notice），不用 Yahoo 的盤中數字。
- 達「公告」門檻：寫站主通知並送站主 Telegram。
  達「緊急」門檻：同上，等級改為 error，Telegram 送不出去時改寄 Email 給站主（telegram_bot.send_alert 既有備援）。
- 同一標的、同一資料日期、同一方向只發一次；先達公告後又擴大到緊急，會再發一次緊急。
- 內容只有公開市場數字，不含任何站主持倉、訊號或系統狀態。
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# key, 名稱, Yahoo 代號, 價格合理範圍, 公告門檻(%), 緊急門檻(%), 合理漲跌上限(%)
RULES = [
    ("twii",   "台股加權指數",   "^TWII",    (5000, 80000),   3.0, 5.0, 11.0),
    ("sp500",  "美股標普500",    "^GSPC",    (1000, 30000),   3.0, 5.0, 25.0),
    ("nasdaq", "美股那斯達克",   "^IXIC",    (2000, 100000),  3.0, 5.0, 25.0),
    ("dow",    "美股道瓊工業",   "^DJI",     (10000, 200000), 3.0, 5.0, 25.0),
    ("sox",    "費城半導體指數", "^SOX",     (500, 100000),   5.0, 8.0, 30.0),
    ("n225",   "日經225",        "^N225",    (10000, 100000), 4.0, 7.0, 25.0),
    ("kospi",  "韓國KOSPI",      "^KS11",    (1000, 10000),   4.0, 7.0, 25.0),
    ("hsi",    "香港恒生指數",   "^HSI",     (5000, 80000),   4.0, 7.0, 25.0),
    ("sse",    "上證指數",       "000001.SS", (1000, 10000),  4.0, 7.0, 15.0),
    ("dax",    "德國DAX",        "^GDAXI",   (5000, 60000),   4.0, 7.0, 25.0),
    ("ftse",   "英國富時100",    "^FTSE",    (3000, 20000),   4.0, 7.0, 25.0),
    ("btc",    "比特幣",         "BTC-USD",  (1000, 1000000), 10.0, 15.0, 60.0),
    ("eth",    "以太幣",         "ETH-USD",  (50, 100000),    10.0, 15.0, 60.0),
    ("wti",    "WTI 原油",       "CL=F",     (5, 300),        8.0, 12.0, 60.0),
    ("gold",   "黃金",           "GC=F",     (1000, 10000),   5.0, 8.0, 25.0),
    ("usdtwd", "美元兌台幣",     "TWD=X",    (20, 45),        2.0, 3.0, 10.0),
]
# VIX 看「水準」不看漲跌幅：恐慌指數 35 以上公告、45 以上緊急
VIX_RULE = ("vix", "VIX 恐慌指數", "^VIX", (3, 200), 35.0, 45.0)
MAX_AGE_DAYS = 2          # 資料日期距今超過 2 天（例如長假、來源停更）不發
META_PREFIX = "mkt_alert:"
OWNER_KIND = "global"     # 站主專用的通知類別（會員只看得到 kind='market'，見 state_store.PUBLIC_EVENT_SQL）


def _today_tpe():
    """資料日期與「今天」一律用臺北時間比（UTC 在臺北 00:00–08:00 會差一天）。"""
    return datetime.now(timezone(timedelta(hours=8))).date()


def _fresh(asof) -> bool:
    try:
        d = datetime.strptime(str(asof)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return False
    return 0 <= (_today_tpe() - d).days <= MAX_AGE_DAYS


def _board_index(board: Optional[Dict]) -> Dict[str, Dict]:
    out = {}
    for grp, items in (board or {}).items():
        if isinstance(items, list):
            for it in items:
                if isinstance(it, dict) and it.get("key"):
                    out[it["key"]] = it
    return out


def _quote(key: str, sym: str, rng: tuple, board_idx: Dict[str, Dict]) -> Optional[Dict]:
    it = board_idx.get(key)
    if it and it.get("ok") and it.get("price") is not None:
        return {"price": it.get("price"), "chg": it.get("chg"), "asof": it.get("asof")}
    try:
        from data_fetcher import _fetch_yf_board
        r = _fetch_yf_board(sym, rng)
    except Exception as e:
        logger.warning(f"market_alerts {key}: {type(e).__name__}")
        return None
    if not r or r.get("price") is None:
        return None
    return {"price": r.get("price"), "chg": r.get("chg"), "asof": r.get("asof")}


def evaluate(quotes: Dict[str, Dict]) -> List[Dict]:
    """純判斷（方便測試）：quotes={key: {price, chg, asof}} → 應發的公告清單（未去重）。"""
    out = []
    for key, name, sym, rng, notice, urgent, sane in RULES:
        q = quotes.get(key) or {}
        chg, asof = q.get("chg"), q.get("asof")
        if not isinstance(chg, (int, float)) or isinstance(chg, bool) or chg != chg or not _fresh(asof):
            continue
        if abs(chg) > sane:
            logger.warning(f"market_alerts {key}: 漲跌 {chg:.2f}% 超出合理範圍，疑似資料錯誤，不發")
            continue
        if abs(chg) < notice:
            continue
        level = 2 if abs(chg) >= urgent else 1
        word = "上漲" if chg > 0 else "下跌"
        out.append({"key": key, "level": level, "dir": "up" if chg > 0 else "down", "asof": str(asof)[:10],
                    "title": f"{'🚨' if level == 2 else '⚠️'} {name}較前一日收盤{word} {abs(chg):.1f}%",
                    "body": f"最新 {q.get('price'):,.2f}，資料日期 {str(asof)[:10]}（Yahoo Finance）。"
                            f"全球市場重大波動通知，僅供參考，非投資建議。"})
    key, name, sym, rng, notice, urgent = VIX_RULE
    q = quotes.get(key) or {}
    px = q.get("price")
    if isinstance(px, (int, float)) and not isinstance(px, bool) and _fresh(q.get("asof")) and px >= notice and px <= rng[1]:
        level = 2 if px >= urgent else 1
        out.append({"key": key, "level": level, "dir": "level", "asof": str(q.get("asof"))[:10],
                    "title": f"{'🚨' if level == 2 else '⚠️'} {name}升至 {px:.1f}",
                    "body": f"資料日期 {str(q.get('asof'))[:10]}（Yahoo Finance）。VIX 在 {notice:.0f} 以上代表美股市場恐慌明顯升高。"
                            f"全球市場重大波動通知，僅供參考，非投資建議。"})
    return out


def member_twii_notice(series: List, today=None) -> Optional[Dict]:
    """用證交所官方日線（由舊到新的 (日期, 開, 高, 低, 收)）判斷加權指數要不要發會員公告；不到門檻或資料不是今天的回 None。
    日線在收盤後才公布，所以這是收盤公告，不是盤中警示。"""
    try:
        (d0, *_, c0), (d1, *_, c1) = series[-2], series[-1]
        c0, c1 = float(c0), float(c1)
    except (TypeError, ValueError, IndexError):
        return None
    if str(d1)[:10] != str(today or _today_tpe()) or c0 <= 0 or c1 <= 0:
        return None
    _, name, _, rng, notice, urgent, sane = RULES[0]
    chg = (c1 / c0 - 1) * 100
    if not (rng[0] <= c1 <= rng[1]) or abs(chg) > sane or abs(chg) < notice:
        return None
    word = "上漲" if chg > 0 else "下跌"
    return {"level": 2 if abs(chg) >= urgent else 1, "dir": "up" if chg > 0 else "down", "asof": str(d1)[:10],
            "title": f"{'🚨' if abs(chg) >= urgent else '⚠️'} {name}收盤{word} {abs(chg):.1f}%",
            "body": f"{str(d1)[:10]} 收盤 {c1:,.2f}，前一交易日 {str(d0)[:10]} 收盤 {c0:,.2f}（證交所官方日線）。"
                    f"僅供參考，非投資建議。"}


def run_member_twii() -> int:
    """加權指數收盤大漲大跌的會員公告；同一天同方向只發一次。任何錯誤都不往外拋。"""
    try:
        now = datetime.now(timezone(timedelta(hours=8)))
        if now.weekday() >= 5 or now.hour * 60 + now.minute < 13 * 60 + 40:
            return 0
        from data_fetcher import twse_index_history
        from state_store import store
        a = member_twii_notice(twse_index_history(2) or [])
        if not a:
            return 0
        mk = f"{META_PREFIX}twii_close:{a['asof']}:{a['dir']}"
        st, _ = store.read_meta(mk)
        if st != "missing" or not store.claim_notice(mk, 3 * 86400) or not store.set_meta(mk, a["level"]):
            return 0              # 發過了、部署時另一個實例正在發，或去重紀錄讀寫失敗：不發（寧可漏發，不重複）
        return 1 if store.add_event("market", a["title"], a["body"]) else 0
    except Exception as e:
        logger.warning(f"market_alerts member_twii: {type(e).__name__}: {e}")
        return 0


def run(board: Optional[Dict] = None) -> int:
    """抓價、判斷、去重、發送。回傳本次發出的公告數。任何錯誤都不往外拋（不影響看板預熱）。"""
    try:
        from state_store import store
        idx = _board_index(board)
        quotes = {}
        for key, name, sym, rng, *_ in RULES + [VIX_RULE]:
            q = _quote(key, sym, rng, idx)
            if q:
                quotes[key] = q
        sent = 0
        for a in evaluate(quotes):
            mk = f"{META_PREFIX}{a['key']}:{a['asof']}:{a['dir']}"
            try:
                prev = int(store.get_meta(mk, 0) or 0)
            except Exception:
                prev = 0
            if a["level"] <= prev:
                continue
            if not store.set_meta(mk, a["level"]):
                continue          # 去重紀錄寫不進去就不發（寧可漏發，不重複轟炸）
            store.add_event(OWNER_KIND, a["title"], a["body"])
            try:
                from telegram_bot import send_alert
                send_alert(f"{a['title']}\n{a['body']}", "error" if a["level"] == 2 else "warning",
                           web_event=False, private=True)
            except Exception as e:
                logger.warning(f"market_alerts notify: {type(e).__name__}")
            sent += 1
        try:
            store.prune_meta_prefix(META_PREFIX, 30)
        except Exception:
            pass
        return sent
    except Exception as e:
        logger.warning(f"market_alerts run: {type(e).__name__}: {e}")
        return 0
