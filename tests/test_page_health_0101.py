"""畫面錯誤與載入秒數：只有站主能送、能看；格式不對的丟掉；不留原文；讀不到時不蓋掉舊紀錄。"""
import json
import subprocess

import pytest

import page_health as ph
import page_use as pu
from state_store import store
from tests._appsrc import dashboard_part
from tests.test_page_use_1229 import H, _as, cl  # noqa: F401

U = "/api/admin/page_health"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(ph, "_wait", {})
    store.set_meta(ph.META, {})
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr("freshness.now_tpe", lambda: datetime(2026, 12, 29, 9, 0, tzinfo=timezone(timedelta(hours=8))))
    yield
    store.set_meta(ph.META, {})


def err(**kw):
    return {**{"name": "TypeError", "at": "main.js:12:34", "page": "radar"}, **kw}


def test_only_the_owner_sends_and_reads(cl):  # noqa: F811
    assert cl.post(U, json={"errs": [err()]}, headers=H).status_code in (401, 403)
    _as(cl)
    assert cl.post(U, json={"errs": [err()]}, headers=H).status_code == 403 and cl.get(U).status_code == 403
    _as(cl, True)
    assert cl.post(U, json={"errs": [err()]}).status_code == 403, "沒有自家標頭"
    assert cl.post(U, json={"errs": [err(), err()], "ttfb": 200, "lcp": 900, "dev": "phone"}, headers=H).status_code == 200
    d = cl.get(U).get_json()
    assert d["errs"] == [{"name": "TypeError", "at": "main.js:12:34", "page": "radar", "n": 2, "day": "2026-12-29"}]
    assert d["loads"] == [{"dev": "phone", "n": 1, "p50": 900, "p75": 900, "ttfb": 200}]


@pytest.mark.parametrize("bad", [err(page="2330"), err(name="讀取 2330 失敗"), err(at="https://x/?q=2330:1:2"), err(at="2330.js:1:1"), err(name=None), "x", None])
def test_anything_that_is_not_a_plain_code_position_is_dropped(bad):
    assert ph.add({"errs": [bad]}) is False and ph._wait == {}


@pytest.mark.parametrize("bad", [{"ttfb": 900, "lcp": 200, "dev": "phone"}, {"ttfb": 1, "lcp": 10**6, "dev": "phone"}, {"ttfb": 1, "lcp": 2, "dev": "x"}, {"ttfb": True, "lcp": 2, "dev": "phone"},
                                 {"lcp": 2, "dev": "phone"}, {"errs": 5}, {}])
def test_unreasonable_times_are_dropped(bad):
    assert ph.add(bad) is False


def test_limits_percentiles_and_storage():
    for i in range(150):
        ph.add({"ttfb": 1, "lcp": 1000 + i, "dev": "desktop"})
    for i in range(60):
        ph.add({"errs": [err(at=f"a.js:{i}:1")]})
    ph.flush()
    d = store.get_meta(ph.META)["2026-12-29"]
    assert len(d["load"]["desktop"]) == 100 and len(d["err"]) == 40 and ph._wait == {}
    v = ph.view()
    assert v["loads"][0]["p50"] == 1100 and v["loads"][0]["p75"] == 1125 and len(v["errs"]) == 20


def test_failed_read_or_write_keeps_both_sides(monkeypatch):
    store.set_meta(ph.META, {"2026-12-28": {"load": {}, "err": {"E|a.js:1:1|radar": 3}}})
    ph.add({"errs": [err()]})
    with monkeypatch.context() as m:
        m.setattr(store, "read_meta", lambda k: ("error", None))
        with pytest.raises(RuntimeError):
            ph.flush()
    with monkeypatch.context() as m:
        m.setattr(store, "set_meta", lambda k, v: False)
        ph.flush()
    assert ph._wait and store.get_meta(ph.META)["2026-12-28"]["err"] == {"E|a.js:1:1|radar": 3}
    ph.flush()
    assert set(store.get_meta(ph.META)) == {"2026-12-28", "2026-12-29"}


def test_page_code_reports_position_only():
    """真的執行前端那一段：錯誤原文、網址參數不會送出；不是站主就不送。"""
    src = dashboard_part("40r-page-health.js")
    js = """const L={},sent=[];let own=true;const addEventListener=(k,f)=>{L[k]=f;},window={_curPage:'radar'},innerWidth=390;
      const document={hidden:true,addEventListener:(k,f)=>{L[k]=f;},documentElement:{classList:{contains:()=>own}}};
      const performance={getEntriesByType:()=>[{responseStart:120.4}]};const fetch=(u,o)=>{sent.push([u,JSON.parse(o.body)]);return Promise.resolve();};""" + src + """
      _ph.lcp=850.2;const e=new TypeError('讀取 2330 失敗');L.error({message:'x',error:e,filename:'https://h/assets/main.abc.js?code=2330',lineno:7,colno:9});
      L.error({message:'x',error:null,filename:'https://h/',lineno:3,colno:1});const a=new Error('x');a.name='AbortError';L.unhandledrejection({reason:a});
      own=false;L.visibilitychange();const none=sent.length;own=true;L.visibilitychange();L.visibilitychange();console.log(JSON.stringify([none,sent]));"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-400:]
    none, sent = json.loads(r.stdout)
    assert none == 0 and len(sent) == 1 and "2330" not in json.dumps(sent)
    b = sent[0][1]
    assert b["ttfb"] == 120 and b["lcp"] == 850 and b["dev"] == "phone"
    assert b["errs"] == [{"name": "TypeError", "at": "main.abc.js:7:9", "page": "radar"}, {"name": "Error", "at": "page:3:1", "page": "radar"}]
    assert ph.add(b)


def test_members_do_not_get_the_code():
    s = dashboard_part("40r-page-health.js")
    assert s.startswith("/*owner-only:start*/") and s.rstrip().endswith("/*owner-only:end*/")
    assert pu.PAGES
