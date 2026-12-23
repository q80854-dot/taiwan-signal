"""12/24：後台第二層密碼開啟後，站主頁面收到 401 要跳後台密碼視窗，不可顯示成「不是站主」。"""
from tests._appsrc import dashboard_part


def _fn(src, name):
    i = src.index(f"async function {name}(")
    return src[i:src.index("\n}\n", i)]


def test_members_page_guards_and_separates_401_403():
    f = _fn(dashboard_part("37-members-watchlist.js"), "loadMembersPage")
    assert "adGuard(loadMembersPage)" in f
    assert "r.status===401" in f and "adLock(" in f
    assert "r.status===403" in f and "OWNER_EMAILS" in f
    assert "會員統計載入失敗（需要站主身分登入）</div>" not in f


def test_feedback_admin_guards_401():
    f = _fn(dashboard_part("42-today-history.js"), "fbLoadAdmin")
    assert "adGuard(fbLoadAdmin)" in f and "r.status===401" in f and "載入失敗（需要站主身分）</div>" not in f


def test_lock_resumes_member_and_feedback_pages():
    s = dashboard_part("38-misc-fundamentals.js")
    i = s.index("function adLock(")
    body = s[i:s.index("\n}\n", i)]
    assert "pg==='members'?()=>loadMembersPage()" in body and "pg==='fbadmin'?()=>fbLoadAdmin()" in body
    for url in ("/api/admin/jobs", "/api/admin/deliveries?limit=60"):
        j = s.index(f"fetch('{url}'")
        seg = s[j:j + 400]
        assert "r.status===401){adLock(" in seg and "r.status===403||r.status===401" not in seg
