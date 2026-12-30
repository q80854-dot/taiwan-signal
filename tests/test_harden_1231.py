"""2026-12-31 資安加強：按鈕事件的跳脫、會員自選股檔數不查、站主帳號保護的每日檢查。"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import members
import security_selftest as T

DASH = Path(__file__).resolve().parents[1] / "templates" / "dashboard"


def test_event_attributes_do_not_use_html_only_escaping():
    """事件屬性裡的字串會先被瀏覽器還原再當程式執行，HTML 跳脫擋不住單引號；代號用 jsA，文字用 jsT。"""
    bad = []
    for f in sorted(DASH.glob("*.js")):
        for m in re.finditer(r"\bon[a-z]+=\"[^\"]*'\$\{(?:esc2?|escA|escH|v5E)\([^\"]*\"", f.read_text(encoding="utf-8")):
            bad.append(f"{f.name}: {m.group(0)[:90]}")
    assert not bad, bad


@pytest.mark.skipif(not shutil.which("node"), reason="沒有 node")
def test_jst_keeps_text_and_cannot_break_out():
    src = (DASH / "30-core.js").read_text(encoding="utf-8")
    fn = "\n".join(re.search(rf"^const {n}=.*$", src, re.M).group(0) for n in ("jsT", "escH"))
    names = ["測試股A", "O'Neil \"Q\"", "');alert(1);//", "</script><b>&amp;", "\\x27\n換行", ""]
    js = fn + """
const un=s=>s.replace(/&#39;/g,"'").replace(/&quot;/g,'"').replace(/&gt;/g,'>').replace(/&lt;/g,'<').replace(/&amp;/g,'&');
const names=%s;let hit=0;globalThis.alert=()=>{hit++;};
console.log(JSON.stringify({got:names.map(n=>{const a=jsT(n);if(/["'<>]/.test(a))throw 'raw';let r;new Function('f','f('+un(a)+')')(x=>{r=x;});return r;}),hit}));
""" % json.dumps(names)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == {"got": names, "hit": 0}


def test_member_stats_never_counts_watchlists():
    src = Path(members.__file__).read_text(encoding="utf-8")
    body = src[src.index("def member_stats("):src.index('@bp.route("/api/admin/members", methods=["GET"])')]
    assert "member_watch" not in body and "member_groups" not in body
    j = members.member_stats()
    assert "fails_24h" in j and not any(k.startswith("watch") for k in j)
    assert all("watch" not in m and "groups" not in m for m in j["members"])


def _owner(monkeypatch, **env):
    monkeypatch.setattr(members, "_in_production", lambda: True)
    for k in ("STEPUP_ENABLED", "STEPUP_ENROLL", "OWNER_SUBS", "OWNER_SAFE_EMAIL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return T.owner()


def test_owner_protection_is_checked_daily(monkeypatch):
    assert "owner" in T.NAMES
    s, d = _owner(monkeypatch)
    assert s == "warn" and "動態密碼" in d and "OWNER_SUBS" in d and "OWNER_SAFE_EMAIL" in d
    ok = dict(STEPUP_ENABLED="1", OWNER_LOGIN_TOTP="1", OWNER_SUBS="987654321", OWNER_SAFE_EMAIL="backup@example.test")
    s, d = _owner(monkeypatch, **ok)
    assert s == "ok" and "987654321" not in d and "example.test" not in d          # 只說有沒有設定，不寫出值
    s, d = _owner(monkeypatch, STEPUP_ENROLL="1", **ok)
    assert s == "warn" and "STEPUP_ENROLL" in d


IPAD = "Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1"
IPAD_DESKTOP = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15"
IPAD_HOME = "Mozilla/5.0 (iPad; CPU OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
CHROME_WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"
ANDROID_DESKTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"


def test_session_kind_ignores_harmless_changes():
    """同一台裝置切換電腦版網頁、加到主畫面、瀏覽器更新，都不可以把會員登出。"""
    import login_watch
    k = login_watch.session_kind
    assert k(IPAD) == k(IPAD_DESKTOP) == k(IPAD_HOME) == k(IPAD.replace("18", "19"))
    assert k(ANDROID) == k(ANDROID_DESKTOP) and k(CHROME_WIN) == k(CHROME_WIN.replace("143", "150"))
    assert len({k(IPAD), k(ANDROID), k(CHROME_WIN), k("python-requests/2.32"), k("")}) >= 4


def test_copied_cookie_is_refused_on_another_kind_of_device(monkeypatch):
    import time
    import app
    import members
    import scheduled_jobs
    for k, v in {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec", "OWNER_EMAILS": "owner@example.com"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda *a, **k: None)
    members.upsert_member("moved-1", "m@example.com", "甲")
    import login_watch
    tok = members.sign({"sub": "moved-1", "exp": int(time.time()) + 600, "k": login_watch.session_kind(IPAD)})

    def me(ua, t=tok):
        c = app.app.test_client()
        c.set_cookie(members.COOKIE, t, domain="localhost")
        return c.get("/api/me", headers={"User-Agent": ua}).get_json()["user"]
    assert me(IPAD) and me(IPAD_HOME)
    assert me(CHROME_WIN) is None and me("curl/8") is None
    assert me(CHROME_WIN, members.sign({"sub": "moved-1", "exp": int(time.time()) + 600})), "改版前發的登入不受影響"
