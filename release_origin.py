"""2026-12-31 升級來源核對（站主專用）：線上這一版是不是照規定的流程上來的。

拿 Render 給的版本編號去問 GitHub 的公開資料，三件事都成立才算通過：
1. 這一版是從合併到 main 的 PR 來的，不是有人直接改 main；
2. 那個 PR 最後一次推送的檢查全部通過，而且必要的幾項都有跑；
3. 上線的檔案內容和檢查過的完全相同（比對整份內容的雜湊）。

只讀公開資料。免登入的查詢額度由同一個對外網址的人共用，常被用完；站主可以放一組沒有任何權限的 GitHub 權杖
（GITHUB_READ_TOKEN，選填），改用自己的額度。查不到就寫「無法確認」，不當成通過，也不當成有問題。
只核對與通知，不會自己退版；沒通過時全自動不送單（control_room.release_block）。
"""
import logging
import os
import re
import time
from typing import Callable, Dict, Optional

logger = logging.getLogger(__name__)
API = "https://api.github.com/repos/"
PREFIX = "ver_src:"
GUARD = "repo_guard"
NEED = ("pytest", "browser", "pip-audit", "gitleaks")
GOOD = {"success", "neutral", "skipped"}
TRIES = 8                    # 查不到時每 20 分鐘再試一次，試滿就停，下一版再重新開始
GIVE_UP = 7 * 86400          # 一直被限流：最多問 7 天
KEEP_DAYS = 180


class Unsure(Exception):
    """這次查不到或還不能下結論。"""


class Busy(Unsure):
    """GitHub 限制查詢次數（沒有登入的額度由同一個對外網址的人共用）。wait＝幾秒後再問。"""

    def __init__(self, wait: float):
        super().__init__("GitHub 限制查詢次數，稍後再問")
        self.wait = wait


def _wait(h, now: float) -> float:
    """GitHub 回的等待時間，限制在 10 分鐘到 2 小時之間；沒寫就等 1 小時。"""
    for k, base in (("Retry-After", 0.0), ("X-RateLimit-Reset", now)):
        try:
            return min(7200.0, max(600.0, float(h.get(k)) - base))
        except (TypeError, ValueError):
            continue
    return 3600.0


def _get(path: str):
    import requests
    h, key = {"Accept": "application/vnd.github+json", "User-Agent": "release-check"}, (os.environ.get("GITHUB_READ_TOKEN") or "").strip()
    if key:
        h["Authorization"] = "Bearer " + key
    try:
        r = requests.get(API + path, headers=h, timeout=(5, 12), allow_redirects=False)
    except (requests.RequestException, UnicodeError) as e:
        raise Unsure("連不上 GitHub") from e
    if key and r.status_code == 401:
        raise Unsure("GitHub 權杖無效或過期")
    if r.status_code == 429 or (r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0"):
        raise Busy(_wait(r.headers, time.time()))
    if r.status_code != 200:
        raise Unsure(f"GitHub 回 {r.status_code}")
    try:
        return r.json()
    except ValueError as e:
        raise Unsure("GitHub 回的內容無法解讀") from e


def check(sha: str, repo: str, get: Optional[Callable] = None) -> Dict:
    """回 {s, d, pr}：ok 通過、fail 沒通過、none 找不到 PR 或必要的檢查（下次還是這樣才算沒通過）、unk 無法確認。"""
    get = get or _get
    if not re.fullmatch(r"[0-9a-f]{40}", sha or "") or not re.fullmatch(r"[\w.-]+/[\w.-]+", repo or ""):
        return {"s": "unk", "d": "沒有版本編號", "pr": 0}
    try:
        pr = next((p for p in get(f"{repo}/commits/{sha}/pulls") if p.get("merged_at") and p["base"]["ref"] == "main" and p.get("merge_commit_sha") == sha), None)
        if not pr:
            return {"s": "none", "d": "找不到對應的合併紀錄，可能是直接改 main", "pr": 0}
        n, head = int(pr["number"]), pr["head"]["sha"]
        runs = get(f"{repo}/commits/{head}/check-runs?per_page=100")
        rows = [c for c in runs["check_runs"] if (c.get("app") or {}).get("slug") == "github-actions"]
        if int(runs["total_count"]) > len(runs["check_runs"]):
            raise Unsure("檢查項目太多，沒有全部讀到")
        bad = sorted({c["name"] for c in rows if c["status"] == "completed" and c["conclusion"] not in GOOD})
        if bad:
            return {"s": "fail", "d": "合併時有檢查沒通過：" + "、".join(bad)[:120], "pr": n}
        if any(c["status"] != "completed" for c in rows):
            raise Unsure("檢查還沒跑完")
        miss = [k for k in NEED if not any(c["name"] == k and c["conclusion"] == "success" for c in rows)]
        if miss:
            return {"s": "none", "d": "少了必要的檢查：" + "、".join(miss), "pr": n}
        a, b = (get(f"{repo}/commits/{x}")["commit"]["tree"]["sha"] for x in (sha, head))
        if a != b:
            return {"s": "fail", "d": "上線的內容和檢查過的不同", "pr": n}
        return {"s": "ok", "d": "經過 PR 合併，檢查全過，內容相同", "pr": n}
    except Busy as e:
        return {"s": "unk", "d": str(e), "pr": 0, "wait": e.wait}
    except Unsure as e:
        return {"s": "unk", "d": str(e), "pr": 0}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {"s": "unk", "d": "GitHub 回的欄位和預期不同", "pr": 0}


def guard(repo: str, get: Optional[Callable] = None) -> Dict:
    """程式庫的兩項保護（用公開資料查，不需要權限）：main 有沒有保護、是不是私有。None＝查不到。"""
    get = get or _get
    try:
        r = get(repo)
        return {"private": bool(r["private"]), "main": bool(get(f"{repo}/branches/main")["protected"])}
    except Busy:
        raise
    except Exception:
        return {"private": None, "main": None}


def guard_run(get: Optional[Callable] = None, now: Optional[float] = None) -> Optional[Dict]:
    """一天查一次並存檔；查不到就保留上一次的結果與日期。"""
    from state_store import store
    repo, now = (os.environ.get("RENDER_GIT_REPO_SLUG") or "").strip(), now or time.time()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        return None
    st, old = store.read_meta(GUARD)
    if st == "error" or isinstance(old, dict) and now < float(old.get("next") or 0):
        return None
    old = old if isinstance(old, dict) else {}
    try:
        g = guard(repo, get)
    except Busy as e:
        store.set_meta(GUARD, {**old, "next": now + e.wait})
        return None
    res = {**g, "at": now, "next": now + 86400} if g["main"] is not None else {**old, "next": now + 7200}
    store.set_meta(GUARD, res)
    return res


def run(get: Optional[Callable] = None, now: Optional[float] = None) -> Optional[Dict]:
    """核對目前這一版並存檔；已經有結論就不再問。回傳這次的結果，不用做時回 None。"""
    from state_store import store
    sha = (os.environ.get("RENDER_GIT_COMMIT") or "").strip()
    if not sha:
        return None
    key = PREFIX + sha[:12]
    st, old = store.read_meta(key)
    if st == "error":
        return None
    old = old if isinstance(old, dict) else {}
    tries, now = int(old.get("tries") or 0), now or time.time()
    first = float(old.get("first") or now)
    if old.get("s") in ("ok", "fail") or tries >= TRIES or now < float(old.get("after") or 0) or now - first > GIVE_UP:
        return None
    r = check(sha, (os.environ.get("RENDER_GIT_REPO_SLUG") or "").strip(), get)
    wait = r.pop("wait", 0)
    if wait and old.get("s") == "none":              # 上次找不到、這次被限流：保留上次的，不讓「連續兩次」重算
        r = {k: old[k] for k in ("s", "d", "pr")}
    if r["s"] == "none":                 # GitHub 可能還沒建好紀錄：連續兩次都找不到才算
        r["s"] = "none" if wait or old.get("s") != "none" else "fail"
    res = {**r, "at": now, "first": first, "tries": tries + (0 if wait else 1), "after": now + wait}
    store.set_meta(key, res)
    if not old:
        store.prune_meta_prefix(PREFIX, KEEP_DAYS)
    return res


def message(r: Dict) -> str:
    return ("🚨 線上這一版沒有通過來源核對\n• " + r["d"] + (f"（PR {r['pr']}）" if r["pr"] else "")
            + "\n不是你自己改的話：到 Render 的 Deploys 按 Rollback 退回上一版，並更換 GitHub 密碼、登出所有裝置。\n這一版不會自動送單。")
