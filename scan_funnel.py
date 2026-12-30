"""篩選漏斗（2026-12-08，站主：「篩選漏斗要更完善」）。

把最近一次掃描拆成「全市場 → 取得最新日線 → 日線初判 → 候選 → 各關卡 → 最終訊號／觀察名單」，
每一層都只用系統實際記錄的數字：
  · 前三層：meta `last_scan_audit`（scanner 寫入）
  · 候選與最終：scan_history 中「同一個 run_id」的那一筆（找不到就是 None，前端顯示「—」，不拿別批湊）
  · 各關卡淘汰數：shadow_selection 依 run_id 統計（scanner `_sel_mark` 記錄每檔在哪一關被刷掉）
明細與掃描紀錄對不上時不顯示明細（breakdown_ok=False；原因只給站主），不補數字。
已知限制（scanner 紀錄本身分不出來，凍結檔不改）：讀不到未平倉清單而 fail-closed 時 scanner 不寫明細、
候選記為 0，漏斗會顯示候選 0；資金檢查或時段名額讀取失敗會落在「資金與風險檢查」「名額上限」，
所以這兩關說明都寫成「超過上限或無法確認」。系統故障本身由站主告警與事件紀錄呈現。
只回計數、不含個股；資料過期、掃描錯誤、抽驗不一致等系統狀態只放在 ops，且只有站主拿得到。
本模組只讀資料、不影響任何掃描或訊號（凍結檔不動，config_hash 不變）。
"""
import threading
from typing import Callable, Dict, List, Optional

_cache: Dict[str, Dict[str, int]] = {}
_cache_lock = threading.Lock()


def cached_selection_counts(run_id: str) -> Optional[Dict[str, int]]:
    """/api/state 每 30 秒輪詢：同一個 run_id 的明細在掃描寫入 last_scan_audit 前就已寫完、之後不再變，
    讀成功就記住（最多 8 批）；讀失敗不記，下次再試。"""
    with _cache_lock:
        if run_id in _cache:
            return dict(_cache[run_id])
    import shadow
    c = shadow.selection_status_counts(run_id)
    if c is not None:
        with _cache_lock:
            if len(_cache) >= 8:
                _cache.pop(next(iter(_cache)))
            _cache[run_id] = dict(c)
    return c

# (狀態, 白話名稱, 一句說明)；順序＝scanner 實際執行順序
DROP_STAGES = [
    ("risk_gate_skip", "風控暫停新訊號", "持倉數、虧損達上限，或風控資料無法確認，這次掃描不發新訊號"),
    ("active_dup", "已在追蹤中", "同一檔前一筆訊號還沒結束，不重複發"),
    ("market_stop", "大盤停止做多", "大盤重挫，暫停新做多"),
    ("fund_block", "月營收明顯衰退", "基本面硬性排除，不看技術分數"),
    ("short_block", "無法融券放空", "只影響做空訊號"),
    ("chip_below", "籌碼面扣分後未達門檻", "法人、融資券等籌碼調整後分數不夠"),
    ("quality_below", "獲利品質扣分後未達門檻", "獲利品質或重大訊息調整後分數不夠"),
    ("fund_below", "基本面扣分後未達門檻", "估值、營收等基本面調整後分數不夠"),
    ("sector_dedupe", "同產業只留最高分", "同一產業只保留分數最高的一檔"),
    ("corr_cap", "同類股曝險已滿", "連同手上持倉，同一群組的檔數已達上限"),
    ("cons_too_few_scans", "合格次數不足", "前一晚到早上的幾次掃描中，合格次數不夠"),
    ("cons_final_not_qualified", "08:20 重算未合格", "08:20 用最新資料重算後已不符合條件"),
    ("cons_no_lcb", "穩健分數算不出來", "樣本不足，無法計算穩健分數"),
    ("cons_corr_high", "與已選標的走勢太像", "和已入選的標的報酬相關過高，分散風險"),
    ("cons_other", "綜合定案未入選", "08:20 綜合排序後沒有排進名單"),
    ("cap_cut", "名額上限", "超過這次可用的訊號名額（單次、交易時段合計、剩餘持倉），或名額無法確認"),
    ("cash_risk", "資金與風險檢查", "加入後會超過帳戶資金或整體風險上限，或這道檢查無法完成，本次不發"),
    ("db_unsaved", "未入帳或未推", "寫入失敗、與已入帳訊號重複，或執行權交接時沒有發出"),
]
_DROP_KEYS = {k for k, _, _ in DROP_STAGES}
_PASS_KEYS = {"sent", "preview_ok"}
_OWNER_ONLY_DROPS = {"db_unsaved"}      # 系統問題：會員端併入「其他」，不說明原因


def _int(v) -> Optional[int]:
    try:
        return None if v is None else int(v)
    except (TypeError, ValueError):
        return None


def _role(slot) -> Optional[str]:
    """與 scanner._consensus_role 相同的判斷：綜合定案開啟時，只有定案時段（08:20）發正式訊號，其餘只產生觀察名單。"""
    try:
        from config import SESSION_CONSENSUS as C
    except Exception:
        return "legacy"
    if not C.get("enabled"):
        return "legacy"
    if not slot:
        return None
    return "final" if str(slot) == str(C.get("final_slot", "0820")) else "preview"


def build(audit: Optional[Dict], history: Optional[List[Dict]], owner: bool,
          counts_fn: Optional[Callable[[str], Optional[Dict[str, int]]]] = None) -> Optional[Dict]:
    a = audit if isinstance(audit, dict) else None
    if not a:
        return None
    rid = a.get("run_id")
    h = None
    if rid:
        h = next((x for x in (history or []) if isinstance(x, dict) and x.get("run_id") == rid), None)
    universe, examined, passed = _int(a.get("universe")), _int(a.get("examined")), _int(a.get("passed"))
    found = _int(h.get("signals_found")) if h else None
    sent = _int(h.get("signals_sent")) if h else None

    counts = None
    if rid and counts_fn is not None:
        try:
            counts = counts_fn(rid)
        except Exception:
            counts = None
    role = _role(a.get("slot"))      # 場次不明（舊紀錄沒有 slot）就是 None，不從明細推測（審查 12/08）

    breakdown_ok, note = False, None
    sent_conflict = False
    cand = found
    drops: List[Dict] = []
    watch = None
    if h is None:
        note = "找不到同一次掃描的候選紀錄"
    elif counts is None:
        note = "各關卡明細暫時無法讀取"
    elif not counts and (found or sent):
        # 有候選或有發出、明細卻是 {}：是沒有紀錄，不拿來和候選數、最終數對帳（Codex 第 6 輪）；
        # 候選與發出都是 0 時，{} 與紀錄一致（本來就沒有東西可拆）
        note = "這批掃描沒有各關卡明細紀錄"
    else:
        total = sum(int(v) for v in counts.values())
        unknown = set(counts) - _DROP_KEYS - _PASS_KEYS
        if unknown:
            note = "明細含無法辨識的狀態"
        elif total == found:
            breakdown_ok = True
        elif found == 0 and total > 0 and set(counts) == {"risk_gate_skip"}:
            # 風控熔斷時 scanner 先記下候選再清空（signals_found 記成 0），候選數以明細為準
            breakdown_ok, cand = True, total
        else:
            note = "各關卡明細與掃描紀錄的候選數對不上"
        if breakdown_ok:
            n_sent, n_prev = counts.get("sent", 0), counts.get("preview_ok", 0)
            if role is None:
                breakdown_ok, note = False, "場次不明（舊紀錄），明細不顯示"
            elif sent is None:
                breakdown_ok, note = False, "最終訊號數沒有記錄，無法對帳"      # 預覽與定案共用（Codex 第 2 輪）
            elif role == "preview":
                if n_sent or sent:
                    breakdown_ok, note = False, "觀察名單場次卻有正式訊號紀錄，明細不顯示"
                else:
                    watch = n_prev
            elif n_prev or n_sent != sent:
                breakdown_ok, note = False, "各關卡明細與最終訊號數對不上"
                sent_conflict = True                # 同一批兩份紀錄互相矛盾：最終數也顯示「—」（Codex 第 3 輪）
        if breakdown_ok:
            other = 0
            # 08:20 綜合定案計算失敗時 scanner 不標原因，候選全部落在「名額上限」；與「持倉名額已滿」分不出來，
            # 兩種可能都寫出來，不猜（scanner._consensus_pool 例外分支）
            _ambig = (role == "final" and not any(k.startswith("cons_") for k in counts)
                      and counts.get("cap_cut") and not (sent or 0))
            for k, label, desc in DROP_STAGES:
                n = int(counts.get(k, 0))
                if not n:
                    continue
                if k == "cap_cut" and _ambig:
                    # 會員只看中性說法；「定案沒完成」屬系統狀態，只給站主（審查 12/08）
                    label, desc = (("名額已滿或定案未完成", "持倉或時段名額已用完、名額無法確認，或 08:20 綜合定案沒有完成；系統紀錄無法區分")
                                   if owner else ("名額已滿或未入選", "名額已用完或沒有入選；紀錄無法區分是哪一種"))
                if k in _OWNER_ONLY_DROPS and not owner:
                    other += n
                    continue
                drops.append({"key": k, "label": label, "note": desc, "n": n})
            if other:
                drops.append({"key": "other", "label": "其他", "note": "本次未發出", "n": other})

    # 同一批兩份紀錄的最終數互相矛盾（明細記的 sent 與掃描紀錄不同）：不論候選數是否對上，最終數都顯示「—」（Codex 第 4 輪）
    # 另有無法辨識的狀態時也要比對（Codex 第 5 輪）：明細裡記的 sent 與掃描紀錄不同就是矛盾；
    # 明細整批沒有（{}，例如舊掃描沒寫明細）是「沒有紀錄」不是矛盾，最終數照掃描紀錄
    if (role in ("final", "legacy") and isinstance(counts, dict) and counts and sent is not None
            and int(counts.get("sent", 0)) != sent):
        sent_conflict = True
    if role == "preview":
        # preview_ok 在名額、資金檢查之前寫入，只代表通過技術、基本面與籌碼關卡（審查 12/08）
        last = {"key": "watch", "label": "觀察名單候選", "note": "通過技術、基本面與籌碼關卡；08:20 綜合定案時才決定是否發出",
                "n": watch}
    elif role is None:
        last = {"key": "final", "label": "最終訊號", "note": "場次不明，無法確認", "n": None}
    else:
        last = {"key": "final", "label": "最終訊號", "note": "通過全部關卡與名額、資金上限", "n": None if sent_conflict else sent}
    out = {
        "date": a.get("date"),
        "role": role,
        "stages": [
            {"key": "universe", "label": "全市場", "note": "上市櫃股票清單", "n": universe},
            {"key": "examined", "label": "取得最新日線", "note": "日 K 是應有的最新交易日，可以計算", "n": examined},
            {"key": "passed", "label": "日線初判通過", "note": "只看日線：方向成立、分數接近門檻", "n": passed},
            {"key": "candidates", "label": "候選訊號", "note": "日、週、小時線完整評分達門檻並通過技術關卡（持倉已滿且開啟高信心例外時，只計通過高信心例外門檻的標的）", "n": cand},
            last,
        ],
        "drops": drops if breakdown_ok else None,
        "breakdown_ok": breakdown_ok,
        # 對不上的原因（讀取失敗、狀態無法辨識等）屬系統狀態，只給站主；會員只看到「—」（審查 12/08）
        "breakdown_note": note if owner else None,
    }
    if owner:
        out["ops"] = {
            "run_id": rid,
            "slot": a.get("slot"),
            "not_examined": (universe - examined) if (universe is not None and examined is not None) else None,
            "stale_skipped": _int(a.get("stale_skipped")),
            "unfinal_skipped": _int(a.get("unfinal_skipped")),
            "scan_failed": _int(h.get("errors")) if h else None,
            "audited": _int(a.get("audited")),
            "mismatch": _int(a.get("mismatch")),
        }
    return out


# ───────── 逐檔查原因（2026-12-26，站主專用，唯讀）─────────
_LABEL = {**{k: (label, note) for k, label, note in DROP_STAGES},
          "sent": ("正式訊號", "通過全部關卡並發出"),
          "preview_ok": ("觀察名單候選", "通過技術、基本面與籌碼關卡；08:20 才決定是否發出")}
_KIND = {"candidate": ("成為候選", "日、週、小時線完整評分達門檻"),
         "control": ("沒有成為候選", "日線初判或完整評分沒過，被抽中當對照組"),
         "matched": ("沒有成為候選", "被選為某檔候選的配對對照")}


def _status_text(status):
    return _LABEL.get(status) or ("狀態無法辨識", str(status or "沒有記錄狀態"))


def _slot_zh(s):
    s = str(s or "")
    if len(s) == 4 and s.isdigit():
        return f"{s[:2]}:{s[2:]}"
    return {"0600_fallback": "06:00（代替前一晚 22:00）"}.get(s, "—")


def stocks(run_id: str) -> Dict:
    """同一次掃描的候選逐檔：依被篩掉的關卡分組，順序與漏斗相同。讀取失敗拋例外。"""
    from state_store import store
    with store._conn() as conn:
        rows = [dict(x) for x in conn.execute(
            "SELECT code, ticker, name, direction, raw_score, final_score, status FROM shadow_selection WHERE run_id=? "
            "ORDER BY final_score DESC", (run_id,)).fetchall()]
    order = ["sent", "preview_ok"] + [k for k, _, _ in DROP_STAGES]
    by: Dict[str, List[Dict]] = {}
    for r in rows:
        by.setdefault(str(r.get("status") or ""), []).append(
            {"code": r.get("code") or r.get("ticker"), "name": r.get("name"), "side": "空" if r.get("direction") == "sell" else "多",
             "raw": r.get("raw_score"), "final": r.get("final_score")})
    keys = sorted(by, key=lambda k: order.index(k) if k in order else 99)
    return {"run_id": run_id, "total": len(rows),
            "groups": [{"key": k, "label": _status_text(k)[0], "note": _status_text(k)[1], "rows": by[k]} for k in keys]}


def why(code: str, days: int = 10) -> Dict:
    """一檔股票最近幾個資料日各停在哪一關。只回系統真的記過的：日線初判沒過的股票沒有逐檔紀錄，查不到時照實說。"""
    import json

    import shadow
    from state_store import store
    with store._conn() as conn:
        dates = [dict(x)["d"] for x in conn.execute(
            "SELECT DISTINCT bar_date AS d FROM shadow_runs WHERE bar_date IS NOT NULL ORDER BY bar_date DESC LIMIT ?",
            (days,)).fetchall()]
        out: Dict = {"code": code, "days": len(dates), "since": dates[-1] if dates else None, "name": None, "rows": []}
        if not dates:
            return out
        sel = [dict(x) for x in conn.execute(
            "SELECT bar_date, scan_slot, name, direction, raw_score, final_score, status FROM shadow_selection "
            "WHERE code=? AND bar_date>=? ORDER BY id DESC", (code, dates[-1])).fetchall()]
        sh = [dict(x) for x in conn.execute(
            "SELECT bar_date, sample_slot, name, kind, direction, score, features FROM shadow_signals "
            "WHERE code=? AND bar_date>=? ORDER BY bar_date DESC", (code, dates[-1])).fetchall()]
    for r in sel:
        t = _status_text(r.get("status"))
        out["rows"].append({"date": r["bar_date"], "slot": _slot_zh(r.get("scan_slot")), "side": "空" if r["direction"] == "sell" else "多",
                            "raw": r.get("raw_score"), "final": r.get("final_score"), "stage": t[0], "note": t[1]})
    has = {r["bar_date"] for r in sel}
    for r in sh:
        if r["bar_date"] in has and r.get("kind") == "candidate":
            continue                               # 同一天已有逐關紀錄，不重複列「成為候選」
        if r.get("kind") == "rejected":
            try:
                k = (json.loads(r.get("features") or "{}") or {}).get("reject")
            except (ValueError, AttributeError):
                k = None
            t = ("分數達標但被規則擋下", shadow.REASONS.get(k, str(k)) if k else "原因沒有記錄")
        else:
            t = _KIND.get(r.get("kind"), ("狀態無法辨識", str(r.get("kind"))))
        # 對照組的方向是假設值（一律假設做多），不當成系統判斷的方向
        side = ("空" if r["direction"] == "sell" else "多") if r.get("kind") in ("candidate", "rejected") else None
        out["rows"].append({"date": r["bar_date"], "slot": _slot_zh(r.get("sample_slot")), "side": side,
                            "raw": r.get("score") if side else None, "final": None, "stage": t[0], "note": t[1]})
    out["rows"].sort(key=lambda x: x["date"], reverse=True)
    out["name"] = next((r.get("name") for r in sel + sh if r.get("name")), None)
    return out
