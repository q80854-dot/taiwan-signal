"""自動部署閘門（2026-12-10，站主核准「像 Signal 一樣的自動部署，再加 CI 審核」，risk:infra）。

由 .github/workflows/auto-deploy.yml 定時執行（只跑 main 上的這支程式，不跑 PR 分支的程式）。
每次最多合併 1 個 PR，以下條件**全部**成立才合併（合併到 main＝Render 自動部署）：

1. 站主批准：PR 有 `auto-deploy` 標籤，而且最後一次加上這個標籤的人是 repo 管理員（站主）。
2. CI 審核：PR 最新提交上，必過檢查（pytest、pip-audit、browser）全部存在且成功（缺少、略過都不算）；其他檢查都已跑完、沒有失敗
   （bandit 只產報告、不擋合併；gitleaks 找到疑似金鑰會擋，與 security.yml 的設定一致）。
3. 已跟上 main：PR 不能落後 main（落後時測試跑的不是合併後的程式）。落後時只留言提醒、不合併；
   Dependabot 的 PR 會請它自己 rebase。
4. 部署時段（依 CLAUDE.md 第 6 條）：交易日只在 14:20–15:45（台北）開始合併；
   休市日（週末、config.TW_MARKET_HOLIDAYS）任何時間都可以。休市表沒有當年資料時，平日一律當交易日（保守）。
5. 間隔：main 上一次變更至少 10 分鐘前（上一次部署有時間完成、健檢跑過）。
6. 不是草稿、沒有 `hold` 標籤、目標分支是 main。
7. 沒有改到 .github/workflows（GitHub 不允許自動流程的權杖改 workflow；這類 PR 留言請站主手動合併）。
8. 批准綁定程式碼版本（2026-12-24 黑帽審查）：標籤必須是在「這個分支最後一次推送」**之後**加的，而且那次推送的版本
   就是現在要合併的版本。原本只看「誰加的標籤」：站主看過後加標籤，有人在部署時段前再推一個新提交，照樣會被合併。
   推送時間取 GitHub 伺服器的推送事件（PushEvent 的 created_at），不用提交上的日期（那可以偽造），也不用 CI 開始時間
   （攻擊者可以把別處早就跑過 CI 的提交推上來）。找不到推送事件時一律不合併（事件可能延遲；請站主手動合併）。
   從 fork 開的 PR 一律不自動部署。按「Update branch」或 Dependabot rebase 也算新推送，要重新加標籤。

只用 Python 標準函式庫；權杖只從環境變數 GITHUB_TOKEN 讀，不印出。
"""
import ast, datetime as dt, json, os, sys, urllib.error, urllib.request

LABEL = "auto-deploy"
HOLD = "hold"
REQUIRED = ("pytest", "pip-audit", "browser", "gitleaks")   # 12/26 S21：缺少或被略過時也不可放行；12/31 加入金鑰掃描
ADVISORY = ("bandit",)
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
    """回傳 (是否管理員, 說明, 最後一次加標籤的時間字串)。"""
    events = [e for e in gh.pages(f"/issues/{n}/events") if e.get("event") == "labeled" and e.get("label", {}).get("name") == LABEL]
    if not events:
        return False, "找不到加標籤的紀錄", None
    who = (events[-1].get("actor") or {}).get("login", "")
    perm = gh.call("GET", f"/collaborators/{who}/permission").get("permission")
    return perm == "admin", f"標籤由 {who}（{perm}）加上", events[-1].get("created_at")


def _ts(s):
    return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def label_binds_head(gh, p, label_at):
    """條件 8：標籤必須加在這個分支最後一次推送之後，而且那次推送的版本＝目前的 head。回傳 (ok, 原因代碼, 說明)。"""
    head = p["head"]["sha"]
    hrepo = ((p["head"].get("repo") or {}).get("full_name") or "")
    brepo = ((p.get("base") or {}).get("repo") or {}).get("full_name") or ""
    if not hrepo or hrepo != brepo:
        return False, "fork", "從 fork 開的 PR 不自動部署，請站主看過後手動合併"
    if not label_at:
        return False, "nolabeltime", "讀不到加標籤的時間"
    ref = "refs/heads/" + str(p["head"].get("ref") or "")
    pushes = [e for e in gh.pages("/events")
              if e.get("type") == "PushEvent" and (e.get("payload") or {}).get("ref") == ref and e.get("created_at")]
    if not pushes:
        return False, "nopush", "找不到這個分支的推送紀錄（GitHub 事件可能延遲或已過保存期限）"
    last = max(pushes, key=lambda e: _ts(e["created_at"]))
    if (last.get("payload") or {}).get("head") != head:
        return False, "pushlag", "最新的推送還沒出現在 GitHub 事件紀錄，稍後再判斷"
    if _ts(label_at) <= _ts(last["created_at"]):
        return False, "stale", "加標籤之後這個分支又有新的推送"
    return True, "ok", "標籤加在最後一次推送之後"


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
        admin, who, label_at = labeled_by_admin(gh, n)
        if not admin:
            print(f"{tag} 不合併：{who}，只有站主加的標籤才算批准")
            continue
        bound, code, why_b = label_binds_head(gh, p, label_at)
        if not bound:
            print(f"{tag} 不合併：{why_b}")
            if not dry and code in ("stale", "fork", "nopush"):
                msg = {"stale": "自動部署暫停：加上 `auto-deploy` 標籤之後，這個分支又有新的推送。請看過新內容，"
                                "確認沒問題再把標籤拿掉、重新加上（批准只對你看過的那個版本有效）。",
                       "fork": "自動部署略過：這個 PR 來自 fork，不走自動部署，請站主看過後手動合併。",
                       "nopush": "自動部署暫停：GitHub 事件紀錄裡找不到這個分支的推送時間，無法確認標籤是在最後一次推送之後加的。"
                                 "請重新加一次標籤；仍不行就請站主手動合併。"}[code]
                comment_once(gh, n, f"{code}-{head}", msg)
            continue
        behind = gh.call("GET", f"/compare/main...{head}").get("behind_by", 0)
        if behind:
            print(f"{tag} 落後 main {behind} 個提交，不合併")
            if not dry:
                if p["user"]["login"] == "dependabot[bot]":
                    comment_once(gh, n, f"rebase-{head}", "@dependabot rebase")
                else:
                    comment_once(gh, n, f"behind-{head}",
                                 f"自動部署暫停：這個 PR 落後 main {behind} 個提交。請按「Update branch」，等 CI 重跑全綠後"
                                 f"重新加一次 `auto-deploy` 標籤（更新分支也算新推送，批准要重新給）。")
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
        names = {l.get("name") for l in full.get("labels") or []}       # 1/2：檢查要花幾十秒，期間站主可能加了 hold 或拿掉標籤，合併前用最新狀態再看一次
        if (full.get("state") != "open" or full.get("draft") or HOLD in names or LABEL not in names
                or (full.get("head") or {}).get("sha") != head or (full.get("base") or {}).get("ref") != "main"):
            print(f"{tag} 不合併：檢查期間狀態變了（標籤、草稿、版本或目標分支）")
            continue
        again, who2, at2 = labeled_by_admin(gh, n)          # 標籤被拿掉又由別人加回來：批准紀錄不同，不沿用前一次的
        if not again or at2 != label_at:
            print(f"{tag} 不合併：檢查期間批准標籤有變動（{who2}）")
            continue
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
