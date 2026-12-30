"""櫃買中心開放資料：帶版本標記問有沒有更新、重啟後不整份重抓、沒有回應時先用一小時內確認過的那份（12/31）。"""
import json
import time

import pytest
import requests

from engine import client, lastfile

URL = "https://www.tpex.org.tw/openapi/v1/tpex_mainboard_peratio_analysis"
V1, V2 = ([{"Date": d, "SecuritiesCompanyCode": "9001", "PriceEarningRatio": p}] for d, p in (("1151229", "10"), ("1151230", "11")))


class Site:
    """對方網站：body 是目前的版本；down＝沒有回應。"""

    def __init__(self):
        self.body, self.tag, self.down, self.code, self.asked = V1, '"a-1"', None, 200, []

    def get(self, url, **k):
        tag = (k.get("headers") or {}).get("If-None-Match")
        self.asked.append(tag)
        if self.down:
            raise self.down
        r = requests.Response()
        r.url, r.status_code = url, self.code
        if self.code == 200 and tag and tag == self.tag:
            r.status_code, r._content = 304, b""
        else:
            r._content = json.dumps(self.body).encode()
            if self.tag:
                r.headers["ETag"] = self.tag
        return r


@pytest.fixture
def site(monkeypatch):
    client.reset()
    with lastfile._db() as c:
        c.execute("DELETE FROM engine_last")
    s = Site()
    monkeypatch.setattr(requests, "get", s.get)
    db = lastfile._db
    yield s
    client.reset()
    with db() as c:
        c.execute("DELETE FROM engine_last")


def _restart():
    client.reset()


def test_asks_for_changes_after_restart_and_reuses_identical_content(site):
    first = client.get(URL, timeout=5).content
    _restart()
    r = client.get(URL, timeout=5)
    assert site.asked == [None, '"a-1"'] and r.status_code == 200 and r.content == first and r.json() == V1
    assert r.headers["X-Kept-Copy"] == "unchanged"


def test_new_version_replaces_the_old_one(site):
    client.get(URL, timeout=5)
    site.body, site.tag = V2, '"a-2"'
    assert client.get(URL, timeout=5).json() == V2
    _restart()
    assert client.get(URL, timeout=5).json() == V2 and site.asked[-1] == '"a-2"'
    with lastfile._db() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM engine_last").fetchone()["n"] == 1


@pytest.mark.parametrize("err", [requests.ReadTimeout("x"), requests.ConnectionError("x")])
def test_no_answer_uses_only_a_recently_confirmed_copy(site, err):
    client.get(URL, timeout=5)
    site.down = err
    _restart()
    assert client.get(URL, timeout=5).json() == V1
    with lastfile._db() as c:
        c.execute("UPDATE engine_last SET checked_at=?", (time.time() - lastfile.FALLBACK_SEC - 5,))
    _restart()
    with pytest.raises(type(err)):
        client.get(URL, timeout=5)                         # 超過一小時：照原本當成失敗，不拿舊的充數


@pytest.mark.parametrize("code", [403, 500, 429])
def test_refusal_and_errors_are_not_hidden(site, code):
    client.get(URL, timeout=5)
    site.code = code
    assert client.get(URL, timeout=5).status_code == code


def test_damaged_copy_is_fetched_again(site):
    client.get(URL, timeout=5)
    with lastfile._db() as c:
        c.execute("UPDATE engine_last SET body=?", (b"broken",))
    r = client.get(URL, timeout=5)
    assert r.json() == V1 and site.asked == [None, '"a-1"', None]
    assert client.get(URL, timeout=5).headers["X-Kept-Copy"] == "unchanged"


@pytest.mark.parametrize("body,tag", [([], '"e"'), ({"error": "x"}, '"e"'), (V1, "")])
def test_empty_odd_or_untagged_answers_are_not_kept(site, body, tag):
    site.body, site.tag = body, tag
    client.get(URL, timeout=5)
    client.get(URL, timeout=5)
    assert site.asked == [None, None]


def test_only_plain_otc_open_data(site):
    for u, k in (("https://openapi.twse.com.tw/v1/x", {}), (URL, {"params": {"a": 1}}), (URL + "?d=1", {}),
                 ("https://www.tpex.org.tw/www/zh-tw/afterTrading/otc", {})):
        client.get(u, timeout=5, **k)
        client.get(u, timeout=5, **k)
    assert site.asked == [None] * 8


def test_database_down_behaves_like_before(site, monkeypatch):
    monkeypatch.setattr(lastfile, "_db", lambda: (_ for _ in ()).throw(RuntimeError("db")))
    assert client.get(URL, timeout=5).json() == V1 and client.get(URL, timeout=5).json() == V1
    assert site.asked == [None, None]


def test_not_modified_counts_as_a_good_answer(monkeypatch):
    import source_health as sh
    seen = []
    monkeypatch.setattr(sh, "record", lambda url, ok, ms, code, err, ds=None: seen.append((ok, code, sh._tls.extra[0])))
    monkeypatch.setattr(sh, "_installed", False)
    monkeypatch.setattr(requests, "_sh_installed", False, raising=False)
    r = requests.Response()
    r.status_code, r._content = 304, b""
    monkeypatch.setattr(requests, "get", lambda url, **k: r)
    monkeypatch.setattr(requests, "post", lambda url, **k: r)
    sh.install()
    requests.get(URL)
    assert seen == [(True, 304, None)]
