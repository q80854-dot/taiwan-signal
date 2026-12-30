"""2026-12-06 V2 Wave 1 W01（站主核准 OWNER-1206-W1／OD-1205-15）：全路由授權政策表＋合成身分負測試。

既有 tests/test_attack_sim.py 已涵蓋「匿名讀不到 /api」「會員不能寫入」，但有三個缺口：
帶路徑參數的路由被略過、會員讀站主頁只檢查手寫清單、非 /api 路由沒涵蓋。

這裡以 app.url_map 逐條（含帶參數的路由，代入合成值）、逐方法，用匿名與合成會員身分實際請求，
把觀察到的結果分類，與 tests/data/route_policy_1206.json（人工審過的政策表）逐條比對：
  public  匿名可用
  member  匿名被擋（401／403）、會員可用
  owner   匿名被擋、會員被擋（403）
  closed  匿名與會員都被擋
註：分類只看「是否被 401／403 擋下」；被擋以外的狀態碼（200、400、404、500 等）都代表通過了授權層。
每條路由先確認代入合成值後的網址確實對應到該規則（避免「路由沒命中的 404」被誤判成公開）。
POST /webhook/telegram 以固定的合成 webhook 憑證測試：不帶憑證的請求一律 403，所以列 closed；
帶正確／錯誤憑證的行為由 tests/test_attack_sim.py::test_webhook_requires_secret_header_not_token_path 驗證。
新增或改動路由而沒有更新政策表＝測試失敗（deny-by-default 的檢查點）。
只用合成身分，不讀出、不輸出任何真實會員或站主資料。站主身分不實際執行（避免觸發站主動作）。
重新產生政策表：REGEN_ROUTE_POLICY=1 pytest tests/test_v2w01_route_policy_1206.py（產生後須人工審查差異）。
"""
import json
import os
import re
import time

import pytest

import app as A
import members

POLICY = os.path.join(os.path.dirname(__file__), "data", "route_policy_1206.json")
H = {"X-TS": "1", "Origin": "http://localhost"}
_SAMPLE = {"ticker": "2330.TW", "code": "2330", "key": "x", "kind": "post", "name": "x", "path": "x",
           "filename": "x.js", "token": "x", "row_id": "1", "id": "1", "date": "2026-01-02"}
SKIP_METHODS = {"HEAD", "OPTIONS"}
_DENIED = (401, 403)


def _concrete(rule):
    def sub(m):
        conv, _, name = m.group(1).rpartition(":")
        if conv in ("int", "float"):
            return "1"
        return _SAMPLE.get(name, "x")
    return re.sub(r"<([^>]+)>", sub, rule)


def _routes():
    out = []
    for r in A.app.url_map.iter_rules():
        if r.endpoint == "static":
            continue
        for m in sorted((r.methods or set()) - SKIP_METHODS):
            out.append((m, r.rule))
    return sorted(set(out))


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "w01-synthetic-secret")   # 固定設定，結果不隨環境的 Bot token 漂移
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    import protect
    import threading
    # 會員身分會實際執行端點；測試環境外網瞬間失敗，端點的重試退避（time.sleep）會讓整份測試從約 12 秒拖到近 4 分鐘。
    # 只略過本測試執行緒的等待；背景執行緒（排程等）照常 sleep，避免它們空轉。
    # 12/27：12/20 起端點改在背景執行緒抓資料（req_budget「rb…」、總覽「ov…」、執行緒池），這些也縮短等待，否則又變成約 100 秒。
    real_sleep, me = time.sleep, threading.current_thread()

    def _sleep(sec=0, *a):
        t = threading.current_thread()
        if t is me:
            return
        real_sleep(min(sec, 0.01) if t.name.startswith(("rb", "ov", "ThreadPoolExecutor")) else sec)
    monkeypatch.setattr(time, "sleep", _sleep)
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "HEAVY_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "BAN_DENIES", 10 ** 6)
    return A.app.test_client()


def _status(c, method, rule):
    import protect
    url = _concrete(rule)
    hit, _ = A.app.url_map.bind("localhost").match(url, method=method, return_rule=True)
    assert hit.rule == rule, f"{method} {url} 實際命中 {hit.rule}，不是受測的 {rule}"
    protect._rate.clear(); protect._heavy_rate.clear(); protect._denies.clear(); protect._banned.clear()
    kw = {"headers": H}
    if method in ("POST", "PUT", "PATCH", "DELETE"):
        kw["json"] = {}
    return c.open(url, method=method, **kw).status_code


def _observe(c):
    obs = {}
    c.delete_cookie(members.COOKIE)
    anon = {k: _status(c, *k) for k in _routes()}
    members.upsert_member("w01-m", "w01-m@example.com", "合成會員")
    c.set_cookie(members.COOKIE, members.sign({"sub": "w01-m", "exp": int(time.time()) + 3600}))
    for k in _routes():
        a = anon[k]
        if a not in _DENIED:
            obs[f"{k[0]} {k[1]}"] = "public"
            continue
        m = _status(c, *k)
        obs[f"{k[0]} {k[1]}"] = "member" if m not in _DENIED else ("owner" if m == 403 and a == 401 else "closed")
    return obs


def test_route_policy_matches_reviewed_table(cl):
    obs = _observe(cl)
    if os.environ.get("REGEN_ROUTE_POLICY") == "1":
        os.makedirs(os.path.dirname(POLICY), exist_ok=True)
        with open(POLICY, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(obs.items())), f, ensure_ascii=False, indent=1)
        pytest.skip("已重新產生政策表，請人工審查差異後提交")
    with open(POLICY, encoding="utf-8") as f:
        want = json.load(f)
    missing = sorted(set(obs) - set(want))
    gone = sorted(set(want) - set(obs))
    diff = sorted((k, want[k], obs[k]) for k in set(obs) & set(want) if obs[k] != want[k])
    assert not missing, f"新路由未列入政策表（請明確分類）：{missing}"
    assert not gone, f"政策表有已不存在的路由：{gone}"
    assert not diff, f"授權結果與政策表不符（路由, 預期, 實際）：{diff}"


def test_policy_table_invariants():
    """不論政策表怎麼更新，這些類別不得放寬。"""
    with open(POLICY, encoding="utf-8") as f:
        want = json.load(f)
    # 12/27 信裡的本人確認連結：不用登入，但網址要帶伺服器簽章（test_op_confirm_1227 驗證偽造、過期都擋下），且只會收緊、不會放寬權限
    signed_link = "POST /op/<tok>"
    # 12/31 站主電腦執行端的入口：只認簽章，沒啟用或簽章不對一律 404（test_trading_bridge_1231 驗證），不會給出任何內容
    signed_peer = "/bridge/sync"
    bad = []
    for k, v in want.items():
        method, path = k.split(" ", 1)
        if path.startswith(("/api/admin", "/api/settings", "/api/learning", "/api/diagnostics", "/api/backtest",
                            "/api/backfill", "/api/audit", "/api/ops")) and v not in ("owner", "closed"):
            bad.append((k, v))
        if method != "GET" and v == "public" and k != signed_link and path != signed_peer and not path.startswith(("/auth/", "/webhook", "/api/public/")):
            bad.append((k, v))
        if path.startswith("/api/my/") and v not in ("member", "closed"):
            bad.append((k, v))
        if path.startswith("/webhook") and v != "closed":
            bad.append((k, v))                       # webhook 不帶憑證必須被擋
    assert not bad, f"政策表放寬了不應放寬的類別：{bad}"
