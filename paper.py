"""paper.py — 前向 Paper 帳戶模擬（Phase 5 第一刀，2026-11-09）。

把系統「實際發出並已結算」的訊號，依時間與「持倉/資金上限」模擬一個 Paper 帳戶，回答：
「如果我每一筆訊號都在能力範圍內照做，帳戶會怎麼走？」

與既有程式的分工（刻意不重造輪子）：
- 單筆分批出場與成本：沿用 scanner 結算時已算好的 pnl_twd（來自 execution.simulate_staged_exit，
  與回測同一套），本模組不重算出場。
- 本模組只加「組合層的入場容量/現金會計」：在每筆的入場時刻檢查『同時持倉數上限』與『現金上限』，
  決定哪些訊號實際進得了場。既有的 realized 權益曲線（state_store）是把所有已結算訊號的 pnl
  無腦相加、未考慮你同時只能持有 N 檔與現金有限——那會高估；本模組修正這點。

界線：純模擬、不動真錢、不碰 Champion 決策。Paper ≠ 實盤；且需真實訊號前向累積才有統計意義。
"""
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)


def _d(s: str):
    """把 ISO 字串取到日期（YYYY-MM-DD）→ date 物件；失敗回 None。"""
    try:
        return datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _is_tday(day) -> bool:
    """交易日（官方休市表）；休市表讀不到時退回週一到週五。"""
    if day.weekday() >= 5:
        return False
    try:
        import freshness
        return bool(freshness.is_trading_day(datetime(day.year, day.month, day.day, 12, 0)))
    except Exception:
        return True


def _daily_mtm_curve(taken: List[Dict], start_capital: float, prices: Optional[Dict] = None) -> Dict:
    """逐日權益曲線。taken 每筆需有 entry_d／exit_d（date，未平倉者 exit_d=None）／pnl／pv／entry_px／sign／id。

    ★ 2026-12-26 S07：有日收盤價（prices＝{id: {YYYY-MM-DD: 收盤}}）時用收盤估值：
      equity(d) = 期初 ＋ 已出場損益 ＋ Σ 部位市值 ×（收盤 ÷ 進場價 − 1）× 方向。
    那天缺收盤價就沿用前一個已知價（還沒有就用進場價），日期列入 estimated_days，不當成已核對的數字。
    完全沒有日收盤價時才退回「已結案損益平均攤到每天」的示意線——那條線看不出持有中途的下跌，
    所以不給最大回撤（原本把它算成最大回撤顯示，會低估風險）。"""
    rows = [t for t in taken if t.get("entry_d")]
    if not rows:
        return {"daily_equity_curve": [], "max_drawdown_pct": 0.0, "max_concurrent": 0,
                "equity_basis": "none", "estimated_days": []}
    prices = prices or {}
    use_px = any(prices.get(r.get("id")) for r in rows)
    d0 = min(r["entry_d"] for r in rows)
    ends = [r["exit_d"] for r in rows if r.get("exit_d")]
    if any(not r.get("exit_d") for r in rows):          # 還有未平倉：畫到最新一個有收盤價的日子
        ends += [d for d in (_d(k) for r in rows for k in (prices.get(r.get("id")) or {})) if d]
    d1 = max(ends + [d0])
    event_days = {r["entry_d"] for r in rows} | {r["exit_d"] for r in rows if r.get("exit_d")}
    last: Dict = {}
    curve, estimated = [], []
    peak, max_dd, max_concurrent = start_capital, 0.0, 0
    day = d0
    while day <= d1:
        iso = day.isoformat()
        for r in rows:                                  # 休市日也推進「最後已知價」，不影響曲線
            px = (prices.get(r.get("id")) or {}).get(iso)
            if px and day >= r["entry_d"]:
                last[r.get("id")] = float(px)
        if day.weekday() < 5 and (day in event_days or _is_tday(day)):
            realized = unreal = 0.0
            concurrent = 0
            missing = False
            for r in rows:
                if r.get("exit_d") and r["exit_d"] <= day:
                    realized += r["pnl"]
                elif r["entry_d"] <= day:
                    concurrent += 1
                    if use_px:
                        if not (prices.get(r.get("id")) or {}).get(iso):
                            missing = True
                        px, en = last.get(r.get("id")), r.get("entry_px") or 0
                        if px and en > 0:
                            unreal += r["pv"] * (px / en - 1) * r.get("sign", 1)
                    elif r.get("exit_d"):
                        total = max(1, (r["exit_d"] - r["entry_d"]).days)
                        unreal += r["pnl"] * ((day - r["entry_d"]).days / total)
            eq = start_capital + realized + unreal
            curve.append({"date": iso, "equity": round(eq, 0)})
            if missing:
                estimated.append(iso)
            peak = max(peak, eq)
            if peak > 0:
                max_dd = max(max_dd, (peak - eq) / peak * 100)
            max_concurrent = max(max_concurrent, concurrent)
        day += timedelta(days=1)
    basis = "linear_illustration" if not use_px else "daily_close_partial" if estimated else "daily_close"
    return {"daily_equity_curve": curve, "max_drawdown_pct": round(max_dd, 2) if use_px else None,
            "max_concurrent": max_concurrent, "equity_basis": basis, "estimated_days": estimated}


_BASIS_NOTE = {
    "daily_close": "逐日權益以日收盤價估值（不含盤中高低；未反映分批停利後剩餘股數的變化）",
    "daily_close_partial": "逐日權益以日收盤價估值，estimated_days 列出的日子缺收盤價、沿用前一個已知價，屬暫估",
    "linear_illustration": "沒有日收盤價，逐日線只是把結案損益平均攤到每天的示意，看不出持有中途的下跌，因此不提供最大回撤",
    "none": "沒有實際進場的部位",
}


def _pv(sig: Dict) -> float:
    """單筆進場市值（TWD）。優先用 position_value，否則 股數×進場價。"""
    pv = sig.get("position_value")
    if pv:
        return float(pv)
    from quantity import resolve_shares          # 2026-11-27 週報 P1-1：依 schema 解析；不明者以 0 計（不捏造市值）
    _qr = resolve_shares(sig)
    shares = _qr.shares if _qr.trusted else 0
    price = sig.get("entry_price") or sig.get("current_price") or 0
    return float(shares) * float(price)


def simulate_paper_portfolio(closed_signals: List[Dict], start_capital: float = 500000.0,
                             max_positions: int = 5, prices=None, open_signals: Optional[List[Dict]] = None) -> Dict:
    """以入場容量/現金上限模擬 Paper 帳戶（事件時間軸：先出場釋放額度、再入場）。

    closed_signals 每筆需有：generated_at（入場時點）、closed_at（出場時點）、pnl_twd（已結算損益），
    以及 position_value 或（suggested_shares + entry_price）。研究樣本或缺欄位者自動略過。
    回傳帳戶摘要、權益曲線（依出場日）、交易紀錄與『因容量不足未進場』的筆數。

    open_signals（2026-12-26 S08）：還沒平倉的訊號。它們同樣占名額與現金——只看已結案的話，同一段歷史會因為
    某一檔後來才結案，事後改變當時「進不進得了場」。
    prices：{訊號 id: {日期: 收盤}}，或收「實際進場的訊號清單」回傳同樣結構的函式（只查進得了場的，少打資料庫）。
    """
    # 整理可用樣本
    rows = []
    for s in closed_signals:
        if s.get("pnl_twd") is None or not s.get("generated_at") or not s.get("closed_at"):
            continue
        if s.get("research_only"):
            continue
        pv = _pv(s)
        if pv <= 0:
            continue
        rows.append({"id": s.get("id"), "code": s.get("code"), "name": s.get("name"),
                     "entry_t": str(s["generated_at"]), "exit_t": str(s["closed_at"]),
                     "pv": pv, "pnl": float(s["pnl_twd"]), "result": s.get("result"), "sig": s})
    for s in open_signals or []:
        if not s.get("generated_at") or s.get("research_only"):
            continue
        pv = _pv(s)
        if pv <= 0:
            continue
        rows.append({"id": s.get("id"), "code": s.get("code"), "name": s.get("name"),
                     "entry_t": str(s["generated_at"]), "exit_t": None, "pv": pv, "pnl": 0.0, "result": None, "sig": s})
    if not rows:
        return {"start_capital": start_capital, "final_equity": start_capital, "total_return_pct": 0.0,
                "taken": 0, "skipped_capacity": 0, "win_rate": None, "max_drawdown_pct": 0.0,
                "open_positions": 0, "daily_equity_curve": [], "equity_basis": "none", "estimated_days": [],
                "trades": [], "equity_curve": [], "note": "尚無已結算訊號可模擬（樣本累積中）"}

    # 事件時間軸：(time, order, kind, row)；同一時刻先出場(order=0)再入場(order=1)
    events = []
    for r in rows:
        if r["exit_t"]:
            events.append((r["exit_t"], 0, "exit", r))
        events.append((r["entry_t"], 1, "entry", r))
    # 12/31：同一時刻再依代號、訊號 id 排，資金不夠時誰先進場不再取決於資料庫讀取順序（同資料每次結果相同）
    events.sort(key=lambda e: (e[0], e[1], str(e[3]["code"] or ""), str(e[3]["id"] or "")))

    cash = start_capital
    open_pos: Dict = {}          # id -> pv
    taken = skipped = closed_n = 0
    wins = 0
    taken_rows: List[Dict] = []  # 實際進場者（供逐日 mark-to-market）
    trades: List[Dict] = []
    equity_curve: List[Dict] = []
    peak = start_capital
    max_dd = 0.0

    def equity() -> float:
        return cash + sum(open_pos.values())

    for t, _order, kind, r in events:
        if kind == "entry":
            if r["id"] in open_pos:
                continue
            if len(open_pos) < max_positions and cash >= r["pv"]:
                cash -= r["pv"]; open_pos[r["id"]] = r["pv"]; taken += 1
                g = r["sig"]
                taken_rows.append({"id": r["id"], "entry_d": _d(r["entry_t"]), "exit_d": _d(r["exit_t"]),
                                   "pnl": r["pnl"], "pv": r["pv"], "sig": g,
                                   "entry_px": float(g.get("entry_price") or g.get("current_price") or 0),
                                   "sign": -1 if g.get("direction") == "sell" else 1})
            else:
                skipped += 1
        else:  # exit
            if open_pos.get(r["id"]) is not None:
                cash += r["pv"] + r["pnl"]; del open_pos[r["id"]]
                closed_n += 1
                if r["pnl"] > 0:
                    wins += 1
                trades.append({"code": r["code"], "name": r["name"], "exit": r["exit_t"][:10],
                               "pnl_twd": round(r["pnl"], 0), "result": r["result"]})
                eq = equity()
                equity_curve.append({"date": r["exit_t"][:10], "equity": round(eq, 0)})
                peak = max(peak, eq)
                if peak > 0:
                    max_dd = max(max_dd, (peak - eq) / peak * 100)

    final_eq = equity()
    px = prices([t["sig"] for t in taken_rows]) if callable(prices) else prices
    mtm = _daily_mtm_curve(taken_rows, start_capital, px)
    return {
        "start_capital": round(start_capital, 0),
        "final_equity": round(final_eq, 0),
        "total_return_pct": round((final_eq - start_capital) / start_capital * 100, 2) if start_capital else 0.0,
        "taken": taken,
        "skipped_capacity": skipped,            # 因『同時持倉/現金上限』而沒進場的訊號數
        "win_rate": round(wins / closed_n * 100, 1) if closed_n else None,    # 分母＝進場且已結案
        "open_positions": len(open_pos),        # 還沒平倉（占名額；final_equity 以進場成本計，未含浮動損益）
        "max_drawdown_pct": mtm["max_drawdown_pct"],          # 以日收盤估值計；只有示意線時為 None
        "equity_basis": mtm["equity_basis"],
        "estimated_days": mtm["estimated_days"],
        "max_drawdown_realized_pct": round(max_dd, 2),        # 僅出場跳點的保守回撤（供對照）
        "max_concurrent": mtm["max_concurrent"],              # 每日最大同時持倉
        "max_positions": max_positions,
        "trades": trades[-50:],
        "equity_curve": equity_curve,                         # 出場跳點（realized）
        "daily_equity_curve": mtm["daily_equity_curve"],      # 口徑見 equity_basis
        "note": f"Paper 模擬：沿用已結算 pnl ＋ 組合入場容量/現金會計；{_BASIS_NOTE[mtm['equity_basis']]}。非實盤、需樣本累積。",
    }


def _daily_closes(sigs: List[Dict]) -> Dict:
    """進得了場的訊號 → {id: {日期: 收盤}}，取自站內日 K（只用已定案或舊有無標記的棒；同一檔只查一次）。"""
    from state_store import store
    cache: Dict[str, Dict] = {}
    out: Dict = {}
    for s in sigs:
        tk = s.get("ticker")
        if not tk:
            continue
        if tk not in cache:
            cache[tk] = {str(b["bar_date"])[:10]: float(b["close"]) for b in store.get_cached_ohlcv_bars(tk, "daily", limit=520)
                         if b.get("close") and b.get("is_final") != 0}
        out[s.get("id")] = cache[tk]
    return out


def paper_report(limit: int = 500, start_capital: Optional[float] = None,
                 max_positions: Optional[int] = None) -> Dict:
    """讀系統已結算訊號、跑 Paper 模擬。供端點/報告使用。
    ★ 2026-12-26 S05：資料庫讀不到時回 unavailable，不回 0 筆／0% 報酬／0% 回撤。"""
    try:
        from state_store import store
        from config import ACCOUNT_BALANCE_TWD, MAX_SIMULTANEOUS_POSITIONS
        st, rows = store.read_closed_trades(limit=limit)
        st2, pending = store.read_pending_signals() if st == "ok" else ("error", [])
        if st != "ok" or st2 != "ok":
            return {"unavailable": True, "error": "交易紀錄暫時無法讀取，無法計算 Paper 帳戶"}
        return simulate_paper_portfolio(
            rows,
            start_capital=start_capital if start_capital is not None else ACCOUNT_BALANCE_TWD,
            max_positions=max_positions if max_positions is not None else MAX_SIMULTANEOUS_POSITIONS,
            prices=_daily_closes, open_signals=pending,
        )
    except Exception as e:
        logger.error(f"paper_report: {type(e).__name__}: {e}")
        return {"unavailable": True, "error": "Paper 模擬失敗"}
