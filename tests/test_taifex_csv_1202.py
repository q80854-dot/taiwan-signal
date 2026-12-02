"""2026-12-02：期交所 OpenAPI 同一網址有時回 CSV（正式站整天如此），期貨三大法人要能照讀。"""
import os

import taifex

FIX = os.path.join(os.path.dirname(__file__), "fixtures_taifex_fut_20261201.csv")


class _R:
    def __init__(self, content, ctype="application/octet-stream"):
        self.status_code, self.content, self.headers = 200, content, {"Content-Type": ctype}

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")

    def json(self):
        import json
        return json.loads(self.content)


def test_get_returns_csvtext_for_csv(monkeypatch):
    raw = open(FIX, "rb").read()
    monkeypatch.setattr(taifex.requests, "get", lambda *a, **k: _R(raw))
    got = taifex._get("/x")
    assert isinstance(got, taifex.CsvText) and got.startswith("日期,商品名稱")


def test_fetch_taifex_parses_futures_from_csv(monkeypatch):
    raw = open(FIX, "rb").read()
    monkeypatch.setattr(taifex.requests, "get", lambda url, **k: _R(raw) if "FuturesContracts" in url else _R(b'[]'))
    monkeypatch.setattr(taifex, "_need_newer", lambda d, now=None: False)
    out = taifex.fetch_taifex()
    fi = out["futures"]["items"]["外資及陸資"]
    assert out["futures"]["date"] == "2026-12-01" and fi["tx_net_oi"] == -110584.0 and fi["equiv_net_oi"] == -108520
    assert out.get("futures_source") == "期交所 OpenAPI（CSV 格式）"


def test_header_only_csv_is_nodata(monkeypatch):
    monkeypatch.setattr(taifex.requests, "get", lambda *a, **k: _R("日期,商品名稱,身份別\n".encode()))
    try:
        taifex._get("/x", tries=1)
        assert False
    except taifex.NoData:
        pass


def test_html_is_still_error(monkeypatch):
    monkeypatch.setattr(taifex.requests, "get", lambda *a, **k: _R(b"<html>\n<body>x,y\n</body></html>", "text/html"))
    try:
        taifex._get("/x", tries=1)
        assert False
    except taifex.NoData:
        assert False
    except RuntimeError as e:
        assert "非 JSON" in str(e)
