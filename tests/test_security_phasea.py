"""Phase A 資安硬化（2026-11-09，依第二階段審查第八部分開發順序）。

鎖定三項查證屬實的 fail-open / 可偽造問題的修正：
1) gate() 認證例外時 fail-closed（受保護 /api/ → 503，不再無聲放行）。
2) _ip() 取 X-Forwarded-For 最右段（可信代理附上），不取可偽造的最左段。
3) viewer_is_owner 單人模式可用 OWNER_FAIL_OPEN=0 改為 fail-closed。
"""
import members
import app as app_module


def test_ip_uses_rightmost_xff_not_leftmost():
    with app_module.app.test_request_context(headers={"X-Forwarded-For": "1.1.1.1, 2.2.2.2, 9.9.9.9"}):
        assert members._ip() == "9.9.9.9"          # 最右段（可信代理附上）
    # CF-Connecting-IP 優先
    with app_module.app.test_request_context(headers={"CF-Connecting-IP": "8.8.8.8",
                                                       "X-Forwarded-For": "1.1.1.1"}):
        assert members._ip() == "8.8.8.8"


def test_owner_fail_closed_opt_in(monkeypatch):
    # 未設定登入（enabled()=False）→ 預設 OWNER_FAIL_OPEN 未設＝視為站主（維持現狀、不鎖人）
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("OWNER_FAIL_OPEN", raising=False)
    members._ready["ok"] = False
    assert members.viewer_is_owner() is True
    # 明確設 OWNER_FAIL_OPEN=0 → fail-closed（非站主）
    monkeypatch.setenv("OWNER_FAIL_OPEN", "0")
    assert members.viewer_is_owner() is False


def test_gate_fail_closed_on_auth_exception(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    monkeypatch.delenv("OWNER_FAIL_OPEN", raising=False)
    members._ready["ok"] = False

    def _boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(members, "current_member", _boom)

    with app_module.app.test_request_context("/api/settings", method="GET"):
        resp = members.gate()
    assert resp is not None                          # 不再 fail-open（原為 None=放行）
    assert resp.status_code == 503                    # 受保護 API 擋下


def test_gate_fail_closed_allows_open_paths(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "secret-for-test")
    monkeypatch.setenv("REQUIRE_LOGIN", "1")
    members._ready["ok"] = False
    monkeypatch.setattr(members, "current_member", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    # 開放路徑（/api/me）即使例外也不應擋（靜態/公開不受影響）
    with app_module.app.test_request_context("/api/me", method="GET"):
        resp = members.gate()
    assert resp is None


# ───────── 2026-11-28 全站資安稽核：正式環境登入設定意外遺失時 fail-closed ─────────
def _clear_login(mp):
    mp.delenv("GOOGLE_CLIENT_ID", raising=False)
    mp.delenv("GOOGLE_CLIENT_SECRET", raising=False)
    mp.delenv("OWNER_FAIL_OPEN", raising=False)
    mp.delenv("REQUIRE_LOGIN", raising=False)
    members._ready["ok"] = False


def test_prod_login_missing_owner_fail_closed(monkeypatch):
    # 正式環境（RENDER 存在）＋Google 登入偵測不到＋未明確關登入 → 站主判定 fail-closed
    _clear_login(monkeypatch)
    monkeypatch.setenv("RENDER", "true")
    assert members.login_misconfigured_in_prod() is True
    assert members.viewer_is_owner() is False            # 不再把「沒設定」當成「所有人都是站主」


def test_prod_login_missing_gate_blocks_protected(monkeypatch):
    _clear_login(monkeypatch)
    monkeypatch.setenv("RENDER_SERVICE_ID", "srv-xxx")
    with app_module.app.test_request_context("/api/learning/models", method="GET"):
        resp = members.gate()
    assert resp is not None and resp.status_code == 503   # 後台端點被擋下，不對外全開
    # 開放路徑仍可用（方便診斷與還原設定）
    with app_module.app.test_request_context("/api/me", method="GET"):
        assert members.gate() is None


def test_local_single_user_unchanged(monkeypatch):
    # 本機／單人研究環境（無 RENDER）：維持現狀＝視為站主、不設牆，不鎖人
    _clear_login(monkeypatch)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    assert members.login_misconfigured_in_prod() is False
    assert members.viewer_is_owner() is True
    with app_module.app.test_request_context("/api/learning/models", method="GET"):
        assert members.gate() is None


def test_prod_login_off_switch_no_longer_honoured(monkeypatch):
    """12/26 站主要求「一定要用 Google 登入，不能從別的管道繞過」：正式環境不再有「刻意關登入」這個例外。
    原本：REQUIRE_LOGIN=0 在正式環境會關掉登入牆（一般讀取全開），再加 OWNER_FAIL_OPEN=1 就人人都是站主。
    現在：正式環境沒有登入設定＝設定遺失，受保護的 API 一律 503；兩個開關都不生效。"""
    _clear_login(monkeypatch)
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setenv("OWNER_FAIL_OPEN", "1")
    assert members.login_wall_off() is False
    assert members.login_misconfigured_in_prod() is True
    for path in ("/api/market", "/api/learning/models"):
        with app_module.app.test_request_context(path, method="GET"):
            assert members.gate().status_code == 503, path
            assert members.viewer_is_owner() is False


def test_app_env_production_counts_as_production(monkeypatch):
    """12/26：搬到 Render 以外的平台時，設 APP_ENV=production 就比照正式環境（原本只看 RENDER，換平台會被當成本機單人模式、全開）。"""
    _clear_login(monkeypatch)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    assert members._in_production() is False
    monkeypatch.setenv("APP_ENV", "production")
    assert members._in_production() is True and members.login_misconfigured_in_prod() is True
    with app_module.app.test_request_context("/api/market", method="GET"):
        assert members.gate().status_code == 503


def test_local_login_off_switch_still_works(monkeypatch):
    """本機與測試環境照舊：REQUIRE_LOGIN=0 可以關掉登入牆（單人研究用）。"""
    _clear_login(monkeypatch)
    monkeypatch.delenv("RENDER", raising=False)
    monkeypatch.delenv("RENDER_SERVICE_ID", raising=False)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    assert members.login_wall_off() is True
    with app_module.app.test_request_context("/api/market", method="GET"):
        assert members.gate() is None
