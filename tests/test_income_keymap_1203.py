"""上櫃（TPEx）綜合損益表的英文代號／年度／季別鍵轉成中文鍵後可正常解析（走實際入口）。
上市解析維持與正式版相同（官方上市端點只有中文鍵，轉換對上市是 no-op，不改變評分輸入）。"""


class _R:
    status_code = 200

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return self._rows


def test_otc_entry_point_wires_keymap(monkeypatch):
    import fundamentals as f
    otc = [{"SecuritiesCompanyCode": "6488", "Year": "114", "Season": "3", "營業收入": "100", "營業利益（損失）": "20"}]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([dict(r) for r in otc]))
    o = f._fetch_twse_income_statement_ci("O")
    assert o["6488"]["period"] == "114Q3" and o["6488"]["operating_margin_pct"] == 20.0


def test_tse_chinese_keys_unchanged(monkeypatch):
    import fundamentals as f
    tse = [{"公司代號": "2330", "年度": "114", "季別": "3", "營業收入": "100", "營業利益（損失）": "-20"}]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([dict(r) for r in tse]))
    o = f._fetch_twse_income_statement_ci("L")
    assert o["2330"]["operating_margin_pct"] == -20.0 and o["2330"]["period"] == "114Q3"
