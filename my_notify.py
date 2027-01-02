"""會員通知的產生（2026-12-28）：早上彙整、收盤後彙整、重要公告單發，去重、每日上限；只有排程與到價檢查會呼叫。

- 每天最多兩則彙整（早上開盤前、收盤後），真的有與這個人相關的事才產生。只有重要公告（要留意等級）與到價提醒會單獨發。
- 去重：帳號＋種類＋代號＋日期（同一天可能多件的再加公告識別碼）寫進 member_sent，與通知同一個交易；重跑、重啟、兩個實例同時跑都不會重發，
  單獨發過的公告不會再列進彙整。
- 上限：一天單發 12 則，之後的收成一則「其他通知」。到價提醒照發，但算在 12 則裡。
- 讀不到資料時不發，也不寫成「沒有」。內容只寫官方數字、日期與比較基準，不寫買賣建議。
- 日誌只寫則數與錯誤類型，不寫代號、內容、帳號。
"""
import hashlib
import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import my_events
import my_feed
import my_radar
import vault
from my_events import KINDS, md

logger = logging.getLogger(__name__)
_LOCK = threading.Lock()
KEEP_SENT_DAYS = 120
FRESH_DAYS = 10                          # 公告多久以內還沒通知過的會補進下一次彙整（跨週末、連假）
_UNIT = {"ex": "檔", "conf": "場", "agm": "場", "watch": "檔", "halt": "檔", "macro": "項", "news": "則", "revenue": "家", "quarter": "家"}
_WAIT = {"ex": "除權息", "conf": "法說會"}
_NOT_OFFICIAL = ("yfinance", "finmind", "mis", "fugle", "cnyes", "yahoo")


def _label(name: str, code: str) -> str:
    return f"{name}（{code}）" if name and name != code else str(code)


# ───────── 寫入：去重、上限、同一個交易 ─────────
def _save(conn, sub: str, n: Dict, nid: str) -> None:
    m = my_feed._members()
    m._insert_note(conn, sub, n["kind"], n["title"], n["body"], n.get("code") or "", nid=nid)
    conn.execute("INSERT INTO member_note_meta (id, sub, data) VALUES (?, ?, ?) ON CONFLICT (id) DO UPDATE SET data=EXCLUDED.data",
                 (nid, sub, json.dumps(n.get("meta") or {}, ensure_ascii=False)))


def _claim(conn, sub: str, key: str, today: str, single: bool) -> bool:
    cur = conn.execute("INSERT INTO member_sent (sub, k, day, single) VALUES (?, ?, ?, ?) ON CONFLICT (sub, k) DO NOTHING",
                       (sub, key, today, 1 if single else 0))
    return (cur.rowcount or 0) == 1


def _more(conn, sub: str, today: str, rest: List[Dict]) -> None:
    """超過上限的收成一則：同一天只有一則，之後的往裡面加，並重新標成未讀。"""
    nid = "mo" + hashlib.sha256(f"more|{sub}|{today}".encode()).hexdigest()[:14]
    r = conn.execute("SELECT data FROM member_note_meta WHERE id=? AND sub=?", (nid, sub)).fetchone()
    meta = json.loads(r["data"]) if r else {"date": today, "time": None, "lines": [], "covers": [], "hide": True}
    meta["lines"] += [{"code": n.get("code") or "", "name": "", "text": n["title"]} for n in rest]
    meta["covers"] += [i for n in rest for i in n.get("ids") or []]
    k = len(meta["lines"])
    body = "；".join(x["text"] for x in meta["lines"][:5]) + (f"；另有 {k - 5} 則" if k > 5 else "")
    conn.execute("DELETE FROM member_notes WHERE id=? AND sub=?", (nid, sub))
    _save(conn, sub, {"kind": "more", "title": f"{md(today)} 今天另外 {k} 則通知", "body": body, "meta": meta}, nid)
    conn.execute("UPDATE member_note_meta SET pushed=0 WHERE id=? AND sub=?", (nid, sub))


def deliver(sub: str, notes: List[Dict], today: str, single: bool = True) -> int:
    """notes：{key, kind, title, body, code, meta, ids}。回傳新寫入的則數（收成一則的算一則）。"""
    if not notes:
        return 0
    n_new, rest = 0, []
    with _LOCK, my_feed._conn() as conn:
        used = int(conn.execute("SELECT COUNT(*) AS n FROM member_sent WHERE sub=? AND day=? AND single=1", (sub, today)).fetchone()["n"])
        for n in notes:
            nid = my_feed.item_id(sub, n["key"])
            if not _claim(conn, sub, nid, today, single):
                continue
            if single and used >= my_feed.DAY_CAP:
                rest.append(n)
                continue
            used += single
            for i in n.get("claims") or []:                    # 列進彙整的公告：同一個交易記下，之後不再通知
                _claim(conn, sub, i, today, False)
            _save(conn, sub, n, nid)
            if n.get("tx"):                                    # 和通知同一個交易要一起寫的東西
                n["tx"](conn)
            n_new += 1
        if rest:
            _more(conn, sub, today, rest)
            n_new += 1
        if n_new:
            conn.execute("DELETE FROM member_note_meta WHERE sub=? AND id NOT IN (SELECT id FROM member_notes WHERE sub=?)", (sub, sub))
    return n_new


# ───────── 所有會員關心的股票（只在排程裡用，結果不外傳）─────────
def everyone() -> Dict[str, Dict]:
    """{sub: {names, holdings, since: {代號: 加入時間}}}"""
    my_feed._members().ensure_tables()
    out: Dict[str, Dict] = {}
    with my_feed._conn() as conn:
        def me(s):
            return out.setdefault(s, {"names": {}, "holdings": {}, "since": {}})
        for r in conn.execute("SELECT sub, code, data FROM member_records").fetchall():
            try:
                q = json.loads(vault.dec("member_records.data", r["sub"], r["data"])).get("q")
            except (ValueError, vault.Unreadable):
                q = None
            if q:
                x = me(r["sub"])
                x["names"][r["code"]], x["holdings"][r["code"]], x["since"][r["code"]] = "", q, ""
        for sql in ("SELECT sub, code, name, created_at AS at FROM member_alerts WHERE enabled=1", "SELECT sub, code, name, added_at AS at FROM member_watch"):
            for r in conn.execute(sql).fetchall():
                x = me(r["sub"])
                x["names"][r["code"]] = r["name"] or x["names"].get(r["code"], "")
                x["since"][r["code"]] = min(x["since"].get(r["code"], "9"), str(r["at"] or ""))
    return out


def _codes(who: Dict) -> set:
    return {c for x in who.values() for c in x["names"]}


def _each(who: Dict, fn, what: str) -> List[str]:
    """逐一會員處理；一個人失敗不影響其他人。回傳有新通知的帳號。全部做完才把失敗往上拋。"""
    got, bad = [], 0
    for sub, me in who.items():
        try:
            if fn(sub, me):
                got.append(sub)
        except Exception as e:
            bad += 1
            logger.warning(f"my_notify {what}: 一位會員處理失敗 {type(e).__name__}")
    _push(got)
    if bad:
        raise RuntimeError(f"{bad} 位會員的通知沒有寫成功")
    return got


def _push(subs: List[str]) -> None:
    """有開手機通知的才會送；沒設定金鑰時什麼都不做。"""
    if not subs:
        return
    try:
        import webpush
        webpush.flush(subs)
    except Exception as e:
        logger.warning(f"my_notify push: {type(e).__name__}")


def _note(sub: str, e: Dict, title: str, body: str) -> Dict:
    return {"key": e["dkey"], "kind": e["kind"], "code": e["code"], "title": title, "body": body, "ids": [my_feed.item_id(sub, e["dkey"])],
            "meta": {"name": e["name"], "t": e["title"], "d": e["detail"], "date": e["date"], "time": e["time"], "end": e["end"], "importance": e["importance"],
                     "source": e["source"], "as_of": e["as_of"], "tab": e.get("tab")}}


# ───────── 還沒通知過的公告 ─────────
def _since(now: datetime) -> str:
    """第一次執行時記下起算時間，之前的公告不補發。"""
    from state_store import store
    since = store.get_meta("my_notify_since")
    if not since:
        since = now.astimezone(timezone.utc).isoformat()
        store.set_meta_if_absent("my_notify_since", since)
    return since


def _fresh(e: Dict, today: str, now: datetime, since: str) -> bool:
    """最近才公布的：重大訊息看本站取得時間，營收與季報看取得日，處置、注意股與停止買賣看公告的起日。"""
    if e.get("first_seen"):
        t = str(e["first_seen"])
        return t >= since and t >= (now.astimezone(timezone.utc) - timedelta(days=FRESH_DAYS)).isoformat()
    lo = max(since[:10], my_events.day(today, -FRESH_DAYS if e["kind"] in ("revenue", "quarter") else -4))
    return (e["kind"] in ("revenue", "quarter", "watch") or (e["kind"] == "halt" and e["dkey"].endswith("|halt"))) and e["date"] >= lo


def _after_added(e: Dict, added: str) -> bool:
    """公告、營收、財報：加入這檔之前就有的不補發（只比到共同的精度：有時刻比時刻，只有日期比日期）。"""
    if not e.get("first_seen") and e["kind"] not in ("revenue", "quarter"):
        return True
    t = str(e.get("first_seen") or e["date"])
    return t >= added[:len(t)]


def _news_for(sub: str, me: Dict, p: Dict, evs: List[Dict]) -> List[Dict]:
    """這個人還沒被通知過的公告。"""
    mine = [my_feed.personal(e, me) for e in evs if e["code"] in me["names"] and p["on"][e["kind"]] and _after_added(e, me["since"][e["code"]])]
    if not mine:
        return []
    ids = {my_feed.item_id(sub, e["dkey"]): e for e in mine}
    with my_feed._conn() as conn:
        for r in conn.execute(f"SELECT k FROM member_sent WHERE sub=? AND k IN ({','.join('?' * len(ids))})", (sub, *ids)).fetchall():
            ids.pop(r["k"], None)
    return list(ids.values())


def send_singles() -> int:
    """要留意的公告（重要重大訊息、處置、停止買賣）逐則發；其餘等下一次彙整。"""
    now = my_events.now()
    today, since = now.strftime("%Y-%m-%d"), _since(now)
    who = everyone()
    evs, _miss = my_events.collect(_codes(who), my_events.day(today, -FRESH_DAYS), my_events.day(today, 7), macro=False)
    evs = [e for e in evs if e["importance"] >= 3 and _fresh(e, today, now, since)]
    if not evs:
        return 0

    def one(sub, me):
        out = [_note(sub, e, f"{_label(e['name'], e['code'])}{'重大訊息：' if e['kind'] == 'news' else ''}{e['title']}", e["detail"])
               for e in _news_for(sub, me, my_feed.prefs_of(sub), evs)]
        return deliver(sub, out, today)
    return len(_each(who, one, "singles"))


# ───────── 彙整共用 ─────────
def _say(e: Dict, today: str) -> str:
    """一件事寫成一句：誰、哪一天、什麼事、金額或時間。"""
    when = "今天" if e["date"] == today else md(e["date"]) + " "
    who = _label(e["name"], e["code"]) if e["code"] else ""
    if e["kind"] == "ex" and not e.get("pay"):
        last = "" if e["date"] == today else "，今天收盤仍持有才能參加"
        own = "。" + e["detail"].split("。", 1)[1] if "。" in e["detail"] else ""
        return f"{who}{when}{e['title']}" + (f"，每股現金股利 {e['cash']:g} 元" if e.get("cash") else "") + last + own
    if e.get("disp"):
        return f"{who}今天是處置最後一天" if e["end"] == today else f"{who}處置期間 {md(e['date'])} 到 {md(e['end'])}"
    if e["kind"] == "news":
        return f"{who}{e['title']}：{e['detail'][:60]}"
    if e["kind"] in ("revenue", "quarter", "watch"):
        return f"{who}{e['title']}" + (f"，{e['detail']}" if e["detail"] else "")
    if e["kind"] == "halt":
        return f"{who}{e['title']}" + (f"：{e['detail']}" if e["detail"] else f"（{when.strip()}）")
    t = f"{when.strip()} {e['time']} " if e["time"] else when
    return f"{who}{t}{e['title']}" + (f"，{e['detail']}" if e["detail"] else "")


def _counts(evs: List[Dict]) -> str:
    n: Dict[str, int] = {}
    for e in evs:
        n[e["kind"]] = n.get(e["kind"], 0) + 1
    return "、".join(f"{KINDS[k][0]} {c} {_UNIT[k]}" for k, c in n.items())


def _body(texts: List[str], notes: List[str]) -> str:
    more = f"；另有 {len(texts) - 4} 件" if len(texts) > 4 else ""
    return "；".join(t[:85] for t in texts[:4]) + more + "。" + "".join(n + "。" for n in notes)


# ───────── 早上彙整 ─────────
def _today_events(evs: List[Dict], today: str, nxt: str) -> List[Dict]:
    """今天要提醒的：除權息、法說會、股東會看到下一個交易日（含中間的週末）；其餘只看今天。"""
    out = []
    for e in evs:
        k, d = e["kind"], e["date"]
        if k == "ex":
            hit = d == today if e.get("pay") else d in (today, nxt)
        elif k in ("conf", "agm"):
            hit = today <= d <= nxt
        elif k == "macro":
            hit = d == today
        elif k == "watch":
            hit = bool(e["end"]) and today in (d, e["end"])
        else:
            hit = k == "halt" and not e.get("first_seen") and (d in (today, nxt) or e["end"] == today)
        if hit:
            out.append(e)
    return out


def send_morning(last: bool = False) -> Optional[int]:
    """早上彙整一人一則：今天與下一個交易日的事件，加上前一天收盤後到現在、還沒通知過的公告；沒有事就不發。
    除權息或法說會讀不到時，第一次先不發（回 None），last=True 才發並寫明哪一項沒有列入。"""
    now = my_events.now()
    today, since = now.strftime("%Y-%m-%d"), _since(now)
    nxt = my_events.next_open(today)
    who = everyone()
    evs, miss = my_events.collect(_codes(who), my_events.day(today, -20), max(nxt, my_events.day(today, 7)))
    gone = {m["kind"] for m in miss if m["kind"] in _WAIT and m["state"] == "missing"}
    if gone and not last:
        return None
    old = {m["kind"]: m["note"] for m in miss if m["kind"] in _WAIT and m["state"] == "stale"}
    due, new = _today_events(evs, today, nxt), [e for e in evs if _fresh(e, today, now, since)]

    def one(sub, me):
        p = my_feed.prefs_of(sub)
        if not p["am"]:
            return 0
        mine = [my_feed.personal(e, me) for e in due if (not e["code"] or e["code"] in me["names"]) and p["on"][e["kind"]]]
        have = {e["dkey"] for e in mine}
        ann = [e for e in _news_for(sub, me, p, new) if e["dkey"] not in have]
        both = sorted(mine + ann, key=lambda e: (-e["importance"], e["date"], e["time"] or "99"))
        if not both:
            return 0
        notes = [f"{_WAIT[k]}暫時無法讀取，這次沒有列入" for k in _WAIT if k in gone and p["on"][k]] + [n for k, n in old.items() if p["on"][k]]
        only = {e["code"] for e in both}
        ids = [my_feed.item_id(sub, e["dkey"]) for e in both]
        texts = [_say(e, today) for e in both]
        return deliver(sub, [{"key": f"digest|{today}", "kind": "digest", "title": f"{md(today)} 早上：{_counts(both)}", "body": _body(texts, notes),
                              "code": only.pop() if len(only) == 1 else "", "claims": [my_feed.item_id(sub, e["dkey"]) for e in ann],
                              "meta": {"date": today, "time": None, "hide": True, "covers": ids, "as_of": today, "source": "證交所、櫃買中心、公開資訊觀測站"}}],
                       today, single=False)
    return len(_each(who, one, "morning"))


# ───────── 收盤後彙整 ─────────
def _close_rows(today: str) -> Dict[str, Dict]:
    """今天的官方收盤（證交所、櫃買中心每日收盤行情）；盤中底表、參考價、無成交的不算。"""
    import stock_universe
    out = {}
    for s in stock_universe.build_full_universe():
        bad = any(s.get(k) for k in ("intraday_base", "phase_unknown", "live", "no_trade_today", "no_trade_date", "price_is_ref", "volume_unknown"))
        if s.get("quote_date") == today and not bad and s.get("close"):
            out[s["code"]] = s
    return out


_INST_TABLE = {"TSE": "inst_daily", "OTC": "inst_daily_otc"}


def _inst_late(today: str) -> set:
    """今天的法人買賣超還沒存到的市場。"""
    import market_history as mh
    from state_store import store
    mh.ensure_tables()
    with store._conn() as conn:
        return {m for m, t in _INST_TABLE.items() if not conn.execute(f"SELECT 1 AS x FROM {t} WHERE trade_date=? LIMIT 1", (today,)).fetchone()}


def _inst_streaks(codes: set, today: str) -> Optional[Dict[str, List[str]]]:
    """外資、投信到今天為止剛好滿 5 天（之後每多 5 天）同方向的文字；有一天不是官方資料、或兩個市場今天都還沒有資料時回 None。
    只有一個市場還沒到時照算，那個市場的股票不會有文字；要不要等由呼叫端看 _inst_late 決定。"""
    import market_history as mh
    from state_store import store
    days = [today] + mh.prev_days(today, 10)
    if len(days) < 11 or not codes:
        return None if codes else {}
    st, meta = store.read_metas([f"inst_source:{d}" for d in days])
    if st != "ok" or any("finmind" in str((v or {}).get("source") or "") for v in meta.values()):
        return None
    if len(_inst_late(today)) == len(_INST_TABLE):
        return None
    cs, got = sorted(codes), {}
    q = f"code IN ({','.join('?' * len(cs))}) AND trade_date IN ({','.join('?' * len(days))})"
    with store._conn() as conn:
        for t in _INST_TABLE.values():
            for r in conn.execute(f"SELECT code, trade_date, foreign_net, trust_net FROM {t} WHERE {q}", (*cs, *days)).fetchall():
                got.setdefault(r["code"], {})[r["trade_date"]] = (r["foreign_net"], r["trust_net"])
    out: Dict[str, List[str]] = {}
    for c, by in got.items():
        for i, nm in ((0, "外資"), (1, "投信")):
            sign, n, total = 0, 0, 0
            for d in days:
                v = (by.get(d) or (None, None))[i]
                s = (v > 0) - (v < 0) if v is not None else 0
                if not s or (sign and s != sign):
                    break
                sign, n, total = s, n + 1, total + v
            if n and n % 5 == 0:
                out.setdefault(c, []).append(f"{nm}連續 {n} 個交易日{'買超' if sign > 0 else '賣超'}，合計 {abs(int(total)):,} 張")
    return out


def _volume_ratio(rows: Dict[str, Dict], codes: set, today: str) -> Optional[Dict[str, str]]:
    import market_history as mh
    from state_store import store
    days = mh.prev_days(today, 20)
    cs = sorted(codes & set(rows))
    if len(days) < 20:
        return None
    if not cs:
        return {}
    with store._conn() as conn:
        rs = conn.execute(f"SELECT code, COUNT(*) AS n, SUM(lots) AS s FROM official_volume WHERE code IN ({','.join('?' * len(cs))}) "
                          f"AND bar_date IN ({','.join('?' * 20)}) GROUP BY code", (*cs, *days)).fetchall()
    out = {}
    for r in rs:
        v, avg = rows[r["code"]].get("volume_lots") or 0, (r["s"] or 0) / 20
        if r["n"] == 20 and avg > 0 and v > avg * 3:                  # 20 天缺任何一天就不算
            out[r["code"]] = f"成交量 {v:,.0f} 張，是前 20 個交易日平均 {avg:,.0f} 張的 {v / avg:.1f} 倍"
    return out


def _price_reset(code: str, market, since: str, today: str) -> bool:
    """since 之後到今天，官方參考價有沒有和前一天收盤不同。有任何一天無法判斷也當成有，寧可不通知。"""
    import market_history
    import official_bars
    m = "OTC" if market == "OTC" else "TSE"
    got, stored = official_bars.load({m: [code]}, since)
    days = [d for d in market_history.prev_days(today, 260)[::-1] if d >= since] + [today]      # 用交易日曆列出應有的日子，缺任何一天都不判斷
    brk = official_bars.breaks(days, (got.get(m) or {}).get(code) or {}, stored.get(m) or set())
    return len(days) < 230 or any(v is not False for v in brk.values())


def _high52(rows: Dict[str, Dict], codes: set, today: str) -> Dict[str, str]:
    """只用官方來源的日線；52 週內缺官方日線的股票不判斷。"""
    from state_store import store
    out, ready = {}, 0
    lo = my_events.day(today, -364)
    for c in sorted(codes & set(rows)):
        t = c + (".TWO" if rows[c].get("market") == "OTC" else ".TW")
        bars = [b for b in store.get_cached_ohlcv_bars(t, "daily", limit=270) if lo <= str(b["bar_date"])[:10] < today]
        if len(bars) < 230 or str(bars[0]["bar_date"])[:10] > my_events.day(lo, 10) or any(
                not b.get("source") or str(b["source"]).lower().startswith(_NOT_OFFICIAL) for b in bars):
            continue
        ready += 1
        px, hi, lw = rows[c]["close"], max(b["close"] for b in bars), min(b["close"] for b in bars)
        if lw <= px <= hi or _price_reset(c, rows[c].get("market"), lo, today):   # 一年內有除權息、減資或分割：價格不能直接比，不通知
            continue
        if px > hi:
            out[c] = f"收盤 {px:,.2f} 元，創 52 週新高（之前最高收盤 {hi:,.2f} 元）"
        elif px < lw:
            out[c] = f"收盤 {px:,.2f} 元，創 52 週新低（之前最低收盤 {lw:,.2f} 元）"
    if codes:
        store.set_meta("my_high52_ready", ready > 0)
    return out


def _price_marks(rows: Dict[str, Dict], codes: set, today: str) -> Dict[str, Dict[str, str]]:
    """站上／跌破均線、60 日新高新低的文字：{代號: {"ma": 文字, "high60": 文字}}。只用交易所原始收盤價。"""
    import price_ranks
    by: Dict[str, List[str]] = {}
    for c in sorted(codes & set(rows)):
        by.setdefault(rows[c].get("market"), []).append(c)
    out = {}
    for c, r in price_ranks.watch(by, today).items():
        t = {}
        if r.get("ma"):
            t["ma"] = "、".join(f"{'站上' if way > 0 else '跌破'} {k} 日均線（{px:,.2f} 元）" for k, way, px in r["ma"])
        if r.get("hl"):
            way, px = r["hl"]
            t["high60"] = f"創 60 日新{'高' if way > 0 else '低'}（之前最{'高' if way > 0 else '低'}收盤 {px:,.2f} 元）"
        out[c] = t
    return out


def send_close(last: bool = False) -> Optional[int]:
    """收盤後彙整一人一則：達到自己開啟的條件（漲跌幅等）的股票，加上今天還沒通知過的公告；都沒有就不發。
    今天的官方收盤還沒齊就回 None；法人還沒公布時，有開這一項的人等下一次。last=True 時照發並寫明沒有列入的項目，收盤沒取得則在最後拋出。"""
    now = my_events.now()
    today, since = now.strftime("%Y-%m-%d"), _since(now)
    rows = _close_rows(today)
    if not {"TSE", "OTC"} <= {s.get("market") for s in rows.values()} or len(rows) < 1000:
        if not last:
            return None
        rows = {}
    who = everyone()
    with my_feed._conn() as conn:
        radar = my_radar.wanted(conn, my_feed._members()._clean_radar)
    for s in radar:                                       # 沒有自選股、只存了雷達條件的人也要處理
        who.setdefault(s, {"names": {}, "holdings": {}, "since": {}})
    prefs = {s: my_feed.prefs_of(s) for s in who}
    evs, _miss = my_events.collect(_codes(who), my_events.day(today, -FRESH_DAYS), my_events.day(today, 7), macro=False)
    new = [e for e in evs if _fresh(e, today, now, since)]
    want = lambda k: {c for s, me in who.items() if prefs[s]["pm"] and prefs[s]["on"][k] for c in me["names"]}

    def safe(fn, *a):                                     # 某一項算不出來只影響那一項
        try:
            return fn(*a)
        except Exception as e:
            logger.warning(f"my_notify {fn.__name__}: {type(e).__name__}")
            return None
    inst = safe(_inst_streaks, want("inst"), today)
    late = safe(_inst_late, today) if inst is not None else None
    # 上市、上櫃分開看（1/1）：上櫃還沒到，只有上市股票的人不用等，也不寫「還沒有取得」
    no_inst = lambda me: inst is None or late is None or any((rows.get(c) or {}).get("market") in (*late, None) for c in me["names"] if late)
    vol = safe(_volume_ratio, rows, want("volume"), today)
    hi52 = safe(_high52, rows, want("high52"), today) or {}
    marks = safe(_price_marks, rows, want("ma") | want("high60"), today)
    rdata = safe(my_radar.load) if any(prefs[s]["pm"] for s in radar) else None

    def one(sub, me):
        p = prefs[sub]
        on = p["on"]
        if not p["pm"] or (on["inst"] and not last and no_inst(me)):
            return 0
        fs, rgot, rnote, rsave = radar.get(sub), [], [], []
        if fs:
            with my_feed._conn() as conn:
                rgot, rnote, rsave, gap = my_radar.compare(conn, sub, fs, rdata, today)
            if gap and not last:                          # 資料不齊：等下一次；最後一次照發並寫明
                return 0
        lines = []
        for s in (rows[c] for c in me["names"] if c in rows):
            c, x = s["code"], s.get("change_pct")
            got = [f"{'上漲' if x > 0 else '下跌'} {abs(x):.2f}%"] if on["move"] and x is not None and abs(x) >= p["move_pct"] else []
            mk = (marks or {}).get(c) or {}
            got += [t for k, t in (("ma", mk.get("ma")), ("high60", mk.get("high60")), ("high52", hi52.get(c)), ("volume", (vol or {}).get(c))) if on[k] and t]
            got += ((inst or {}).get(c) or []) if on["inst"] else []
            if got:
                lines.append({"code": c, "name": me["names"].get(c) or s.get("name") or c, "close": s["close"], "pct": x, "text": "；".join(got)})
        lines.sort(key=lambda r: -abs(r["pct"] or 0))
        own = len(lines)
        for g in rgot:
            c = str(g["row"]["code"])
            s = rows.get(c) or {}
            lines.append({"code": c, "name": g["row"].get("name") or c, "close": s.get("close"), "pct": s.get("change_pct"), "text": f"新符合「{g['name']}」"})
        ann = sorted(_news_for(sub, me, p, new), key=lambda e: (-e["importance"], e["date"], e["time"] or "99"))
        if not lines and not ann:
            if rsave:
                with my_feed._conn() as conn:
                    my_radar.commit(conn, sub, fs, rsave)
            return 0
        off = ["今天的官方收盤沒有取得，沒有比較漲跌幅"] if not rows else []
        half = {"TSE": "上市", "OTC": "上櫃"}.get(next(iter(late)), "") if inst is not None and late and len(late) == 1 else ""      # 只缺一個市場時寫明是哪一個
        off += [f"{half}法人買賣超今天還沒有取得，沒有列入"] if on["inst"] and no_inst(me) else []
        off += ["前 20 日成交量不完整，沒有比較成交量"] if on["volume"] and vol is None and rows else []
        off += ["均線與 60 日新高新低這次沒有算出來，沒有列入"] if (on["ma"] or on["high60"]) and marks is None else []
        off += rnote
        texts = [_label(r["name"], r["code"]) + (f"收盤 {r['close']:,.2f} 元，" if r["close"] is not None else "") + r["text"] for r in lines] + [_say(e, today) for e in ann]
        ids = [my_feed.item_id(sub, e["dkey"]) for e in ann]
        head_own = f"{own} 檔收盤有變化" if own else ""
        head_radar = f"{len({g['row']['code'] for g in rgot})} 檔新符合雷達條件" if rgot else ""
        head = "、".join(x for x in (head_own, head_radar, _counts(ann)) if x)
        return deliver(sub, [{"key": f"close|{today}", "kind": "close", "code": lines[0]["code"] if len(lines) == 1 and not ann else "", "claims": ids,
                              "tx": (lambda conn: my_radar.commit(conn, sub, fs, rsave)) if rsave else None,
                              "title": f"{md(today)} 收盤後：{head}", "body": _body(texts, off),
                              "meta": {"t": "、".join(x for x in (head_own, head_radar) if x) or "0 檔收盤有變化", "d": "。".join(off), "date": today, "time": None, "lines": lines, "hide": not lines, "covers": ids,
                                       "as_of": today, "source": "證交所、櫃買中心每日收盤行情" + ("；基本面雷達名單" if rgot else "")}}], today, single=False)
    n = len(_each(who, one, "close"))
    if not rows:
        raise RuntimeError("今天的官方收盤行情沒有取得")
    return n


# ───────── 到價提醒掛接（price_alerts.HOOKS）─────────
def alert_hooks() -> Dict:
    """到價檢查本身在 members.check_member_alerts；這裡只接會員的開關、每日計數與手機推播。"""
    def in_tx(conn, sub, nid, day):
        conn.execute("INSERT INTO member_sent (sub, k, day, single) VALUES (?, ?, ?, 1)", (sub, nid, day))
    return {"want": lambda sub: my_feed.prefs_of(sub)["on"]["price"], "in_tx": in_tx, "after": _push}


# ───────── 排程入口 ─────────
def tick() -> Dict:
    """約每 10 分鐘：記下新公布的營收與財報、發重要公告、把安靜時段累積的手機通知送出去。"""
    new = my_events.scan()
    n = send_singles()
    import webpush
    webpush.flush()                                       # 沒有設定金鑰時直接返回
    return {"new": new, "members": n}


def prune() -> None:
    cut = my_events.day(my_events.now().strftime("%Y-%m-%d"), -KEEP_SENT_DAYS)
    with my_feed._conn() as conn:
        conn.execute("DELETE FROM member_sent WHERE day<?", (cut,))
        conn.execute("DELETE FROM member_radar_seen WHERE day<?", (cut,))
    my_events.prune()
