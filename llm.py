"""多供應商 LLM 介面（2026-10-18）。

使用者不想被單一 ANTHROPIC_API_KEY 綁住，要求免費替代方案。這裡提供一個統一的
complete()，依環境變數自動挑一個「有金鑰」的供應商；全部都沒設時回 None，呼叫端
（reports.py）會自動退回規則式摘要。全部用 requests 直接打 REST，不綁任何 SDK。

支援（依出現順序；前一家失敗就改用下一家，或用 LLM_PROVIDER 強制指定第一家）：
  - gemini：Google Gemini 免費版（免費、免信用卡）。金鑰 GEMINI_API_KEY（或 GOOGLE_API_KEY）。
  - anthropic：Claude（付費）。金鑰 ANTHROPIC_API_KEY。2026-12-03 使用者：「AI 財報用 Gemini 一旦出現問題，
    改用 Anthropic 的 Claude」→ 排在 Gemini 之後第一順位。
  - groq  ：Groq（gpt-oss-120b，免費、免信用卡、速度快）。金鑰 GROQ_API_KEY。

資料安全：送出的只有公開市場數據與公開新聞標題，不含機敏資料；金鑰只讀環境變數、
不寫入任何日誌或回應。
"""
from __future__ import annotations
import copy
import json
import os
import logging
import re
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

logger = logging.getLogger(__name__)


# ── 用量統計（token）：各家 API 回傳的 usage 原本被丟掉，這裡累積起來供站主查看 ──
# 只記 token 數、呼叫次數與估算成本，不存內容。
# ★ 12/05 稽核 F-06（Codex 審查後）：讀不到、格式不對或寫入失敗都保留暫存，下次記帳或查額度時再補寫；
#   暫存還沒寫進資料庫前，Claude 額度一律視為「無法確認」，不呼叫付費 Claude。（保留）
# ★ 2026-12-20 工程審查 D05：原本整份用量存在 meta「llm_usage」、每次記帳讀-改-寫，鎖只在程序內；
#   部署時新舊實例重疊（兩個程序）會互相覆蓋而少算（實測兩個程序各記 50 筆，合計只剩 50）。改為：
#   - 每次 LLM 呼叫一筆唯一事件（event_id、供應商、模型、台北日期、用量來源、已確認／待補、token、成本），
#     寫進資料庫 llm_usage_events（event_id 主鍵，重送 ON CONFLICT DO NOTHING 不重複計），每日總量以 SUM 取得。
#   - token 或成本拿不到就存 NULL（未知），不補 0；只有 Claude 有價目可估成本，免費方案成本記未知。
#   - 寫入失敗的事件留在記憶體待補佇列，同時寫一份本機暫存檔（JSON Lines），程序重啟後會重新載入再送；
#     排程每 5 分鐘補寫一次。待補筆數可用 pending_usage_count()／usage_queue_status() 查（站主診斷）。
#   - 舊的 meta「llm_usage」不再寫入、保留唯讀：改版前的歷史（與部署交接期舊版實例寫的）和事件加總合併顯示。
#     新版只寫事件、舊版只寫 meta，同一次呼叫不會兩邊都記。
_usage_lock = threading.Lock()      # 待補佇列與本機暫存檔的讀寫序列化（程序內）
_pending_usage: dict = {}           # {event_id: 事件}：尚未確認寫進資料庫的用量事件（依發生順序）
_spool_state = {"path": None, "error": None}    # 已載入過的本機暫存檔路徑；最近一次暫存檔錯誤（只記類型）
_USAGE_SOURCES = ("provider", "estimate", "missing")   # 供應商回傳／保守估算（例如逾時）／回應沒附用量
_USAGE_STATUSES = ("confirmed", "provisional")        # 已確認（供應商回傳）／待補（估算或缺用量）
_FLUSH_CHUNK = 200
_BY_DAY_KEEP = 400                  # 顯示用逐日明細最多保留的天數（總計不受影響）


def _usage_store():
    from state_store import store
    return store


def _origin() -> str:
    """寫入來源（主機名:PID），只供對帳時分辨是哪個實例記的。"""
    try:
        import socket
        return f"{socket.gethostname()[:40]}:{os.getpid()}"
    except Exception:
        return f"?:{os.getpid()}"


def _tok(v):
    """token 數：非負整數才收，其餘（缺值、負數、布林、亂碼）回 None＝未知。"""
    if v is None or isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def _event_cost_usd(provider: str, pin, pout):
    """只有 Claude 有價目可估；免費方案（Gemini／Groq）實際是否計費無法確認 → None（未知），不補 0。"""
    if provider != "anthropic" or pin is None or pout is None:
        return None
    return round(pin / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["in"] + pout / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["out"], 6)


def _new_usage_event(now: datetime, provider: str, model, pin, pout, source: str = "provider") -> dict:
    pin, pout = _tok(pin), _tok(pout)
    if source not in _USAGE_SOURCES:
        source = "provider"
    if source == "provider" and (pin is None or pout is None):
        source = "missing"
    return {"event_id": uuid.uuid4().hex, "occurred_at": now.isoformat(),
            "tpe_day": (now + timedelta(hours=8)).strftime("%Y-%m-%d"),          # 發生時的台北日期（補寫不改日期）
            "provider": str(provider), "model": (str(model)[:120] if model else None), "usage_source": source,
            "usage_status": "confirmed" if source == "provider" else "provisional",
            "in_tokens": pin, "out_tokens": pout, "cost_usd": _event_cost_usd(provider, pin, pout), "origin": _origin()}


def _valid_event(ev) -> bool:
    """本機暫存檔讀回的事件要完整才收（半行、壞行略過）。"""
    if not isinstance(ev, dict):
        return False
    eid = ev.get("event_id")
    if not isinstance(eid, str) or not re.fullmatch(r"[0-9a-f]{32}", eid):
        return False
    if not isinstance(ev.get("occurred_at"), str) or not isinstance(ev.get("provider"), str) or not ev["provider"]:
        return False
    if not isinstance(ev.get("tpe_day"), str) or not _DAY_RE.fullmatch(ev["tpe_day"]):
        return False
    if ev.get("usage_source") not in _USAGE_SOURCES or ev.get("usage_status") not in _USAGE_STATUSES:
        return False
    for k in ("in_tokens", "out_tokens"):
        v = ev.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            return False
    c = ev.get("cost_usd")
    return c is None or (isinstance(c, (int, float)) and not isinstance(c, bool))


# ── 本機暫存檔：寫入資料庫失敗的事件，程序重啟後還能補送 ──
# 路徑：LLM_USAGE_SPOOL（設 off 停用）；預設放在 SQLite 檔同一個資料夾（instance/，不進版控）。
# 部署會換新容器，舊容器的暫存檔帶不過去；這裡涵蓋的是同一個容器內的程序重啟（例如 worker 逾時被重啟）。
def _spool_path():
    p = (os.environ.get("LLM_USAGE_SPOOL") or "").strip()
    if p.lower() in ("off", "0", "none", "false"):
        return None
    if p:
        return p
    try:
        import config
        base = os.path.dirname(config.SYSTEM.get("db_path") or "") or "."
    except Exception:
        base = "."
    return os.path.join(base, "llm_usage_spool.jsonl")


@contextmanager
def _spool_flock(path: str):
    """跨程序互斥（同一台機器上的程序共用暫存檔時，不會互相蓋掉）。沒有 fcntl 的平台只靠程序內鎖。"""
    try:
        import fcntl
    except ImportError:
        fcntl = None
    fh = None
    try:
        if fcntl is not None:
            fh = open(path + ".lock", "a")
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield
    finally:
        if fh is not None:
            try:
                fcntl.flock(fh, fcntl.LOCK_UN)
            finally:
                fh.close()


def _spool_read(path: str) -> list:
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if _valid_event(ev):
                out.append(ev)
    return out


def _spool_note_error(what: str, e: Exception) -> None:
    _spool_state["error"] = f"{what}：{type(e).__name__}"
    logger.warning(f"AI 用量本機暫存檔{what}失敗（不影響產生）：{type(e).__name__}: {str(e)[:120]}")


def _spool_load_locked() -> None:
    """（須持有 _usage_lock）每個程序第一次記帳／補寫／查詢時，把暫存檔裡還沒送出的事件載回待補佇列。"""
    path = _spool_path()
    if not path or _spool_state["path"] == path:
        return
    _spool_state["path"] = path
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with _spool_flock(path):
            got = _spool_read(path)
        for ev in got:
            _pending_usage.setdefault(ev["event_id"], ev)
        if got:
            logger.info(f"AI 用量：從本機暫存檔載回 {len(got)} 筆待補事件")
    except Exception as e:
        _spool_note_error("讀取", e)


def _spool_append_locked(events: list) -> None:
    path = _spool_path()
    if not path or not events:
        return
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with _spool_flock(path):
            with open(path, "a", encoding="utf-8") as f:
                for ev in events:
                    f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
        _spool_state["error"] = None
    except Exception as e:
        _spool_note_error("寫入", e)


def _spool_drop_locked(done_ids: set) -> None:
    """已確認寫進資料庫的事件從暫存檔移除（只移除這些 id；別的程序寫的列保留）。"""
    path = _spool_path()
    if not path or not done_ids or not os.path.exists(path):
        return
    try:
        with _spool_flock(path):
            keep = [ev for ev in _spool_read(path) if ev["event_id"] not in done_ids]
            if keep:
                tmp = f"{path}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    for ev in keep:
                        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            else:
                os.remove(path)
    except Exception as e:
        _spool_note_error("整理", e)


def _record_usage(provider: str, model: str, pin, pout, source: str = "provider") -> None:
    """記一筆 AI 用量事件並嘗試寫進資料庫；寫不進去就留在待補佇列（含本機暫存檔）。記帳出錯不往外丟例外。"""
    try:
        ev = _new_usage_event(datetime.now(timezone.utc), provider, model, pin, pout, source)
    except Exception as e:
        logger.warning(f"llm 用量記錄失敗（不影響產生）：{e}")
        return
    with _usage_lock:
        _spool_load_locked()
        _pending_usage[ev["event_id"]] = ev
        _spool_append_locked([ev])
        try:
            store = _usage_store()
        except Exception as e:
            logger.warning(f"llm 用量暫存待補（資料庫模組無法載入）：{e}")
            return
        _flush_usage_locked(store)


_DAY_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")   # 只收 ASCII 數字；用 fullmatch（不放行結尾換行）


def _valid_bucket(b) -> bool:
    """一個供應商桶：{"calls","in","out"} 三個都要有、都是非負整數（舊版寫入時三個一起初始化）。"""
    if not isinstance(b, dict):
        return False
    for k in ("calls", "in", "out"):
        v = b.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            return False
    return True


def _valid_usage(u) -> bool:
    """完整驗證舊版用量紀錄（meta llm_usage）格式（Codex 12/05）：外層、by_day／total、每個日期桶與供應商桶。
    格式不對就當「無法確認」：不覆寫、不放行付費 Claude。"""
    if not isinstance(u, dict):
        return False
    bd, tot = u.get("by_day"), u.get("total")
    if not isinstance(bd, dict) or not isinstance(tot, dict):
        return False
    if not all(isinstance(p, str) and _valid_bucket(b) for p, b in tot.items()):
        return False
    for day, rec in bd.items():
        if not isinstance(day, str) or not _DAY_RE.fullmatch(day) or not isinstance(rec, dict):
            return False
        if not all(isinstance(p, str) and _valid_bucket(b) for p, b in rec.items()):
            return False
    return True


def pending_usage_count() -> int:
    """（站主診斷，唯讀）尚未確認寫進資料庫的 AI 用量事件筆數（含程序重啟後從本機暫存檔載回的）。"""
    with _usage_lock:
        _spool_load_locked()
        return len(_pending_usage)


def has_pending_usage() -> bool:
    return pending_usage_count() > 0


def usage_queue_status() -> dict:
    """（站主診斷，唯讀）待補筆數、最早一筆發生時間（UTC ISO）、本機暫存檔最近錯誤。"""
    with _usage_lock:
        _spool_load_locked()
        oldest = min((ev["occurred_at"] for ev in _pending_usage.values()), default=None)
        return {"pending": len(_pending_usage), "oldest_at": oldest, "spool_error": _spool_state["error"]}


def _flush_usage_locked(store) -> bool:
    """把待補事件寫進資料庫（呼叫端須持有 _usage_lock）。全部寫入或沒有待補回 True；出錯不往外丟例外。
    同一個 event_id 重送不重複計（資料庫 ON CONFLICT DO NOTHING），所以「寫進去了但沒收到確認」時重送也安全。"""
    _spool_load_locked()
    if not _pending_usage:
        return True
    evs = list(_pending_usage.values())
    done = set()
    ok = True
    for i in range(0, len(evs), _FLUSH_CHUNK):
        chunk = evs[i:i + _FLUSH_CHUNK]
        try:
            ok = bool(store.insert_llm_usage_events(chunk))
        except Exception as e:                   # 記帳出錯不可讓已拿到的 AI 回覆作廢
            logger.warning(f"llm 用量寫入例外：{e}")
            ok = False
        if not ok:
            break
        done.update(ev["event_id"] for ev in chunk)
    for eid in done:
        _pending_usage.pop(eid, None)
    _spool_drop_locked(done)
    if not ok:
        logger.warning(f"AI 用量事件寫入失敗，{len(_pending_usage)} 筆保留待補，下次再寫")
    return ok


def flush_pending_usage() -> bool:
    """補寫待補用量（排程與查額度時呼叫）。回傳是否已沒有待寫入的用量。"""
    try:
        store = _usage_store()
    except Exception:
        return not has_pending_usage()
    with _usage_lock:
        return _flush_usage_locked(store)


def _apply_usage(u: dict, day: str, provider: str, pv: dict) -> None:
    """（舊版 meta 格式）把一組用量加進 by_day／total。新版不再寫 meta，只留給相容與測試使用。"""
    bd = u.setdefault("by_day", {})
    for bucket in (bd.setdefault(day, {}), u.setdefault("total", {})):
        cur = bucket.setdefault(provider, {"calls": 0, "in": 0, "out": 0})
        for k in ("calls", "in", "out"):
            cur[k] = int(cur.get(k) or 0) + int(pv.get(k) or 0)
    if len(bd) > 120:                           # 只保留最近約 90 天的逐日明細
        for k in sorted(bd)[:-90]:
            bd.pop(k, None)


def _merge_usage(legacy: dict, summ: dict) -> dict:
    """舊版 meta 歷史＋事件加總 → 站主頁用的 {"by_day","total","last","events","quality"}。
    by_day／total 的桶維持舊格式 {"calls","in","out"}（in/out 只含已知的 token）；
    quality 另列事件的資料品質：tokens_unknown（token 未知筆數）、unconfirmed（估算或缺用量、待補筆數）、
    cost_unknown（成本未知筆數）、cost_usd（已知成本合計；全部未知時為 None）。舊版歷史沒有這些資訊，不列。"""
    u = {"by_day": copy.deepcopy(legacy.get("by_day") or {}), "total": copy.deepcopy(legacy.get("total") or {})}
    q = {"by_day": {}, "total": {}}
    last = legacy.get("last") if isinstance(legacy.get("last"), dict) else None
    for r in summ.get("daily") or []:
        day, prov = str(r.get("day")), str(r.get("provider"))
        for bucket, qb in ((u["by_day"].setdefault(day, {}), q["by_day"].setdefault(day, {})), (u["total"], q["total"])):
            cur = bucket.setdefault(prov, {"calls": 0, "in": 0, "out": 0})
            cur["calls"] += int(r.get("calls") or 0)
            cur["in"] += int(r.get("in") or 0)
            cur["out"] += int(r.get("out") or 0)
            qc = qb.setdefault(prov, {"events": 0, "tokens_unknown": 0, "unconfirmed": 0, "cost_unknown": 0, "cost_usd": None})
            qc["events"] += int(r.get("calls") or 0)
            for k in ("tokens_unknown", "unconfirmed", "cost_unknown"):
                qc[k] += int(r.get(k) or 0)
            if r.get("cost_usd") is not None:
                qc["cost_usd"] = round(float(qc["cost_usd"] or 0) + float(r["cost_usd"]), 6)
    ev_last = summ.get("last")
    if isinstance(ev_last, dict) and (not last or str(ev_last.get("at") or "") >= str(last.get("at") or "")):
        last = ev_last
    if last:
        u["last"] = dict(last)
    for bd in (u["by_day"], q["by_day"]):
        if len(bd) > _BY_DAY_KEEP:
            for k in sorted(bd)[:-_BY_DAY_KEEP]:
                bd.pop(k, None)
    u["events"] = int(summ.get("events") or 0)
    u["quality"] = q
    return u


def usage() -> dict:
    """目前累積的 AI token 用量（舊版歷史＋事件加總）。讀不到時回 unknown=True（不可當成 0）。"""
    try:
        store = _usage_store()
    except Exception:
        return {"by_day": {}, "total": {}, "unknown": True}
    with _usage_lock:
        st, u = _usage_snapshot_locked(store)
    if st != "ok":
        return {"by_day": {}, "total": {}, "unknown": True}
    return u

_DEFAULT_MODELS = {
    "gemini": "gemini-3.8-flash",
    # 2026-12-22：Groq 已於 2026-08-16 下架 llama-3.3-70b-versatile（正式環境 12/21 每次都回 404 model_not_found，
    # Gemini 503 時整條備援鏈斷掉）。官方下架頁列出的替代模型是 openai/gpt-oss-120b；可用 GROQ_MODEL 覆蓋。
    "groq": "openai/gpt-oss-120b",
    "anthropic": "claude-opus-5-5",
}
# 依序偵測；第一個有金鑰的就用。免費的 Gemini 排第一（使用者「不想被付費金鑰綁住」），
# 2026-12-03 使用者指定 Gemini 出問題時改用 Claude → Claude 排第二。
_ORDER = ["gemini", "anthropic", "groq"]


def _key(provider: str) -> str:
    if provider == "gemini":
        return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if provider == "groq":
        return (os.environ.get("GROQ_API_KEY") or "").strip()
    if provider == "anthropic":
        return (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
    return ""


def provider_name() -> str | None:
    """目前要用哪個供應商（LLM_PROVIDER 可強制指定），都沒金鑰則 None。"""
    forced = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if forced:
        return forced if _key(forced) else None
    for p in _ORDER:
        if _key(p):
            return p
    return None


def available() -> bool:
    return provider_name() is not None


def _model(provider: str) -> str:
    env = {"gemini": "GEMINI_MODEL", "groq": "GROQ_MODEL", "anthropic": "ANTHROPIC_MODEL"}.get(provider, "")
    return (os.environ.get(env) or "").strip() or _DEFAULT_MODELS.get(provider, "")


def _candidates() -> list:
    """★ 2026-11-29 資料源備援總檢查 A11：依序嘗試的供應商。指定 LLM_PROVIDER 時先試它，
    其餘有金鑰的供應商依 _ORDER 作為備援（原本只試第一家，失敗就直接退回規則式）。"""
    forced = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    out = [forced] if forced and _key(forced) else []
    out += [p for p in _ORDER if p not in out and _key(p)]
    return out


def configured_providers() -> list:
    """2026-12-04 維運中心：目前有金鑰、會依序嘗試的供應商名稱（只回名稱，不回金鑰）。"""
    return list(_candidates())


def complete(system: str, user: str, max_tokens: int = 4000, timeout: int = 60,
             budget_sec: float | None = None) -> str | None:
    """用可用的供應商產生文字，第一家失敗就依序改試下一家。全部失敗／無金鑰回 None（呼叫端退回規則式）。
    budget_sec：整體時間上限（2026-12-20 效能稽核：網頁請求當下產生個股 AI 財報時，原本最久約 7 分鐘佔住網頁執行緒；
    給了上限就在期限內收手、退回規則版）。None＝照舊（排程報告用各家自己的預算）。"""
    import time as _t
    fns = {"gemini": _gemini, "groq": _groq, "anthropic": _anthropic}
    cands = _candidates()
    t_end = (_t.monotonic() + budget_sec) if budget_sec else None
    for i, provider in enumerate(cands):
        fn = fns.get(provider)
        if not fn:
            continue
        left = (t_end - _t.monotonic()) if t_end else None
        if left is not None and left < _GEMINI_MIN_TRY_SEC:
            logger.warning(f"llm.complete 已用完時間上限 {budget_sec:.0f} 秒，不再改試 {provider}")
            break
        try:
            if provider == "gemini":
                # 後面還有別家可接手時，Gemini 不再等滿 3 次（最壞約 5 分鐘），盡快交給下一家
                _kw = {"budget_sec": left} if left is not None else {}
                text = fn(system, user, max_tokens, timeout, i < len(cands) - 1, **_kw)
            else:
                text = fn(system, user, max_tokens, int(min(timeout, left)) if left is not None else timeout)
            if text:
                return text
            logger.warning(f"llm.complete({provider}) 沒有可用輸出，改試下一家")
        except Exception as e:
            logger.warning(f"llm.complete({provider}) 失敗，改試下一家：{e}")
    return None


# ── Google Gemini（免費）──────────────────────────────
import re as _re


# ★ 2026-12-17 站主「AI 盤前盤後報告一直錯誤」：日誌 12/17 盤前 Gemini 主要與備用模型都「讀取 90 秒逾時」。
# Gemini 3.x 預設深度思考，報告只是把已驗證數字寫成文字，不需要長時間思考；思考越久越容易逾時、也越容易把
# 輸出上限用完而截斷。改為低思考量（GEMINI_THINKING 可改：low／medium／high；off＝不指定，用 Google 預設）。
# 模型不接受這個設定（HTTP 400 且訊息提到 thinking）時，記下來、同一次改用不帶設定的請求。
_GEMINI_NO_THINK_CFG: set = set()


def _gemini_thinking_cfg(model: str):
    lvl = (os.environ.get("GEMINI_THINKING") or "low").strip().lower()
    m = (model or "").lower()
    if lvl in ("", "off", "none", "default") or m in _GEMINI_NO_THINK_CFG:
        return None
    if m.startswith("gemini-2.5"):
        return {"thinkingBudget": 1024 if lvl == "low" else 4096 if lvl == "medium" else -1}
    if m.startswith("gemini-") and not m.startswith(("gemini-1", "gemini-2")):
        return {"thinkingLevel": lvl if lvl in ("low", "medium", "high") else "low"}
    return None


def _gemini_once(model: str, system: str, user: str, max_tokens: int, timeout: int):
    """回傳 (text, retry_model, transient)。
      - text 有值＝成功。
      - retry_model 有值＝模型已淘汰、Google 在錯誤訊息裡建議改用的新模型名。
      - transient=True＝暫時性錯誤（429 配額/509 過載/5xx），可退避後重試。"""
    import requests
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.4},
    }
    _tc = _gemini_thinking_cfg(model)
    if _tc:
        body["generationConfig"]["thinkingConfig"] = _tc
    try:
        r = requests.post(url, headers={"x-goog-api-key": _key("gemini")}, json=body, timeout=timeout)   # 2026-12-03 稽核：金鑰放標頭，不出現在網址（錯誤訊息與日誌會印網址）
    except (requests.Timeout, requests.ConnectionError) as e:
        # 免費版 Gemini 偶爾很慢／連線逾時 → 當暫時性錯誤重試（逾時本身已經等很久，不再額外退避）
        logger.warning(f"gemini 連線逾時/中斷，當暫時性重試：{str(e)[:120]}")
        return None, None, "timeout"
    if r.status_code == 400 and _tc and "thinking" in (r.text or "").lower():
        logger.info(f"gemini 模型 {model} 不接受思考量設定，改用預設重送")
        _GEMINI_NO_THINK_CFG.add((model or "").lower())
        return _gemini_once(model, system, user, max_tokens, timeout)
    if r.status_code != 200:
        logger.warning(f"gemini HTTP {r.status_code}: {' '.join(r.text[:300].split())[:200]}")   # 一行（多行 JSON 會被日誌系統誤判成錯誤等級）
        # 模型被淘汰時 Google 會在訊息裡建議新模型（例如「use models/gemini-3.8-flash」）。
        m = _re.search(r"use models/([A-Za-z0-9.\-]+)", r.text or "")
        if r.status_code == 404 and m and m.group(1) != model:
            return None, m.group(1), False
        # 429=配額、503=模型過載、500/502/504=暫時性服務錯誤 → 退避後重試
        transient = "http" if r.status_code in (429, 500, 502, 503, 504) else False
        return None, None, transient
    data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        logger.warning(f"gemini 無 candidates（可能被安全過濾）：{str(data)[:200]}")
        return None, None, False
    if (cands[0].get("finishReason") or "") == "MAX_TOKENS":
        # ★ A11：輸出被長度上限截斷，半篇報告不可當完整報告發佈 → 視為失敗（不重試同一設定）
        logger.warning("gemini 輸出被 maxOutputTokens 截斷，視為失敗")
        return None, None, False
    parts = (cands[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts).strip()
    if text:
        um = data.get("usageMetadata") or {}
        _record_usage("gemini", model, um.get("promptTokenCount"), um.get("candidatesTokenCount"))
    return (text or None), None, False


_GEMINI_BACKOFF = (10, 30)   # HTTP 429／5xx 暫時性錯誤的退避秒數（第 1、2 次重試前）

# ── ★ 2026-12-16 站主：「盤後市場報告 AI 版為什麼常常沒辦法正常使用」──
# 實測（Render 日誌，台北 21:35～22:20）：12/11、12/15、12/16 盤後 AI 全部失敗，原因都是 Gemini 主要模型
# 「503 This model is currently experiencing high demand」或讀取 90 秒逾時；Claude 贈送額度 12/11 到期後不再呼叫、
# Groq 未設金鑰，Gemini 一塞就沒有別家可接。忙線是「單一模型」的狀態，同一把金鑰的其他 Gemini 模型有各自的容量，
# 所以主要模型連續 2 次暫時性失敗時，改試 1 個同金鑰的備用模型（免費方案不另計費；實際配額依 Google 專案設定）。
# 備用模型：GEMINI_FALLBACK_MODEL（逗號分隔，可指定）；沒指定時向 Google 官方 ListModels 查目前可用的 flash 系列
# 正式版模型（排除 preview／exp／圖像／語音等特殊用途），成功清單用 6 小時；查詢失敗 30 分鐘內不重查（保留上次成功的清單）。
_GFB_TTL_OK = 6 * 3600
_GFB_TTL_FAIL = 1800
_GFB_MAX = 1                      # 只試 1 個備用模型
_GEMINI_BUDGET_SEC = 300          # Gemini 時間預算（重試、退避、查清單、備用模型）：每次請求前檢查、讀取逾時不超過剩餘時間；
                                  # requests 的逾時是單次讀取逾時，不是整個請求的硬上限，所以實際總時間可能略超過
_GEMINI_MIN_OUT = 16000         # 輸出上限下限（含思考 token），見 _gemini
_GEMINI_MIN_TRY_SEC = 20          # 剩餘預算不到這個秒數就不再發新請求
_GFB_SKIP = ("preview", "exp", "image", "tts", "audio", "live", "embed", "vision", "robotics",
             "computer", "native", "learnlm", "gemma", "aqa", "thinking", "latest")
_gfb = {"next_at": None, "models": None}     # next_at：time.monotonic() 下次可重查的時刻；models：上次成功的清單
_gfb_lock = threading.Lock()                 # 保護 _gfb 讀寫
_gfb_refresh_lock = threading.Lock()         # 同一時間只查一次 ListModels


def _gemini_ver(mid: str):
    m = _re.match(r"gemini-(\d+)(?:\.(\d+))?-", mid)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else None


def _norm_model(name) -> str:
    return str(name or "").strip().removeprefix("models/")


def _pick_gemini_fallbacks(models, primary: str, need_tokens: int) -> list:
    """從 ListModels 回應挑備用模型：支援 generateContent、名稱是 gemini-<版本>-flash[-lite]（正式版）、
    輸出上限夠、不是主要模型。新版本優先；同版本 flash 優先於 flash-lite。異常資料逐筆略過。"""
    if not isinstance(models, list):
        return []
    primary = _norm_model(primary)
    out = []
    for m in models:
        if not isinstance(m, dict):
            continue
        mid = _norm_model(m.get("name"))
        methods = m.get("supportedGenerationMethods")
        if not mid or mid == primary or not isinstance(methods, (list, tuple)) or "generateContent" not in methods:
            continue
        low = mid.lower()
        if not _re.fullmatch(r"gemini-\d+(?:\.\d+)?-flash(?:-lite)?(?:-\d{3})?", low) or any(t in low for t in _GFB_SKIP):
            continue
        try:
            if int(m.get("outputTokenLimit") or 0) < need_tokens:
                continue
        except (TypeError, ValueError):
            continue
        ver = _gemini_ver(low)
        if ver is None:
            continue
        out.append((ver, 0 if "-lite" not in low else -1, mid))
    out.sort(reverse=True)
    res = []
    for _v, _l, mid in out:
        if mid not in res:
            res.append(mid)
    return res


def _valid_model_entry(m) -> bool:
    if not isinstance(m, dict):
        return False
    name, methods = m.get("name"), m.get("supportedGenerationMethods")
    return (isinstance(name, str) and name.startswith("models/") and len(name) > len("models/")
            and isinstance(methods, list) and bool(methods) and all(isinstance(x, str) and x for x in methods))


def _discover_gemini_models(timeout: float = 10) -> list | None:
    """向 Google 官方 ListModels 查這把金鑰可用的模型；失敗或格式不符回 None。只送金鑰標頭，不帶任何內容。"""
    import requests
    try:
        r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                         headers={"x-goog-api-key": _key("gemini")}, params={"pageSize": 1000},
                         timeout=timeout, allow_redirects=False)
        if r.status_code != 200:
            logger.warning(f"gemini 備用模型查詢 HTTP {r.status_code}")
            return None
        data = r.json()
        models = data.get("models") if isinstance(data, dict) else None
        # 整份清單要是 list，非空時至少要有一筆結構正常的模型紀錄（名稱為 models/ 開頭、生成方法為非空字串清單）；
        # 否則視為查詢失敗（保留上次成功的清單）
        if not isinstance(models, list) or (models and not any(_valid_model_entry(m) for m in models)):
            logger.warning("gemini 備用模型查詢格式不符")
            return None
        return models
    except Exception as e:
        logger.warning(f"gemini 備用模型查詢失敗：{type(e).__name__}")
        return None


def _gemini_fallbacks(primary: str, need_tokens: int, budget_sec: float = 10) -> list:
    primary = _norm_model(primary)
    env = [_norm_model(x) for x in (os.environ.get("GEMINI_FALLBACK_MODEL") or "").split(",")]
    env = [x for i, x in enumerate(env) if x and x != primary and x not in env[:i]]
    if env:
        return env[:_GFB_MAX]
    import time
    with _gfb_lock:
        due = _gfb["next_at"] is None or time.monotonic() >= _gfb["next_at"]
    t0 = time.monotonic()
    if due and budget_sec >= 2 and _gfb_refresh_lock.acquire(timeout=min(10, budget_sec)):
        try:                                         # 同時只查一次；等不到鎖就沿用現有清單；拿到鎖後再確認一次是否已更新
            with _gfb_lock:
                due = _gfb["next_at"] is None or time.monotonic() >= _gfb["next_at"]
            rest = budget_sec - (time.monotonic() - t0)
            if due and rest >= 2:
                got = _discover_gemini_models(timeout=min(10, rest))
                with _gfb_lock:
                    if got is not None:
                        _gfb.update(models=got, next_at=time.monotonic() + _GFB_TTL_OK)
                    else:                            # 失敗：保留上次成功的清單，30 分鐘後再查
                        _gfb["next_at"] = time.monotonic() + _GFB_TTL_FAIL
        finally:
            _gfb_refresh_lock.release()
    with _gfb_lock:
        cached = _gfb["models"]
    return _pick_gemini_fallbacks(cached, primary, need_tokens)[:_GFB_MAX]


def _gemini(system: str, user: str, max_tokens: int, timeout: int, quick: bool = False,
            budget_sec: float | None = None) -> str | None:
    import time
    # 免費版 Gemini 有時很慢，給足讀取時間（至少 90 秒）；有整體上限時讀取逾時不超過上限
    timeout = max(timeout, 90)
    if budget_sec is not None:
        timeout = min(timeout, max(int(budget_sec), 1))
    # ★ 2026-12-17：Gemini 3.x 會先「思考」，思考的 token 也算在 maxOutputTokens 裡；呼叫端給的 4000 常被用完而截斷
    # （日誌 12/11～12/17 共 9 次「輸出被 maxOutputTokens 截斷」，含 12/11 盤後 3 次、12/17 盤前 2 次）。
    # 上限拉到 16000（只按實際用量計，免費方案不另計費）；截斷仍視為失敗，不發半篇。
    max_tokens = max(max_tokens, _GEMINI_MIN_OUT)
    model = _model("gemini")
    t_end = time.monotonic() + (min(_GEMINI_BUDGET_SEC, budget_sec) if budget_sec is not None else _GEMINI_BUDGET_SEC)

    def left() -> float:
        return t_end - time.monotonic()
    # 最多嘗試 3 次，避免手動重產時使用者等太久（逾時不額外退避、HTTP 暫時性才退避）。
    # quick（後面還有別家可接手）：只試 2 次、暫時性錯誤只等 5 秒。
    # ★ 2026-12-16：主要模型連續 2 次暫時性失敗、且有同金鑰備用模型時，第 3 次改用備用模型；整體不超過 _GEMINI_BUDGET_SEC。
    tries = 2 if quick else 3
    fbs = None
    streak = 0                                      # 目前這個模型連續暫時性失敗次數（模型淘汰換名時歸零）
    for attempt in range(tries):
        if left() < _GEMINI_MIN_TRY_SEC:
            return None
        text, retry_model, transient = _gemini_once(model, system, user, max_tokens, min(timeout, int(left())))
        if text is not None:
            return text
        if retry_model and retry_model != model:
            logger.info(f"gemini 模型 {model} 已淘汰，改用 Google 建議的 {retry_model} 重試")
            model = retry_model
            streak = 0
            continue
        if not transient:
            return None
        streak += 1
        if streak >= 2:
            fbs = _gemini_fallbacks(model, max_tokens, budget_sec=left() - _GEMINI_MIN_TRY_SEC)
            if fbs:
                break                               # 主要模型連續暫時性失敗（忙線／逾時／配額）→ 改試同金鑰的備用模型
        if attempt < tries - 1:
            if transient == "http" and quick:
                time.sleep(min(5, max(0.0, left())))
            elif transient == "http":
                # ★ 2026-12-02：12/02 08:35 盤前報告 Gemini 連 3 次 HTTP 503（模型過載），原本只退避 2s/4s，
                # 過載通常要幾十秒到幾分鐘才消，等於白試。改為 10s／30s（最多多等 40 秒，報告 08:35 產生、09:00 開盤前仍來得及）。
                time.sleep(min(_GEMINI_BACKOFF[attempt], max(0.0, left())))
            logger.info(f"gemini 暫時性錯誤（{transient}），重試（第 {attempt + 1} 次）")
    for fb in fbs or []:
        if left() < _GEMINI_MIN_TRY_SEC:
            logger.warning("gemini 時間預算用完，不試備用模型")
            return None
        logger.info(f"gemini 主要模型 {model} 忙線，改試備用模型 {fb}")
        text, _rm, _tr = _gemini_once(fb, system, user, max_tokens, min(timeout, int(left())))
        if text is not None:
            logger.info(f"gemini 備用模型 {fb} 產生成功")
            return text
    return None


# ── Groq（免費，OpenAI 相容）──────────────────────────
def _groq_reasoning(model: str) -> bool:
    """Groq 上的推理模型（gpt-oss 系列）：要設 reasoning_effort、輸出上限要含思考。"""
    return (model or "").lower().startswith("openai/gpt-oss")


def _groq(system: str, user: str, max_tokens: int, timeout: int) -> str | None:
    import requests
    model = _model("groq")
    body = {"model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, "temperature": 0.4}
    if _groq_reasoning(model):
        # gpt-oss 是推理模型：思考也算在輸出上限裡，給太少會被截斷而整份作廢 → 思考量設低、上限至少 8000
        body["reasoning_effort"] = "low"
        body["max_tokens"] = max(max_tokens, 8000)
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {_key('groq')}", "Content-Type": "application/json"},
        json=body,
        timeout=timeout,
    )
    if r.status_code != 200:
        logger.warning(f"groq HTTP {r.status_code}: {' '.join(r.text[:300].split())[:200]}")   # 一行（多行 JSON 會被日誌系統誤判成錯誤等級）
        if r.status_code == 404 and "model_not_found" in r.text:
            logger.warning(f"groq 模型 {model} 已下架或無權使用：請在 Render 設定 GROQ_MODEL 為 Groq 目前提供的模型")
        return None
    data = r.json()
    ch = data.get("choices") or []
    if not ch:
        return None
    if ch[0].get("finish_reason") == "length":
        logger.warning("groq 輸出被 max_tokens 截斷，視為失敗")    # ★ A11
        return None
    text = (ch[0].get("message") or {}).get("content", "").strip() or None
    if text:
        us = data.get("usage") or {}
        _record_usage("groq", model, us.get("prompt_tokens"), us.get("completion_tokens"))
    return text


# ── Anthropic Claude（付費，用官方 SDK）────────────────
# 2026-12-03 使用者：「我每個月有 $100 以內的 API 呼叫額度」「11 月 30 號給我，12 月 11 號 $100 就過期了…
# 過期以後要使用我們自己的 API 的話，你要去偵測，就不要通過，或改使用別的。所以你要去計算我們的使用量。」
# → 只在贈送額度期間（台北 11/30 起，12/11 00:00 前停用，保守提早不碰到期當天）呼叫 Claude；
#   期間內累計花費（依實際 token 用量估算）到上限也不呼叫。不呼叫時改試下一家（Groq），都沒有就退回規則版摘要。
#   預設上限 90 美元，留 10 美元給計價誤差與其他用途。
#   可用環境變數調整：ANTHROPIC_CREDIT_START、ANTHROPIC_CREDIT_EXPIRES（YYYY-MM-DD，台北日期，當天起停用）、
#   ANTHROPIC_MONTHLY_BUDGET_USD（額度期間的花費上限）。
_ANTHROPIC_PRICE_PER_MTOK = {"in": 4.0, "out": 20.0}     # Claude Opus 5.5：輸入 $4、輸出 $20／百萬 token（輸出含思考）
_ANTHROPIC_CALL_RESERVE_USD = 0.5                         # 單次最壞約 1 萬輸入 + 1.6 萬輸出 ≈ $0.36，再留一點餘裕


def _anthropic_budget_usd() -> float:
    try:
        return float(os.environ.get("ANTHROPIC_MONTHLY_BUDGET_USD") or 90)
    except ValueError:
        return 90.0


def _anthropic_credit_window() -> tuple[str, str]:
    start = (os.environ.get("ANTHROPIC_CREDIT_START") or "2026-11-30").strip()
    expires = (os.environ.get("ANTHROPIC_CREDIT_EXPIRES") or "2026-12-11").strip()
    return start, expires


def _taipei_today() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d")


def anthropic_credit_active() -> bool:
    """今天（台北）是否在贈送額度期間內：start ≤ 今天 < expires。"""
    start, expires = _anthropic_credit_window()
    return start <= _taipei_today() < expires


def _usage_snapshot_locked(store) -> tuple[str, dict | None]:
    """（須持有 _usage_lock）先補寫待補事件，再讀一次「事件加總＋舊版歷史」。
    回 ("ok", 用量) 或 ("unknown", None)：仍有待補、事件表讀不到、舊版紀錄讀不到或格式不符。"""
    if not _flush_usage_locked(store):
        logger.warning("AI 用量有尚未寫入的紀錄，額度無法確認")
        return "unknown", None
    try:
        st_e, summ = store.read_llm_usage_summary()
    except Exception as e:
        logger.warning(f"讀取 AI 用量事件失敗：{e}")
        return "unknown", None
    if st_e != "ok" or not isinstance(summ, dict):
        logger.warning("讀取 AI 用量事件失敗（資料庫），額度無法確認")
        return "unknown", None
    try:
        st, u = store.read_meta("llm_usage")
    except Exception as e:
        logger.warning(f"讀取 AI 用量失敗：{e}")
        return "unknown", None
    if st == "missing":
        u = {"by_day": {}, "total": {}}
    elif st != "ok" or not _valid_usage(u):
        logger.warning(f"讀取舊版 AI 用量{'失敗（資料庫）' if st != 'ok' else '格式不符'}，額度無法確認")
        return "unknown", None
    return "ok", _merge_usage(u, summ)


def _claude_spend_from(u: dict) -> float | None:
    """額度期間內 Claude 估算花費；期間內有 token 未知的 Claude 呼叫 → None（無法確認，不放行付費 Claude）。"""
    start, expires = _anthropic_credit_window()
    tin = tout = 0
    for day, rec in (u.get("by_day") or {}).items():
        if start <= str(day) < expires:
            a = (rec or {}).get("anthropic") or {}
            qa = (((u.get("quality") or {}).get("by_day") or {}).get(day) or {}).get("anthropic") or {}
            if int(qa.get("tokens_unknown") or 0) > 0:
                return None
            tin += int(a.get("in") or 0); tout += int(a.get("out") or 0)
    return round(tin / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["in"] + tout / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["out"], 4)


def anthropic_month_spend() -> float | None:
    """額度期間內（台北日期 start ≤ 日期 < expires）Claude 估算花費（美元）。
    讀不到用量紀錄、格式不符、或還有沒寫進資料庫的用量 → 回 None（呼叫端視為無法確認、不呼叫）。
    （名稱沿用 month；實際以贈送額度期間計算。）"""
    try:
        store = _usage_store()
    except Exception as e:
        logger.warning(f"讀取 AI 用量失敗：{e}")
        return None
    with _usage_lock:                           # ★ 12/05 F-06：與記帳同一把鎖，讀到的是一致的資料庫＋待補快照
        st, u = _usage_snapshot_locked(store)
    return _claude_spend_from(u) if st == "ok" else None


def usage_report() -> dict:
    """站主頁用：同一把鎖內補寫＋讀一次，用量、Claude 花費、待補筆數都出自同一份快照。
    讀不到或格式不符時 usage／claude_usd 都回 None（未知），不另外重讀、不顯示成 0。"""
    try:
        store = _usage_store()
    except Exception:
        n = pending_usage_count()
        return {"usage": None, "claude_usd": None, "pending": n > 0, "pending_count": n}
    with _usage_lock:
        st, u = _usage_snapshot_locked(store)
        n = len(_pending_usage)
    if st != "ok":
        return {"usage": None, "claude_usd": None, "pending": n > 0, "pending_count": n}
    return {"usage": u, "claude_usd": _claude_spend_from(u), "pending": n > 0, "pending_count": n}


_claude_budget_lock = threading.Lock()
_claude_inflight = {"usd": 0.0}     # 已通過額度檢查、還沒結束的 Claude 請求預留金額（12 條執行緒同時呼叫也不超支）


def _claude_call_estimate_usd(in_tokens_max: int, out_cap: int) -> float:
    return in_tokens_max / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["in"] + out_cap / 1e6 * _ANTHROPIC_PRICE_PER_MTOK["out"]


def _anthropic(system: str, user: str, max_tokens: int, timeout: int) -> str | None:
    """2026-12-03：Gemini 出問題時的第一備援。
    - 贈送額度到期（台北日期 ≥ ANTHROPIC_CREDIT_EXPIRES）或還沒開始：不呼叫，避免動用自費額度。
    - 額度期間花費上限：超過（或讀不到用量紀錄、無法確認）就不呼叫。
    - 逾時：SDK 預設 10 分鐘太長（會佔住網站執行緒），改為 max(timeout, 120) 秒；12/05 起不重試（F-06）。
    - 輸出長度：Claude Opus 5.5 一律先思考，思考也算在 max_tokens 裡；只給 4000 容易被截斷而整份作廢，
      改為 16000（只按實際用量計費）。"""
    if not anthropic_credit_active():
        start, expires = _anthropic_credit_window()
        logger.warning(f"Claude 贈送額度期間外（{start}～{expires} 前），本次不呼叫")
        return None
    try:
        import anthropic
    except Exception:
        return None
    out_cap = max(max_tokens, 16000)
    # ★ 12/05 F-06：輸入 token 上界用 UTF-8 位元組數（token 數不會超過位元組數）＋訊息封裝餘裕，寧可高估
    in_max = len(((system or "") + (user or "")).encode("utf-8")) + 200
    reserve = max(_ANTHROPIC_CALL_RESERVE_USD, _claude_call_estimate_usd(in_max, out_cap))
    budget = _anthropic_budget_usd()
    with _claude_budget_lock:          # 額度檢查＋預留在同一把鎖內；其他在途請求的預留也算進去
        spent = anthropic_month_spend()
        if spent is None or spent + _claude_inflight["usd"] + reserve > budget:
            logger.warning(f"Claude 本月額度保護：已用約 ${spent}（在途預留 ${round(_claude_inflight['usd'], 2)}）"
                           f"／上限 ${budget}，本次不呼叫")
            return None
        _claude_inflight["usd"] += reserve
    try:
        return _anthropic_call(anthropic, system, user, out_cap, in_max, timeout)
    finally:
        with _claude_budget_lock:
            _claude_inflight["usd"] = max(0.0, _claude_inflight["usd"] - reserve)


def _anthropic_call(anthropic, system: str, user: str, out_cap: int, in_max: int, timeout: int) -> str | None:
    # ★ 12/05 稽核 F-06：SDK 內建重試（原本 2 次）每次都可能計費卻沒記帳 → 關閉；失敗交給 complete() 換下一家。
    client = anthropic.Anthropic(api_key=_key("anthropic"), timeout=float(max(timeout, 120)), max_retries=0)
    effort = (os.environ.get("REPORT_AI_EFFORT") or "medium").strip() or "medium"
    try:
        resp = client.messages.create(model=_model("anthropic"), max_tokens=out_cap, system=system,
                                      messages=[{"role": "user", "content": user}], output_config={"effort": effort})
    except (anthropic.APITimeoutError, anthropic.APIConnectionError):
        # 請求可能已送達並計費、卻拿不到 usage → 保守估算記帳（輸入取上界、輸出以上限計），額度保護寧可高估
        _record_usage("anthropic", _model("anthropic"), in_max, out_cap, "estimate")
        raise
    us = getattr(resp, "usage", None)
    # 有回應就記帳（被截斷、拒答也照樣計費），額度保護才準
    model = getattr(resp, "model", None) or _model("anthropic")
    tin, tout = _tok(getattr(us, "input_tokens", None)), _tok(getattr(us, "output_tokens", None))
    if tin is None or tout is None:              # 2026-12-20 D05：回應沒附用量 → 以上界估算（待補），不當 0
        _record_usage("anthropic", model, in_max, out_cap, "estimate")
    else:
        _record_usage("anthropic", model, tin, tout)
    stop = getattr(resp, "stop_reason", None)
    if stop in ("refusal", "max_tokens"):
        logger.warning(f"anthropic 沒有完整輸出（{stop}），視為失敗")   # ★ A11：截斷或拒答不當成完整報告
        return None
    return "".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip() or None
