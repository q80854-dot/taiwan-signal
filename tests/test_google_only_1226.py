"""12/26 站主要求：一定要用 Google 帳號登入（不能從別的管道繞過）、登入前先同意隱私與 cookie 的使用、
防止資料被整批抓走或拿去訓練 AI。這裡驗證伺服器端的每一道關卡。"""
import os
import time
import uuid

import pytest

import admin_auth
import app as app_module
import members
import protect
import usage_watch
H = {"X-TS": "1"}
_PARTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "templates", "dashboard")


def _part(name):
    with open(os.path.join(_PARTS, name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture()
def cl(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.delenv("OWNER_SUBS", raising=False)
    members._ready["ok"] = False
    app_module.app.config["TESTING"] = True
    app_module._RATE.clear()
    protect.clear_cache()
    usage_watch.reset()
    yield app_module.app.test_client()
    protect.clear_cache()
    usage_watch.reset()


def _as(c, sub, email):
    members.upsert_member(sub, email, "測試者")
    c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))


def _member(c):
    s = "m" + uuid.uuid4().hex[:10]
    _as(c, s, s + "@example.com")
    return s


# ── 一、通過登入牆的唯一方式是 Google 會員登入 ─────────────────────────────

def test_admin_password_session_alone_does_not_pass_login_wall(cl, monkeypatch):
    """原本：沒有會員登入、但後台密碼 cookie 還有效時也放行（Google 登出後還能繼續用）。"""
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    monkeypatch.setattr(admin_auth, "authed", lambda: True)
    r = cl.get("/api/state")
    assert r.status_code == 401 and r.get_json()["login_required"] is True
    with app_module.app.test_request_context("/api/market", method="GET"):
        assert members.gate().status_code == 401


def test_logout_also_ends_admin_session(cl, monkeypatch):
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    seen = {"one": [], "all": 0}
    monkeypatch.setattr(admin_auth, "revoke", lambda tok: seen["one"].append(tok))
    monkeypatch.setattr(admin_auth, "revoke_all", lambda: seen.__setitem__("all", seen["all"] + 1) or True)
    _member(cl)
    cl.set_cookie(admin_auth.COOKIE, "tok-abc")
    r = cl.post("/auth/logout", headers=H)
    assert r.status_code == 200 and seen["one"] == ["tok-abc"] and seen["all"] == 0
    cleared = [h for h in r.headers.getlist("Set-Cookie") if h.startswith(admin_auth.COOKIE + "=")]
    assert cleared and ("Max-Age=0" in cleared[0] or "1970" in cleared[0])


def test_logout_all_revokes_every_admin_session_only_for_owner(cl, monkeypatch):
    monkeypatch.setattr(admin_auth, "REQUIRED", True)
    seen = {"one": [], "all": 0}
    monkeypatch.setattr(admin_auth, "revoke", lambda tok: seen["one"].append(tok))
    monkeypatch.setattr(admin_auth, "revoke_all", lambda: seen.__setitem__("all", seen["all"] + 1) or True)
    _member(cl)
    assert cl.post("/auth/logout_all", headers=H).status_code == 200
    assert seen["all"] == 0                                     # 一般會員登出所有裝置：不動別人的後台登入
    _as(cl, "boss" + uuid.uuid4().hex[:6], "boss@example.com")
    assert cl.post("/auth/logout_all", headers=H).status_code == 200
    assert seen["all"] == 1


# ── 二、站主綁定 Google 帳號編號（選用）────────────────────────────────

def test_owner_subs_binding(monkeypatch):
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.delenv("OWNER_SUBS", raising=False)
    assert members.owner_subs() is None
    assert members.is_owner({"email": "boss@example.com", "sub": "999"}) is True         # 沒設定：維持只比對信箱
    monkeypatch.setenv("OWNER_SUBS", "104857600123456789012, 111111")
    assert members.owner_subs() == {"104857600123456789012", "111111"}
    assert members.is_owner({"email": "boss@example.com", "sub": "104857600123456789012"}) is True
    assert members.is_owner({"email": "boss@example.com", "sub": "999999"}) is False      # 信箱對、編號不對
    assert members.is_owner({"email": "boss@example.com"}) is False                       # 沒有編號
    assert members.is_owner({"email": "x@example.com", "sub": "111111"}) is False         # 編號對、信箱不對
    monkeypatch.setenv("OWNER_SUBS", "boss@example.com")                                  # 填錯（不是純數字）
    assert members.owner_subs() == set()
    assert members.is_owner({"email": "boss@example.com", "sub": "111111"}) is False      # 不退回只比對信箱


def test_health_flags_bad_owner_subs_and_dead_switches(monkeypatch):
    import health
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    monkeypatch.setenv("OWNER_SUBS", "not-a-number")
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    c = health._check_prod_config()
    s = str(c)
    assert "OWNER_SUBS 格式不正確" in s and "REQUIRE_LOGIN=0" in s and "已不生效" in s
    monkeypatch.delenv("OWNER_SUBS")
    monkeypatch.delenv("REQUIRE_LOGIN")
    assert "OWNER_SUBS" not in str(health._check_prod_config())


# ── 三、先同意才前往 Google ──────────────────────────────────────

def test_callback_requires_consent_marker(cl, monkeypatch):
    """登入流程不是從「已勾選同意目前版本」開始的（自己拼網址、登入途中條款改版）→ 不發登入 cookie。"""
    class _R:
        status_code = 200

        def json(self):
            return {"id_token": "x"}
    sub = "c" + uuid.uuid4().hex[:10]
    monkeypatch.setattr(members, "auth_rate_ok", lambda: True)
    monkeypatch.setattr(members.requests, "post", lambda *a, **k: _R())
    monkeypatch.setattr(members, "verify_id_token", lambda tok, n: {"sub": sub, "name": "己", "email": sub + "@example.com"})
    for marker, want in ((None, "/?login=consent"), ("2026-12-03", "/?login=consent"), (members.TERMS_VERSION, "/?login=ok")):
        d = {"s": "st1", "n": "nn", "exp": int(time.time()) + 600}
        if marker:
            d["c"] = marker
        with app_module.app.test_request_context(
                "/auth/callback?state=st1&code=c1", headers={"Cookie": f"{members.OAUTH_COOKIE}={members.sign(d)}"}):
            resp = members.auth_callback()
        got = [h for h in resp.headers.getlist("Set-Cookie") if h.startswith(members.COOKIE + "=")]
        assert resp.headers["Location"].endswith(want), (marker, resp.headers["Location"])
        assert bool(got) == (want == "/?login=ok"), marker


def test_frontend_login_entries_all_go_through_consent():
    lw, con = _part("37-members-watchlist.js"), _part("37a-login-consent.js")
    assert "location.href='/auth/google'" not in lw and "location.href=\\'/auth/google\\'" not in lw
    assert "location.href='/auth/google'" not in _part("38-misc-fundamentals.js")
    assert "if(!window._lwAgreed){loginConsent(" in lw and "location.href=loginUrl()" in lw
    assert "consent:'登入前請先確認" in lw
    assert "'?consent='+encodeURIComponent(v)" in con and 'id="lgc-ck"' in con and "go.disabled=!ck.checked" in con
    assert 'id="lgc-go" disabled' in con                       # 預設不能按，勾選後才能前往
    for must in ("取得的資料", "使用的 cookie", "誰看得到", "使用規範", "不得用於訓練 AI 模型"):
        assert must in con, must
    assert 'id="lp-trust"' in lw and "帳號、隱私與 cookie" in lw
    assert "登入即表示你同意" not in lw                          # 不再用「登入即同意」


def test_terms_and_privacy_updated(cl):
    assert members.TERMS_VERSION == "2026-12-26"
    t = cl.get("/terms").get_data(as_text=True)
    p = cl.get("/privacy").get_data(as_text=True)
    assert "2026-12-26" in t and "2026-12-26" in p
    assert "訓練、微調或評測人工智慧模型" in t and "不得轉載、轉售" in t and "沒有其他登入方式" in t
    assert "用量統計" in p and "不記你看了哪些股票" in p
    # 資料來源與授權：開放資料授權條款要求顯名、FRED API 條款要求指定聲明＋條款連結＋在自家條款載明使用者受其拘束
    for must in ("政府資料開放授權條款", "臺灣集中保管結算所", "行政院人事行政總處",
                 "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis.",
                 "fred.stlouisfed.org/docs/api/terms_of_use.html", "同意受", "Powered by", "CoinGecko"):
        assert must in t, must


# ── 四、AI 爬蟲與資料探勘保留宣告 ───────────────────────────────────

def test_declared_ai_bots_get_nothing_but_robots(cl):
    for ua in ("Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2; +https://openai.com/gptbot)",
               "Mozilla/5.0 (compatible; ClaudeBot/1.0; +claudebot@anthropic.com)", "CCBot/2.0 (https://commoncrawl.org/faq/)",
               "Mozilla/5.0 (compatible; PerplexityBot/1.0)", "Mozilla/5.0 (compatible; Bytespider; spider-feedback@bytedance.com)",
               "meta-externalagent/1.1", "mozilla/5.0 (compatible; gptbot/1.0)"):
        for path in ("/", "/api/public/summary", "/api/public/pulse", "/privacy", "/sitemap.xml", "/auth/google"):
            r = cl.get(path, headers={"User-Agent": ua})
            assert r.status_code == 403, (ua, path, r.status_code)
        assert cl.get("/robots.txt", headers={"User-Agent": ua}).status_code == 200
        assert cl.get("/.well-known/tdmrep.json", headers={"User-Agent": ua}).status_code == 200
    n0 = protect.STATS["ai_bot"]
    for ua in ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
               "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
               "Mozilla/5.0 (compatible; bingbot/2.0; +http://www.bing.com/bingbot.htm)", ""):
        assert cl.get("/", headers={"User-Agent": ua}).status_code == 200, ua
        assert cl.get("/api/public/pulse", headers={"User-Agent": ua}).status_code != 403, ua
    assert protect.STATS["ai_bot"] == n0                        # 一般瀏覽器與搜尋引擎不受影響


def test_robots_tdm_and_headers(cl):
    rb = cl.get("/robots.txt").get_data(as_text=True)
    for name in (*protect.AI_BOTS, *protect.AI_ROBOTS_ONLY):
        assert f"User-agent: {name}\n" in rb, name
    ai_block, rest = rb.split("User-agent: *", 1)
    assert ai_block.rstrip().endswith("Disallow: /")            # AI 爬蟲：全站不允許
    assert "Disallow: /api/" in rest and "Disallow: /auth/" in rest and "Allow: /" in rest and "Sitemap:" in rest
    j = cl.get("/.well-known/tdmrep.json").get_json()
    assert j == [{"location": "/", "tdm-reservation": 1}]
    r = cl.get("/")
    assert r.headers["tdm-reservation"] == "1" and "noai" in r.headers["X-Robots-Tag"]
    assert "noindex" not in r.headers["X-Robots-Tag"]           # 公開首頁仍可被搜尋引擎收錄
    a = cl.get("/api/public/pulse")
    assert "noindex" in a.headers["X-Robots-Tag"] and "noai" in a.headers["X-Robots-Tag"] and a.headers["tdm-reservation"] == "1"


# ── 五、每個帳號的用量偵測 ──────────────────────────────────────

def test_usage_watch_counts_distinct_codes_and_limits(monkeypatch):
    usage_watch.reset()
    fired = []
    monkeypatch.setattr(usage_watch, "_alert", lambda sub, n, limited: fired.append((sub, n, limited)))
    monkeypatch.setenv("USAGE_WARN_CODES", "50")
    monkeypatch.setenv("USAGE_LIMIT_CODES", "60")
    for i in range(49):
        assert usage_watch.note("u1", f"{1000 + i}") is True
    assert usage_watch.note("u1", "1000") is True and usage_watch.note("u1", None) is True       # 重複的、非個股的請求不加檔數
    assert usage_watch.flagged() == [] and fired == []
    assert usage_watch.note("u1", "1049") is True                                                # 第 50 檔：提醒一次
    assert fired == [("u1", 50, False)]
    for i in range(50, 60):
        assert usage_watch.note("u1", f"{1000 + i}") is True
    assert usage_watch.note("u1", "9999") is False and usage_watch.note("u1", "9998") is False   # 第 61 檔起：新的個股擋下
    assert usage_watch.note("u1", "1005") is True and usage_watch.note("u1", None) is True       # 已查過的、非個股的照常
    assert fired == [("u1", 50, False), ("u1", 60, True)]                                        # 達上限只通知一次
    f = usage_watch.flagged()
    assert len(f) == 1 and f[0]["codes"] == 60 and f[0]["limited"] is True and set(f[0]) == {"sub", "codes", "req", "limited", "released"}
    assert usage_watch.note("u2", "2330") is True                                                # 別的帳號不受影響
    assert usage_watch.release("u1") is True and usage_watch.note("u1", "9999") is True          # 站主解除後當天不再限制
    assert usage_watch.release("nobody") is False
    usage_watch.reset()


def test_usage_watch_keeps_no_readable_codes_and_resets_daily(monkeypatch):
    usage_watch.reset()
    usage_watch.note("u1", "2330")
    usage_watch.note("u1", "2330.TW".split(".")[0])
    st = usage_watch._state
    assert len(st["subs"]["u1"]["codes"]) == 1
    # 只留雜湊值；逐一比對值，不用子字串（64 位元雜湊的數字裡偶爾會剛好出現 2330）
    assert all(isinstance(x, int) and x != 2330 for x in st["subs"]["u1"]["codes"]) and "'2330'" not in repr(st["subs"])
    assert "2330" not in repr(usage_watch.summary()) and "2330" not in repr(usage_watch.flagged())
    k0 = st["key"]
    monkeypatch.setattr(usage_watch, "_today", lambda: "2099-01-01")
    usage_watch.note("u9", None)
    assert "u1" not in st["subs"] and st["key"] != k0                                            # 換日：整張表與金鑰都丟掉
    usage_watch.reset()


def test_usage_limit_env_bounds(monkeypatch):
    monkeypatch.setenv("USAGE_WARN_CODES", "abc")
    assert usage_watch.warn_codes() == 400
    monkeypatch.setenv("USAGE_WARN_CODES", "500")
    monkeypatch.setenv("USAGE_LIMIT_CODES", "100")
    assert usage_watch.limit_codes() == 500                    # 上限不會低於提醒門檻
    monkeypatch.setenv("USAGE_LIMIT_CODES", "0")
    assert usage_watch.limit_codes() == 0                      # 0＝只提醒、不自動限制


def test_gate_applies_usage_limit_to_members_not_owner(cl, monkeypatch):
    monkeypatch.setattr(usage_watch, "_alert", lambda *a, **k: None)
    monkeypatch.setenv("USAGE_WARN_CODES", "50")
    monkeypatch.setenv("USAGE_LIMIT_CODES", "50")
    sub = _member(cl)
    for i in range(50):
        usage_watch.note(sub, f"{3000 + i}")
    from flask import request
    ck = {"Cookie": f"{members.COOKIE}={members.sign({'sub': sub, 'exp': int(time.time()) + 600})}"}
    with app_module.app.test_request_context("/api/quote/9999", method="GET", headers=ck):
        request.view_args = {"code": "9999"}
        r = members.gate()
        assert r is not None and r.status_code == 429 and r.get_json()["usage_limited"] is True
        request.view_args = {"code": "3001"}
        assert members.gate() is None                           # 已查過的照常
    with app_module.app.test_request_context("/api/state", method="GET", headers=ck):
        assert members.gate() is None                           # 不是查個股的端點不受影響
    boss = "boss" + uuid.uuid4().hex[:6]
    members.upsert_member(boss, "boss@example.com", "站主")
    for i in range(80):
        with app_module.app.test_request_context(
                f"/api/quote/{4000 + i}", method="GET",
                headers={"Cookie": f"{members.COOKIE}={members.sign({'sub': boss, 'exp': int(time.time()) + 600})}"}):
            request.view_args = {"code": str(4000 + i)}
            assert members.gate() is None                       # 站主不計、不限
    assert boss not in usage_watch._state["subs"]


def test_security_panel_exposes_usage_counts_only(monkeypatch):
    import security_center
    usage_watch.reset()
    monkeypatch.setattr(usage_watch, "_alert", lambda *a, **k: None)
    monkeypatch.setenv("USAGE_WARN_CODES", "50")
    monkeypatch.setenv("USAGE_LIMIT_CODES", "50")
    for i in range(51):
        usage_watch.note("uX", f"{5000 + i}")
    monkeypatch.setattr(members, "get_member", lambda s: {"sub": s, "name": "某會員", "email": "m@example.com"})
    snap = security_center.snapshot()
    u = snap["usage"]
    assert u["warn"] == 50 and u["limit"] == 50 and len(u["flagged"]) == 1
    row = u["flagged"][0]
    assert set(row) == {"id", "name", "email", "codes", "req", "limited", "released"} and row["codes"] == 50 and row["limited"] is True
    assert not any(str(5000 + i) in repr(snap["usage"]) for i in range(51))                      # 看不到查了哪些股票
    assert any("達到上限" in i["text"] for i in snap["issues"])
    assert snap["ai_bots"]["names"] == len(protect.AI_BOTS) and "owner_bind" in snap
    with pytest.raises(ValueError):
        security_center.act("usage_release")
    monkeypatch.setattr(security_center, "_notify", lambda t: None)
    monkeypatch.setattr(security_center, "_log", lambda *a, **k: None)
    assert security_center.act("usage_release", target="uX")["ok"] is True
    assert usage_watch.note("uX", "9999") is True
    usage_watch.reset()
