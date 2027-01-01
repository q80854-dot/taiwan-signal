"""2026-12-27 每日弱點比對（站主專用）：拿「正式環境真正裝著的版本」去比對公開的弱點資料。

- 清單：伺服器上實際安裝的 Python 套件、GitHub Actions、瀏覽器端程式庫、測試用套件。
- 比對：OSV.dev（公開、免金鑰）。只送套件名稱與版本，不送網站名稱或其他資料。
- 有查到弱點時，再對照 CISA「已被實際利用」清單，決定急不急。
- 查不到就照實寫「今天沒查到」並保留上次成功的日期；不可當成沒有弱點。
- 只比對與提醒，不會自己改版本。更新由 Dependabot 開 PR，站主同意才上線。
"""
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
TPE = timezone(timedelta(hours=8))
ROOT = os.path.dirname(os.path.abspath(__file__))
OSV = "https://api.osv.dev/v1/"
KEV = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
TIMEOUT = 15
DETAIL_MAX = 60
META = "vuln_watch:last"
SCOPES = {"prod": "正式環境", "web": "網頁程式庫", "ci": "測試與建置"}
SEV_ZH = {"CRITICAL": "嚴重", "HIGH": "高", "MODERATE": "中", "LOW": "低", "": "未評級"}
_DDL = """CREATE TABLE IF NOT EXISTS vuln_item (
    id TEXT, pkg TEXT, ver TEXT, first_seen BIGINT, sev TEXT, kev INTEGER, scope TEXT, imported INTEGER,
    fixed_in TEXT, summary TEXT, closed_at BIGINT DEFAULT 0, PRIMARY KEY (id, pkg, ver)
);"""
_ready = {"ok": False}
_LOCK = threading.Lock()


def _store():
    from state_store import store
    return store


def _conn():
    if not _ready["ok"]:
        with _store()._conn() as c:
            c.executescript(_DDL)
        _ready["ok"] = True
    return _store()._conn()


# ───────── 清單 ─────────

def _read(*p) -> str:
    try:
        with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def _installed() -> Tuple[List[Dict], bool]:
    """回傳（套件, 有沒有讀完整）。"""
    import importlib.metadata as im
    used, whole = set(), True
    for top, dists in im.packages_distributions().items():
        if top in sys.modules:
            used |= {d.lower() for d in dists}
    out = {}
    for d in im.distributions():
        n = (d.metadata["Name"] or "").strip()
        if not n or not d.version:
            whole = False
        else:
            out[n.lower()] = {"eco": "PyPI", "pkg": n, "ver": d.version, "scope": "prod", "imported": int(n.lower() in used)}
    return list(out.values()), whole and bool(out)


def inventory() -> Tuple[List[Dict], List[str], List[str]]:
    """回傳（可比對的項目, 看不出版本而無法比對的項目, 清單沒有讀完整的範圍）。"""
    out, whole = _installed()
    skip, part = [], set() if whole else {"prod"}
    wf = os.path.join(ROOT, ".github", "workflows")
    files = sorted(f for f in os.listdir(wf) if f.endswith((".yml", ".yaml"))) if os.path.isdir(wf) else []
    if not files:
        part.add("ci")
    for f in files:
        text = _read(".github", "workflows", f)
        if not text:
            part.add("ci")
        for name, ref, note in re.findall(r"uses:\s*([\w.-]+/[\w.-]+)[\w./-]*@(\S+)[ \t]*(?:#[ \t]*(\S+))?", text):
            v = next((m.group(1) for x in (note, ref) for m in [re.fullmatch(r"v?(\d+\.\d+(?:\.\d+)?)", x or "")] if m), "")
            if v:
                out.append({"eco": "GitHub Actions", "pkg": name, "ver": v, "scope": "ci", "imported": 0})
            else:
                skip.append(name)
    try:
        pk = json.loads(_read("package-lock.json")).get("packages")
        if not pk:
            part.add("ci")
        for path, v in (pk or {}).items():
            if path and v.get("version"):
                out.append({"eco": "npm", "pkg": path.split("node_modules/")[-1], "ver": v["version"], "scope": "ci", "imported": 0})
    except (ValueError, AttributeError):
        part.add("ci")
    # 網頁程式庫：看安全標頭允許哪個外部套件。12/28 起網頁不再載入外部套件，標頭裡沒有就是沒有在用
    csp = _read("app.py")
    m = re.search(r"cdnjs\.cloudflare\.com/ajax/libs/Chart\.js/([\d.]+)/", csp)
    if m:
        out.append({"eco": "npm", "pkg": "chart.js", "ver": m.group(1), "scope": "web", "imported": 1})
    elif "script-src" not in csp:
        part.add("web")
    seen, uniq = set(), []
    for x in out:
        k = (x["eco"], x["pkg"].lower(), x["ver"])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    return uniq, sorted(set(skip)), sorted(part)


def digest(items: List[Dict]) -> str:
    return hashlib.sha256(json.dumps(sorted((x["eco"], x["pkg"].lower(), x["ver"]) for x in items)).encode()).hexdigest()[:16]


# ───────── 查詢 ─────────

def _http(method: str, url: str, body=None):
    import requests
    r = requests.request(method, url, json=body, timeout=TIMEOUT, headers={"User-Agent": "dependency-check/1.0"})
    r.raise_for_status()
    return r


def _query(items: List[Dict]) -> List[List[str]]:
    """每個項目對應的弱點編號。回應筆數對不上或翻頁沒完就丟例外（半套結果不算查到）。"""
    ids: List[List[str]] = [[] for _ in items]
    todo = [(i, "") for i in range(len(items))]
    for _ in range(10):
        if not todo:
            return ids
        batch, todo = todo[:500], todo[500:]
        q = []
        for i, tok in batch:
            x = items[i]
            q.append({"package": {"ecosystem": x["eco"], "name": x["pkg"]}, "version": x["ver"], **({"page_token": tok} if tok else {})})
        res = _http("POST", OSV + "querybatch", {"queries": q}).json().get("results")
        if not isinstance(res, list) or len(res) != len(batch):
            raise ValueError("回應筆數不對")
        for (i, _t), r in zip(batch, res):
            r = r or {}
            ids[i] += [v["id"] for v in r.get("vulns") or [] if v.get("id")]
            if r.get("next_page_token"):
                todo.append((i, r["next_page_token"]))
    if todo:
        raise ValueError("回應頁數過多")
    return ids


def _vkey(v: str) -> Tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def _detail(vid: str, x: Dict) -> Dict:
    d = _http("GET", OSV + "vulns/" + re.sub(r"[^A-Za-z0-9._:-]", "", vid)).json()
    fixed = sorted({e["fixed"] for a in d.get("affected") or [] if (a.get("package") or {}).get("name", "").lower() == x["pkg"].lower()
                    for r in a.get("ranges") or [] if r.get("type") != "GIT" for e in r.get("events") or [] if e.get("fixed")}, key=_vkey)
    sev = str((d.get("database_specific") or {}).get("severity") or "").upper()
    return {"id": vid, "names": {vid, *(d.get("aliases") or [])}, "sev": "MODERATE" if sev == "MEDIUM" else sev if sev in SEV_ZH else "",
            "fixed_in": next((v for v in fixed if _vkey(v) > _vkey(x["ver"])), ""), "summary": str(d.get("summary") or "")[:160],
            "withdrawn": bool(d.get("withdrawn"))}


def _merge(ds: List[Dict]) -> List[Dict]:
    """同一個弱點在不同資料庫有不同編號：合併成一筆，優先留有評級的 GHSA。"""
    out: List[Dict] = []
    for d in sorted(ds, key=lambda d: (not d["id"].startswith("GHSA-"), d["id"])):
        if d["withdrawn"]:
            continue
        same = next((o for o in out if o["names"] & d["names"]), None)
        if same:
            same["names"] |= d["names"]
            same["sev"] = same["sev"] or d["sev"]
            same["fixed_in"] = same["fixed_in"] or d["fixed_in"]
        else:
            out.append(d)
    return out


def _kev(cves: set) -> Optional[set]:
    """哪些編號在「已被實際利用」清單。讀不到回 None（之後標「利用情況未確認」）。"""
    if not cves:
        return set()
    try:
        raw = _http("GET", KEV).content
        if b'"vulnerabilities"' not in raw:
            return None
        return {c for c in cves if re.search(rb'"cveID"\s*:\s*"' + re.escape(c.encode()) + rb'"', raw)}
    except Exception as e:
        logger.warning(f"vuln_watch 已被利用清單：{type(e).__name__}")
        return None


# ───────── 判斷與保存 ─────────

KEV_ZH = {1: "已有人實際利用", 2: "利用情況未確認"}          # 0＝查過，不在清單上


def due_days(r: Dict) -> int:
    """幾天內要處理完。未評級當成高；利用情況未確認時照一般期限，不可因為清單讀不到就變成逾期。"""
    if r["scope"] == "ci":
        return 30
    if r["kev"] == 1:
        return 1
    return 7 if r["imported"] and r["sev"] in ("CRITICAL", "HIGH", "") else 30


def run(now: Optional[float] = None) -> Dict:
    """查一輪。失敗回 {ok: False}，保留上次成功的結果與日期。"""
    now = int(now or time.time())
    with _LOCK:
        st = _store()
        prev = st.get_meta(META, None)
        prev = prev if isinstance(prev, dict) else {}
        try:
            items, skip, part = inventory()
            found, left = [], DETAIL_MAX
            for x, ids in zip(items, _query(items)):
                ds = []
                for i in dict.fromkeys(ids):          # 一次最多查這麼多筆說明；超過的照樣列出編號，只是沒有評級
                    left -= 1
                    ds.append(_detail(i, x) if left >= 0 else
                              {"id": i, "names": {i}, "sev": "", "fixed_in": "", "summary": "", "withdrawn": False})
                found += [dict(d, x=x) for d in _merge(ds)]
            cves = {n for d in found for n in d["names"] if n.startswith("CVE-")}
            hit = _kev(cves)
            with _conn() as c:
                keep = set()
                for d in found:
                    x = d["x"]
                    keep.add((d["id"], x["pkg"], x["ver"]))
                    k = 2 if hit is None else int(bool(d["names"] & hit))
                    c.execute("INSERT INTO vuln_item (id, pkg, ver, first_seen, sev, kev, scope, imported, fixed_in, summary, closed_at) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT (id, pkg, ver) DO UPDATE SET sev=EXCLUDED.sev, "
                              "kev=CASE WHEN EXCLUDED.kev = 2 AND vuln_item.kev = 1 THEN 1 ELSE EXCLUDED.kev END, scope=EXCLUDED.scope, imported=EXCLUDED.imported, fixed_in=EXCLUDED.fixed_in, closed_at=0",
                              (d["id"], x["pkg"], x["ver"], now, d["sev"], k, x["scope"], x["imported"], d["fixed_in"], d["summary"]))
                # 清單沒讀完整的範圍、這次看不出版本的項目：不能證明已經修好，先不結案
                for r in c.execute("SELECT id, pkg, ver, scope FROM vuln_item WHERE closed_at = 0").fetchall():
                    if (r["id"], r["pkg"], r["ver"]) not in keep and r["scope"] not in part and r["pkg"] not in skip:
                        c.execute("UPDATE vuln_item SET closed_at = ? WHERE id = ? AND pkg = ? AND ver = ?", (now, r["id"], r["pkg"], r["ver"]))
            res = {"ok": True, "at": now, "ok_at": now, "n": len(items), "skip": skip, "part": [SCOPES[p] for p in part], "digest": digest(items), "miss": 0,
                   "kev_ok": hit is not None}
        except Exception as e:
            logger.warning(f"vuln_watch：今天沒查到（{type(e).__name__}）")
            res = {**{k: prev.get(k) for k in ("ok_at", "n", "skip", "part", "digest", "kev_ok")}, "ok": False, "at": now, "miss": int(prev.get("miss") or 0) + 1}
        st.set_meta(META, res)
        return res


def changed() -> bool:
    """這一版裝的東西和上次成功比對時不同（上線後要重查一次）。"""
    v = _store().get_meta(META, None)
    return not isinstance(v, dict) or v.get("digest") != digest(inventory()[0])


def open_items(now: Optional[float] = None) -> List[Dict]:
    now = now or time.time()
    with _conn() as c:
        rows = [dict(r) for r in c.execute("SELECT id, pkg, ver, first_seen, sev, kev, scope, imported, fixed_in, summary "
                                           "FROM vuln_item WHERE closed_at = 0").fetchall()]
    for r in rows:
        r["due"] = r["first_seen"] + due_days(r) * 86400
        r["late"] = now > r["due"]
        r["sev_zh"], r["scope_zh"] = SEV_ZH.get(r["sev"], "未評級"), SCOPES.get(r["scope"], "—")
    return sorted(rows, key=lambda r: (r["due"], r["pkg"]))


def closed_between(a: float, b: float) -> int:
    with _conn() as c:
        return int(c.execute("SELECT COUNT(*) AS n FROM vuln_item WHERE closed_at > 0 AND closed_at >= ? AND closed_at < ?", (int(a), int(b))).fetchone()["n"])


def summary(now: Optional[float] = None) -> Dict:
    now = now or time.time()
    v = _store().get_meta(META, None)
    v = v if isinstance(v, dict) else {}
    day = lambda t: datetime.fromtimestamp(t, TPE).strftime("%Y-%m-%d")
    return {"today": bool(v.get("at")) and day(float(v["at"])) == day(now), "ok": bool(v.get("ok")) and now - float(v.get("at") or 0) < 2 * 86400, "ok_at": v.get("ok_at"), "at": v.get("at"),
            "n": v.get("n"), "skip": v.get("skip") or [], "part": (v.get("part") or []) + (["已被利用清單"] if v.get("kev_ok") is False else []), "miss": int(v.get("miss") or 0), "items": open_items(now) if v.get("ok_at") else []}


def control() -> Dict:
    """資安面板「必要控制」的一列。"""
    c = {"key": "ci_scan", "name": "套件弱點每日比對"}
    try:
        s = summary()
    except Exception:
        return dict(c, status="unverified", how="無法讀取比對結果")
    if not s["ok"]:
        d = datetime.fromtimestamp(s["ok_at"], TPE).strftime("%Y-%m-%d") if s["ok_at"] else ""
        return dict(c, status="unverified", how=f"今天沒查到，上次成功是 {d}" if d else "還沒有比對過，每天清晨會自動跑")
    late = [x for x in s["items"] if x["late"]]
    if late:
        return dict(c, status="off", zh="有逾期", how=f"{len(late)} 個弱點超過處理期限，明細在「自我檢查與學習」")
    if s["part"]:
        return dict(c, status="unverified", how="只完成一部分，這些無法讀取：" + "、".join(s["part"]))
    return dict(c, status="on", how=f"比對 {s['n']} 個套件")


def alerts(now: Optional[float] = None) -> List[Tuple[str, str]]:
    """要通知站主的（去重鍵, 說明）：急件一次、逾期一次、連續 3 天沒查到一次。其餘放週報。"""
    s, out = summary(now), []
    for r in s["items"]:
        k = f"{r['id']}:{r['pkg']}:{r['ver']}"
        text = (f"{r['pkg']} {r['ver']}（{r['scope_zh']}，{r['sev_zh']}）{r['id']}" + (f"，{KEV_ZH[r['kev']]}" if r["kev"] in KEV_ZH else "")
                + (f"；升到 {r['fixed_in']} 可修好" if r["fixed_in"] else "；目前沒有修好的版本"))
        if r["late"]:
            out.append((f"vuln_late:{k}", "超過處理期限：" + text))
        elif due_days(r) <= 7:
            out.append((f"vuln:{k}", f"{due_days(r)} 天內處理：" + text))
    if s["miss"] >= 3:
        d = datetime.fromtimestamp(s["ok_at"], TPE).strftime("%Y-%m-%d") if s["ok_at"] else "—"
        out.append((f"vuln_miss:{s['ok_at']}", f"弱點比對連續 {s['miss']} 次沒查到，上次成功是 {d}"))
    return out
