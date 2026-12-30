"""重大操作的來源紀錄與追查（2026-12-27 站主要求：追查內容更完整，當證據時更詳細）。

三件事：
1. context()：重大操作與站主登入當下，把請求帶來的線索記完整（毫秒時間、代理轉送鏈、主機商請求編號、語言、裝置回報…）。
2. note()／flush()：站主帳號打開過哪些功能。只記路由樣板與次數，不記網址參數、內容與股票代號。用來回答「進來之後看了什麼、改了什麼」。
3. lookup()：查 IP 的公開登記資料、所屬網路、反查主機名稱、是不是 Tor 出口。只在站主按「不是我」之後才查。

只記站主帳號；會員的請求一律略過。來源加密保存，30 天後清掉。cookie 內容不保存，只留算不回去的代碼。
只問公開登記服務，不連線、不掃描對方的設備。
"""
import atexit
import hashlib
import ipaddress
import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)
BUCKET = 600                  # 同一條路由每 10 分鐘合併成一筆
FLUSH_GAP = 60
MEM_MAX = 3000
TRAIL_MAX = 5000               # 一份證據最多收錄幾筆足跡
LOOKUP_MAX_IPS = 5
LOOKUP_BUDGET = 90            # 整份追查最多花幾秒；證據先保存好才查，不影響凍結
_lock = threading.Lock()
_wlock = threading.Lock()
_tl = threading.local()
_buf: Dict[tuple, List] = {}
_last = {"flush": 0.0, "ready": False}
_DDL = """
    CREATE TABLE IF NOT EXISTS op_trail (
        id TEXT PRIMARY KEY, sub TEXT, first_at BIGINT, last_at BIGINT, sess TEXT, dev TEXT, net TEXT, method TEXT, route TEXT, status INTEGER,
        hits INTEGER, src_enc TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_op_trail_sub ON op_trail(sub, first_at);
"""

# ───────── 當下的線索 ─────────

_HEADERS = (("轉送鏈（X-Forwarded-For）", "X-Forwarded-For", 300), ("Cloudflare 請求編號（CF-Ray）", "CF-Ray", 60), ("Cloudflare 判斷的國家", "CF-IPCountry", 8),
            ("主機商請求編號（Rndr-Id）", "Rndr-Id", 60), ("語言", "Accept-Language", 120), ("瀏覽器版本回報", "Sec-CH-UA", 200),
            ("作業系統回報", "Sec-CH-UA-Platform", 40), ("手機版回報", "Sec-CH-UA-Mobile", 8), ("從哪裡送出（Sec-Fetch-Site）", "Sec-Fetch-Site", 20),
            ("來源網站（Origin）", "Origin", 120))
_ENV_RE = re.compile(r"^[A-Za-z0-9_/+\-.,:;=x ]{1,120}$")


def _clean(v, n: int) -> str:
    return "".join(ch for ch in str(v or "") if ch.isprintable())[:n]


def sess_code(tok: str) -> str:
    """登入 cookie → 代碼。只用來把同一次登入的操作串起來，算不回 cookie。"""
    import login_watch
    return login_watch._h("sess:" + tok) if tok else ""


def sess_of(resp) -> str:
    """剛登入時，請求裡還沒有登入 cookie：從這次回應要設定的 cookie 取。"""
    import members
    for v in resp.headers.getlist("Set-Cookie") if resp is not None else []:
        k, _, rest = v.partition("=")
        if k.strip() == members.COOKIE and rest.partition(";")[0]:
            return sess_code(rest.partition(";")[0])
    return ""


def context() -> Dict:
    """這次請求帶來的線索。要在請求裡呼叫；沒有的項目不寫，不猜。"""
    from flask import request
    from urllib.parse import urlsplit
    import members
    now = time.time()
    out = {"時間（UTC，毫秒）": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(now * 1000) % 1000:03d}Z",
           "請求": f"{request.method} {request.url_rule.rule if request.url_rule else '—'}", "通訊協定": _clean(request.environ.get("SERVER_PROTOCOL"), 12)}
    for name, h, n in _HEADERS:
        v = _clean(request.headers.get(h), n)
        if v:
            out[name] = v
    ref = request.headers.get("Referer") or ""
    if ref:                                  # 只留網站與路徑，參數可能含內容
        u = urlsplit(ref)
        out["從哪一頁送出"] = _clean(f"{u.scheme}://{u.netloc}{u.path}", 160)
    env = request.headers.get("X-TS-Env") or ""
    if _ENV_RE.match(env):
        out["瀏覽器回報的時區與螢幕"] = env
    s = sess_code(request.cookies.get(members.COOKIE) or "")
    if s:
        out["登入代碼"] = s
    return out


# ───────── 站主帳號的使用足跡 ─────────

def _conn():
    from state_store import SecureStore, store as _raw
    store = SecureStore(_raw)      # 12/27：安全寫入一定真的試一次（state_store.must_try）
    if not _last["ready"]:
        with store._conn() as c:
            c.executescript(_DDL)
        _last["ready"] = True
    return store._conn()


def note(resp):
    """after_request：站主帳號用了哪條路由。一定原樣回傳 resp，任何錯誤都不影響回應。"""
    try:
        from flask import request
        import members
        tok = request.cookies.get(members.COOKIE)
        if not tok or not request.path.startswith(("/api/", "/auth/", "/op/")):
            return resp
        m = members.current_member()
        if not m or not members.is_owner(m):
            return resp
        import op_confirm
        s, now = op_confirm._source(), time.time()
        if resp.status_code < 400 and not request.path.startswith("/auth/"):
            import login_watch
            login_watch.on_owner_use(s, sess_code(tok), str(m["sub"]))
        key = (str(m["sub"]), sess_code(tok), s["dev"], s["net"], s["ip"], s["ua"], request.method,
               (request.url_rule.rule if request.url_rule else "（沒有這個網址）")[:80], int(resp.status_code), int(now // BUCKET))
        with _lock:
            row = _buf.get(key)
            if row:
                row[1], row[2] = now, row[2] + 1
            elif len(_buf) < MEM_MAX:
                _buf[key] = [now, now, 1]
            else:                            # 資料庫一直寫不進去才會滿：不丟舊的，並記下漏了幾次，報告會寫出來
                _last["lost"] = _last.get("lost", 0) + 1
                if _last["lost"] == 1:
                    logger.error("op_trace：使用足跡暫存已滿，新的紀錄暫時記不下來")
            due = now - _last["flush"] >= (FLUSH_GAP if request.method in ("GET", "HEAD") else 2)   # 改動類的操作幾乎馬上寫
            if due:
                _last["flush"] = now
        if due:
            op_confirm._bg(flush)
    except Exception as e:
        logger.debug(f"op_trace note: {type(e).__name__}")
    return resp


def flush() -> int:
    """把記憶體裡的足跡寫進資料庫；寫不進去就放回去下次再寫。"""
    with _wlock:                             # 一次只有一個在寫；後來的等前一個寫完，讀的人才不會漏掉寫到一半的那批
        return _flush()


def _flush() -> int:
    import op_confirm
    with _lock:
        rows = dict(_buf)
        _buf.clear()
    if not rows:
        return 0
    try:
        out = []
        for k, (a, b, n) in rows.items():
            rid = op_confirm.secrets.token_urlsafe(12)
            out.append((rid, k[0], int(a), int(b), k[1], k[2], k[3], k[6], k[7], k[8], n, op_confirm._enc({"ip": k[4], "ua": k[5]}, rid)))
        with _conn() as c:
            for v in out:
                c.execute("INSERT INTO op_trail (id, sub, first_at, last_at, sess, dev, net, method, route, status, hits, src_enc) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", v)
        return len(out)
    except Exception:
        with _lock:
            for k, v in rows.items():
                w = _buf.get(k)
                _buf[k] = [v[0], w[1], w[2] + v[2]] if w else v
        raise


@atexit.register
def _at_exit() -> None:
    """重新部署或重啟時，把還沒寫的足跡寫進去。"""
    try:
        if _buf:
            flush()
    except Exception as e:
        logger.warning(f"op_trace exit: {type(e).__name__}")


def purge(before: float) -> None:
    with _conn() as c:
        c.execute("DELETE FROM op_trail WHERE last_at < ?", (int(before),))


def trail(sub: str, since: float, sess: str = "", dev: str = "") -> List[Dict]:
    """這個帳號的使用足跡，照時間排。超過上限時先留被回報的那次登入（sess／dev），再留最近的。"""
    import op_confirm
    flush()
    with _conn() as c:
        rows = [dict(x) for x in c.execute("SELECT * FROM op_trail WHERE sub=? AND last_at >= ? ORDER BY CASE WHEN (sess <> '' AND sess=?) OR (dev <> '' AND dev=?) THEN 0 ELSE 1 END, "
                                            "first_at DESC LIMIT ?", (sub, int(since), sess, dev, TRAIL_MAX)).fetchall()]
    rows.sort(key=lambda x: -int(x["first_at"]))
    return [{"開始": op_confirm._tpe(x["first_at"]), "最後": op_confirm._tpe(x["last_at"]), "次數": x["hits"], "動作": "寫入" if x["method"] not in ("GET", "HEAD") else "讀取",
             "功能": page_name(x["route"]), "路由": x["route"], "方法": x["method"], "回應": x["status"], "登入代碼": x["sess"], "裝置代碼": x["dev"], "網段代碼": x["net"],
             **op_confirm._dec(x["src_enc"], x["id"])} for x in reversed(rows)]


def trail_size(sub: str, since: float) -> Dict:
    """足跡完不完整，和足跡一起存進證據。"""
    with _conn() as c:
        n = int(dict(c.execute("SELECT COUNT(*) AS n FROM op_trail WHERE sub=? AND last_at >= ?", (sub, int(since))).fetchone())["n"])
    return {"資料庫裡的筆數": n, "這份收錄": min(n, TRAIL_MAX), "沒有收錄（較舊、不是這次登入）": max(0, n - TRAIL_MAX), "暫存滿了沒記到的次數（這次啟動以來）": _last.get("lost", 0)}


_PAGES = (("/api/admin", "系統工具"), ("/api/stepup", "兩步驟驗證"), ("/api/me", "帳號與自選股"), ("/api/members", "會員管理"), ("/api/watch", "自選股"), ("/api/positions", "持倉"),
          ("/api/risk", "風控"), ("/api/instrument", "個股研究"), ("/api/stock", "個股研究"), ("/api/report", "報告"), ("/api/backtest", "回測"), ("/api/learning", "策略學習"),
          ("/api/market", "市場"), ("/api/index", "大盤指數"), ("/api/state", "總覽"), ("/api/calendar", "財經日曆"), ("/api/scan", "掃描"), ("/auth/", "登入與登出"), ("/op/", "本人確認"))


def page_name(route: str) -> str:
    return next((n for p, n in _PAGES if str(route).startswith(p)), "其他")


# ───────── 公開登記資料 ─────────

# 亞太地區會再轉到各國登記機構（台灣 twnic、韓國 krnic…），都是 APNIC 的子網域；巴西由 LACNIC 轉到 registro.br
_HOSTS = frozenset({"rdap.arin.net", "rdap.db.ripe.net", "rdap.apnic.net", "rdap.lacnic.net", "rdap.afrinic.net", "rdap.registro.br", "twnic.rdap.apnic.net",
                    "krnic.rdap.apnic.net", "jpnic.rdap.apnic.net", "idnic.rdap.apnic.net", "stat.ripe.net", "check.torproject.org"})
_RIR = _HOSTS - {"stat.ripe.net", "check.torproject.org"}


def _get(url: str, raw: Optional[Dict], hosts=_RIR, timeout: int = 8, text: bool = False):
    """只連名單內的公開服務，轉址也一樣。回傳 (資料, 說明)；原文與雜湊值放進 raw。"""
    import requests
    from urllib.parse import urljoin, urlparse
    end = getattr(_tl, "end", None)
    try:
        for _ in range(4):
            if end is not None:              # 整份追查的總時間上限：每一次連線前都看，不讓單一來源拖住寄送
                left = end - time.time()
                if left < 1:
                    return None, "超過總時間上限，沒有查", url
                timeout = min(timeout, left)
            u = urlparse(url)
            if u.scheme != "https" or u.hostname not in hosts:
                return None, "轉到名單外的網站，沒有跟過去", url
            r = requests.get(url, timeout=timeout, allow_redirects=False, headers={} if text else {"Accept": "application/rdap+json, application/json"})
            if r.status_code not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, r.headers.get("Location", ""))
        if r.status_code != 200:
            return None, f"對方回應 {r.status_code}，沒有查到", url
        d = r.text if text else r.json()
        if raw is not None and not text:
            raw[url] = {"取得時間（UTC）": f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
                        "SHA-256": hashlib.sha256(json.dumps(d, ensure_ascii=False, sort_keys=True).encode()).hexdigest(), "內容": d}
        return d, "查到", url
    except Exception as e:
        return None, f"查詢失敗（{type(e).__name__}）", url


def _people(es, depth: int = 0):
    """登記資料裡的聯絡單位：(角色, 欄位, 值)。"""
    for e in es if isinstance(es, list) and depth < 4 else []:
        if not isinstance(e, dict):
            continue
        roles, card = e.get("roles") or [], e.get("vcardArray")
        for it in card[1] if isinstance(card, list) and len(card) > 1 and isinstance(card[1], list) else []:
            if not (isinstance(it, list) and len(it) > 3):
                continue
            v = (it[1] or {}).get("label") if it[0] == "adr" and isinstance(it[1], dict) else it[3]
            if isinstance(v, str) and v.strip():
                kind = "fax" if it[0] == "tel" and "fax" in str(it[1]) else it[0]
                yield from ((role, kind, " ".join(v.split())[:160]) for role in roles)
        yield from _people(e.get("entities"), depth + 1)


def rdap(ip: str, raw: Optional[Dict] = None) -> Dict:
    """IP 的公開登記資料。只連各區與各國的官方登記機構；只送出 IP。"""
    try:
        a = ipaddress.ip_address(str(ip).strip())
    except ValueError:
        return {"結果": "沒有可查的 IP"}
    if not a.is_global:
        return {"結果": "內部或保留位址，沒有公開登記資料"}
    d, why, url = _get(f"https://rdap.arin.net/registry/ip/{a}", raw)
    if not isinstance(d, dict):
        return {"結果": why}
    p = list(_people(d.get("entities")))

    def pick(kind, *roles):
        return sorted({v for r, k, v in p if k == kind and r in roles})
    desc = [" ".join(str(x) for x in m["description"])[:300] for m in d.get("remarks") or [] if isinstance(m, dict) and isinstance(m.get("description"), list)]
    when = {e.get("eventAction"): str(e.get("eventDate") or "")[:10] for e in d.get("events") or [] if isinstance(e, dict)}
    return {"結果": "查到", "網段": f"{d.get('startAddress', '—')} - {d.get('endAddress', '—')}", "網路名稱": str(d.get("name") or "—")[:120],
            "國家或地區": str(d.get("country") or "—")[:20], "登記單位": pick("fn", "registrant") or desc[:1] or ["—"], "登記說明": desc or ["—"],
            "濫用回報信箱": pick("email", "abuse") or ["—"], "聯絡電話": pick("tel", "abuse", "administrative", "technical") or ["—"],
            "登記編號": str(d.get("handle") or "—")[:80], "分配類型": str(d.get("type") or "—")[:60], "登記日期": when.get("registration") or "—",
            "最後更新": when.get("last changed") or "—", "資料來源": url}


def _network(ip: str, raw: Dict) -> Dict:
    """這個 IP 目前由哪個網路（ASN）對外公告，和業者在登記機構登記的名稱。"""
    d, why, _ = _get(f"https://stat.ripe.net/data/network-info/data.json?resource={ip}", raw, _HOSTS)
    v = (d or {}).get("data") or {} if isinstance(d, dict) else {}
    out = {"結果": why, "公告網段": v.get("prefix") or "—", "網路編號（ASN）": [], "資料來源": "RIPE NCC（stat.ripe.net）"}
    for n in [x for x in v.get("asns") or [] if str(x).isdigit()][:3]:
        a, _, _ = _get(f"https://rdap.arin.net/registry/autnum/{n}", raw)
        a = a if isinstance(a, dict) else {}
        desc = [" ".join(str(x) for x in m["description"])[:160] for m in a.get("remarks") or [] if isinstance(m, dict) and isinstance(m.get("description"), list)]
        out["網路編號（ASN）"].append(f"AS{n} {a.get('name') or ''}{'（' + desc[0] + '）' if desc else ''}".strip())
    return out


def _hostname(ip: str, raw: Dict) -> Dict:
    """反查主機名稱：常看得出是家用寬頻、行動網路或雲端主機。由 RIPE NCC 代查，我們不直接碰對方的網路。"""
    d, why, _ = _get(f"https://stat.ripe.net/data/reverse-dns-ip/data.json?resource={ip}", raw, _HOSTS, 12)
    r = ((d or {}).get("data") or {}).get("result") if isinstance(d, dict) else None
    return {"結果": why if d is None else "查到" if r else "業者沒有設定主機名稱", "主機名稱": [str(x)[:200] for x in r or []][:5] or ["—"]}


def _tor(ips: List[str]) -> Dict[str, str]:
    """整份下載 Tor 公布的出口名單在這裡比對，不把 IP 送出去。"""
    t, why, _ = _get("https://check.torproject.org/torbulkexitlist", None, _HOSTS, 12, text=True)
    if not t:
        return {ip: why if t is None else "名單是空的，沒辦法判斷" for ip in ips}
    have = {x.strip() for x in t.splitlines()}
    return {ip: "是，目前的 Tor 出口（真正的來源被藏起來）" if ip in have
            else "不在目前的 Tor 出口名單" if ":" not in ip else "IPv6 不在名單涵蓋範圍，沒辦法判斷" for ip in ips}


def lookup(ips: List[str], raw: Dict, wait: float = 3) -> Dict[str, Dict]:
    """每個 IP 的公開資料。有總時間上限；沒查到的照實寫。"""
    _tl.end = time.time() + LOOKUP_BUDGET
    try:
        return _lookup(ips, raw, wait)
    finally:
        _tl.end = None


def _lookup(ips: List[str], raw: Dict, wait: float) -> Dict[str, Dict]:
    import op_confirm
    end, out = time.time() + LOOKUP_BUDGET, {}
    good = []
    for ip in ips:
        try:
            if ipaddress.ip_address(ip).is_global:
                good.append(ip)
        except ValueError:
            pass
    tor = _tor(good) if good else {}
    for i, ip in enumerate(ips):
        if i >= LOOKUP_MAX_IPS or time.time() > end:
            out[ip] = {"公開登記資料": {"結果": f"超過 {LOOKUP_MAX_IPS} 個 IP 或時間上限，沒有查"}}
            continue
        reg = op_confirm.rdap(ip, raw)
        if reg["結果"].startswith("查詢失敗"):
            time.sleep(wait)
            reg = op_confirm.rdap(ip, raw)
        out[ip] = {"公開登記資料": reg}
        if ip in good:
            if reg.get("濫用回報信箱", ["—"]) == ["—"]:      # 台灣的登記資料常沒有回報信箱：改問 RIPE NCC 彙整的那一份
                d, _, _ = _get(f"https://stat.ripe.net/data/abuse-contact-finder/data.json?resource={ip}", raw, _HOSTS)
                box = ((d or {}).get("data") or {}).get("abuse_contacts") if isinstance(d, dict) else None
                if box:
                    reg["濫用回報信箱"] = [str(x)[:120] for x in box][:3]
            out[ip].update({"所屬網路": _network(ip, raw), "主機名稱": _hostname(ip, raw), "Tor 出口": tor.get(ip, "—")})
    return out
