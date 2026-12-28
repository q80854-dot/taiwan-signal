"""資料作業流程（docs/ops/DATA_SOP.md）的目前狀態：每一種資料走到哪一步、下一步是什麼。

只讀記憶體與已存的紀錄，不對外連線，也不改任何資料。給站主的系統工具頁用（/api/admin/data-sop）。
"""
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 新鮮度代號 → 校驗項目（crawler.validate.run_all 的鍵）
_CHECK_KEYS = {"tse_quote": ("tse_quote",), "otc_quote": ("otc_quote",), "foreign": ("foreign",), "margin": ("margin",),
               "taifex": ("taifex_futures", "taifex_options", "taifex_pcr", "taifex_large"), "inst": ("inst",),
               "foreign_holding": ("foreign_holding",)}
_DAILY = ("tse_quote", "otc_quote", "foreign", "taifex", "inst", "foreign_holding", "margin")
# 內容核對（content_audit）負責的資料：(鍵, 名稱, 官方多久公布一次, 規則字首)
_PERIODIC = (("revenue", "月營收", "每月 10 日前", "R"), ("income", "綜合損益表", "每季", "F"),
             ("balance", "資產負債表", "每季", "B"), ("valuation", "本益比、殖利率、股價淨值比", "每個交易日", "V"),
             ("inst", "上櫃三大法人", "每個交易日", "C"))
STATE_ZH = {"ok": "已上站", "wait": "等官方公布", "late": "還沒到", "abnormal": "日期不對", "unknown": "無法判斷", "none": "還沒載入"}
CHECK_ZH = {"pass": "通過", "warn": "有提醒", "fail": "沒通過", "none": "還沒核對"}


def _hm(m) -> Optional[str]:
    try:
        return f"{int(m) // 60:02d}:{int(m) % 60:02d}"
    except (TypeError, ValueError):
        return None


def _checks(keys, allc: Dict[str, List[Dict]]) -> Dict:
    """沒有任何一項真的核對過（全部略過）就寫「還沒核對」，不寫成通過。"""
    from crawler import validate
    cs = [c for k in keys for c in (allc.get(k) or [])]
    st = validate.worst(cs)
    if st not in ("pass", "warn", "fail"):
        return {"status": "none", "n": 0, "note": ""}
    bad = [c for c in cs if c["status"] == st and st != "pass"]
    return {"status": st, "n": sum(1 for c in cs if c["status"] in ("pass", "warn", "fail")),
            "note": "；".join(f"{c['check']}：{c['detail']}" for c in bad[:2])}


def _next(key: str, state: str, chk: str, now: datetime, trading: bool) -> str:
    import freshness
    if chk == "fail":
        return "和官方網頁逐一核對，確認前不改數字"
    if state == "abnormal":
        return "查抓取紀錄，確認來源給的日期"
    if state == "unknown":
        return "先確認休市表，下一輪再判斷"
    if state in ("late", "wait"):
        gap = "每 5 分鐘" if trading and 14 <= now.hour <= 23 else "每 20 分鐘"
        t = f"{gap}再試" + ("，平常到齊的時間附近加密到每 2 分鐘" if key in freshness.QUICK_KEYS and gap == "每 5 分鐘" else "")
        return t + ("；晚 90 分鐘以上會通知你" if state == "late" else "")
    return "看提醒內容" if chk == "warn" else ""


def _daily_rows(now: datetime) -> List[Dict]:
    import freshness
    from crawler import planner, registry, validate
    st = {i["key"]: i for i in freshness.status(now)["items"]}
    allc = validate.run_all()
    learn = planner._load()
    by = {it.get("freshness"): it["key"] for it in reversed(registry.ITEMS) if it.get("freshness")}
    today = now.strftime("%Y-%m-%d")
    try:
        trading = freshness.is_trading_day(now, freshness._holiday_strict)
    except Exception:
        trading = False
    out = []
    for k in _DAILY:
        i = st.get(k)
        if not i:
            continue
        state = i["status"] if i["status"] in STATE_ZH else "unknown"
        if state == "ok" and trading and (i.get("date") or "") < today:
            state = "wait"                                 # 上一個交易日的資料正常，今天的還沒到公布時間
        ck = by.get(k)
        hist = [h for h in (learn.get(ck) or []) if isinstance(h, list) and len(h) == 2]
        got = next((h for h in reversed(hist) if h[0] == i.get("date")), None)
        win = planner.window(ck) if ck else None
        c = _checks(_CHECK_KEYS[k], allc)
        out.append({"key": k, "name": i["name"], "source": i["source"], "plan": i["publish"], "usual": (win or {}).get("p50"),
                    "days": (win or {}).get("days") or 0, "date": i.get("date"), "arrived": _hm(got[1]) if got else None,
                    "state": state, "state_zh": STATE_ZH[state], "check": c["status"], "check_zh": CHECK_ZH[c["status"]],
                    "check_note": c["note"], "check_n": c["n"], "held": None, "next": _next(k, state, c["status"], now, trading)})
    return out


def _periodic_rows() -> List[Dict]:
    import content_audit as ca
    st = ca.current()
    v = ca.owner_view(10 ** 6)
    held: Dict[str, int] = {}
    for r in v["rows"]:
        if r["action"] == ca.HOLD and not r["released"]:
            held[r["rule"][0]] = held.get(r["rule"][0], 0) + 1
    out = []
    for k, name, plan, pre in _PERIODIC:
        n = int(st["checked"].get(k) or 0)
        h, g = held.get(pre, 0), [r for r in st["guard"] if r[0] == pre]
        chk = "none" if not n else "fail" if (h or g) else "pass"
        nxt = ("規則一次命中太多檔，先確認官方有沒有改格式" if g else f"{h} 項{'先不顯示' if ca.mode() == 'on' else '對不上（目前只記錄，畫面照常顯示）'}，到下方「數字核對」逐項看" if h
               else "" if n else "第一次用到時載入，載入後自動核對")
        out.append({"key": "audit_" + k, "name": name, "source": "", "plan": plan, "usual": None, "days": 0, "date": None, "arrived": None,
                    "state": "ok" if n else "none", "state_zh": STATE_ZH["ok" if n else "none"], "check": chk, "check_zh": CHECK_ZH[chk],
                    "check_note": "", "check_n": n, "held": h, "next": nxt})
    return out


def board(now: Optional[datetime] = None) -> Dict:
    """每一種資料一列。某一組讀不到就標 error，不當成沒有問題。"""
    import freshness
    now = now or freshness.now_tpe()
    rows, err = [], []
    for name, fn in (("每日資料", lambda: _daily_rows(now)), ("財報與估值", _periodic_rows)):
        try:
            rows += fn()
        except Exception as e:
            logger.warning(f"data_sop {name}：{type(e).__name__}: {e}")
            err.append(name)
    return {"at": time.time(), "rows": rows, "error": err,
            "n_late": sum(r["state"] in ("late", "abnormal") for r in rows), "n_fail": sum(r["check"] == "fail" for r in rows)}
