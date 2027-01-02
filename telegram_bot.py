"""
telegram_bot.py v3.0 — 版本 C2 格式
訊號格式：一眼看懂版（表格 + 分區清晰）
"""
import logging, requests, time, json, os, re, threading
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict

logger = logging.getLogger(__name__)

# ★ 修正：2026-09-19——稽核發現 _load_subscribers/_save_subscribers 是單純的
# 讀檔→改記憶體→寫檔，沒有任何鎖。如果同一個process內有兩個thread幾乎同時
# 呼叫 add_subscriber/remove_subscriber（例如兩個使用者同時操作、或webhook
# 跟排程job剛好交錯），會出現經典的 read-modify-write race：後寫入的那個會
# 覆蓋掉先寫入的那個沒讀到的變更，導致某個使用者的訂閱/退訂動作憑空消失。
# 這裡加一個 process 內的 Lock 包住「讀取整份檔案→修改→寫回」這整段操作，
# 避免同一個 process 內的兩個thread互相覆蓋（跨process/跨instance的檔案鎖
# 不在這個修正範圍內，但這個專案目前是單一Render instance，足夠處理實際
# 會發生的情境）。
_subscribers_lock = threading.Lock()

from config import (
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
    TELEGRAM_FREE_CHANNEL,
    TELEGRAM_CONFIG, DISCLAIMER, DISCLAIMER_PUBLIC, SYSTEM, is_earnings_season,
)
import config as _config
import redact
import notice_hold
import tg_layout


def owner_only() -> bool:
    """Telegram 只給站主（config.TELEGRAM_OWNER_ONLY；測試可改模組屬性）。"""
    return bool(getattr(_config, "TELEGRAM_OWNER_ONLY", True))


def _is_admin_chat(chat_id) -> bool:
    try:
        return str(chat_id) in {str(a) for a in (_load_subscribers().get("admin") or [])}
    except Exception:
        return False

BASE_URL = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


class _TokenRedact(logging.Filter):
    """2026-12-03 稽核：requests 的連線錯誤訊息會帶完整網址（含機器人金鑰），寫進日誌前遮掉。"""
    def filter(self, record):
        if TELEGRAM_BOT_TOKEN:
            try:
                msg = record.getMessage()
                if TELEGRAM_BOT_TOKEN in msg:
                    record.msg, record.args = msg.replace(TELEGRAM_BOT_TOKEN, "***"), ()
            except Exception:
                pass
        return True


logger.addFilter(_TokenRedact())
SUBSCRIBERS_PATH = "instance/subscribers.json"

# ★ 修正：2026-09-29（跨AI覆核發現，經 grep/Read 驗證屬實：state_store.py
# 的 docstring 本身就記錄了「Render 這個 Web Service 沒有 Persistent Disk，
# 每次重新部署容器都會重建」——這個問題早就被發現並解決過一次（見同一份
# docstring 2026-09-16 的說明），但當時只處理了訊號紀錄，忘了 subscribers.json
# 是同一類問題：使用者透過 /start 訂閱之後，下次部署（本專案至今已15次以上）
# free/paid 訂閱名單會被靜默清空，使用者收不到任何通知也不會被告知。
# 現在改成優先走 state_store（Postgres，真正持久化），只有在 state_store
# 這個模組因為某種原因無法載入時（理論上不會發生，這裡只是防呆）才退回
# 本機 JSON 檔案，避免整個訂閱功能因為單一依賴失敗而完全掛掉。
def _load_subscribers(raw: bool = False) -> Dict:
    try:
        from state_store import store
        data = store.get_subscribers()
    except Exception as e:
        logger.error(f"_load_subscribers: state_store 無法使用，退回本機檔案（重新部署會遺失訂閱名單）: {e}")
        if os.path.exists(SUBSCRIBERS_PATH):
            with open(SUBSCRIBERS_PATH, "r") as f:
                data = json.load(f)
        else:
            data = {"free": []}
    data.setdefault("free", [])
    # ★ 修正：2026-09-03——原本檔案存在時就直接回傳檔案內容，如果那個檔案
    # 是舊版邏輯建立的（沒有 "admin" 這個 key，或 admin 清單裡沒有
    # TELEGRAM_CHAT_ID），管理者/機主本人就永遠收不到任何推播，而且完全
    # 沒有錯誤訊息——這正是「網站看得到訊號、Telegram 卻收不到」的根因
    # 之一。改成不管來源是什麼，都強制把 TELEGRAM_CHAT_ID 併進 admin
    # 清單（有設定才併，避免塞進空字串），這樣機主一定會在收訊名單裡。
    data.setdefault("admin", [])
    if TELEGRAM_CHAT_ID and str(TELEGRAM_CHAT_ID) not in [str(a) for a in data["admin"]]:
        data["admin"].append(str(TELEGRAM_CHAT_ID))
    # ★ 2026-12-07 隱私方案 B（Codex 第 3 輪）：只給站主模式下，「管理員」一律只算站主本人（TELEGRAM_CHAT_ID）。
    #   資料庫裡若另有管理員對話，不再收到訊號／持倉推播，也不能用 /fill 等站主指令。
    #   raw=True 只給訂閱名單的增刪與診斷計數用，看得到原始名單。
    if not raw and owner_only():
        data = dict(data)
        data["admin"] = [str(TELEGRAM_CHAT_ID)] if TELEGRAM_CHAT_ID else []
    return data

def _save_subscribers(data: Dict):
    """僅供 state_store 不可用時的本機檔案備援路徑使用；正常路徑
    （add_subscriber/remove_subscriber）直接寫 state_store，不會呼叫這裡。"""
    os.makedirs("instance", exist_ok=True)
    with open(SUBSCRIBERS_PATH, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def add_subscriber(chat_id: str, tier: str = "free"):
    with _subscribers_lock:
        try:
            from state_store import store
            store.add_subscriber(chat_id, tier)
            return
        except Exception as e:
            logger.error(f"add_subscriber: state_store 無法使用，退回本機檔案: {e}")
        subs = _load_subscribers(raw=True)
        chat_id = str(chat_id)
        if chat_id not in subs.get(tier, []):
            subs.setdefault(tier, []).append(chat_id)
            _save_subscribers(subs)

def remove_subscriber(chat_id: str):
    with _subscribers_lock:
        try:
            from state_store import store
            store.remove_subscriber(chat_id)
            return
        except Exception as e:
            logger.error(f"remove_subscriber: state_store 無法使用，退回本機檔案: {e}")
        subs = _load_subscribers(raw=True)
        chat_id = str(chat_id)
        for tier in subs:
            if tier != "admin" and chat_id in subs[tier]:
                subs[tier].remove(chat_id)
        _save_subscribers(subs)

def get_subscriber_counts() -> Dict:
    # ★ 新增：2026-09-03——給 /api/diagnostics 用，讓機主不用連進伺服器看檔案
    # 就能確認訂閱名單狀態（尤其 admin 清單裡有沒有真的包含自己的 chat_id）。
    subs = _load_subscribers(raw=True)
    return {
        "owner_only": owner_only(),     # 只給站主模式下，實際推播只送站主本人（admin 計數＝資料庫名單＋自動併入的站主）
        "free":  len(subs.get("free", [])),
        "admin": len(subs.get("admin", [])),
        "admin_includes_owner": bool(TELEGRAM_CHAT_ID) and str(TELEGRAM_CHAT_ID) in [str(a) for a in subs.get("admin", [])],
    }

def send_document(chat_id: str, data: bytes, filename: str, caption: str = "") -> bool:
    """送檔案給 Telegram（策略學習資料每週異地備份用）。"""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        logger.error("send_document: 缺 TELEGRAM_BOT_TOKEN 或 chat_id，無法備份")
        return False
    try:
        r = requests.post(
            f"{BASE_URL}/sendDocument",
            data={"chat_id": str(chat_id), "caption": plain(caption or "")[:1000]},
            files={"document": (filename, data)}, timeout=60,
        )
        if r.status_code == 200 and (r.json() or {}).get("ok"):
            return True
        logger.error(f"send_document 失敗：status={r.status_code} body={r.text[:300]}")
        return False
    except Exception as e:
        logger.error(f"send_document: {e}")
        return False


_SYMBOLS = re.compile("(?:[\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\u2600-\u2604\u2607-\u2775\u2794-\u27BF\u2B00-\u2BFF\u23E9-\u23FF\u2139][\uFE0F\u200D]*)+ ?")
_HEADS = (("🚨 <b>系統通知</b>", "<b>系統警報</b>"), ("🚨 系統通知", "系統警報"))


def plain(text) -> str:
    """送出前統一去掉表情符號與長分隔線（2026-12-31 站主：通知要專業、不要制式符號）。只動外觀，文字與數字不變；
    站內比對用的原文不受影響。去完變成空白（整則只有符號）就保留原文，不送空訊息。"""
    s = str(text or "")
    for a, b in _HEADS:
        s = s.replace(a, b)
    s = _SYMBOLS.sub("", s.replace(" ・ ", "　"))
    s = re.sub(r"^[ \t]*━{3,}[ \t]*$", "", s, flags=re.M)
    s = re.sub(r"\n{3,}", "\n\n", s).strip("\n")
    return s if s.strip() else str(text or "")


def _h(v) -> str:
    """Telegram HTML 模式的文字跳脫（2026-12-20 資安稽核：股票名稱含「&」如元大S&P500 時，Telegram 回 400 拒收、整則漏發）。"""
    import html as _hm
    return _hm.escape(str(v if v is not None else ""), quote=False)


def _who(chat_id) -> str:
    """日誌裡只寫是誰，不留完整的對話編號。"""
    return "站主" if str(chat_id) == str(TELEGRAM_CHAT_ID) else f"末碼{str(chat_id)[-3:]}"


def send_message(chat_id: str, text: str, parse_mode: str = "HTML", _max_retries: int = 3,
                 deadline_ts: Optional[float] = None, outcome: Optional[dict] = None, guard=None, silent: bool = False) -> bool:
    # ★ 修正：2026-09-03——原本非 200 的回應完全沒有記錄任何內容，只回傳
    # False，導致「訊號有沒有真的送到 Telegram」這件事在 log 裡完全看不到、
    # 只能用猜的。現在失敗時會把 Telegram API 實際回傳的狀態碼跟錯誤內容
    # （例如 chat not found、bot was blocked by the user、Unauthorized 等）
    # 完整記錄下來，才能真正定位「網站看得到訊號、TG 卻收不到」是哪一種原因。
    #
    # ★ 修正：2026-09-16——這裡原本完全沒有重試機制，Telegram 429 限流
    # （官方文件明確會回傳 retry_after 秒數，代表「等這麼久再送一定會成功」）
    # 或暫時性網路逾時/5xx，之前都是直接放棄、回傳 False，讓呼叫端
    # （scanner._push_signals）把這檔訊號直接算失敗，即使其實只要多等
    # 幾秒重送就會成功——這是「訊號沒有及時傳到 TG」問題的另一個根因。
    # 現在改成：429 時照 Telegram 回傳的 retry_after 等待後重試；5xx 或
    # 逾時/連線錯誤這類暫時性問題用簡單的指數退避（1s, 2s, 4s）重試；
    # 4xx（除429外，例如 chat not found、Unauthorized）是永久性錯誤，
    # 重試也不會成功，直接放棄並記錄，不浪費時間。最多重試 _max_retries 次，
    # 全部失敗才真的回傳 False，交由上層決定要不要警示機主。
    if not TELEGRAM_BOT_TOKEN:
        logger.error("send_message: TELEGRAM_BOT_TOKEN 未設定，無法發送")
        return False
    if not chat_id:
        logger.error("send_message: chat_id 為空，無法發送")
        return False
    # ★ 2026-10-06：跨實例去重——部署期間新舊實例並存會讓同一則訊息被各送一次（使用者收到 2～3 則一樣的推播）。
    # 同一個 chat_id＋完全相同內容，10 分鐘內只送一次。
    # ★ 2026-11-29 資料源備援總檢查 A3：發送失敗時釋放這個登記。原本失敗後 10 分鐘內同內容重送會被
    # 當成「已送過」略過並回傳 True（送達率失真、失敗告警被壓掉）。仍維持「先登記再發送」，
    # 這樣部署時新舊實例同時發送仍只會送出一則。
    _claim_key = None
    try:
        import hashlib
        from state_store import store as _st
        _k = "tg:" + str(chat_id) + ":" + hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()
        if not _st.claim_notice(_k, 600):
            logger.info(f"send_message: 10 分鐘內已送過相同內容，略過重複推播 對象={_who(chat_id)}")
            if outcome is not None:          # 1/2：登記過不等於送到（登記後程式可能就被重啟）。有「已收下」記號才算，否則告訴呼叫端不確定
                got, asked = _st.notice_age("ok:" + _k), _st.notice_age(_k)
                outcome["unsure"] = got is None or asked is not None and got > asked + 1      # 比這次登記還早的記號是上一次送達留下的，不算
            return True
        _claim_key = _k
    except Exception as _e:
        logger.warning(f"send_message 去重檢查失敗（照常發送）: {_e}")
    # ★ 2026-12-06 W10b 三審 #1：呼叫端給了期限（站主報告的推播期限）時，去重查詢之後、每次實際 HTTP 嘗試前、
    # 每次退避醒來後都查；已過期就不送、回 False。正式訊號等其他呼叫不帶 deadline_ts，行為完全不變。
    # 第 4 輪複審 #3：outcome（dict，可選）回填 http_attempts（實際 HTTP 次數）與 deadline_cut（因期限停下），
    # 讓呼叫端分辨「期限截斷」與一般失敗。
    # P0 租約 Codex 第 7 輪：guard（呼叫端的執行權檢查）在去重登記之後、每次 HTTP 嘗試前（含退避醒來後）都查
    _skw = {"silent": True} if silent else {}          # 12/31：「知會」等級靜音送達
    if deadline_ts is not None or guard is not None:
        ok = _send_with_retry(chat_id, text, parse_mode, _max_retries, deadline_ts=deadline_ts, outcome=outcome, guard=guard, **_skw)
    else:
        ok = _send_with_retry(chat_id, text, parse_mode, _max_retries, **_skw)
    if not ok and _claim_key:
        try:
            from state_store import store as _st
            _st.release_notice(_claim_key)
        except Exception as _e:
            logger.warning(f"send_message 釋放去重登記失敗: {_e}")
    elif ok and _claim_key and outcome is not None:
        try:
            from state_store import store as _st
            _st.claim_notice("ok:" + _claim_key, 600)
        except Exception as _e:
            logger.warning(f"send_message 已收下記號寫入失敗: {type(_e).__name__}")
    return ok


def _past(deadline_ts: Optional[float], wait: float = 0.0) -> bool:
    return deadline_ts is not None and time.time() + wait >= deadline_ts


def _send_with_retry(chat_id: str, text: str, parse_mode: str, _max_retries: int,
                     deadline_ts: Optional[float] = None, outcome: Optional[dict] = None, guard=None,
                     silent: bool = False, markup: Optional[dict] = None) -> bool:
    out = outcome if outcome is not None else {}
    out.setdefault("http_attempts", 0)
    out["deadline_cut"] = False

    def _cut(wait: float = 0.0) -> bool:          # 這次停下是因為期限（還有重試次數，但等待會跨過期限）
        hit = _past(deadline_ts, wait)
        if hit:
            out["deadline_cut"] = True
        return hit
    attempt = 0
    while True:
        attempt += 1
        if _cut():                                 # 每次實際 HTTP 嘗試前（含退避醒來後）查期限
            logger.warning(f"send_message：已過呼叫端給的期限，不再送出（第{attempt}次嘗試前）對象={_who(chat_id)}")
            return False
        if guard is not None and not _guard_ok(guard):
            out["guard_cut"] = True
            logger.warning(f"send_message：呼叫端已失去執行權，不再送出（第{attempt}次嘗試前）對象={_who(chat_id)}")
            return False
        try:
            out["http_attempts"] += 1
            r = requests.post(
                f"{BASE_URL}/sendMessage",
                json={
                    "chat_id":                  str(chat_id),
                    "text":                     plain(text),
                    **({"parse_mode": parse_mode} if parse_mode else {}),   # 空字串＝純文字（不送 parse_mode）
                    "disable_web_page_preview": True,
                    **({"disable_notification": True} if silent else {}),
                    **({"reply_markup": markup} if markup else {}),
                },
                timeout=15,
            )
            if r.status_code == 200:
                return True
            if r.status_code == 429:
                try:
                    retry_after = int(r.json().get("parameters", {}).get("retry_after", 3))
                except Exception:
                    retry_after = 3
                retry_after = min(retry_after, 30)  # 避免單一訊號卡住整個掃描流程太久
                logger.warning(f"send_message 429限流：對象={_who(chat_id)} 等待 {retry_after}s 後重試（第{attempt}次）")
                if attempt <= _max_retries and not _cut(retry_after):
                    time.sleep(retry_after)
                    continue
                logger.error(f"send_message 失敗：對象={_who(chat_id)} 429限流重試{_max_retries}次仍失敗（或等待會超過期限）")
                return False
            if r.status_code >= 500 and attempt <= _max_retries and not _cut(2 ** (attempt - 1)):
                backoff = 2 ** (attempt - 1)
                logger.warning(f"send_message {r.status_code}（伺服器端暫時性錯誤），{backoff}s 後重試（第{attempt}次）：對象={_who(chat_id)}")
                time.sleep(backoff)
                continue
            logger.error(f"send_message 失敗：對象={_who(chat_id)} status={r.status_code} body={r.text[:500]}")
            return False
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            if attempt <= _max_retries and not _cut(2 ** (attempt - 1)):
                backoff = 2 ** (attempt - 1)
                logger.warning(f"send_message 網路暫時性錯誤，{backoff}s 後重試（第{attempt}次）：對象={_who(chat_id)} {e}")
                time.sleep(backoff)
                continue
            logger.error(f"send_message: 對象={_who(chat_id)} 重試{_max_retries}次後仍網路錯誤: {e}")
            return False
        except Exception as e:
            logger.error(f"send_message: 對象={_who(chat_id)} exception={e}")
            return False

def broadcast(text: str, tier: str = "free") -> int:
    if owner_only():
        return 0          # 2026-12-03 使用者：Telegram 只給站主；訂閱者名單不再收到任何推播
    subs = _load_subscribers()
    targets = subs.get(tier, [])
    success = 0
    for chat_id in targets:
        if send_message(chat_id, text):
            success += 1
        time.sleep(0.05)
    logger.info(f"廣播 [{tier}] {success}/{len(targets)}")
    return success

# ══════════════════════════════════════════════
# 版本 C2 — 免費版訊號格式
# ══════════════════════════════════════════════
# ★ 新增：2026-09-16——risk_manager.py 的模組docstring明確記錄
# check_weekend_gap 已被移除，稽核（含跟 Perplexity/ChatGPT/Gemini 三方
# 交叉比對）一致認為這是現存風控缺口之一：job_daily_scan 是唯一產生新
# 訊號的排程（週一~週五 16:30），如果訊號剛好在週四、週五（尤其連假前
# 最後一個交易日）產生，接下來到下次盤後結算之間，系統完全沒有機制能
# 提醒使用者「週末/連假期間大盤或個股可能已經跳空」。這裡先用最單純的
# 「訊號產生日是週四或週五」規則加註提醒，不依賴額外的假日資料源；
# 之後如果要更精準判斷「連假前最後一個交易日」，需要串接台股交易日曆，
# 先用這個低成本版本補上「完全沒有提示」的缺口。
def _weekend_gap_warning(now_tw: datetime) -> str:
    if now_tw.weekday() in (3, 4):  # 3=週四, 4=週五
        return "⚠️ 週末前訊號：週末系統不監控盤中，週一跳空可能直接穿越規則停損價。\n"
    return ""


# ★ 新增：2026-09-16——B1財報密集期提示（見 config.py is_earnings_season()
# 註解，三方 AI 交叉比對後排定的最高優先剩餘項目）。這裡只提示「現在是
# 全市場財報密集公告期」，不是「這檔股票確定會在這幾天公告財報」——後者
# 需要逐檔精確的財報日期資料源，目前沒有串接（見 config.py 的取捨說明），
# 提示文字刻意用「可能」而非「將會」，避免造成過度精確的錯誤印象。
def _earnings_season_warning(now_tw: datetime) -> str:
    season = is_earnings_season(now_tw)
    if season["in_season"]:
        return (f"⚠️ 財報密集期（截止 {season['deadline']}，剩 {season['days_left']} 天）：個股隨時可能公告財報、跳空機率較高。\n")
    return ""


def _data_age_str(sig: Dict, now_tw: datetime) -> str:
    """★ 新增：2026-09-19——排版/準確性整修的一部分。之前訊息只印訊息「發送」
    時間（now_tw），使用者無法分辨這是即時報價還是昨晚就算好、拖到現在才送出
    的舊資料。這裡改用 generated_at（訊號實際產生的時間，見 signal_engine.py）
    算出資料年齡，清楚標示「資料時間」而不是「送出時間」，兩者不一定相同。"""
    gen = sig.get("generated_at")
    if not gen:
        return now_tw.strftime("%m/%d %H:%M")
    try:
        gen_dt = datetime.fromisoformat(gen.replace("Z", "+00:00"))
        gen_tw = gen_dt.astimezone(timezone(timedelta(hours=8)))
        age_min = max(0, int((now_tw - gen_tw).total_seconds() // 60))
        age_str = f"（{age_min}分鐘前）" if age_min < 60 else f"（{age_min//60}小時前）"
        return gen_tw.strftime("%m/%d %H:%M") + age_str
    except Exception:
        return now_tw.strftime("%m/%d %H:%M")


# ★ 修正：2026-09-19——使用者指示「統一為付費版」：個別訊號推播不再區分
# 免費/付費兩種格式，全部收訊者（含原本的免費名單）都收到完整版內容
# （TP2/TP3、建議張數、法人動向）。原本的 format_signal_free()（帶
# <tg-spoiler>升級付費版解鎖</tg-spoiler> 鎖住 TP2/TP3 的版本）已移除，
# push_signal() 現在只用下面這個 format_signal_full() 送給所有人。
# 2026-12-27 站主決定 D2：付費頻道、付費名單的舊程式已移除（Telegram 只給站主，沒有分級）。
#
# ★ 修正：2026-09-19——排版整修。舊版用全形空白「　」手動對齊出一個假表格
# （「價格／漲跌幅／盈虧比」表頭 + 對應欄位）。全形空白對齊只在等寬字型下
# 才會真的對齊，Telegram 在不同裝置（iOS/Android/桌面/不同字體設定）用的是
# 非等寬字型，實際顯示出來欄位常常對不齊、看起來很亂——這正是使用者反映
# 「版面美編」的根本原因。改成每行「圖示 標籤：數值（漲跌幅）」的單欄式
# 排版，不依賴空白對齊，在任何字型/裝置下都維持一致、好讀。

# ══════════════════════════════════════════════
# 版本 C2 — 付費版完整訊號格式
# ══════════════════════════════════════════════
# 2026-12-03（全站檢視）：公開頻道與訂閱者看到的版本不含倉位區塊（張數、市值、風險金額、費稅）——
# 那是依站主資金算出的數字，公開出去既洩漏站主部位，也像在對每位讀者給個人化的下單張數。
# 只有站主與管理員私訊保留完整版。
PRIVATE_ROLES = {"owner", "admin"}


def _n(v, spec: str = ".2f", dash: str = "—") -> str:
    """缺值顯示「—」，不補 0/1/50 之類的預設數字（2026-12-03 審查：Telegram 原本會用預設值補缺值）。"""
    if v is None or isinstance(v, bool):
        return dash
    try:
        x = float(v)
    except (TypeError, ValueError):
        return dash
    if x != x:
        return dash
    return format(x, spec)


def _pct(arrow: str, v) -> str:
    t = _n(v, ".1f")
    return "" if t == "—" else f"　{arrow}{t}%"


def _rr(v) -> str:
    t = _n(v, "g")
    return "" if t == "—" else f"　R{t}"


def _chg(v) -> str:
    if v is None or isinstance(v, bool):
        return "—"
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "—"
    if x != x:
        return "—"
    return f"{'▲' if x >= 0 else '▼'}{abs(x):.2f}%"


def _mood(score):
    """市場情緒：缺值時三項都顯示「—」，不當成 50 分（中性）。"""
    if not isinstance(score, (int, float)) or isinstance(score, bool):
        return "⚪", "—", "—"
    emoji_s = "🟢" if score >= 70 else "🟡" if score >= 50 else "🟠" if score >= 30 else "🔴"
    mood = ("極度樂觀" if score >= 80 else "樂觀" if score >= 60 else
            "中性" if score >= 40 else "悲觀" if score >= 20 else "極度悲觀")
    return emoji_s, mood, f"{score:g}/100"


def _foreign(fn):
    """外資買賣超：缺值顯示「—」，不寫成「買超 0.0億」。"""
    if not isinstance(fn, (int, float)) or isinstance(fn, bool):
        return "⚪", "—"
    return ("💚" if fn >= 0 else "❤️"), f"{'▲買超' if fn >= 0 else '▼賣超'} {abs(fn)/1e8:.1f}億"


def is_private_roles(roles) -> bool:
    r = set(roles or [])
    return bool(r) and r <= PRIVATE_ROLES


def format_signal_public(sig: Dict) -> str:
    return format_signal_full(sig, private=False)


def format_signal_full(sig: Dict, private: bool = True) -> str:
    now_tw   = datetime.now(timezone(timedelta(hours=8)))
    isBuy    = sig["direction"] == "buy"
    dir_str  = "做多" if isBuy else "做空"
    sl_arrow = "▼" if isBuy else "▲"
    tp_arrow = "▲" if isBuy else "▼"
    chg_str  = _chg(sig.get("change_pct"))
    weekly_zh = {
        "bullish":        "週線多頭✓",
        "strong_bullish": "週線強多✓✓",
        "bearish":        "週線空頭",
        "neutral":        "週線橫盤",
    }.get(sig.get("weekly_bias"), "週線—")
    conds_met  = "、".join(sig.get("conditions_met",  [])[:4])
    conds_fail = "、".join(sig.get("conditions_fail", [])[:3])
    inst = sig.get("inst_signal", "") or "資料更新中"

    # ★ 新增：2026-09-28——見 signal_engine.py generate_signal_tw() 的
    # executable/short_research_only_reason 說明：放空訊號在系統完成完整
    # 的資料三態化＋借券/軋空風險檢查前，先用一個明顯的頂部橫幅標成
    # 「研究版／不可執行」，避免使用者把它當成跟做多同等級的可執行建議。
    # 故意放在訊息最前面（比月營收缺料警示更醒目），因為這是「這整則
    # 訊號目前的可信等級」，不是單一資料欄位的局部缺失。
    # ★ 修正：2026-10-16——使用者要求放空也要是「實際發出的可執行訊號」（見
    # signal_engine.py / config.py SHORT_EXECUTABLE 說明）。放空被設為可執行時，
    # 不再掛「研究版／不可執行」橫幅，改掛一則較輕量、誠實的放空風險提醒
    # （借券可得性／費率／強制回補／軋空風險等資料系統目前確實沒有，這點不謊報）。
    # 只有在放空被明確關成不可執行（SHORT_EXECUTABLE=False）時才回到研究版橫幅。
    if sig.get("executable") is False:
        short_research_banner = (
            "🔬 <b>研究版訊號｜非正式可執行建議</b>\n"
            "本檔為放空訊號，門檻尚未經真實成交資料回測驗證，且系統目前缺借券可得性／"
            "借券費率／強制回補／軋空風險資料，請勿直接當作可執行的放空建議。\n"
            "\n"
        )
    elif sig.get("direction") == "sell":
        short_research_banner = (
            "⚠️ <b>放空訊號｜請留意做空特有風險</b>\n"
            "本檔為可執行放空訊號。提醒：系統目前尚無借券可得性／借券費率／強制回補日／"
            "軋空風險等做空專屬資料，下單前請自行確認券源與借券成本。\n"
            "\n"
        )
    else:
        short_research_banner = ""

    # 12/31 站主：要能快速閱讀——方向放標題、價位一組、部位一組；缺資料的提醒留在外面，技術與籌碼細節收在可展開的段落。
    basis = "\n".join(x for x in (
        f"技術：評分{_n(sig.get('score'), 'g')}　ADX{_n(sig.get('adx_value'), '.0f')}　RSI{_n(sig.get('rsi_value'), '.0f')}　"
        f"量{_n(sig.get('vol_ratio'), '.1f')}x　{weekly_zh}",
        f"籌碼：{_h(inst)}",
        f"符合：{_h(conds_met)}" if conds_met else "",
        f"未符合：{_h(conds_fail)}" if conds_fail else "") if x)
    return (
        short_research_banner +
        f"<b>{sig.get('grade','C')}級　{_h(sig['name'])}　{_h(sig.get('code',''))}　{dir_str}</b>\n"
        f"{_h(sig.get('sector','—'))}　{sig.get('size_cat','—')}\n"
        f"現價 <b>{_n(sig.get('current_price'))}</b>　{chg_str}\n"
        f"\n"
        f"規則進場區 {_n(sig.get('entry_zone_low'))} – {_n(sig.get('entry_zone_high'))}\n"
        f"規則停損 <b>{_n(sig.get('stop_loss'))}</b>{_pct(sl_arrow, sig.get('sl_pct'))}\n"
        f"TP1 <b>{_n(sig.get('tp1'))}</b>{_pct(tp_arrow, sig.get('tp1_pct'))}{_rr(sig.get('rr1'))}\n"
        f"TP2 <b>{_n(sig.get('tp2'))}</b>{_pct(tp_arrow, sig.get('tp2_pct'))}{_rr(sig.get('rr2'))}\n"
        f"TP3 <b>{_n(sig.get('tp3'))}</b>{_pct(tp_arrow, sig.get('tp3_pct'))}{_rr(sig.get('rr3'))}\n"
        + ("<i>各出 1/3</i>\n" if private else "<i>價位為規則計算結果，不是買賣指示</i>\n")
        + "\n"
        + ((f"倉位 <b>{_n(sig.get('suggested_lots'), 'g')} 張</b>　市值 {_n(sig.get('position_value'), ',.0f')}\n"
            f"風險 {_n(sig.get('risk_twd'), ',.0f')}（{_n(sig.get('risk_pct'), '.1f')}%）　費稅 {_n(sig.get('roundtrip_cost'), ',.0f')}\n"
            f"\n") if private else "")
        # fail-open 資料缺料提醒（維持，見 scanner.py/fundamentals.py 說明）
        + ("<b>月營收本次無法取得，未經本業衰退檢查</b>\n" if sig.get("revenue_check") == "data_missing" else "")
        + ("<b>獲利品質本次無法取得，未經檢查</b>\n" if sig.get("quality_check") == "unavailable" else "")
        + ("<b>重大訊息本次無法取得，未經檢查</b>\n" if sig.get("news_check") == "unavailable" else "")
        + ("<b>除權息預告表本次無法取得，未經除權息檢查</b>\n" if sig.get("exdiv_check") == "unavailable" else "")
        + f"<b>依據</b>　{_h(sig.get('reason_brief','—'))}\n"
        + tg_layout.fold(basis + (f"\n{DISCLAIMER}" if private else "")) + "\n"
        f"{_data_age_str(sig, now_tw)}　有效 {sig.get('expire_days',3)} 日\n"
        + _weekend_gap_warning(now_tw)
        + _earnings_season_warning(now_tw)
        + ("" if private else f"<i>{DISCLAIMER_PUBLIC}</i>\n") + f"#訊號 #{dir_str}"
    )

# ══════════════════════════════════════════════
# 盤前彙整（原「盤前市場摘要」）（08:45 台北時間）
# ══════════════════════════════════════════════
def send_morning_brief(market_overview: Dict, cache_check: Optional[str] = None, health_check: Optional[str] = None) -> bool:
    """08:45 盤前彙整（12/27 D1：原本的盤前摘要＋08:00 資料檢查＋08:40 系統健檢，合成一則）。回傳是否至少送達一位站主／管理員。"""
    now_tw  = datetime.now(timezone(timedelta(hours=8)))
    idx     = market_overview.get("index", {})
    twii    = idx.get("twii",  {})
    foreign = market_overview.get("foreign", {})
    emoji_s, mood, score_str = _mood(market_overview.get("sentiment_score"))

    def fmt(d, decs=2):
        if not d or d.get("price") is None: return "—"
        return f"{_n(d.get('price'), f',.{decs}f')}　{_chg(d.get('chg'))}"

    fn_em, fn_str = _foreign(foreign.get("net_buy_twd"))

    status_zh = {
        "stop":       "🔴 大盤重挫，系統今日不產生新訊號",
        "caution":    "🟠 大盤偏弱",
        "normal":     "🟢 大盤正常",
        # ★ 修正：2026-09-26（稽核 finding #2）——data_fetcher.fetch_market_index()
        # 新增的 "data_error" 狀態（大盤指數資料抓不到，不是真的大盤正常也不是
        # 真的重挫），這裡補上對應文字，避免這個狀態出現時 .get() 沒 match 到
        # 靜默變成空字串，讓使用者看不出「今天沒有新訊號」是因為資料異常。
        "data_error": "⚠️ 大盤指數資料異常，今日暫停新倉",
    }.get(market_overview.get("market_status"), "")
    if market_overview.get("data_error_reason") == "vix_unavailable":
        status_zh = "⚠️ VIX 無法取得最新收盤，依風控設定今日暫停新單"

    if health_check and len(health_check) > 2200:        # 單則上限 4096，留給其他段落
        health_check = health_check[:2200].rstrip() + "…（其餘見網頁「系統健檢」）"
    from state_store import store
    pending = store.get_pending_signals()
    weekdays = ['週一','週二','週三','週四','週五','週六','週日']
    # 12/31 站主：要能快速閱讀——先寫大盤狀態（結論），數字一行一項，長的健檢結果收在可展開的段落
    parts = [
        f"<b>盤前彙整　{now_tw.strftime('%m/%d')}（{weekdays[now_tw.weekday()]}）{now_tw.strftime('%H:%M')}</b>\n<b>{status_zh or '大盤狀態 —'}</b>",
        f"<b>大盤</b>\n加權指數（昨收）　{fmt(twii, 0)}\n外資（昨日）　{fn_str}\n市場情緒　{mood}（{score_str}）",
    ]
    if pending:
        parts.append(f"<b>追蹤中的訊號（{len(pending)} 筆）</b>\n" + "\n".join(
            f"{_h(s['name'])}（{s.get('code','')}）{'做多' if s['direction']=='buy' else '做空'}　"
            f"停損 {_n(s.get('stop_loss'))}｜TP1 {_n(s.get('tp1'))}" for s in pending[:5])
            + (f"\n另有 {len(pending) - 5} 筆，請到網站看" if len(pending) > 5 else ""))
    parts.append(f"<b>08:00 資料檢查</b>\n"
                 f"{_h(cache_check) if cache_check else '沒有收到正常的結果（有問題時會另外通知；兩者都沒有請看網頁「系統健檢」）'}")
    hc = plain(health_check).split("\n") if health_check else ["系統健檢：沒有收到 08:40 的結果，請看網頁「系統健檢」"]
    parts.append(f"<b>{_h(hc[0])}</b>" + ("\n" + _h(hc[1]) if len(hc) > 1 else "")
                 + ("\n" + tg_layout.fold(_h("\n".join(hc[2:]))) if len(hc) > 2 else ""))
    parts.append(f"<i>國際市場數字見 08:35 盤前報告</i>\n<i>{DISCLAIMER_PUBLIC}</i>\n#盤前")
    msg = "\n\n".join(parts)

    subs = _load_subscribers()
    ok = [bool(send_message(admin_id, msg)) for admin_id in subs.get("admin", [])]
    broadcast(msg, tier="free")
    logger.info(f"盤前彙整：送達 {sum(ok)}/{len(ok)}")
    return any(ok)

# ══════════════════════════════════════════════
# 盤後集結報告（16:45 台北時間）
# ══════════════════════════════════════════════
def send_daily_report(signals: List[Dict], market_overview: Dict, scan_stats: Dict):
    now_tw  = datetime.now(timezone(timedelta(hours=8)))
    idx     = market_overview.get("index", {})
    twii    = idx.get("twii", {});  vix = idx.get("vix", {})
    if (twii or {}).get("stale"):              # 只拿到前一天的大盤：不寫成今天的漲跌
        twii = {}
    foreign = market_overview.get("foreign", {})
    emoji_s, mood, score_str = _mood(market_overview.get("sentiment_score"))

    buy_sigs  = [s for s in signals if s["direction"] == "buy"]
    sell_sigs = [s for s in signals if s["direction"] == "sell"]
    top3      = sorted(signals, key=lambda x: x["score"], reverse=True)[:3]

    twii_chg = twii.get("chg")
    _pt = twii.get("chg_pt")
    twii_str = (
        f"{_n(twii.get('price'), ',.0f')}點　{_chg(twii_chg)}　"
        + (f"{'▲' if _pt >= 0 else '▼'}{abs(_pt):,.0f}點" if isinstance(_pt, (int, float)) else "—")
    ) if twii and twii.get("price") is not None else "—"

    fn_em, fn_str = _foreign(foreign.get("net_buy_twd"))

    if not isinstance(twii_chg, (int, float)): comment = "—"
    elif twii_chg > 1.5:  comment = "大盤大漲"
    elif twii_chg > 0.3:  comment = "大盤小漲"
    elif twii_chg > -0.3: comment = "大盤平盤附近"
    elif twii_chg > -1.5: comment = "大盤小跌"
    else:                  comment = "大盤重挫"

    tomorrow = _generate_tomorrow_plan(signals, market_overview)

    def one(i, s):
        return (f"{i+1}. {_h(s.get('grade') or '—')} 級 <b>{_h(s['name'])}（{_h(s.get('code',''))}）</b> "
                f"{'做多' if s['direction']=='buy' else '做空'} {s['score']}分\n"
                f"    進場區 {_n(s.get('entry_zone_low'))}–{_n(s.get('entry_zone_high'))}｜"
                f"停損 {_n(s.get('stop_loss'))}｜TP1 {_n(s.get('tp1'))}")          # 2026-12-03：不放依站主資金算的張數
    # ★ 2026-09-19 使用者指示「統一為付費版」：只有一份完整報告，內容給誰都一樣。
    # 12/31 站主：要能快速閱讀——先寫選股結果（結論），再列大盤與最高分三檔；完整清單收在可展開的段落。
    parts = [
        f"<b>盤後集結報告　{now_tw.strftime('%m/%d')} {now_tw.strftime('%H:%M')}</b>\n"
        f"<b>訊號 {len(signals)} 個</b>（做多 {len(buy_sigs)}，做空 {len(sell_sigs)}）　掃描 {_n(scan_stats.get('scanned'), 'g')} 檔，"
        f"耗時 {_n(scan_stats.get('duration_min'), '.1f')} 分鐘",
        f"<b>大盤</b>　{comment}\n加權指數　{twii_str}\n外資　{fn_str}\nVIX　{_n(vix.get('price'), '.1f')}\n市場情緒　{mood}（{score_str}）",
        "<b>分數最高</b>\n" + ("\n".join(one(i, s) for i, s in enumerate(top3)) if top3 else "今日沒有觸發條件的個股"),
        f"<b>明日觀察重點</b>\n{tomorrow['brief']}",
    ]
    # ★ 2026-11-30 08:20 綜合定案：盤後只產生觀察名單，正式訊號 08:20 才推
    if scan_stats.get("preview_text"):
        parts.append(scan_stats["preview_text"])
    tail = f"\n\n<i>{DISCLAIMER_PUBLIC}</i>\n#盤後"
    if len(signals) > len(top3):
        rest = [one(i, s) for i, s in enumerate(signals)]
        room, keep = tg_layout.MAX - 200 - len("\n\n".join(parts)) - len(tail), []
        for x in rest:
            room -= len(x) + 1
            if room < 0:
                break
            keep.append(x)
        if keep:
            parts.append(f"<b>完整訊號清單</b>（{len(signals)} 檔" + (f"，這裡列前 {len(keep)} 檔，其餘請到網站看" if len(keep) < len(rest) else "") + "）\n"
                         + tg_layout.fold("\n".join(keep)))
    msg = "\n\n".join(parts) + tail

    subs = _load_subscribers()
    for admin_id in subs.get("admin", []):
        send_message(admin_id, msg)
    broadcast(msg, tier="free")
    logger.info(f"盤後集結報告已發送：{len(signals)} 個訊號")


def _generate_tomorrow_plan(signals: List[Dict], market_overview: Dict) -> Dict:
    score   = market_overview.get("sentiment_score")
    status  = market_overview.get("market_status", "normal")
    fn      = market_overview.get("foreign", {}).get("net_buy_twd")
    _, _, score_str = _mood(score)
    _, fn_str = _foreign(fn)
    buy_cnt = len([s for s in signals if s["direction"] == "buy"])
    # ★ 修正：2026-09-19——稽核發現明日計畫的 full 文字只統計 buy_cnt、完全沒提
    # 做空機會數，即使未來 ENABLE_SHORT_SIGNALS 重啟、signals 裡真的出現 sell
    # 訊號，這段文字也只會顯示「N 個做多機會」，讓使用者誤以為系統沒抓到放空
    # 機會。目前 ENABLE_SHORT_SIGNALS=False，所以現階段 sell_cnt 必為0、無實際
    # 影響，但這裡先補上，避免未來重啟做空後又出現一個新的「介面沒同步」問題。
    sell_cnt = len([s for s in signals if s["direction"] == "sell"])
    top_sig = max(signals, key=lambda x: x["score"], default=None) if signals else None

    # 2026-12-03 全站審查：只描述市場狀態，不寫「積極建立部位」「分批進場」之類的操作指示。
    if not isinstance(score, (int, float)):
        direction = "—"
    elif score >= 65 and isinstance(fn, (int, float)) and fn >= 0 and status == "normal":
        direction = "市場情緒偏多"
    elif score >= 50:
        direction = "市場情緒中性"
    else:
        direction = "市場情緒偏弱"

    if top_sig:
        brief = (
            f"市場：{direction}\n"
            f"最高分：{_h(top_sig['name'])}（{top_sig.get('code','')}）{top_sig['score']}分\n"
            f"規則進場區 {_n(top_sig.get('entry_zone_low'))}~{_n(top_sig.get('entry_zone_high'))}"
        )
        full = (
            f"市場：{direction}\n"
            f"市場情緒：{score_str}\n"
            f"外資：{fn_str}\n\n"
            f"今日 {buy_cnt} 檔做多條件觸發" + (f"、{sell_cnt} 檔做空條件觸發" if sell_cnt else "") + "\n\n"
            f"觀察清單：\n"
            + "\n".join(
                f"  ▪ {_h(s['name'])}（{s.get('code','')}）"
                f"進場區 {_n(s.get('entry_zone_low'))}~{_n(s.get('entry_zone_high'))}｜"
                f"停損 {_n(s.get('stop_loss'))}"
                for s in signals[:5]
            )
        )
    else:
        brief = f"市場：{direction}\n今日沒有觸發條件的個股"
        full  = brief

    return {"brief": brief, "full": full}

# ══════════════════════════════════════════════
# 推播個別訊號
# ══════════════════════════════════════════════
_PREF_SKIP_PREFIX = "tg_pref_skip:"
_PREF_SKIP_TTL = 7 * 86400       # 涵蓋週末與連假（週五晚略過→週一 06:00 代寫）；真的送出時即刪除，不靠過期


def _note_pref_skip(ticker, skipped=True) -> bool:
    """2026-12-07（Codex 第 5～7 輪）：依站主「只推自選股」偏好略過、沒送給任何人的訊號記下來，
    shadow.mark_delivered 不會把它標成 Telegram 已送達（掃描器只看 any_ok，會把略過當成送達）。
    每檔一個 meta 鍵（tg_pref_skip:<ticker> → 略過時間），寫入／刪除都是單鍵原子操作，
    多檔、多場次同時處理不會互相覆蓋。之後同一檔真的送出成功時（skipped=False）刪除該鍵。回傳是否成功。"""
    if not ticker:
        return True
    try:
        import time as _t
        from state_store import store
        key = _PREF_SKIP_PREFIX + str(ticker)
        if skipped:
            return bool(store.set_meta(key, _t.time()))
        ok = bool(store.delete_meta(key)) or bool(store.delete_meta(key))      # 失敗重試一次
        if not ok:
            logger.warning(f"_note_pref_skip: 清除 {ticker} 略過紀錄失敗（影子送達會少記，不會多記）")
        return ok
    except Exception as e:
        logger.warning(f"_note_pref_skip: {e}")
        return False


def pref_skipped_among(tickers):
    """在 tickers 中找出最近 7 天依偏好略過的檔。用 read_meta 區分「沒有紀錄」與「資料庫讀取失敗」：
    任何一檔讀取失敗就回 None，呼叫端應保守處理（不確定就不標送達）。"""
    try:
        import time as _t
        from state_store import store
        now, out = _t.time(), set()
        for t in tickers:
            st, v = store.read_meta(_PREF_SKIP_PREFIX + str(t))
            if st == "error":
                return None
            if st == "ok" and isinstance(v, (int, float)) and now - v < _PREF_SKIP_TTL:
                out.add(t)
        return out
    except Exception:
        return None


def push_signal(sig: Dict, occurrence: Optional[str] = None, public_only: bool = False,
                recipients: Optional[List[Dict]] = None, guard=None) -> Dict:
    """推播單檔訊號。★ 2026-11-06：回傳送達對帳結果（供 scanner 寫入 shadow.delivered、
    並在『全部目標都沒送出』時也能被當成推播失敗警示）。any_ok=True 代表至少一個 Telegram
    目標（免費/付費頻道或站主）回 200。
    ★ 2026-12-02 Codex 實作規劃 D2：帶 occurrence（台北場次鍵）時改走投遞帳本 delivery.deliver——
    同一場次同一訊號對同一收件人最多被 Telegram 接受一次（部署重疊、重跑、換文案都不重送）；
    回應遺失記為 unknown、不自動重送（寧可漏發），由站主在 /api/admin/deliveries 確認後補發。
    帳本寫不進去時本則不送（fail-closed），回傳 any_ok=False 讓上層告警。"""
    # public_only（2026-12-03 自選股隱私）：站主開「只推自選股」時，不在站主自選股的訊號照送頻道、訂閱者與其他管理員，
    # 只有站主本人那一份略過——除了站主自己，任何收件人收到哪些訊號都不隨站主清單改變。
    sig = {k: v for k, v in sig.items() if k != "_public_only"}
    _skip = {"any_ok": True, "skipped": "owner_pref", "owner_ok": False, "owner_configured": False,
             "unknown": 0, "rejected": 0, "accepted": 0, "rejected_non_owner": 0, "owner_pending": False,
             "owner_unknown": False, "pending": 0, "admin_ok": 0, "admin_total": 0}
    if public_only and recipients is None and owner_only():
        # 2026-12-07 隱私方案 B（Codex 第 4 輪）：只給站主＋「只推自選股」時，非自選股訊號依站主偏好不送任何人，
        #   不算推播失敗（原本零收件人會被當成全部送不出去而誤發失敗告警）。
        logger.info(f"訊號推播：{sig.get('name','')} 依站主「只推自選股」偏好略過（只給站主模式）")
        if not _note_pref_skip(sig.get("ticker")):
            # 記不下來就無法讓影子資料排除送達：保守回報未送出（寧可多一則告警，不把略過記成送達）
            return dict(_skip, any_ok=False, ledger=bool(occurrence))
        return dict(_skip, ledger=bool(occurrence))
    full_msg = format_signal_full(sig)
    public_msg = format_signal_public(sig)
    if occurrence:
        try:
            import delivery
            subject = f"{sig.get('ticker') or sig.get('code')}:{sig.get('direction') or ''}"
            ref = str(sig.get("id") or sig.get("scan_run_id") or "") or None
            rcpt = recipients      # 2026-12-06 NEW-04 定案續做：只送帳本裡原本排定的收件人（不因之後的偏好變動增減）
            if rcpt is None and public_only:
                # 只略過「站主本人」的 chat；同一 chat 若另有頻道／訂閱者身分仍以公開身分照送。
                rcpt = [rc for rc in delivery.resolve_signal_recipients()
                        if "owner" not in (rc.get("roles") or []) or set(rc.get("roles") or []) - {"owner", "admin"}]
            # guard：掃描器的執行權檢查，每位收件人傳送前都查（P0 租約 Codex 第 5 輪 HIGH）
            r = delivery.deliver(occurrence, "signal", subject, full_msg, ref=ref, recipients=rcpt,
                                 text_for=lambda roles: full_msg if is_private_roles(roles) else public_msg, guard=guard)
            logger.info(f"訊號推播（帳本）：{sig.get('name','')} {sig.get('direction','')} score={sig.get('score')} "
                        f"accepted={r['accepted']} rejected={r['rejected']} unknown={r['unknown']}")
            if r["any_ok"]:
                _note_pref_skip(sig.get("ticker"), skipped=False)     # 真的送出：不再當成略過
            return {"any_ok": r["any_ok"], "owner_ok": r["owner_ok"], "owner_configured": r["owner_configured"],
                    "unknown": r["unknown"], "rejected": r["rejected"], "accepted": r["accepted"],
                    "rejected_non_owner": r.get("rejected_non_owner", 0), "owner_pending": bool(r.get("owner_pending")),
                    "owner_unknown": bool(r.get("owner_unknown")),
                    "pending": r.get("pending", 0), "ledger": True}   # 仍待送（可重試／他台送出中）的收件人數（2026-12-06 Codex R1#4）
        except Exception as e:
            logger.error(f"push_signal：投遞帳本失敗，本則不送（避免無紀錄的重複推播）: {e}", exc_info=True)
            return {"any_ok": False, "owner_ok": False, "owner_configured": bool(TELEGRAM_CHAT_ID),
                    "ledger_error": str(e)[:120], "ledger": True}

    if owner_only():
        free_ok = False
    else:
        if TELEGRAM_FREE_CHANNEL:
            free_ok = send_message(TELEGRAM_FREE_CHANNEL, public_msg)
        else:
            free_ok = broadcast(public_msg, tier="free") > 0

    subs = _load_subscribers()
    admin_ids = [a for a in subs.get("admin", []) if not (public_only and TELEGRAM_CHAT_ID and str(a) == str(TELEGRAM_CHAT_ID))]
    # ★ 2026-11-09 Phase C：逐 admin 記送達結果，才能單獨判斷「站主本人」有沒有收到。
    # 原本只算 admin_ok 總數，站主私訊失敗會被其他 admin/頻道的成功掩蓋（審查 §五）。
    admin_results = {str(admin_id): send_message(admin_id, full_msg) for admin_id in admin_ids}
    admin_ok  = sum(1 for v in admin_results.values() if v)
    owner_id = str(TELEGRAM_CHAT_ID) if (TELEGRAM_CHAT_ID and not public_only) else None
    owner_configured = bool(owner_id)
    if owner_configured and owner_id not in admin_results:
        # _load_subscribers 正常會把站主併入 admin；萬一沒有，直接補送一次確認本人送達。
        owner_ok = bool(send_message(owner_id, full_msg))
    else:
        owner_ok = bool(owner_configured and admin_results.get(owner_id))
    any_ok = bool(free_ok or admin_ok > 0)
    # ★ 修正：2026-09-03——把 admin 直送的成功/失敗數量記進 log；2026-11-09 另記 owner_ok，
    # 機主看 Render log 即可確認「本人」到底有沒有真的收到這一筆（而非只看有沒有人收到）。
    logger.info(
        f"訊號推播：{sig.get('name','')} {sig.get('direction','')} score={sig['score']} "
        f"admin {admin_ok}/{len(admin_ids)} any_ok={any_ok}"   # 2026-12-03 隱私：不記站主本人那一份（會隨自選股變動）
    )
    if any_ok:
        _note_pref_skip(sig.get("ticker"), skipped=False)
    return {"any_ok": any_ok, "admin_ok": admin_ok, "admin_total": len(admin_ids),
            "free_ok": bool(free_ok),
            "owner_ok": owner_ok, "owner_configured": owner_configured}

# ══════════════════════════════════════════════
# 盤中持倉現況總覽（12:00 台北時間，見 scanner.check_intraday_price_alerts）
# ══════════════════════════════════════════════
def send_intraday_digest(pending: List[Dict], prices: Dict[str, float]):
    """★ 新增：2026-09-18——使用者反映盤中「請留意止損位」的制式提醒之外，
    整天看不到任何實際數字，只有真的觸及SL/TP才會收到訊息，感覺像系統整天
    沒在動。這裡固定每天中午12:00送一次持倉現況總覽，讓現價、以及現價落在
    停損/停利區間的相對位置實際被看見，而不是只被告知「請留意」卻沒有任何
    可以參考的數字。抓不到現價的標的仍會列出、標示「—」，不會整筆略過造成
    使用者誤以為那筆訊號不存在了。"""
    if not pending:
        return
    try:  # 跨實例去重：同一個整點時段只送一次（各實例抓到的現價可能差一檔，內容雜湊擋不住）
        from state_store import store as _st
        _slot = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M")
        if not _st.claim_notice("digest:" + _slot, 1500):
            logger.info(f"盤中持倉現況總覽：{_slot} 已由其他實例送出，略過")
            return
    except Exception as _e:
        logger.warning(f"digest 去重失敗（照常發送）: {_e}")
    lines = []
    for s in pending[:10]:
        ticker    = s.get("ticker")
        price     = prices.get(ticker)
        sl, tp1   = s.get("stop_loss"), s.get("tp1")
        direction = s.get("direction")
        icon      = "做多" if direction == "buy" else "做空"
        if price and sl and tp1 and (sl != tp1):
            # 用「現價在 SL→TP1 這段區間裡走了多遠」粗略表示風險位置，
            # 0% = 剛好在停損、100% = 剛好在TP1，僅供參考，不是精確風控指標。
            rng = tp1 - sl
            pos_pct = (price - sl) / rng * 100
            pos_pct = max(0, min(100, pos_pct))
            price_str = f"現價 {price:.2f}（距停損/停利區間 {pos_pct:.0f}%）"
        elif price:
            price_str = f"現價 {price:.2f}"
        else:
            price_str = "現價暫時抓不到（—）"
        lines.append(
            f"<b>{_h(s.get('name',''))}（{s.get('code','')}）</b> {icon}\n"
            f"{price_str}｜停損 {sl:.2f}｜TP1 {tp1:.2f}" if sl and tp1 else
            f"<b>{_h(s.get('name',''))}（{s.get('code','')}）</b> {icon} {price_str}"
        )
    # ★ 修正：2026-10-09——標頭原寫死「（12:00）」但實際於 09/10/11/12/13:00 與 13:30 皆會發送；
    # 來源標註原寫「yfinance」，實際現價來自證交所 MIS 官方即時。改為顯示真實時間與來源。
    _now_tpe = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%H:%M")
    msg = (
        f"<b>盤中持倉現況　{_now_tpe}</b>（{len(pending)} 檔）\n\n"
        + "\n".join(lines) + (f"\n另有 {len(pending) - 10} 檔，請到網站看" if len(pending) > 10 else "") + "\n\n"
        "<i>現價來源：證交所 MIS 官方即時，約每 5 分鐘更新，僅供參考</i>\n#持倉"
    )
    subs = _load_subscribers()
    for admin_id in subs.get("admin", []):
        send_message(admin_id, msg)
    broadcast(msg, tier="free")
    logger.info("盤中持倉現況總覽已發送")

# ══════════════════════════════════════════════
# 系統警報
# ══════════════════════════════════════════════
_MAIL_DAILY_CAP = 20


def mail_subject(message: str, level: str) -> str:
    """備援信主旨：和 Telegram 同一套分類，加上重點，收件匣不用打開就看得懂。"""
    head = tg_layout.split_head(plain(str(message)))[0].replace("\n", " ").replace("\r", " ")
    return f"Taiwan Signal｜{tg_layout.title(message, level, plain)}" + (f"：{head[:60]}" if head else "")


def mail_body(message: str, level: str) -> str:
    return tg_layout.alert(message, level, plain)[1].rsplit("\n\n#", 1)[0] + "\n\n（這封信是備援：這則通知沒有確認送到 Telegram。）"


def _email_alert(subject: str, body: str, guard=None) -> bool:
    """告警的第二外部管道（Gmail SMTP）。需 BACKUP_SMTP_USER／BACKUP_SMTP_PASS（Gmail 應用程式密碼），
    收件者 BACKUP_EMAIL_TO（未設則寄給自己）。同內容 30 分鐘內只寄一次、每天最多 20 封。未設定或失敗回 False。"""
    import os
    user = os.environ.get("BACKUP_SMTP_USER", "").strip()
    pwd = os.environ.get("BACKUP_SMTP_PASS", "").strip()
    to = os.environ.get("BACKUP_EMAIL_TO", "").strip() or user
    if not (user and pwd and to):
        return False
    if not _guard_ok(guard):     # 失去執行權：連去重、計數都不碰，接手者照常能寄（P0 租約 Codex 第 9 輪 HIGH-1）
        return False
    _mail_key = None
    try:
        import hashlib
        from datetime import datetime, timezone, timedelta
        from state_store import store
        day = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        if not store.claim_notice("mail:" + hashlib.sha1(body.encode("utf-8"), usedforsecurity=False).hexdigest(), 1800):
            return False
        _mail_key = "mail:" + hashlib.sha1(body.encode("utf-8"), usedforsecurity=False).hexdigest()
        n = int(store.get_meta(f"alert_mail_count:{day}", "0") or 0)
        if n >= _MAIL_DAILY_CAP:
            logger.warning("_email_alert: 今日告警信已達上限，不再寄出")
            try:
                store.release_notice(_mail_key)
            except Exception:
                pass             # 釋放失敗也不可落到外層「仍嘗試寄出」（第 11 輪 Claude 複審 LOW）
            return False
    except Exception as e:
        logger.warning(f"_email_alert 去重／計數失敗（仍嘗試寄出）: {e}")

    def _unclaim():              # 確定沒寄出：釋放同內容去重，下一次（或接手者）還能寄（第 9 輪 LOW）
        if _mail_key:
            try:
                from state_store import store as _s
                _s.release_notice(_mail_key)
            except Exception:
                pass
    if not _guard_ok(guard):     # 去重、計數等資料庫步驟可能耗時：實際寄出前再查一次執行權（P0 租約 Codex 第 8 輪 HIGH-1）
        _unclaim()
        return False
    submitted = sent = False
    try:
        import smtplib
        from email.message import EmailMessage
        host = os.environ.get("BACKUP_SMTP_HOST", "").strip() or "smtp.gmail.com"
        port = int(os.environ.get("BACKUP_SMTP_PORT", "465") or "465")
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = user, to, plain(subject)
        msg.set_content(plain(body))
        import ssl
        with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as s_:   # 驗證伺服器憑證
            s_.login(user, pwd)
            if not _guard_ok(guard):     # 登入（最多 20 秒）期間失去執行權：不提交（第 9 輪 HIGH-1）
                _unclaim()
                return False
            submitted = True
            s_.send_message(msg)
            sent = True              # 伺服器已接受：之後 QUIT 出錯也算寄出（第 11 輪 LOW）
    except Exception as e:
        if not submitted:
            _unclaim()
        import re as _re
        logger.warning(f"_email_alert: {type(e).__name__}: "
                       + _re.sub(r"\S+@\S+", "<信箱>", str(e)[:120]))   # 2026-12-04：收件被拒的錯誤會夾帶信箱，不寫進日誌
        if not sent:
            return False
    try:                             # 真的寄出才計入每日上限（第 10 輪 M4：登入中失權沒寄出，不可佔掉接手者的額度）
        from state_store import store as _s2
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        _day = _dt.now(_tz(_td(hours=8))).strftime("%Y-%m-%d")
        _s2.set_meta(f"alert_mail_count:{_day}", str(int(_s2.get_meta(f"alert_mail_count:{_day}", "0") or 0) + 1))
    except Exception as e:
        logger.warning(f"_email_alert 計數失敗: {e}")
    return True


def _guard_ok(guard) -> bool:
    if guard is None:
        return True
    try:
        return bool(guard())
    except Exception:
        return False            # 檢查本身出錯：當成不可傳送


def send_alert(message: str, level: str = "info", web_event: bool = True, private: bool = False, guard=None):
    """系統／故障通知。依使用者要求：優先 Telegram 傳，網頁通知中心第二（兩者各自獨立，
    Telegram 失敗也不影響網頁留存，反之亦然，確保站主一定看得到）。
    web_event=False：呼叫端已自行寫入專屬類別的通知（例如自選股重大訊息），不再另存一份系統通知
    （2026-12-03 自選股隱私：系統通知副本會出現在所有會員的通知中心）。
    private=True：內容含站主自選股（公告、警示、月營收），只送站主本人（TELEGRAM_CHAT_ID），不送其他管理員；
    是否改寄備援 Email 也只看站主本人有沒有收到。
    回傳是否至少有一個管道收下（Telegram、備援 Email、網頁通知中心）；呼叫端多半忽略，對帳等「送不出去要重試」的
    地方據此判斷（2026-12-05 Codex 審查：原本三個管道都失敗也正常返回，呼叫端無從得知）。
    guard：呼叫端的「仍可傳送」檢查（正式掃描＝本實例仍持有執行權）。每次傳輸前都查，不成立就整則不送、回傳 False
    （P0 租約 Codex 第 6 輪 HIGH：失去執行權後下一則摘要仍會送）。傳到一半才失去執行權時，回傳值只代表「已有收件人收下」，
    不代表整則送完；呼叫端不可據 False 重送（可能已有人收到），也不可據 True 認定全部送達（第 7 輪 Claude 複審 LOW-4）。
    每次 HTTP 嘗試（含 429／逾時退避醒來後）前也查 guard（第 7 輪 Codex HIGH）。"""
    _gkw = {"guard": guard} if guard is not None else {}     # 沒有執行權檢查時照舊呼叫（與舊版 send_message 呼叫方式相容）
    if not _guard_ok(guard):
        return False
    message = redact.text(message)       # 12/27：所有系統告警在入口統一遮蔽，Telegram、備援信、通知中心都用遮蔽後的內容
    # 1) 優先：Telegram（站主）
    # ★ 2026-11-14（稽核 BUG-3，使用者同意修正）：訊息常含例外字串（如 "'<' not supported"、
    # "<urllib3.connection...>"），HTML 模式下 Telegram 會回 400 拒收——故障告警最需要時反而送不到。
    # 呼叫端都傳純文字（沒有人傳 HTML 標籤），一律跳脫；仍失敗就改純文字再送一次。
    # 12/31 站主：通知要能快速閱讀——版面（輕重｜分類、粗體重點、小標、摺疊、標籤、頁面連結）統一在 tg_layout 排，字句不改。
    tg_ok = held = web_ok = False
    _title = tg_layout.title(message, level, plain)

    def _web() -> bool:
        nonlocal web_ok
        if not web_ok:
            try:
                from state_store import store
                web_ok = bool(store.add_event("system", _title, message))
            except Exception as e:
                logger.warning(f"send_alert 寫入網頁通知中心失敗：{e}")
        return web_ok
    try:
        _rich, _text = tg_layout.alert(message, level, plain)
        _skw = {"silent": True} if tg_layout.quiet(message, level) else {}
        if private:
            targets = [str(TELEGRAM_CHAT_ID)] if TELEGRAM_CHAT_ID else []
        else:
            targets = _load_subscribers().get("admin", [])
        # 1/2 站主：短時間內很多則「留意」合併成一則（原文先寫進網頁通知，寫成功才合併）
        # 合併後的那一則只送站主本人，所以還有其他管理員要收的不合併
        held = bool(web_event and guard is None and {str(t) for t in targets} == {str(TELEGRAM_CHAT_ID)}
                    and notice_hold.take(plain(str(message)), level, _web))
        for admin_id in (() if held else targets):
            if not _guard_ok(guard):
                return tg_ok
            _o = {}
            if send_message(admin_id, _rich, outcome=_o, **_gkw, **_skw):
                tg_ok = tg_ok or not _o.get("unsure")        # 1/2：不確定有沒有送到時，下面照樣寄備援信
            elif _guard_ok(guard) and send_message(admin_id, _text, parse_mode="", outcome=_o, **_gkw, **_skw):
                tg_ok = tg_ok or not _o.get("unsure")
    except Exception as e:
        logger.warning(f"send_alert Telegram 失敗（仍會寫入網頁通知中心）：{e}")
    # 1b) ★ 2026-11-29 資料源備援總檢查 A4：Telegram 送不出去時（token 失效、API 掛掉、沒有站主 chat），
    # 警告／錯誤等級改寄 Email（沿用每月備份已設定的 BACKUP_SMTP_*）。只在 Telegram 失敗時才寄，避免重複。
    mail_ok = False
    if not _guard_ok(guard):
        return tg_ok            # 傳輸途中失去執行權：備援信、網頁通知都不再寫（交給接手者）
    if not tg_ok and not held and level in ("warning", "error"):
        mail_ok = bool(_email_alert(mail_subject(message, level), mail_body(message, level), **_gkw))
    # 2) 其次：網頁通知中心（即使 Telegram 沒設定／失敗，站主在網頁也看得到故障紀錄）
    if not web_event:
        return tg_ok or mail_ok
    if not _guard_ok(guard):
        return tg_ok or mail_ok  # 寄信途中失去執行權：網頁通知也不寫（第 8 輪 HIGH-1）
    return _web() or tg_ok or mail_ok or held

# ══════════════════════════════════════════════
# Bot 指令
# ══════════════════════════════════════════════
def _owner_dm(msg: Dict) -> bool:
    """這則訊息是不是站主本人在私訊裡親自打的：對話在管理員名單、是私訊、發訊人就是這個對話本人；轉傳的、透過其他機器人發的都不算。"""
    chat = msg.get("chat") or {}
    if any(msg.get(k) for k in ("forward_origin", "forward_date", "forward_from", "via_bot")) or (msg.get("from") or {}).get("is_bot"):
        return False
    cid = str(chat.get("id", ""))
    return bool(cid) and chat.get("type") == "private" and str((msg.get("from") or {}).get("id", "")) == cid and _is_admin_chat(cid)


def too_old(msg: Dict, limit: int = 180) -> bool:
    """查詢指令放了超過 3 分鐘才送到（多半是服務剛重啟，Telegram 一次補送一堆）：不再回覆舊的問題。/fill 不受影響，照常處理。"""
    d = msg.get("date")
    return isinstance(d, (int, float)) and time.time() - d > limit and not str(msg.get("text") or "").startswith("/fill")


def stranger_quota(chat_id: str) -> bool:
    """不是站主的對話：同一個對話一天只回一次。"""
    try:
        from state_store import store
        return bool(store.claim_notice(f"tgs:{chat_id}", 86400))
    except Exception:
        return False


def seen_update(update: Dict) -> bool:
    """同一則訊息 Telegram 可能重送（上次回應太慢）；處理過就不再處理。資料庫查不到時照常處理。"""
    uid = update.get("update_id")
    if not isinstance(uid, int):
        return False
    try:
        from state_store import store
        return not store.claim_notice(f"tgu:{uid}", 3600)
    except Exception as e:
        logger.warning(f"seen_update: {type(e).__name__}")
        return False


def forget_update(update: Dict) -> None:
    try:
        from state_store import store
        store.release_notice(f"tgu:{update.get('update_id')}")
    except Exception as e:
        logger.warning(f"forget_update: {type(e).__name__}")


def send_reply(chat_id: str, text: str, keyboard: Optional[dict] = None) -> bool:
    """回覆站主的指令。不經過「10 分鐘內相同內容只送一次」，同一個查詢可以連問兩次。"""
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return False
    return _send_with_retry(chat_id, text, "HTML", 1, deadline_ts=time.time() + 20, silent=True, markup=keyboard)


def register_commands() -> bool:
    """把指令清單登記到站主的對話（輸入框旁的選單）；只有站主的對話看得到，其他人看不到有哪些指令。"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    import tg_commands
    try:
        r = requests.post(f"{BASE_URL}/setMyCommands", timeout=10,
                          json={"commands": tg_commands.bot_commands(), "scope": {"type": "chat", "chat_id": str(TELEGRAM_CHAT_ID)}})
        ok = r.status_code == 200 and bool((r.json() or {}).get("ok"))
        if not ok:
            logger.warning(f"register_commands：Telegram 回 HTTP {r.status_code}")
        return ok
    except Exception as e:
        logger.warning(f"register_commands: {type(e).__name__}")
        return False


def handle_update(update: Dict) -> Optional[str]:
    msg     = update.get("message", {})
    chat_id = str(msg.get("chat", {}).get("id", ""))
    text    = msg.get("text", "").strip()
    if not text or not chat_id:
        return None
    cmd = text.split()[0].lower()

    import tg_commands
    q, q_arg = tg_commands.parse(text)
    if q and q != "help":                           # 唯讀查詢：只給站主本人的私訊；其他人一律不回應
        return tg_commands.run(q, q_arg) if _owner_dm(msg) and chat_id == str(TELEGRAM_CHAT_ID) else None
    if (q == "help" or cmd == "/start") and _owner_dm(msg) and chat_id == str(TELEGRAM_CHAT_ID):
        return tg_commands.run("help")
    if owner_only() and cmd in ("/start", "/help") and not _is_admin_chat(chat_id):
        return "這個機器人目前只供站主使用，不提供訂閱。網站內容請到 taiwan-signal.onrender.com 查看。"
    if cmd == "/start":
        if not owner_only():
            add_subscriber(chat_id, "free")
        return (
            f"歡迎使用 <b>{SYSTEM['name']}</b>\n\n"
            f"<b>推播時間</b>（交易日）\n"
            f"08:45 盤前彙整\n"
            f"16:30 收盤掃描完成後，盤後選股報告\n\n"
            f"<b>訊號等級（依規則評分）</b>\n"
            f"A 級（評分 85+）\nB 級（評分 75+）\nC 級（評分 65+）\n\n"
            f"/help　使用說明\n\n"
            f"<i>{DISCLAIMER_PUBLIC}</i>"
        )
    elif cmd == "/stop":
        remove_subscriber(chat_id)
        return "已取消訂閱。感謝使用！"
    elif cmd == "/fill":
        # ★ 新增：2026-09-16——回應三方AI交叉比對中ChatGPT提出的建議：讓使用者
        # 可以回報實際成交價，用來累積「訊號參考價 vs 實際成交價」的真實滑價
        # 資料（見 state_store.py actual_entry_price/get_slippage_stats() 說明），
        # 而不是像現在只能在 DISCLAIMER 裡誠實承認「不知道滑價多少」。
        # ★ 2026-12-03 資安稽核（Codex 高嚴重度）：成交價寫在全站共用的訊號紀錄上，原本任何能跟 Bot 對話的人
        # 都能改寫（還能重複覆蓋）。改為只接受站主本人（TELEGRAM_CHAT_ID）與管理員；代號要完全相同、價格要是有限正數。
        # 2026-12-24 資安 PR-B：只看 chat.id 時，站主所在的群組裡任何成員都能下這個指令；改成只收私訊、
        # 而且發訊人（from.id）就是這個對話本人
        if not _owner_dm(msg):
            return "這個指令目前只開放站主在私訊裡回報成交價。"
        try:                                             # 2027-01-02 資安自審：站主回報過「不是我」凍結後，寫入類指令也一併停用
            import op_confirm
            if op_confirm.any_frozen():
                return "站主帳號目前凍結中，回報成交價已暫停。解除方式請看凍結通知信。"
        except Exception:                                 # fail-closed：讀不到凍結狀態就拒絕，不放行寫入（與 gate／admin_auth 一致）
            return "暫時無法確認帳號狀態，為安全起見這次不記錄成交價，請稍後再試。"
        parts = text.split()
        if len(parts) == 1:                              # 只打 /fill：回目前滑價統計（唯讀）
            return tg_commands.run("slippage")
        if len(parts) < 3:
            return "用法：/fill 股票代號 實際成交價\n例如：/fill 2330 985.5\n（會記錄在你目前該檔最新一筆未平倉訊號上，用來幫助未來校正系統的滑價估計）\n只輸入 /fill 可看目前滑價統計。"
        code_arg = parts[1].strip().upper().split(".")[0]
        try:
            actual_price = float(parts[2])
        except ValueError:
            return "價格格式錯誤，請輸入數字，例如：/fill 2330 985.5"
        import math as _m
        if not _m.isfinite(actual_price) or actual_price <= 0 or actual_price > 100000:
            return "價格必須是大於 0 的合理數字。"
        from state_store import store
        pending = store.get_pending_signals()
        matches = [s for s in pending if str(s.get("code") or "").upper() == code_arg
                   or str(s.get("ticker", "")).upper().split(".")[0] == code_arg]
        if not matches:
            return f"找不到代號 {code_arg} 目前有效（未平倉）的訊號，請確認代號是否正確。"
        matches.sort(key=lambda s: s.get("generated_at", ""), reverse=True)
        sig = matches[0]
        if not store.record_actual_fill(sig["id"], actual_price):
            return "記錄失敗，請稍後再試。"
        ref_price = sig.get("entry_price") or sig.get("current_price") or 0
        slip_txt = ""
        if ref_price:
            sign = 1 if sig.get("direction") == "buy" else -1
            slip_pct = round(sign * (actual_price - ref_price) / ref_price * 100, 2)
            slip_txt = f"（與訊號參考價 {ref_price} 相比，滑價 {slip_pct:+.2f}%）"
        return f"✅ 已記錄 {sig.get('name', '')} {code_arg} 實際成交價 {actual_price}{slip_txt}\n感謝回報，這筆資料會用於未來校正系統的滑價估計。"
    elif cmd == "/help":
        if _is_admin_chat(chat_id):                      # 站主（含非私訊的管理員對話）一律給完整指令說明，不再回舊版靜態說明
            return tg_commands.run("help")
        return (
            f"<b>使用說明</b>\n\n"
            f"每個交易日掃描上市櫃股票，依固定規則選出波段條件觸發的個股。\n\n"
            f"<b>08:45 盤前彙整</b>\n大盤狀態、外資動向、追蹤中的訊號\n\n"
            f"<b>16:30 收盤掃描完成後，盤後選股報告</b>\n大盤、條件觸發的個股、明日觀察重點\n\n"
            f"<i>{DISCLAIMER_PUBLIC}</i>"
        )
    return None

def set_webhook(webhook_url: str, secret_token: str = "") -> bool:
    """secret_token：Telegram 之後每次呼叫都會帶 X-Telegram-Bot-Api-Secret-Token 標頭，由 app 端驗證。"""
    try:
        body = {"url": webhook_url, "allowed_updates": ["message"]}      # 只收一般訊息；編輯、頻道、按鈕回呼都不收
        if secret_token:
            body["secret_token"] = secret_token
        r = requests.post(
            f"{BASE_URL}/setWebhook",
            json=body,
            timeout=15,
        )
        if r.status_code == 200 and r.json().get("ok"):
            logger.info(f"Webhook 設定：{webhook_url}")
            return True
        return False
    except Exception as e:
        logger.error(f"set_webhook: {e}")
        return False

def get_bot_info() -> Dict:
    return check_bot()["info"]


def check_bot(tries: int = 2, gap: float = 2.0) -> Dict:
    """呼叫 getMe 確認 bot 可用。2026-12-09 站主收到「getMe 失敗：Token 可能失效」告警，但告警本身照常送達；
    同時段 MIS、櫃買也連線中斷，研判是對外網路短暫不穩。原本只試一次、例外全部吞掉，分不出「Token 失效」與「暫時連不上」。
    回 {"kind": "ok"|"invalid"|"unreachable", "info": {...}, "why": 原因}：
    - invalid：Telegram 明確回 401／404（Token 被撤銷或填錯），不重試；
    - unreachable：逾時、連線錯誤、5xx、429 等，間隔 gap 秒重試，tries 次都失敗才回。"""
    why = ""
    for i in range(max(1, tries)):
        if i:
            time.sleep(gap)
        try:
            r = requests.get(f"{BASE_URL}/getMe", timeout=8)   # 健檢頁也會同步呼叫：最壞 8＋2＋8 秒
            if r.status_code == 200:
                info = (r.json() or {}).get("result") or {}
                if info.get("username"):
                    return {"kind": "ok", "info": info, "why": ""}
                why = "回應缺少 bot 名稱"
            elif r.status_code in (401, 404):
                return {"kind": "invalid", "info": {}, "why": f"Telegram 回 HTTP {r.status_code}"}
            else:
                why = f"Telegram 回 HTTP {r.status_code}"
        except Exception as e:
            why = type(e).__name__                      # 只記例外類別：錯誤訊息可能含帶 Token 的網址
    logger.warning(f"check_bot: getMe 連續 {max(1, tries)} 次失敗（{why}）")
    return {"kind": "unreachable", "info": {}, "why": why}
