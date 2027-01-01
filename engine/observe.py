"""一次擷取的完整流程，以及三個時段的排程入口。只寫 engine_* 四張表。

流程：該不該抓（交易日）→ 取得 → 解析 → 保存原始檔與擷取紀錄 → 與上一版逐欄比對 → 判定齊不齊 → 寫帳本。
任何一步失敗都只影響這個資料集，記在帳本，不影響正式資料；抓失敗不會把先前已經齊的判定改掉。
"""
import logging
import math
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional
from urllib.parse import urlsplit

from . import catalog, expect, parse, rules, store, transport

_ds_locks = {k: threading.Lock() for k in catalog.DATASETS}
_other = threading.Lock()

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
GAP_SEC = 3.0                     # 同一台主機兩次請求至少隔這麼久
REF_MAX_AGE = 7                   # 對照清單（公司名冊、停止交易）超過這麼多天就不拿來判定


def enabled() -> bool:
    return os.environ.get("DATA_ENGINE_OBSERVE", "").strip() == "1"


def _now() -> datetime:
    return datetime.now(_TPE)


def is_trading(d: date) -> bool:
    """交易日判斷；休市表讀不到時拋例外（不猜）。"""
    if d.weekday() >= 5:
        return False
    from data_fetcher import market_closed_strict
    return not market_closed_strict(datetime(d.year, d.month, d.day, 12, tzinfo=_TPE))


def target_day(slot: str, now: datetime) -> Optional[date]:
    """這個時段要看哪個交易日：早上那次看前一個交易日；晚上那兩次只在交易日看當天。"""
    if slot != catalog.SLOT_SETTLE:
        return now.date() if is_trading(now.date()) else None
    d = now.date() - timedelta(days=1)
    for _ in range(20):
        if is_trading(d):
            return d
        d -= timedelta(days=1)
    return None


# ── 對照清單：沿用 research_archive 每天 18:40 已經存下的官方名冊，不另外抓 ──
def _ref(source: str, day: str):
    import json
    import research_archive as ra
    from state_store import store as st
    ra.ensure_table()
    lo = (date.fromisoformat(day) - timedelta(days=REF_MAX_AGE)).isoformat()
    with st._conn() as c:
        # 內容沒變的日子 research_archive 不重存，所以取最近一份成功的；太舊時再看它最近有沒有成功比對過
        r = c.execute("SELECT id, snap_date FROM research_snapshots WHERE source=? AND status='ok' ORDER BY id DESC LIMIT 1",
                      (source,)).fetchone()
    if not r:
        return None
    if r["snap_date"] < lo and (st.get_meta("research_snapshot_date") or "") < lo:
        return None
    body, _ = ra.content(r["id"])
    return json.loads(body.decode("utf-8-sig")) if body else None


def companies(market: str, day: str) -> Optional[List[expect.Company]]:
    src, code, listed = (("twse_company", "公司代號", "上市日期") if market == "TSE"
                         else ("tpex_company", "SecuritiesCompanyCode", "DateOfListing"))
    rows = _ref(src, day)
    if not rows:
        return None
    return [expect.Company(str(r.get(code, "")).strip(), parse.to_date(r.get(listed))) for r in rows if str(r.get(code, "")).strip()]


def suspended(market: str, day: str) -> Optional[set]:
    if market == "OTC":
        rows = _ref("tpex_cmode", day)
        return None if rows is None else {str(r.get("SecuritiesCompanyCode", "")).strip() for r in rows
                                          if str(r.get("SuspensionOfTrading", "")).strip()}
    rows = _ref("twse_halt", day)
    if rows is None:
        return None
    out = set()
    for r in rows:
        a, b = parse.to_date(r.get("TradingHaltDate")), parse.to_date(r.get("TradingResumptionDate"))
        if a and a <= day and (not b or day < b):
            out.add(str(r.get("Code", "")).strip())
    return out


def rows_as_of(ds_key: str, data_date: str, as_of: Optional[str] = None) -> Optional[Dict[str, Dict[str, str]]]:
    """某資料日的逐列原始欄位；給 as_of 就是「那個時間點看得到的版本」。沒有保存原始檔回 None。"""
    ds, want = catalog.get(ds_key), None
    for c in reversed(store.captures(ds_key, data_date, as_of)):
        # 12/28（找錯，審查 14）：最新一版的原始檔沒存到時，只能用內容相同的另一次擷取，不可默默退回舊版
        want = want or c["content_hash"]
        if want and c["content_hash"] != want:
            return None
        b = store.body(c["body_sha"])
        if b is not None:
            return parse.parse(ds, b).rows
    return None


def _prev_codes(ds, day: str, n: int = 1):
    """同一資料集前 n 個有原始檔的資料日：代號聯集，以及最近一天說不出原因的缺漏。"""
    codes, missing, left = set(), None, n
    for d in store.days(20 + n, ds.key):
        if d["data_date"] < day and d["content_hash"]:
            rows = rows_as_of(ds.key, d["data_date"])
            if rows:
                det = d["detail"]
                codes |= set(rows)
                if missing is None:
                    missing = set(det.get("missing") or []) | set(det.get("persistent") or [])
                left -= 1
                if not left:
                    break
    return (codes or None), missing


def _quote_codes(market: str, day: str) -> Optional[set]:
    q = rows_as_of("tse_quote" if market == "TSE" else "otc_quote", day)
    return set(q) if q else None


def judge(ds: catalog.Dataset, p: parse.Parsed, now: datetime, settled: bool) -> expect.Verdict:
    d = p.data_date
    if ds.rule == "universe":
        prev, prev_missing = _prev_codes(ds, d)
        return expect.judge_universe(p, d, companies(ds.market, d), suspended(ds.market, d), prev, prev_missing)
    if ds.rule == "subset":
        return expect.judge_subset(p, _quote_codes(ds.market, d), settled)
    if ds.rule == "roster":
        prev, prev_missing = _prev_codes(ds, d, 5)
        return expect.judge_roster(p, prev, prev_missing, _quote_codes(ds.market, d),
                                   "停止信用交易" if ds.item == "margin" else "下市、下櫃或停止交易")
    if ds.rule == "grid":
        return expect.judge_grid(p, ds.members, _prev_codes(ds, d, 5)[0])
    if ds.rule == "sum":
        return expect.judge_sum(p, ds.members)
    if ds.rule == "filing":
        return expect.judge_filing(p, d, companies(ds.market, now.date().isoformat()), now.date(),
                                   expect.filing_deadline(d, is_trading))
    bad = expect.structural(p)
    return expect.Verdict("partial" if bad else "unverified", notes=bad or ["只保存原始檔，這個資料集還沒有判定規則"])


def capture(ds: catalog.Dataset, day: date, slot: str, now: Optional[datetime] = None,
            fetch: Callable = transport.fetch) -> Dict:
    now, t0 = now or _now(), time.monotonic()  # 等鎖的時間也算進取得時間
    with _ds_locks.get(ds.key, _other):        # 同一份從抓到存一次只做一個：版本數與更正紀錄才不會重複，先抓的也不會後存
        return _capture(ds, day, slot, now, t0, fetch)


def _capture(ds: catalog.Dataset, day: date, slot: str, now: datetime, t0: float, fetch: Callable) -> Dict:
    at = now.isoformat(timespec="seconds")
    want = day.isoformat() if ds.period == "day" else None
    out = {"dataset": ds.key, "want": want}
    try:
        resp = fetch(ds.transport, ds.url.replace("{ymd}", day.strftime("%Y%m%d")))
        p = parse.parse(ds, resp.body)
        at = (now + timedelta(seconds=math.ceil(time.monotonic() - t0))).isoformat(timespec="seconds")      # 收完才算取得：查「某時刻看得到的版本」時不會提早看到
    except (transport.FetchError, parse.ParseError) as e:
        out.update(status="error", error=str(e), kind=getattr(e, "kind", "parse"))
        if want:
            cur = store.day(ds.key, want)
            store.set_day(ds.key, want, status=cur["status"] if cur and cur["content_hash"] else "error",
                          attempts=(cur["attempts"] if cur else 0) + 1, last_error=out["error"], checked_at=at)
        return out
    got = p.data_date
    if p.empty or (want and got and got != want):
        # 官方還沒出這一天，或「只給最新一份」的端點還停在前一天：記為未公布，不把別天的資料標成這一天
        out.update(status="not_published", got=got)
        cur = store.day(ds.key, want) if want else None
        if want and not (cur and cur["content_hash"]):
            store.set_day(ds.key, want, status="not_published", attempts=(cur["attempts"] if cur else 0) + 1,
                          last_error=None if p.empty else f"官方目前是 {got} 的資料", checked_at=at)
        if p.empty or not got:
            return out
    if not got:
        out.update(status="error", error="內容沒有資料日期，不採用", kind="parse")
        return out
    h = p.content_hash(ds.noise)
    prior = store.captures(ds.key, got)
    last = prior[-1] if prior else None
    why = store.room_for_raw()
    if why:
        logger.warning(f"資料引擎：{why}，{ds.key} 本次只記雜湊、不保存原始檔")
    changes = []
    if last and last["content_hash"] != h:
        old = store.body(last["body_sha"])
        if old is not None:                    # 上一版沒保存原始檔（容量上限）就無法逐欄比，只知道雜湊變了
            changes = parse.diff(parse.parse(ds, old).rows, p.rows, ds.noise)
    kept = store.put(ds.key, got, resp, h, len(p.rows), ds.parser_ver, at, slot, why is None, last, changes)
    # 定案：資料日隔天（含）之後再抓一次，內容和前一次相同。月資料：過了申報期限後內容不再變
    settled = bool(last and last["content_hash"] == h and ds.period == "day" and now.date().isoformat() > got)
    v = judge(ds, p, now, settled)
    try:                                       # 第二層：內容合不合理。只記在 detail.rules，不改上面的判定
        content = rules.content_checks(ds.key, p, lambda: [r["n_rows"] for r in store.days(8, ds.key)
                                                           if r["data_date"] < got and r["content_hash"] and r["n_rows"]][:5])
    except Exception as e:
        logger.warning(f"資料引擎 {ds.key} 內容檢查：{type(e).__name__} {str(e)[:120]}")
        content = {"status": "error", "notes": [type(e).__name__]}
    cur = store.day(ds.key, got)
    seen = [c["content_hash"] for c in prior] + [h]
    versions = max((cur["versions"] if cur else 0) + (0 if last and last["content_hash"] == h else 1),
                   1 + sum(a != b for a, b in zip(seen, seen[1:])))         # 上次存了擷取紀錄、帳本沒寫成功時，由擷取紀錄算回來
    store.set_day(ds.key, got, status=v.status, n_rows=len(p.rows), n_expected=v.n_expected, n_missing=len(v.missing) + len(v.persistent),
                  detail={"missing": v.missing[:200], "persistent": v.persistent[:200],
                          "explained": {k: {"n": len(x), "codes": x[:30]} for k, x in v.explained.items()},
                          "extra": v.extra[:50], "notes": v.notes, "raw_skipped": why, "rules": content},
                  content_hash=h, versions=versions, attempts=(cur["attempts"] if cur else 0) + 1, last_error=None,
                  first_seen_at=(cur or {}).get("first_seen_at") or at, checked_at=at,
                  settled_at=((cur or {}).get("settled_at") or at) if settled else None, rule_ver=expect.RULE_VERSION)
    if out.get("status") != "not_published":
        out["status"] = v.status
    out.update(got=got, n=len(p.rows), missing=len(v.missing), persistent=len(v.persistent), codes=(v.missing + v.persistent)[:8], changed=len(changes),
               versions=versions, settled=settled, raw_kept=bool(kept))
    return out


def _why(r: Dict) -> str:
    """日誌要看得出原因：出錯寫錯誤類型；有缺寫缺幾檔與前幾個代號（官方清單的代號，和會員無關）。"""
    if r.get("status") == "error" and r.get("error"):
        return f"［{str(r['error'])[:80]}］"
    n = (r.get("missing") or 0) + (r.get("persistent") or 0)
    return f" 缺{n}（{'、'.join(r.get('codes') or [])}）" if n and r.get("status") == "gaps" else ""


def settle_problems(res: Dict) -> List[str]:
    """隔天複查後要告訴站主的項目（12/30）。前一次就缺的（persistent）不重複說；抓取出錯但前一天已經存到的也不算。"""
    out = []
    for r in res.get("results") or []:
        ds, st = catalog.DATASETS[r["dataset"]], r.get("status")
        if st == "gaps" and r.get("missing"):
            out.append(f"{ds.name}少 {r['missing']} 檔（{'、'.join((r.get('codes') or [])[:min(5, r['missing'])])}）")
        elif st == "partial":
            out.append(f"{ds.name}內容不完整")
        elif st in ("error", "skipped", "not_published") and ds.period == "day":
            cur = store.day(ds.key, res["day"])
            if not (cur and cur["content_hash"]):
                out.append(f"{ds.name}沒有取得")
    return out


def run_slot(slot: str, now: Optional[datetime] = None, fetch: Callable = transport.fetch, gap: float = GAP_SEC) -> Dict:
    """一個時段跑一輪。同一台主機被擋（403／429／307／驗證頁）後，本輪不再打那台主機。"""
    now = now or _now()
    try:
        day = target_day(slot, now)
    except Exception as e:
        logger.warning(f"資料引擎 {slot}：無法判斷是否交易日（{e}），本輪不執行")
        return {"slot": slot, "skipped": "calendar_unknown", "results": []}
    if day is None:
        return {"slot": slot, "skipped": "holiday", "results": []}
    res, last_at, blocked = [], {}, set()

    def one(ds) -> Dict:
        host = urlsplit(ds.url).hostname or ""
        if host in blocked:
            return {"dataset": ds.key, "status": "skipped", "error": f"{host} 本輪已拒絕，停手"}
        wait = gap - (time.monotonic() - last_at.get(host, -1e9))
        if wait > 0:
            time.sleep(wait)
        try:
            r = capture(ds, day, slot, now if fetch is not transport.fetch else _now(), fetch)
        except Exception as e:
            logger.error(f"資料引擎 {ds.key}: {e}", exc_info=True)
            r = {"dataset": ds.key, "status": "error", "error": f"{type(e).__name__}", "kind": "internal"}
        last_at[host] = time.monotonic()
        if r.get("kind") == "blocked":
            blocked.add(host)
        return r

    for ds in catalog.DATASETS.values():
        if slot in ds.slots:
            res.append(one(ds))
    # 連線逾時或伺服器錯誤：其他都抓完後再補抓一次（同一個官方網址，只補一次）。被拒絕的主機不再打
    for i, r in enumerate(res):
        if r.get("status") == "error" and r.get("kind") in ("network", "http"):
            again = one(catalog.DATASETS[r["dataset"]])
            if again["status"] != "skipped":
                res[i] = dict(again, retried=True)
    logger.info(f"資料引擎 {slot} {day}：" + "、".join(
        f"{r['dataset']}={r['status']}" + (f"({r['n']})" if r.get("n") else "") + (f" 變{r['changed']}" if r.get("changed") else "") + _why(r) + ("（補抓）" if r.get("retried") else "")
        for r in res))
    if slot == catalog.SLOT_SETTLE:
        try:
            from . import checks
            c = checks.run(day.isoformat(), now if fetch is not transport.fetch else None)
            logger.info(f"資料引擎內容檢查 {day}（{c['secs']} 秒）：" + "、".join(
                f"{k}={v['status']}" for k, v in c["items"].items() if v["status"] not in ("complete", "collecting")))
        except Exception as e:
            logger.error(f"資料引擎內容檢查: {e}", exc_info=True)
    return {"slot": slot, "day": day.isoformat(), "results": res}
