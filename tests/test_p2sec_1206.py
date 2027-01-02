"""2026-12-06 p2sec 工作線（12/05 稽核 P2，不需核准；OD 項站主 12/06 已同意）：
SEC-03② 會員 GET 白名單、SEC-04 明確標記才快取＋兩會員交叉、SEC-02 站主唯讀代理標頭診斷、SEC-08 AI 輸出淨化、
SEC-12 隱私說明、SEC-10 CI 資安掃描、OD-1205-11 heartbeat 標頭、OD-1205-08 後台工作階段撤銷。
只用合成身分，不讀出、不輸出任何真實會員或站主資料。
"""
import json
import os
import re
import time
import uuid

import pytest

import app as A
import members
import protect

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLICY = os.path.join(ROOT, "tests", "data", "route_policy_1206.json")
H = {"X-TS": "1", "Origin": "http://localhost"}


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.setitem(members._ready, "ok", False)
    monkeypatch.setitem(A.app.config, "TESTING", True)
    A._RATE.clear()
    monkeypatch.setattr(protect, "RATE_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "HEAVY_LIMIT", 10 ** 6)
    monkeypatch.setattr(protect, "BAN_DENIES", 10 ** 6)
    protect.clear_cache()
    yield A.app.test_client()
    protect.clear_cache()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _owner(c):
    _as(c, "boss-p2sec", "boss@example.com")


def _member(c, tag):
    _as(c, "m-p2sec-" + tag, "m-p2sec-" + tag + "@example.com")


def _get_rules():
    return {r.rule for r in A.app.url_map.iter_rules() if "GET" in (r.methods or ())}


# ═══════════════ SEC-03② 會員 GET 白名單 ═══════════════
def test_member_get_allowlist_matches_reviewed_policy_table():
    with open(POLICY, encoding="utf-8") as f:
        pol = json.load(f)
    want = {k.split(" ", 1)[1] for k, v in pol.items()
            if k.startswith("GET /api/") and v in ("member", "public")}
    assert set(protect.MEMBER_GET_RULES) == want, (
        sorted(set(protect.MEMBER_GET_RULES) ^ want), "白名單必須與人工審過的政策表一致")
    assert protect.MEMBER_GET_RULES <= _get_rules(), "白名單裡有不存在的路由（打錯字會讓功能被擋）"


def test_unlisted_get_is_owner_only_even_if_member_layer_lets_it_through(monkeypatch):
    """模擬會員模組的黑名單漏列：只要不在白名單，非站主一律 403；站主照常放行。"""
    monkeypatch.setattr(members, "viewer_is_owner", lambda: False)
    for path in ("/api/admin/jobs", "/api/settings", "/api/diagnostics", "/api/backtest/config"):
        with A.app.test_request_context(path, method="GET"):
            A.app.url_map.bind("localhost")
            from flask import request
            request.url_rule = A.app.url_map.bind("localhost").match(path, return_rule=True)[0]
            r = protect.member_get_guard()
            assert r is not None and r.status_code == 403, path
        with A.app.test_request_context(path, method="HEAD"):
            from flask import request
            request.url_rule = A.app.url_map.bind("localhost").match(path, method="HEAD", return_rule=True)[0]
            assert protect.member_get_guard().status_code == 403, path
    monkeypatch.setattr(members, "viewer_is_owner", lambda: True)
    with A.app.test_request_context("/api/admin/jobs"):
        from flask import request
        request.url_rule = A.app.url_map.bind("localhost").match("/api/admin/jobs", return_rule=True)[0]
        assert protect.member_get_guard() is None


def test_allowlist_guard_fail_closed_and_passes_whitelist(monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(members, "viewer_is_owner", boom)
    from flask import request
    with A.app.test_request_context("/api/admin/jobs"):
        request.url_rule = A.app.url_map.bind("localhost").match("/api/admin/jobs", return_rule=True)[0]
        assert protect.member_get_guard().status_code == 403          # 判斷失敗＝當成非站主
    with A.app.test_request_context("/api/quote/2330"):
        request.url_rule = A.app.url_map.bind("localhost").match("/api/quote/2330", return_rule=True)[0]
        assert protect.member_get_guard() is None                     # 白名單（帶參數的規則）放行
    with A.app.test_request_context("/api/admin/jobs", method="POST"):
        assert protect.member_get_guard() is None                     # 只管 GET／HEAD（寫入另有站主檢查）
    with A.app.test_request_context("/api/no-such-route"):
        assert protect.member_get_guard() is None                     # 不存在的網址交給 404


def test_member_gets_403_and_owner_passes_end_to_end(cl):
    _member(cl, "a")
    assert cl.get("/api/admin/jobs").status_code == 403
    assert cl.get("/api/diagnostics/proxy_headers").status_code == 403
    cl.delete_cookie(members.COOKIE)
    assert cl.get("/api/admin/jobs").status_code == 401                 # 未登入照舊先 401（登入牆在前）


def test_prod_login_wall_off_visitors_blocked_by_allowlist(cl, monkeypatch):
    """正式環境 REQUIRE_LOGIN=0（登入牆被誤關、且沒設 OWNER_FAIL_OPEN）時，訪客不是站主；
    原本只靠會員模組的黑名單，白名單層讓站主 GET 一律 403，白名單內的會員路由照常可用。"""
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.delenv("OWNER_FAIL_OPEN", raising=False)
    cl.delete_cookie(members.COOKIE)
    pol = json.load(open(POLICY, encoding="utf-8"))
    owner_gets = sorted(k.split(" ", 1)[1] for k, v in pol.items()
                        if k.startswith("GET /api/") and v == "owner" and "<" not in k)
    assert len(owner_gets) > 40
    got = {p: cl.get(p).status_code for p in owner_gets}
    leaked = {p: c for p, c in got.items() if c not in (401, 403)}
    assert not leaked, f"登入牆關閉時，訪客拿得到站主 GET：{leaked}"
    blocked = [p for p in ("/api/public/pulse", "/api/quote_status") if cl.get(p).status_code == 403]
    assert not blocked, blocked


# ═══════════════ SEC-04 明確標記才快取 ═══════════════
_PERSONAL = ("/api/my/", "/api/me", "/api/news/watch", "/api/events", "/api/watchlist", "/api/admin/")


def test_cache_table_only_lists_real_get_routes_and_no_personal_ones():
    rules = _get_rules()
    bad = [k for k in protect._CACHE_TTL if k not in rules]
    assert not bad, f"快取表有不存在的路由：{bad}"
    leak = [k for k, v in protect._CACHE_TTL.items() if v and k.startswith(_PERSONAL)]
    assert not leak, f"個人或站主管理端點不得共用快取：{leak}"


def test_cache_requires_explicit_rule_not_prefix():
    assert protect._ttl("/api/market") == 20
    assert protect._ttl("/api/market/inst-rank") == 20                 # 原本靠前綴，現在逐條列出（秒數不變）
    assert protect._ttl("/api/market/some-new-route") is None          # 新增子路由預設不快取
    assert protect._ttl("/api/quote/2330") == 10 and protect._ttl("/api/quote/2330/x") is None
    assert protect._ttl("/x", "/api/quote/<code>") == 10               # 請求中以路由規則為準
    assert protect._ttl("/api/news/watch") is None and protect._ttl("/api/events") is None


def test_two_members_cross_check_on_shared_and_personal_endpoints(cl, monkeypatch):
    """兩個合成會員交錯請求：共用快取只出現在明確標記的全站共通端點；個人端點對 B 永遠不是快取命中。"""
    import stock_universe as su
    uni = [{"code": "2330", "name": "台積電", "market": "TSE", "close": 100.0, "change_pct": 1.0,
            "volume_lots": 5000, "sector": "x"}]
    monkeypatch.setattr(su, "build_full_universe", lambda *a, **k: uni)
    monkeypatch.setattr(su, "build_live_universe", lambda *a, **k: uni)
    tag = uuid.uuid4().hex[:6]
    hits = {}
    for path in ("/api/my/watchlist", "/api/my/notifications", "/api/events", "/api/my/prefs", "/api/me",
                 "/api/public/pulse"):
        _member(cl, tag + "a"); ra = cl.get(path)
        _member(cl, tag + "b"); rb = cl.get(path)
        hits[path] = rb.headers.get("X-Cache")
        if path != "/api/public/pulse":
            assert rb.headers.get("X-Cache") != "HIT", f"{path}：會員 B 拿到會員 A 的快取"
            if ra.status_code == 200 and rb.status_code == 200 and path == "/api/me":
                assert ra.get_json() != rb.get_json()
    keys = [k for k in protect._cache if k[1].startswith(_PERSONAL)]
    assert not keys, f"個人端點被寫入共用快取：{keys}"


# ═══════════════ SEC-02 站主唯讀代理標頭診斷 ═══════════════
def test_proxy_header_diag_owner_only_and_masks_secrets(cl):
    hdr = {"X-Forwarded-For": "203.0.113.9, 10.0.0.1", "X-Forwarded-Proto": "https", "CF-Connecting-IP": "198.51.100.7",
           "Authorization": "Bearer very-secret", "X-Heartbeat-Token": "hb-secret", "X-Api-Key": "k-secret"}
    cl.delete_cookie(members.COOKIE)
    assert cl.get("/api/diagnostics/proxy_headers", headers=hdr).status_code == 401
    _member(cl, "diag")
    assert cl.get("/api/diagnostics/proxy_headers", headers=hdr).status_code == 403
    _owner(cl)
    r = cl.get("/api/diagnostics/proxy_headers", headers=hdr)
    assert r.status_code == 200
    j = r.get_json()
    raw = r.get_data(as_text=True)
    for secret in ("very-secret", "hb-secret", "k-secret", members.COOKIE + "="):
        assert secret not in raw, secret
    assert j["proxy_headers"]["X-Forwarded-For"] == "203.0.113.9, 10.0.0.1"
    assert j["xff_segments"] == ["203.0.113.9", "10.0.0.1"] and j["xff_count"] == 2
    assert j["current_choice"]["app._client_ip"] == "198.51.100.7"     # 只顯示現行判斷，不改它
    names = " ".join(j["other_header_names"])
    assert "Authorization（值已遮蔽）" in names and "Cookie（值已遮蔽）" in names
    assert r.headers.get("Cache-Control") == "no-store"


# ═══════════════ SEC-08 AI 輸出淨化 ═══════════════
def test_sanitize_ai_text_removes_urls_limits_and_labels():
    import reports as R
    t = ("【重點】詳見 https://evil.example.com/a?b=1、[點這裡](http://x.io/p)、www.foo.com/z、bit.ly/abc、"
         "javascript:alert(1)。台積電 2330.TW 上漲 1.5%，E.SUN 持平。")
    o = R.sanitize_ai_text(t)
    assert o.startswith(R.AI_LABEL + "\n")
    for bad in ("http", "evil", "x.io", "www.", "bit.ly", "javascript:"):
        assert bad not in o, bad
    assert "點這裡" in o and "2330.TW" in o and "1.5%" in o and "E.SUN" in o   # 一般文字、代號、數字不受影響
    assert R.sanitize_ai_text(o) == o                                           # 可重複套用
    long = R.sanitize_ai_text("段落\n" * 5000)
    assert len(long) <= len(R.AI_LABEL) + 1 + R.AI_MAX_CHARS + 30 and long.endswith("已截斷）")
    assert R.sanitize_ai_text(None) is None and R.sanitize_ai_text("  \n ") is None


def test_ai_report_output_sanitized_but_prompt_unchanged(monkeypatch):
    import llm
    import reports as R
    seen = {}

    def fake_complete(system, user, max_tokens=4000, timeout=60, **_kw):
        seen["system"], seen["user"] = system, user
        return "【今日重點摘要】偏多，參考 https://phish.example.com/login"
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "complete", fake_complete)
    out = R._ai_narrative("postmarket", {"sections": [], "missing": []})
    assert seen["system"] == R._SYSTEM                                         # 提示詞照舊
    assert out.startswith(R.AI_LABEL) and "phish" not in out and "【今日重點摘要】偏多" in out
    out2 = R._stock_ai_narrative({"fields": {}, "news": [], "missing": [], "name": "x"})
    assert seen["system"] == R._STOCK_SYSTEM and out2.startswith(R.AI_LABEL) and "phish" not in out2


def test_stored_ai_report_sanitized_on_read_rule_untouched():
    import reports as R

    class S:
        def __init__(self, d):
            self.d = d

        def get_meta(self, k, default=None):
            return self.d.get(k, default)
    ai = {"narrative": "看 https://x.example.com", "narrative_source": "ai"}
    rule = {"narrative": "（本段為規則式摘要）https://twse.com.tw", "narrative_source": "rule"}
    s = S({"report_postmarket_latest": json.dumps(ai), "stock_report_2330_" + time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600)): json.dumps(rule)})
    got = R.get_report("postmarket", store=s)
    assert got["narrative"].startswith(R.AI_LABEL) and "https" not in got["narrative"]
    got2 = R.get_stock_report("2330", store=s)
    assert got2["narrative"] == rule["narrative"]                              # 規則式摘要不動


def test_sanitize_pathological_input_is_fast():
    """Codex 12/06 HIGH：異常輸入（超長網域樣式、未閉合的連結）不能讓淨化卡住唯一的 worker。"""
    import reports as R
    bad = [("a-" * 20000) + ".", ("a." * 20000) + "x", "[" + "a" * 50000 + "](" + "b" * 50000,
           ("a" * 63 + ".") * 3000 + "comx", "http://" + "a" * 100000, ("x." * 5000 + "com") * 5]
    for t in bad:
        t0 = time.monotonic()
        R.sanitize_ai_text(t)
        assert time.monotonic() - t0 < 1.0, t[:40]


def test_history_list_headline_sanitized():
    """Codex 12/06 LOW：歷史清單的摘要（list_report_dates）也從淨化後的內容取，舊存檔裡的網址不外露。"""
    import reports as R

    class S:
        def get_meta(self, k, default=None):
            if k == R._meta_key("postmarket", time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))):
                return json.dumps({"narrative": "【重點】點 evil.example.com/x 看", "narrative_source": "ai"})
            return default
    rows = R.list_report_dates("postmarket", days=1, store=S())
    assert rows and "evil" not in rows[0]["headline"] and rows[0]["headline"].startswith("點")


def test_history_headline_skips_ai_label():
    import reports as R
    first = next((ln for ln in (R.AI_LABEL + "\n【今日重點摘要】偏多").split("\n") if not ln.startswith("（")), "")
    assert first.startswith("【今日重點摘要】")                              # list_report_dates 以「（」開頭的行當附註略過


# ═══════════════ SEC-12 隱私說明 ═══════════════
def test_privacy_notice_lists_what_site_cannot_delete(cl):
    html = cl.get("/privacy").get_data(as_text=True) if cl.get("/privacy").status_code == 200 else \
        open(os.path.join(ROOT, "templates", "legal.html"), encoding="utf-8").read()
    for s in ("站主 Telegram", "Render", "系統日誌", "備份", "不在本站可刪除的範圍"):
        assert s in html, s


# ═══════════════ SEC-10 CI 資安掃描 ═══════════════
def test_ci_security_scans_pinned_gitleaks_blocks():
    wf = os.path.join(ROOT, ".github", "workflows")
    texts = {n: open(os.path.join(wf, n), encoding="utf-8").read() for n in os.listdir(wf) if n.endswith(".yml")}
    for n, t in texts.items():
        code = "\n".join(ln.split("#", 1)[0] for ln in t.splitlines())     # 註解不算
        assert "pull_request_target" not in code, n
        for u in re.findall(r"uses:\s*([^\s#]+)", t):
            assert re.search(r"@[0-9a-f]{40}$", u), f"{n}：{u} 沒有釘到完整 commit SHA"
    sec = texts["security.yml"]
    assert re.search(r"pip install bandit==\d+\.\d+\.\d+", sec)
    assert re.search(r'GITLEAKS_VERSION: "\d+\.\d+\.\d+"', sec) and re.search(r'GITLEAKS_SHA256: "[0-9a-f]{64}"', sec)
    assert "sha256sum -c" in sec and "--redact" in sec
    ban, leak = sec[sec.index("\n  bandit:"):sec.index("\n  gitleaks:")], sec[sec.index("\n  gitleaks:"):]
    assert "continue-on-error: true" not in ban and "-b bandit-baseline.json" in ban   # 1/2：bandit 改成部署關卡，以核准基準只擋新增
    assert "bandit-new.json" in ban and "= 0" in ban                            # 有超出基準的新中、高風險就讓這一項轉紅、擋合併
    base = json.load(open(os.path.join(ROOT, "bandit-baseline.json")))          # 核准基準存在且非空、且已判讀過（沒有高風險留在基準裡）
    assert base.get("results") and all(x["issue_severity"] != "HIGH" for x in base["results"])
    assert "continue-on-error" not in leak and 'test "$n" = 0' in leak          # 12/27 D6：找到疑似金鑰就擋合併
    toml = open(os.path.join(ROOT, ".gitleaks.toml"), encoding="utf-8").read()
    assert "useDefault = true" in toml and "paths" not in toml and "commits" not in toml and "stopwords" not in toml
    allow = re.findall(r"\'\'\'(.+?)\'\'\'", toml)
    assert allow and all(re.fullmatch(r"\^[A-Za-z0-9_-]+\$", x) for x in allow), "只能放行逐字相同的假值"
    assert "--diff-merges=first-parent" in sec                                # 只在合併提交引入的祕密也掃得到
    assert "-f json" in sec and "-f txt" not in sec and "cat bandit-report" not in sec   # 日誌只列規則／檔名／行號，不印原始碼片段


# ═══════════════ OD-1205-11 heartbeat 標頭 ═══════════════
@pytest.fixture()
def hb(monkeypatch):
    monkeypatch.setenv("HEARTBEAT_TOKEN", "hb-p2sec")
    monkeypatch.setattr(A, "_heartbeat_snapshot", lambda: {"ok": True, "problems": [], "at": "x",
                                                          "scheduler_tick_min_ago": 1, "read_errors": []})
    monkeypatch.setattr(A, "_viewer_is_owner", lambda: False)
    A._HB_AUTH_LAST.update(via=None, at=None)
    A.app.config["TESTING"] = True
    return A.app.test_client()


def test_heartbeat_accepts_header_bearer_and_legacy_query(hb):
    full = {"ok", "problems", "at"}
    r = hb.get("/api/public/heartbeat", headers={"X-Heartbeat-Token": "hb-p2sec"})
    assert r.status_code == 200 and full <= set(r.get_json()) and A._HB_AUTH_LAST["via"] == "header"
    r = hb.get("/api/public/heartbeat", headers={"Authorization": "Bearer hb-p2sec"})
    assert full <= set(r.get_json()) and A._HB_AUTH_LAST["via"] == "bearer"   # 不誤標成 X-Heartbeat-Token
    r = hb.get("/api/public/heartbeat?key=hb-p2sec")                       # 既有站外監測不受影響
    assert full <= set(r.get_json()) and A._HB_AUTH_LAST["via"] == "query"
    for bad in ({"X-Heartbeat-Token": "nope"}, {"Authorization": "Bearer nope"}, {}):
        assert hb.get("/api/public/heartbeat", headers=bad).get_json() == {"ok": True}
    assert hb.get("/api/public/heartbeat?key=").get_json() == {"ok": True}


def test_heartbeat_no_token_configured_never_matches(hb, monkeypatch):
    monkeypatch.setenv("HEARTBEAT_TOKEN", "")
    assert hb.get("/api/public/heartbeat", headers={"X-Heartbeat-Token": ""}).get_json() == {"ok": True}
    assert hb.get("/api/public/heartbeat?key=").get_json() == {"ok": True}


def test_ops_card_recommends_header():
    import ops_center as oc
    assert "未設定" in oc._hb_auth_text({"token_set": False})
    assert "建議" in oc._hb_auth_text({"token_set": True, "via": "query", "at": time.time()})
    assert "標頭" in oc._hb_auth_text({"token_set": True, "via": "header", "at": time.time()})
    assert "Bearer" in oc._hb_auth_text({"token_set": True, "via": "bearer", "at": time.time()})
    assert "X-Heartbeat-Token" in oc._hb_auth_text({"token_set": True, "via": None, "at": None})
    c = {"facts": []}
    oc.card_site(c, {"heartbeat": None, "hb_auth": {"token_set": True, "via": "query", "at": time.time()}})
    assert any(f[0] == "站外監測金鑰" and "X-Heartbeat-Token" in f[1] for f in c["facts"])


# ═══════════════ OD-1205-08 後台工作階段撤銷 ═══════════════
@pytest.fixture()
def adm(monkeypatch):
    import admin_auth as AA
    monkeypatch.setattr(AA, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", "p2sec-strong-password")
    monkeypatch.delenv("ADMIN_SESSION_SECRET", raising=False)
    AA._fails.clear(); AA._gfails.clear()
    A.app.config["TESTING"] = True
    yield AA


def _admin_login(c, pw="p2sec-strong-password"):
    r = c.post("/api/admin/login", json={"password": pw})
    return r


def _cookie(c, name):
    ck = c.get_cookie(name)
    return ck.value if ck else None


def test_admin_logout_revokes_server_side(adm):
    c = A.app.test_client()
    assert _admin_login(c).status_code == 200
    tok = _cookie(c, adm.COOKIE)
    assert tok.startswith("v2.") and len(tok.split(".")[1]) >= 22      # 128-bit 隨機 session id
    assert adm.valid(tok)
    assert c.post("/api/admin/ping", headers={"X-TS": "1"}).status_code == 200
    assert c.post("/api/admin/logout", headers={"X-TS": "1"}).status_code == 200
    assert not adm.valid(tok), "登出後，被複製走的舊 cookie 也必須失效"
    c2 = A.app.test_client()
    c2.set_cookie(adm.COOKIE, tok)
    assert c2.post("/api/admin/ping", headers={"X-TS": "1"}).status_code == 401


def test_admin_revoke_all_and_password_change(adm, monkeypatch):
    t1, t2 = adm.issue(), adm.issue()
    assert adm.valid(t1) and adm.valid(t2)
    assert adm.revoke_all()
    assert not adm.valid(t1) and not adm.valid(t2)
    t3 = adm.issue()
    assert adm.valid(t3)
    monkeypatch.setenv("ADMIN_PASSWORD", "another-strong-password")
    assert not adm.valid(t3), "改密碼後舊登入全部失效"


def test_admin_old_format_and_tampering_rejected(adm):
    exp = int(time.time()) + 300
    import hashlib
    import hmac
    old_key = hashlib.sha256(("taiwan-signal-admin-v1|" + os.environ["ADMIN_PASSWORD"]).encode()).digest()
    v1 = f"{exp}.{hmac.new(old_key, str(exp).encode(), hashlib.sha256).hexdigest()}"
    assert not adm.valid(v1), "上線前的舊格式 cookie 一律失效（站主重新登入一次）"
    t = adm.issue()
    v, sid, e, a, sig = t.split(".")
    assert not adm.valid(f"v2.{sid}.{int(e) + 999}.{a}.{sig}")            # 竄改到期時間
    assert not adm.valid(f"v2.{sid}.{e}.{int(a) + 999}.{sig}")            # 竄改絕對期限
    assert not adm.valid(f"v2.other.{e}.{a}.{sig}")


def test_admin_absolute_and_idle_expiry(adm, monkeypatch):
    t = adm.issue()
    now = time.time()
    monkeypatch.setattr(adm.time, "time", lambda: now + adm.TTL + 1)
    assert not adm.valid(t)                                               # 閒置 5 分鐘
    monkeypatch.setattr(adm.time, "time", lambda: now)
    r = adm.refresh(t)
    assert r and r.split(".")[1] == t.split(".")[1] and r.split(".")[3] == t.split(".")[3]   # 同一 session、絕對期限不變
    monkeypatch.setattr(adm.time, "time", lambda: now + adm.ABS_TTL + 1)
    assert not adm.valid(t) and adm.refresh(t) is None                    # 超過 12 小時


def test_admin_fail_closed_when_db_unreadable(adm, monkeypatch):
    t = adm.issue()
    from state_store import store
    monkeypatch.setattr(store, "read_meta", lambda k: ("error", None))
    assert not adm.valid(t)
    monkeypatch.setattr(store, "set_meta", lambda k, v: False)
    monkeypatch.setattr(store, "set_meta_if_absent", lambda k, v: False)
    c = A.app.test_client()
    assert _admin_login(c).status_code == 503 and _cookie(c, adm.COOKIE) is None


def test_admin_not_required_unchanged(monkeypatch):
    import admin_auth as AA
    monkeypatch.setattr(AA, "REQUIRED", False)
    with A.app.test_request_context("/api/settings"):
        assert AA.authed() is True


def test_admin_tool_revoke_all_end_to_end(adm, cl):
    _owner(cl)
    assert _admin_login(cl).status_code == 200
    tok = _cookie(cl, adm.COOKIE)
    r = cl.post("/api/admin/tools", json={"action": "revoke_admin_sessions"}, headers={"Origin": "http://localhost"})
    assert r.status_code == 403                                            # 缺 X-TS
    r = cl.post("/api/admin/tools", json={"action": "revoke_admin_sessions"}, headers=H)
    assert r.status_code == 200 and r.get_json()["ok"]
    assert _cookie(cl, adm.COOKIE) is None                                 # 回應刪掉 cookie，after 不再順延發回
    assert not adm.valid(tok)
    _member(cl, "rv")
    # 12/20 起 /api/admin/* 也在第二層密碼保護內：後台工作階段已撤銷，先被 401 擋下（之前是 owner_required 的 403）；兩者都是拒絕
    assert cl.post("/api/admin/tools", json={"action": "revoke_admin_sessions"}, headers=H).status_code in (401, 403)


def test_admin_logout_db_failure_keeps_cookie_and_reports(adm, monkeypatch):
    """Codex 12/06：資料庫刪不掉工作階段時，登出不能回報成功、也不刪瀏覽器 cookie（可以再按一次）。"""
    from state_store import store
    c = A.app.test_client()
    assert _admin_login(c).status_code == 200
    tok = _cookie(c, adm.COOKIE)
    monkeypatch.setattr(store, "delete_meta", lambda k: False)
    r = c.post("/api/admin/logout", headers={"X-TS": "1"})
    assert r.status_code == 503 and not (r.get_json() or {}).get("ok")     # 不回報成功（5xx 內文由 protect 統一改寫）
    assert r.get_json().get("code") == "admin_logout_failed"                 # 固定代碼穿過 5xx 改寫，前端可辨識
    assert _cookie(c, adm.COOKIE) == tok and adm.valid(tok)
    monkeypatch.undo()
    monkeypatch.setattr(adm, "REQUIRED", True)
    monkeypatch.setenv("ADMIN_PASSWORD", "p2sec-strong-password")
    assert c.post("/api/admin/logout", headers={"X-TS": "1"}).status_code == 200 and not adm.valid(tok)


def test_admin_refresh_racing_revoke_all_stays_revoked(adm, monkeypatch):
    """Codex 12/06：續期與「撤銷全部」並行，續期用新世代重簽的 cookie 也不能復活（工作階段紀錄綁定舊世代）。"""
    t = adm.issue()
    sid, e, a = t.split(".")[1], t.split(".")[2], t.split(".")[3]
    assert adm.revoke_all()
    forged = adm._make(sid, int(a))                      # 模擬並行續期在撤銷之後重簽
    assert not adm.valid(forged) and not adm.valid(t) and adm.refresh(forged) is None


def test_admin_epoch_first_creation_is_shared(adm, monkeypatch):
    """Codex 12/06：兩個實例同時第一次建立撤銷世代，都讀回同一個值（不存在才寫入）。"""
    from state_store import store
    store.delete_meta(adm._EPOCH_KEY)
    assert store.set_meta_if_absent(adm._EPOCH_KEY, "first") is True
    assert store.set_meta_if_absent(adm._EPOCH_KEY, "second") is True
    assert store.read_meta(adm._EPOCH_KEY) == ("ok", "first")
    assert adm._epoch() == "first"
    store.delete_meta(adm._EPOCH_KEY)
    e1 = adm._epoch()
    assert e1 and adm._epoch() == e1


def test_admin_check_memoized_per_request(adm, monkeypatch):
    """同一個請求內 guard／裝飾器／after 只查一次資料庫；不同請求各自重查（不跨請求快取撤銷狀態）。"""
    from state_store import store
    t = adm.issue()
    calls = []
    real = store.read_meta
    monkeypatch.setattr(store, "read_meta", lambda k: (calls.append(k), real(k))[1])
    with A.app.test_request_context("/api/settings"):
        assert adm.valid(t) and adm.valid(t) and adm.refresh(t)
    n = len(calls)
    assert n == 2
    with A.app.test_request_context("/api/settings"):
        assert adm.valid(t)
    assert len(calls) == 2 * n


def test_admin_bad_signature_never_queries_db(adm, monkeypatch):
    """Codex 12/06 第 2 輪：偽造／過期的 cookie 先在本機驗簽章就擋下，不查資料庫（資料庫卡住時也不會占住執行緒）。"""
    from state_store import store
    t = adm.issue()
    v, sid, e, a, sig = t.split(".")
    calls = []
    monkeypatch.setattr(store, "read_meta", lambda k: calls.append(k) or ("error", None))
    for bad in (f"v2.{sid}.{e}.{a}.{'0' * 64}", f"v2.x.{e}.{a}.{sig}", f"v2.{sid}.1.{a}.{sig}", "garbage", ""):
        assert not adm.valid(bad)
        assert adm.revoke(bad) == "none"
    assert calls == []
    with A.app.test_request_context("/api/settings", headers={"Cookie": f"{adm.COOKIE}=v2.{sid}.{e}.{a}.{'0' * 64}"}):
        assert adm.guard().status_code == 401
    assert calls == []


def test_admin_frontend_logout_checks_server_result():
    """Codex 12/06 第 2 輪：前端登出要看伺服器結果；失敗不當成已登出，下次進後台要重新輸入密碼。"""
    js = open(os.path.join(ROOT, "templates", "dashboard", "38-misc-fundamentals.js"), encoding="utf-8").read()
    assert "async function adDoLogout(keep)" in js and "return r.ok;" in js
    assert "adLogoutQuiet(){adAuthed=false;adLogoutP=adDoLogout(true);}" in js
    assert "if(!(await adSettleLogout())){adAfter=cb;adGate('login'" in js
    assert "if(!adRetryP)adRetryP=adDoLogout(false)" in js and "adLogoutP=null;adLogoutBad=false;adAuthed=true;" in js
    assert "if(!(await adDoLogout(false))){adAuthed=true;alert(" in js
    built = open(os.path.join(ROOT, "templates", "dashboard.html"), encoding="utf-8").read()
    assert "async function adDoLogout(keep)" in built


def test_proxy_diag_is_private_path_for_logs():
    import protect
    assert protect._private_path("/api/diagnostics/proxy_headers")


def test_sanitize_chinese_adjacent_and_cctld():
    """Codex 12/06 第 2 輪：中文緊貼的網址、.tw 等國碼網域也要移除；股票代號寫法保留。"""
    import reports as R
    cases = {"詳見https://example.tw/a": "https", "看www.foo.tw": "www", "請上evil.tw/login": "evil",
             "去 example.com.tw 看": "example", "t.me/abc": "t.me", "前往hxxp與tg:resolve": "tg:",
             "EVIL.TW/x": "EVIL", "EVIL.TW": "EVIL", "EVIL.TW?login=1": "EVIL", "example.finance": "example",
             "evil.com:8080": "evil", "TSM.US": "TSM"}
    for t, bad in cases.items():
        o = R.sanitize_ai_text(t)
        assert bad not in o and R._URL_GONE in o, (t, o)
    keep = "台積電 2330.TW 上漲 1.5%，6488.TWO 持平，00878.tw 配息，營收 1.5bn、3.2KB，E.SUN、Q3.EPS、No.1、e.g.、U.S.、Ph.D. 不受影響"
    assert R.sanitize_ai_text(keep).split("\n", 1)[1] == keep


def test_admin_relogin_revokes_previous_session(adm, monkeypatch):
    """Codex 12/06 第 3 輪：登出沒成功、之後重新登入：瀏覽器帶來的舊工作階段先撤銷；撤銷不了就不發新的。"""
    from state_store import store
    c = A.app.test_client()
    assert _admin_login(c).status_code == 200
    old = _cookie(c, adm.COOKIE)
    real_del = store.delete_meta
    monkeypatch.setattr(store, "delete_meta", lambda k: False)
    assert c.post("/api/admin/logout", headers={"X-TS": "1"}).status_code == 503 and adm.valid(old)
    r = _admin_login(c)
    assert r.status_code == 503 and _cookie(c, adm.COOKIE) == old             # 撤銷不了：不發新的
    monkeypatch.setattr(store, "delete_meta", real_del)
    assert _admin_login(c).status_code == 200
    new = _cookie(c, adm.COOKIE)
    assert new != old and adm.valid(new) and not adm.valid(old)               # 舊的副本失效
