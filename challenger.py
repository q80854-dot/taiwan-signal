"""挑戰者策略（新量化）影子並行：接收、驗證、存檔、與現有策略同口徑結算、比較。

設計文件：docs/design/CHALLENGER_INTERFACE_1202.md（使用者 2026-12-02：「現在就開始準備新量化接入介面」）。

原則
- 只記錄、不推播、不影響現有訊號與風控（不碰 scanner 的決策流程、不改 config_hash）。
- 結算與現有策略的影子資料「完全同一套」：shadow._load_bars／_rescale／_entry_unfillable／_champion_track
  （隔日開盤成交、分批出場、移動停損、到期、漲跌停鎖死不成交、滑價＋手續費＋證交稅＋借券費）。
- 寧可不收也不收錯：日期不是最新交易日（過期或未來）整批拒收；每一筆價位、方向、停損位置不合理就拒收該筆，
  並回傳拒收原因（不默默丟掉）。
"""
import hmac
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))

MAX_ROWS_PER_UPLOAD = 200
MAX_BODY_BYTES = 256 * 1024
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,39}$")
_TICKER_RE = re.compile(r"^[0-9]{4,6}[A-Z]?\.(TW|TWO)$")
_ready = False


def _ddl():
    from state_store import USE_PG
    pk = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"
    return f"""
    CREATE TABLE IF NOT EXISTS challenger_signals (
        id {pk}, strategy TEXT, model_version TEXT, bar_date TEXT, ticker TEXT, code TEXT, name TEXT,
        direction TEXT, score REAL, entry REAL, stop REAL, tp1 REAL, tp2 REAL, tp3 REAL, reason TEXT,
        features TEXT, status TEXT DEFAULT 'pending', champion_r REAL, champion_status TEXT,
        exit_date TEXT, note TEXT, uploaded_at TEXT, settled_at TEXT,
        UNIQUE (strategy, bar_date, ticker)
    );
    CREATE INDEX IF NOT EXISTS idx_chal_status ON challenger_signals(strategy, status);
    CREATE INDEX IF NOT EXISTS idx_chal_date ON challenger_signals(bar_date);
    """


def ensure_table():
    global _ready
    if _ready:
        return
    from state_store import store
    with store._conn() as conn:
        for stmt in [s.strip() for s in _ddl().split(";") if s.strip()]:
            conn.execute(stmt)
    # 2026-12-31：expire_days＝上傳當時的到期天數（結算照當時的規則，之後改設定不影響進行中的列）；
    # plan_fillable＝照正式規則能不能成交（見 shadow.plan_fillable）；code_commit＝收件時的程式版本。舊列為 NULL。
    for col, typ in (("expire_days", "INTEGER"), ("plan_fillable", "INTEGER"), ("code_commit", "TEXT")):
        store._migrate_add_column("challenger_signals", col, typ)
    _ready = True


# ───────── 上傳權限 ─────────
def upload_enabled() -> bool:
    return bool((os.environ.get("CHALLENGER_UPLOAD_TOKEN") or "").strip())


def token_ok(header_value: str) -> bool:
    """Authorization: Bearer <token>，常數時間比較；未設定 token 時一律不通過（功能關閉）。"""
    tok = (os.environ.get("CHALLENGER_UPLOAD_TOKEN") or "").strip()
    if not tok or len(tok) < 24:
        return False
    v = (header_value or "").strip()
    if not v.lower().startswith("bearer "):
        return False
    return hmac.compare_digest(v[7:].strip().encode(), tok.encode())


# ───────── 驗證 ─────────
def _num(x):
    try:
        v = float(x)
        return v if v == v and v not in (float("inf"), float("-inf")) else None
    except (TypeError, ValueError):
        return None


def latest_trading_date() -> str:
    """平台目前掌握的最新官方交易日（上市／上櫃日行情較新者）；取不到時以「平日 15:30 後為今天」推估。"""
    try:
        import stock_universe as su
        raw = su._raw_mem_cache or su._load_raw_from_db() or {}
        ds = [d for d in (raw.get("tse_quote_date"), raw.get("otc_quote_date")) if d]
        if ds:
            return max(ds)
        return su._expected_latest_date()
    except Exception:
        now = datetime.now(TPE)
        d = now.date() if (now.weekday() < 5 and now.hour * 60 + now.minute >= 930) else now.date() - timedelta(days=1)
        while d.weekday() > 4:
            d -= timedelta(days=1)
        return d.isoformat()


CUTOFF_HM = (8, 30)   # 下一交易日 08:30（台北）前收件；與正式訊號 08:20 定案同一時點附近、早於 09:00 開盤


def _now():
    return datetime.now(TPE)


def submit_cutoff(asof: str) -> datetime:
    """asof_bar_date 之後第一個交易日的 08:30（台北）。休市日以 freshness.is_trading_day 判斷（含國定假日／颱風）。"""
    d = datetime.strptime(asof, "%Y-%m-%d").replace(tzinfo=TPE) + timedelta(days=1)
    try:
        from freshness import is_trading_day
    except Exception:
        def is_trading_day(x):
            return x.weekday() < 5
    for _ in range(15):
        try:
            if is_trading_day(d):
                break
        except Exception:
            if d.weekday() < 5:
                break
        d += timedelta(days=1)
    return d.replace(hour=CUTOFF_HM[0], minute=CUTOFF_HM[1], second=0, microsecond=0)


def validate(payload, latest_date=None, ref_close=None):
    """payload → (accepted_rows, rejected[{index, ticker, reason}], error or None)。
    ref_close(ticker) → 官方收盤價或 None，用來擋價位明顯不合理（偏離 ±15% 以上）的資料。"""
    if not isinstance(payload, dict):
        return [], [], "格式錯誤：最外層必須是物件"
    strategy = str(payload.get("strategy") or "").strip().lower()
    if not _NAME_RE.match(strategy):
        return [], [], "strategy 必須是 2～40 字的小寫英數字、底線或連字號"
    model_version = str(payload.get("model_version") or "").strip()[:64]
    if not model_version:
        return [], [], "缺少 model_version（用來追溯是哪一版模型產生的）"
    asof = str(payload.get("asof_bar_date") or "").strip()[:10]
    try:
        datetime.strptime(asof, "%Y-%m-%d")
    except ValueError:
        return [], [], "asof_bar_date 必須是 YYYY-MM-DD"
    latest = latest_date or latest_trading_date()
    cutoff = submit_cutoff(asof)
    if _now() >= cutoff:
        # ★ 2026-12-02 Codex 審查 [25]：候選以「下一交易日開盤」成交結算，必須在開盤前送達；
        # 否則官方日行情尚未更新的盤中時段，可能已看到當天走勢才補上傳（事後選股）。
        return [], [], (f"已超過收件截止 {cutoff.strftime('%Y-%m-%d %H:%M')}（台北）：asof_bar_date {asof} 的候選"
                        "須在下一交易日開盤前送達，整批拒收")
    if asof != latest:
        return [], [], (f"asof_bar_date {asof} 不是平台最新交易日 {latest}："
                        + ("資料過期，整批拒收（不把舊資料當今天）" if asof < latest else "日期在未來，整批拒收"))
    items = payload.get("candidates")
    if not isinstance(items, list):
        return [], [], "candidates 必須是陣列"
    if len(items) > MAX_ROWS_PER_UPLOAD:
        return [], [], f"一次最多 {MAX_ROWS_PER_UPLOAD} 筆"
    ok, bad, seen = [], [], set()
    now = datetime.now(TPE).isoformat(timespec="seconds")
    for i, c in enumerate(items):
        def rej(reason, _i=i, _c=c):
            bad.append({"index": _i, "ticker": (_c or {}).get("ticker") if isinstance(_c, dict) else None, "reason": reason})
        if not isinstance(c, dict):
            rej("每一筆必須是物件"); continue
        tk = str(c.get("ticker") or "").strip().upper()
        if not _TICKER_RE.match(tk):
            rej("ticker 格式錯誤（例：2330.TW、6488.TWO）"); continue
        if tk in seen:
            rej("同一批重複的 ticker"); continue
        d = str(c.get("direction") or "").strip().lower()
        if d not in ("buy", "sell"):
            rej("direction 只能是 buy 或 sell"); continue
        entry, stop = _num(c.get("entry")), _num(c.get("stop"))
        tps = [_num(c.get(k)) if c.get(k) is not None else None for k in ("tp1", "tp2", "tp3")]
        if not entry or entry <= 0 or not stop or stop <= 0:
            rej("entry、stop 必須是正數"); continue
        if (d == "buy" and stop >= entry) or (d == "sell" and stop <= entry):
            rej("停損在錯的一邊（做多停損要低於進場、放空要高於進場）"); continue
        if abs(entry - stop) / entry < 0.005:
            rej("停損距離小於 0.5%，R 沒有意義"); continue
        if any(t is not None and ((d == "buy" and t <= entry) or (d == "sell" and t >= entry)) for t in tps):
            rej("停利在錯的一邊"); continue
        if ref_close:
            rc = ref_close(tk)
            if rc and abs(entry / rc - 1) > 0.15:
                rej(f"進場價 {entry} 與官方收盤 {rc} 相差超過 15%，疑似資料錯誤"); continue
        score = _num(c.get("score")) if c.get("score") is not None else None
        feats = c.get("features")
        try:
            feats_s = json.dumps(feats, ensure_ascii=False)[:4000] if feats is not None else None
        except (TypeError, ValueError):
            feats_s = None
        seen.add(tk)
        ok.append({"strategy": strategy, "model_version": model_version, "bar_date": asof, "ticker": tk,
                   "code": tk.split(".")[0], "name": str(c.get("name") or "")[:40], "direction": d, "score": score,
                   "entry": round(entry, 4), "stop": round(stop, 4), "tp1": tps[0], "tp2": tps[1], "tp3": tps[2],
                   "reason": str(c.get("reason") or "")[:300], "features": feats_s, "uploaded_at": now})
    return ok, bad, None


def save(rows) -> dict:
    """存檔；同一策略同一天同一檔已存在則不覆蓋（第一次上傳為準，避免事後改答案）。"""
    if not rows:
        return {"inserted": 0, "duplicate": 0}
    ensure_table()
    from state_store import store
    cols = ["strategy", "model_version", "bar_date", "ticker", "code", "name", "direction", "score", "entry",
            "stop", "tp1", "tp2", "tp3", "reason", "features", "uploaded_at", "expire_days", "code_commit"]
    import shadow
    stamp = {"expire_days": shadow._current_expire_days(), "code_commit": shadow._code_commit()}
    ins = dup = 0
    with store._conn() as conn:
        for r in rows:
            r = {**r, **stamp}
            # ★ 2026-12-02 Codex 審查 [29]：原本「先查再插」在同批併發重送時會撞唯一鍵 → 500。
            # 改由資料庫原子處理（SQLite ≥3.24／Postgres 都支援 ON CONFLICT DO NOTHING），以影響列數判斷是否重複。
            cur = conn.execute(f"INSERT INTO challenger_signals ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
                               "ON CONFLICT (strategy, bar_date, ticker) DO NOTHING", tuple(r[c] for c in cols))
            if getattr(cur, "rowcount", 1) == 0:
                dup += 1
            else:
                ins += 1
    return {"inserted": ins, "duplicate": dup}


def ingest(payload, latest_date=None, ref_close=None) -> dict:
    ok, bad, err = validate(payload, latest_date=latest_date, ref_close=ref_close)
    if err:
        logger.warning(f"challenger 上傳整批拒收：{err}")
        return {"ok": False, "error": err, "accepted": 0, "rejected": bad}
    res = save(ok)
    logger.info(f"challenger 上傳：{payload.get('strategy')} {payload.get('asof_bar_date')} "
                f"收 {res['inserted']}、重複 {res['duplicate']}、拒收 {len(bad)}")
    return {"ok": True, "accepted": res["inserted"], "duplicate": res["duplicate"], "rejected": bad}


# ───────── 結算（與影子資料同一套） ─────────
def resolve_pending(max_rows=5000) -> dict:
    ensure_table()
    import shadow
    from state_store import store
    cur_days = shadow._current_expire_days()
    today = datetime.now(TPE).strftime("%Y-%m-%d")
    with store._conn() as conn:
        rows = [dict(x) for x in conn.execute(
            "SELECT * FROM challenger_signals WHERE status='pending' AND bar_date<? ORDER BY bar_date LIMIT ?",
            (today, max_rows)).fetchall()]
    if not rows:
        return {"checked": 0}
    since = min(r["bar_date"] for r in rows)
    bars = shadow._load_bars(sorted({r["ticker"] for r in rows}), (datetime.strptime(since, "%Y-%m-%d")
                                                                   - timedelta(days=10)).strftime("%Y-%m-%d"))
    out = {"checked": len(rows), "final": 0, "unfilled": 0, "no_fresh_price": 0, "no_bars": 0, "no_new_bars": 0, "no_entry_open": 0, "still_open": 0}
    now = datetime.now(TPE).isoformat(timespec="seconds")
    with store._conn() as conn:
        for r in rows:
            exp_days = int(r.get("expire_days") or cur_days)      # 沒記錄的舊列照原本用現行設定
            b = bars.get(r["ticker"]) or []
            age = (datetime.now(TPE).replace(tzinfo=None) - datetime.strptime(r["bar_date"], "%Y-%m-%d")).days
            if not b:
                if age > exp_days + shadow.CHAMPION_GRACE_DAYS:
                    conn.execute("UPDATE challenger_signals SET status='unresolved', note=?, settled_at=? WHERE id=?",
                                 ("平台沒有這檔的日 K（不在掃描母體）", now, r["id"]))
                    out["no_bars"] += 1
                continue
            if age > exp_days + shadow.CHAMPION_GRACE_DAYS and not any(x["bar_date"][:10] > r["bar_date"] for x in b):
                # 1/2：停牌、下市：有舊的日 K、訊號日之後一根都沒有。原本會永遠掛在待結算；比照影子策略標成無法結算，不猜結果
                conn.execute("UPDATE challenger_signals SET status='unresolved', note=?, settled_at=? WHERE id=?",
                             ("訊號日之後沒有任何日 K（停牌或下市）", now, r["id"]))
                out["no_new_bars"] += 1
                continue
            row, _scale = shadow._rescale(dict(r), b)       # 還原權息：與影子資料同一套縮放
            if shadow._entry_unfillable(row, b):
                conn.execute("UPDATE challenger_signals SET status='unfilled', note=?, settled_at=? WHERE id=?",
                             ("隔日一價鎖死，無法成交", now, r["id"]))
                out["unfilled"] += 1
                continue
            if shadow._entry_open_missing(row, b):        # 1/2：進場日缺開盤價不拿規劃價代替，先等來源補齊
                if age > exp_days + shadow.CHAMPION_GRACE_DAYS:
                    conn.execute("UPDATE challenger_signals SET status='unresolved', note=?, settled_at=? WHERE id=?",
                                 ("進場日缺開盤價，不知道成交價", now, r["id"]))
                    out["no_entry_open"] += 1
                else:
                    out["still_open"] += 1
                continue
            tr = shadow._champion_track(row, b, exp_days)
            if not tr:
                out["still_open"] += 1
                continue
            if tr["status"] == "final":
                first = next((x for x in b if x["bar_date"][:10] > r["bar_date"]), {})
                ff = shadow._fill_flag(row, first.get("open"))
                conn.execute("UPDATE challenger_signals SET status='closed', champion_r=?, champion_status='final', "
                             "exit_date=?, settled_at=?, plan_fillable=? WHERE id=?",
                             (tr["r"], tr.get("exit_date"), now, None if ff is None else int(ff), r["id"]))
                out["final"] += 1
            elif tr["status"] == "no_fresh_price":
                conn.execute("UPDATE challenger_signals SET status='unresolved', champion_status='no_fresh_price', "
                             "note=?, settled_at=? WHERE id=?", ("到期前 K 棒停更", now, r["id"]))
                out["no_fresh_price"] += 1
            else:
                out["still_open"] += 1
    return out


# ───────── 比較 ─────────
MIN_CI_DAYS = 5      # 少於 5 個訊號日不給 95% 區間（2026-12-31；原本 2 日就給，區間窄到沒有意義）


def _boot_ci(groups, n=2000, seed=11):
    import random
    keys = list(groups)
    if len(keys) < MIN_CI_DAYS:
        return None, None
    rnd = random.Random(seed)
    ms = []
    for _ in range(n):
        smp = [x for k in (rnd.choice(keys) for _ in keys) for x in groups[k]]
        ms.append(sum(smp) / len(smp))
    ms.sort()
    return round(ms[int(0.025 * n)], 3), round(ms[int(0.975 * n)], 3)


def _paired_diff_ci(mine: dict, champ: dict, n=2000, seed=13):
    """★ 2026-12-02 Codex 審查 [23][26]：同一批訊號日的配對差值。每天先算「挑戰者當日平均 − 現有策略當日平均」，
    再以訊號日重抽（兩策略同一組日期一起抽），估計等權日平均差與 95% 區間。少於 2 個共同日回 None。"""
    days = sorted(set(mine) & set(champ))
    return _day_diff_ci([sum(mine[d]) / len(mine[d]) - sum(champ[d]) / len(champ[d]) for d in days], n=n, seed=seed)


def _day_diff_ci(diffs, n=2000, seed=13):
    """每天一個差值 → 等權平均與 95% 區間（以訊號日重抽）。少於 2 日回 None。"""
    import random
    if len(diffs) < 2:
        return None
    if len(diffs) < MIN_CI_DAYS:
        return {"days": len(diffs), "mean_diff_r": round(sum(diffs) / len(diffs), 3), "ci95": [None, None],
                "estimand": "等權訊號日平均淨 R 差（挑戰者 − 現有策略）", "note": f"共同訊號日少於 {MIN_CI_DAYS} 日，不估區間"}
    rnd = random.Random(seed)
    ms = sorted(sum(rnd.choice(diffs) for _ in diffs) / len(diffs) for _ in range(n))
    return {"days": len(diffs), "mean_diff_r": round(sum(diffs) / len(diffs), 3),
            "ci95": [round(ms[int(0.025 * n)], 3), round(ms[int(0.975 * n)], 3)],
            "estimand": "等權訊號日平均淨 R 差（挑戰者 − 現有策略）"}


def _by_dir(rows):
    """{訊號日|方向: [淨R…]}（同方向比較用）。"""
    g = {}
    for r in rows:
        g.setdefault(f"{r['bar_date']}|{r.get('direction')}", []).append(float(r["champion_r"]))
    return g


def _same_direction(fin, champ):
    """★ 2026-12-31 同一天、同方向才比（原本的對照把現有策略的做多與放空混在一起；舊欄位照留）。
    2027-01-02（站主核准 OWNER-0102-RESEARCH）：先在「同日同方向」內相減，再把當天各方向的差等權平均。原本先把同日兩個方向的單
    混在一起取平均，兩邊多空筆數不同時，方向配置的差別會被當成選股能力。舊算法的平均差留在 pooled_v1，另列純做多、純放空。"""
    a, b = _by_dir(fin), _by_dir(champ)
    keys = sorted(set(a) & set(b))
    mine, ch, by_day, by_dir = {}, {}, {}, {}
    for k in keys:
        mine.setdefault(k[:10], []).extend(a[k])
        ch.setdefault(k[:10], []).extend(b[k])
        d = sum(a[k]) / len(a[k]) - sum(b[k]) / len(b[k])
        by_day.setdefault(k[:10], []).append(d)
        by_dir.setdefault(k[11:], []).append(d)
    out = _day_diff_ci([sum(v) / len(v) for _, v in sorted(by_day.items())])
    if out is None:
        return None
    old = _paired_diff_ci(mine, ch) or {}
    return dict(out, method="same-day-same-direction-v2", estimand="同日同方向先相減、當日各方向等權、各訊號日等權的平均淨 R 差（挑戰者 − 現有策略）",
                by_direction={d: _day_diff_ci(v) for d, v in sorted(by_dir.items())}, pooled_v1=old.get("mean_diff_r"))


def _stats(rs, by_c):
    fin = [r for r in rs if r["status"] == "closed" and r["champion_r"] is not None]
    g = {}
    for r in fin:
        g.setdefault(r["bar_date"], []).append(float(r["champion_r"]))
    common = sorted(set(g) & set(by_c))
    gc = {d: by_c[d] for d in common}
    ch_n = sum(len(v) for v in gc.values())
    my_c = [x for d in common for x in g[d]]
    return fin, g, common, gc, ch_n, my_c


def summary(strategy=None) -> dict:
    """每個挑戰者策略 vs 現有策略（影子 candidate）在「同一批訊號日」的已定案淨 R 比較。
    信賴區間以訊號日為叢集拔靴（同一天的訊號高度相關，不能當獨立樣本）。
    ★ 2026-12-02 Codex 審查 [25][26]：依 model_version 分開統計（混合版本的數字沒有前瞻驗證意義）；
    驗收樣本以「兩邊都已定案的共同訊號日」計，並附配對差值；sample_ready 只代表樣本量夠、可以開始審查，不代表可以替換。"""
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        q = "SELECT strategy, model_version, bar_date, direction, champion_r, status, plan_fillable FROM challenger_signals"
        rows = [dict(x) for x in conn.execute(q + (" WHERE strategy=?" if strategy else ""),
                                              ((strategy,) if strategy else ())).fetchall()]
        champ = [dict(x) for x in conn.execute(
            "SELECT bar_date, direction, champion_r, entry, stop, tp1, gap_pct, plan_fillable FROM shadow_signals "
            "WHERE kind='candidate' AND champion_status='final' AND champion_r IS NOT NULL").fetchall()]
    # ★ 2026-12-31 B2（站主核准 OWNER-1231-QUANT7）：兩邊的平均與配對差都不計入開盤已過目標 1 或已破停損的假想單
    # （正式訊號不會成交）；舊口徑另列在 fill_v1。筆數（rows／pending／unfilled／unresolved）是原始紀錄，不變。
    import shadow
    filled = lambda xs: [x for x in xs if shadow.counts_as_filled(x)]

    def by_day(xs):
        g = {}
        for c in xs:
            g.setdefault(c["bar_date"], []).append(float(c["champion_r"]))
        return g
    avg = lambda xs: round(sum(float(r["champion_r"]) for r in xs) / len(xs), 3) if xs else None
    by_c_old, champ = by_day(champ), filled(champ)
    by_c = by_day(champ)
    out = {}
    for s in sorted({r["strategy"] for r in rows}):
        rs = [r for r in rows if r["strategy"] == s]
        fin, g, common, gc, ch_n, my_c = _stats(filled(rs), by_c)
        old_fin, old_g, old_common, *_ = _stats(rs, by_c_old)
        days = sorted({r["bar_date"] for r in rs})
        versions = sorted({r.get("model_version") or "" for r in rs})
        by_version = {}
        for v in versions:
            vr = [r for r in rs if (r.get("model_version") or "") == v]
            vfin, vg, vcommon, _gc, ch_common, my_common = _stats(filled(vr), by_c)
            ofin, og, ocommon, *_ = _stats(vr, by_c_old)
            by_version[v] = {"rows": len(vr), "closed": len(vfin), "signal_days": len({r["bar_date"] for r in vr}),
                             "first_day": min(r["bar_date"] for r in vr), "last_day": max(r["bar_date"] for r in vr),
                             "avg_r": avg(vfin),
                             "common_days": len(vcommon), "common_closed": len(my_common), "common_champion_closed": ch_common,
                             "noncommon_closed": len(vfin) - len(my_common), "paired_diff": _paired_diff_ci(vg, by_c),
                             "paired_diff_same_direction": _same_direction(vfin, champ),
                             "n_unfillable": len(ofin) - len(vfin),
                             "fill_v1": {"closed": len(ofin), "avg_r": avg(ofin), "common_days": len(ocommon),
                                         "paired_diff": _paired_diff_ci(og, by_c_old)}}
        latest_v = max(versions, key=lambda v: by_version[v]["last_day"]) if versions else None
        lv = by_version.get(latest_v) or {}
        # 2027-01-02（站主核准）：筆數只數雙方都有已結案訊號的日子；原本用全部結案筆數，沒得比的日子也算進去
        sample_ready = (lv.get("common_days") or 0) >= 60 and (lv.get("common_closed") or 0) >= 300
        out[s] = {
            "signal_days": len(days), "rows": len(rs), "closed": len(fin),
            "pending": sum(r["status"] == "pending" for r in rs),
            "unfilled": sum(r["status"] == "unfilled" for r in rs),
            "unresolved": sum(r["status"] == "unresolved" for r in rs),
            "avg_r": avg(fin),
            "avg_r_ci95": _boot_ci(g),
            "fill_rule": {"version": shadow.FILL_RULE_VERSION, "n_excluded": len(old_fin) - len(fin), "note": shadow.FILL_RULE_NOTE},
            "fill_v1": {"closed": len(old_fin), "avg_r": avg(old_fin), "avg_r_ci95": _boot_ci(old_g), "common_days": len(old_common)},
            "same_days": {"days": len(common),
                          "challenger_avg_r": round(sum(my_c) / len(my_c), 3) if my_c else None,
                          "champion_avg_r": round(sum(x for v in gc.values() for x in v) / ch_n, 3) if ch_n else None,
                          "champion_rows": ch_n},
            "versions": versions,
            "mixed_versions": len(versions) > 1,
            "by_version": by_version,
            "promotion_gate": {"min_common_days": 60, "min_closed": 300, "closed_basis": "common_days", "evaluated_version": latest_v,
                               "sample_ready_all_closed": (lv.get("common_days") or 0) >= 60 and (lv.get("closed") or 0) >= 300,
                               "sample_ready": sample_ready, "ready": sample_ready,
                               "note": "只代表最新版本的樣本量達到可以開始審查的下限；替換仍須配對差值區間、帳戶層模擬、"
                                       "Paper 證據與使用者核准（CHANGE_CONTROL 第四節）"},
        }
    return out


def export_csv(strategy=None):
    import csv
    import io
    ensure_table()
    from state_store import store
    with store._conn() as conn:
        rows = [dict(x) for x in conn.execute(
            "SELECT * FROM challenger_signals" + (" WHERE strategy=?" if strategy else "") + " ORDER BY bar_date, strategy, ticker",
            ((strategy,) if strategy else ())).fetchall()]
    buf = io.StringIO()
    if rows:
        w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows([{k: _csv_safe(v) for k, v in r.items()} for r in rows])
    return buf.getvalue(), len(rows)


def _csv_safe(v):
    """★ 2026-12-02 Codex 審查 [30]：上傳者可控的文字（reason、name、features）若以 = + - @ 或 Tab／CR 開頭，
    用試算表開啟時會被當成公式執行。文字欄前面加單引號使其成為純文字；數字欄位不動。"""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v
