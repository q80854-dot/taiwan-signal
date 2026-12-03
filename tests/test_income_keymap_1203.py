"""上市綜合損益表維持原始欄位解析；英文鍵轉換只用在上櫃（Codex #285 第 3 輪：上市評分輸入不可被改變）。"""


class _R:
    status_code = 200

    def __init__(self, rows):
        self._rows = rows

    def json(self):
        return self._rows


def test_income_rows_keymap_only_for_otc(monkeypatch):
    import fundamentals as f
    rows = [{"公司代號": "2330", "SecuritiesCompanyCode": "9999", "年度": "114", "季別": "3"}]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([dict(r) for r in rows]))
    tse = f._income_rows("https://x/t187ap06_L_ci")
    assert tse[0]["公司代號"] == "2330" and tse[0]["SecuritiesCompanyCode"] == "9999"   # 上市不轉換
    otc = f._income_rows("https://x/mopsfin_t187ap06_O_ci", keymap=True)
    assert "SecuritiesCompanyCode" not in otc[0]                                     # 上櫃英文鍵轉成中文鍵


def test_otc_entry_point_wires_keymap(monkeypatch):
    """走實際入口：上櫃只有英文代號／年度／季別鍵也能解析；上市入口不轉換（Codex 第 5 輪可選）。"""
    import fundamentals as f
    otc = [{"SecuritiesCompanyCode": "6488", "Year": "114", "Season": "3", "營業收入": "100", "營業利益（損失）": "20"}]
    monkeypatch.setattr(f.requests, "get", lambda *a, **k: _R([dict(r) for r in otc]))
    o = f._fetch_twse_income_statement_ci("O")
    assert o["6488"]["period"] == "114Q3" and o["6488"]["operating_margin_pct"] == 20.0
    assert f._fetch_twse_income_statement_ci("L") == {}                 # 上市沒有中文代號鍵：照原行為不解析
