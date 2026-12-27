"""12/27 站主：「逆向追蹤的內容要更完整，當證據保存時才可以更加詳細」。"""
import csv
import io
import json
import time
import zipfile

import pytest

import app as app_module
import login_watch
import members
import op_confirm as oc
import op_report
import op_trace
from test_op_confirm_1227 import IP, SUB, _act, _client, _link, _page, _row, env  # noqa: F401

H = {"CF-Ray": "abc123-TPE", "CF-IPCountry": "TW", "Rndr-Id": "r-1", "Accept-Language": "zh-TW,zh;q=0.9", "X-Forwarded-For": f"9.9.9.9, {IP}",
     "Referer": "https://site.example/path?token=secret", "X-TS-Env": "tz=Asia/Taipei;scr=390x844x3;touch=5"}


def _pack(env):
    data = env["mail"][-1][3][0][1]
    z = zipfile.ZipFile(io.BytesIO(data))
    return z, {n: z.read(n) for n in z.namelist()}


def _trace(files):
    return json.loads(files["4-來源追查.json"])


def test_context_is_complete_and_has_no_secret(env):
    with app_module.app.test_request_context("/api/x?key=hidden", method="POST", headers=H):
        d = op_trace.context()
    assert d["Cloudflare 請求編號（CF-Ray）"] == "abc123-TPE" and d["主機商請求編號（Rndr-Id）"] == "r-1" and d["Cloudflare 判斷的國家"] == "TW"
    assert d["轉送鏈（X-Forwarded-For）"].endswith(IP) and d["瀏覽器回報的時區與螢幕"].startswith("tz=Asia/Taipei") and d["時間（UTC，毫秒）"].endswith("Z")
    assert d["從哪一頁送出"] == "https://site.example/path"
    assert "secret" not in json.dumps(d) and "hidden" not in json.dumps(d)
    with app_module.app.test_request_context("/", headers={"X-TS-Env": "<img src=x onerror=1>"}):
        d = op_trace.context()
    assert "瀏覽器回報的時區與螢幕" not in d and "語言" not in d, "格式不對或沒有的項目不寫"


def test_trail_only_records_owner_without_parameters(env):
    c = _client()
    c.get("/api/me?q=2330", base_url="https://localhost", headers={"CF-Connecting-IP": IP})
    c.get("/api/me?q=2317", base_url="https://localhost", headers={"CF-Connecting-IP": IP})
    app_module.app.test_client().get("/api/me", base_url="https://localhost")                       # 沒登入
    members.upsert_member("mem-x", "m@example.com", "會員")
    m = app_module.app.test_client()
    m.set_cookie(members.COOKIE, members.make_session("mem-x") if hasattr(members, "make_session") else members.sign({"sub": "mem-x", "exp": int(time.time()) + 999}), domain="localhost")
    m.get("/api/me", base_url="https://localhost")
    op_trace.flush()
    with op_trace._conn() as c2:
        rows = [dict(x) for x in c2.execute("SELECT * FROM op_trail").fetchall()]
    assert rows and {x["sub"] for x in rows} == {SUB}
    me = [x for x in op_trace.trail(SUB, 0) if x["路由"] == "/api/me"]
    assert sum(x["次數"] for x in me) >= 2 and me[0]["ip"] == IP and me[0]["登入代碼"]
    assert "2330" not in json.dumps(rows) and IP not in json.dumps(rows), "不記參數；IP 只以加密保存"


def test_failed_flush_keeps_rows(env, monkeypatch):
    c = _client()
    c.get("/api/me", base_url="https://localhost")
    op_trace.flush()
    op_trace._last["flush"] = time.time()                       # 這段時間不自動寫
    c.get("/api/me", base_url="https://localhost")
    n = len(op_trace._buf)
    real = op_trace._conn
    monkeypatch.setattr(op_trace, "_conn", lambda: (_ for _ in ()).throw(OSError()))
    with pytest.raises(OSError):
        op_trace.flush()
    assert n and len(op_trace._buf) == n
    monkeypatch.setattr(op_trace, "_conn", real)
    assert op_trace.flush() == n


def test_pack_tells_the_whole_story(env):
    c = _client()
    c.get("/api/me", base_url="https://localhost", headers={"CF-Connecting-IP": "5.6.7.8"})
    _act(c)
    _page(_link(env["mail"][0][2]), "no")
    z, f = _pack(env)
    t = _trace(f)
    assert {"0-證據報告.html", "1-說明與下一步.txt", "2-時間軸.csv", "3-原始證據.json", "4-來源追查.json", "6-請業者保存紀錄（草稿）.txt", "7-檔案雜湊值.txt"} == set(f)
    assert [x for x in t["這次登入的操作"] if "被回報" in x["事情"]] and set(t["每個 IP 的來源"]) >= {IP, "5.6.7.8"} and list(t["每個 IP 的來源"])[0] == IP
    used = t["這次登入用過的功能"]
    assert used[0]["動作"] == "寫入" and any(x["路由"] == "/api/me" and x["動作"] == "讀取" for x in used)
    assert any(x["項目"] == "裝置" for x in t["和平常比對（近 30 天）"])
    page = f["0-證據報告.html"].decode()
    for word in ("給警方調閱用", "這次登入用過哪些功能", "和平常比對", "SHA-256", "UTC", IP, _row()["id"]):
        assert word in page
    assert "<script" not in page and "http://" not in page and "src=" not in page
    rows = list(csv.reader(io.StringIO(f["2-時間軸.csv"].decode("utf-8-sig"))))
    assert any(r[1] == "使用足跡" for r in rows) and all(len(r) == len(rows[0]) for r in rows)
    assert IP in f["6-請業者保存紀錄（草稿）.txt"].decode("utf-8-sig")


def test_compare_flags_what_is_new(env):
    now, ids = int(time.time()), []
    for i, (dev, cc) in enumerate([("home", "TW")] * 4 + [("other", "RU")]):
        with app_module.app.test_request_context("/", headers={"CF-Connecting-IP": IP, "CF-IPCountry": cc}):
            ids.append(oc.create("用 Google 登入網站", "login", "ok", SUB, dev, f"s{i}"))
        oc._set(ids[-1], at=now - (5 - i) * 86400, net="n-" + dev)
    got = {x["項目"]: x for x in oc.trace(ids[-1])["和平常比對（近 30 天）"]}
    assert got["裝置"]["判讀"] == got["國家（Cloudflare 判斷）"]["判讀"] == "以前沒有出現過" and got["裝置"]["以前有紀錄"] == 4
    assert got["語言"]["判讀"] == "沒有紀錄可以比"
    known = {x["項目"]: x for x in oc.trace(ids[3])["和平常比對（近 30 天）"]}
    assert known["裝置"]["判讀"] == "以前也出現過" and known["裝置"]["以前一樣"] == 3
    first = {x["項目"]: x for x in oc.trace(ids[0])["和平常比對（近 30 天）"]}      # 事發後才出現的不算「以前」
    assert first["裝置"]["以前有紀錄"] == 0


def test_report_escapes_hostile_text(env):
    evil = "<script>alert(1)</script>"
    r = dict(id="x", at=1, kind="op", label=evil, result="ok", dev_kind=evil, answered_at=2, steps=json.dumps([[evil, True]]))
    t = {"來源 IP": evil, "瀏覽器字串": evil, "當下的線索": {evil: evil}, "這次登入的操作": [{"事情": evil}], "每個 IP 的來源": {evil: {"公開登記資料": {"結果": evil, "登記單位": [evil]}}}}
    page = op_report.html(r, {evil: "讀取失敗（X）", "程式版本": evil}, t, {})
    assert "<script" not in page and "&lt;script&gt;" in page


def test_login_before_cookie_gets_same_code_as_later_requests(env):
    from flask import Response
    resp = Response()
    tok = members.sign({"sub": SUB, "exp": int(time.time()) + 999})
    members._set_cookie(resp, members.COOKIE, tok, 999)
    assert op_trace.sess_of(resp) == op_trace.sess_code(tok) != ""
    assert op_trace.sess_of(Response()) == ""


class _R:
    def __init__(self, body=None, text="", code=200, loc=""):
        self.status_code, self._b, self.text, self.headers = code, body, text, {"Location": loc}

    def json(self):
        return self._b


def test_lookup_uses_public_registries_only(monkeypatch):
    import requests
    seen = []

    def get(url, **k):
        seen.append(url)
        assert k["allow_redirects"] is False and k["timeout"]
        if "torbulkexitlist" in url:
            return _R(text="8.8.4.4\n1.0.0.1\n")
        if "network-info" in url:
            return _R({"data": {"asns": ["3462", "x"], "prefix": "1.0.0.0/24"}})
        if "reverse-dns" in url:
            return _R({"data": {"result": ["1-0-0-1.dynamic-ip.isp.example"]}})
        if "autnum" in url:
            return _R({"name": "HINET", "remarks": [{"description": ["測試電信"]}]})
        return _R({"name": "NET", "country": "TW", "remarks": [{"description": ["測試電信公司"]}], "events": [{"eventAction": "registration", "eventDate": "2020-01-02T00:00:00Z"}],
                   "entities": [{"roles": ["abuse"], "vcardArray": ["vcard", [["email", {}, "text", "abuse@isp.example"], ["tel", {"type": "voice"}, "text", "+886 2"], ["tel", {"type": "fax"}, "text", "+886 9"]]]}]})
    monkeypatch.setattr(requests, "get", get)
    raw = {}
    got = op_trace.lookup(["1.0.0.1", "10.0.0.1", "1.0.0.2"], raw, 0)
    a = got["1.0.0.1"]
    assert a["公開登記資料"]["登記單位"] == ["測試電信公司"] and a["公開登記資料"]["聯絡電話"] == ["+886 2"] and a["公開登記資料"]["登記日期"] == "2020-01-02"
    assert a["所屬網路"]["網路編號（ASN）"] == ["AS3462 HINET（測試電信）"] and "dynamic-ip" in a["主機名稱"]["主機名稱"][0]
    assert a["Tor 出口"].startswith("是") and got["1.0.0.2"]["Tor 出口"].startswith("不在")
    assert got["10.0.0.1"] == {"公開登記資料": {"結果": "內部或保留位址，沒有公開登記資料"}}
    assert raw and all(v["SHA-256"] for v in raw.values()) and not [u for u in seen if "10.0.0.1" in u]
    assert sum("torbulkexitlist" in u for u in seen) == 1, "Tor 名單整份下載，不送出 IP"
    monkeypatch.setattr(requests, "get", lambda url, **k: (_ for _ in ()).throw(requests.Timeout()))
    bad = op_trace.lookup(["1.0.0.1"], {}, 0)["1.0.0.1"]
    assert "查詢失敗" in bad["公開登記資料"]["結果"] and "查詢失敗" in bad["Tor 出口"] and bad["主機名稱"]["主機名稱"] == ["—"]


def test_taiwan_addresses_reach_twnic(monkeypatch):
    """12/27 實測：台灣 IP 由 ARIN → APNIC → TWNIC，名單少了最後一站就查不到業者。"""
    import requests
    hop = {"https://rdap.arin.net/registry/ip/61.216.0.1": "https://rdap.apnic.net/ip/61.216.0.1", "https://rdap.apnic.net/ip/61.216.0.1": "https://twnic.rdap.apnic.net/ip/61.216.0.1"}
    monkeypatch.setattr(requests, "get", lambda url, **k: _R(code=301, loc=hop[url]) if url in hop else _R({"name": "HINET-NET", "country": "TW"}))
    assert op_trace.rdap("61.216.0.1")["網路名稱"] == "HINET-NET"
    monkeypatch.setattr(requests, "get", lambda url, **k: _R(code=301, loc="https://twnic.rdap.apnic.net.evil.example/ip/1"))
    assert "名單外" in op_trace.rdap("61.216.0.1")["結果"]


def test_lookup_stops_at_limit(monkeypatch):
    monkeypatch.setattr(op_trace, "_get", lambda url, raw, *a, **k: (None, "x", url))
    got = op_trace.lookup([f"1.0.0.{i}" for i in range(1, 9)], {}, 0)
    assert len(got) == 8 and sum("沒有查" in v["公開登記資料"]["結果"] for v in got.values()) == 8 - op_trace.LOOKUP_MAX_IPS


def test_trail_expires(env):
    _client().get("/api/me", base_url="https://localhost")
    op_trace.flush()
    oc.sweep(time.time() + oc.SRC_KEEP + 60)
    assert op_trace.trail(SUB, 0) == []
    assert login_watch._META_EVENTS


def test_evidence_is_sent_even_if_report_or_trace_breaks(env, monkeypatch):
    _act(_client())
    monkeypatch.setattr(op_report, "html", lambda *a: 1 / 0)
    monkeypatch.setattr(oc, "trace", lambda *a: 1 / 0)
    _page(_link(env["mail"][0][2]), "no")                        # 正式環境是背景工作，出錯只記錄
    assert oc.frozen(SUB) and "snapshot" in oc._parts(_row()["id"]), "追查失敗不影響凍結與證據"
    for i in range(3):
        oc.sweep(time.time() + 40000)
    _, f = _pack(env)
    assert "整理失敗" in f["0-證據報告.html"].decode() and IP in f["3-原始證據.json"].decode() and "追查失敗" in f["4-來源追查.json"].decode()
    assert _row()["pack"] == "sent"


def test_snapshot_waits_for_flush_in_progress(monkeypatch):
    """背景正在寫的那一批，讀的人要等它寫完，不可以當成沒有。"""
    import threading
    import time
    log, go = [], threading.Event()

    def slow():
        go.set()
        time.sleep(0.2)
        log.append("寫完")
        return 1
    monkeypatch.setattr(op_trace, "_flush", slow)
    th = threading.Thread(target=op_trace.flush)
    th.start()
    go.wait(2)
    monkeypatch.setattr(op_trace, "_flush", lambda: log.append("後來的") or 0)
    op_trace.flush()
    th.join()
    assert log == ["寫完", "後來的"]


def test_trail_keeps_reported_login_when_over_limit(env, monkeypatch):
    import op_confirm
    with op_trace._conn() as c:
        for i in range(12):
            c.execute("INSERT INTO op_trail (id, sub, first_at, last_at, sess, dev, net, method, route, status, hits, src_enc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (f"t{i}", "sub-lim", 1000 + i, 1000 + i, "bad" if i < 2 else "ok", "", "", "GET", "/api/me", 200, 1, op_confirm._enc({}, f"t{i}")))
    monkeypatch.setattr(op_trace, "TRAIL_MAX", 5)
    got = [x["登入代碼"] for x in op_trace.trail("sub-lim", 0, "bad")]
    assert got == ["bad", "bad", "ok", "ok", "ok"]
    assert op_trace.trail_size("sub-lim", 0)["沒有收錄（較舊、不是這次登入）"] == 7


def test_full_buffer_is_counted_and_deadline_is_hard(monkeypatch):
    import time
    import requests
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: calls.append(1))
    op_trace._tl.end = time.time() + 0.5
    try:
        assert op_trace._get("https://rdap.arin.net/registry/ip/1.1.1.1", None)[1] == "超過總時間上限，沒有查" and not calls
    finally:
        op_trace._tl.end = None
