"""自動部署閘門（2026-12-10，站主核准「像 Signal 一樣的自動部署，再加 CI 審核」，risk:infra）。

由 .github/workflows/auto-deploy.yml 定時執行（只跑 main 上的這支程式，不跑 PR 分支的程式）。
每次最多合併 1 個 PR，以下條件**全部**成立才合併（合併到 main＝Render 自動部署）：

1. 站主批准：PR 有 `auto-deploy` 標籤，而且最後一次加上這個標籤的人是 repo 管理員（站主）。
2. CI 審核：PR 最新提交上，必過檢查（pytest、pip-audit）全部成功；其他檢查都已跑完、沒有失敗
   （bandit、gitleaks 目前只產報告、不擋合併，與 security.yml 的設定一致）。
3. 已跟上 main：PR 不能落後 main（落後時測試跑的不是合併後的程式）。落後時只留言提醒、不合併；
   Dependabot 的 PR 會請它自己 rebase。
4. 部署時段（依 CLAUDE.md 第 6 條）：交易日只在 14:20–15:45（台北）開始合併；
   休市日（週末、config.TW_MARKET_HOLIDAYS）任何時間都可以。休市表沒有當年資料時，平日一律當交易日（保守）。
5. 間隔：main 上一次變更至少 10 分鐘前（上一次部署有時間完成、健檢跑過）。
6. 不是草稿、沒有 `hold` 標籤、目標分支是 main。
7. 沒有改到 .github/workflows（GitHub 不允許自動流程的權杖改 workflow；這類 PR 留言請站主手動合併）。

只用 Python 標準函式庫；權杖只從環境變數 GITHUB_TOKEN 讀，不印出。
"""
import ast, datetime as dt, json, os, sys, urllib.error, urllib.request

LABEL = "auto-deploy"
HOLD = "hold"
REQUIRED = ("pytest", "pip-audit")
ADVISORY = ("bandit", "gitleaks")
SELF = ("gate",)
TPE = dt.timezone(dt.timedelta(hours=8))
WINDOW = ((14, 20), (15, 45))
GAP_MIN = 10
MARK = "<!-- auto-deploy -->"


def holidays(path="config.py"):
    """從 config.py 讀 TW_MARKET_HOLIDAYS（用語法樹讀，不 import，不需要裝套件）。"""
    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "TW_MARKET_HOLIDAYS" for t in node.targets):
            return {int(k): set(v) for k, v in ast.literal_eval(node.value).items()}
    return {}


def window(now, hol):
    """回傳 (可以合併?, 說明)。now 為台北時間。"""
    trading = now.weekday() < 5 and now.strftime("%Y-%m-%d") not in hol.get(now.year, set())
    if not trading:
        return True, "休市日，任何時間都可以部署"
    (h1, m1), (h2, m2) = WINDOW
    hm = (now.hour, now.minute)
    if (h1, m1) <= hm <= (h2, m2):
        return True, "交易日部署時段（14:20–15:45 開始）"
    return False, f"交易日 {now:%H:%M} 不在部署時段（14:20–15:45）"


def checks_ok(runs):
    """回傳 (通過?, 說明)。runs 為 check-runs API 的 check_runs 清單。"""
    latest = {}
    for r in runs:  # 同名檢查只看最新一次
        if r["name"] not in latest or r.get("started_at", "") > latest[r["name"]].get("started_at", ""):
            latest[r["name"]] = r
    for name in REQUIRED:
        r = latest.get(name)
        if r is None:
            return False, f"必過檢查 {name} 還沒有結果"
        if r["status"] != "completed":
            return False, f"必過檢查 {name} 還在跑"
        if r["conclusion"] != "success":
            return False, f"必過檢查 {name} 沒有通過（{r['conclusion']}）"
    for name, r in latest.items():
        if name in REQUIRED or name in SELF:
            continue
        if r["status"] != "completed":
            return False, f"檢查 {name} 還在跑"
        if name not in ADVISORY and r["conclusion"] not in ("success", "neutral", "skipped"):
            return False, f"檢查 {name} 沒有通過（{r['conclusion']}）"
    return True, "CI 全綠"


class GH:
    def __init__(self, repo, token):
        self.repo, self.token = repo, token

    def call(self, method, path, body=None):
        url = path if path.startswith("https://") else f"https://api.github.com/repos/{self.repo}{path}"
        req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "taiwan-signal-auto-deploy"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data = r.read()
                return json.loads(data) if data else {}
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"GitHub API {method} {path} → HTTP {e.code}") from None

    def pages(self, path):
        out, page = [], 1
        while True:
            sep = "&" if "?" in path else "?"
            got = self.call("GET", f"{path}{sep}per_page=100&page={page}")
            items = got if isinstance(got, list) else got.get("check_runs", [])
            out += items
            if len(items) < 100:
                return out
            page += 1


def labeled_by_admin(gh, n):
    events = [e for e in gh.pages(f"/issues/{n}/events") if e.get("event") == "labeled" and e.get("label", {}).get("name") == LABEL]
    if not events:
        return False, "找不到加標籤的紀錄"
    who = (events[-1].get("actor") or {}).get("login", "")
    perm = gh.call("GET", f"/collaborators/{who}/permission").get("permission")
    return perm == "admin", f"標籤由 {who}（{perm}）加上"


def commented(gh, n, key):
    return any(MARK + key in (c.get("body") or "") for c in gh.pages(f"/issues/{n}/comments"))


def comment_once(gh, n, key, text):
    if not commented(gh, n, key):
        gh.call("POST", f"/issues/{n}/comments", {"body": f"{MARK}{key}\n{text}"})


def run(gh, now, hol, dry=False):
    ok, why = window(now, hol)
    print(f"[{now:%Y-%m-%d %H:%M} 台北] 部署時段：{why}")
    if not ok:
        return "outside_window"
    last = gh.call("GET", "/commits/main")
    when = dt.datetime.fromisoformat(last["commit"]["committer"]["date"].replace("Z", "+00:00"))
    if now - when.astimezone(TPE) < dt.timedelta(minutes=GAP_MIN):
        print(f"main 在 {GAP_MIN} 分鐘內剛變更過，等上一次部署完成")
        return "cooldown"
    prs = [p for p in gh.pages("/pulls?state=open&base=main&sort=created&direction=asc")
           if any(l["name"] == LABEL for l in p["labels"])]
    if not prs:
        print("沒有標記 auto-deploy 的 PR")
        return "none"
    for p in prs:
        n, head = p["number"], p["head"]["sha"]
        tag = f"#{n}"
        if p.get("draft"):
            print(f"{tag} 是草稿，略過")
            continue
        if any(l["name"] == HOLD for l in p["labels"]):
            print(f"{tag} 有 hold 標籤，略過")
            continue
        admin, who = labeled_by_admin(gh, n)
        if not admin:
            print(f"{tag} 不合併：{who}，只有站主加的標籤才算批准")
            continue
        behind = gh.call("GET", f"/compare/main...{head}").get("behind_by", 0)
        if behind:
            print(f"{tag} 落後 main {behind} 個提交，不合併")
            if not dry:
                if p["user"]["login"] == "dependabot[bot]":
                    comment_once(gh, n, f"rebase-{head}", "@dependabot rebase")
                else:
                    comment_once(gh, n, f"behind-{head}",
                                 f"自動部署暫停：這個 PR 落後 main {behind} 個提交。請按「Update branch」，等 CI 重跑全綠後會自動部署。")
            continue
        ok, why = checks_ok(gh.pages(f"/commits/{head}/check-runs"))
        if not ok:
            print(f"{tag} 不合併：{why}")
            continue
        if any(f["filename"].startswith(".github/workflows/") for f in gh.pages(f"/pulls/{n}/files")):
            print(f"{tag} 不合併：改到 .github/workflows（自動流程的權杖不能改 workflow），請站主手動合併")
            if not dry:
                comment_once(gh, n, f"workflow-{head}", "自動部署略過：這個 PR 改到 `.github/workflows`，GitHub 不允許自動流程合併，請站主在部署時段手動合併。")
            continue
        full = gh.call("GET", f"/pulls/{n}")
        if full.get("mergeable") is not True:
            print(f"{tag} 不合併：GitHub 判斷目前不能合併（{full.get('mergeable_state')}）")
            continue
        print(f"{tag} 符合全部條件（{who}；{why}），合併")
        if dry:
            return f"would_merge:{n}"
        gh.call("PUT", f"/pulls/{n}/merge", {"merge_method": "squash", "sha": head})
        gh.call("POST", f"/issues/{n}/comments", {"body": f"{MARK}merged\n自動部署：{now:%m/%d %H:%M}（台北）合併，"
                                                         f"條件：站主標籤、{why}、已跟上 main、部署時段內。Render 約 2 分鐘後上線。"})
        return f"merged:{n}"
    return "none_ready"


def main():
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("缺少 GITHUB_TOKEN 或 GITHUB_REPOSITORY")
        return 2
    res = run(GH(repo, token), dt.datetime.now(TPE), holidays(), dry=os.environ.get("AUTO_DEPLOY_DRY_RUN") == "1")
    print("結果：", res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
