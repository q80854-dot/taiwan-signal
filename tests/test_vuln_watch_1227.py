"""2026-12-27 每日弱點比對：查得到、查不到、修好、期限與通知。全部用假的回應，不連外。"""
import os
import re

import pytest

import ops_center
import scheduled_jobs as J
import vuln_watch as V
from state_store import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T0 = 1_900_000_000
PKG = {"eco": "PyPI", "pkg": "demo-lib", "ver": "1.2.0", "scope": "prod", "imported": 1}


class Fake:
    """假的 OSV 與「已被利用」清單。"""
    def __init__(self):
        self.vulns, self.kev, self.down, self.kev_down, self.sent, self.pages = {}, [], False, False, [], False

    def __call__(self, method, url, body=None):
        self.sent.append((method, url, body))
        if self.down or (self.kev_down and url == V.KEV):
            raise OSError("down")

        class R:
            pass
        r = R()
        if url == V.KEV:
            r.content = b'{"vulnerabilities": [' + b",".join(b'{"cveID": "%s"}' % c.encode() for c in self.kev) + b"]}"
        elif url.endswith("querybatch"):
            out = []
            for q in body["queries"]:
                ids = [{"id": i} for i, d in self.vulns.items() if d["pkg"] == q["package"]["name"]]
                if self.pages and ids and "page_token" not in q:
                    out.append({"vulns": ids[:1], "next_page_token": "t"})
                else:
                    out.append({"vulns": ids[1:] if self.pages else ids} if ids else {})
            r.json = lambda: {"results": out}
        else:
            i = url.rsplit("/", 1)[1]
            d = self.vulns[i]
            r.json = lambda: {"id": i, "aliases": d.get("alias", []), "summary": "s", "database_specific": {"severity": d.get("sev", "")},
                              "affected": [{"package": {"name": d["pkg"]}, "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": d.get("fix", "1.2.5")}]}]}]}
        return r


@pytest.fixture()
def osv(monkeypatch):
    f = Fake()
    monkeypatch.setattr(V, "_http", f)
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG)], [], []))
    _clean()
    yield f
    _clean()


def _clean():
    store.set_meta(V.META, None)
    with V._conn() as c:
        c.execute("DELETE FROM vuln_item")
        c.execute("DELETE FROM notice_log WHERE k LIKE ?", ("alert:vuln%",))


def test_inventory_is_what_is_really_installed():
    items, _skip, part = V.inventory()
    assert part == []
    names = {(x["eco"], x["pkg"].lower()): x for x in items}
    assert names[("PyPI", "flask")]["scope"] == "prod" and names[("PyPI", "flask")]["imported"] == 1
    assert ("npm", "chart.js") in names and names[("npm", "chart.js")]["scope"] == "web"
    assert ("GitHub Actions", "actions/checkout") in names and names[("npm", "playwright")]["scope"] == "ci"
    assert all(re.match(r"\d", x["ver"]) for x in items) and V.digest(items) == V.digest(list(reversed(items)))


def test_only_name_and_version_leave_the_server(osv):
    V.run(T0)
    m, url, body = osv.sent[0]
    assert (m, url) == ("POST", V.OSV + "querybatch")
    assert body == {"queries": [{"package": {"ecosystem": "PyPI", "name": "demo-lib"}, "version": "1.2.0"}]}
    assert len(osv.sent) == 1, "沒有弱點就不必查明細與已被利用清單"


def test_nothing_found_is_shown_with_date_and_count(osv):
    assert V.run(T0)["ok"] and V.summary(T0)["items"] == [] and V.summary(T0)["n"] == 1


def test_same_problem_under_two_ids_is_one_item(osv):
    osv.vulns = {"PYSEC-1": {"pkg": "demo-lib", "alias": ["CVE-2030-1"]}, "GHSA-a": {"pkg": "demo-lib", "alias": ["CVE-2030-1"], "sev": "HIGH"}}
    V.run(T0)
    r = V.open_items(T0)
    assert [(x["id"], x["sev"], x["fixed_in"], x["kev"]) for x in r] == [("GHSA-a", "HIGH", "1.2.5", 0)]
    assert r[0]["due"] == T0 + 7 * 86400


def test_exploited_is_due_today(osv):
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "alias": ["CVE-2030-1"], "sev": "LOW"}}
    osv.kev = ["CVE-2030-1"]
    V.run(T0)
    assert V.open_items(T0)[0]["due"] == T0 + 86400 and "已有人實際利用" in V.alerts(T0)[0][1]


def test_unreadable_exploited_list_is_never_called_exploited(osv):
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "alias": ["CVE-2030-1"], "sev": "HIGH"}}
    osv.kev_down = True
    r = V.run(T0)
    x, t = V.open_items(T0)[0], V.alerts(T0)[0][1]
    assert r["kev_ok"] is False and x["kev"] == 2 and "利用情況未確認" in t and "已有人" not in t
    assert x["due"] == T0 + 7 * 86400, "清單讀不到時不縮短期限，免得舊的弱點一夜之間變成逾期"
    assert "已被利用清單" in V.summary(T0)["part"]
    osv.kev_down, osv.kev = False, ["CVE-2030-1"]
    V.run(T0 + 86400)
    assert V.open_items(T0)[0]["kev"] == 1
    osv.kev_down = True
    V.run(T0 + 2 * 86400)
    assert V.open_items(T0)[0]["kev"] == 1, "確認過的不會因為這次讀不到就變成未確認"


def test_panel_wording_for_unconfirmed():
    js = open(os.path.join(ROOT, "templates", "dashboard", "40i-security-learn.js"), encoding="utf-8").read()
    assert "x.kev===1?'・已有人實際利用':x.kev===2?'・利用情況未確認'" in js


def test_unreadable_inventory_does_not_close_items(osv, monkeypatch):
    act = {"eco": "GitHub Actions", "pkg": "a/b", "ver": "1.0.0", "scope": "ci", "imported": 0}
    osv.vulns = {"GHSA-a": {"pkg": "a/b"}, "GHSA-b": {"pkg": "demo-lib"}}
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG), act], [], []))
    V.run(T0)
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG, ver="1.2.5")], [], ["ci"]))
    osv.vulns = {}
    r = V.run(T0 + 86400)
    assert [x["id"] for x in V.open_items(T0)] == ["GHSA-a"], "讀得到的照常結案，讀不到的保留"
    assert r["part"] == ["測試與建置"] and V.control()["status"] == "unverified"
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG, ver="1.2.5")], ["a/b"], []))
    V.run(T0 + 2 * 86400)
    assert len(V.open_items(T0)) == 1, "這次看不出版本的也不結案"
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG, ver="1.2.5")], [], []))
    V.run(T0 + 3 * 86400)
    assert V.open_items(T0) == []


@pytest.mark.parametrize("name,text,scope", [("package-lock.json", "{壞掉", "ci"), ("package-lock.json", "", "ci"), ("app.py", "", "web"), ("tests.yml", "", "ci")])
def test_each_unreadable_source_is_reported(monkeypatch, name, text, scope):
    real = V._read
    monkeypatch.setattr(V, "_read", lambda *p: text if p[-1] == name else real(*p))
    assert V.inventory()[2] == [scope]


def test_missing_workflow_folder_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(V, "ROOT", str(tmp_path))
    assert V.inventory()[2] == ["ci", "web"]


@pytest.mark.parametrize("scope,imported,sev,kev,days", [("prod", 1, "HIGH", 0, 7), ("prod", 0, "CRITICAL", 0, 30), ("prod", 1, "LOW", 0, 30),
                                                        ("prod", 1, "", 0, 7), ("prod", 0, "LOW", 2, 30), ("ci", 0, "CRITICAL", 1, 30), ("web", 1, "MODERATE", 1, 1)])
def test_deadlines(scope, imported, sev, kev, days):
    assert V.due_days({"scope": scope, "imported": imported, "sev": sev, "kev": kev}) == days


def test_failure_keeps_last_success_and_never_says_zero(osv):
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "sev": "HIGH"}}
    V.run(T0)
    osv.down = True
    for i in range(1, 4):
        r = V.run(T0 + i * 86400)
    assert r["ok"] is False and r["ok_at"] == T0 and r["miss"] == 3
    s = V.summary(T0 + 3 * 86400)
    assert not s["ok"] and len(s["items"]) == 1, "查不到時舊的弱點不可消失"
    assert any("連續 3 次沒查到" in t for _, t in V.alerts(T0 + 3 * 86400))


def test_half_answer_is_a_failure(osv, monkeypatch):
    real = osv.__call__

    def short(m, u, b=None):
        r = real(m, u, b)
        if u.endswith("querybatch"):
            r.json = lambda: {"results": []}
        return r
    monkeypatch.setattr(V, "_http", short)
    assert V.run(T0)["ok"] is False


def test_paged_answer_is_followed(osv):
    osv.pages = True
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib"}, "GHSA-b": {"pkg": "demo-lib"}}
    assert V.run(T0)["ok"] and {x["id"] for x in V.open_items(T0)} == {"GHSA-a", "GHSA-b"}


def test_fixed_after_upgrade_closes_and_first_seen_is_kept(osv, monkeypatch):
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "sev": "HIGH"}}
    V.run(T0)
    V.run(T0 + 86400)
    assert V.open_items(T0 + 86400)[0]["first_seen"] == T0
    monkeypatch.setattr(V, "inventory", lambda: ([dict(PKG, ver="1.2.5")], [], []))
    assert V.changed()
    osv.vulns = {}
    V.run(T0 + 2 * 86400)
    assert V.open_items(T0) == [] and V.closed_between(T0, T0 + 3 * 86400) == 1 and not V.changed()


def test_control_row(osv):
    assert V.control()["status"] == "unverified"
    V.run()
    assert V.control()["status"] == "on"
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "sev": "HIGH"}}
    V.run(T0 - 10 ** 9)
    with V._conn() as c:
        c.execute("UPDATE vuln_item SET first_seen = 1")
    V.run()
    c = V.control()
    assert c["status"] == "off" and c["zh"] == "有逾期"
    row = next(x for x in ops_center.security_controls() if x["key"] == "ci_scan")
    assert row["zh"] == "有逾期"


def test_job_notifies_each_item_once(osv, monkeypatch):
    sent = []
    monkeypatch.setattr(J, "_notify_owner", lambda m, lv="info", private=False: sent.append((m, private)) or True)
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "sev": "HIGH"}, "GHSA-b": {"pkg": "demo-lib", "sev": "LOW"}}
    J.job_vuln_watch()
    J.job_vuln_watch()
    assert len(sent) == 1 and sent[0][1] is True and "GHSA-a" in sent[0][0] and "GHSA-b" not in sent[0][0]


def test_undelivered_alert_is_retried(osv, monkeypatch):
    sent = []
    monkeypatch.setattr(J, "_notify_owner", lambda *a, **k: sent.append(a) and False)
    osv.vulns = {"GHSA-a": {"pkg": "demo-lib", "sev": "HIGH"}}
    J.job_vuln_watch()
    J.job_vuln_watch()
    assert len(sent) == 2


def test_dependabot_groups_and_never_merges():
    yaml = pytest.importorskip("yaml")
    d = yaml.safe_load(open(os.path.join(ROOT, ".github", "dependabot.yml"), encoding="utf-8"))
    u = {x["package-ecosystem"]: x for x in d["updates"]}
    assert set(u) == {"pip", "github-actions", "npm"} and u["pip"]["schedule"]["interval"] == "daily"
    g = u["pip"]["groups"]
    assert g["security"]["applies-to"] == "security-updates" and list(g)[-1] == "other"
    assert "anthropic" in g["ai-http"]["patterns"] and "pydantic*" in g["ai-http"]["patterns"]
