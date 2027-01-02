"""排程工作本體（2026-12-05 自 app.py 拆出，降低單檔維護負擔；行為不變）。

· 這裡放：排程器物件、各 job_* 工作本體、站主告警小工具（_notify_owner／_alert_once／_job_failed）、
  排程錯誤監聽、對帳與看門狗等輔助函式。
· 接線（哪個工作幾點跑）仍在 app.py 的 setup_scheduler()——app.py 是組裝點，這裡不 import app。
· app.py 以同名重新匯出這裡的名稱，所以 `app.job_xxx`、站主手動觸發端點都照舊可用。
· 測試要替換「工作裡面呼叫的函式」時，請 monkeypatch 這個模組（scheduled_jobs），不是 app：
  工作是在這個模組的全域命名空間查名字。
· logger 名稱沿用 "app"，Render 日誌格式（%(name)s）與拆分前相同。
"""
import os
import re
import signal
import sys
import logging
import threading
import time as _time
from typing import Optional
from datetime import datetime, timezone, timedelta

import notice_words
import redact


logger = logging.getLogger("app")

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED
    import pytz
    TZ_TAIPEI  = pytz.timezone("Asia/Taipei")
    # ★ 2026-12-04（資料新鮮度稽核 B4）：APScheduler 預設 misfire_grace_time 只有 1 秒——執行緒池稍忙，
    # 輪詢／收盤日線／盤中快照等沒個別設定的工作就整場跳過、且不留痕跡。統一給 120 秒寬限並合併積壓；
    # 個別工作有自己設定的（例如 08:20 掃描、盤後報告）仍以個別設定為準。
    scheduler  = BackgroundScheduler(timezone=TZ_TAIPEI,
                                     job_defaults={"misfire_grace_time": 120, "coalesce": True, "max_instances": 1})
    SCHEDULER_OK = True
except ImportError:
    logger.warning("APScheduler 未安裝，排程功能停用")
    SCHEDULER_OK = False
    # app.py 會以同名匯入下列名稱；缺套件時給佔位值，網站照樣啟動（setup_scheduler 看 SCHEDULER_OK 提早返回），
    # 與拆分前「只停用排程、不影響網站」的降級行為相同。
    BackgroundScheduler = CronTrigger = scheduler = None
    EVENT_JOB_ERROR = EVENT_JOB_MISSED = None
    pytz = None
    TZ_TAIPEI = timezone(timedelta(hours=8))

# ── 排程任務 ──
def job_morning_brief():
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正：國定假日當天沒有開盤，
    # 早盤摘要照常推播會誤導使用者以為今天有交易，見 config.py
    # TW_MARKET_HOLIDAYS 的說明。
    # 2026-12-27 站主決定 D1：盤前通知合併。08:00 資料檢查與 08:40 系統健檢沒有異常時不各發一則，寫進這一則彙整；
    # 有異常時照舊當下就發（見 _brief_hold）。美股、匯率等數字 08:35 的盤前報告已經有，這裡不重複。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 盤前彙整：今天休市，跳過")
        held = _brief_take("health")
        if held:                              # 08:40 之後才偵測到臨時休市：健檢結果改單獨送
            _notify_owner(held, "info")
        return
    logger.info("⏰ 盤前彙整")
    checks = _brief_take("cache"), _brief_take("health")
    try:
        from data_fetcher import fetch_market_overview
        from telegram_bot import send_morning_brief
        sent = send_morning_brief(fetch_market_overview(), checks[0], checks[1])
    except Exception as e:
        logger.error(f"job_morning_brief: {e}")
        _job_failed("job_morning_brief", e)
        sent = False
    if not sent:                              # 彙整沒送達：併進來的檢查結果改走一般通知（Telegram 不通時有備援信與網頁通知）
        for text in checks:
            if text:
                _notify_owner(text, "info")


_BRIEF_KEY = "premarket_brief_hold"


def _brief_hold(part: str, text: str) -> bool:
    """把正常的盤前檢查結果留給 08:45 盤前彙整。今天不會有彙整（週末、休市）、已過彙整時間或存不進去時回 False，由呼叫端照舊單獨發送。"""
    try:
        from data_fetcher import get_market_session
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        if now.weekday() >= 5 or now.hour * 60 + now.minute >= 8 * 60 + 44 or get_market_session().get("session") in ("holiday", "weekend"):
            return False
        today = now.strftime("%Y-%m-%d")
        st, rec = store.read_meta(_BRIEF_KEY)
        if st == "error":
            return False
        rec = rec if isinstance(rec, dict) and rec.get("date") == today else {"date": today}
        rec[part] = text
        return store.set_meta(_BRIEF_KEY, rec) is not False
    except Exception as e:
        logger.warning(f"_brief_hold({part}): {type(e).__name__}")
        return False


def _brief_take(part: str):
    """讀今天留給彙整的那一段；沒有就回 None（彙整會照實寫「沒有收到結果」）。"""
    try:
        from state_store import store
        rec = store.get_meta(_BRIEF_KEY, None)
        if isinstance(rec, dict) and rec.get("date") == datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d"):
            return rec.get(part)
    except Exception as e:
        logger.warning(f"_brief_take({part}): {type(e).__name__}")
    return None

# ★ 新增：2026-10-16——使用者要求每日盤前（08:45 前發佈）／盤後（21:30 後發佈）
# 的詳細市場報告，含美股、原油、匯率、利率等國際數據＋台股盤後，發佈在網頁上。
# 盤前報告排 08:35（早於使用者要求的 08:45），盤後排 21:35（晚於 21:30），國定
# 假日照常產生（國際市場與美股在台股休市日仍有行情，報告仍有價值）。報告內容與
# 發佈邏輯見 reports.py。
# 2026-12-03 使用者：「還有沒有其他方式可以替代…特別是我們盤前跟盤後這個很重要」
# → 準時那一次若所有 AI 都失敗，先照常發佈規則版（數字 100% 來自來源），再重試 AI：
#   盤前 8、16 分鐘後（9:00 開盤前），盤後 20、40 分鐘後；重試成功就換成 AI 版，仍失敗則保留規則版。
#   只在有設定 AI 金鑰時重試，不影響掃描。
# 使用者 12/03：「AI 財報、盤前、盤後的 AI 整理好，到時候可以推播到 TG」
# → 報告一產生就推給站主 Telegram（只送站主本人）；先推規則版、之後 AI 版補上時再推一次「AI 完整版」。
# ★ 2026-12-16 站主「盤後 AI 版常常沒辦法正常使用」：12/11、12/15、12/16 盤後 AI 在 21:35／21:56／22:17 三次都碰上 Gemini 忙線。
# 盤後推播期限是報告日隔天 00:00，原本只在 20、40 分鐘後重試 2 次（集中在同一個尖峰），改為 24:00 前分散重試 5 次
# （以第一次產生報告的時刻起算）。盤前次數不變（8、16 分鐘），但同樣改以第一次產生的時刻起算（原本從上一次重試結束起算）。
# 盤前、盤後共用：排下一次與開始重試前都查期限（盤前 13:30、盤後隔天 00:00），離期限不到
# _REPORT_AI_RETRY_GUARD_MIN 分鐘就不再重試（AI 撰寫最壞約 5 分鐘）；盤前 08:35 產生時不受影響。
_REPORT_AI_RETRY_MIN = {"premarket": (8, 16), "postmarket": (20, 40, 65, 90, 115)}
_REPORT_AI_RETRY_GUARD_MIN = 10
_REPORT_LABEL = {"premarket": "盤前", "postmarket": "盤後"}


_REPORT_PART_LIMIT = 3500      # Telegram 單則上限 4096（以 UTF-16 單位計），留餘裕


def _tg_len(s: str) -> int:
    """Telegram 計算訊息長度用 UTF-16 單位：emoji 等 BMP 以外的字元算 2。"""
    return len(s.encode("utf-16-le")) // 2


def _clusters(text: str) -> list:
    """把文字切成「不該拆開」的最小單位：ZWJ 連接的 emoji、膚色修飾、異體選擇符、組合記號
    （Unicode 類別 Mn／Mc／Me，如 e＋重音、天城文的母音符號）、國旗的成對區域指示符都和前一個字黏在一起。
    不是完整的 Unicode 延伸字素切分（例如韓文字母組合、prepend 類字元不處理），涵蓋範圍以此處列舉為準；
    CRLF（`\\r\\n`） 由 `_split_report` 在段落層處理（2026-12-06 W10a 第 2、3 輪審查）。"""
    import unicodedata as _ud
    out = []
    for ch in text:
        o = ord(ch)
        glue = bool(out) and ch not in "\r\n" and out[-1][-1] not in "\r\n" and (   # 換行前後一律可切
            ch == "\u200d" or out[-1].endswith("\u200d")
            or 0xFE00 <= o <= 0xFE0F or 0xE0100 <= o <= 0xE01EF or 0x1F3FB <= o <= 0x1F3FF
            or 0xE0020 <= o <= 0xE007F or _ud.category(ch) in ("Mn", "Mc", "Me")
            or (0x1F1E6 <= o <= 0x1F1FF and len(out[-1]) == 1 and 0x1F1E6 <= ord(out[-1]) <= 0x1F1FF))
        if glue:
            out[-1] += ch
        else:
            out.append(ch)
    return out


def _split_report(head: str, raw: str, tail: str, limit: int = _REPORT_PART_LIMIT, cont: str = "") -> list:
    """把報告切成多則 Telegram HTML 訊息：先切原文、再逐段 escape。

    2026-12-06 V2 W10a（TS-004；站主核准 OWNER-1206-W1／OD-1205-02a）：原本先把整份 escape 成 HTML
    再依長度硬切，`&amp;` 這類字元參照可能被切成兩半（前一則結尾 `&a`、下一則開頭 `mp;`），
    Telegram 會拒收該則。改成以原文逐字累加「escape 後的長度」，切點永遠落在完整字元參照之間。

    規則：
    - 第 1 則以標頭開頭；第 2 則起以「（{cont}續 N）」開頭。這讓每則內容一定不同——
      `telegram_bot.send_message` 會略過 10 分鐘內內容完全相同的訊息，重複段落會被吞掉。
      cont 由呼叫端帶入報告種類、版本與日期：規則版與 AI 版相隔不到 10 分鐘送出時，
      兩份報告的續段即使文字相同也不會被當成重複（第 2 輪審查）。cont 須已是 HTML 安全的文字。
    - 段落整段放得進下一則就整段移過去；連下一則也放不下（超長段落）時，先填滿目前這則再接著切，
      不會出現只有標頭或只有續號加空行的一則（只有原文連續空白超過一則容量時才可能）。
    - 不在一個看得到的字中間切（見 `_clusters`），CRLF（`\\r\\n`） 也不拆開。例外：escape 後超過 limit 一半的單一字素
      （例如一個字母後面接上千個組合記號，正常報告不會出現）改成逐碼點切，每個碼點各自 escape（第 3 輪審查）。
    - 最後一段預留結尾的空間：不會出現只有標頭、只有續號或只有結尾的一則（第 3 輪審查）。
    保證（標頭＋換行、續號與結尾都不超過 limit 一半，否則丟 ValueError；回傳前逐則再驗一次長度，
    超過就丟 ValueError——呼叫端在登記發送權之前切段，所以不會佔住發送權）：
    - 每則 `_tg_len` ≤ limit；
    - 字元參照完整；
    - 去掉第 1 則的標頭＋兩個換行、第 2 則起的續號一行、最後一則的結尾後，
      各則 unescape 接起來與「去掉結尾空白的原文」逐字相同（中間的空白、空行都保留）。
    """
    import html as _h

    def label(n):
        return f"（{cont}續 {n}）\n"
    first = head + "\n\n"
    if max(_tg_len(first), _tg_len(label(9999))) + _tg_len(tail) > limit // 2:
        raise ValueError("報告標頭、續號或結尾過長")
    parts = []
    cur, cur_n, has_text = first, _tg_len(first), False

    def flush():
        nonlocal cur, cur_n, has_text
        parts.append(cur)
        cur = label(len(parts) + 1)
        cur_n, has_text = _tg_len(cur), False

    paras = raw.rstrip().split("\n")           # 結尾空白去掉：否則最後的換行可能單獨擠成一則「（續 N）」
    cap, tail_n = limit // 2, _tg_len(tail)
    for k, para in enumerate(paras):
        last_para = k == len(paras) - 1
        crlf = not last_para and para.endswith("\r")
        units = []
        for c in _clusters(para[:-1] if crlf else para):
            e = _h.escape(c, quote=False)
            # 單一字素 escape 後超過 limit 一半：退回逐碼點（否則可能連空白的一則都放不下）
            units.extend([e] if _tg_len(e) <= cap else [_h.escape(x, quote=False) for x in c])
        if not last_para:
            units.append("\r\n" if crlf else "\n")
        lens = [_tg_len(u) for u in units]
        need = sum(lens) + (tail_n if last_para else 0)
        # 整段（最後一段連同結尾）放得進下一則就整段移過去（段落不拆開）；目前這則還沒有實際文字
        # （只有空行）時不移，免得留下一則只有續號加空行的訊息
        if has_text and cur_n + need > limit and _tg_len(label(len(parts) + 2)) + need <= limit:
            flush()
        for j, (u, n) in enumerate(zip(units, lens)):
            reserve = tail_n if last_para and j == len(units) - 1 else 0   # 最後一個單位連同結尾一起放
            if cur_n + n + reserve > limit:
                flush()
            cur += u; cur_n += n
            has_text = has_text or not u.isspace()
    if cur_n + tail_n > limit:
        flush()
    parts.append(cur + tail)
    if any(_tg_len(p) > limit for p in parts):           # 例如續號到五位數以上：寧可不送，也不送出會被拒收的訊息
        raise ValueError("報告切段後仍有一則超過上限")
    return parts


_REPORT_GATE_TTL = 2 * 86400


def _report_gate_key(kind: str, date_str, src) -> str:
    """報告發送權的業務鍵，與舊版 claim_notice 相同（承接上線當天舊版已登記的列）。"""
    return f"report_tg:{kind}:{date_str}:{src}"


def _report_version(parts: list) -> str:
    """報告版本＝整份切段結果的 sha256 前 12 碼（W10b 設計 3.2）。"""
    import hashlib
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:12]


_REPORT_DB_RETRIES = 3          # 資料庫錯誤時最多再試 3 次（退避 1、2、4 秒），截止時間一到就不再試
_REPORT_DB_ATTEMPT_SEC = 20.0   # 第 5 輪複審 #1：報告閘門每次資料庫嘗試，呼叫端最多等幾秒（且不超過推播期限）


def _report_db_call(kind: str, date_str, attempt, on_late=None) -> str:
    """第 5 輪複審 #1：在背景執行緒跑一次 attempt()，呼叫端最多等 min(距推播期限, _REPORT_DB_ATTEMPT_SEC) 秒——
    涵蓋卡在取得連線、執行查詢或等提交回應。執行緒內另設 statement_timeout（只影響這個執行緒的交易）。
    逾時：已過期限回 "expired_unclear"，否則回 "hung"（兩者都是「結果不明」：交易之後仍可能提交）。
    被放棄的嘗試之後才完成（交易延遲提交）時，在那個背景執行緒呼叫 on_late(結果)；attempt 拋出的例外照樣拋給呼叫端。"""
    left = _report_seconds_left(kind, date_str)
    wait = max(0.01, min(left, _REPORT_DB_ATTEMPT_SEC))
    box, lock = {}, threading.Lock()

    def run():
        try:
            from state_store import statement_timeout
            with statement_timeout(max(1, int(wait * 1000))):
                v, exc = attempt(), None
        except BaseException as e:      # noqa: B036 —— 交給呼叫端重新拋出（含模擬程序中止的測試例外）
            v, exc = None, e
        with lock:
            box["v"], box["exc"] = v, exc
            late = box.get("abandoned", False)
        if not late:
            return
        if exc is not None:
            logger.warning(f"[報告] {kind} {date_str} 已放棄等待的資料庫嘗試之後以例外結束：{exc}")
        elif on_late is not None:
            try:
                on_late(v)
            except Exception as e:
                logger.warning(f"[報告] {kind} {date_str} 延遲完成的資料庫嘗試善後失敗：{e}")
    th = threading.Thread(target=run, name=f"report-db:{kind}:{date_str}", daemon=True)
    th.start()
    th.join(wait)
    with lock:
        hung = "v" not in box
        if hung:
            box["abandoned"] = True
    if hung:
        logger.error(f"[報告] {kind} {date_str} 資料庫超過 {wait:g} 秒沒有回應，結果不明，放棄等待（不推播）")
        return "expired_unclear" if _past_deadline(kind, date_str) else "hung"
    if box["exc"] is not None:
        raise box["exc"]
    return box["v"]


def _report_db_retry(kind: str, date_str, attempt, on_late=None) -> str:
    """attempt() 回 "ok"／"taken"／"error"。"error" 時在推播期限前退避重試，最多 _REPORT_DB_RETRIES 次（12/06 複審 #1）。
    第 2 輪複審 #1：第一次嘗試前、每次退避醒來後都重查期限；已過期回 "expired"（不再嘗試取得發送權）。
    第 3 輪複審 #2：之前已有嘗試回過 "error"（Postgres 可能其實已提交）才因期限停下時，回 "expired_unclear"，
    呼叫端要查回自己的閘門並告警（_report_unclear_expired）。
    第 5 輪複審 #1：每次嘗試都經 _report_db_call（呼叫端等待有上限）；卡住回 "hung" 或 "expired_unclear"，不再重試
    （結果不明，交易之後仍可能提交）；延遲提交由 on_late 善後。"""
    if _past_deadline(kind, date_str):
        return "expired"
    st = _report_db_call(kind, date_str, attempt, on_late)
    for i in range(_REPORT_DB_RETRIES):
        if st != "error":
            break
        logger.warning(f"[報告] {kind} {date_str} 資料庫錯誤，{2 ** i} 秒後重試（第 {i + 1} 次）")
        _time.sleep(2 ** i)
        if _past_deadline(kind, date_str):
            return "expired_unclear"
        st = _report_db_call(kind, date_str, attempt, on_late)
    return st


def _report_late_commit(kind: str, date_str, src, key: str, holder: str, result) -> None:
    """第 5 輪複審 #1：呼叫端已放棄等待的取得發送權之後才完成（交易延遲提交）。報告這次已決定不推播、也已告警；
    提交成功（自己持有閘門）就把自己的閘門條件式標成 expired，之後同一份報告取不到發送權、重試排程也不補送。
    只記錄，不再告警（避免洗版）。在背景執行緒執行。"""
    if result != "ok":
        logger.warning(f"[報告] {kind} {date_str}（{src}）延遲完成的取得發送權結果為 {result}，不需善後")
        return
    from state_store import store
    ok = store.gate_set(key, "expired", holder=holder)
    logger.warning(f"[報告] {kind} {date_str}（{src}）取得發送權的交易延遲提交；報告不推播，閘門"
                   + ("已標成 expired" if ok else "標成 expired 失敗（仍不推播）"))


def _report_unclear_expired(kind: str, date_str, src, key: str, holder: Optional[str], hung: bool = False) -> None:
    """第 3 輪複審 #2：資料庫錯誤（結果不明，可能已提交）後重試時跨過推播期限。報告不推播（已存檔）；
    查回閘門：是自己的且尚未傳輸 → 條件式（比對 holder）標成 expired；別人持有 → 由對方負責，只記錄；
    沒有登記或資料庫仍不可用 → 照樣通知站主（_alert_once 去重失敗時仍會發送，不依賴資料庫）。
    holder=None 表示還沒走到取得發送權（例如快照寫入失敗），直接通知。
    第 5 輪複審 #1：hung=True 表示資料庫嘗試卡住（尚未到期限）——同樣結果不明，為避免重複不推播並告警。"""
    from state_store import store
    label = _REPORT_LABEL.get(kind, kind)
    note = ""
    if holder is not None:
        # 第 4 輪複審 #2：資料庫可能卡住（查詢掛住、不是立即報錯）——查回與標記都有時間上限，逾時視同資料庫不可用
        st, g = _bounded(lambda: store.gate_info(key), ("error", None), what="查回報告閘門")
        if st == "ok" and g and g.get("holder") != holder:
            logger.warning(f"[報告] {kind} {date_str}（{src}）資料庫錯誤後跨過期限；發送權由其他實例持有，交由對方處理")
            return
        if st == "ok" and g and g.get("transmit") in ("not_started", "started"):
            ok = _bounded(lambda: store.gate_set(key, "expired", holder=holder), False, what="閘門標成過期")
            note = "（發送權已登記，已標成過期）" if ok else "（發送權已登記，但標成過期失敗）"
        elif st == "error":
            note = "（資料庫仍無法使用，無法確認登記狀態）"
    why = (f"資料庫超過 {_REPORT_DB_ATTEMPT_SEC:g} 秒沒有回應，取得發送權的結果不明（為避免重複推送）" if hung
           else "資料庫結果不明（重試中）且已超過推播期限")
    logger.error(f"[報告] {kind} {date_str}（{src}）{why}，不推播（報告已存檔）{note}")
    _alert_owner_bounded(f"report_unclear_expired:{key}",
                         f"{label}報告（{date_str}）已存檔，但沒有推播 Telegram：{why}{note}。"
                         f"完整內容請看網站每日報告頁。", "warning", ttl_sec=_REPORT_GATE_TTL)


def _report_expired_after_claim(kind: str, date_str, src, key: str, holder: Optional[str] = None) -> None:
    """取得發送權後、呼叫 Telegram 前發現已過推播期限：不送（存檔照常），閘門標成 expired，記錄原因並通知站主。
    第 3 輪複審 #3：只改自己持有的閘門（比對 holder）並檢查結果；閘門已不是自己的就只記錄、不告警。"""
    from state_store import store
    label = _REPORT_LABEL.get(kind, kind)
    # 第 5 輪複審 #1：首發路徑上的閘門操作也有等待上限（資料庫卡住時仍往下走到站主告警）
    if not _bounded(lambda: store.gate_set(key, "expired", holder=holder), False, timeout=_REPORT_DB_ATTEMPT_SEC,
                    what="閘門標成過期"):
        st, g = _bounded(lambda: store.gate_info(key), ("error", None), timeout=_REPORT_DB_ATTEMPT_SEC, what="查回報告閘門")
        if st == "ok" and g and holder is not None and g.get("holder") != holder:
            logger.warning(f"[報告] {kind} {date_str}（{src}）已過推播期限；閘門已不是本次持有，不改、不告警")
            return
        logger.warning(f"[報告] {kind} {date_str}（{src}）閘門標成 expired 失敗（{st}），仍不推播")
    logger.warning(f"[報告] {kind} {date_str}（{src}）取得發送權時已過推播期限，不推播（報告已存檔）")
    _alert_owner_bounded(f"report_expired:{key}", f"{label}報告（{date_str}）準備推播時已過推播期限，這次沒有推播 Telegram；"
                         f"完整內容請看網站每日報告頁。", "warning", ttl_sec=_REPORT_GATE_TTL)


def _report_gate_error_alert(kind: str, date_str, src) -> None:
    """重試後仍無法登記發送權：降級為不推播（fail-closed，避免重複），通知站主。"""
    label = _REPORT_LABEL.get(kind, kind)
    logger.error(f"[報告] {kind} {date_str}（{src}）重試後仍無法登記發送權（資料庫錯誤），這份報告不推播")
    _alert_owner_bounded(f"report_gate_err:{kind}:{date_str}",
                         f"{label}報告（{date_str}）因資料庫錯誤（已重試 {_REPORT_DB_RETRIES} 次）無法登記發送權，這次沒有推播 Telegram"
                         f"（避免重複推送）。報告內容仍可在網站每日報告頁查看。", "warning", ttl_sec=3600)


def _push_report_tg(kind: str, rep, budget_until=None) -> bool:
    """把盤前／盤後報告推給站主 Telegram。同一天同一版本（AI／規則）只推一次（跨實例去重）。

    2026-12-06 W10b 第 1 步（站主核准 OD-1206-01 (a)，設計 v0.4 §3.6）：發送權改用嚴格閘門
    （store.claim_gate）——資料庫錯誤時不送並告警；撤銷只撤自己的、且只在還沒開始傳輸時撤。
    W10b 第 2 步：REPORT_DELIVERY_LEDGER=1 時改走逐段投遞帳本（_report_ledger_start），
    確定沒送出的段落由 job_report_delivery_retry 補送；可能已送出的（unknown）不自動重送。
    budget_until（time.time() 秒數）只對帳本路徑有效：重試排程從存檔補建時沿用整輪的時間預算（第 2 輪複審 #3）。"""
    try:
        if not rep or not str(rep.get("narrative") or "").strip():     # 全空白也不送（2026-12-06 W10a）
            return False
        import html as _h
        import uuid
        import telegram_bot
        from state_store import store
        chat = str(getattr(telegram_bot, "TELEGRAM_CHAT_ID", "") or "")
        if not chat.strip() or not getattr(telegram_bot, "TELEGRAM_BOT_TOKEN", ""):
            return False
        src = rep.get("narrative_source")
        date_str = rep.get("date")
        label = _REPORT_LABEL.get(kind, kind)
        tag = "AI 整理" if src == "ai" else "規則版摘要（AI 暫時無法使用，稍後若有 AI 版會再推一次）"
        head = f"📰 <b>{label}市場報告 {_h.escape(str(date_str or ''))}</b>\n<i>{_h.escape(tag)}</i>"
        tail = "\n\n完整數據：taiwan-signal.onrender.com 每日報告頁"
        cont = f"{label}{'AI' if src == 'ai' else '規則'}版 {_h.escape(str(date_str or ''))}｜"
        parts = _split_report(head, str(rep["narrative"]), tail, cont=cont)   # 先切好再登記：切段失敗不會佔住發送權
        version = _report_version(parts)
        if _report_ledger_on():
            import delivery
            return _report_ledger_start(budget_until=budget_until, snap={
                "kind": kind, "date": date_str, "src": src, "version": version, "raw": str(rep["narrative"]),
                "head": head, "tail": tail, "cont": cont, "parts": parts,
                # 收件人一定明確給站主本人：deliver 沒拿到收件人會改用訊號收件人名單（頻道、訂閱者），報告會被外送
                "recipients": [{"recipient_key": delivery.normalize_chat(chat), "roles": ["owner"]}]})
        key = _report_gate_key(kind, date_str, src)
        holder = uuid.uuid4().hex
        # 12/06 複審 #1：取得發送權與「已開始傳輸」同一個交易寫入；資料庫短暫錯誤時在截止前有上限地退避重試
        # 第 5 輪複審 #1：每次嘗試的等待有上限；卡住（結果不明）就不推播、告警，延遲提交由 _report_late_commit 善後
        st = _report_db_retry(kind, date_str, lambda: store.claim_gate(key, _REPORT_GATE_TTL, holder, "legacy", version,
                                                                         transmit="started"),
                              on_late=lambda v: _report_late_commit(kind, date_str, src, key, holder, v))
        if st == "expired":
            logger.warning(f"[報告] {kind} {date_str}（{src}）已過推播期限，不推播（報告已存檔）")
            return False
        if st in ("expired_unclear", "hung"):
            _report_unclear_expired(kind, date_str, src, key, holder, hung=(st == "hung"))
            return False
        if st == "error":
            _report_gate_error_alert(kind, date_str, src)
            return False
        if st != "ok":
            return False
        failed, sent, cut = 0, 0, None
        # 第 4 輪複審 #1：傳給傳輸層的期限是由報告日期＋場次直接算出的固定 epoch（盤前＝報告日 13:30、
        # 盤後＝隔天 00:00），不再用「剩餘秒數＋稍後才讀的 time.time()」換算（兩次讀鐘之間暫停會讓期限往後移）
        deadline = _report_deadline_ts(kind, date_str)
        for i, t in enumerate(parts):
            # 第 3 輪複審 #1：每一段送出前查期限，並把期限交給傳輸層（去重查詢後、每次 HTTP 嘗試前、退避醒來後都查）
            if _past_deadline(kind, date_str):
                cut = i
                break
            info = {}
            if telegram_bot.send_message(chat, t, deadline_ts=deadline, outcome=info):
                sent += 1
                continue
            # 第 4 輪複審 #3：傳輸層因期限停下（含 429 等待會跨過期限而提前回 False）＝截止截斷，不是一般失敗
            if info.get("deadline_cut") and not info.get("http_attempts"):
                cut = i                                   # 這段一次 HTTP 都沒打：不算失敗
                break
            failed += 1
            if info.get("deadline_cut") or _past_deadline(kind, date_str):   # 這段因期限中止（或失敗時已過期）：後面的都不送
                cut = i
                break
        if cut == 0 and sent == 0 and failed == 0:     # 一段都還沒嘗試就過期（DB 等待可能跨過期限）
            _report_expired_after_claim(kind, date_str, src, key, holder)
            return False
        _bounded(lambda: store.gate_set(key, "done", holder=holder), False, timeout=_REPORT_DB_ATTEMPT_SEC,
                 what="閘門標成已完成")
        if cut is not None:
            left_n = len(parts) - sent
            logger.warning(f"[報告] {kind} {date_str}（{src}）推播途中超過推播期限：確認送達 {sent}/{len(parts)} 則，其餘停送或未確認送達")
            # 第 4 輪複審 #3：其餘段落含「已打出 HTTP 但逾時／失敗」的，Telegram 可能其實已收到，只能說未確認送達
            _alert_once(f"report_tg_cut:{key}",
                        f"{label}報告（{date_str}）推播途中超過推播期限：確認送達 {sent}/{len(parts)} 則，其餘 {left_n} 則未確認送達"
                        f"（期限到就停送，不會自動補送）；完整內容請看網站每日報告頁。", "warning", ttl_sec=_REPORT_GATE_TTL)
            return False
        ok = failed == 0
        logger.info(f"[報告] {kind} {date_str}（{src}）已推播站主 Telegram：{'成功' if ok else f'{failed}/{len(parts)} 則失敗'}")
        if not ok:
            _alert_once(f"report_tg_fail:{key}",
                        f"{label}報告（{date_str}）推播 Telegram 有 {failed}/{len(parts)} 則失敗。舊路徑不會自動重送"
                        f"（無法確定對方是否已收到）；請到網站每日報告頁查看完整內容。", "warning", ttl_sec=_REPORT_GATE_TTL)
        return ok
    except Exception as e:
        logger.warning(f"_push_report_tg({kind}): {e}")
        return False


# ───────── 站主報告逐段投遞帳本（W10b 第 2 步；設計 v0.4 §3；REPORT_DELIVERY_LEDGER=1 才啟用）─────────
_REPORT_SCHED_MIN = {"premarket": 8 * 60 + 35, "postmarket": 21 * 60 + 35}


def _report_ledger_on() -> bool:
    """新路徑開關。所有實例都換成嚴格閘門版（第 1 步）之後才可設 REPORT_DELIVERY_LEDGER=1（設計 3.6）。"""
    return os.environ.get("REPORT_DELIVERY_LEDGER", "").strip() == "1"


def _build_report_for_push(kind: str):
    """排程、開機補發、AI 重試：產生「之後要推播」的報告。帳本路徑啟用時在 reports.push_intent() 內產生（每版另存副本）。"""
    import reports
    ctx = getattr(reports, "push_intent", None)
    if ctx is None or not _report_ledger_on():
        return reports.build_report(kind)
    with ctx():
        return reports.build_report(kind)


def _report_snap_key(kind: str, date_str, src, version) -> str:
    return f"{date_str}:{kind}:{src}:v{version}"


def _report_seg_no(subject_key: str) -> int:
    try:
        return int(str(subject_key).rsplit(":p", 1)[1].split("of", 1)[0])
    except (IndexError, ValueError):
        return 0


def _report_ledger_items(snap: dict) -> list:
    parts, ver = snap["parts"], snap["version"]
    n = len(parts)
    return [{"occurrence_key": f"{snap['date']}:{snap['kind']}", "message_kind": f"report_{snap['kind']}",
             "subject_key": f"{snap['src']}:v{ver}:p{i}of{n}", "recipient": rc, "body": body,
             "ref": _report_snap_key(snap["kind"], snap["date"], snap["src"], ver)}
            for rc in snap["recipients"] for i, body in enumerate(parts, 1)]


def _report_ledger_plan(snap: dict, gate_key: str) -> int:
    """補建用（閘門已在、段落不在）：依快照把全部段落寫成 pending，並在同一個交易內把閘門標成 started。失敗丟例外。"""
    import delivery
    from state_store import store
    ver = snap["version"]
    items = _report_ledger_items(snap)

    def mark(conn):
        if not store.gate_set(gate_key, "started", version=ver, conn=conn):
            raise RuntimeError("報告閘門已不是這個版本")
    return delivery.plan_batch(items, extra=mark)


def _report_ledger_start(snap: dict, budget_until=None) -> bool:
    """帳本路徑首發：①寫不可變投遞快照 ②取得嚴格閘門（path=ledger，記下版本）③批次登記全部段落並把閘門標成 started
    ④依序逐段送出。①～③任一步失敗整份不送（fail-closed）並告警。
    12/06 複審 #1：②③是同一個交易（claim_gate 的 transmit="started"＋extra 寫入段落），資料庫錯誤時整個回滾、
    在截止前有上限地退避重試；①的快照寫入同樣重試。
    與設計的差異：快照在取得閘門「之前」寫（設計是與批次登記同一交易）。快照以版本為鍵、不可變，提早寫只會多留一份
    沒用到的快照，卻讓「取得閘門後、批次登記前中止」也能從快照補建。"""
    import json
    import uuid
    import delivery
    from state_store import store
    kind, date_str, src, ver = snap["kind"], snap["date"], snap["src"], snap["version"]
    label = _REPORT_LABEL.get(kind, kind)
    key = _report_gate_key(kind, date_str, src)
    sk = _report_snap_key(kind, date_str, src, ver)
    box = {}

    def write_snapshot():
        try:
            delivery.save_snapshot(sk, json.dumps(snap, ensure_ascii=False))
            stored = delivery.get_snapshot(sk)      # 已有同版本快照就用原本那份（收件人以首次為準）
            box["snap"] = json.loads(stored) if stored else None
            return "ok" if box["snap"] else "error"
        except Exception as e:
            logger.error(f"[報告] {kind} {date_str}（{src}）投遞快照寫入失敗：{e}")
            return "error"
    st = _report_db_retry(kind, date_str, write_snapshot)
    if st == "expired":
        logger.warning(f"[報告] {kind} {date_str}（{src}）已過推播期限，不推播（報告已存檔）")
        return False
    if st in ("expired_unclear", "hung"):           # 還沒取得發送權：直接通知站主（第 3 輪複審 #2、第 5 輪 #1）
        _report_unclear_expired(kind, date_str, src, key, None, hung=(st == "hung"))
        return False
    if st != "ok":
        _alert_once(f"report_ledger_fail:{key}", f"{label}報告（{date_str}）無法寫入投遞快照（資料庫錯誤），這次沒有推播 Telegram。"
                    f"報告內容仍可在網站每日報告頁查看。", "warning", ttl_sec=3600)
        return False
    snap = box["snap"]
    items = _report_ledger_items(snap)
    holder = uuid.uuid4().hex

    def claim():
        try:
            delivery.ensure_table()                 # DDL 不放進取得發送權的交易，但同樣在重試包裝內（第 2 輪複審 #5）
        except Exception as e:
            logger.warning(f"[報告] 投遞帳本表檢查失敗：{e}")
            return "error"
        # 同一個 holder 重試時（Postgres 提交結果不明），claim_gate 會冪等重取並補寫段落（第 2 輪複審 #2）
        return store.claim_gate(key, _REPORT_GATE_TTL, holder, "ledger", ver, transmit="started",
                                extra=lambda conn: delivery.insert_items(conn, items))
    st = _report_db_retry(kind, date_str, claim, on_late=lambda v: _report_late_commit(kind, date_str, src, key, holder, v))
    if st == "expired":
        logger.warning(f"[報告] {kind} {date_str}（{src}）已過推播期限，不推播（報告已存檔）")
        return False
    if st in ("expired_unclear", "hung"):           # 第 3 輪複審 #2：可能已提交的自己的閘門標 expired，並告警
        _report_unclear_expired(kind, date_str, src, key, holder, hung=(st == "hung"))
        return False
    if st == "error":                               # 整個交易回滾：沒有閘門、也沒有段落，一則都沒送
        _report_gate_error_alert(kind, date_str, src)
        return False
    if st != "ok":
        return False
    if budget_until is None:
        budget_until = _time.time() + _REPORT_RUN_BUDGET_SEC
    return _report_ledger_process(kind, date_str, src, ver, budget_until=budget_until)["complete"]


def _report_gap(kind: str, date_str, row: dict, n: int, status: str) -> None:
    """某一段 unknown／rejected：不自動重送，寫一筆站主可見事件（後面的段落照送，事件註明可能缺漏）。"""
    label = _REPORT_LABEL.get(kind, kind)
    no = _report_seg_no(row["subject_key"])
    why = "被 Telegram 拒收" if status == "rejected" else "結果不確定（可能已送出）"
    err = f"（{row.get('error')}）" if row.get("error") else ""
    _alert_once(f"report_seg:{row['occurrence_key']}:{row['subject_key']}:{status}",
                f"{label}報告（{date_str}）第 {no}/{n} 段{why}{err}，不會自動重送；後面的段落照送，第 {no} 段可能缺漏。"
                f"確定沒收到再到站主頁「站主報告未完成段落」按補送。", "warning", ttl_sec=_REPORT_GATE_TTL)


_REPORT_RUN_BUDGET_SEC = 300    # 帳本投遞單輪時間預算（首發或重試排程一輪），用完的段落留到下一輪（第 2 輪複審 #3）


def _report_ledger_process(kind: str, date_str, src, version, sender=None, budget_until=None) -> dict:
    """依段落順序處理閘門綁定版本的 pending／retryable（設計 3.4）：
    · 一律用帳本存的原始本文與收件人重送，不重算報告；
    · 遇到第一段送不出去（retryable、正在送）就停下，後面的留在 pending，避免站主先收到後半段；
    · unknown／rejected 不自動重送，後面的照送並寫事件；同一段有 accepted 的手動補送列就算完成，
      有 sending／unknown／rejected 的補送列也不自動送（手動補送與自動重試共用同一段的發送權）。
    每段都到最終狀態後把閘門標成 done。回傳摘要（complete＝每段都 accepted）。
    第 2 輪複審 #1／#3：每段送出前查推播期限與本輪時間預算（budget_until，time.time() 秒數）；
    deliver 內 429／連線退避的等待也不得超過兩者，超過就停下、留到下一輪（過期的由重試排程記成事件）。"""
    import delivery
    from state_store import store
    occ, mk = f"{date_str}:{kind}", f"report_{kind}"
    prefix = f"{src}:v{version}:p"
    rows = delivery.rows_for(occ, mk)
    segs = sorted((r for r in rows if not r.get("resend_of") and str(r["subject_key"]).startswith(prefix)),
                  key=lambda r: (_report_seg_no(r["subject_key"]), r["recipient_key"]))
    resends = {}
    for r in rows:
        if r.get("resend_of"):
            resends.setdefault(r["resend_of"], []).append(r["status"])
    out = {"total": len(segs), "accepted": 0, "sent": 0, "gaps": [], "stopped_at": None, "complete": False}
    if not segs:
        return out
    n = max(_report_seg_no(r["subject_key"]) for r in segs)
    base = sender or delivery.send_once_report
    wire = []

    def counted(*a):                                         # 只有真的傳輸才算「本次送出」（搶不到發送權時不會呼叫）
        wire.append(1)
        return base(*a)
    deadline = _report_deadline_ts(kind, date_str)
    for r in segs:
        no, rs = _report_seg_no(r["subject_key"]), resends.get(r["id"], [])
        if r["status"] == "accepted" or "accepted" in rs:
            out["accepted"] += 1
            continue
        if r["status"] == "sending" or "sending" in rs:
            out["stopped_at"] = no                           # 另一方正在送這一段：下次再看
            break
        bad = r["status"] if r["status"] in ("unknown", "rejected") else next((s for s in rs if s in ("unknown", "rejected")), None)
        if bad:
            _report_gap(kind, date_str, r, n, bad)
            out["gaps"].append(no)
            continue
        left = _report_seconds_left(kind, date_str)
        if left <= 0 or (budget_until is not None and _time.time() >= budget_until):
            out["stopped_at"], out["reason"] = no, ("expired" if left <= 0 else "budget")
            break
        # 第 4 輪複審 #1：期限用報告日期＋場次算出的固定 epoch，不用「剩餘秒數＋稍後讀的時鐘」換算
        until = deadline if budget_until is None else min(budget_until, deadline)
        roles = [x for x in str(r.get("roles") or "").split(",") if x]
        try:
            before = len(wire)
            # deliver 內部以條件式 UPDATE（pending／retryable → sending）搶這一段；搶不到（例如手動補送已拿走）就不傳輸
            res = delivery.deliver(occ, mk, r["subject_key"], r["body"], [{"recipient_key": r["recipient_key"], "roles": roles}],
                                   ref=r.get("ref"), sender=counted, deadline_ts=until)
            st = res["by_recipient"].get(r["recipient_key"])
        except Exception as e:                               # 送出前（_claim）或送出後（_finish）資料庫失敗：這段與後面的留待重試
            logger.warning(f"[報告] {kind} {date_str} 第 {no} 段投遞中斷（資料庫）：{e}")
            out["stopped_at"] = no
            break
        if st == "accepted":
            out["accepted"] += 1
            out["sent"] += 1 if len(wire) > before else 0
            continue
        if st in ("unknown", "rejected"):
            _report_gap(kind, date_str, dict(r, status=st, error=None), n, st)
            out["gaps"].append(no)
            continue
        out["stopped_at"] = no                               # retryable／pending：依序停下
        break
    out["complete"] = out["stopped_at"] is None and out["accepted"] == out["total"]
    if out["stopped_at"] is None:
        store.gate_set(_report_gate_key(kind, date_str, src), "done", version=version)
    logger.info(f"[報告] {kind} {date_str}（{src}）逐段投遞：{out['accepted']}/{out['total']} 段已送達，本次送出 {out['sent']} 段"
                + (f"，第 {out['gaps']} 段不確定或被拒" if out["gaps"] else "")
                + (f"，停在第 {out['stopped_at']} 段待重試" if out["stopped_at"] else ""))
    return out


def _report_window(kind: str, date_str) -> str:
    """early（今天還沒到排程時間）／open（可推播）／expired（已過推播期限，沿用 _past_deadline：盤前 13:30、盤後當日 24:00）。"""
    if _past_deadline(kind, date_str):
        return "expired"
    now = datetime.now(TZ_TAIPEI)
    if now.strftime("%Y-%m-%d") != date_str or now.hour * 60 + now.minute < _REPORT_SCHED_MIN.get(kind, 0):
        return "early"
    return "open"


def _report_retry_one(kind: str, date_str, src, can_send: bool = True, budget_until=None) -> str:
    """重試排程對一份報告（日期＋種類＋版本來源）做的事。回傳簡短結果（日誌與測試用）。"""
    import json
    import delivery
    import reports
    from state_store import store
    win = _report_window(kind, date_str)
    if win == "early":
        return "early"
    label = _REPORT_LABEL.get(kind, kind)
    key = _report_gate_key(kind, date_str, src)
    st, g = store.gate_info(key)
    if st == "error":
        return "db_error"
    if st == "missing":
        if win != "open" or not can_send:
            return "none"
        raw = delivery.get_snapshot(reports.saved_copy_key(kind, date_str, src))
        if not raw:
            return "none"
        # 報告已存檔、還沒取得發送權就中止：從不可變副本補建（內容取自存檔，不重算報告）
        logger.warning(f"[報告] {kind} {date_str}（{src}）已存檔但沒有投遞紀錄，從存檔副本補建後送出")
        if budget_until is not None and _time.time() >= budget_until:
            return "budget"
        return "rebuilt" if _push_report_tg(kind, json.loads(raw), budget_until=budget_until) else "rebuilt_incomplete"
    if g.get("path") != "ledger":
        return "legacy"                     # 舊路徑（含舊版 claim_notice）：一律視為已嘗試送出，不自動補送
    if g.get("transmit") in ("done", "expired"):
        return g["transmit"]
    ver = g.get("version")
    occ, mk = f"{date_str}:{kind}", f"report_{kind}"
    rows = delivery.rows_for(occ, mk)
    prefix = f"{src}:v{ver}:p"
    mine = [r for r in rows if not r.get("resend_of") and str(r["subject_key"]).startswith(prefix)]
    orphans = sorted({str(r["subject_key"]).split(":p")[0] for r in rows if not r.get("resend_of")
                      and str(r["subject_key"]).startswith(f"{src}:v") and not str(r["subject_key"]).startswith(prefix)})
    if orphans:                              # 只送閘門綁定的版本；其他版本留下的列不送（不新舊混送）
        _alert_once(f"report_orphan:{occ}:{src}", f"{label}報告（{date_str}）帳本裡有不屬於目前版本的段落（{'、'.join(orphans)}），"
                    f"不會自動送出；必要時到站主頁確認後補送。", "warning", ttl_sec=_REPORT_GATE_TTL)
    if win == "expired":
        done_ids = {r["resend_of"] for r in rows if r.get("resend_of") and r["status"] == "accepted"}
        left = [r for r in mine if r["status"] != "accepted" and r["id"] not in done_ids]
        if left or not mine:
            _alert_once(f"report_expired:{key}", f"{label}報告（{date_str}）已過推播期限，仍有"
                        f"{f' {len(left)} 段' if mine else '整份'}沒有確認送達，不再自動補送；完整內容請看網站每日報告頁。",
                        "warning", ttl_sec=_REPORT_GATE_TTL)
        store.gate_set(key, "expired" if (left or not mine) else "done", version=ver)
        return "expired"
    if not can_send:
        return "closed"
    if not mine:                             # 取得閘門後、批次登記前中止：從不可變快照補建
        raw = delivery.get_snapshot(_report_snap_key(kind, date_str, src, ver))
        if not raw:
            _alert_once(f"report_ledger_fail:{key}", f"{label}報告（{date_str}）找不到投遞快照，無法補建，這份報告沒有送出。",
                        "warning", ttl_sec=_REPORT_GATE_TTL)
            return "no_snapshot"
        try:
            _report_ledger_plan(json.loads(raw), key)
        except Exception as e:
            logger.warning(f"[報告] {kind} {date_str}（{src}）補建投遞清單失敗：{e}")
            return "plan_failed"
    if budget_until is not None and _time.time() >= budget_until:
        return "budget"                     # 本輪時間用完：留到下一輪
    res = _report_ledger_process(kind, date_str, src, ver, budget_until=budget_until)
    return "complete" if res["complete"] else ("final" if res["stopped_at"] is None else "partial")


def job_report_delivery_retry():
    """W10b 投遞重試排程（每 10 分鐘，設計 v0.4 §3.4）。REPORT_DELIVERY_LEDGER 沒開時什麼都不做。
    每次：① 單獨跑 delivery.sweep_stale(category="report")（報告列 sending 超過 10 分鐘轉 unknown）② 今天的報告：補建帳本、依序補送
    pending／retryable ③ 今天與昨天過期仍未送完的，記成站主可見事件（盤後報告的期限是當日 24:00，隔天 00:00 那一輪才看得到）。
    休市日不送。"""
    if not _report_ledger_on():
        return {"skipped": "off"}
    try:
        import delivery
        delivery.sweep_stale(category="report")       # 12/06 複審 #5：只掃報告列，不動正式訊號
        budget_until = _time.time() + _REPORT_RUN_BUDGET_SEC     # 第 2 輪複審 #3：整輪最多 5 分鐘，避免跨到下一輪
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        can_send = not _tw_market_closed_today()
        out = {}
        for day in ((now - timedelta(days=1)).strftime("%Y-%m-%d"), today):
            for kind in ("premarket", "postmarket"):
                for src in ("rule", "ai"):
                    out[f"{day}:{kind}:{src}"] = _report_retry_one(kind, day, src, can_send=can_send and day == today,
                                                                   budget_until=budget_until)
        busy = {k: v for k, v in out.items() if v not in ("early", "none", "done", "legacy", "expired", "closed")}
        if busy:
            logger.info(f"[報告] 投遞重試：{busy}")
        return out
    except Exception as e:
        logger.error(f"job_report_delivery_retry: {e}", exc_info=True)
        _job_failed("job_report_delivery_retry", e)
        return {"error": type(e).__name__}


def _schedule_report_ai_retry(kind: str, rep, attempt: int, base=None) -> None:
    """排 AI 重試，並把「這份報告最後是不是 AI 版」回報給連續失敗告警（2026-12-17 站主核准：
    12/15～12/17 連 5 份規則版都沒有告警）。AI 版＝成功；規則版且不再重試（次數用完、太接近期限、沒有可用的 AI）＝失敗；
    已排下一次重試的先不計。"""
    scheduled = _schedule_report_ai_retry_inner(kind, rep, attempt, base)
    try:
        src = (rep or {}).get("narrative_source")
        if src == "ai" or (src == "rule" and not scheduled):
            import source_watch
            _lbl = _REPORT_LABEL.get(kind, kind)
            source_watch.outcome("ai_report", src == "ai",
                                 "" if src == "ai" else f"{(rep or {}).get('date') or ''} {_lbl}報告重試後仍是規則版")
    except Exception as e:
        logger.warning(f"source_watch(ai_report): {type(e).__name__}")


def _schedule_report_ai_retry_inner(kind: str, rep, attempt: int, base=None) -> bool:
    """規則版時排下一次 AI 重試（有排回 True）。時間以第一次產生報告的時刻（base）加上 _REPORT_AI_RETRY_MIN 的分鐘數，
    不因每次 AI 撰寫耗時而越排越晚（12/16 Codex）；已錯過的時間點跳過，不連續補跑。"""
    try:
        import llm
        if not rep or rep.get("narrative_source") != "rule" or not llm.available():
            return
        plan = _REPORT_AI_RETRY_MIN.get(kind, (20, 40))
        if not SCHEDULER_OK:
            return
        now = datetime.now(TZ_TAIPEI)
        base = base or now
        while attempt < len(plan) and base + timedelta(minutes=plan[attempt]) <= now + timedelta(seconds=5):
            attempt += 1                                   # 這個時間點已過（上一次撰寫太久）→ 跳到下一個
        if attempt >= len(plan):
            return
        run_at = base + timedelta(minutes=plan[attempt])
        if run_at > _report_deadline_at(kind, rep.get("date"), now) - timedelta(minutes=_REPORT_AI_RETRY_GUARD_MIN):
            logger.info(f"[報告] {kind} 下次 AI 重試（{run_at:%H:%M}）太接近推播期限，不再重試，維持規則版")
            return
        scheduler.add_job(_report_ai_retry, "date", run_date=run_at,
                          args=(kind, rep.get("date"), attempt + 1, base.isoformat()),
                          id=f"report_ai_retry_{kind}", replace_existing=True, misfire_grace_time=600)
        logger.info(f"[報告] {kind} 目前為規則版，{run_at:%H:%M} 重試 AI（第 {attempt + 1} 次）")
        return True
    except Exception as e:
        logger.warning(f"_schedule_report_ai_retry: {e}")
    return False


def _report_ai_gave_up(kind: str, date_str, ok: bool, why: str) -> None:
    """重試路徑提早結束（沒有再呼叫 _schedule_report_ai_retry）時，照樣回報這份報告的最終結果（12/17 審查）。"""
    try:
        import source_watch
        source_watch.outcome("ai_report", ok, "" if ok else f"{date_str or ''} {_REPORT_LABEL.get(kind, kind)}報告{why}")
    except Exception as e:
        logger.warning(f"source_watch(ai_report): {type(e).__name__}")


def _report_ai_retry(kind: str, date_str, attempt: int, base_iso=None) -> None:
    reported = False
    try:
        import reports
        cur = reports.get_report(kind, date=date_str) if date_str else None
        if not cur or cur.get("narrative_source") != "rule":
            return                                    # 已經是 AI 版（或日期已換），不重做
        if datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d") != date_str or _past_deadline(kind, date_str):
            reported = True
            _report_ai_gave_up(kind, date_str, False, "到推播期限仍是規則版")
            return
        if _report_seconds_left(kind, date_str) < _REPORT_AI_RETRY_GUARD_MIN * 60:
            logger.info(f"[報告] {kind} AI 重試開始時離推播期限不到 {_REPORT_AI_RETRY_GUARD_MIN} 分鐘，略過")
            reported = True
            _report_ai_gave_up(kind, date_str, False, "到推播期限仍是規則版")
            return                                    # 12/16 Codex：排程延遲執行時，開始前再查一次期限
        rep = _build_report_for_push(kind)
        logger.info(f"[報告] {kind} AI 重試第 {attempt} 次：{(rep or {}).get('narrative_source')}")
        if _past_deadline(kind, date_str):               # AI 撰寫跨過截止：存檔但不推播、不再排重試
            logger.warning(f"[報告] {kind} AI 重試完成時已過推播期限，只存檔、不推播")
            reported = True
            _report_ai_gave_up(kind, date_str, (rep or {}).get("narrative_source") == "ai", "AI 撰寫超過推播期限")
            return
        if (rep or {}).get("narrative_source") == "ai":
            _push_report_tg(kind, rep)
        base = None
        try:
            base = datetime.fromisoformat(base_iso) if base_iso else None
            if base is not None and base.utcoffset() is None:
                base = None                               # 沒有時區無法和台北時間比較：改以現在為準
        except (TypeError, ValueError):
            base = None
        reported = True
        _schedule_report_ai_retry(kind, rep, attempt, base)
    except Exception as e:
        logger.warning(f"_report_ai_retry({kind}): {e}")
        if not reported:
            _report_ai_gave_up(kind, date_str, False, f"AI 重試出錯（{type(e).__name__}）")


def _tw_market_closed_today(now=None) -> bool:
    """★ 12/05 站主：台股休市日（週末、國定假日）不發盤前／盤後總整理（緊急通知走另一套機制，不受影響）。
    以官方休市表判斷；判斷本身出錯時回 False（照常發送），寧可多發一份也不在交易日漏發。"""
    try:
        import freshness
        return not freshness.is_trading_day(now or datetime.now(TZ_TAIPEI))
    except Exception as e:
        logger.warning(f"交易日判斷失敗，報告照常發送：{e}")
        return False


def job_premarket_report():
    try:
        from data_fetcher import refresh_typhoon_state
        refresh_typhoon_state()              # 12/06 #3：盤前先看停班公告
    except Exception:
        pass
    if _tw_market_closed_today():
        logger.info("⏰ 盤前市場報告：今天台股休市，跳過")
        return
    logger.info("⏰ 盤前市場報告")
    try:
        rep = _build_report_for_push("premarket")
        _push_report_tg("premarket", rep)
        _schedule_report_ai_retry("premarket", rep, 0)
    except Exception as e:
        logger.error(f"job_premarket_report: {e}", exc_info=True)
        _job_failed("job_premarket_report", e)

def job_postmarket_report():
    if _tw_market_closed_today():
        logger.info("⏰ 盤後市場報告：今天台股休市，跳過")
        return
    logger.info("⏰ 盤後市場報告")
    try:
        rep = _build_report_for_push("postmarket")
        _push_report_tg("postmarket", rep)
        _schedule_report_ai_retry("postmarket", rep, 0)
    except Exception as e:
        logger.error(f"job_postmarket_report: {e}", exc_info=True)
        _job_failed("job_postmarket_report", e)

_REPORT_DEADLINE_MIN = {"premarket": 13 * 60 + 30, "postmarket": 24 * 60}


def _past_deadline(kind: str, date_str=None) -> bool:
    """盤前報告過了 13:30 收盤再推，內容已是當天收盤數字、卻寫成「對今天開盤的影響」，時間語意錯誤。
    截止時間以報告日期計算完整的台北時間（盤後＝報告日隔天 00:00），跨午夜也會判定為過期。"""
    return _report_seconds_left(kind, date_str) <= 0


def _report_deadline_at(kind: str, date_str, now) -> datetime:
    """推播期限（台北時間的絕對時刻）：由報告日期＋場次直接算出——盤前＝報告日 13:30、盤後＝報告日隔天 00:00。
    日期缺漏或格式錯誤時以 now 所在的台北日期為準。"""
    try:
        base = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=now.tzinfo) if date_str else \
            now.replace(hour=0, minute=0, second=0, microsecond=0)
    except (TypeError, ValueError):
        base = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return base + timedelta(minutes=_REPORT_DEADLINE_MIN.get(kind, 24 * 60))


def _report_deadline_ts(kind: str, date_str=None) -> float:
    """W10b 第 4 輪複審 #1：推播期限的固定 epoch 秒數，交給傳輸層（telegram_bot／delivery 以 time.time() 比對）。
    不再用「剩餘秒數＋之後才讀的 time.time()」換算：兩次讀鐘之間若暫停，換算出的期限會往後移。"""
    return _report_deadline_at(kind, date_str, datetime.now(TZ_TAIPEI)).timestamp()


def _report_seconds_left(kind: str, date_str=None) -> float:
    """距離推播期限還有幾秒（已過期為 0 或負數）。與 _past_deadline 同一套計算（W10b 第 2 輪複審 #3：投遞時間預算用）。"""
    now = datetime.now(TZ_TAIPEI)
    return (_report_deadline_at(kind, date_str, now) - now).total_seconds()


def _sync_report_latest(store, kind: str, day: str, raw) -> None:
    """當日鍵已存、latest 卻還是舊日期（上次寫 latest 失敗）時，開機補上；不重跑 AI（12/06 Codex 第 2 輪）。"""
    try:
        import json as _j
        cur = store.get_meta(f"report_{kind}_latest", "")
        cur_d = (_j.loads(cur) if isinstance(cur, str) and cur else (cur or {})).get("date")
        if cur_d != day:
            ok = store.set_meta(f"report_{kind}_latest", raw if isinstance(raw, str) else _j.dumps(raw, ensure_ascii=False))
            logger.warning(f"⏰ 報告補發：{kind} latest 停在 {cur_d}，以 {day} 當日報告補上（{'成功' if ok is not False else '失敗'}）")
    except Exception as e:
        logger.warning(f"_sync_report_latest({kind}): {e}")


def _resume_report_ai_retry(kind: str, today: str) -> None:
    """AI 重試只排在記憶體，重啟就沒了（1/1 審查）：今天的報告還是規則版時，照原本產生的時刻把剩下的重試排回去。"""
    import reports
    rep = reports.get_report(kind, date=today)
    if not rep or rep.get("narrative_source") != "rule":
        return
    try:
        base = datetime.strptime(str(rep.get("generated_at"))[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone(timedelta(hours=8)))
    except ValueError:
        base = None
    _schedule_report_ai_retry_inner(kind, rep, 0, base)


def job_report_boot_catchup():
    """部署／重啟後的補發：若今天某份報告的排程時間已過、但 DB 裡還沒有今天這份
    報告，就補產生一次（以日期為 key，重啟多次也只會產生一次，不會重複花 AI 成本）。
    ★ 12/05：原本沒看交易日，休市日每次部署／重啟都會補發盤前、盤後總整理；休市日一律不補。"""
    if _tw_market_closed_today():
        logger.info("⏰ 報告補發：今天台股休市，不補發")
        return
    try:
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        mins = now.hour * 60 + now.minute
        # 12/06 系統檢查：補發要有期限。盤前報告過了 13:30 收盤再補，內容已是當天收盤數字、卻寫成「對今天開盤的影響」，
        # 時間語意錯誤；過期只記錄、不補。盤後報告當天內都可補。
        plan = [("premarket", 8 * 60 + 35), ("postmarket", 21 * 60 + 35)]
        for kind, sched in plan:
            if mins < sched:
                continue
            if _past_deadline(kind, today):
                if not store.get_meta(f"report_{kind}_{today}", ""):
                    logger.warning(f"⏰ 報告補發：{kind}（{today}）已過補發期限，不再補產生")
                continue
            raw = store.get_meta(f"report_{kind}_{today}", "")
            if raw:
                _sync_report_latest(store, kind, today, raw)
                _resume_report_ai_retry(kind, today)
                continue
            logger.info(f"⏰ 報告補發：{kind}（{today} 排程時間已過但尚無報告）")
            rep = _build_report_for_push(kind)
            if _past_deadline(kind, today):               # 產生過程跨過截止（AI 撰寫可能要幾分鐘）：存檔但不推播
                logger.warning(f"⏰ 報告補發：{kind}（{today}）產生完成時已過補發期限，只存檔、不推播")
                continue
            _push_report_tg(kind, rep)
            _schedule_report_ai_retry(kind, rep, 0)
    except Exception as e:
        logger.error(f"job_report_boot_catchup: {e}", exc_info=True)
        _job_failed("job_report_boot_catchup", e)

def job_prune_ohlcv_hourly():
    """2026-11-17：小時 K 只保留 180 天（程式最多讀最近 220 根≈40 個交易日，180 天為 4 倍以上餘裕）。
    日線、週線不清。起因：資料庫 1GB 被 ohlcv_bars 塞滿而停機。"""
    try:
        from state_store import store
        n = store.prune_ohlcv_bars("hourly", 180)
        logger.info(f"job_prune_ohlcv_hourly: 清除 {n} 筆 180 天以前的小時 K")
    except Exception as e:
        logger.warning(f"job_prune_ohlcv_hourly: {e}")
        _job_failed("job_prune_ohlcv_hourly", e)


def job_weekly_review():
    """12/27 每週學習摘要（站主）：週六整理，週日補沒算完的；只整理與提案，不改任何策略設定。"""
    if _mem_hold("每週學習摘要"):
        return
    try:
        import weekly_review
        r = weekly_review.run()
        if r and not r["again"]:
            _notify_owner(weekly_review.message(r), "info", private=True)
        logger.info(f"job_weekly_review: {'本週已完成' if r is None else r['week'] + ' 提案 ' + str(len(r['cards'])) + ' 張'}")
    except Exception as e:
        logger.error(f"job_weekly_review: {e}", exc_info=True)
        _job_failed("job_weekly_review", e)


_UNSENT = "recon_unsent"
_UNSENT_CAP = 50
_unsent_mem: list = []          # 資料庫也寫不進去時先留在記憶體，下次補送時一起處理
_unsent_lock = threading.Lock()


def _tell_owner_or_keep(msg: str) -> None:
    """早上的核對結果：三個管道都沒收下就存起來，每小時補送（各項核對只在第一次發現時給文字，不會自己再給一次）。"""
    if _notify_owner(msg, "warning", private=True):
        return
    from state_store import store
    item = f"{datetime.now(TZ_TAIPEI):%m/%d %H:%M} {msg}"           # 帶上原本的時間，補送時看得出是什麼時候的事
    with _unsent_lock:
        st, had = store.read_meta(_UNSENT)
        rows = had if isinstance(had, list) else []
        for old in rows[:max(0, len(rows) + 1 - _UNSENT_CAP)]:
            logger.error(f"待補送通知已滿 {_UNSENT_CAP} 則，這一則改只留在日誌：{redact.text(str(old))[:300]}")
        if st == "error" or store.set_meta(_UNSENT, (rows + [item])[-_UNSENT_CAP:]) is False:
            logger.error("待補送通知存不進資料庫，先留在記憶體")
            _unsent_mem.append(item)
            del _unsent_mem[:-_UNSENT_CAP]


def _resend_unsent() -> None:
    """補送先前沒送出的通知。第一則就送不出去代表管道還沒恢復，這一輪不再逐則試。"""
    from state_store import store
    with _unsent_lock:
        st, had = store.read_meta(_UNSENT)
        rows = had if st != "error" and isinstance(had, list) else []
        todo, left = rows + _unsent_mem, []
        for i, m in enumerate(todo):
            if not _notify_owner(f"補送先前沒送出的通知：\n{m}", "warning", private=True):
                left = todo[i:]
                break
        if st == "error":                          # 資料庫讀不到：只處理記憶體裡的
            _unsent_mem[:] = left
        elif todo and (left != rows or _unsent_mem):
            if store.set_meta(_UNSENT, left) is False:              # 合併後最多 100 則，不截斷
                _unsent_mem[:] = [m for m in left if m in _unsent_mem]
                logger.error("待補送通知的清單沒有更新，下次可能重複補送")
            else:
                _unsent_mem.clear()


def job_fallback_recon():
    """12/27 備援事後對帳：FinMind 備援用過的數字，拿已存下的官方原始檔比對；只有不一致才通知站主。不打外部請求、不改資料。"""
    try:
        import fallback_recon
        _resend_unsent()
        r = fallback_recon.run()
        logger.info(f"job_fallback_recon: 對帳 {r['checked']} 筆，日 K {sum(x['same'] for x in r['bars'])} 根一致、"
                    f"{sum(x['diff'] for x in r['bars'])} 根不同、{sum(x['wait'] for x in r['bars'])} 根等官方檔")
        if r["fails"]:
            rest = r["keys"][8:]
            more = (f"\n另外 {len(rest)} 筆：" + "、".join(fallback_recon.brief(k) for k in rest[:80])
                    + ("…" if len(rest) > 80 else "")) if rest else ""
            ok = _notify_owner("備援資料和官方不一致：\n" + "\n".join("・" + x for x in r["fails"][:8]) + more
                          + "\n資料沒有自動改寫，兩邊的數字都留著。", "warning", private=True)
            if ok:
                fallback_recon.mark_told(r["keys"])           # 沒送出去就不標記，明天早上再送
    except Exception as e:
        logger.error(f"job_fallback_recon: {e}", exc_info=True)
        _job_failed("job_fallback_recon", e)
    try:                                                      # 12/31：對帳結果累積成每個非官方來源的審查結論
        from crawler import review
        msg = review.run()
        if msg:
            _tell_owner_or_keep(msg)
    except Exception as e:
        logger.error(f"非官方來源審查：{e}", exc_info=True)
        _job_failed("job_fallback_recon:review", e)
    try:                                                      # 1/1 抽最近 20 份官方原始檔重算雜湊；引擎沒開（沒有資料表）就略過
        from engine import observe, store as raw_store
        if observe.enabled():
            v = raw_store.verify_raw(20)
            logger.info(f"官方原始檔抽查：{v['checked']} 份，損壞 {len(v['bad'])} 份")
            if v["bad"]:
                _tell_owner_or_keep(f"官方原始檔抽查：{v['checked']} 份裡有 {len(v['bad'])} 份內容損壞，不會拿來使用。編號：" + "、".join(x[:12] for x in v["bad"][:5]))
    except Exception as e:
        logger.error(f"job_fallback_recon verify_raw: {e}", exc_info=True)
        _job_failed("job_fallback_recon:verify_raw", e)
    try:                                                      # 1/1 臺灣 50 名單每季要補一次；過了生效日還沒補就提醒（每週最多一次）
        import tw50_history
        if tw50_history.overdue(datetime.now(TZ_TAIPEI)):
            _alert_once("tw50_overdue", f"臺灣 50 成分股名單只整理到 {tw50_history.VERIFIED_THROUGH}，最近一次季度異動還沒收錄。回測會繼續用舊名單，並在說明裡標出截止日。",
                        "warning", ttl_sec=7 * 86400, private=True)
    except Exception as e:
        logger.error(f"job_fallback_recon tw50: {e}", exc_info=True)
        _job_failed("job_fallback_recon:tw50", e)
    try:                                                      # 官方末棒與後來覆蓋它的來源差多少：只記錄
        from engine import bardiff
        for x in bardiff.run():
            logger.info(f"日 K 覆蓋差異 {x['date']}：" + "、".join(
                f"{s} {v['n']} 根（價差 {v['price']}、量差 {v['volume']}、疑似還原 {v['scaled']}）" for s, v in x["by_source"].items()))
    except Exception as e:
        logger.error(f"job_fallback_recon bardiff: {e}", exc_info=True)
        _job_failed("job_bar_diff", e)
    try:                                                      # 12/29 用官方價格自己算的漲跌，對照資料庫的還原日 K：只記錄
        from engine import adjcmp
        adjcmp.run()
    except Exception as e:
        logger.error(f"job_fallback_recon adjcmp: {e}", exc_info=True)
        _job_failed("job_adj_compare", e)
    try:                                                      # 12/30 官方事後更正對到哪些已產生的訊號與影子紀錄：只列出
        from engine import impact
        impact.run()
    except Exception as e:
        logger.error(f"job_fallback_recon impact: {e}", exc_info=True)
        _job_failed("job_revision_impact", e)
    try:                                                      # 12/31 資料成績單：把上面幾項合成一行，只讀
        from engine import score
        score.log_line()
    except Exception as e:
        logger.error(f"job_fallback_recon score: {e}", exc_info=True)
        _job_failed("job_data_score", e)
    try:                                                      # 12/31 站主驗收表：每天早上寫一行並存一筆；達成轉未達成才通知
        import acceptance
        t = acceptance.daily()
        if t:
            _tell_owner_or_keep(t)
    except Exception as e:
        logger.error(f"job_fallback_recon acceptance: {e}", exc_info=True)
        _job_failed("job_acceptance", e)
    try:                                                      # 12/28 顯示前核對：每天早上核一次全市場，有新的不符才通知站主
        import content_audit
        t = content_audit.daily()
        if t:
            _tell_owner_or_keep(t)
    except Exception as e:
        logger.error(f"job_fallback_recon content_audit: {e}", exc_info=True)
        _job_failed("job_content_audit", e)
    try:                                                      # 12/30 同一個數字在兩個地方是否一致：只讀存檔、只通知站主
        import cross_check
        t = cross_check.daily()
        if t:
            _tell_owner_or_keep(t)
    except Exception as e:
        logger.error(f"job_fallback_recon cross_check: {e}", exc_info=True)
        _job_failed("job_cross_check", e)
    _check_accuracy()


def _check_accuracy():
    """1/1 資料正確率：網站正在用的數字和官方隔天再抓的原始檔逐檔比，有不同就重抓官方、先存原值再改正，並通知站主（站主 1/1 核准）。"""
    try:
        import accuracy_fix
        from engine import accuracy
        t = accuracy.run(fix=accuracy_fix.apply)
        if t:
            _tell_owner_or_keep(t)
    except Exception as e:
        logger.error(f"資料正確率核對：{e}", exc_info=True)
        _job_failed("job_data_accuracy", e)


def accuracy_boot_catchup(now=None):
    """重啟後補做：07:27 那次剛好遇到重啟、今天還沒核對過才跑。盤中與掃描進行中不跑。"""
    try:
        from engine import accuracy, observe
        from scanner import scanner
        if now is None:
            now = datetime.now(TZ_TAIPEI)
            if 7 * 60 + 20 <= now.hour * 60 + now.minute < 7 * 60 + 40:      # 1/2：剛好在 07:27 前後重啟：等到 07:40 再看，不然那天就沒有人核對
                _time.sleep((7 * 60 + 40 - now.hour * 60 - now.minute) * 60)
                now = datetime.now(TZ_TAIPEI)
        hm = now.hour * 60 + now.minute
        if not observe.enabled() or now.weekday() > 5 or hm < 7 * 60 + 40 or 8 * 60 + 40 <= hm < 14 * 60 + 20 or scanner.is_scanning or _mem_hold("資料正確率核對"):
            return
        from data_fetcher import prev_trading_day
        day = prev_trading_day(now)
        if day and not accuracy.done(day):
            logger.info(f"資料正確率 {day} 今天還沒核對，啟動後補做")
            _check_accuracy()
    except Exception as e:
        logger.error(f"accuracy_boot_catchup: {e}", exc_info=True)
        _job_failed("job_data_accuracy", e)


def job_revenue_backfill():
    """12/28：月營收歷史往前補（每晚最多 2 個月份，補滿 24 期就停）。只寫顯示用的 revenue_monthly；被站方擋下就停，不換身分重試。"""
    try:
        import fin_history
        r = fin_history.revenue_backfill()
        if r.get("done"):
            logger.info(f"job_revenue_backfill: {r}")
    except Exception as e:
        logger.warning(f"job_revenue_backfill: {e}")
        _job_failed("job_revenue_backfill", e)


def job_price_ranks():
    """多日漲跌、新高新低、均線上方家數與籌碼排行：官方存檔有變動才重算（price_ranks.py、chip_ranks.py）；個股融資還缺最新一天時補抓一次。"""
    try:
        from scanner import scanner
        if _mem_hold("多日排行") or scanner.is_scanning:
            return
        import chip_ranks
        import price_ranks
        price_ranks.refresh()
        chip_ranks.collect()
        chip_ranks.refresh()                       # 12/28 籌碼排行：法人占成交量、融資增減、大戶每週增減
    except Exception as e:
        logger.warning(f"job_price_ranks: {type(e).__name__}: {e}")
        _job_failed("job_price_ranks", e)


def job_gap_repair():
    """畫面歷史缺漏自動補抓：回頭補漏掉的交易日，每次最多一個請求（gap_repair.py）。"""
    try:
        from scanner import scanner
        if _mem_hold("缺漏補抓") or scanner.is_scanning or _host_defer("缺漏補抓"):
            return
        import gap_repair
        gap_repair.step()
    except Exception as e:
        logger.warning(f"job_gap_repair: {type(e).__name__}: {e}")
        _job_failed_repeat("job_gap_repair", e, within=3600)


def job_prune_finmind_persist():
    """每週清理 meta 表裡 finmind_data 持久快取（fm:<雜湊>）中 40 天以上沒更新的鍵。
    鍵含查詢起日：短 TTL 每天換新鍵、長 TTL 每月換新鍵，舊鍵只佔資料庫空間、永遠不會再被讀。"""
    try:
        from state_store import store
        n = store.prune_meta_prefix("fm:", 40)
        logger.info(f"job_prune_finmind_persist: 清除 {n} 筆過期的 FinMind 持久快取")
        # 2026-12-27 D5：各時段掃描候選（session_cands:<交易日>:<時段>）只給當天 08:20 定案與備援讀，過了就用不到
        n3 = store.prune_meta_prefix("session_cands:", 40)
        logger.info(f"job_prune_finmind_persist: 清除 {n3} 筆 40 天以前的掃描候選暫存")
        n2 = store.prune_notice_log(40)
        logger.info(f"job_prune_finmind_persist: 清除 {n2} 筆 40 天以前的通知去重紀錄（notice_log）")
        import market_history
        logger.info(f"job_prune_finmind_persist: 市場歷史存檔清除 {market_history.prune()}")
        import gap_repair
        logger.info(f"job_prune_finmind_persist: 補抓紀錄清除 {gap_repair.prune()} 列")
    except Exception as e:
        logger.warning(f"job_prune_finmind_persist: {e}")
        _job_failed("job_prune_finmind_persist", e)


def job_rescale_open_once():
    """2026-10-28 使用者要求：把舊規則（單檔 30%）開出的追蹤部位，依新規則（單檔 ≤ 資金÷持倉上限、
    成本合計 ≤ 資金、組合風險 ≤ 6%）縮小股數。只執行一次（meta 旗標），並留下前後對照紀錄與系統通知。"""
    try:
        from state_store import store
        import risk_manager
        key = "rescale_open_2026_10_28"
        if store.get_meta(key):
            return
        rows = store.get_pending_signals()
        plan = risk_manager.plan_rescale(rows)
        done = []
        for p in plan:
            if p["after"] >= 1 and store.resize_signal(p["id"], p["after"], p["risk_twd"], p["risk_pct"], p["position_value"]):
                done.append(p)
        store.set_meta(key, {"at": datetime.now(TZ_TAIPEI).isoformat(timespec="seconds"), "changes": done,
                             "skipped": [p for p in plan if p["after"] < 1]})
        if done:
            msg = "、".join(f"{p['code']} {p['before']:,}→{p['after']:,} 股" for p in done)
            store.add_event("system", "持倉股數已依新部位規則調整", msg)
        logger.info(f"job_rescale_open_once: 調整 {len(done)} 檔 {done}")
    except Exception as e:
        logger.error(f"job_rescale_open_once: {e}", exc_info=True)
        _job_failed("job_rescale_open_once", e)

def job_premarket_cache_refresh():
    # ★ 新增：2026-09-24——見 data_fetcher.premarket_cache_refresh() 說明。
    # 排在 08:00（早於 09:00 開盤、晚於前一天收盤資料在 yfinance 定案的時間），
    # 讓全市場K線快取在盤前就補到最新並驗證過一次，16:30 正式掃描時才能真正
    # 吃到現成快取、不用重新對外部 API 下載整段歷史。
    # ★ 新增：2026-09-25——國定假日當天沒有新的收盤資料需要補，跳過避免浪費
    # 資源，見 config.py TW_MARKET_HOLIDAYS 的說明。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 早盤前K線快取更新：今天是國定假日休市，跳過本次更新")
        return
    logger.info("⏰ 早盤前K線快取更新與完整性檢查")
    try:
        from data_fetcher import premarket_cache_refresh
        from telegram_bot import send_alert
        stats = premarket_cache_refresh()
        msg = (f"🌅 早盤前資料檢查完成\n"
               f"K線快取更新：{stats['success']}/{stats['total']} 檔成功"
               + (f"（{stats['failed_count']} 檔失敗）" if stats['failed_count'] else "") + "\n"
               f"抽樣完整性驗證：{stats['validated']} 檔，{stats['validated_ok']} 檔一致")
        if stats["mismatches"]:
            msg += f"\n⚠️ {len(stats['mismatches'])} 檔快取與最新資料不一致，已記錄於系統日誌，今日訊號請留意：" \
                   + "、".join(m["ticker"] for m in stats["mismatches"][:10]) \
                   + (f" 等（另有 {len(stats['mismatches']) - 10} 檔，見系統日誌）" if len(stats["mismatches"]) > 10 else "")
        # ★ 2026-11-29 資料源備援總檢查 A1：讀到快取也會算「成功」，這裡揭露 Yahoo 實際連線情況
        y_ok, y_down = stats.get("yahoo_ok", 0), stats.get("yahoo_down", 0)
        yahoo_bad = bool(stats.get("yahoo_circuit_open")) or (y_down and y_ok == 0)
        msg += f"\nYahoo 實際連線：成功 {y_ok} 次、連線失敗 {y_down} 次"
        if yahoo_bad:
            msg += "\n⚠️ Yahoo 目前連不上（已熔斷或全數失敗），K 線改用資料庫快取＋官方末棒；週 K／小時 K 可能是舊資料"
        bad = bool(stats["mismatches"] or yahoo_bad)
        if not bad and _brief_hold("cache", f"K 線快取 {stats['success']}/{stats['total']} 檔更新"
                                   + (f"（{stats['failed_count']} 檔失敗）" if stats["failed_count"] else "")
                                   + f"，抽樣 {stats['validated']} 檔、{stats['validated_ok']} 檔一致"):
            return                                # 正常：併入 08:45 盤前彙整（D1）
        send_alert(msg, "warning" if bad else "info")
    except Exception as e:
        logger.error(f"job_premarket_cache_refresh: {e}", exc_info=True)
        _job_failed("job_premarket_cache_refresh", e)

def _warm_scan_events():
    """掃描前先把除權息預告與重大訊息名單抓好（event_filter 快取 10 分鐘）。原本由第一檔需要的股票在掃描途中抓，
    官方回應慢時最前面幾檔一起等到單檔 25 秒上限（2026-12-30 22:00 有 7 檔，掃描結束時補收）。名單內容與判斷不變。"""
    t0 = _time.time()
    try:
        import event_filter
        from config import EVENT_EXDIV_BLOCK_DAYS
        event_filter.check("", within_days=EVENT_EXDIV_BLOCK_DAYS)
        logger.info(f"掃描前事件名單：除權息 {event_filter.exdiv_status(EVENT_EXDIV_BLOCK_DAYS)}，{_time.time() - t0:.1f} 秒")
    except Exception as e:
        logger.warning(f"掃描前事件名單預先載入失敗（掃描時會再抓）：{e}")


def _check_scan_inputs(slot: str):
    """掃描結束後：這一場用的行情、月營收、估值、除權息名單有沒有比平常少一大截。只記錄、只通知站主，不影響這一場的結果（12/31）。"""
    try:
        from engine import inputwatch
        msg = inputwatch.run(slot)
        if msg:
            _alert_once("scan_input_short", msg, "warning", ttl_sec=12 * 3600, private=True)
    except Exception as e:
        logger.warning(f"掃描輸入檢查沒有完成：{type(e).__name__}: {e}")


def job_daily_scan(force=False):
    # ★ 新增：2026-09-25——使用者反映「今天（中秋節）沒開盤」，稽核發現排程
    # 的 CronTrigger 只設 day_of_week="mon-fri"，平日國定假日一樣會照常觸發
    # 全市場掃描（見 config.py TW_MARKET_HOLIDAYS、data_fetcher.py
    # get_market_session() 的說明）。這裡在真正開始掃描前先查一次是否為
    # 國定假日休市日，是的話直接跳過，不浪費一次全市場掃描的資源，也避免
    # watchdog 誤以為「今天沒掃描」而發假警報（job_scan_watchdog 只看
    # last_scan_at 的日期，這裡跳過的話 watchdog 仍可能誤報，需要同步處理，
    # 見 job_scan_watchdog 的對應修正）。
    # ★ 新增：2026-10-23——颱風假（臨時休市）現在也會被 get_market_session() 判成
    # session=="holiday"（見 data_fetcher.refresh_typhoon_state 全自動偵測），所以這道
    # 守門不改一行就自動涵蓋颱風假。掃描前先刷新一次颱風判定，確保 16:30 這個檢查看到的是
    # 最新狀態。force=True（使用者手動「立即掃描」）則略過休市守門照常掃描——「放假但掃描
    # 抓資料能力要繼續存在」就是靠這個 force 參數保留的。
    from data_fetcher import get_market_session, refresh_typhoon_state
    try: refresh_typhoon_state()
    except Exception: pass
    session = get_market_session()
    if session.get("session") == "holiday":
        if not force:
            logger.info(f"⏰ 全市場掃描：今天休市（{session.get('session_zh')}，{session.get('taipei_time')}），"
                        f"跳過本次排程掃描；手動『立即掃描』仍可強制執行")
            return
        logger.info(f"⏰ 全市場掃描：今天休市（{session.get('session_zh')}），但收到手動強制掃描要求 → 照常執行")
    logger.info("⏰ 全市場掃描")
    try:
        # 掃描前先確認官方日行情已更新到今天（沒有就重抓一次）；仍沒更新時，最後一根 K 棒改用 MIS 盤後定案資料
        try:
            from stock_universe import refresh_if_date_stale, get_official_bar
            refresh_if_date_stale()
            _ob = get_official_bar("2330")
            logger.info(f"掃描前官方日 K 檢查：2330 → {_ob}")
        except Exception as _e:
            logger.warning(f"掃描前官方日 K 檢查失敗：{_e}")
        from scanner import scanner
        _warm_scan_events()
        import data_fetcher as _df
        _ob0 = dict(_df._obar_stats)
        scanner.run_daily_scan(manual=bool(force))
        _check_scan_inputs("16:30")
        try:
            logger.info(f"掃描完成｜官方日 K 套用統計：{_df._obar_stats}")
            from crawler import review
            review.note_scan((get_official_bar("2330") or {}).get("date") or "", _ob0, _df._obar_stats)
        except Exception as _e:
            logger.warning(f"掃描後核對紀錄：{type(_e).__name__}")
    except Exception as e:
        logger.error(f"job_daily_scan: {e}", exc_info=True)
        _job_failed("job_daily_scan", e)

def job_premarket_scan():
    """盤前全市場掃描（平日 08:20）：與盤後 16:30 掃描互補——納入隔夜資訊與最新處置／暫停名單，並補抓前一晚失敗的標的。"""
    from data_fetcher import get_market_session, refresh_typhoon_state
    try: refresh_typhoon_state()             # 12/06 #3：盤前先看停班公告
    except Exception: pass
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 盤前掃描：今天休市（國定假日或臨時休市），跳過")
        return
    logger.info("⏰ 盤前全市場掃描")
    try:
        from scanner import scanner
        _warm_scan_events()
        scanner.run_daily_scan(mode="premarket")
        _check_scan_inputs("08:20")
    except Exception as e:
        logger.error(f"job_premarket_scan: {e}", exc_info=True)
        _job_failed("job_premarket_scan", e)

_ADDON_RETRY_MAX = 3


def job_addon_scan(slot: str, attempt: int = 0, reason: str = "排程"):
    """★ 2026-11-29 一天 5 次正式掃描（使用者核准，docs/ops/SCAN_5X_DESIGN_1129.md）：18:30／22:00／06:00 補發掃描。
    比照 08:20 盤前：只推這個交易時段還沒推過的新訊號，已推的不撤回；不寫學習資料。
    休市日跳過；已有掃描在跑時 10 分鐘後重試（最多 3 次），仍不行就告警（原本直接略過）。"""
    from data_fetcher import get_market_session, refresh_typhoon_state
    try: refresh_typhoon_state()             # 12/06 #3：06:00 場次先看停班公告
    except Exception: pass
    if get_market_session().get("session") in ("holiday", "weekend"):
        logger.info(f"⏰ {slot} 補發掃描：今天休市，跳過")
        return
    try:
        from scanner import scanner
        if scanner.is_scanning:
            if attempt < _ADDON_RETRY_MAX:
                logger.warning(f"⏰ {slot} 補發掃描：已有掃描進行中，10 分鐘後重試（第 {attempt + 1} 次）")
                scheduler.add_job(job_addon_scan, "date", args=[slot, attempt + 1, reason],
                                  run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(minutes=10),
                                  id=f"addon_retry_{slot}", replace_existing=True)
            else:
                _alert_once(f"addon_busy:{slot}", f"⚠️ {slot} 補發掃描連續 {_ADDON_RETRY_MAX} 次遇到其他掃描進行中，本次未執行", "warning")
            return
        logger.info(f"⏰ {slot} 補發掃描（{reason}）")
        _warm_scan_events()
        scanner.run_daily_scan(mode="addon", slot=slot)
        _check_scan_inputs(slot)
    except Exception as e:
        logger.error(f"job_addon_scan({slot}): {e}", exc_info=True)
        _job_failed("job_addon_scan", e)


def job_addon_watchdog(slot: str, attempt: int = 0):
    """各補發時段的看門狗：預定時間 50 分鐘後檢查完成標記，沒完成且沒有掃描在跑就補跑一次（每時段每天一次）。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from state_store import store
        from scanner import scanner
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        if store.get_meta(f"scan_slot_done:{today}:{slot}"):
            return
        if scanner.is_scanning:
            # 1/1：以前直接結束，那輪掃描後來失敗就沒有人再查；改成 10 分鐘後再看，最多再看 6 次
            logger.info(f"job_addon_watchdog({slot}): 掃描仍在進行中，不補跑")
            if attempt < 6:
                scheduler.add_job(job_addon_watchdog, "date", args=[slot, attempt + 1],
                                  run_date=datetime.now(TZ_TAIPEI) + timedelta(minutes=10),
                                  id=f"addon_watchdog_recheck_{slot}", replace_existing=True)
            return
        if _scan_lease_busy(today, slot):
            # SYS-02：另一台正在跑這個場次 → 不登記「今天已補跑」（那會用掉唯一一次補跑），租約到期後再查一次
            if attempt < 3:
                logger.info(f"job_addon_watchdog({slot}): 另一個實例持有 {slot} 執行權，稍後再查（第 {attempt + 1} 次）")
                scheduler.add_job(job_addon_watchdog, "date", args=[slot, attempt + 1],
                                  run_date=datetime.now(TZ_TAIPEI) + timedelta(minutes=10),
                                  id=f"addon_watchdog_recheck_{slot}", replace_existing=True)
            return
        if not store.claim_notice(f"addon_watchdog:{today}:{slot}", 20 * 3600):
            _alert_once(f"addon_missing:{today}:{slot}", f"🚨 {slot} 補發掃描今天（{today}）補跑後仍未完成，請檢查服務狀態", "error")
            return
        logger.error(f"job_addon_watchdog({slot}): 今日 {slot} 掃描未完成，自動補跑一次")
        _alert_once(f"addon_retry:{today}:{slot}", f"🔁 {slot} 補發掃描今天沒有完成，已自動補跑一次", "warning")
        job_addon_scan(slot, attempt=0, reason="看門狗補跑")
        if getattr(scanner, "last_skip_reason", None) == "lease_held":
            # SYS-02：查完到補跑之間另一台搶先取得執行權 → 這次沒真的補跑，退回「今天已補跑」登記（Codex R1#10／R2#9），
            # 還有重查次數就稍後再查
            store.release_notice(f"addon_watchdog:{today}:{slot}")
            if attempt < 3:
                scheduler.add_job(job_addon_watchdog, "date", args=[slot, attempt + 1],
                                  run_date=datetime.now(TZ_TAIPEI) + timedelta(minutes=10),
                                  id=f"addon_watchdog_recheck_{slot}", replace_existing=True)
    except Exception as e:
        logger.error(f"job_addon_watchdog({slot}): {e}", exc_info=True)
        _job_failed("job_addon_watchdog", e)


# 補發掃描時段：（時段、開始時、分、開機補跑截止時、分）。截止時間避開下一個正式場次（0600→08:20 定案前；1830→22:00 前）。
_ADDON_SLOTS = (("0600", 6, 0, 8, 10), ("1830", 18, 30, 21, 50), ("2200", 22, 0, 23, 50))


def _addon_catchup_slots(now, done_slots, scanning: bool):
    """純函式（可測）：開機時該補跑的補發時段。條件：平日、時段開始 3 分鐘後到截止時間之間、今天還沒完成、
    本程序沒有掃描在跑。"""
    if now.weekday() >= 5 or scanning:
        return []
    hm = now.hour * 60 + now.minute
    return [slot for slot, h, m, dh, dm in _ADDON_SLOTS
            if h * 60 + m + 3 <= hm <= dh * 60 + dm and slot not in done_slots]


def job_addon_boot_catchup():
    """★ 2026-12-03：部署或重啟打斷補發掃描的補救。12/02 18:30 場次在舊實例掃到一半被部署關機
    （cannot schedule new futures after interpreter shutdown），19:20 看門狗在舊實例補跑又被下一次部署打斷，
    新實例因「今天已補跑過」不再補，該場次整個漏掉。改為新實例開機約 6 分鐘後（舊實例的執行權最多 3 分鐘過期）
    檢查：時段內、今天未完成、沒有掃描在跑 → 補跑一次。跨實例由掃描本身的執行權與完成標記去重；
    休市日不補。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from state_store import store
        from scanner import scanner
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        done = {slot for slot, *_ in _ADDON_SLOTS if store.get_meta(f"scan_slot_done:{today}:{slot}")}
        for slot in _addon_catchup_slots(now, done, scanner.is_scanning):
            logger.warning(f"job_addon_boot_catchup: 今日 {slot} 補發掃描未完成（可能被部署或重啟打斷），開機後補跑")
            _alert_once(f"addon_boot_catchup:{today}:{slot}",
                        f"🔁 {slot} 補發掃描今天沒有完成（服務重新啟動時被打斷），開機後自動嘗試補跑（若另一台正在跑則由它完成）", "warning")
            job_addon_scan(slot, attempt=0, reason="開機補跑")
            break       # 一次只補一個時段；其餘由各自的看門狗或下次開機處理
    except Exception as e:
        logger.error(f"job_addon_boot_catchup: {e}", exc_info=True)
        _job_failed("job_addon_boot_catchup", e)


# ★ 2026-12-06 NEW-05（站主核准）：08:55 備援遇到原掃描還在跑（或資料庫故障取不到執行權、定案狀態待續做）時，
# 記「待複查」（consensus_recheck:{進場日}，跨重啟保留次數），在定案時窗內每 5 分鐘複查一次、最多 6 次；
# 時窗結束或次數用完仍未完成就通知站主。時窗＝08:55～09:30（開盤後半小時內仍可補上當日訊號；之後交給站主判斷）。
_FINAL_RECHECK_MIN = 5
_FINAL_RECHECK_MAX = 6
_FINAL_WINDOW_END = (9, 30)
_NOTICE_POST_RETRIES = 6      # 定案已完成、只剩通知時的「只重送通知」次數（每次間隔＝傳送認領到期＋30 秒，約 27 分鐘；第 11～14 輪）
_DONE_READ_RETRY_SEC = 60     # 時窗後讀不到完成標記：隔 60 秒重讀（第 12 輪 MEDIUM）
_DONE_READ_RETRIES = 3        # 重讀次數上限（專用工作 job_consensus_done_reread，帶原場次；第 14 輪 HIGH）
_FINAL_RECHECK_REASONS = ("busy", "lease_error", "lease_lost", "resume_read_error", "state_read_error", "state_write_error",
                          "cands_read_error", "consensus_calc_error", "session_error", "notice_pending")


def _schedule_notice_retry(target: str, attempt: int) -> None:
    """排一次「只重送待通知」（不碰定案）：等傳送認領到期（NOTICE_TX_SEC＋30 秒）後執行。
    同一程序同一場次只留一個排程（replace_existing）；跨實例由傳送認領＋完成標記去重。"""
    from scanner import scanner
    jid = f"notice_retry:{target}"
    if attempt == 1:
        try:
            if scheduler.get_job(jid) is not None:   # 本程序已有進行中的補送鏈：保留原進度，不從第 1 次重來（第 13 輪 LOW）
                return
        except Exception:
            pass
    nx = datetime.now(TZ_TAIPEI) + timedelta(seconds=int(getattr(scanner, "NOTICE_TX_SEC", 240)) + 30)
    logger.warning(f"job_notice_retry: {target} 仍有待通知，{nx:%H:%M:%S} 再重送（第 {attempt} 次）")
    # misfire_grace_time=None：程序忙或暫停而延後也照樣執行，不因逾時被略過而讓補送鏈中斷（第 13 輪 MEDIUM②）
    scheduler.add_job(job_notice_retry, "date", args=[target, attempt], run_date=nx, id=jid,
                      replace_existing=True, misfire_grace_time=None, coalesce=True)


def _consensus_enabled() -> bool:
    """綜合定案是否啟用。關閉（legacy）時不會寫「定案完成」標記，補送不能以它為前提，否則待通知會被靜默丟掉（第 15 輪代理 MEDIUM）。"""
    try:
        from config import SESSION_CONSENSUS as C
        return bool(C.get("enabled"))
    except Exception:
        return True


def job_notice_retry(target: str, attempt: int = 1):
    """★ 2026-12-06 P0 租約第 12 輪：定案已完成、只剩「訊號未送達」通知沒送出時的專用補送。
    只呼叫 _flush_pending_notices（不取掃描鎖、不定案、不入帳），最多 _NOTICE_POST_RETRIES 次，用完才告警站主。
    時窗內複查次數用完、時窗後複查、開機補做遇到仍有待通知（例如另一台正持有傳送認領）都交給這裡。"""
    read_err = False
    try:
        from state_store import store
        rs, dv = store.read_meta(f"consensus_done:{target}")
    except Exception:
        rs, dv = "error", None
    if rs != "error" and not dv and _consensus_enabled():
        return                   # 定案尚未完成：通知由定案流程（08:55 備援／複查）負責，這裡不送（第 13 輪）
    if rs == "error" and _consensus_enabled():
        read_err, pend = True, True          # 讀不到完成標記：當成仍待處理，用掉一次、稍後重讀
    else:
        try:
            from scanner import scanner
            pend = scanner._flush_pending_notices(target)
        except Exception as e:
            logger.warning(f"job_notice_retry: {target} 重送待通知失敗: {e}")
            pend = True
    if not pend:
        return
    if attempt < _NOTICE_POST_RETRIES:
        _schedule_notice_retry(target, attempt + 1)
        return
    _msg = (f"⚠️ {target} 的 08:20 定案「訊號未送達」通知補送 {attempt} 次，最後一次無法讀取定案完成狀態（資料庫故障），"
            "無法確認是否已送達；請到網站「站主 → 投遞紀錄」確認各檔送達狀態") if read_err else \
           (f"⚠️ {target} 的 08:20 定案已完成，但有幾則「訊號未送達」通知重送 {attempt} 次仍送不出去；"
            "請到網站「站主 → 投遞紀錄」確認各檔送達狀態") if _consensus_enabled() else \
           (f"⚠️ {target} 有幾則「訊號未送達」通知重送 {attempt} 次仍送不出去（綜合定案未啟用）；"
            "請到網站「站主 → 投遞紀錄」確認各檔送達狀態")
    _alert_once(f"consensus_notice_pending:{target}", _msg, "warning", ttl_sec=12 * 3600, private=True,
                release_on_fail=True)


def _schedule_done_reread(target: str, left: int) -> None:
    scheduler.add_job(job_consensus_done_reread, "date", args=[target, left],
                      run_date=datetime.now(TZ_TAIPEI) + timedelta(seconds=_DONE_READ_RETRY_SEC),
                      id=f"consensus_done_reread:{target}", replace_existing=True,
                      misfire_grace_time=None, coalesce=True)


def job_consensus_done_reread(target: str, left: int = _DONE_READ_RETRIES):
    """★ 2026-12-06 P0 租約第 14 輪 HIGH：時窗後讀不到「定案完成」標記時的專用重讀。帶原場次、只讀完成標記與補送通知，
    永遠不呼叫定案入口——即使排程延後到隔天早上（時窗內）才執行，也不會替新的交易日提前定案。"""
    try:
        from state_store import store
        rs, dv = store.read_meta(f"consensus_done:{target}")
    except Exception:
        rs, dv = "error", None
    if rs == "error":
        if left > 0:
            logger.warning(f"job_consensus_done_reread: {target} 仍無法讀取定案完成標記，{_DONE_READ_RETRY_SEC} 秒後重讀（剩 {left} 次）")
            _schedule_done_reread(target, left - 1)
            return
        _alert_once(f"consensus_fallback_busy:{target}",
                    f"⚠️ 08:55 定案備援：{target} 的 08:20 綜合定案在 {_FINAL_WINDOW_END[0]:02d}:{_FINAL_WINDOW_END[1]:02d} 之後"
                    "一直無法讀取定案完成狀態（資料庫故障），無法確認；該場次可能沒有（或只有部分）正式訊號，請到「系統工具」的維運中心確認",
                    "warning", ttl_sec=12 * 3600, private=True)
        return
    if dv:
        try:
            from scanner import scanner
            if scanner._flush_pending_notices(target):
                _schedule_notice_retry(target, 1)
        except Exception as e:
            logger.warning(f"job_consensus_done_reread: {target} 重送待通知失敗: {e}")
            _schedule_notice_retry(target, 1)
        return
    _alert_once(f"consensus_fallback_busy:{target}",
                f"⚠️ 08:55 定案備援：{target} 的複查延遲到 {_FINAL_WINDOW_END[0]:02d}:{_FINAL_WINDOW_END[1]:02d} 之後，"
                "不再開始定案；該場次可能沒有（或只有部分）正式訊號，請到「系統工具」的維運中心確認", "warning",
                ttl_sec=12 * 3600, private=True)


def _final_window_end_dt(now):
    """定案時窗截止（當天 09:30:00 台北時間，含秒）。排程、開機補做與工作實際開始都用同一個時間判斷（Codex R3#5）。"""
    return now.replace(hour=_FINAL_WINDOW_END[0], minute=_FINAL_WINDOW_END[1], second=0, microsecond=0)


def _final_recheck_needed(r) -> bool:
    """備援結果是否該在時窗內複查：原掃描仍在跑、取不到執行權、或定案狀態還沒走完（入帳失敗／推播未完成）。"""
    if not isinstance(r, dict):
        return False
    if r.get("reason") in _FINAL_RECHECK_REASONS:
        return True
    return r.get("final_state") in ("decided", "persist_failed", "pending_push")


def job_consensus_fallback(recheck: int = 0):
    """★ 2026-11-30：08:55 檢查 08:20 綜合定案是否完成；沒完成就用已存的觀察名單候選備援定案（見 scanner.run_consensus_fallback）。
    ★ 2026-12-06 NEW-04／NEW-05：08:20 定案狀態待續做時依狀態續做；原掃描仍在跑時記待複查、時窗內有限次數複查。"""
    from data_fetcher import get_market_session
    try:
        _sess = get_market_session().get("session")
    except Exception as e:
        # 市場時段查詢暫時失敗：不跑備援（無法確認是交易日），但不放棄，時窗內照樣複查（Codex R2#6）
        logger.error(f"job_consensus_fallback: 市場時段查詢失敗: {e}")
        _job_failed("job_consensus_fallback", e)
        _sess = None
    if _sess in ("holiday", "weekend"):
        return
    try:
        from scanner import scanner
        if recheck > 0 and datetime.now(TZ_TAIPEI) > _final_window_end_dt(datetime.now(TZ_TAIPEI)):
            # 另一台可能在時窗內已完成定案：先重讀完成標記，已完成就結束複查、不發錯誤告警（Codex 第 5 輪 LOW）
            _tg = None                               # 先初始化：讀取拋例外時保留已算出的場次（第 13 輪 LOW）
            try:
                from state_store import store as _st
                _tg = scanner.target_session()       # 只算一次：檢查完成標記與重送待通知用同一個場次日期（第 7 輪 M8）
                _rs, _dv = _st.read_meta(f"consensus_done:{_tg}")
            except Exception:
                _rs, _dv = "error", None
            if _rs == "error" and _tg:
                # 讀不到完成標記（資料庫短暫故障）：交給帶原場次的專用重讀，不放棄、也永不定案（第 12 輪 MEDIUM、第 14 輪 HIGH：
                # 不可重排 job_consensus_fallback 本身——延後到隔天時窗內執行會替新交易日提前定案）
                logger.warning(f"job_consensus_fallback: 時窗後無法讀取定案完成標記，{_DONE_READ_RETRY_SEC} 秒後重讀")
                _schedule_done_reread(_tg, _DONE_READ_RETRIES - 1)
                return
            if _rs != "error" and _dv:
                # 定案已完成：時窗過後只送通知、不再碰定案（P0 租約 Codex 第 6 輪 MEDIUM）；仍有待通知交給專用補送（第 12 輪）
                try:
                    if scanner._flush_pending_notices(_tg):
                        _schedule_notice_retry(_tg, 1)
                except Exception as e:
                    logger.warning(f"job_consensus_fallback: 時窗後重送待通知失敗: {e}")
                    _schedule_notice_retry(_tg, 1)
                return
            # 排程延遲到時窗截止後才執行的複查：不再開始定案（避免開盤後才入帳推播），通知站主
            _why = "無法讀取定案完成狀態（資料庫故障），無法確認" if _rs == "error" else "不再開始定案"
            _alert_once(f"consensus_fallback_busy:{_tg or 'unknown'}",
                        f"⚠️ 08:55 定案備援：複查延遲到 {_FINAL_WINDOW_END[0]:02d}:{_FINAL_WINDOW_END[1]:02d} 之後，"
                        f"{_why}；今天可能沒有（或只有部分）正式訊號，請到「系統工具」的維運中心確認", "warning",
                        ttl_sec=12 * 3600, private=True)
            return
        r = scanner.run_consensus_fallback() if _sess is not None else {"ok": False, "reason": "session_error"}
        if r:
            logger.warning(f"job_consensus_fallback（第 {recheck} 次複查）: {r}")
        if not _final_recheck_needed(r):
            return
        from state_store import store
        # 用備援這一輪實際固定的進場日：跑到一半跨過中午時 target_session() 已換成下一個交易日（第 15 輪 MEDIUM）
        # 只有這一輪真的呼叫了定案入口才用它記下的場次；市場時段查詢失敗（沒呼叫）時同一執行緒可能留著上一輪的場次（第 16 輪 MEDIUM）
        target = ((scanner.last_fallback_target() if _sess is not None and hasattr(scanner, "last_fallback_target") else None)
                  or scanner.target_session())
        if r.get("reason") != "notice_pending" and store.get_meta(f"consensus_done:{target}"):
            return
        if r.get("reason") == "notice_pending":
            # 定案本身已完成，只是通知送不出去：直接交給專用補送（帶原場次、延後也照樣執行、只送通知），
            # 不再用定案複查重試通知（第 14 輪 MEDIUM：複查延後超過 120 秒會被略過而讓補送中斷）
            _schedule_notice_retry(target, 1)
            return
        # 次數以本程序這一串複查為準（部署交接時兩台各自排程不會互相把共用次數用完；Codex R2#5）；
        # 上限由定案時窗（至 09:30）保證，重啟後開機補做也一樣受時窗限制。meta 只記錄供首頁／心跳判斷「處理中」。
        n = recheck
        now = datetime.now(TZ_TAIPEI)
        nxt = now + timedelta(minutes=_FINAL_RECHECK_MIN)
        if n < _FINAL_RECHECK_MAX and nxt <= _final_window_end_dt(now):
            store.set_meta(f"consensus_recheck:{target}", {"n": n + 1, "reason": r.get("reason") or r.get("final_state"),
                                                          "at": now.isoformat(timespec="seconds")})
            logger.warning(f"job_consensus_fallback: {target} 定案未完成（{r.get('reason') or r.get('final_state')}），"
                           f"記待複查，{_FINAL_RECHECK_MIN} 分鐘後再查（第 {n + 1} 次）")
            # 明確寫 120 秒：這個複查會呼叫定案入口，絕不能延後到隔天才執行（第 15 輪代理 LOW-1）
            scheduler.add_job(job_consensus_fallback, "date", args=[n + 1], run_date=nxt,
                              id="consensus_fallback_recheck", replace_existing=True, misfire_grace_time=120)
            return
        why = {"busy": "一直有其他掃描在進行", "lease_error": "資料庫故障、取不到執行權",
               "lease_lost": "執行權中途失去", "resume_read_error": "無法讀取資料庫確認入帳狀態",
               "state_read_error": "無法讀取定案狀態", "state_write_error": "定案結果寫不進資料庫",
               "cands_read_error": "無法讀取已存候選", "consensus_calc_error": "綜合定案計算失敗",
               "session_error": "查不到市場時段",
               "notice_pending": "定案已完成，但未送達通知一直送不出去"}.get(
            r.get("reason"), f"定案狀態停在「{r.get('final_state')}」（入帳或推播未完成）")
        _alert_once(f"consensus_fallback_busy:{target}",
                    f"⚠️ 08:55 定案備援：{target} 的 08:20 綜合定案在時窗內（至 {_FINAL_WINDOW_END[0]:02d}:{_FINAL_WINDOW_END[1]:02d}）"
                    f"複查 {n} 次仍未完成（{why}），今天可能沒有（或只有部分）正式訊號，請到「系統工具」的維運中心確認", "warning",
                    ttl_sec=12 * 3600, private=True)
    except Exception as e:
        logger.error(f"job_consensus_fallback: {e}", exc_info=True)
        _job_failed("job_consensus_fallback", e)


def _final_catchup_action(now, slot_done: bool, state_exists: bool, done: bool):
    """純函式（可測）：開機時 08:20 定案該怎麼補。"scan"＝08:20 掃描沒跑完也沒留下定案狀態 → 補跑 08:20 盤前掃描
    （08:23～08:45，留時間在 08:55 備援前跑完）；"fallback"＝已過 08:55 備援時間（可能被重啟吃掉）→ 直接執行備援（它會依狀態續做）；
    None＝不需要。週末不補；休市日由呼叫端判斷。"""
    if done or now.weekday() >= 5:
        return None
    hm = now.hour * 60 + now.minute
    if 8 * 60 + 23 <= hm <= 8 * 60 + 45 and not slot_done and not state_exists:
        return "scan"
    if 8 * 60 + 55 <= hm and now <= _final_window_end_dt(now):          # 含 08:55 整分（排程備援可能剛好在這一分被打斷；Codex R2#6），與排程備援由執行權去重
        return "fallback"
    return None


def job_final_boot_catchup():
    """★ 2026-12-06 NEW-05：開機補掃加入 08:20。部署或重啟打斷 08:20 盤前掃描／08:55 備援時，新實例開機約 6 分鐘後
    （舊實例的執行權最多 3 分鐘過期）依 _final_catchup_action 補跑。只在定案時窗內、休市日不跑；跨實例由執行權與完成標記去重。"""
    from data_fetcher import get_market_session
    if get_market_session().get("session") in ("holiday", "weekend"):
        return
    try:
        from state_store import store
        from scanner import scanner
        now = datetime.now(TZ_TAIPEI)
        today = now.strftime("%Y-%m-%d")
        target = scanner.target_session()
        done = bool(store.get_meta(f"consensus_done:{target}"))
        cst = store.get_meta(f"consensus_state:{target}")
        act = _final_catchup_action(now, bool(store.get_meta(f"scan_slot_done:{today}:0820")),
                                    isinstance(cst, dict) and bool(cst.get("state")), done)
        if now.weekday() < 5:
            # 定案已完成但重啟前留下待通知：開機時重送（第 6 輪 MEDIUM）。仍送不出去交給專用補送（第 12 輪）。
            # 第 13 輪 MEDIUM①：中午後 target_session 已換成下一個交易日，今天早上的場次也要檢查；
            # 完成標記用 read_meta 區分「沒有」與「讀不到」，讀不到交給專用補送（它會自己重讀、有次數上限）
            for _s in dict.fromkeys([target, today]):
                try:
                    _rs, _dv = store.read_meta(f"consensus_done:{_s}")
                    if _rs == "error":
                        _schedule_notice_retry(_s, 1)
                    elif (_dv or not _consensus_enabled()) and scanner._flush_pending_notices(_s):   # legacy 沒有完成標記（第 16 輪 MEDIUM）
                        _schedule_notice_retry(_s, 1)
                except Exception as e:
                    logger.warning(f"job_final_boot_catchup: {_s} 重送待通知失敗: {e}")
                    try:
                        _schedule_notice_retry(_s, 1)
                    except Exception:
                        pass
        if act == "scan":
            if scanner.is_scanning:
                logger.info("job_final_boot_catchup: 有掃描在跑，不補 08:20（08:55 備援會處理）")
                return
            _alert_once(f"final_boot_catchup:{today}", "🔁 08:20 盤前掃描今天沒有完成（服務重新啟動時被打斷），開機後自動補跑"
                        "（若另一台正在跑則由它完成；08:55 備援照常把關）", "warning", private=True)
            job_premarket_scan()
        elif act == "fallback":
            logger.warning("job_final_boot_catchup: 08:55 定案備援時間已過且定案未完成，開機後補做備援")
            job_consensus_fallback()
    except Exception as e:
        logger.error(f"job_final_boot_catchup: {e}", exc_info=True)
        _job_failed("job_final_boot_catchup", e)


_HOLIDAY_SKIP_LOGGED: dict = {}


def job_intraday_check():
    # ★ 新增：2026-09-16——使用者質疑「盤中完全沒有掃描」，稽核後認為「盤中不找
    # 新訊號」本身沒錯（波段策略本來就該用收盤後定案的日K找新進場點，盤中日K還
    # 沒走完，提早用殘缺的K棒找訊號反而容易誤判/來回洗），但「已經推播出去、使用者
    # 正在追蹤的訊號」如果盤中就已經到價，不該悶不吭聲等到隔天才讓使用者知道——
    # 詳細原因見 scanner.py TWScanEngine.__init__ 裡的說明。這裡只做輕量的價格
    # 比對+警示（見 check_intraday_price_alerts），不是另一次全市場掃描，資源成本
    # 很小（只查詢目前追蹤中的幾檔，通常 <5 檔）。
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正，國定假日（平日）要跳過，
    # 見 config.py TW_MARKET_HOLIDAYS 的說明。
    from data_fetcher import get_market_session
    session = get_market_session()
    if session.get("session") == "holiday":
        # ★ 12/26 健檢：每分鐘都記一則，休市日整天約 300 行；改成每天只記第一次
        _d = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        if _HOLIDAY_SKIP_LOGGED.get("intraday_check") != _d:
            _HOLIDAY_SKIP_LOGGED["intraday_check"] = _d
            logger.info("⏰ 盤中安全網檢查：今天是國定假日休市，今天都跳過（之後不再逐分鐘記錄）")
        return
    import realtime
    if not realtime.market_open():
        return
    logger.info("⏰ 盤中安全網檢查")
    try:
        from scanner import scanner
        scanner.check_intraday_price_alerts()
    except Exception as e:
        logger.error(f"job_intraday_check: {e}", exc_info=True)
        _job_failed_repeat("job_intraday_check", e, within=600)

_INDEX_LAST_LOCK = threading.Lock()     # 5 分鐘快照與每分鐘指數取點都會改 index_last，讀改寫要串行


def _merge_index_last(store, ix):
    """把這一輪取得的今天指數併進 meta index_last（首頁、市場總覽的指數卡讀它）。
    - 沒抓到的指數保留舊值（帶自己的日期，讀取端依日期標示）。
    - 同一天依 realtime.index_rank 比新舊：官方定案 > 仍新鮮的官方（MIS）值 > 時間較晚；備援不壓過新鮮的官方值
      （Codex 12/08 第 7、14 輪、Claude 審查第 10 輪）。
    - 資料庫讀取失敗就不寫（不可把讀不到當成空的、丟掉另一個指數的舊值與新舊比較；合併審查 12/08）。
    每分鐘取點（job_index_tick）也寫這裡（合併審查 12/08：快照的指數請求失敗而每分鐘取點成功時，指數卡不可改顯示
    鉅亨備援值、與分時卡的 MIS 現價不一致）。"""
    import realtime
    if not ix:
        return
    with _INDEX_LAST_LOCK:
        rd = getattr(store, "read_meta", None)
        if callable(rd):
            st, old = rd("index_last")
            if st == "error":
                logger.warning("index_last：資料庫讀取失敗，這次不寫入（避免蓋掉舊值）")
                return
            old = old if isinstance(old, dict) else {}
        else:
            old = store.get_meta("index_last", None) or {}
        keep = {k: v for k, v in old.items() if isinstance(v, dict) and k not in ix}
        new = dict(ix)
        for k, v in list(new.items()):
            ov = old.get(k)
            if not (isinstance(ov, dict) and ov.get("date") == v.get("date")):
                continue
            if realtime.index_rank(ov) > realtime.index_rank(v):
                new[k] = ov
            elif v.get("source") and not ov.get("source") and ov.get("prev_close") and v.get("prev_close") is not None:
                # 2026-12-16（Codex）：備援的前一日收盤與同一天官方（MIS）值不一致就不取代（5 分鐘快照的鉅亨沒有核對 MIS 基準；
                # 官方優先門檻改 60 秒後，這裡補上核對，避免錯配的備援蓋掉指數卡）
                try:
                    if abs(float(ov["prev_close"]) - float(v["prev_close"])) > 0.005:
                        new[k] = ov
                except (TypeError, ValueError):
                    new[k] = ov
        store.set_meta("index_last", {**keep, **new})


_INDEX_SERIES_LOCK = threading.Lock()   # 5 分鐘快照與每分鐘取點都會改 index_intraday，讀改寫要串行，避免互相蓋掉


def read_index_intraday(store):
    """讀今日分時（meta index_intraday）。資料庫讀取失敗回 None（呼叫端不可寫回，否則會用空白蓋掉當天整條；
    2026-12-08 Claude 審查）；沒有這筆回 {}。"""
    rd = getattr(store, "read_meta", None)
    if callable(rd):
        st, v = rd("index_intraday")
        if st == "error":
            return None
        return v if isinstance(v, dict) else {}
    return store.get_meta("index_intraday") or {}


def _append_index_series(store, snap):
    """把當日指數走勢逐筆累積進 meta index_intraday，供網頁畫當日走勢圖。隔日自動重置。
    來源：5 分鐘全市場快照＋每 30 秒指數取點（job_index_tick；同分鐘以較新取點為準），兩者都是證交所 MIS 即時值。
    2026-12-08 站主「今日分時要即時」：另存各指數今天最新一筆的開盤／最高／最低／現價（last），
    分時卡在官方日線公布前改顯示這組今日即時值，不再拿前一交易日日線充當今天。"""
    import realtime
    with _INDEX_SERIES_LOCK:
        today = realtime.now_tpe().strftime("%Y-%m-%d")
        cur = read_index_intraday(store)
        if cur is None:
            logger.warning("今日分時：資料庫讀取失敗，這次取點不寫入（避免蓋掉當天已累積的分時）")
            return
        if cur.get("date") != today:
            cur = {"date": today, "series": {}, "prev": {}, "last": {}}
        cur.setdefault("last", {})
        changed = False
        for k, v in (snap.get("indices") or {}).items():
            if not v or v.get("date") != today or not v.get("price") or v.get("stale"):
                continue
            if v.get("source"):
                continue                              # 備援值（鉅亨等）只顯示在指數卡、標來源；分時線與今日開高低只收證交所 MIS 值
                                                      # （畫面標「證交所 MIS 即時值」，不混入其他來源；站主「不用髒資料替代乾淨資料」）
            ft = str(v.get("time") or "")
            m = re.match(r"^(\d{2}):(\d{2})(?::(\d{2}))?$", ft)
            if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59 or int(m.group(3) or 0) > 59:
                continue                              # 時間格式不對就不記（不猜位置）
            ft = f"{m.group(1)}:{m.group(2)}:{m.group(3) or '00'}"
            _nw = realtime.now_tpe()
            if realtime.hms_sec(ft) > _nw.hour * 3600 + _nw.minute * 60 + _nw.second + 30:
                continue                              # 成交時間晚於現在（容許 30 秒時鐘差）：不記（Codex 12/16）
            if not ("09:00:00" <= ft <= "13:30:00"):
                continue                              # 盤外的成交時間不記（不畫，也不當今日開高低收；2026-12-08 Codex 第 3 輪）
            t = ft[:5]
            # 已換成證交所官方每 5 秒資料的指數，分時線不再讓 MIS 改寫（今日開高低收仍可更新）
            # 點：[HH:MM, 點位, 完整取點時間]。依時間插入（兩個來源先後完成，時間可能比最後一點早）；
            # 同一分鐘只讓「完整時間較新」的取點覆蓋（2026-12-08 Codex：舊回應不可蓋掉新價；同一秒的第二份回應也不覆蓋）
            if not (cur.get("official") or {}).get(k):
                pts = cur["series"].setdefault(k, [])
                i = len(pts)
                while i > 0 and pts[i - 1][0] > t:
                    i -= 1
                if i > 0 and pts[i - 1][0] == t:
                    old_ft = pts[i - 1][2] if len(pts[i - 1]) > 2 else ""
                    if ft > old_ft:
                        pts[i - 1] = [t, v["price"], ft]
                        changed = True
                else:
                    pts.insert(i, [t, v["price"], ft])
                    changed = True
            old = cur["last"].get(k) or {}
            if str(old.get("time") or "") >= ft:
                continue                              # 較舊或同一秒的取點：不改今日開高低，也不改昨收
            cur["last"][k] = {f: v.get(f) for f in ("price", "open", "high", "low", "prev_close", "date")}
            cur["last"][k]["time"] = ft
            changed = True
            _pc = v.get("prev_close")
            # 2026-12-03 外行人首測 #18：曾出現加權指數「昨收 310.92」（櫃買指數的量級）。台股單日漲跌上限 10%，
            # 昨收與現價差超過 11% 視為錯置，不記（前端改用官方日線昨收）。
            if isinstance(_pc, (int, float)) and _pc > 0 and abs(v["price"] / _pc - 1) <= 0.11:
                cur["prev"][k] = _pc
            else:
                cur["prev"].pop(k, None)
        if changed:
            store.set_meta("index_intraday", cur)


_INDEX_BK_LOG = {"n": 0}


def job_index_tick():
    """盤中每 30 秒嘗試取一次加權／櫃買指數（2026-12-08 站主選定每分鐘，2026-12-16 站主核准改為每 30 秒；合併成 1 個 MIS 請求，走全域節流與斷路），
    補進今日分時（每分鐘一點、同分鐘以較新取點為準）與今日開高低／現價。
    5 分鐘整點也照取（全市場快照先抓個股、可能跨分鐘或整輪失敗，不能指望它代記；同分鐘以較新取點為準）。
    MIS 取不到就不記（不用日線值充數）。"""
    import realtime
    n = realtime.now_tpe()
    if not realtime.market_open(n):
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    try:
        import time as _time
        from state_store import store
        _t0 = _time.time()
        # MIS 最多用到第 12 秒（含節流排隊），留時間給備援；整輪在下一次取點（30 秒後）前結束
        idx = realtime.fetch_indices(fallback=False, deadline=_t0 + 12)
        if idx:
            _append_index_series(store, {"indices": idx})      # 分時線與今日開高低只收 MIS（備援不進，站主 12/08）
        _today = n.strftime("%Y-%m-%d")
        _now_s = n.hour * 3600 + n.minute * 60 + n.second
        _ix = {k: v for k, v in (idx or {}).items()
               if v and v.get("price") and v.get("date") == _today and not v.get("stale") and not v.get("source")
               and (realtime.hms_sec(v.get("time")) or 0) <= _now_s + 30}       # 成交時間晚於現在（容許 30 秒時鐘差）不收
        # 2026-12-16 站主「30 秒跟不上就馬上跳下一個備援」：這一輪 MIS 沒有跟得上的值（落後 60 秒以上或沒取到），
        # 馬上問鉅亨、再問 Yahoo（只有加權），只寫進指數卡（index_last，標來源）；新舊由 index_rank 決定
        _need = [k for k in ("TAIEX", "OTC") if not realtime.index_live(_ix.get(k) or {})]
        if _need:
            # 核對基準：本輪 MIS → 今日分時存的 MIS 前一日收盤（index_intraday.last／prev，只收 MIS，連續幾輪失敗也還在）
            # → index_last 中同一天、不是備援的值（Codex 12/16：備援寫入後不可讓下一輪失去 MIS 基準）
            _ref = dict(_ix)
            try:
                _cur = read_index_intraday(store) or {}
                if _cur.get("date") == _today:
                    for _k in ("TAIEX", "OTC"):
                        _pv = (_cur.get("prev") or {}).get(_k)      # 已核對過量級的 MIS 前一日收盤
                        if _k not in _ref and _pv:
                            _ref[_k] = {"date": _today, "prev_close": _pv}
                _rd = getattr(store, "read_meta", None)
                _st, _old = _rd("index_last") if callable(_rd) else ("ok", store.get_meta("index_last", None))
                if _st != "error" and isinstance(_old, dict):
                    for _k, _v in _old.items():
                        if isinstance(_v, dict) and _k not in _ref and _v.get("date") == _today and not _v.get("source"):
                            _ref[_k] = _v
            except Exception:
                pass
            _bk = realtime.index_backup(_need, _ref, deadline=_t0 + 26)
            _used = []
            for _k, _v in (_bk or {}).items():
                if _k in _need and (_k not in _ix or realtime.index_rank(_v) > realtime.index_rank(_ix[_k])):
                    _ix[_k] = _v                          # 備援要比本輪 MIS 新才用（Codex 12/16：較舊的備援不可蓋掉本輪較新的 MIS）
                    _used.append(_k)
            if _used:
                _INDEX_BK_LOG["n"] += 1
                if _INDEX_BK_LOG["n"] % 10 == 1:          # 約每 5 分鐘記一次
                    logger.info("指數取點：MIS 跟不上，改用備援 " + "、".join(f"{k}={_ix[k].get('source')} {_ix[k].get('time')}" for k in _used))
        _merge_index_last(store, _ix)
    except Exception as e:
        logger.warning(f"job_index_tick: {e}")
        _job_failed_repeat("job_index_tick", e, within=600)


def job_index_backfill():
    """收盤後（13:40～15:50 每 10 分鐘）抓證交所官方每 5 秒指數，把今日分時整條換成官方資料、補齊盤中沒取到的時段。
    已換成官方的就不再抓；官方還沒公布或不完整就等下一輪（index_backfill 模組說明）。"""
    import realtime
    n = realtime.now_tpe()
    if n.weekday() > 4 or not (13 * 60 + 40 <= n.hour * 60 + n.minute <= 15 * 60 + 59):
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    try:
        from state_store import store
        import index_backfill
        today = n.strftime("%Y-%m-%d")
        cur = read_index_intraday(store)
        if cur is None or (cur.get("date") == today and ((cur.get("official") or {}).get("TAIEX"))):
            return
        pts = index_backfill.fetch(n.strftime("%Y%m%d"))
        if pts and index_backfill.apply(store, today, pts, _INDEX_SERIES_LOCK):
            logger.info(f"job_index_backfill: 今日分時已換成證交所官方每 5 秒指數（{len(pts)} 個整分）")
    except Exception as e:
        logger.warning(f"job_index_backfill: {e}")
        _job_failed_repeat("job_index_backfill", e, within=3000)


def _take_snapshot(save_live=True, save_bars=False):
    """抓全市場 MIS 快照。save_live：存盤中快照；save_bars：把 13:33 之後的定案 OHLCV 另存（供收盤掃描當官方日 K 用）。"""
    import realtime
    from stock_universe import build_full_universe
    from state_store import store
    _uni = build_full_universe()
    snap = realtime.snapshot(_uni)
    try:
        # 只檢查 MIS 官方列（Yahoo 補的另放）；這一輪只抽樣向 MIS 要時，沒要的代號不算缺
        _asked = _uni if snap.get("n_mis_req", snap["n_req"]) >= snap["n_req"] else [s for s in _uni if s.get("code") in snap["quotes"]]
        snap["quality"] = realtime.quality_check(snap["quotes"], _asked)
        _ql = snap["quality"]
        if (_ql.get("mismatch_rate") or 0) > 0.05 or _ql.get("out_of_limit", 0) > 5:
            logger.warning(f"盤中快照品質異常：{_ql}")
    except Exception as _e:
        logger.warning(f"quality_check: {_e}")
    try:                                        # 2026-12-17：盤中 MIS 整批 0 檔今日報價連續發生時通知站主
        _nw = realtime.now_tpe()
        if realtime.hot_window(_nw) and _nw.hour * 60 + _nw.minute >= 9 * 60 + 5:
            import source_watch
            # 2026-12-24 站主指示「要真的有問題再發通知」：改看使用者實際拿到的資料（MIS＋已核對的備援合計），
            # 不再看 MIS 本身。12/22～12/23 從新加坡 MIS 只拿到約一成多，鉅亨／Yahoo 補到九成以上，畫面正常，
            # 卻每 30 分鐘發一次「MIS 不足」。MIS 單獨不足只記日誌、維運中心照實顯示，不發 Telegram。
            _ok_users, _detail = _snapshot_users_ok(snap)
            source_watch.outcome("mis_snapshot", _ok_users, _detail)
            from engine import checks as _ck
            _ck.note_round({s["code"] for s in _uni if s.get("code") and not s.get("is_etf")}, snap, _nw)      # 每輪涵蓋（只記錄）
    except Exception as _e:
        logger.warning(f"source_watch(mis): {type(_e).__name__}")
    if save_live and snap["n_ok"] > 0:
        # 2026-12-03（MIS 限流事件）：照實存最新一輪（不沿用舊報價、不保留舊快照），涵蓋率不足由畫面標示「部分資料」
        # 2026-12-28 例外（站主核准，引擎決定 4）：收盤集合競價那兩輪沒有連續成交、備援也不採用，幾乎是空的，
        # 原本會蓋掉 13:20 完整的那一輪；改為保留舊的那一輪，它帶自己的取樣時間，畫面照實顯示 13:20
        if _auction_keeps_old(store, snap):
            logger.info(f"盤中快照：收盤集合競價這一輪只有 {snap.get('coverage')} 涵蓋率，保留前一輪完整的快照（畫面標它自己的時間）")
        else:
            store.set_meta("intraday_snapshot", snap)
    # 個股一檔都沒拿到時不覆蓋上一份快照（畫面依快照時間標示，超過 10 分鐘標過期），
    # 但這一輪抓到的指數照存（Codex 12/08 第 5 輪：不可因個股全失敗連指數都丟掉）
    if save_live:
        # 只寫「今天、非官方日線備援（stale）」的指數；備援的舊日線值不可蓋掉今天已取得的即時值（Claude 審查 12/08）
        _today_ix = realtime.now_tpe().strftime("%Y-%m-%d")
        _ix = {k: v for k, v in (snap.get("indices") or {}).items()
               if v and v.get("price") and v.get("date") == _today_ix and not v.get("stale")}
        if _ix:
            try:
                _merge_index_last(store, _ix)          # 最後一次成功的指數（供首頁與市場總覽在來源失敗時顯示）
            except Exception as _e:
                logger.warning(f"index_last: {_e}")
        try:
            _append_index_series(store, snap)
        except Exception as _e:
            logger.warning(f"index_intraday: {_e}")
    logger.info(f"盤中快照：要求 {snap['n_req']} 檔、取得 {snap['n_ok']} 檔（完整度 {snap.get('completeness')}，"
                f"股票今日涵蓋 {snap.get('coverage')}，MIS 要 {snap.get('n_mis_req')} 回 {snap.get('n_mis_today')}）、耗時 {snap['secs']}s、廣度 {snap.get('breadth')}")
    # 回應率（含 ETF）與股票今日涵蓋率各自檢查：任一低於九成都告警（只看涵蓋率會漏掉 ETF 大量沒回的情況）
    # 用原始筆數判斷（不用四捨五入後的比例；89.995% 不可被進位成 90%）；回應率只算要求清單內的回應
    _cm, _cv = snap.get("completeness"), snap.get("coverage")
    _nr, _nk = snap.get("n_req") or 0, snap.get("n_req_ok")
    _low_resp = (_nk * 10 < _nr * 9) if (_nk is not None and _nr) else (_cm is not None and _cm < realtime.SNAP_FULL)
    if _low_resp or (_cv is not None and _cv < realtime.SNAP_FULL):
        logger.warning(f"盤中快照不完整（回應率 {_cm}、股票今日涵蓋率 {_cv}），來源可能限流或不完整")
    if snap.get("n_cnyes") or snap.get("n_yahoo") or snap.get("n_fugle"):
        # 抽樣那幾輪由備援補是正常情形，只記資訊；要的那些 MIS 也沒回到一半，才當警告
        _rq, _nt = snap.get("n_mis_req"), snap.get("n_mis_today") or 0
        _sampled = _rq is not None and _rq < snap["n_req"] and _nt * 2 >= _rq
        logger.log(logging.INFO if _sampled else logging.WARNING,
                       f"盤中快照：MIS {'抽樣' if _sampled else '只'}取得今日 {snap.get('n_mis_today')} 檔，{'其餘由' if _sampled else '改用'}備援補 鉅亨 {snap.get('n_cnyes') or 0}、"
                       f"Yahoo {snap.get('n_yahoo') or 0}、富果 {snap.get('n_fugle') or 0} 檔（只供盤中顯示）；審查 {snap.get('backup_check')}")
    if snap.get("n_mis", snap["n_ok"]) == 0:
        logger.warning(f"盤中快照：證交所 MIS 全部抓不到（{'這一輪開始時 MIS 在暫停中' if snap.get('mis_skipped') else realtime.status().get('last_error')}）")
    _nn = realtime.now_tpe()
    try:
        _mis_low_check(snap, _nn)
    except Exception as _e:
        logger.warning(f"_mis_low_check: {_e}")
    _closed = save_bars and snap["n_ok"] > 0 and _nn.hour * 60 + _nn.minute >= 13 * 60 + 33
    _seen = {}
    if _closed:
        # 收盤後各輪看過的每檔最新官方成交時間（秒）：定案日 K 不可用比它舊的快取寫入（Codex 12/08 第 14 輪 HIGH：
        # 13:35 已看到 13:30 成交、13:40 全量重抓回 13:20 快取時不可寫）。先讀舊紀錄，再併入這一輪
        try:
            _seen = _close_seen_update(store, _nn.strftime("%Y-%m-%d"), snap["quotes"])
        except Exception as _e:
            logger.warning(f"mis_close_seen: {_e}")
            _closed = False                     # 讀寫失敗無從防倒退：這一輪不存（下一輪再試）
    if _closed and not realtime.mis_close_done(snap["quotes"], _nn.strftime("%Y-%m-%d"),
                                               min_n=min(10, max(1, len(snap.get("quotes") or {})))):
        # MIS 回的列多數還停在 13:30 以前：收盤撮合尚未反映，這一輪不存（13:40 起每 10 分鐘的補抓會再試；Codex 12/08 第 7 輪）
        logger.warning("當日定案 OHLCV：MIS 多數列的成交時間仍早於 13:30（收盤尚未反映），這一輪不存")
        _closed = False
    if _closed:   # 收盤定案後才存，盤中不存
        today = _nn.strftime("%Y-%m-%d")
        # 2026-12-03 資料來源稽核：成交量缺值的不存（原本缺值記成 0 張，收盤掃描會把它當成「當天沒量」）
        # 逐檔確認收盤（Codex 12/08 第 8 輪）：13:40 前只存成交時間 13:30:00 以後的列（MIS 已處理這檔的收盤撮合）；
        # 其餘（MIS 還沒更新、或這檔收盤沒有成交）留給 13:40 起的補抓——那時 MIS 已全部定案，最後成交就是收盤
        # 「已全部定案」以這一輪送出請求的時間判斷，不用完成時間（13:39 送出、13:40 後才完成的批次仍可能是收盤前的值；
        # Codex 12/08 第 9 輪）
        try:
            _st = datetime.fromtimestamp(float(snap.get("started_at") or snap.get("at") or 0), tz=timezone.utc) + timedelta(hours=8)
        except Exception:
            _st = _nn
        _settled = _st.strftime("%Y-%m-%d") == today and _st.hour * 60 + _st.minute >= 13 * 60 + 40
        bars = {c: [q[7], q[8], q[9], q[0], q[2]] for c, q in snap["quotes"].items()
                if len(q) > 9 and q[4] == today and q[0] and q[7] and q[8] and q[9] and q[2] is not None
                and realtime.bar_ok(q[7], q[8], q[9], q[0], q[2])   # 開高低收自相矛盾的不存（Codex 12/08 第 10 輪）
                # 成交時間要有效且不晚於現在；早於 13:30 的只在 13:40 後收冷門股或鎖漲跌停（Codex 12/08 第 10、11 輪）
                and realtime.final_bar_time_ok(q[3], _settled, q[2], q[0], q[5] if len(q) > 5 else None,
                                               q[6] if len(q) > 6 else None, now=_nn)
                and (realtime.hms_sec(q[3]) or 0) >= _seen.get(c, 0)   # 不比收盤後先前看過的成交時間舊
                and not (len(q) > 10 and q[10] == "yahoo")}       # 防線：舊格式第 11 欄標 yahoo 的列一律不收
        # 定案日 K 只收 MIS：snap["quotes"] 只有 MIS，Yahoo 補的另放 quotes_yahoo（只給盤中畫面，2026-12-08）
        _n_src = snap.get("n_mis", snap["n_ok"])      # 分母只算 MIS 回的檔數（Yahoo 補的不進日 K，2026-12-08）
        if _n_src and len(bars) >= 0.8 * _n_src:
            # 收盤後每 5 分鐘一輪：後一輪若被限流只拿到少數幾檔，不可把前一輪完整的定案資料整份蓋掉——
            # 同一天的舊資料先保留，再用這一輪有拿到的覆蓋（收盤後的價量是定案值，兩輪相同）
            try:
                # 12/28（找錯，審查 5）：讀不到和「還沒有」要分開；讀取失敗時不寫，免得用這一輪的少數幾檔蓋掉較完整的一份
                _stt, _old = store.read_meta("day_bars_mis")
                if _stt == "error":
                    logger.warning("day_bars_mis 讀取失敗，這一輪不存（下一輪再試）")
                    return snap
                _old = _old or {}
                if _old.get("date") == today and isinstance(_old.get("bars"), dict):
                    # 已存的定案值只讓成交時間 13:30:00 以後（已反映收盤撮合）的列覆蓋；早於 13:30 的列只補缺的代號，
                    # 不可用收盤前快取蓋掉已存的收盤值（Codex 12/08 第 13 輪）
                    _late = {c for c, q in snap["quotes"].items()
                             if len(q) > 3 and (realtime.hms_sec(q[3]) or 0) >= 13 * 3600 + 30 * 60}
                    bars = {**_old["bars"], **{c: b for c, b in bars.items() if c in _late or c not in _old["bars"]}}
            except Exception as _e:
                logger.warning(f"day_bars_mis 讀取舊資料失敗（照常存這一輪）：{_e}")
            store.set_meta("day_bars_mis", {"date": today, "at": snap["at"], "n": len(bars), "n_req": snap.get("n_req"), "bars": bars})
            logger.info(f"當日定案 OHLCV 已存檔（MIS）：{today} {len(bars)} 檔")
        else:
            logger.warning(f"當日定案 OHLCV 檔數過少（{len(bars)}/{_n_src}），不存檔")
    return snap


_MIS_LOW = {"streak": 0}
SNAP_USER_MIN_COVERAGE = 0.5      # 股票今日涵蓋率（含已核對的備援）低於五成才算使用者真的缺資料


def _auction_keeps_old(store, snap) -> bool:
    """收盤集合競價（13:25～13:33 之間開始的輪次）拿到的比前一輪少一半以上時，要不要保留前一輪。
    只保留今天、20 分鐘內、自己涵蓋率夠（SNAP_USER_MIN_COVERAGE 以上）的那一輪；其他時段照舊存最新一輪。"""
    import realtime
    if not realtime.in_auction_rounds():
        return False
    try:
        old = store.get_meta("intraday_snapshot", None) or {}
        at, a, b = float(old.get("at") or 0), old.get("coverage"), snap.get("coverage") or 0
        return bool(a and a >= SNAP_USER_MIN_COVERAGE and b < a / 2 and 0 <= float(snap.get("at") or 0) - at <= 1200
                    and datetime.fromtimestamp(at, realtime.TZ).date() == realtime.now_tpe().date())
    except Exception as e:
        logger.warning(f"_auction_keeps_old: {type(e).__name__}")
        return False


def _snapshot_users_ok(snap):
    """這一輪快照使用者拿到的資料夠不夠：回 (夠不夠, 不夠時的說明)。涵蓋率含 MIS 與已逐檔核對的備援。"""
    nok = snap.get("n_ok") or 0
    cv = snap.get("coverage")
    ok = nok > 0 and (cv is None or cv >= SNAP_USER_MIN_COVERAGE)
    if ok:
        return True, ""
    _skip = "，這一輪開始時 MIS 在暫停中" if snap.get("mis_skipped") else ""
    return False, (f"股票今日涵蓋率 {('—' if cv is None else f'{cv:.0%}')}（MIS {snap.get('n_mis_today') or 0} 檔、"
                   f"富果 {snap.get('n_fugle') or 0}、鉅亨 {snap.get('n_cnyes') or 0}、Yahoo {snap.get('n_yahoo') or 0} 檔{_skip}）")


def _mis_low_check(snap, now):
    """2026-12-04 稽核 B10：盤中（09:05～13:30）連續兩輪 MIS 不足或股票涵蓋率低於五成時記錄。
    2026-12-24 站主指示「要真的有問題再發通知」：本函式只記日誌（約每 30 分鐘一次），不再發 Telegram；
    使用者真的缺資料（含備援仍不到五成）由 source_watch 的 mis_snapshot 通知一次、恢復再通知一次。"""
    hm = now.hour * 60 + now.minute
    if hm < 9 * 60 + 5 or hm > 13 * 60 + 30:
        _MIS_LOW["streak"] = 0          # 時段外歸零，前一天收盤前的不足不會延續到隔天
        return
    cv = snap.get("coverage")
    low = snap.get("n_ok", 0) == 0 or (cv is not None and cv < 0.5)
    # 2026-12-08：MIS 本身不足但 Yahoo 補上了，仍要讓站主知道 MIS 有狀況（文字分開寫）
    _nr = snap.get("n_req") or 0
    # MIS 本身的涵蓋率（只算 MIS 有價或確認零量的股票；有量缺價不算）。備援補滿也不可掩蓋 MIS 不足（Codex 12/08 第 7 輪）
    _cvm = snap.get("coverage_mis")
    _rq = snap.get("n_mis_req")
    if _rq is not None and _rq < _nr:            # 這一輪只抽樣：看要的那些有沒有回，不拿全市場當分母
        mis_low, _cvm = (snap.get("n_mis_today") or 0) * 2 < _rq, None
    elif _cvm is not None:
        mis_low = _cvm < 0.5
    else:
        mis_low = "n_mis_today" in snap and _nr and snap["n_mis_today"] * 2 < _nr
    _MIS_LOW["streak"] = _MIS_LOW["streak"] + 1 if (low or mis_low) else 0
    if _MIS_LOW["streak"] >= 2 and _MIS_LOW["streak"] % 6 == 2:      # 約每 30 分鐘記一次日誌，不發通知
        _ny = (snap.get("n_cnyes") or 0) + (snap.get("n_yahoo") or 0) + (snap.get("n_fugle") or 0)
        logger.warning(f"盤中即時報價連續 {_MIS_LOW['streak']} 輪 MIS 不足（MIS 今日 {snap.get('n_mis_today', snap.get('n_ok', 0))}/{_rq or _nr} 檔"
                       + (f"、MIS 股票涵蓋率 {_cvm}" if _cvm is not None else "")
                       + f"，備援補 {_ny} 檔，股票今日涵蓋率 {cv if cv is not None else '—'}）"
                       + ("；使用者缺資料，通知由 source_watch 發" if low else "；備援已補上，不通知"))


_HOT_LOG = {"n": 0, "zero": 0}


_HOT_BASE_C = {"at": 0.0, "v": None, "ok": False, "busy": False}
_HOT_BASE_LOCK = threading.Lock()


def _hot_base_pairs() -> list:
    """基本清單：熱報價排程只讀快取，不在這一輪同步讀資料庫或全市場清單（Codex 第 6 輪：讀取卡住會讓排程錯過下一輪）。
    快取超過 60 秒就在背景更新一次（同時只跑一個），這一輪沿用上一份；從來沒讀成功過就回空（這一輪不抓基本清單）。"""
    now = _time.time()
    with _HOT_BASE_LOCK:
        v = _HOT_BASE_C["v"]
        start = (v is None or now - _HOT_BASE_C["at"] >= 60) and not _HOT_BASE_C["busy"]
        if start:
            _HOT_BASE_C["busy"] = True
    if start:
        try:
            threading.Thread(target=_hot_base_refresh, daemon=True, name="hot-base").start()
        except Exception as e:
            logger.warning(f"熱報價：基本清單背景更新無法啟動 {type(e).__name__}")
            with _HOT_BASE_LOCK:
                _HOT_BASE_C["busy"] = False
    return list(v or [])


def _hot_base_refresh() -> None:
    """背景更新基本清單。全部來源都讀成功才當成新的有效清單；有任何來源失敗就保留上一份成功結果，10 秒後再試
    （Codex 第 6 輪：資料庫暫時斷線時回的空清單不能當成有效結果快取 60 秒）。"""
    t = _time.time()
    try:
        v, ok = _hot_base_pairs_status()
    except Exception as e:
        logger.warning(f"熱報價：基本清單更新失敗 {type(e).__name__}")
        v, ok = None, False
    with _HOT_BASE_LOCK:
        if ok:
            _HOT_BASE_C.update(at=t, v=list(v), ok=True)
        else:
            if v is not None and not _HOT_BASE_C["ok"]:
                _HOT_BASE_C["v"] = list(v)               # 從沒完整成功過：先用讀到的部分，總比沒有好
            _HOT_BASE_C["at"] = t - 50                   # 10 秒後再試
        _HOT_BASE_C["busy"] = False


def _hot_base_pairs_read() -> list:
    return _hot_base_pairs_status()[0]


def _hot_site_watchlist(store) -> list:
    """站內自選股（站主維運用）。直接查詢：store.watchlist_get() 失敗會吞掉例外回空清單，分不出「沒有」與「讀不到」（Codex 第 7 輪）。"""
    with store._conn() as conn:
        return [dict(r) for r in conn.execute("SELECT ticker, code FROM watchlist").fetchall()]


def _hot_base_pairs_status():
    """回 (代號清單, 全部來源都讀成功)。重點清單的基本代號（2026-12-09 站主核准）：進行中訊號、站主自選股（站內＋站主的會員自選股）。
    會員自選股不在這裡讀、也不登記：會員畫面只讀公開清單（今日成交值前 100 檔，見 realtime.hot_request）。
    權值股不放（審查後拿掉）：熱報價只供自選股卡與部位現價顯示，權值股的畫面不讀這一層，放進來只是多打 MIS。"""
    from state_store import store
    out = []
    ok = True
    t0 = _time.time()
    try:
        for r in store.get_open_signals(strict=True) or []:        # strict：讀不到要丟例外，不回空清單
            t = str(r.get("ticker") or "")
            c = str(r.get("code") or t.split(".")[0])
            out.append((c, "OTC" if t.upper().endswith(".TWO") else ("TSE" if t else None)))
    except Exception as e:
        logger.warning(f"熱報價：讀進行中訊號失敗 {type(e).__name__}")
        ok = False
    try:
        for w in _hot_site_watchlist(store):
            t = str(w.get("ticker") or "")
            out.append((str(w.get("code") or t.split(".")[0]), "OTC" if t.upper().endswith(".TWO") else None))
    except Exception as e:
        logger.warning(f"熱報價：讀站內自選股失敗 {type(e).__name__}")
        ok = False
    try:
        import members as _mb
        out += [(c, None) for c in sorted(_mb.owner_watch_codes() or ())]
    except Exception as e:
        logger.warning(f"熱報價：讀站主自選股失敗 {type(e).__name__}")
        ok = False
    try:                                                     # 補上市場別：不知道市場時 MIS 要兩邊都問（請求數加倍）
        from stock_universe import build_full_universe
        mk = {s.get("code"): s.get("market") for s in build_full_universe() if s.get("code")}
        if not mk:                                               # 備援清單也是空的：不可把全部代號當成「不在清單」丟掉
            raise RuntimeError("全市場清單是空的")
        out = [(c, m or mk.get(c)) for c, m in out if c in mk]   # 不在全市場清單的代號（已下市、錯字）不問
    except Exception as e:
        logger.warning(f"熱報價：讀全市場清單失敗 {type(e).__name__}")
        ok = False
        out = [(c, m) for c, m in out if m]                      # 市場別不明的這一輪不問（否則 MIS 兩邊都問、請求加倍）
    if (getattr(store, "last_read_error_at", 0.0) or 0.0) >= t0:   # 資料庫讀取函式吞掉錯誤回空清單：也算沒讀成功
        ok = False
    return out, ok


_HOT_HOL = {"at": 0.0, "hol": False}
_HOT_SEED = {"at": 0.0}


def _hot_seed_pool() -> None:
    """公開清單還是空的（重啟後、今天第一輪全市場快照之前）：用資料庫裡最近一輪快照存下的公開清單（snapshot 的 hot_pool）。
    只用公開市場資料；清單只決定抓哪些代號，報價本身仍是這一輪即時抓、並檢查日期是今天。10 分鐘最多試一次。"""
    import time as _t
    import realtime
    if realtime.hot_pool_codes() or _t.time() - _HOT_SEED["at"] < 600:
        return
    _HOT_SEED["at"] = _t.time()
    try:
        from state_store import store
        hp = (store.get_meta("intraday_snapshot", None) or {}).get("hot_pool") or {}
        n = realtime.hot_pool_load(hp.get("pairs") or [], hp.get("day"))
        if n:
            logger.info(f"熱報價：公開清單以 {hp.get('day')} 快照的排名初始化 {n} 檔（等今天的全市場快照更新）")
    except Exception as e:
        logger.warning(f"熱報價：公開清單初始化失敗 {type(e).__name__}")


def _hot_holiday() -> bool:
    """臨時休市（颱風）或國定假日：與全市場快照同一判斷（get_market_session），5 分鐘查一次。"""
    import time as _t
    if _t.time() - _HOT_HOL["at"] > 300:
        try:
            from data_fetcher import get_market_session
            _HOT_HOL["hol"] = get_market_session().get("session") == "holiday"
        except Exception:
            _HOT_HOL["hol"] = True                      # 查不到就當休市：這一層只是加速顯示，寧可不打 MIS
        _HOT_HOL["at"] = _t.time()
    return _HOT_HOL["hol"]


_HOT_ALERT = {"busy": False, "again": False}
_HOT_ALERT_LOCK = threading.Lock()


def _hot_alerts_kick() -> bool:
    """背景檢查到價提醒（只用熱報價，不對外抓）。熱報價排程本身不同步讀資料庫（讀取卡住會錯過下一輪），
    所以放背景執行緒，同時只跑一個；上一個還沒結束就記下來，結束後立刻再檢查一次（2026-12-27：原本直接略過這一輪）。"""
    with _HOT_ALERT_LOCK:
        if _HOT_ALERT["busy"]:
            _HOT_ALERT["again"] = True
            return False
        _HOT_ALERT.update(busy=True, again=False)

    def _run():
        while True:
            try:
                import members
                members.check_member_alerts(network=False)
            except Exception as e:
                logger.warning(f"熱報價：到價提醒檢查失敗 {type(e).__name__}")
            with _HOT_ALERT_LOCK:
                if not _HOT_ALERT["again"]:
                    _HOT_ALERT["busy"] = False
                    return
                _HOT_ALERT["again"] = False
    try:
        threading.Thread(target=_run, daemon=True, name="hot-alerts").start()
        return True
    except Exception as e:
        _HOT_ALERT["busy"] = False
        logger.warning(f"熱報價：到價提醒背景檢查無法啟動 {type(e).__name__}")
        return False


def job_hot_quotes():
    """2026-12-09 站主核准：重點清單每 30 秒更新盤中即時報價（只供畫面顯示；見 realtime.hot_refresh）。
    公開清單（今日成交值前 100 檔）、提醒清單（只供到價判斷）與基本清單（進行中訊號、站主自選股）分開抓；
    會員在畫面上的要求不影響抓什麼。提醒清單每一輪抓完就檢查到價；13:30:40～13:36 只抓提醒清單，讓收盤價也能很快判斷。"""
    import price_alerts
    import realtime
    if not (realtime.hot_window() or realtime.alert_close_window()) or _hot_holiday():
        return
    _hot_seed_pool()
    try:
        r = realtime.hot_refresh(_hot_base_pairs, price_alerts.choose, _hot_alerts_kick)   # 傳函式：公開清單發布之後才讀其他清單
    except Exception as e:
        logger.warning(f"熱報價更新失敗：{type(e).__name__}")
        _job_failed_repeat("job_hot_quotes", e, within=600)
        return
    if r.get("skipped"):
        return
    _HOT_LOG["n"] += 1
    _HOT_LOG["zero"] = _HOT_LOG["zero"] + 1 if not ((r.get("pub_ok") or 0) + (r.get("base_ok") or 0)) else 0
    _msg = (f"公開清單 {r.get('pub_ok')}/{r.get('pool')} 檔、基本清單 {r.get('base_ok')}/{r.get('base')} 檔、"
            f"提醒清單 {r.get('alert_ok', 0)}/{r.get('alert', 0)} 檔、鉅亨補 {r.get('cnyes')} 檔、耗時 {r.get('secs')}s"
            + (f"、MIS 成交時間偏舊改用鉅亨 {r['newer']} 檔" if r.get("newer") else "")
            + (f"、公開清單成交時間落後中位數 {r['lag50']}s／九成 {r['lag90']}s" if r.get("lag50") is not None else "")
            + ("、MIS 暫停中" if r.get("mis_paused") else "") + ("、基本清單這一輪時間不夠未抓" if r.get("base_skipped") else "") + (f"、鉅亨未用：{r.get('cnyes_skip')}" if r.get("cnyes_skip") else ""))
    if _HOT_LOG["zero"] == 2 or (_HOT_LOG["zero"] > 2 and _HOT_LOG["zero"] % 10 == 0):   # 連續 2 輪（約 1 分鐘）一檔都沒取到；之後每 10 輪再提一次
        logger.warning(f"熱報價：連續 {_HOT_LOG['zero']} 輪一檔都沒取到（{_msg}）")
    elif _HOT_LOG["n"] % 10 == 1:                        # 約每 5 分鐘記一次
        logger.info(f"熱報價：{_msg}")


def job_intraday_snapshot():
    """盤中每 5 分鐘：用證交所 MIS（官方即時）抓全市場報價，整份存進資料庫（meta intraday_snapshot）。
    13:33 之後的那一輪（13:35）同時存當日定案 OHLCV。"""
    import realtime
    if not realtime.market_open():
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    _snap = None
    try:
        _n = realtime.now_tpe()
        _snap = _take_snapshot(save_live=True, save_bars=(_n.hour * 60 + _n.minute >= 13 * 60 + 33))
        if _n.hour * 60 + _n.minute >= 13 * 60 + 33 and realtime.mis_tally_text():     # 收盤後記一次當日統計，判斷中斷和送出時間、請求重疊的關係
            logger.info(f"MIS 盤中請求統計：{realtime.mis_tally_text()}")
    except Exception as e:
        logger.error(f"job_intraday_snapshot: {e}", exc_info=True)
        _job_failed_repeat("job_intraday_snapshot", e, within=1500)
    # 會員到價提醒：盤中（本工作每 5 分鐘、已排除假日）順便檢查一次，到價就寫會員站內通知。
    # 2026-12-24：用這一輪快照的價（MIS 抓不到的由富果／鉅亨／Yahoo 補，已逐檔核對），不再只靠 MIS。
    try:
        import members
        members.check_member_alerts(snap=_snap)
    except Exception as e:
        logger.warning(f"job_intraday_snapshot: 會員到價提醒檢查失敗 {e}")
        _job_failed_repeat("member_price_alerts", e, within=1500)


def _final_bars_today(today: str) -> bool:
    """今天的定案日 K 已存且夠完整（≥ 要求檔數九成；正常日約 97～99%）。只存到一部分（MIS 限流時常見，
    例：12/01 13:40 只拿到 791/2335 檔、14:10 才補到 2286 檔）仍算未完成，繼續重抓合併。"""
    try:
        from state_store import store
        m = store.get_meta("day_bars_mis", None) or {}
        req = m.get("n_req") or 0
        return m.get("date") == today and req > 0 and (m.get("n") or 0) >= 0.9 * req
    except Exception:
        return False


def _close_seen_update(store, today: str, quotes) -> dict:
    """讀出 meta mis_close_seen（今天收盤後各輪看過的每檔最新 MIS 成交時間，秒），回傳「這一輪之前」的紀錄；
    再把這一輪的 MIS 列（今天、時間有效）併入存回。讀取失敗丟出例外（呼叫端不存日 K）。"""
    import realtime
    # 用 read_meta 分辨「沒有紀錄」與「讀取失敗」：get_meta 失敗會靜默回預設值，等於放行並把較晚的紀錄蓋掉
    # （Claude 審查 12/08：防線讀不到時必須停存，不可 fail-open）
    _rm = getattr(store, "read_meta", None)
    st, old = _rm("mis_close_seen") if _rm else ("ok", store.get_meta("mis_close_seen", None))
    if st == "error":
        raise RuntimeError("mis_close_seen 讀取失敗")
    prior = dict(old.get("t") or {}) if st == "ok" and isinstance(old, dict) and old.get("date") == today else {}
    merged = dict(prior)
    for c, q in (quotes or {}).items():
        if isinstance(q, dict):              # 補抓（fetch_mis）回的是 dict 列
            d, t = q.get("date"), q.get("time")
        elif isinstance(q, (list, tuple)) and len(q) > 4:
            d, t = q[4], q[3]
        else:
            continue
        ts = realtime.hms_sec(t) if d == today else None
        if ts is not None and ts > merged.get(c, 0):
            merged[c] = ts
    if merged != prior and store.set_meta("mis_close_seen", {"date": today, "t": merged}) is False:
        raise RuntimeError("mis_close_seen 寫入失敗")       # 這一輪看到的時間沒記下：不存，下一輪再試
    return prior


def _backfill_final_bars(today: str) -> bool:
    """2026-12-04 Codex 抓資料建議第 5 項：今天已存一部分定案日 K、而且收盤後的全市場快照已完整（日報漲跌家數用得到）時，
    只對「還沒存到的代號」打 MIS，不再整批 2,000 多檔重抓（限流時整批重抓反而更容易再被擋）。
    分母固定用第一次存檔時的要求檔數，不因補抓檔數少而變小。回傳 True＝已用補抓處理；False＝照舊整批快照。"""
    import realtime, time as _t
    from state_store import store
    from stock_universe import build_full_universe
    old = store.get_meta("day_bars_mis", None) or {}
    if old.get("date") != today or not isinstance(old.get("bars"), dict) or not old.get("bars") or not old.get("n_req"):
        return False
    live = store.get_meta("intraday_snapshot", None) or {}
    try:
        _lt = datetime.fromtimestamp(float(live.get("at") or 0), tz=timezone.utc) + timedelta(hours=8)
    except Exception:
        return False
    _q = realtime.snap_quality(live, mis_only=True)       # 只看 MIS（官方）涵蓋率：備援補的不進日 K（Codex 12/08 第 6 輪）
    if _lt.strftime("%Y-%m-%d") != today or _lt.hour * 60 + _lt.minute < 13 * 60 + 33 or _q is None or _q < realtime.SNAP_FULL:
        return False                    # 盤後快照還不完整：照舊整批抓（同時更新日報用的收盤快照）
    # 全市場盤後快照要已確認 MIS 處理完收盤撮合（多數列 13:30 以後），補抓到的冷門股早於 13:30 才可信是「收盤沒有成交」
    # （Codex 12/08 第 12 輪：補抓批次本身檔數少，無從整批判斷）；沒確認就照舊整批抓
    _lq = live.get("quotes") or {}
    if not realtime.mis_close_done(_lq, today, min_n=min(10, max(1, len(_lq)))):
        return False
    have = old["bars"]
    _uni = [s for s in build_full_universe() if s.get("code")]
    if abs(len(_uni) - old["n_req"]) > 0.02 * old["n_req"]:
        return False                    # 代號清單和第一次存檔時差太多（例如當時缺一個市場）：分母對不上，照舊整批抓
    pairs = [(s["code"], s.get("market")) for s in _uni if s["code"] not in have]
    if not pairs:
        return True
    _nb = realtime.now_tpe()                                # 送出請求的時間（判斷是否已全部定案；Codex 12/08 第 9 輪：不用完成時間）
    quotes = realtime.fetch_mis(pairs, deadline=_t.time() + 240)   # 有期限：MIS 卡住時不讓排程卡住（Codex 12/08 第 9 輪）
    # 13:40 以後 MIS 已全部處理收盤撮合：剩下成交時間早於 13:30 的是收盤沒有成交的冷門股，最後成交就是收盤，照補。
    # 13:40 以前（只有手動觸發會走到）逐檔只補 13:30 以後的列（Codex＋Claude 12/08 第 8 輪：不用整批多數決）
    _settled = _nb.hour * 60 + _nb.minute >= 13 * 60 + 40
    # 13:40 以後照補的前提是 MIS 已處理收盤撮合：補抓結果中活躍股（今日 500 張以上）過半成交時間仍早於 13:30，
    # 表示 MIS 回的是收盤前的快取，這一輪不存（下一輪再試；Claude 審查第 9 輪）
    # 收盤後各輪看過的最新成交時間：讀「這一輪之前」的紀錄並併入這次補抓看到的時間（讀寫失敗這一輪不存；Claude 審查 12/08）
    try:
        _seen = _close_seen_update(store, today, quotes)
    except Exception as _e:
        logger.warning(f"當日定案 OHLCV 補抓：{_e}，這一輪不存")
        return True
    _liq = {c: q for c, q in quotes.items() if (q.get("volume_lots") or 0) >= 500}
    if _settled and len(_liq) >= 5 and not realtime.mis_close_done(_liq, today, min_n=5):
        logger.warning(f"當日定案 OHLCV 補抓：活躍股 {len(_liq)} 檔過半成交時間早於 13:30，疑似 MIS 回收盤前快取，這一輪不存")
        return True
    add = {c: [q.get("open"), q.get("high"), q.get("low"), q.get("price"), q.get("volume_lots")]
           for c, q in quotes.items()
           if c not in have and q.get("date") == today and q.get("price") and q.get("open") and q.get("high")
           and q.get("low") and q.get("volume_lots") is not None
           and realtime.bar_ok(q.get("open"), q.get("high"), q.get("low"), q.get("price"), q.get("volume_lots"))
           # 成交時間要有效；活躍股（500 張以上）即使 13:40 後也要 13:30 以後（鎖漲跌停除外）：活躍股少於 5 檔時
           # 整批判斷無從啟動，個別一檔回收盤前快取仍會被擋（Codex 12/08 第 11 輪 HIGH）
           and realtime.final_bar_time_ok(q.get("time"), _settled, q.get("volume_lots"), q.get("price"),
                                          q.get("limit_up"), q.get("limit_down"))
           # 盤後快照裡這檔的成交時間比補抓的晚：補抓回的是較舊的快取，不收（Codex 12/08 第 12 輪）
           and not (isinstance(_lq.get(c), (list, tuple)) and len(_lq[c]) > 4 and _lq[c][4] == today
                    and (realtime.hms_sec(_lq[c][3]) or 0) > (realtime.hms_sec(q.get("time")) or 0))
           # 收盤後任何一輪看過更晚的成交時間也不收（Codex 12/08 第 14 輪）
           and (realtime.hms_sec(q.get("time")) or 0) >= _seen.get(c, 0)}
    if add:
        bars = {**have, **add}
        store.set_meta("day_bars_mis", {"date": today, "at": _t.time(), "n": len(bars), "n_req": old["n_req"], "bars": bars})
    logger.info(f"當日定案 OHLCV 補抓（只抓缺的）：{today} 缺 {len(pairs)} 檔、MIS 回 {len(quotes)} 檔、新增 {len(add)} 檔，"
                f"合計 {len(have) + len(add)}/{old['n_req']}")
    return True


def job_final_bars():
    """收盤後補抓當日定案 OHLCV。2026-12-04 稽核 B7：原本只在 13:40、14:10 各試一次、失敗也不通知；
    改為 13:40～16:10 每 10 分鐘檢查，今天的定案資料已存就什麼都不做（不多打 MIS），
    沒存才補抓；16:00 之後仍沒有就通知站主（16:30 掃描前還有時間人工處理）。"""
    import realtime
    n = realtime.now_tpe()
    if n.weekday() > 4:
        return
    hm = n.hour * 60 + n.minute
    if hm < 13 * 60 + 40 or hm > 16 * 60 + 10:
        return
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        return
    today = n.strftime("%Y-%m-%d")
    if _final_bars_today(today):
        return
    try:
        if not _backfill_final_bars(today):
            _take_snapshot(save_live=True, save_bars=True)
    except Exception as e:
        logger.error(f"job_final_bars: {e}", exc_info=True)
        _job_failed_repeat("job_final_bars", e, within=3000)
    if hm >= 16 * 60 and not _final_bars_today(today):
        _alert_once(f"final_bars_missing:{today}",
                    f"今日（{today}）收盤定案日 K 到 {n.strftime('%H:%M')} 仍未存齊（證交所 MIS 盤後快照取得不足九成）。\n"
                    "影響：16:30 收盤掃描會改用其他來源或缺少今日價量。\n"
                    "系統處置：13:40 起每 10 分鐘自動重抓，16:10 前仍會再試。\n"
                    "建議：先不用處理；16:30 掃描後若資料日期仍不是今天，再到「資料更新狀態」頁確認。",
                    "warning", ttl_sec=6 * 3600)


def job_finmind_warm():
    """預先抓 FinMind 大盤／期貨資料並補記期貨籌碼歷史，使用者開網站時直接命中快取。"""
    try:
        import finmind_data as finmind, taifex
        from state_store import store
        r = finmind.warm_market()
        _d = taifex.update_hist(store, taifex.get_taifex(force=True))
        logger.info(f"FinMind 預抓：{r}；期貨籌碼歷史日期 {_d}；剩餘額度 {finmind.budget_left()}")
    except Exception as e:
        logger.error(f"job_finmind_warm: {e}", exc_info=True)
        _job_failed_repeat("job_finmind_warm", e, within=14400)


_OFFHOURS_LAST = {}


def _offhours_skip(key: str, min_gap_s: int) -> bool:
    """2026-11-14（使用者同意第一批清理）：預熱工作在週末與台北 22:00～07:30 仍照白天頻率打外部 API，
    沒有使用者也在跑。非交易時段改成同一工作至少隔 min_gap_s 秒才跑一次；平日白天照原頻率不變
    ★ 12/26 健檢：國定假日原本當白天處理（寧可多跑），12/25 休市整天每 20 分鐘打證交所／櫃買；改為官方休市表
    確定是休市日時比照週末（仍每 min_gap_s 跑一次，資料不會斷）。休市表讀不到或不確定時照舊當白天。回傳 True＝這次略過。"""
    now = datetime.now(TZ_TAIPEI)
    off = now.weekday() >= 5 or now.hour >= 22 or (now.hour * 60 + now.minute) < 7 * 60 + 30
    if not off:
        try:
            from data_fetcher import market_closed_strict
            off = bool(market_closed_strict(now))
        except Exception:
            off = False
    if not off:
        return False
    import time as _tm
    t = _tm.time()
    if t - _OFFHOURS_LAST.get(key, 0) < min_gap_s:
        return True
    _OFFHOURS_LAST[key] = t
    return False


def _mem_hold(name: str) -> bool:
    """記憶體處置無效時（mem_watch.relieve），預熱這類低優先工作先不跑；使用者開頁面時仍會自己抓。"""
    try:
        import mem_watch
        if mem_watch.hold_low_priority():
            logger.info(f"記憶體偏高，本次略過低優先工作：{name}")
            return True
    except Exception:
        pass
    return False


def _host_defer(name: str) -> bool:
    """處理器忙或網頁請求很多時，會自己再跑的補抓與盤點這次先不跑（host_watch.py；連續最多讓 30 分鐘）。
    只給幾分鐘到半小時就會再跑一次的工作用；一天只跑一次的、掃描、報告、行情都不用。"""
    try:
        import host_watch
        return host_watch.defer(name)
    except Exception:
        return False


def _reclaim_old_bars():
    """每 30 分鐘放掉存了 2 小時以上的日 K 暫存。這份暫存最長只用 1 小時，過期就不會再被讀出，
    原本卻留到下一次掃描才清（每次掃描後約 400 筆、27 MB）。"""
    m = sys.modules.get("data_fetcher")
    if m is None:
        return
    import time as _t
    cut = _t.time() - 7200
    for k, v in list(m._cache.items()):
        if str(k).startswith("ohlcv_") and isinstance(v, dict) and (v.get("ts") or 0) < cut:
            m._cache_clear(k)


def _reclaim_loaded(mod: str, attr: str):
    """清掉某模組的快取；模組還沒載入就不為了清快取而載入它。"""
    m = sys.modules.get(mod)
    c = getattr(m, attr, None) if m is not None else None
    if c is not None:
        c.clear()


def _mem_relief_failed(rec: dict):
    _alert_once("mem_relief_ineffective",
                f"⚠️ 記憶體處置無效：{rec.get('before_mb')}→{rec.get('after_mb')} MB（上限 {rec.get('limit_mb')} MB，"
                f"起因：{rec.get('reason')}）。已暫停預熱類工作最多 1 小時；系統不會自動重啟，請到「系統工具」的維運中心查看。",
                "warning", ttl_sec=6 * 3600)


def wire_memory_relief():
    """登記可隨時重建的快取與無效時的通知（app.setup_scheduler 呼叫一次）。
    只登記研究用、下次用到會自己重讀的快取；行情、掃描、會員資料不在內。"""
    import mem_watch
    mem_watch.register_reclaimer("策略學習共用列", lambda: _reclaim_loaded("learning", "_rows_cache"))
    mem_watch.register_reclaimer("回測長期歷史", lambda: _reclaim_loaded("backtester", "_long_hist_cache"))
    import host_watch
    host_watch.on_settle(_reclaim_old_bars)
    mem_watch.on_ineffective(_mem_relief_failed)


def job_warm_instrument():
    """預熱個股研究頁會用到的資料（估值、月營收、重大訊息、掃描池），避免部署或重啟後第一位使用者等一兩分鐘。"""
    if _mem_hold("個股頁預熱") or _offhours_skip("warm_instrument", 3600):
        return
    import time as _t
    t0 = _t.time()
    done = []
    steps = (("估值", lambda: __import__("fundamentals").fetch_valuation_map()),
             ("月營收", lambda: __import__("fundamentals").fetch_monthly_revenue_map()),
             ("重大訊息", lambda: __import__("fundamentals").fetch_material_news_risk_map()),
             ("股票清單", lambda: __import__("stock_universe").get_stock_info_any("2330.TW")),
             ("獲利品質", lambda: __import__("fundamentals").get_profitability_quality("2330")),
             # ★ 2026-12-02：公司概況／董監持股／外資持股（上市＋上櫃全表）第一次建表要 10～20 秒，
             # 個股頁每區塊只等幾秒，第一位使用者會看到空白 → 一併預熱。
             ("上櫃獲利品質", lambda: __import__("fundamentals").fetch_profitability_quality_map_otc()),
             ("公司概況", lambda: __import__("company_info").get_profile("2330")),
             ("董監持股", lambda: __import__("company_info").get_board_holding("2330")),
             ("外資持股", lambda: __import__("company_info").get_foreign_holding("2330")),
             ("經營效率", lambda: __import__("finmind").efficiency_days("2330")),
             ("法人目標價", lambda: __import__("data_fetcher").fetch_analyst_consensus("2330.TW")))
    for name, fn in steps:
        try:
            fn()
            done.append(f"{name}:{_t.time() - t0:.0f}s")
        except Exception as e:
            logger.warning(f"job_warm_instrument {name}: {e}")
    logger.info("個股頁預熱：" + "，".join(done))


def job_warm_research_maps():
    """★ 2026-12-09 記憶體／效能計畫 Step 2（站主核准）：個股研究頁要等的兩張全市場表提前換新。
    正式站「instrument timing」日誌：第一次開個股頁時，等除權息預告表（快取 1 小時）與顯示用融資融券表
    （快取 30 分鐘）要 3～7 秒。這裡每 10 分鐘檢查一次：剩不到 12 分鐘就到期（或沒有快取）就先在背景重抓，
    使用者打開時讀到的都是熱快取。重抓失敗時保留原本仍在期限內的資料，不拿較差的結果蓋掉；資料內容與
    個股頁原本自己抓的一樣（同一個函式），不補值、不改日期。"""
    import time as _t
    t0 = _t.time()
    done = []
    try:
        import calendar_events as _ce
        age, ttl = _ce.cache_age("ex60")
        if age is None or age > (ttl or 3600) - 720:
            _ce.get_ex_dividend(days=60, force=age is not None)
            done.append(f"除權息:{_t.time() - t0:.1f}s")
    except Exception as e:
        logger.warning(f"job_warm_research_maps 除權息: {e}")
        _job_failed_repeat("job_warm_research_maps:除權息", e, within=3000)
    try:
        import fundamentals as _fu
        age, ttl = _fu.cache_age("margin_short_map_disp")
        if age is None or age > ttl - 720:
            _fu.fetch_margin_short_map_display(force=age is not None)
            done.append(f"融資融券:{_t.time() - t0:.1f}s")
    except Exception as e:
        logger.warning(f"job_warm_research_maps 融資融券: {e}")
        _job_failed_repeat("job_warm_research_maps:融資融券", e, within=3000)
    if done:
        logger.info("個股頁全市場表預熱：" + "，".join(done))


def job_watch_ohlcv_warm_offhours():
    """2026-12-05 速度：收盤後與週末，日 K 快取 1 小時過期，之後第一位打開自選股卡片的會員要等 Yahoo
    逐檔補資料（12/04 晚間實測 5～15 秒）。盤中由 positions_warm 處理；這裡在其他時段每 20 分鐘跑一次，
    已存放超過 30 分鐘的先換新（快取 1 小時，換新永遠早於過期）。掃描進行中不跑（不和掃描搶 Yahoo）；
    週末與休市日日 K 不會變，只補已過期的、不提前換新（減少 Yahoo 請求）。"""
    now = datetime.now(TZ_TAIPEI)
    try:
        import realtime
        if realtime.market_open():
            return
    except Exception:
        pass
    try:
        from scanner import scanner
        if scanner.is_scanning:
            return
    except Exception:
        pass
    m = now.hour * 60 + now.minute
    if any(s <= m < s + 15 for s in (8 * 60 + 20, 16 * 60 + 30, 18 * 60 + 30)):   # 掃描剛開始、旗標還沒立起的備援
        return
    try:
        from data_fetcher import get_market_session
        closed_day = get_market_session().get("session") in ("holiday", "weekend")
    except Exception:
        closed_day = now.weekday() >= 5
    try:
        import members
        members.warm_watch_ohlcv(80, refresh_older_than=0 if closed_day else 1800)
    except Exception as e:
        logger.warning(f"job_watch_ohlcv_warm_offhours: {e}")
        _job_failed_repeat("job_watch_ohlcv_warm_offhours", e, within=4800)


# 2026-12-04：12/1 的每月備份寄 Gmail 時在傳送途中被斷線（Server not connected）——未壓縮的 CSV 約 18～26MB，
# 附件 base64 後超過 Gmail 單封約 25MB 上限；系統改送 Telegram 後就記為本月完成，沒有告知站主、也不再補寄 Gmail。
# 改為：附件一律壓成 zip（CSV 數字為主、空欄多，約剩 1/8）；壓縮後仍超過上限就不寄並告警；
# Gmail 與 Telegram 分開記錄，Gmail 失敗一定告警，開機補做只補 Gmail（Telegram 本月送過就不重送）；每月自動嘗試次數有上限。
_BACKUP_GMAIL_MAX_BYTES = 17 * 1024 * 1024     # base64 含換行約 ×1.37 → 約 24.4MB，留在 Gmail 25MB 以內
_BACKUP_MAX_TRIES = 3
_backup_last_err = {"err": ""}


def _backup_smtp_configured() -> bool:
    return bool(os.environ.get("BACKUP_SMTP_USER", "").strip() and os.environ.get("BACKUP_SMTP_PASS", "").strip())


def _zip_backup(text: str, inner_name: str) -> bytes:
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        z.writestr(inner_name, text.encode("utf-8"))
    return buf.getvalue()


def _smtp_err_text(e: Exception) -> str:
    """錯誤摘要只記型別、SMTP 代碼與遮掉信箱的訊息（收件／寄件被拒的例外會夾帶信箱，不寫進日誌與告警）。"""
    import re
    import smtplib
    if isinstance(e, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
        return type(e).__name__ + (f" {getattr(e, 'smtp_code', '')}".rstrip())
    if isinstance(e, smtplib.SMTPResponseException):
        return f"{type(e).__name__} {e.smtp_code}"
    return re.sub(r"\S+@\S+", "<信箱>", f"{type(e).__name__}: {str(e)[:120]}")


def _send_backup_email(data: bytes, filename: str, subject: str, body: str) -> bool:
    """用 Gmail SMTP 寄出每月備份（含附件）。需環境變數 BACKUP_SMTP_USER／BACKUP_SMTP_PASS
    （Gmail 應用程式密碼），收件者 BACKUP_EMAIL_TO（未設則寄給自己）。未設則回 False。
    以「伺服器收下郵件」（send_message 成功）為成功界線；之後關閉連線出錯不算失敗（避免誤判後重寄）。
    失敗原因摘要放在 _backup_last_err["err"]（供告警使用）。"""
    _backup_last_err["err"] = ""
    user = os.environ.get("BACKUP_SMTP_USER", "").strip()
    pwd = os.environ.get("BACKUP_SMTP_PASS", "").strip()
    to = os.environ.get("BACKUP_EMAIL_TO", "").strip() or user
    if not (user and pwd and to):
        _backup_last_err["err"] = "未設定 Gmail 寄件帳號"
        return False
    host = os.environ.get("BACKUP_SMTP_HOST", "").strip() or "smtp.gmail.com"
    try:
        port = int(os.environ.get("BACKUP_SMTP_PORT", "465") or "465")
        import smtplib
        import ssl
        from email.message import EmailMessage
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = user, to, subject
        msg.set_content(body)
        if filename.endswith(".zip"):
            msg.add_attachment(data, maintype="application", subtype="zip", filename=filename)
        else:
            msg.add_attachment(data, maintype="text", subtype="csv", filename=filename)
        # 明確驗證伺服器憑證（smtplib 未給 context 時不驗證）；大附件上傳單次操作最多等 120 秒
        s = smtplib.SMTP_SSL(host, port, timeout=120, context=ssl.create_default_context())
        try:
            s.login(user, pwd)
            s.send_message(msg)
        finally:
            try:
                s.quit()
            except Exception:
                s.close()
        return True
    except Exception as e:
        _backup_last_err["err"] = _smtp_err_text(e)
        logger.warning(f"_send_backup_email: {_backup_last_err['err']}")
        return False


def job_learning_backup(send: bool = True, force: bool = False) -> str:
    """策略學習資料保全：每月把 shadow_signals 匯出備份（異地，Render DB 之外多一份），
    並在日誌印出「資料就緒度」（總筆數／已結算／日期範圍）供判斷能否開始訓練。
    送出優先 Gmail（zip 附件）；Gmail 未設定或失敗才退回站主 Telegram。send=False 只記錄就緒度、不送
    （開機時用，避免每次部署都寄）。force=True（站主按「立即備份」）不受本月已完成、嘗試次數與自動執行鎖限制，
    也不計入嘗試次數。備份只送站主：Gmail 寄給 BACKUP_EMAIL_TO（未設則寄回寄件帳號本人），Telegram 只送 TELEGRAM_CHAT_ID。
    回傳結果：gmail／telegram／failed／busy／skipped／state_error／none（無資料）／log_only／error。"""
    lock_key = None
    try:
        import shadow
        ov = shadow.overview() or {}
        meta = ov.get("meta") or {}
        summary = ov.get("summary") or {}
        closed = sum((d.get("closed") or 0) for d in summary.values())
        logger.info(f"策略學習資料就緒度：總 {meta.get('total')} 筆、已結算 {closed}、"
                    f"日期 {meta.get('first_d')}～{meta.get('last_d')}、特徵約 {meta.get('feat_bytes')} bytes")
        if not send:
            return "log_only"
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        month = now.strftime("%Y-%m")
        # 排程與開機補做、新舊實例同時觸發時只跑一次；站主手動另用短鎖（擋連點），不被自動鎖擋住
        lock_key = f"backup_manual:{month}" if force else f"backup_run:{month}"
        # 12/20 系統稽核：手動鎖原本只有 60 秒，但寄信單次就可能等 120 秒，第一份還沒寄完鎖就過期、第二份進來，
        # 第一份結束時又把第二份的鎖刪掉。改成跟自動鎖一樣 10 分鐘（跑完就釋放，不影響下次手動備份）
        if not store.claim_notice(lock_key, 600):
            lock_key = None
            logger.info("策略學習資料備份：已有一次在執行，這次略過")
            return "busy"
        states = {k: store.read_meta(k) for k in ("learning_backup_gmail_month", "learning_backup_done_month",
                                                  f"learning_backup_tries:{month}")}
        if any(st == "error" for st, _ in states.values()) and not force:
            logger.warning("策略學習資料備份：無法讀取備份狀態（資料庫錯誤），這次不自動寄送以免重複")
            return "state_error"
        gmail_done = states["learning_backup_gmail_month"][1] == month
        done = states["learning_backup_done_month"][1] == month
        try:
            tries = int(states[f"learning_backup_tries:{month}"][1] or 0)
        except (TypeError, ValueError):
            tries = 0
        smtp = _backup_smtp_configured()
        try_gmail = smtp and (force or not gmail_done)
        try_tg = not done or (force and not smtp)   # Telegram 只當退路；本月已送達（或 Gmail 已成功）就不重送
        if not (try_gmail or try_tg):
            return "skipped"
        if not force and tries >= _BACKUP_MAX_TRIES:
            logger.warning(f"策略學習資料備份：{month} 已自動嘗試 {tries} 次，不再自動重試（可到後台按「立即備份」）")
            return "skipped"
        # 12/06 系統檢查：先確認有資料再扣自動重試額度（資料集還是空的時候不該耗掉當月的嘗試次數）；
        # 額度已用完時在上面就返回，不先匯出整份資料
        text, n = shadow.export_csv()
        if not n:
            return "none"
        if not force:
            if not store.set_meta(f"learning_backup_tries:{month}", str(tries + 1)):
                logger.warning("策略學習資料備份：嘗試次數寫不進資料庫，這次不自動寄送（避免失去重試上限）")
                return "state_error"
        ds = now.strftime("%Y%m%d")
        zname = f"shadow_signals_{ds}.zip"
        data = _zip_backup(text, f"shadow_signals_{ds}.csv")
        raw_mb = len(text.encode("utf-8")) / 1048576
        del text
        zip_mb = len(data) / 1048576
        caption = (f"策略學習資料每月備份：{n} 筆（{meta.get('first_d')}～{meta.get('last_d')}），"
                   f"zip 壓縮檔 {zip_mb:.1f} MB（解壓後 CSV {raw_mb:.1f} MB）")
        gmail_err = ""
        if try_gmail:
            if len(data) > _BACKUP_GMAIL_MAX_BYTES:
                gmail_err = f"壓縮後 {zip_mb:.1f} MB，超過 Gmail 附件上限"
            elif _send_backup_email(data, zname, "台股系統｜策略學習資料每月備份", caption):
                logger.info(f"策略學習資料備份已寄送 Gmail（{n} 筆，zip {zip_mb:.1f} MB）")
                if not store.set_meta("learning_backup_gmail_month", month):
                    logger.warning("策略學習資料備份：Gmail 已寄出，但寫不進「本月已寄」紀錄（之後開機可能重寄一次）")
                _backup_mark_done(month)
                return "gmail"
            else:
                gmail_err = _backup_last_err.get("err") or "原因不明"
            logger.warning(f"策略學習資料備份：Gmail 未寄出（{gmail_err}）")
        tg_ok = None
        if try_tg:
            try:
                from config import TELEGRAM_CHAT_ID
            except Exception:
                TELEGRAM_CHAT_ID = None
            if TELEGRAM_CHAT_ID:
                import telegram_bot as tg
                tg_ok = tg.send_document(str(TELEGRAM_CHAT_ID), data, zname, caption=caption)
                logger.info(f"策略學習資料備份{'已送達' if tg_ok else '傳送失敗'} Telegram（{n} 筆，zip {zip_mb:.1f} MB）")
                if tg_ok:
                    _backup_mark_done(month)
            else:
                tg_ok = False
                logger.warning("策略學習資料備份：未設 Telegram，無法退回送出（資料仍在 DB＋可後台下載）")
        has_offsite = bool(tg_ok) or done
        if try_gmail:
            tail = ("已改送站主 Telegram。" if tg_ok else
                    "本月稍早已送達站主 Telegram。" if done else
                    "Telegram 也沒有送達，本月尚無異地備份（資料仍在資料庫）。")
            _alert_once(f"backup_gmail_failed:{month}",
                        f"策略學習資料每月備份寄 Gmail 失敗（{gmail_err}）。{tail}"
                        f"系統會在之後的開機時自動補寄 Gmail（每月最多自動 {_BACKUP_MAX_TRIES} 次）；"
                        f"也可到後台按「立即備份」，或直接下載。", "warning" if has_offsite else "error",
                        ttl_sec=12 * 3600)
        elif tg_ok is False:
            _alert_once(f"backup_failed:{month}", f"策略學習資料每月備份送出失敗（未設定 Gmail、Telegram 傳送失敗），"
                                                f"本月尚無異地備份；資料仍在資料庫，可到後台手動下載。", "error", ttl_sec=6 * 3600)
        return "telegram" if tg_ok else "failed"
    except Exception as e:
        logger.warning(f"job_learning_backup: {e}")
        _job_failed("job_learning_backup", e)
        return "error"
    finally:
        if lock_key:                                   # 跑完就釋放鎖（中途被砍掉的實例由 10 分鐘逾時釋放）
            try:
                from state_store import store as _st
                with _st._conn() as conn:
                    conn.execute("DELETE FROM notice_log WHERE k=?", (lock_key,))
            except Exception:
                pass


def _backup_mark_done(month: str):
    try:
        from state_store import store
        store.set_meta("learning_backup_done_month", month)
    except Exception as e:
        logger.warning(f"_backup_mark_done: {e}")


def job_learning_backup_boot():
    """★ 2026-11-29 資料源備援總檢查 A10：開機時若本月 1 日 18:20 已過、但本月備份尚未成功（例如排程時剛好停機），
    補做一次；其餘情況只記錄就緒度（不寄送，避免每次部署都寄）。
    2026-12-04：有設 Gmail 時以「Gmail 已寄出」為準——Telegram 已送達但 Gmail 沒寄出的月份也會補寄 Gmail
    （Telegram 不重送；每月嘗試次數由 job_learning_backup 控管）。"""
    try:
        from state_store import store
        now = datetime.now(TZ_TAIPEI)
        month = now.strftime("%Y-%m")
        due = now.day > 1 or (now.hour * 60 + now.minute) >= 18 * 60 + 20
        key = "learning_backup_gmail_month" if _backup_smtp_configured() else "learning_backup_done_month"
        if due and (store.get_meta(key, "") or "") != month:
            logger.info(f"⏰ 每月備份補做：{month} 尚未成功{'寄出 Gmail' if key.endswith('gmail_month') else '備份'}")
            return job_learning_backup(send=True)
    except Exception as e:
        logger.warning(f"job_learning_backup_boot: {e}")
        _job_failed("job_learning_backup_boot", e)
    return job_learning_backup(send=False)


# 處理站主私人自選股的排程：失敗通知只寫錯誤型別，不帶例外內容（可能夾帶股票代號或公告主旨；2026-12-03 自選股隱私）
_PRIVATE_JOBS = {"job_news_watch", "job_revenue_watch", "job_member_events", "job_member_close", "job_member_notify",
                 "member_price_alerts", "job_watch_ohlcv_warm_offhours"}      # 12/26：碰會員自選股的工作也不列例外內容


def _job_failed(name: str, e: Exception, ttl_sec: int = 1800, note: str = ""):
    """★ 2026-11-29 資料源備援總檢查 A5：各排程自己 try/except 吞掉例外時，全域監聽器 _on_job_error 收不到，
    站主就不會知道。這裡統一補告警（同工作＋同錯誤型別 30 分鐘一則）。"""
    try:
        _detail = "（處理自選股的工作，不列例外內容）" if name in _PRIVATE_JOBS else redact.text(e)[:200]
        _alert_once(f"joberr:{name}:{type(e).__name__}",
                    notice_words.failed(name, type(e).__name__, _detail, note or "執行失敗", ttl_sec // 60),
                    "error", ttl_sec=ttl_sec)
    except Exception:
        pass


_JOB_FAIL_AT: dict = {}
_JOB_FAIL_LOCK = threading.Lock()


def _job_failed_repeat(name: str, e: Exception, within: int, times: int = 3):
    """12/26：每分鐘～每半小時跑一次的工作，偶爾失敗一輪下一輪就會補上，不值得打擾站主；
    within 秒內累計失敗 times 次才通知，之後同類錯誤 6 小時一則。次數只記在記憶體（重啟後重新累計）。"""
    try:
        now = _time.monotonic()
        with _JOB_FAIL_LOCK:
            seen = [x for x in _JOB_FAIL_AT.get(name, []) if now - x < within] + [now]
            _JOB_FAIL_AT[name] = seen[-times:]
        if len(seen) >= times:
            _job_failed(name, e, ttl_sec=21600, note=f"{max(1, within // 60)} 分鐘內失敗 {len(seen)} 次以上")
    except Exception as x:
        logger.warning(f"_job_failed_repeat({name}): {type(x).__name__}")


def job_econ_warm():
    """預熱首頁美國財經日曆（FMP＋FRED），讓訪客開首頁直接命中快取；未設金鑰時直接略過。"""
    if _mem_hold("財經日曆預熱") or _host_defer("財經日曆預熱") or _offhours_skip("econ_warm", 7200):
        return
    try:
        import econ_calendar
        if not (econ_calendar._fmp_key() or econ_calendar._fred_key()):
            return
        d = econ_calendar.fetch_economic_calendar(force=True)
        logger.info(f"財經日曆已預熱：{len(d.get('events', []))} 筆（來源 {d.get('sources')}）")
    except Exception as e:
        logger.warning(f"job_econ_warm: {e}")
        _job_failed_repeat("job_econ_warm", e, within=7200)


def job_macro_official(region: str = "", boot: bool = False):
    """12/27 官方總經資料（利率、殖利率、通膨、失業率、匯率、景氣燈號）。每天早上抓美國、傍晚抓台灣；
    開機後只補「從沒抓過或超過 26 小時」的來源。不碰 MIS、不用金鑰。單一來源失敗沿用上次的值，連續拿不到才通知站主。"""
    if _mem_hold("官方總經資料"):
        return
    try:
        import macro_official
        r = macro_official.refresh(region or None, max_age_h=26 if boot else 0)
        if r:
            logger.info(f"官方總經資料：{r}")
        p = macro_official.problems()
        if p:
            _alert_once("macro_official:" + "|".join(x.split("（")[0][:40] for x in p)[:150],
                        "總經資料需要處理：\n" + "\n".join("・" + x for x in p), "warning", ttl_sec=3 * 86400)
    except Exception as e:
        logger.warning(f"job_macro_official: {type(e).__name__}: {e}")
        _job_failed_repeat("job_macro_official", e, within=3 * 86400)


def job_calendar():
    """12/27 財經日曆：每 5 分鐘看一次哪個來源該抓（各來源自己的時刻表在 calendar_sources.py），一次最多抓 4 個，沒有該抓的就不連外。
    重啟後自動補抓過期的；失敗沿用上一批並逐次拉長重試間隔。不碰 MIS。連續拿不到或筆數異常才通知站主。"""
    if _mem_hold("財經日曆"):
        return
    try:
        import calendar_store
        r = calendar_store.tick()
        if r:
            logger.info(f"財經日曆：{r}")
            p = calendar_store.problems()
            if p:
                _alert_once("calendar_store:" + "|".join(x.split("（")[0][:40] for x in p)[:150],
                            "財經日曆的資料需要處理：\n" + "\n".join("・" + x for x in p), "warning", ttl_sec=3 * 86400)
    except Exception as e:
        logger.warning(f"job_calendar: {type(e).__name__}: {e}")
        _job_failed_repeat("job_calendar", e, within=7200)


def job_etf_official(only: str = "", boot: bool = False, again_h: float = 0):
    """12/27 ETF 官方淨值、費用、配息（投信投顧公會與集保結算所開放資料）。早上只抓淨值，晚上全部都抓；開機後只補超過 26 小時的。
    1/1：淨值沒拿到（檔案不完整、連不上）時 40 分鐘後補問一次（again_h）；原本晚上失敗就要等到隔天早上。被拒絕或限流的不補問。
    每天都跑（公會週末也會更新檔案），休市日內容沒變就只是核對一次。不碰 MIS、不用金鑰；失敗沿用上次的值，連續拿不到才通知站主。"""
    if _mem_hold("ETF 官方資料"):
        return
    try:
        import etf_official
        r = etf_official.refresh(["nav", "fnav"] if only == "nav" else only.split("+") if only else None, max_age_h=26 if boot else again_h)
        if r:
            logger.info(f"ETF 官方資料：{r}")
        again = [k for k, v in r.items() if k in ("nav", "fnav") and v not in ("ok", "skip") and "HTTP 403" not in v and "HTTP 429" not in v]
        if not again_h and again and not any("HTTP 403" in v or "HTTP 429" in v for v in r.values()) and getattr(scheduler, "running", False):
            scheduler.add_job(job_etf_official, "date", run_date=datetime.now(TZ_TAIPEI) + timedelta(minutes=40), args=["+".join(again), False, 2],
                              id="etf_nav_again", replace_existing=True)
        p = etf_official.problems()
        if p:
            _alert_once("etf_official:" + "|".join(x.split("（")[0][:40] for x in p)[:150],
                        "ETF 官方資料需要處理：\n" + "\n".join("・" + x for x in p), "warning", ttl_sec=3 * 86400)
    except Exception as e:
        logger.warning(f"job_etf_official: {type(e).__name__}: {e}")
        _job_failed_repeat("job_etf_official", e, within=3 * 86400)


def job_market_overview_warm():
    """★ 2026-11-06（載入加速）：背景預熱大盤總覽快取。
    fetch_market_overview() 快取僅 300 秒，冷掉時 /api/state（每頁每 30 秒輪詢）會同步打 4 個外部
    API（指數／外資／regime／融資）數秒，造成每約 5 分鐘一次的頁面卡頓。這裡每 4 分鐘背景刷新
    （略短於 TTL），讓 /api/state 永遠讀到熱快取、不再同步冷抓。純預熱、失敗吞例外。"""
    if _offhours_skip("market_overview_warm", 1800):
        return
    try:
        from data_fetcher import fetch_market_overview, _overview_ttl
        # 12/16 系統審查：原本不帶參數，第 4 分鐘時快取年齡 240 秒仍算新鮮 → 什麼都沒刷，到第 8 分鐘才重抓，
        # 第 5～8 分鐘快取過期（正式站 log「大盤更新」約每 8 分鐘一次）。改為年齡超過 TTL−90 秒就重抓。
        fetch_market_overview(max_age=max(60, _overview_ttl() - 90))
    except Exception as e:
        logger.warning(f"job_market_overview_warm: {e}")
        _job_failed_repeat("job_market_overview_warm", e, within=1500)


def job_llm_usage_flush():
    try:
        import llm
        if llm.has_pending_usage() and llm.flush_pending_usage():
            logger.info("AI 用量暫存已補寫進資料庫")
    except Exception as e:
        logger.warning(f"AI 用量補寫失敗（下次再試）：{e}")
        _job_failed_repeat("job_llm_usage_flush", e, within=1800)
    try:
        import page_use
        page_use.flush()                 # 各頁使用次數（只有總數）併進資料庫；失敗留在記憶體，下次再試
    except Exception as e:
        logger.warning(f"各頁使用次數寫入失敗（下次再試）：{type(e).__name__}")
        _job_failed_repeat("job_page_use_flush", e, within=1800)
    try:
        import page_health
        page_health.flush()              # 站主裝置的畫面錯誤與載入秒數；失敗留在記憶體，下次再試
    except Exception as e:
        logger.warning(f"畫面紀錄寫入失敗（下次再試）：{type(e).__name__}")
        _job_failed_repeat("job_page_health_flush", e, within=1800)


def job_op_confirm_sweep():
    """重大操作本人確認：補寄失敗的信、接著做沒做完的證據包、清掉到期的來源資料。"""
    try:
        import op_confirm
        op_confirm.sweep()
    except Exception as e:
        logger.warning(f"重大操作確認補寄失敗（下次再試）：{type(e).__name__}")
        _job_failed_repeat("job_op_confirm_sweep", e, within=1800)


def job_order_desk():
    """12/31 下單台（只接模擬券商）：交易日正式名單定案後，依站主選的方式處理。沒開或只提醒時什麼都不做。"""
    try:
        import trading_auth
        if not trading_auth.enabled():
            return None
        import freshness
        import order_desk
        if not freshness.is_trading_day(datetime.now(TZ_TAIPEI)):
            return None
        r = order_desk.run_signals()
        if r["mode"] != "notify":
            logger.info(f"[DESK] {r['mode']}：建議 {r['made']}、送出 {r['sent']}、停止 {r['stopped']}（模擬券商）")
        return r
    except Exception as e:
        logger.warning(f"下單台排程沒有完成：{type(e).__name__}")
        _job_failed("job_order_desk", e)


def job_desk_alerts():
    """12/31 下單台通知補送：剛才沒送到的（連線中斷、程式重啟）依間隔再送。沒開下單台時什麼都不做。"""
    try:
        import trading_auth
        if not trading_auth.enabled():
            return None
        import order_desk
        import trading_alert
        try:
            order_desk.link_watch()
        finally:                # 連線檢查出錯，通知照樣補送
            sent = trading_alert.flush()
        return sent
    except Exception as e:
        logger.warning(f"下單台通知補送沒有完成：{type(e).__name__}")
        _job_failed_repeat("job_desk_alerts", e, within=1800)


def job_order_desk_close():
    """12/31 下單台收盤後整理：沒成交的向券商查一次、當天有效的收掉，再逐筆核對。沒開或還沒有任何委託時什麼都不做。"""
    try:
        import trading_auth
        if not trading_auth.enabled():
            return None
        import freshness
        import order_desk
        if not freshness.is_trading_day(datetime.now(TZ_TAIPEI)) or not order_desk.ensure() or not order_desk.any_sent():
            return None
        try:
            order_desk.tend()
        finally:                # 站主驗收表只看這一筆：是否一致、筆數、時間
            from state_store import store
            brief = order_desk.recon_brief()
            store.set_meta("desk_recon", brief)
            day = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")          # 另存一筆滾動紀錄：累積樣本與交易日歷史（同一天覆蓋當天那筆）
            st, log = store.read_meta("desk_recon_log")
            log = [x for x in log if isinstance(x, dict) and x.get("day") != day] if (st == "ok" and isinstance(log, list)) else []
            store.set_meta("desk_recon_log", (log + [{"day": day, "n": int(brief.get("n") or 0), "s": brief.get("s"), "at": int(brief.get("at") or 0)}])[-400:])
        return True
    except Exception as e:
        logger.warning(f"下單台收盤核對沒有完成：{type(e).__name__}")
        _job_failed("job_order_desk_close", e)


def job_security_check(why: str = "daily"):
    """12/27：每日資安自我檢查（只讀）。有項目不通過才通知站主本人；同一項目一天最多一次。"""
    try:      # 欄位加密開關變動後，把舊資料分批換成目前設定的樣子（沒設定金鑰就不做事）
        import vault
        for _ in range(60):
            n = vault.sweep()
            if n["done"]:
                logger.info(f"欄位加密：處理 {n['done']} 格，剩 {n['left']} 格，解不開 {n['bad']} 格")
            if not n["left"] or not n["done"]:
                break
    except Exception as e:
        logger.warning(f"欄位加密：{type(e).__name__}")
        _job_failed("job_security_check", e, ttl_sec=86400)
    try:
        import security_selftest as st
        from state_store import store
        res = st.run(why)
        day = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        new = [i for i in res["items"] if i["s"] == "fail" and store.claim_notice(f"alert:sec_check:{i['k']}:{day}", 86400)]
        if new and not _notify_owner(st.message(new, res["fresh"]), "error", private=True):
            for i in new:                       # 沒有任何管道收下：放掉登記，下次檢查再通知
                store.release_notice(f"alert:sec_check:{i['k']}:{day}")
        logger.info(f"資安自我檢查（{why}）：{sum(i['s'] == 'ok' for i in res['items'])}／{len(res['items'])} 項通過"
                    + "".join(f"；{i['name']}：{'沒通過' if i['s'] == 'fail' else '要留意' if i['s'] == 'warn' else '無法確認'}" for i in res["items"] if i["s"] != "ok"))
        return res
    except Exception as e:
        logger.warning(f"job_security_check: {type(e).__name__}")
        _job_failed("job_security_check", e, ttl_sec=86400)


def job_security_learn():
    """12/27：每 10 分鐘把資安觀察的計數寫進資料庫；一天重算一次每個時段的平常值，並更新防護定義（12/31）。"""
    try:
        import security_events as ev
        if not ev.enabled():
            return
        ev.flush()
        import security_block
        import security_defs
        from state_store import store
        security_defs.flush()
        security_defs.load()
        security_block.load()
        day = f"{datetime.now(TZ_TAIPEI):%Y-%m-%d}"
        if store.claim_notice(f"sec_learn:{day}", 86400):
            ev.learn()
        if store.claim_notice(f"sec_defs:{day}", 86400):        # 防護定義一天更新一次；沒成功就放掉登記，10 分鐘後再試
            try:
                security_defs.update()
            except Exception:
                store.release_notice(f"sec_defs:{day}")
                raise
    except Exception as e:
        logger.warning(f"job_security_learn: {type(e).__name__}")
        _job_failed_repeat("job_security_learn", e, within=3600)


def job_security_weekly():
    """12/27：週日整理一頁資安週報，存進面板並用 Telegram 給站主本人。"""
    try:
        import security_weekly as wk
        from state_store import store
        w = wk.run()
        key = f"alert:sec_weekly:{w['week']}"
        if store.claim_notice(key, 90 * 86400) and not _notify_owner(wk.message(w), "warning" if w["todo"] else "info", private=True):
            store.release_notice(key)            # 沒送成功：當天稍後的排程會補送同一份
    except Exception as e:
        logger.warning(f"job_security_weekly: {type(e).__name__}")
        _job_failed("job_security_weekly", e, ttl_sec=86400)


def job_vuln_watch():
    """12/27：每天把正式環境裝的套件拿去比對公開弱點資料。急件、逾期、連續 3 天查不到才通知站主，其餘放週報。"""
    try:
        import vuln_watch as vw
        res = vw.run()
        logger.info(f"弱點比對：{'完成，' + str(res['n']) + ' 個項目' if res['ok'] else '今天沒查到'}")
        from state_store import store
        # 急件與查不到：同一件只通知一次；逾期：每 7 天再提醒一次
        new = [(k, t) for k, t in vw.alerts() if store.claim_notice("alert:" + k, 7 * 86400 if k.startswith("vuln_late:") else 90 * 86400)]
        if new:
            more = f"\n• 另外還有 {len(new) - 8} 個，見面板" if len(new) > 8 else ""
            if not _notify_owner("🧩 套件弱點\n" + "\n".join("• " + t for _, t in new[:8]) + more
                                 + "\n更新要開 PR、測試全過、你同意才上線；系統不會自己改版本。明細在「系統工具 → 資安」。", "warning", private=True):
                for k, _ in new:
                    store.release_notice("alert:" + k)
    except Exception as e:
        logger.warning(f"job_vuln_watch: {type(e).__name__}")
        _job_failed("job_vuln_watch", e, ttl_sec=86400)


def job_release_origin():
    """12/31：核對線上這一版是不是經過 PR、檢查全過、內容相同。每版只核對到有結論為止；沒通過才通知站主本人。"""
    try:
        import release_origin as ro
        from state_store import store
        r = ro.run()
        if r:
            logger.info(f"升級來源核對：{r['s']} {r['d']}")
        w = ro.guard_run()
        if w:
            logger.info(f"程式庫保護：main {w.get('main')}，私有 {w.get('private')}")
        key = ro.PREFIX + (os.environ.get("RENDER_GIT_COMMIT") or "")[:12]
        r = r or store.get_meta(key, None)
        if isinstance(r, dict) and r.get("s") == "fail" and store.claim_notice("alert:" + key, 90 * 86400):
            sent = False
            try:
                sent = _notify_owner(ro.message(r), "error", private=True)
            finally:
                if not sent:                           # 沒有任何管道收下，或通知時出錯：下次再通知
                    store.release_notice("alert:" + key)
    except Exception as e:
        logger.warning(f"job_release_origin: {type(e).__name__}")
        _job_failed("job_release_origin", e, ttl_sec=86400)


def job_security_boot():
    """上線後 10 分鐘檢查一次：這一版有沒有把防護弄壞；裝的套件和上次不同就重新比對弱點。"""
    job_security_check("boot")
    try:
        import vuln_watch
        if vuln_watch.changed():
            job_vuln_watch()
    except Exception as e:
        logger.warning(f"job_security_boot: {type(e).__name__}")
        _job_failed("job_security_boot", e, ttl_sec=86400)


def job_world_warm():
    """預熱首頁全球市場看板（指數期貨／全球指數／商品／外匯／債券），讓訪客開首頁直接命中快取。"""
    try:
        from data_fetcher import fetch_world_board
        b = fetch_world_board(force=True)
        ok = sum(1 for g in ("futures", "indices", "commodities", "fx", "bonds") for it in b.get(g, []) if it.get("ok"))
        logger.info(f"全球市場看板已預熱：{ok} 個標的有資料")
    except Exception as e:
        logger.warning(f"job_world_warm: {e}")
        _job_failed_repeat("job_world_warm", e, within=3000)
        b = None
    # 全球市場重大波動 → 只通知站主；加權指數收盤大漲大跌（證交所官方日線）→ 會員公告（12/27 B6，見 market_alerts.py）
    try:
        import market_alerts
        n = market_alerts.run(b)
        if n:
            logger.info(f"全球市場重大波動通知（站主）：{n} 則")
        if market_alerts.run_member_twii():
            logger.info("加權指數收盤大幅波動：已發會員公告")
    except Exception as e:
        logger.warning(f"market_alerts: {type(e).__name__}")
        _job_failed_repeat("market_alerts", e, within=3000)


def job_market_extras():
    """證交所補充資料：交易限制旗標（暫停/變更交易、停資停券…）與融券／借券賣出餘額歷史。"""
    try:
        import market_extras
        from state_store import store
        f = market_extras.get_flags(force=True)
        logger.info(f"補充資料旗標：{market_extras.status().get('counts')} 錯誤 {f.get('errors')}")
        market_extras.update_short_hist(store)
        import taifex
        _v = taifex.get_taifex(force=True)
        logger.info(f"期交所籌碼：{taifex.outcome_text(_v, taifex.update_hist(store, _v))}")
    except Exception as e:
        logger.error(f"job_market_extras: {e}", exc_info=True)
        _job_failed("job_market_extras", e)


def job_research_snapshot(reason="排程"):
    """2026-11-13：研究用官方資料每日快照（停牌、處置、注意股、全額交割、產業別、股權分散）。
    公開 API 只給當天／當週；每天原樣存一份，從今天起累積歷史。純研究、不影響訊號（見 research_archive）。"""
    try:
        import research_archive
        r = research_archive.snapshot()
        logger.info(f"⏰ 研究資料快照（{reason}）：新存 {r['saved']}、未變 {r['unchanged']}、失敗 {r['errors']}｜{r['sources']}")
        import company_info
        company_info.refresh_dispersion_history()          # 12/27 大戶持股每週變化
    except Exception as e:
        logger.error(f"job_research_snapshot: {e}", exc_info=True)
        _job_failed("job_research_snapshot", e)


def job_research_snapshot_boot():
    """重啟後補做：平日 18:40 之後、今天尚未快照才執行（不在盤中或掃描時段補）。"""
    try:
        import research_archive
        now = datetime.now(TZ_TAIPEI)
        if now.weekday() < 5 and (now.hour, now.minute) >= (18, 40) and not research_archive.done_today(now):
            job_research_snapshot("啟動補做")
    except Exception as e:
        logger.error(f"job_research_snapshot_boot: {e}", exc_info=True)
        _job_failed("job_research_snapshot_boot", e)


def job_data_engine(slot, attempt: int = 0):
    """12/26 資料引擎（只記錄）：抓官方原始檔、記錄版本差異與完整性；不寫正式資料表。環境變數 DATA_ENGINE_OBSERVE=1 才會排程。
    記憶體吃緊或掃描進行中就 10 分鐘後再試，最多再試 3 次（1/1：以前直接跳過，整天都沒抓到也沒有人知道）。"""
    try:
        from scanner import scanner
        if _mem_hold("資料引擎") or scanner.is_scanning:
            logger.info(f"資料引擎 {slot}：記憶體吃緊或掃描中，跳過本輪（第 {attempt + 1} 次）")
            if attempt < 3:
                scheduler.add_job(job_data_engine, "date", args=[slot, attempt + 1], run_date=datetime.now(TZ_TAIPEI) + timedelta(minutes=10),
                                  id=f"data_engine_retry_{slot}", replace_existing=True)
            else:
                _alert_once(f"engine_skip_{slot}", f"資料引擎 {slot[:2]}:{slot[2:]} 這一輪因為記憶體吃緊或掃描中，試了 4 次都沒有執行。下一個時段會再抓，網站與掃描不受影響。",
                            "warning", ttl_sec=20 * 3600, private=True)
            return
        from engine import observe
        res = observe.run_slot(slot)
        from engine.catalog import SLOT_SETTLE
        if slot == SLOT_SETTLE and attempt:                    # 07:27 核對時這份還沒抓到：抓到後再核對一次
            _check_accuracy()
        bad = observe.settle_problems(res) if slot == SLOT_SETTLE else []
        if bad:                        # 12/30：原本只顯示在系統工具頁，要自己打開才知道
            _alert_once(f"engine_gap_{res['day']}", f"官方資料隔天複查（{res['day']}）有缺漏：\n" + "\n".join("• " + x for x in bad)
                        + "\n這是資料引擎的紀錄，網站與掃描不讀它；請到「系統工具」的資料引擎看明細。", "warning", ttl_sec=3 * 86400, private=True)
        from engine import store as _es
        used, cap = _es.raw_usage_mb(), float(os.environ.get("ENGINE_RAW_MAX_MB") or _es.RAW_MAX_MB_DEFAULT)
        if used >= cap * 0.8:          # 到上限會停止保存原始檔（不自動刪舊檔），先提醒站主決定保留多久；30 天一次
            left = _es.raw_full_in(cap)
            _alert_once("engine_raw_80", f"資料引擎的原始檔已用 {used:.0f} MB，上限 {cap:.0f} MB{f'，照最近的用量約 {left} 天後會滿' if left else ''}。到上限後會停止保存新的原始檔，舊檔不會自動刪除。",
                        "warning", ttl_sec=30 * 86400)
    except Exception as e:
        logger.error(f"job_data_engine {slot}: {e}", exc_info=True)
        _job_failed("data_engine", e)


def job_data_engine_audit():
    """12/26 正式資料唯讀盤點，分次執行；全部完成後每次只讀一筆進度就結束。"""
    try:
        from scanner import scanner
        if _mem_hold("資料盤點") or scanner.is_scanning or _host_defer("資料盤點"):
            return
        from engine import audit
        from state_store import store
        if store.get_meta("engine_audit_closed", None):      # 做完就不再每次讀整份明細（好幾 MB）
            return
        s = audit.step()
        if s.get("done") and s.get("inst_brief"):
            store.set_meta("engine_audit_closed", s["done"])
    except Exception as e:
        logger.error(f"job_data_engine_audit: {e}", exc_info=True)
        _job_failed("data_engine_audit", e)


def job_refresh_universe_if_stale():
    """官方日行情的日期若落後（例如 16:00 抓到時證交所還沒更新），收盤後每小時補抓。"""
    try:
        from stock_universe import refresh_if_date_stale
        if refresh_if_date_stale():
            logger.info("官方日行情日期過期，已重新下載")
    except Exception as e:
        logger.error(f"job_refresh_universe_if_stale: {e}")
        _job_failed("job_refresh_universe_if_stale", e)
    _keep_sector_index()


def _keep_sector_index():
    """12/28：類股指數跟著收盤後的清單更新一起存，不依賴有人打開頁面；當天已存就不連線。"""
    try:
        import sector_index
        from stock_universe import _expected_latest_date
        sector_index.ensure(_expected_latest_date())
    except Exception as e:
        logger.warning(f"類股指數存檔：{type(e).__name__}")


def job_official_bars_backfill():
    """會員看的官方日線：每晚小量補過去的交易日，每次最多一個請求（official_bars.py）。"""
    try:
        from scanner import scanner
        if _mem_hold("官方日線回補") or scanner.is_scanning or _host_defer("官方日線回補"):
            return
        import official_bars
        official_bars.backfill_step()
    except Exception as e:
        logger.warning(f"job_official_bars_backfill: {type(e).__name__}: {e}")
        _job_failed_repeat("job_official_bars_backfill", e, within=3600)


def job_typhoon_watch():
    # ★ 新增：2026-10-23——全自動颱風／天災臨時休市偵測的背景探測點（見
    # data_fetcher.refresh_typhoon_state）。平日盤中到盤後每 15 分鐘問一次官方即時行情，
    # 判定今天到底有沒有實際開盤交易；判定結果快取整天，請求路徑只讀不探測。
    try:
        from data_fetcher import refresh_typhoon_state
        refresh_typhoon_state()
    except Exception as e:
        logger.warning(f"job_typhoon_watch: {e}")
        _job_failed_repeat("job_typhoon_watch", e, within=3600)


def _arrivals_kick() -> None:
    """公布巡查：其餘官方資料公布後也馬上去問（背景跑，不拖住這一輪）。每 5～20 分鐘一次，主機忙時跳過，下一輪再問。"""
    if _mem_hold("公布巡查") or _host_defer("公布巡查"):
        return
    from crawler import arrivals
    from scanner import scanner as _sc
    threading.Thread(target=arrivals.tick, kwargs={"busy": lambda: _sc.is_scanning}, daemon=True, name="arrivals").start()


def job_freshness_poll():
    try:
        # 先刷新颱風休市判定：若今日為臨時休市，freshness 的「應有日期」會自動退回上一個
        # 交易日，不再把「今天沒有資料」誤判成落後／抓取失敗而發假警報。
        from data_fetcher import refresh_typhoon_state
        try: refresh_typhoon_state()
        except Exception: pass
        import freshness
        res = freshness.job_poll() or {}
        _alert_overdue(res.get("overdue") or [])
    except Exception as e:
        logger.warning(f"job_freshness_poll: {e}")
        _job_failed_repeat("job_freshness_poll", e, within=4800)
    try:
        import sector_index
        sector_index.catch_up(datetime.now(TZ_TAIPEI))
    except Exception as e:
        logger.warning(f"類股指數補抓：{type(e).__name__}")
        _job_failed_repeat("job_freshness_poll:sector_index", e, within=4800)
    _arrivals_kick()


def job_freshness_quick():
    """公布時間附近每 2 分鐘試抓一次（法人、外資金額、期交所）；平常什麼都不做，見 freshness.job_quick。"""
    try:
        import freshness
        freshness.job_quick()
    except Exception as e:
        logger.warning(f"job_freshness_quick: {e}")
        _job_failed_repeat("job_freshness_quick", e, within=4800)


_overdue_prev = set()


def _alert_overdue(items):
    """★ 2026-12-04（資料新鮮度稽核 B1）：官方公布時間過了 90 分鐘仍沒抓到的資料，主動通知站主（原本只寫 log）。
    每種資料每個應有日期最多通知一次（6 小時內），新的落後項目會另外通知；會員端不顯示。
    連續兩輪輪詢都落後才通知（剛重啟時記憶體快取還空著，第一輪會誤判成沒有資料）。"""
    global _overdue_prev
    cur = {f"{it.get('key')}:{it.get('expected')}" for it in (items or [])}
    prev, _overdue_prev = _overdue_prev, cur
    for it in items or []:
        if f"{it.get('key')}:{it.get('expected')}" not in prev:
            continue
        try:
            h = it.get("late_min", 0) // 60
            _alert_once(f"late:{it.get('key')}:{it.get('expected')}",
                        f"資料落後：{it.get('name')}\n"
                        f"應有 {it.get('expected')}，目前 {it.get('date') or '無'}（已超過官方公布時間 {h} 小時 {it.get('late_min', 0) % 60} 分）\n"
                        f"來源：{it.get('source')}\n"
                        f"系統處置：每 5 分鐘自動重抓（含備援來源）；畫面照實標示資料日期，不以舊資料充當當日。",
                        "warning", ttl_sec=6 * 3600)
        except Exception as e:
            logger.warning(f"_alert_overdue: {e}")


def job_privacy_purge():
    try:
        import members
        members.purge_expired(force=True)
    except Exception as e:
        logger.warning(f"privacy purge: {type(e).__name__}")
        _job_failed("job_privacy_purge", e)
    try:                                         # 12/27：資安觀察紀錄（來源代號 30 天、事件 180 天、每小時統計 90 天）
        import security_events
        security_events.purge()
    except Exception as e:
        logger.warning(f"privacy purge security_events: {type(e).__name__}")
        _job_failed("job_privacy_purge", e)
    try:                                         # 12/28：通知去重紀錄 120 天、營收與財報取得日 420 天
        import my_notify
        my_notify.prune()
    except Exception as e:
        logger.warning(f"privacy purge my_notify: {type(e).__name__}")
        _job_failed("job_privacy_purge", e)


_HOLIDAY_CAL_ALERT_TTL = 7 * 86400     # 同一年度最多每週通知一次（跨實例以資料庫去重）
_HOLIDAY_CAL_SENT: dict = {}            # 年度 -> 本實例上次通知時間（資料庫去重失敗時仍守住每週一次）


def _check_holiday_calendar(now=None) -> bool:
    """DATA-12（12/06）：每年 11 月起，若靜態休市表還沒有明年，通知站主補上（只給站主；每週最多一次）。回傳是否有發通知。"""
    try:
        from data_fetcher import holiday_calendar_status
        st = holiday_calendar_status(now)
    except Exception as e:
        logger.warning(f"_check_holiday_calendar: {type(e).__name__}")
        return False
    if not st.get("check") or st.get("static"):
        return False
    y = st.get("year")
    if _time.time() - _HOLIDAY_CAL_SENT.get(y, 0) < _HOLIDAY_CAL_ALERT_TTL:
        return False
    off = {True: "證交所官方休市表目前查得到", False: "證交所官方休市表目前還查不到", None: "證交所官方休市表目前查詢失敗，無法確認是否有"}[st.get("official")]
    msg = (f"📅 明年（{y}）休市日曆尚未載入\n"
           f"程式內建的備援休市表（config.TW_MARKET_HOLIDAYS）還沒有 {y} 年；{off} {y} 年的日期。\n"
           f"影響：{y} 年起若官方休市表查詢失敗，平日國定假日會被當成開盤日（掃描、報告、資料新鮮度判斷都會受影響）。\n"
           f"處置：依證交所公告的 {y} 年休市日補進靜態表後部署。此通知每週最多一次。")
    # 不用 _alert_once：它在通知管道全部失敗時也算「已發」、一週內不再試。這裡只有至少一個管道送達才算數，
    # 失敗就撤銷去重登記，下一次日報前再試（12/06 Codex 審查）
    key = f"alert:holiday_calendar_missing:{y}"
    try:
        from state_store import store
        if not store.claim_notice(key, _HOLIDAY_CAL_ALERT_TTL):
            return False
    except Exception as e:
        store = None
        logger.warning(f"_check_holiday_calendar 去重失敗（仍照常發送）：{type(e).__name__}")
    try:
        import telegram_bot
        # 只送站主本人（private），不寫全站可見的系統通知；送達以站主的 Telegram 或備援 Email 為準（Codex 第 3 輪）
        ok = bool(telegram_bot.send_alert(msg, "warning", web_event=False, private=True))
    except Exception as e:
        logger.warning(f"_check_holiday_calendar 發送失敗：{type(e).__name__}")
        ok = False
    if not ok:
        try:
            if store is not None:
                store.release_notice(key)
        except Exception:
            pass
        return False
    _HOLIDAY_CAL_SENT[y] = _time.time()
    return True


def job_daily_health_report():
    """★ 2026-12-01 使用者要求「每日偵測然後回報 TG」：每天 08:40 做一次系統日報（正常也回報，
    讓站主分得出「沒事」與「監測本身壞了」；12/27 D1 起交易日沒有異常時併入 08:45 盤前彙整，不單獨發）。內容：健檢總結、異常／留意項目、證交所備用主機測試、
    今日 08:20 綜合定案狀態。"""
    try:                                   # 12/06 DATA-12：明年休市日曆檢查（獨立去重通知，失敗不影響日報）
        _check_holiday_calendar()
    except Exception as e:
        logger.warning(f"job_daily_health_report 休市日曆檢查：{type(e).__name__}")
    try:
        import health
        from state_store import store
        h = health.run_health()
        cnt = h.get("counts", {})
        verdict = h.get("verdict")
        head = {"ok": "✅ 全部正常", "warn": "⚠️ 有留意事項", "fail": "🚨 有異常"}.get(verdict, str(verdict))
        lines = [f"📋 每日系統健檢（{h.get('generated_at', '')[:16]}）",
                 f"整體：{head}（正常 {cnt.get('ok', 0)}、留意 {cnt.get('warn', 0)}、異常 {cnt.get('fail', 0)}、"
                 f"無法檢查 {cnt.get('unknown', 0)}）"]
        for lvl, mark in (("fail", "🚨 異常"), ("warn", "⚠️ 留意"), ("unknown", "❔ 無法檢查")):
            items = [i for sec in h.get("sections", []) for i in sec.get("items", []) if i.get("status") == lvl]
            if items:
                lines.append(f"{mark}：")
                lines += [f"• {i.get('name')}：{str(i.get('detail'))[:140]}" for i in items[:6]]
                if len(items) > 6:
                    lines.append(f"• …另 {len(items) - 6} 項（詳見網頁）")
        p = store.get_meta("twse_alt_probe", None) or {}
        if p.get("at"):
            t = datetime.fromtimestamp(float(p["at"]), TZ_TAIPEI).strftime("%m/%d %H:%M")
            ms = "、".join(f"{i.get('ms')}ms" for i in p.get("items") or [])
            lines.append(f"🔁 證交所備用主機 wwwc：{'連線正常' if p.get('ok') else '連線失敗'}（{t} 測試，{ms}）")
        else:
            lines.append("🔁 證交所備用主機 wwwc：尚未測試")
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        if datetime.now(TZ_TAIPEI).weekday() < 5:
            cd = store.get_meta(f"consensus_done:{today}", None)
            if isinstance(cd, dict):
                lines.append(f"📊 今日 08:20 綜合定案：已完成，推出 {len(cd.get('sent') or [])} 檔")
            else:
                lines.append("📊 今日 08:20 綜合定案：尚未完成（08:55 會備援定案；若是休市日可忽略）")
        try:                               # 1/1 操作紀錄的核對碼寄到通知裡，等於在資料庫以外另存一份
            import owner_audit
            lines.append(owner_audit.report_line())
        except Exception as e:
            logger.warning(f"job_daily_health_report 操作紀錄：{type(e).__name__}")
            lines.append("站主操作紀錄：這次無法讀取")
        if verdict in ("ok", "warn") and _brief_hold("health", "\n".join(lines)):
            return {"ok": True, "verdict": verdict, "held": True}      # 沒有異常：併入 08:45 盤前彙整（D1）；有異常照舊當下就發
        _notify_owner("\n".join(lines), "error" if verdict == "fail" else ("warning" if verdict == "warn" else "info"))
        _brief_hold("health", "📋 系統健檢：08:40 已另外通知，詳見上一則")
        return {"ok": True, "verdict": verdict}
    except Exception as e:
        logger.error(f"job_daily_health_report: {e}", exc_info=True)
        _notify_owner(f"🚨 每日系統健檢本身執行失敗：{e}", "error")
        return {"ok": False, "error": str(e)}


def job_twse_alt_probe():
    """證交所備用主機 wwwc.twse.com.tw 自我測試（主站正常時不會用到它，定期確認它連得上）。"""
    try:
        import twse_http
        from state_store import store
        prev_ok = (store.get_meta("twse_alt_probe_state", None) or {}).get("ok")
        r = twse_http.probe()
        if not r["ok"]:
            bad = "；".join(f"{i['name']}：{i.get('err') or ('HTTP ' + str(i.get('http')))}" for i in r["items"] if not i["ok"])
            _alert_once("twse_alt_probe", f"⚠️ 證交所備用主機測試失敗（主站正常時不影響資料，但主站故障時會少一層備援）：{bad}",
                        "warning", ttl_sec=6 * 3600)
        elif prev_ok is False:
            _notify_owner("✅ 證交所備用主機測試已恢復正常。", "info")
        store.set_meta("twse_alt_probe_state", {"ok": r["ok"], "at": r["at"]})
    except Exception as e:
        logger.warning(f"job_twse_alt_probe: {e}")
        _job_failed("job_twse_alt_probe", e)


def job_member_events(last: bool = False):
    """交易日開盤前：每位會員最多一則「早上彙整」，只列自己的自選股、持股與提醒；沒有事就不發。只讀已存的官方資料。
    除權息或法說會讀不到就先不發，等第二次（last）再試；到時仍讀不到的會寫明沒有列入（來源本身的告警由財經日曆負責）。"""
    if _tw_market_closed_today():
        return
    try:
        import my_notify
        n = my_notify.send_morning(last)
        logger.info("job_member_events: 官方資料暫時無法讀取，稍後再試" if n is None else f"job_member_events: {n} 位會員有早上彙整")
    except Exception as e:
        logger.warning(f"job_member_events: {type(e).__name__}")
        _job_failed("job_member_events", e)


def job_member_close(last: bool = False):
    """交易日傍晚：每位會員最多一則「收盤後彙整」（達到自己開啟的條件的股票，加上今天還沒通知過的公告）；沒有事就不發。
    官方收盤還沒齊就等下一次；最後一次仍沒有時只列公告，並通知站主。"""
    if _tw_market_closed_today():
        return
    try:
        import my_notify
        n = my_notify.send_close(last)
        logger.info("job_member_close: 今天的官方收盤還沒齊，稍後再試" if n is None else f"job_member_close: {n} 位會員有收盤後彙整")
    except Exception as e:
        logger.warning(f"job_member_close: {type(e).__name__}")
        _job_failed("job_member_close", e)


def job_member_notify():
    """約每 10 分鐘：重要公告發給有這檔的會員，並送出安靜時段累積的手機通知。
    只讀已存的資料，不碰 MIS。偶爾失敗下一輪會補，連續失敗才通知站主。"""
    try:
        import my_notify
        r = my_notify.tick()
        if r["members"] or any(r["new"].values()):
            logger.info(f"job_member_notify: 新公布 {r['new']}，{r['members']} 位會員有新通知")
    except Exception as e:
        logger.warning(f"job_member_notify: {type(e).__name__}")
        _job_failed_repeat("job_member_notify", e, within=3600)


def job_collect_inst():
    """收盤後把當天三大法人買賣超存進資料庫（T86 約 16:00 後陸續公布，晚上再補一次）。"""
    try:
        from data_fetcher import backfill_inst_daily
        from state_store import store
        backfill_inst_daily(store, want_days=30)
    except Exception as e:
        logger.warning(f"job_collect_inst: {e}")
        _job_failed("job_collect_inst", e)


def job_inst_recheck():
    """12/27 站主核准：證交所晚上會修訂前一天的投信與合計，早上掃描前再核對一次。"""
    if _tw_market_closed_today():
        return
    try:
        import inst_fix
        from state_store import store
        inst_fix.recheck(store)
    except Exception as e:
        logger.warning(f"job_inst_recheck: {type(e).__name__}: {e}")
        _job_failed("job_inst_recheck", e)


def job_inst_fix_once():
    """12/27 站主核准的兩批法人舊資料補正，只做一次（meta inst_fix_1227 有完成時間就不再跑）。"""
    try:
        from scanner import scanner
        if _mem_hold("法人舊資料補正") or scanner.is_scanning:
            return
        import inst_fix
        from state_store import store
        inst_fix.apply_audit_fix(store)
    except Exception as e:
        logger.error(f"job_inst_fix_once: {e}", exc_info=True)
        _job_failed("job_inst_fix_once", e)


def job_refresh_universe():
    logger.info("⏰ 品種清單更新")
    try:
        from stock_universe import refresh_universe_daily
        refresh_universe_daily()
    except Exception as e:
        logger.error(f"job_refresh_universe: {e}")
        _job_failed("job_refresh_universe", e)
    _keep_sector_index()


def _last_scan_tpe_date() -> str:
    """最近一次「完成」的盤後掃描日（台北時間 YYYY-MM-DD）。last_scan_at 存 UTC ISO，
    重啟後由資料庫還原；只有掃描真正跑完才會寫入，被砍掉的掃描不會寫。取不到回空字串。"""
    try:
        from scanner import scanner
        raw = scanner.last_scan_at or ""
        if not raw:
            return ""
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ_TAIPEI).strftime("%Y-%m-%d")
    except Exception:
        return ""


def _close_scan_done(today: str) -> bool:
    """★ 2026-12-05 稽核 NEW-06：今日 16:30 盤後掃描是否「整個跑完」。原本看 last_scan_at 的日期，但它在
    入帳、推播、結算之前就寫入，掃描在那之後被中斷仍會被當成完成，看門狗與開機補跑都不會補。改看掃描最後一步
    才寫的場次完成標記 scan_slot_done:{today}:1630（各補發場次的看門狗本來就看這個）。"""
    try:
        from state_store import store
        st, v = store.read_meta(f"scan_slot_done:{today}:1630")
        if st != "error":
            return bool(v)
    except Exception:
        pass
    return _last_scan_tpe_date() == today      # 資料庫暫時讀不到：退回舊判斷，避免誤報並白白消耗補跑額度


_SCAN_AUTORETRY_MAX = 2      # 每日自動補跑上限：防止「掃描→崩潰→重啟→補跑→崩潰」無限迴圈


def _scan_lease_busy(today: str, slot: str) -> bool:
    """★ 2026-12-06 SYS-02：這個場次的執行權是否正被（可能是另一台的）掃描持有。是＝那台正在跑，
    補跑只會被執行權擋下卻白白扣掉當日補跑次數，改走「稍後重查」。資料庫讀不到時回 False（照舊判斷）。"""
    try:
        from state_store import store
        return store.lease_active(f"scan:{today}:{slot}") is True
    except Exception:
        return False


def _autoretry_run(today: str):
    """自動補跑的執行體：被另一台的執行權擋下（它正在跑這個場次）時退回這次補跑額度（SYS-02／Codex R1#10）。"""
    err = None
    try:
        job_daily_scan()
    except Exception as e:
        err = e
        logger.error(f"_autoretry_run: 補跑拋出例外：{e}", exc_info=True)
    try:
        from scanner import scanner
        if err is not None or getattr(scanner, "last_skip_reason", None) != "lease_held":
            _autoretry_verify(today, err)
            return
        from state_store import store
        st = store.get_meta("scan_autoretry", {}) or {}
        if st.get("date") == today and int(st.get("n", 0) or 0) > 0:
            store.set_meta("scan_autoretry", dict(st, n=int(st["n"]) - 1, refunded="lease_held"))
            logger.info("_try_autoretry_scan: 另一個實例正在執行盤後掃描，本次不算補跑次數")
    except Exception as e:
        logger.warning(f"_autoretry_run: 退回補跑次數失敗: {e}")


def _autoretry_verify(today: str, err=None) -> bool:
    """★ 2026-12-26 資料引擎階段 1：補跑結束後再查一次完成標記。原本補跑一啟動就告訴站主「已自動補跑」，
    之後失敗、被跳過或中斷都沒有人知道。沒完成就告警（同一天只發一次；送不出去時釋放，下次還能再發）。"""
    done = _close_scan_done(today)
    try:
        from state_store import store
        st = store.get_meta("scan_autoretry", {}) or {}
        if st.get("date") == today:
            store.set_meta("scan_autoretry", dict(st, verified=bool(done),
                                                  verified_at=datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")))
    except Exception as e:
        logger.warning(f"_autoretry_verify: 記錄補跑結果失敗: {e}")
    if done:
        logger.info(f"_autoretry_verify: 今日（{today}）盤後掃描補跑後已確認完成")
        return True
    logger.error(f"_autoretry_verify: 今日（{today}）盤後掃描補跑結束後仍未完成")
    _alert_once(f"scan_autoretry_failed:{today}",
                f"🚨 盤後 16:30 掃描今天（{today}）自動補跑後仍未完成"
                + (f"（{type(err).__name__}）" if err is not None else "")
                + "，今日訊號、影子紀錄與結算可能不完整；請到「系統工具」的維運中心確認，或手動「立即掃描」", "error",
                ttl_sec=12 * 3600, release_on_fail=True)
    return False


def _try_autoretry_scan(today: str, reason: str) -> bool:
    """★ 2026-11-12：當日盤後掃描未完成時自動補跑一次（背景執行）。回傳是否已啟動補跑。
    背景：2026-11-11 16:40 一次部署把進行中的掃描（第 22/27 批）砍掉，當天訊號、影子收集、
    結算全部遺失；原本 watchdog 只發警示不補跑。推播只在掃描最後一步發出，被砍掉的掃描
    不會推出任何訊號，所以補跑不會造成重複推播。run_daily_scan 自帶非阻塞鎖，不會雙跑。"""
    try:
        from scanner import scanner
        from state_store import store
        if scanner.is_scanning:
            return False
        st = store.get_meta("scan_autoretry", {}) or {}
        n = int(st.get("n", 0)) if st.get("date") == today else 0
        if n >= _SCAN_AUTORETRY_MAX:
            logger.error(f"_try_autoretry_scan: 今日（{today}）已自動補跑 {n} 次仍未完成，停止補跑避免迴圈")
            return False
        store.set_meta("scan_autoretry", {"date": today, "n": n + 1, "reason": reason,
                                          "at": datetime.now(TZ_TAIPEI).isoformat(timespec="seconds")})
        threading.Thread(target=_autoretry_run, args=(today,), daemon=True, name="scan-autoretry").start()
        logger.warning(f"_try_autoretry_scan: 今日盤後掃描未完成，已自動補跑（第 {n + 1} 次，原因：{reason}）")
        return True
    except Exception as e:
        logger.error(f"_try_autoretry_scan: {e}", exc_info=True)
        return False


def job_unpushed_boot_check(attempt: int = 0, soon_used: int = 0):
    """開機對帳。attempt＝開機後第幾次（首次為 0），soon_used＝已用掉幾次 11 分鐘重查。
    還有未滿 10 分鐘、暫不判定的批次（例如舊實例在交接期間剛寫入）、資料庫暫時讀不到、或通知送不出去時，
    11 分鐘後再查（最多 4 次）；只剩另一台持有通知租約（它可能已在交接時被砍掉）時，等租約到期後再查。
    兩者同時出現時先照 11 分鐘。從開機首次起算總共最多 6 次，之後交給下一場掃描開始時的對帳（Codex 12/05 第4～6輪）。"""
    try:
        from scanner import scan_unpushed, UNPUSHED_NOTICE_LEASE_SEC
        r = scan_unpushed("開機對帳")
        if attempt >= 5:                                   # 已是第 6 次
            return
        soon = soon_used < 4 and (r["waiting"] or not r["read_ok"] or r.get("retry"))
        if not soon and not r.get("held"):
            return
        from datetime import timedelta as _td
        delay = 660 if soon else UNPUSHED_NOTICE_LEASE_SEC + 60
        scheduler.add_job(job_unpushed_boot_check, "date", run_date=datetime.now(TZ_TAIPEI) + _td(seconds=delay),
                          args=[attempt + 1, soon_used + (1 if soon else 0)], id="unpushed_boot_check",
                          replace_existing=True)
    except Exception as e:
        logger.error(f"job_unpushed_boot_check: {e}", exc_info=True)
        _job_failed("job_unpushed_boot_check", e)


def job_scan_boot_catchup():
    """★ 2026-11-12：啟動時補跑被砍掉的盤後掃描。條件：交易日、台北 16:35～21:00、
    今日盤後掃描尚未完成、目前沒有掃描在跑。典型情境＝部署／重啟剛好砍掉進行中的掃描。"""
    try:
        now = datetime.now(TZ_TAIPEI)
        if now.weekday() >= 5:
            return
        hm = now.hour * 60 + now.minute
        if not (16 * 60 + 35 <= hm <= 21 * 60):
            return
        from data_fetcher import get_market_session
        if get_market_session().get("session") == "holiday":
            return
        today = now.strftime("%Y-%m-%d")
        if _close_scan_done(today):
            return
        from scanner import scanner
        if scanner.is_scanning or _scan_lease_busy(today, "1630"):
            # 有其他掃描在跑（本機或另一台持有 16:30 執行權）：接上看門狗的重查（重啟前排的重查已隨舊進程消失）
            _watchdog_busy_recheck(today)
            return
        if _try_autoretry_scan(today, "啟動補跑（疑似部署／重啟砍掉掃描）"):
            try:
                from telegram_bot import send_alert
                send_alert(f"🔁 系統重啟後偵測到今日（{today}）盤後掃描未完成，已自動補跑（背景執行，完成後照常推播）", "warning")
            except Exception:
                pass
    except Exception as e:
        logger.error(f"job_scan_boot_catchup: {e}", exc_info=True)
        _job_failed("job_scan_boot_catchup", e)


def job_shadow_resolve(reason: str = "排程"):
    """★ 2026-11-12：影子／策略結算與掃描解耦。原本 shadow.resolve_pending() 只在盤後掃描的
    最後一步呼叫，掃描一被砍（部署、崩潰）就整天不結算——2026-11-11 起「已結算 8156」三十多小時
    不動、逾期卡單修正也遲遲無法生效，即此原因。本工作只讀資料庫既有日 K 快取（不對外連線、
    不改訊號決策、可重複執行），於啟動後與每日盤後獨立執行。掃描進行中則跳過（由掃描收尾結算）。"""
    try:
        from scanner import scanner
        if scanner.is_scanning:
            logger.info(f"⏰ 影子結算（{reason}）：掃描進行中，交由掃描收尾結算，本次跳過")
            return
        import shadow
        try:
            import jobrun
            jobrun.start("shadow_settle")
        except Exception:
            pass
        r = shadow.resolve_pending()
        logger.info(f"⏰ 影子結算（{reason}）完成：{r}")
        try:
            import jobrun
            jobrun.finish("shadow_settle", "ok", detail=f"{reason}")
        except Exception:
            pass
        try:
            # ★ 2026-11-12（S-P0-01）：Champion 軌定案——最後一腿真的出場或到期才寫 champion_r；
            # 並以真實 K 棒重驗舊值（舊值保留於 champion_r_legacy）。只讀資料庫、冪等。
            logger.info(f"⏰ Champion 軌定案（{reason}）完成：{shadow.finalize_champion_tracks()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve finalize_champion_tracks: {e}")
        try:
            logger.info(f"⏰ 出場 Challenger 定案（{reason}）完成：{shadow.finalize_alt_exit_tracks()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve finalize_alt_exit_tracks: {e}")
        try:     # ★ 2026-12-02：挑戰者策略（新量化）候選，與影子資料同一套結算
            import challenger
            logger.info(f"⏰ 挑戰者策略結算（{reason}）完成：{challenger.resolve_pending()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve challenger: {e}")
        try:
            logger.info(f"⏰ 影子資料品質（{reason}）：{shadow.data_quality_counts()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve data_quality_counts: {e}")
        try:
            logger.info(f"⏰ 影子血緣（{reason}，近 5 日依版本計數）：{shadow.lineage_summary()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve lineage_summary: {e}")
        # ★ 2026-11-13：影子資料品質門檻（全部應為 0）。未達標寫 ERROR、留事件，並每天最多推播一次。
        try:
            _slo = shadow.slo_report()
            if _slo["ok"]:
                logger.info(f"⏰ 影子資料品質門檻（{reason}）：全數達標 {_slo['counts']}")
            else:
                logger.error(f"⏰ 影子資料品質門檻（{reason}）未達標：{_slo['breaches']}")
                from state_store import store as _st
                _today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
                if _st.get_meta("shadow_slo_alert_date", "") != _today:
                    _st.set_meta("shadow_slo_alert_date", _today)
                    _st.add_event("risk", "影子追蹤資料品質未達標", f"未達標項目與筆數：{_slo['breaches']}")
                    try:
                        from telegram_bot import send_alert
                        send_alert(f"⚠️ 影子追蹤的資料品質沒有達標\n{_slo['breaches']}", "warning")
                    except Exception as e:
                        logger.warning(f"影子資料品質通知推播失敗: {e}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve slo_report: {e}")
        try:     # 12/31：勝率診斷彙總（只有數字的一行 [WINRATE] log；每日盤後一次，記憶體吃緊時略過）。1/2：四份統計都算好存著
            import mem_watch
            if reason == "盤後獨立結算" and not mem_watch.hold_low_priority():
                import kept
                logger.info(f"⏰ 研究統計存檔（{reason}）：{kept.refresh(mem_watch.hold_low_priority)}／4 份")
        except Exception as e:
            logger.warning(f"job_shadow_resolve kept: {e}")
        try:
            from strategies import store as _ss
            logger.info(f"⏰ 策略假想訊號結算（{reason}）完成：{_ss.resolve_pending()}")
        except Exception as e:
            logger.warning(f"job_shadow_resolve strategies: {e}")
    except Exception as e:
        logger.error(f"job_shadow_resolve: {e}", exc_info=True)
        _job_failed("job_shadow_resolve", e)


_WATCHDOG_RECHECK_MAX = 3      # 17:00 看門狗遇到「有掃描在跑」時，每 20 分鐘重查一次，最多 3 次


def _watchdog_busy_recheck(today: str, recheck: int = 0) -> None:
    """盤後場次未完成、但有其他掃描在跑：20 分鐘後再查一次，最多 _WATCHDOG_RECHECK_MAX 次，用完就告警。
    重查次數存資料庫（當日有效），部署／重啟後不歸零；開機補跑遇忙也走這裡（12/06 Codex 審查：
    原本重查只存在舊進程的排程器裡，重啟就消失）。資料庫讀不到時退回呼叫端給的次數。"""
    n = recheck
    try:
        from state_store import store
        st = store.get_meta("scan_watchdog_recheck", {}) or {}
        if isinstance(st, dict) and st.get("date") == today:
            n = max(n, int(st.get("n", 0) or 0))
    except Exception:
        pass
    if n < _WATCHDOG_RECHECK_MAX:
        try:
            from state_store import store
            store.set_meta("scan_watchdog_recheck", {"date": today, "n": n + 1})
        except Exception:
            pass
        logger.info(f"job_scan_watchdog: 今日掃描仍在進行中（尚未跑完），20 分鐘後重查（第 {n + 1} 次）")
        scheduler.add_job(job_scan_watchdog, "date", args=[n + 1],
                          run_date=datetime.now(TZ_TAIPEI) + __import__("datetime").timedelta(minutes=20),
                          id="scan_watchdog_recheck", replace_existing=True)
    else:
        logger.warning("job_scan_watchdog: 重查 3 次仍有掃描在跑、盤後場次未完成")
        _alert_once(f"scan_watchdog_busy:{today}",
                    f"⚠️ 盤後 16:30 掃描今天（{today}）到目前仍未完成，且一直有其他掃描在跑，系統未自動補跑；請到「系統工具」的維運中心確認", "warning",
                    ttl_sec=12 * 3600)


def job_scan_watchdog(recheck: int = 0):
    # ★ 新增：2026-09-16——稽核時發現過一次長達 5.5 天（2026-09-03 17:00 UTC～
    # 2026-09-09 03:34 UTC）完全無 log 的服務停擺，期間 3 個交易日完全沒有掃描
    # /推播，而且是使用者自己發現的，系統本身完全沒有機制會主動通知——這正是
    # 「資訊更新速度」問題裡最嚴重的一種：不是慢，是整個停了都不知道。這裡在
    # 每日 16:30 掃描理論上早該完成的時間點（17:00）自我檢查一次：如果
    # scanner.last_scan_at 的日期不是今天，代表當天的排程掃描沒有實際跑完
    # （不管是 process 被平台重啟、程式卡死、還是排程器本身失效），主動推播
    # 一則警示給機主，讓這類問題幾分鐘內就能被發現，不用再等好幾天才注意到。
    # 註：這個 watchdog 本身仍跑在同一個 process 內，如果整個 process 直接
    # 掛掉（像上次那樣），watchdog 也不會觸發——那種情況要靠 Render
    # healthCheckPath 設定讓平台自動偵測並重啟，兩者互補、缺一不可。
    # ★ 新增：2026-09-25——同 job_daily_scan 的修正：國定假日當天 job_daily_scan
    # 會主動跳過（見上方說明），這裡如果不一起跳過，watchdog 會誤以為「今天
    # 掃描沒跑」而發假警報。用同一份 config.py TW_MARKET_HOLIDAYS 判斷。
    from data_fetcher import get_market_session
    if get_market_session().get("session") == "holiday":
        logger.info("⏰ 排程健康檢查：今天是國定假日休市，今日本就不會有掃描，跳過本次檢查")
        return
    logger.info("⏰ 排程健康檢查")
    try:
        from scanner import scanner
        from telegram_bot import send_alert
        today = datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d")
        done  = _close_scan_done(today)
        # ★ 2026-11-12：掃描仍在進行中＝慢、不是沒跑，原本會誤報「沒有執行」，改為只記錄不告警
        if not done and (scanner.is_scanning or _scan_lease_busy(today, "1630")):
            # 12/06 系統檢查：在跑的可能是站主手動掃描而非 16:30 場次；手動掃描若之後失敗，原本當天沒有人再補。
            # 改為 20 分鐘後再看一次 1630 完成標記（最多 3 次），仍未完成就照常補跑／告警。
            # SYS-02：另一台持有 16:30 執行權（部署交接）也走重查，不扣自動補跑次數
            _watchdog_busy_recheck(today, recheck)
            return
        if not done:
            # ★ 2026-11-12：原本只發警示、要人手動補跑（2026-11-11 掃描被部署砍掉即因此整天遺失）。
            # 改為自動補跑一次（每日上限 _SCAN_AUTORETRY_MAX），警示內容同步說明是否已補跑。
            retried = _try_autoretry_scan(today, "17:00 看門狗偵測未完成")
            msg = (
                f"🚨 排程異常：預定 16:30 的每日掃描今天（{today}）沒有跑完\n"
                f"上次盤後掃描產生結果的時間：{scanner.last_scan_at or '從未執行過'}（之後的入帳、推播、結算步驟不一定跑完）\n"
                + ("✅ 已自動補跑今日掃描（背景執行，完成後照常推播）" if retried else
                   "⚠️ 今日自動補跑已達上限仍未完成，請檢查 Render 服務狀態或至網站手動觸發「立即掃描」")
            )
            logger.error(f"job_scan_watchdog: 今日掃描未完成，last_scan_at={scanner.last_scan_at}，自動補跑={retried}")
            send_alert(msg, "error")
        else:
            logger.info(f"job_scan_watchdog: 今日掃描已正常執行 last_scan_at={scanner.last_scan_at}")
    except Exception as e:
        logger.error(f"job_scan_watchdog: {e}", exc_info=True)
        _job_failed("job_scan_watchdog", e)

_RESTART_DRAIN_SEC = 45
_self_restart = False            # 正在自我重啟（gunicorn.conf.py 的 worker_exit 看這個決定要不要設結束期限）


def _other_jobs_running() -> int:
    """目前還在執行的排程工作數（不含呼叫者自己）。執行器做完工作會留下數值 0 的鍵，所以要看數值、不能看鍵。"""
    try:
        ex = scheduler._executors.get("default")
        return max(0, sum(v for v in dict(ex._instances).values() if v > 0) - 1)
    except Exception:
        return 0


def _drain_jobs(limit: float = _RESTART_DRAIN_SEC, step: float = 0.5) -> float:
    """等其他排程工作做完，最多 limit 秒；回傳實際等了幾秒。等待期間網站照常服務。"""
    t0 = _time.monotonic()
    while _other_jobs_running() and _time.monotonic() - t0 < limit:
        _time.sleep(step)
    return _time.monotonic() - t0


def _mark_planned_restart(ts: float) -> None:
    """標記「預定重啟」，讓重啟後的 job_boot_restart_notice 不誤報成異常重啟；0＝清掉。寫不進去只記日誌，不影響重啟。"""
    try:
        from state_store import store
        if store.set_meta("planned_restart_ts", ts) is False:
            logger.warning("預定重啟旗標沒有寫進去，重啟後可能多一則通知")
    except Exception as e:
        logger.warning(f"預定重啟旗標寫入失敗（不影響重啟）：{type(e).__name__}")


def job_pre_scan_restart():
    # ★ 新增：2026-09-18——2026-09-03 已發生過一次、2026-09-18 又重演的同一種
    # 故障：本服務是 Render 0.5c/512MB 方案，即使 data_fetcher._cache 已經加了
    # 400 筆上限（見 2026-09-03 那次修正），實測用 Render memory_usage 指標
    # 確認：2026-09-18 08:25（當天掃描都還沒開始）常駐記憶體就已經
    # 512,888,830 bytes，而 512MB 方案的實際上限是 536,870,900 bytes——閒置時
    # 就已經用掉約 95%，掃描一開始再疊加（yfinance/pandas 大量 DataFrame 物件
    # 造成的 CPython/glibc malloc 記憶體碎片化，不是 _cache 字典本身能解釋的，
    # gc.collect() 也無法讓 glibc 把已釋放但碎片化的記憶體真的還給作業系統），
    # 15 分鐘內就衝破上限，Render 平台直接把整個 container 判定超限、強制重啟
    # ——這次是 08:45（掃描才跑到 18 批中的第 10~11 批），當天所有已找到的
    # 訊號（含好幾檔 A 級）全部遺失、沒有推播到 Telegram，使用者只收到 17:00
    # job_scan_watchdog 事後才發出的異常警示。
    #
    # 治本地重寫整個掃描的記憶體使用方式風險太高（本機沒有能重現 880 檔即時
    # 行情負載的測試環境可驗證改動是否安全），這裡改用業界常見、風險低很多的
    # 作法：讓 gunicorn 這個唯一的 worker process，在每天掃描「開始之前」
    # （16:15——refresh_universe 16:00 已跑完、daily_scan 16:30 還沒開始的
    # 安全空檔）自己送 SIGTERM 結束自己。gunicorn master 偵測到 worker 程序
    # 消失後會自動生一個全新 worker（跟 gunicorn 內建 --timeout/--max-requests
    # 的自我回收機制原理完全一樣），讓 16:30 的掃描從乾淨的記憶體基準（實測
    # 重啟後約 98MB）開始跑，而不是從已經逼近上限的 ~490MB 開始，大幅拉開
    # OOM 前的安全餘裕。若 16:15 當下剛好有掃描正在進行中（例如使用者從
    # 網站手動觸發「立即掃描」），則跳過本次重啟，避免腰斬正在跑的掃描。
    logger.info("⏰ 掃描前記憶體重置檢查")
    try:
        from data_fetcher import get_market_session
        if get_market_session().get("session") in ("holiday", "weekend"):
            logger.info("job_pre_scan_restart: 今天休市、16:30 不會掃描，不主動重啟")
            return
    except Exception as e:
        logger.warning(f"job_pre_scan_restart: 休市判斷失敗（{e}），照常執行")
        _job_failed("job_pre_scan_restart", e)
    try:
        from scanner import scanner
        if scanner.is_scanning:
            logger.warning("job_pre_scan_restart: 目前有掃描正在進行中，跳過本次重啟")
            return
        logger.info("job_pre_scan_restart: 主動重啟 worker 以重置記憶體基準（16:30 掃描前）")
        # 2026-12-20：先暫停排程再結束 worker。原本 worker 關閉執行緒池時排程器還在送工作，
        # 每天 16:15 在錯誤日誌留下「cannot schedule new futures after shutdown」兩筆假錯誤。
        # 保險：60 秒後 worker 若還在（重啟沒發生），自動恢復排程，不會永久停擺。
        # 12/27：暫停後先等同時在跑的工作做完（最多 45 秒）再結束。舊 worker 要等工作做完才會退出、新 worker
        # 才會啟動，直接送訊號的話這段時間網站沒有回應（本機重現 9.3 秒；先等待則為 0.05 秒）。
        try:
            scheduler.pause()
            _w = _drain_jobs()
            if _w >= 1:
                logger.info(f"job_pre_scan_restart: 等其他工作結束 {_w:.0f} 秒")
            _rt = threading.Timer(60, scheduler.resume)
            _rt.daemon = True
            _rt.start()
        except Exception as _e:
            logger.warning(f"job_pre_scan_restart: 暫停排程失敗（不影響重啟）：{type(_e).__name__}")
        if scanner.is_scanning:                     # 等待期間有人從網站按了立即掃描
            logger.warning("job_pre_scan_restart: 等待期間開始了掃描，取消本次重啟")
            scheduler.resume()
            return
        _mark_planned_restart(_time.time())         # 1/2：確定要重啟才標；原本先標，臨時取消後旗標還在，5 分鐘內真的異常重啟不會通知
        global _self_restart
        _self_restart = True
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except Exception:
            _self_restart = False
            _mark_planned_restart(0)
            raise
    except Exception as e:
        logger.error(f"job_pre_scan_restart: {e}", exc_info=True)
        _job_failed("job_pre_scan_restart", e)

# ★ 2026-11-04（Phase 1 維運：錯誤監控與告警）——run_health() 已是完整的資料品質/系統健檢，
# 但只是「頁面要你去看」。這裡加主動監控：排程定時跑健檢，verdict=fail 時主動 Telegram 通知站主
# （去重＋節流：新發生的異常立即通知、持續異常每 6 小時最多再提醒一次、恢復正常通知一次），
# 讓資料來源掛掉/排程停擺/DB 異常等能第一時間被看見，而不是等到開頁面才發現。
_HEALTH_WATCH_KEY = "health_watch_state"
_HEALTH_ALERT_THROTTLE_SEC = 6 * 3600
_HEALTH_WARN_RENOTIFY_SEC = 12 * 3600


def _notify_owner(message: str, level: str = "info", private: bool = False) -> bool:
    """送系統通知給站主（Telegram 優先，另寫入網頁通知中心）。失敗不拋出。
    private=True：只送站主本人（不送其他管理員；2026-12-06 起新增的系統告警一律用這個）。
    W10b 第 4 輪複審 #4：回傳 send_alert() 的結果（是否至少有一個管道收下），不再丟棄；既有呼叫端都忽略回傳值。"""
    try:
        import telegram_bot
        if private:
            return bool(telegram_bot.send_alert(message, level, private=True))
        return bool(telegram_bot.send_alert(message, level))
    except Exception as e:
        logger.warning(f"_notify_owner: {e}")
        return False


def _notify_owner_now(message: str) -> bool:
    """合併通知專用：直接送站主，不再合併；原文各自已在網頁通知，這裡不重複寫。"""
    import telegram_bot
    return bool(telegram_bot.send_alert(message, "warning", web_event=False, private=True))


def _alert_once(key: str, message: str, level: str = "error", ttl_sec: int = 1800, private: bool = False,
                release_on_fail: bool = False) -> bool:
    """★ 2026-11-05：去重告警。ttl_sec 秒內同一 key 只發一次 Telegram（跨實例共用 DB 去重），
    避免反覆失敗的狀況把站主的 Telegram 洗版。send_alert 本身無節流，所以凡是「可能短時間
    內重複觸發」的自動告警都該走這裡。去重判斷失敗時寧可發送（不漏告警）。回傳是否實際發送。
    注意：True 只表示「去重通過、已呼叫通知」，不代表送達（既有呼叫端與測試依此語意，維持不變）；
    需要真實送達結果、且資料庫可能卡住的路徑改用 _alert_owner_bounded（W10b 第 4 輪複審 #4）。
    release_on_fail=True：所有管道（Telegram、備援信、網頁通知）都沒收下時釋放去重登記並回 False，
    下一次複查還能再發（P0 租約 Codex 第 8 輪 M6：原本送不出去也佔掉整段去重時間）。"""
    try:
        from state_store import store
        if not store.claim_notice("alert:" + key, ttl_sec):
            logger.info(f"_alert_once: {key} 於 {ttl_sec}s 內已通知過，略過重複")
            return False
    except Exception as e:
        logger.warning(f"_alert_once 去重失敗（仍照常發送）：{e}")
    if private:
        ok = _notify_owner(message, level, private=True)
    else:
        ok = _notify_owner(message, level)
    if release_on_fail and not ok:
        try:
            from state_store import store
            store.release_notice("alert:" + key)
        except Exception as e:
            logger.warning(f"_alert_once 釋放去重登記失敗：{e}")
        return False
    return True


_OWNER_ALERT_DB_SEC = 3.0       # W10b 第 4 輪複審 #2：站主告警前每個資料庫步驟最多等幾秒（只用在資料庫可能卡住的告警路徑）
_OWNER_ALERT_MAIL_SEC = 30.0    # Email 備援（SMTP 本身逾時 20 秒，另含去重／計數的資料庫步驟）


def _bounded(fn, default, timeout: Optional[float] = None, what: str = ""):
    """W10b 第 4 輪複審 #2：在背景執行緒跑 fn，最多等 timeout 秒（預設 _OWNER_ALERT_DB_SEC）；逾時或例外回 default，不拋出。
    執行緒內另設 Postgres statement_timeout（state_store.statement_timeout 是執行緒區域設定，只影響這個執行緒的交易），
    伺服器端卡住的查詢也會被取消。逾時後執行緒留在背景（daemon），不再等它；只給「資料庫卡住也要通知站主」的路徑用。"""
    timeout = _OWNER_ALERT_DB_SEC if timeout is None else timeout
    box = {}

    def run():
        try:
            from state_store import statement_timeout
            with statement_timeout(max(1, int(timeout * 1000))):
                box["v"] = fn()
        except Exception as e:
            box["e"] = e
    th = threading.Thread(target=run, name=f"bounded:{what}", daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        logger.warning(f"[站主告警] {what}超過 {timeout:g} 秒未完成（資料庫可能卡住），略過這一步")
        return default
    if "e" in box:
        logger.warning(f"[站主告警] {what}失敗（略過這一步）：{box['e']}")
        return default
    return box.get("v", default)


def _alert_owner_bounded(key: str, message: str, level: str = "warning", ttl_sec: int = 1800) -> bool:
    """W10b 第 4 輪複審 #2／#4：資料庫可能卡住時仍要送到站主的告警（報告提交結果不明＋跨過推播期限）。
    去重鍵與 _alert_once 相同（alert:<key>），但送到 Telegram 之前的每個資料庫步驟都有時間上限：
    ① 告警去重逾時／失敗 → 照常發送；② 不查訂閱名單，直接送設定的 TELEGRAM_CHAT_ID（站主本人）；
    ③ 訊息去重（與 send_message 同一個鍵）逾時／失敗 → 略過去重直接送；④ Telegram 送不到（警告／錯誤）→ Email 備援；
    ⑤ 最後寫網頁通知中心（同樣有上限）。回傳是否真的送到站主（Telegram 或 Email），不是「已呼叫通知函式」。
    第 5 輪複審 #2：訊息去重鍵已存在＝有人登記過，不等於已送達：不再送 Telegram，但照樣走 Email 備援（寧可多一封 Email）。"""
    import hashlib
    import telegram_bot
    from state_store import store
    message = redact.text(message)
    if _bounded(lambda: store.claim_notice("alert:" + key, ttl_sec), None, what="告警去重") is False:
        logger.info(f"_alert_owner_bounded: {key} 於 {ttl_sec}s 內已通知過，略過重複")
        return False
    chat = str(getattr(telegram_bot, "TELEGRAM_CHAT_ID", "") or "").strip()
    tg_ok = False
    if chat and getattr(telegram_bot, "TELEGRAM_BOT_TOKEN", ""):
        import tg_layout
        _rich, _text = tg_layout.alert(message, level, telegram_bot.plain)
        for text, pm in ((_rich, "HTML"), (_text, "")):
            dk = "tg:" + chat + ":" + hashlib.sha1(text.encode("utf-8"), usedforsecurity=False).hexdigest()
            dup = _bounded(lambda dk=dk: store.claim_notice(dk, 600), None, what="訊息去重")
            if dup is False:
                # 第 5 輪複審 #2：鍵已存在只代表有人登記過（可能仍在傳送、也可能失敗），不算送達；
                # 不再送 Telegram（避免同內容重複），改由下面的 Email 備援判斷（Email 另有 30 分鐘同內容去重）
                logger.info(f"_alert_owner_bounded: {key} 相同內容 10 分鐘內已有登記，不重送 Telegram、不視為已送達")
                break
            try:
                ok = bool(telegram_bot._send_with_retry(chat, text, pm, 3))
            except Exception as e:
                logger.warning(f"_alert_owner_bounded Telegram 失敗：{e}")
                ok = False
            if ok:
                tg_ok = True
                break
            if dup is True:                        # 這次登記的去重鍵：送失敗就釋放（同樣有上限）
                _bounded(lambda dk=dk: store.release_notice(dk), None, what="釋放訊息去重")
    mail_ok = False
    if not tg_ok and level in ("warning", "error"):
        mail_ok = bool(_bounded(lambda: telegram_bot._email_alert(telegram_bot.mail_subject(message, level), telegram_bot.mail_body(message, level)), False,
                                timeout=_OWNER_ALERT_MAIL_SEC, what="Email 備援"))
    import tg_layout
    title = tg_layout.title(message, level, telegram_bot.plain)
    _bounded(lambda: store.add_event("system", title, message), None, what="網頁通知中心")
    if not (tg_ok or mail_ok):
        logger.error(f"_alert_owner_bounded: {key} 沒有送到站主（Telegram 與 Email 都失敗）")
    return tg_ok or mail_ok


def _when(t) -> str:
    """排程時間寫成「01/04 16:30」；不是時間就顯示「—」。"""
    try:
        return t.astimezone(TZ_TAIPEI).strftime("%m/%d %H:%M")
    except Exception:
        return "—"


def _on_job_error(event):
    """★ 2026-11-05（主動告警更完善）：排程器全域監聽器。任何排程工作丟出未捕捉例外時，
    主動 Telegram 通知站主——補上「工作各自 try/except 才會通知、沒包到的例外只進 log」的缺口。
    去重：同一工作＋同一錯誤型別 30 分鐘最多一則（盤中檢查等每分鐘工作若持續失敗也不會洗版）。"""
    try:
        jid = getattr(event, "job_id", "?")
        exc = getattr(event, "exception", None)
        if exc is None:
            return
        etype = type(exc).__name__
        msg = notice_words.failed(jid, etype, redact.text(exc)[:200])
        _alert_once(f"joberr:{jid}:{etype}", msg, "error", ttl_sec=1800)
    except Exception as e:
        logger.warning(f"_on_job_error: {e}")


# 每分鐘／每幾分鐘的暖快取工作漏一次下一輪就補上，不需要通知站主
_MISSED_QUIET = {"hot_quotes", "intraday_check", "market_overview_warm", "world_warm", "warm_instrument", "econ_warm", "positions_warm", "watch_ohlcv_warm",
                 # 高頻、下一輪就會再跑，且另有資料落後／MIS 不足告警把關的工作：漏一輪不通知（避免主機忙時洗版）
                 "scheduler_tick", "intraday_snapshot", "final_bars", "freshness_poll", "freshness_poll_offhours",
                 "typhoon_watch", "news_watch", "revenue_watch", "official_bars_backfill",
                 "index_tick", "freshness_quick", "op_confirm_sweep", "warm_research_maps", "mem_summary",      # 1/1 審查
                 "report_delivery_retry"}       # 每 10 分鐘，漏一輪下一輪就補；過期另有站主事件


def _on_job_missed(event):
    """★ 2026-12-04（資料新鮮度稽核 B4）：排程工作超過寬限時間仍沒能開始（執行緒池塞住、主機暫停）時通知站主。
    原本只監聽「執行失敗」，整場沒跑到只會在 log 留一行 "was missed by"。同一工作 1 小時最多一則。"""
    try:
        jid = getattr(event, "job_id", "?")
        logger.warning(f"排程工作「{jid}」錯過預定時間（{getattr(event, 'scheduled_run_time', '?')}）")
        if jid in _MISSED_QUIET:
            return
        _alert_once(f"jobmissed:{jid}",
                    f"排程工作「{notice_words.job(jid)}」錯過預定時間、這一輪沒有執行\n"
                    f"預定：{_when(getattr(event, 'scheduled_run_time', None))}\n"
                    f"可能原因：主機忙碌或剛重新啟動。資料類的工作下一輪會補抓；掃描或報告請到「系統工具」確認。",
                    "warning", ttl_sec=3600)
    except Exception as e:
        logger.warning(f"_on_job_missed: {e}")


def _on_job_max_instances(event):
    """12/20 系統稽核：上一輪還沒跑完、這一輪因「同一工作只能跑一份」被跳過（APScheduler EVENT_JOB_MAX_INSTANCES）。
    原本只監聽執行失敗與錯過時間，這種「卡住」不會告警。高頻工作（_MISSED_QUIET）只記 log；其餘同一工作 1 小時最多一則。"""
    try:
        jid = getattr(event, "job_id", "?")
        logger.warning(f"排程工作「{jid}」上一輪還沒結束，這一輪略過")
        if jid in _MISSED_QUIET:
            return
        _alert_once(f"jobbusy:{jid}",
                    f"排程工作「{notice_words.job(jid)}」上一輪還沒結束，這一輪被略過\n"
                    f"預定：{'、'.join(_when(t) for t in (getattr(event, 'scheduled_run_times', None) or [])) or '—'}\n"
                    f"可能原因：外部來源或資料庫回應很慢。下一輪會再跑；連續收到時請到「系統工具」看這項工作的最近結果。",
                    "warning", ttl_sec=3600)
    except Exception as e:
        logger.warning(f"_on_job_max_instances: {e}")


def _restart_notice_due(now, planned_ts, now_ts) -> bool:
    """純函式（可測）：此次啟動是否該通知站主「交易時段非預定重啟」。
    條件：平日、落在盤前掃描（08:15–08:50）或盤後掃描（16:15–16:45）時段、且非剛剛的預定重啟
    （job_pre_scan_restart 在 16:15 SIGTERM 前會寫 planned_restart_ts）。這兩個時段重啟最可能
    造成訊號在掃描中途遺失（見 job_pre_scan_restart 說明的 2026-09-18 OOM 事件）。"""
    if now.weekday() >= 5:
        return False
    if planned_ts and (now_ts - float(planned_ts) < 300):
        return False                                     # 剛剛是 16:15 的預定重啟，不通知
    hm = (now.hour, now.minute)
    return ((8, 15) <= hm <= (8, 50)) or ((16, 15) <= hm <= (16, 45))


def job_boot_restart_notice():
    """★ 2026-11-05：每次啟動約 30 秒後檢查——若是交易掃描時段的非預定重啟（例如 OOM），
    立即 Telegram 通知站主，而不是等 17:00 的 watchdog 事後才發現。去重：10 分鐘一則。"""
    try:
        from state_store import store
        import time as _t
        planned = store.get_meta("planned_restart_ts", 0) or 0
        now = datetime.now(TZ_TAIPEI)
        if planned and (_t.time() - float(planned) < 300):
            store.set_meta("planned_restart_ts", 0)       # 預定重啟：清旗標、不通知
            logger.info("job_boot_restart_notice: 預定重啟，略過通知")
            return
        if _restart_notice_due(now, planned, _t.time()):
            _alert_once("boot_unexpected",
                        (f"⚠️ 服務在掃描時段（{now.strftime('%H:%M')}）重新啟動了（非預定）。\n"
                         f"若當下正在掃描，部分訊號可能未完成推播；請留意稍後的盤後報告是否完整，"
                         f"必要時至網站手動觸發「立即掃描」。"),
                        "warning", ttl_sec=600)
    except Exception as e:
        logger.warning(f"job_boot_restart_notice: {e}")
        _job_failed("job_boot_restart_notice", e)


_HEALTH_WATCH_LAST: dict = {}    # 上一次健檢狀態（DB 讀不到時的備援，避免節流歸零）


def job_health_watch():
    """定時健檢＋異常主動告警。回傳摘要（也供 /api/admin/health_watch 手動觸發檢視）。"""
    try:
        _resend_unsent()                            # 1/2：沒送出的通知每小時補送一次（原本要等隔天早上，週六的要等到週一）
    except Exception as e:
        logger.warning(f"job_health_watch 補送通知：{type(e).__name__}")
        _job_failed_repeat("job_health_watch 補送通知", e, 6 * 3600)
    try:
        import health
        from state_store import store
        h = health.run_health()
        verdict = h.get("verdict")
        fails = [f"{i.get('name')}：{i.get('detail')}"
                 for sec in h.get("sections", []) for i in sec.get("items", []) if i.get("status") == "fail"]
        st, prev_state = store.read_meta(_HEALTH_WATCH_KEY)
        if st == "ok":
            prev_state = prev_state if isinstance(prev_state, dict) else {}
        else:
            # 12/16 系統審查：DB 讀取失敗時原本把狀態歸零，fail 的 6 小時節流與留意項的 12 小時不重複都失效，
            # DB 故障期間每小時重複告警。改用本程序上一次成功讀寫的狀態。
            prev_state = dict(_HEALTH_WATCH_LAST)
        prev, last_alert = prev_state.get("verdict"), prev_state.get("last_alert_at")
        now = datetime.now(timezone.utc)
        should_alert = False
        if verdict == "fail":
            if prev != "fail" or not last_alert:
                should_alert = True                       # 新發生的異常：立即通知
            else:
                try:
                    should_alert = (now - datetime.fromisoformat(last_alert)).total_seconds() > _HEALTH_ALERT_THROTTLE_SEC
                except Exception:
                    should_alert = True                   # 持續異常：每 6 小時最多再提醒一次
        recovered = verdict != "fail" and (prev == "fail" or bool(prev_state.get("recover_untold")))
        told = None                                   # False＝每個管道都沒收下（1/2）：不記成已通知，下一輪再送
        if should_alert:
            told = _notify_owner("系統健檢有 {n} 項異常\n{body}{more}".format(
                n=h.get("counts", {}).get("fail", 0), body="\n".join("• " + f for f in fails[:8]),
                more=(f"\n• 另有 {len(fails) - 8} 項異常，明細在「系統工具」的系統健檢" if len(fails) > 8 else "")), "error")
        elif recovered:
            # ★ 2026-12-02 Codex 審查 [06]：fail 降為 warn 時原本也寫「恢復正常」，會讓人以為全部沒事
            if verdict == "ok":
                told = _notify_owner("✅ 系統健檢已恢復正常。", "info")
            else:
                told = _notify_owner("系統健檢的異常已解除，仍有需要留意的項目；明細在「系統工具」的系統健檢。", "info")
        # ★ 2026-12-01 使用者要求「一旦抓到問題就即時回報」：原本只有 fail 會通知，warn／unknown（留意、檢查無法完成，
        # 例如三大法人取不到、證交所備用主機連不上）要等人上網頁才看得到。改為「新出現」的留意項目立即通知一次；
        # 同一項 12 小時內不重複，消失後再出現會再通知。異常（fail）照原規則。
        warns = {f"{i.get('name')}": i.get("detail") for sec in h.get("sections", []) for i in sec.get("items", [])
                 if i.get("status") in ("warn", "unknown")}
        seen = prev_state.get("warn_seen") if isinstance(prev_state.get("warn_seen"), dict) else {}
        new_warns = []
        for name in warns:
            try:
                last = datetime.fromisoformat(seen[name]) if name in seen else None
            except Exception:
                last = None
            if last is None or (now - last).total_seconds() > _HEALTH_WARN_RENOTIFY_SEC:
                new_warns.append(name)
        warned = None
        if new_warns:
            warned = _notify_owner("系統健檢新增 {n} 項留意事項\n{body}{more}\n同一項 12 小時內不重複通知；明細在「系統工具」的系統健檢。".format(
                n=len(new_warns), body="\n".join(f"• {k}：{str(warns[k])[:160]}" for k in new_warns[:8]),
                more=(f"\n• 另有 {len(new_warns) - 8} 項" if len(new_warns) > 8 else "")), "warning")
        warn_seen = {k: (now.isoformat() if k in new_warns else seen.get(k, now.isoformat())) for k in warns
                     if not (warned is False and k in new_warns)}
        _state = {
            "verdict": verdict, "recover_untold": recovered and told is False, "fail_count": h.get("counts", {}).get("fail", 0),
            "checked_at": now.isoformat(), "warn_seen": warn_seen,
            "last_alert_at": None if should_alert and told is False else now.isoformat() if should_alert else last_alert}
        _HEALTH_WATCH_LAST.clear()
        _HEALTH_WATCH_LAST.update(_state)
        store.set_meta(_HEALTH_WATCH_KEY, _state)
        # 2026-12-10：同步回報站主的 TARC 控制台（沒設定 TARC_URL／TARC_INGEST_TOKEN 就不送；失敗不影響健檢）
        try:
            import tarc_report
            tarc_report.report_health(verdict, should_alert, recovered,
                                      [i.get("name") for sec in h.get("sections", []) for i in sec.get("items", [])
                                       if i.get("status") == "fail"])
        except Exception as e:
            logger.warning(f"job_health_watch: tarc_report {type(e).__name__}")
        logger.info(f"job_health_watch: verdict={verdict} fails={len(fails)} alerted={should_alert}")
        return {"ok": True, "verdict": verdict, "fails": len(fails), "alerted": should_alert, "recovered": recovered,
                "new_warns": new_warns}
    except Exception as e:
        logger.error(f"job_health_watch: {e}", exc_info=True)
        _job_failed("job_health_watch", e)
        return {"ok": False, "error": str(e)}


def _scheduler_tick():
    try:
        import jobrun
        jobrun.tick()
    except Exception as e:
        logger.warning(f"_scheduler_tick: {e}")
        _job_failed_repeat("scheduler_tick", e, within=600)
    try:
        import uptime
        uptime.tick()         # 12/31 站主驗收標準：可用率
    except Exception as e:
        logger.warning(f"_scheduler_tick uptime: {type(e).__name__}")
        _job_failed_repeat("uptime_tick", e, within=600)
    try:
        import notice_hold
        notice_hold.flush(lambda m: _notify_owner_now(m))      # 1/2：合併通知等滿時間就送
    except Exception as e:
        logger.warning(f"_scheduler_tick notice_hold: {type(e).__name__}")
        _job_failed_repeat("scheduler_tick", e, within=600)
    import mem_watch
    mem_watch.tick()          # 12/27：每分鐘看一次記憶體占比（80% 以上才處置，自己不丟例外）
