"""2026-12-06 NEW-10：站主名單只讀環境變數 OWNER_EMAILS，原始碼不寫死；沒設定時 fail-closed。"""


def test_no_default_owner_in_source():
    import members
    assert members.DEFAULT_OWNER == ""


def test_owner_from_env_only(monkeypatch):
    import members
    monkeypatch.setenv("OWNER_EMAILS", " Boss@Example.com , second@example.com ")
    assert members.owner_emails() == {"boss@example.com", "second@example.com"}
    assert members.is_owner({"email": "BOSS@example.com"})
    assert not members.is_owner({"email": "someone@example.com"})


def test_missing_env_means_no_owner(monkeypatch):
    import members
    monkeypatch.delenv("OWNER_EMAILS", raising=False)
    assert members.owner_emails() == set()
    assert not members.is_owner({"email": "owner-default@example.test"})
    assert not members.is_owner({"email": ""})


def test_prod_selfcheck_fails_without_owner_env(monkeypatch):
    import health
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.delenv("OWNER_EMAILS", raising=False)
    for empty in (None, "", " , ,"):
        if empty is None:
            monkeypatch.delenv("OWNER_EMAILS", raising=False)
        else:
            monkeypatch.setenv("OWNER_EMAILS", empty)
        r = health._check_prod_config()
        assert r["status"] == "fail", r
        assert "OWNER_EMAILS" in r["detail"] if "detail" in r else "OWNER_EMAILS" in str(r)
    monkeypatch.setenv("OWNER_EMAILS", "boss@example.com")
    assert "OWNER_EMAILS" not in str(health._check_prod_config())


def test_selfcheck_keeps_login_wall_warning_when_owner_env_missing(monkeypatch):
    """Codex 審查：缺 OWNER_EMAILS 的失敗不可蓋掉「登入牆關閉／OWNER_FAIL_OPEN」警告。"""
    import health
    monkeypatch.setenv("RENDER", "1")
    monkeypatch.setenv("REQUIRE_LOGIN", "0")
    monkeypatch.setenv("OWNER_FAIL_OPEN", "1")
    for val in ("boss@example.com", ""):
        monkeypatch.setenv("OWNER_EMAILS", val)
        s = str(health._check_prod_config())
        assert "REQUIRE_LOGIN=0" in s and "所有訪客都是站主" in s, (val, s)
