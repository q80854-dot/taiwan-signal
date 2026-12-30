"""登入中的裝置（2026-12-31）：每次登入一列，本人看得到、可以逐台登出。

只存登入憑證的雜湊、瀏覽器與系統的大類、登入時間、最近開啟時間；不存 IP、地點與瀏覽器原字串。
只有本人能看與操作，站主後台也看不到別人的。登出＝把那一張憑證放進作廢名單，立即失效。
"""
import logging
import time

logger = logging.getLogger(__name__)

DDL = """
    CREATE TABLE IF NOT EXISTS member_sessions (
        h TEXT PRIMARY KEY, sub TEXT, kind TEXT, ver BIGINT, made BIGINT, seen BIGINT, exp BIGINT
    );
    CREATE INDEX IF NOT EXISTS idx_member_sessions_sub ON member_sessions(sub);
"""
EVERY = 3600                 # 同一次登入最多一小時更新一次「最近開啟」
RETRY = 600                  # 寫不進去時 10 分鐘後再試，不在每個請求上等資料庫
_SEEN: dict = {}


def _m():
    import members
    return members


def _kind(req) -> str:
    import login_watch
    return login_watch.ua_kind(req.headers.get("User-Agent", ""))


def note(tok: str, req) -> None:
    """記下這次登入（剛登入、或打開網頁時）。寫不進去只記日誌，不影響登入。"""
    m, now = _m(), int(time.time())
    p = m.unsign(tok)
    if not p or not p.get("sub"):
        return
    h = m._cookie_h(tok)
    if now < _SEEN.get(h, 0):
        return
    if len(_SEEN) > 2000:
        _SEEN.clear()
    _SEEN[h] = now + EVERY
    try:
        m.ensure_tables()
        with m._store()._conn() as c:
            c.execute("INSERT INTO member_sessions (h, sub, kind, ver, made, seen, exp) VALUES (?,?,?,?,?,?,?) "
                      "ON CONFLICT (h) DO UPDATE SET seen=excluded.seen, kind=excluded.kind",
                      (h, p["sub"], _kind(req), int(p.get("v") or 0), int(p.get("iat") or now), now, int(p.get("exp") or 0)))
            c.execute("DELETE FROM member_sessions WHERE exp<=?", (now,))
    except Exception as e:
        _SEEN[h] = now + RETRY
        logger.warning(f"member_devices 寫入失敗：{type(e).__name__}")


def _rows(sub: str) -> list:
    m = _m()
    m._is_revoked("")                        # 確保作廢名單已載入
    ver = int(m.status_of(sub).get("sess_ver") or 0)
    with m._store()._conn() as c:
        got = [dict(r) for r in c.execute("SELECT h, kind, made, seen, exp FROM member_sessions WHERE sub=? AND ver=? AND exp>? ORDER BY seen DESC",
                                          (sub, ver, int(time.time()))).fetchall()]
    return [r for r in got if r["h"] not in m._REVOKED["h"]]


def listing(sub: str, tok: str) -> list:
    me = _m()._cookie_h(tok)
    out = [{"id": r["h"][:20], "kind": r["kind"], "made": int(r["made"]), "seen": int(r["seen"]), "me": r["h"] == me} for r in _rows(sub)]
    return sorted(out, key=lambda x: not x["me"])


def end(sub: str, did: str, tok: str) -> str:
    """登出其中一台。回 ok、me（這一台要用「登出」）、gone（不在清單上，可能已經登出）、late（這個程序已擋下，資料庫還沒寫成）。"""
    m = _m()
    r = next((x for x in _rows(sub) if len(did) == 20 and x["h"].startswith(did)), None)
    if not r:
        return "gone"
    if r["h"] == m._cookie_h(tok):
        return "me"
    done = m.revoke_hash(r["h"], int(r["exp"]))
    try:
        with m._store()._conn() as c:
            c.execute("DELETE FROM member_sessions WHERE h=?", (r["h"],))
            c.execute("DELETE FROM member_push WHERE sess=?", (r["h"],))      # 那台的手機通知一起解除
    except Exception as e:
        logger.warning(f"member_devices 清除失敗：{type(e).__name__}")       # 作廢已生效，留下的列不會再出現在清單
    return "ok" if done else "late"
