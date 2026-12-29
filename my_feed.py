"""「與我相關」與會員通知（2026-12-27）：每個帳號自己的事件清單、通知偏好、去重與上限。

鐵則：
- 帳號（sub）一律由呼叫端從登入工作階段取得，本模組每一句查詢都帶 sub；結果不快取，不會拿到別人的。
- 站主也沒有讀取別人內容的路徑；站主登入時看到的是自己的自選股，和一般會員走同一條路。日誌只寫筆數與錯誤類型，不寫代號、內容、帳號。
- 事件內容來自 my_events（官方公開資料）。頁面、通知面板、鈴鐺未讀數都用 feed() 這一份，數字不會對不上。
"""
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import my_events
from my_events import KINDS

logger = logging.getLogger(__name__)
_TPE = timezone(timedelta(hours=8))
LOOK_AHEAD = 60                         # 「接下來最近一件」最多往後看幾天
DAY_CAP = 12                            # 一天單獨發的上限，超過收成一則
MOVE_CHOICES = (3, 5, 7, 9)
EXTRA_NAMES = {"digest": "早上彙整", "close": "收盤後彙整", "more": "其他通知", "other": "通知"}

DDL = """
    CREATE TABLE IF NOT EXISTS member_notify (
        sub TEXT PRIMARY KEY, data TEXT, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS member_note_meta (
        id TEXT PRIMARY KEY, sub TEXT, data TEXT, pushed INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS idx_member_note_meta_sub ON member_note_meta(sub);
    CREATE TABLE IF NOT EXISTS member_sent (
        sub TEXT, k TEXT, day TEXT, single INTEGER DEFAULT 0, PRIMARY KEY (sub, k)
    );
    CREATE TABLE IF NOT EXISTS member_feed_read (
        sub TEXT, id TEXT, at TEXT, PRIMARY KEY (sub, id)
    );
    CREATE TABLE IF NOT EXISTS member_radar_seen (
        sub TEXT, k TEXT, data TEXT, day TEXT, PRIMARY KEY (sub, k)
    );
"""
TABLES = ("member_notify", "member_note_meta", "member_sent", "member_feed_read", "member_radar_seen")


def _members():
    import members
    return members


def _conn():
    from state_store import store
    return store._conn()


def _today() -> str:
    return my_events.now().strftime("%Y-%m-%d")


def item_id(sub: str, dkey: str) -> str:
    """同一個帳號、同一件事永遠同一個編號；看不出代號與帳號。"""
    return "mf" + hashlib.sha256(f"mf|{sub}|{dkey}".encode()).hexdigest()[:14]


# ───────── 偏好 ─────────
def default_prefs() -> Dict:
    return {"on": {k: v[1] for k, v in KINDS.items()}, "move_pct": 5, "am": True, "pm": True,
            "quiet": True, "quiet_from": "22:00", "quiet_to": "07:00", "push_detail": False}


def _hm(v) -> Optional[str]:
    s = str(v or "")
    if len(s) == 5 and s[2] == ":" and s[:2].isdigit() and s[3:].isdigit() and int(s[:2]) < 24 and int(s[3:]) < 60:
        return s
    return None


def clean_prefs(raw: Dict, base: Dict) -> Dict:
    """只收認得的鍵與型別；其他一律忽略，沿用 base。"""
    out = {**base, "on": dict(base["on"])}
    on = raw.get("on")
    if isinstance(on, dict):
        out["on"].update({k: v for k, v in on.items() if k in KINDS and isinstance(v, bool)})
    for k in ("am", "pm", "quiet", "push_detail"):
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    if not isinstance(raw.get("move_pct"), bool) and raw.get("move_pct") in MOVE_CHOICES:
        out["move_pct"] = int(raw["move_pct"])
    for k in ("quiet_from", "quiet_to"):
        out[k] = _hm(raw.get(k)) or out[k]
    return out


def prefs_of(sub: str) -> Dict:
    m = _members()
    m.ensure_tables()
    with _conn() as conn:
        r = conn.execute("SELECT data FROM member_notify WHERE sub=?", (sub,)).fetchone()
    base = default_prefs()
    if not r:
        if m.get_prefs(sub).get("events") is False:        # 12/27 以前在設定關掉「自選股事件提醒」的人：沿用他的選擇
            base["on"].update(ex=False, conf=False)
        return base
    try:
        return clean_prefs(json.loads(r["data"]) or {}, base)
    except (TypeError, ValueError):
        return base


def save_prefs(sub: str, patch: Dict) -> Dict:
    p = clean_prefs(patch if isinstance(patch, dict) else {}, prefs_of(sub))
    m = _members()
    with _conn() as conn:
        conn.execute("INSERT INTO member_notify (sub, data, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT (sub) DO UPDATE SET data=EXCLUDED.data, updated_at=EXCLUDED.updated_at",
                     (sub, json.dumps(p), m._now()))
    return p


def kind_list(p: Dict) -> List[Dict]:
    """ready=False：資料還不夠，開了也不會發（設定頁照實說明）。"""
    from state_store import store
    ready = {"high52": store.get_meta("my_high52_ready") is True}
    return [{"key": k, "ready": ready.get(k, True), "name": v[0], "when": v[2], "on": p["on"][k], "default": v[1], "close": k in my_events.CLOSE_KINDS} for k, v in KINDS.items()]


# ───────── 這個帳號關心的股票 ─────────
def interests(sub: str) -> Dict:
    """{names: {代號: 名稱}, watch, holdings: {代號: 股數}, alerts}。只查這一個帳號。"""
    import records
    _members().ensure_tables()
    with _conn() as conn:
        w = conn.execute("SELECT code, name FROM member_watch WHERE sub=?", (sub,)).fetchall()
        a = conn.execute("SELECT code, name FROM member_alerts WHERE sub=? AND enabled=1", (sub,)).fetchall()
        h = {r["code"]: r["q"] for r in records.load_all(conn, sub) if r.get("q")}
    names = {c: "" for c in h}
    names.update({r["code"]: r["name"] or "" for r in a})
    names.update({r["code"]: r["name"] or "" for r in w})
    return {"names": names, "watch": len({r["code"] for r in w}), "holdings": h, "alerts": len(a)}


def personal(e: Dict, me: Dict) -> Dict:
    """補上這個帳號才有的內容：自選股存的名稱、依持有股數算的預估現金股利；手上沒有的除權息降為一般。"""
    e = dict(e, name=me["names"].get(e["code"]) or e["name"] or e["code"])
    q = me["holdings"].get(e["code"])
    if e["kind"] == "ex" and q:
        e["importance"] = 3
        if e.get("cash"):
            e["detail"] += f"。你持有 {q:,} 股，預估可領現金股利 {round(q * e['cash']):,} 元（未扣稅費）"
    return e


# ───────── 通知頁、日曆、總覽共用的清單 ─────────
def mask_email(v: str) -> str:
    a, _, b = str(v or "").partition("@")
    return f"{a[:1]}***@{b}" if a and b else ""


def _view(sub: str, e: Dict, me: Dict) -> Dict:
    return {"id": item_id(sub, e["dkey"]), "kind": e["kind"], "kind_name": KINDS[e["kind"]][0] if e["kind"] in KINDS else EXTRA_NAMES.get(e["kind"], "通知"),
            "code": e["code"] or None, "name": e["name"] or None, "title": e["title"], "detail": e["detail"], "date": e["date"], "time": e["time"],
            "end": e.get("end"), "importance": e["importance"], "source": e["source"], "as_of": e["as_of"], "stale": bool(e.get("stale")),
            "held": me["holdings"].get(e["code"]), "unread": False, "read": False, "lines": None, "tab": e.get("tab"), "url": e.get("url")}


def _notes(sub: str) -> List[Dict]:
    """自己的通知（新到舊）加上當時存下的資料日期、來源等。"""
    m = _members()
    m.ensure_tables()
    with _conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT n.id, n.at, n.kind, n.title, n.body, n.code, n.read, x.data FROM member_notes n "
            "LEFT JOIN member_note_meta x ON x.id=n.id AND x.sub=n.sub WHERE n.sub=? ORDER BY n.at DESC, n.id LIMIT ?", (sub, m.MAX_NOTES)).fetchall()]
    for r in rows:
        try:
            r["meta"] = json.loads(r.pop("data") or "{}")
        except ValueError:
            r["meta"] = {}
        t = datetime.fromisoformat(str(r["at"]).replace("Z", "+00:00")).astimezone(_TPE)
        r["day"], r["hm"], r["unread"] = t.strftime("%Y-%m-%d"), t.strftime("%H:%M"), not r["read"]
    return rows


_OLD = {"price_up": "price", "price_down": "price", "events": "digest"}


def note_view(r: Dict, me: Dict) -> Dict:
    """到價結果、收盤後彙整等「只存在通知裡」的項目；公告類的通知在 feed() 併進同一個編號的事件，不重複列。"""
    x, k = r["meta"], _OLD.get(r["kind"], r["kind"])
    k = k if k in KINDS or k in EXTRA_NAMES else "other"
    code, title = r["code"] or None, r["title"]
    cut = f"（{code}）"
    if "t" not in x and code and cut in title:                 # 「名稱（代號）……」拆成名稱與標題
        nm, title = title.split(cut, 1)
        x = dict(x, name=x.get("name") or nm.strip("🔔⚠️ "))
    return {"id": r["id"], "kind": k, "kind_name": KINDS[k][0] if k in KINDS else EXTRA_NAMES[k], "code": code,
            "name": x.get("name") or me["names"].get(code) or None, "title": x.get("t") or title, "detail": x["d"] if "d" in x else r["body"],
            "date": x.get("date") or r["day"], "time": x["time"] if "time" in x else r["hm"], "end": x.get("end"), "importance": x.get("importance", 3 if k == "price" else 2),
            "source": x.get("source") or ("你設定的到價提醒" if k == "price" else None), "as_of": x.get("as_of") or r["at"], "stale": False,
            "held": me["holdings"].get(code), "unread": False, "read": False, "lines": x.get("lines"), "tab": x.get("tab"), "url": x.get("url")}


def _read_at(sub: str) -> Dict[str, str]:
    with _conn() as conn:
        return {r["id"]: r["at"] for r in conn.execute("SELECT id, at FROM member_feed_read WHERE sub=?", (sub,)).fetchall()}


def _own_ids(n: Dict) -> List[str]:
    """這則通知在清單上對應哪幾項。"""
    return ([] if n["meta"].get("hide") else [n["id"]]) + list(n["meta"].get("covers") or [])


def _items(sub: str, me: Dict, p: Dict, today: str, days: int) -> tuple:
    evs, missing = my_events.collect(me["names"], my_events.day(today, -days), my_events.day(today, LOOK_AHEAD), macro=p["on"]["macro"])
    notes, done, since = _notes(sub), _read_at(sub), my_events.day(today, -days)
    items = {v["id"]: v for v in (_view(sub, personal(e, me), me) for e in evs if p["on"].get(e["kind"], True))}
    said: Dict[str, Dict] = {}                                 # 項目 → 最近一則提到它的通知
    for n in notes:                                            # 新到舊
        if not n["meta"].get("hide") and n["id"] not in items and n["day"] >= since:
            items[n["id"]] = note_view(n, me)
        for i in _own_ids(n):
            said.setdefault(i, n)
    for i, x in items.items():
        n = said.get(i)
        x["read"] = bool(i in done and (not n or done[i] >= str(n["at"]))) or bool(n and not n["unread"])      # 讀過之後又有新通知，算未讀
        x["unread"] = bool(n) and not x["read"]
    return items, missing, notes


def feed(m: Dict, days: int = 30) -> Dict:
    """/api/my/feed。m：登入中的會員（伺服器端從 cookie 驗證得到）。
    today＝今天發生、還在進行中、或還沒讀的；upcoming＝未來；read＝已讀與已經過去的。今天與未來都把要留意的排在前面。"""
    sub, days = m["sub"], max(1, min(LOOK_AHEAD, int(days)))
    today, p, me = _today(), prefs_of(sub), interests(sub)
    items, missing, _n = _items(sub, me, p, today, days)
    hi = my_events.day(today, days)
    secs: Dict[str, List[Dict]] = {"today": [], "upcoming": [], "read": []}
    for x in items.values():
        live = x["date"] <= today <= max(x["date"], x["end"] or "")
        secs["upcoming" if x["date"] > today else "today" if x["unread"] or (live and not x["read"]) else "read"].append(x)
    for k in ("today", "upcoming"):
        secs[k].sort(key=lambda x: (-x["importance"], x["date"], x["time"] or "99", x["id"]))
    secs["read"].sort(key=lambda x: (x["date"], x["importance"], x["time"] or "", x["id"]), reverse=True)
    ahead = min(secs["upcoming"], key=lambda x: (x["date"], x["time"] or "99", -x["importance"], x["id"]), default=None)
    secs["upcoming"] = [x for x in secs["upcoming"] if x["date"] <= hi]
    name = str(m.get("name") or "").strip()
    return {"account": {"name": name or "會員", "email_masked": mask_email(m.get("email"))}, **secs,
            "next": ahead, "unread": sum(x["unread"] for x in items.values() if x["date"] <= hi),
            "coverage": {"watch": me["watch"], "holdings": len(me["holdings"]), "alerts": me["alerts"], "stocks": len(me["names"])},
            "missing": [x for x in missing if p["on"].get(x["kind"], True)] if me["names"] else [], "off": [KINDS[k][0] for k in KINDS if not p["on"][k]],
            "days": days, "date": today, "as_of": my_events.now().isoformat(timespec="seconds")}


def mark_read(m: Dict, ids: Optional[List[str]] = None) -> int:
    """標為已讀。ids 沒給＝目前看得到的（今天的與所有未讀的）全部標；只收自己清單上真的有的編號。回傳標了幾項。"""
    mm, sub = _members(), m["sub"]
    today = _today()
    items, _miss, notes = _items(sub, interests(sub), prefs_of(sub), today, LOOK_AHEAD)
    want = {str(i) for i in ids} if ids is not None else {i for i, x in items.items() if x["unread"] or x["date"] <= today <= max(x["date"], x["end"] or "")}
    want &= set(items)
    now = mm._now()
    done = {i for i, x in items.items() if x["read"]} | want
    full = [n["id"] for n in notes if n["unread"] and (ids is None or (want & set(_own_ids(n)) and all(i in done or i not in items for i in _own_ids(n))))]
    with _conn() as conn:
        for i in sorted(want):
            conn.execute("INSERT INTO member_feed_read (sub, id, at) VALUES (?, ?, ?) ON CONFLICT (sub, id) DO UPDATE SET at=EXCLUDED.at", (sub, i, now))
        conn.execute("DELETE FROM member_feed_read WHERE sub=? AND at<?", (sub, (my_events.now().astimezone(timezone.utc) - timedelta(days=120)).isoformat()))
    if full:
        mm.mark_notes_read(sub, full)
    return len(want)
