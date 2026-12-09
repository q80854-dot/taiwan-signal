"""2026-12-09 診斷：鉅亨與 MIS 同一秒價格不符時，記下 MIS 原始時間欄位（t、tlong、tv、trade.t／trade.z、最佳一檔）。
只寫日誌，不改 parse_mis_row 的回傳、不影響任何判斷；原始欄位綁在同一次抓取（快照傳入 raw），不共用全域。"""
import realtime


def _row(**kw):
    r = {"c": "1533", "n": "x", "ex": "tse", "z": "21.40", "y": "21.0", "o": "21.2", "h": "21.5", "l": "21.1",
         "v": "13", "t": "09:16:53", "tlong": "1796785015000", "tv": "1", "d": "20261209",
         "b": "21.35_21.30_", "a": "21.40_21.45_", "trade": {"z": "21.35", "t": "09:16:52", "v": 1, "ft": 20}}
    r.update(kw)
    return r


def test_parse_output_unchanged_and_diag_fields_separate():
    q = realtime.parse_mis_row(_row())
    assert not any(k.startswith("mis_") or k in ("raw", "tlong", "tv", "tr") for k in q)   # 回給畫面的那份不多欄位
    d = realtime._diag_fields(_row())
    assert d["t"] == "09:16:53" and d["tv"] == "1" and d["b1"] == "21.35" and d["a1"] == "21.40"
    assert d["tr"] == {"z": "21.35", "t": "09:16:52", "v": 1, "ft": 20}
    assert realtime._diag_fields({"c": None, "trade": "壞資料"})["tr"] is None              # 怪格式不出錯


def test_diag_summary_counts_time_and_price_field_differences():
    raw = {"1533": realtime._diag_fields(_row()),                                          # trade.t、trade.z 都與 t、z 不同；t 不在 5 秒格點
           "2330": realtime._diag_fields(_row(c="2330", z="1000", t="10:00:05", trade={"z": "1000", "t": "10:00:05"})),
           "2317": realtime._diag_fields(_row(c="2317", z="-", trade=None)),               # 沒有 z：不算
           "x": None}
    assert realtime.mis_diag_summary(raw) == {"with_z": 2, "t_on_5s_grid": 1, "with_trade": 2,
                                              "trade_t_differs": 1, "trade_z_differs": 1}
    assert realtime.mis_diag_summary({})["with_z"] == 0


def test_fetch_batch_fills_raw_for_this_call_only(monkeypatch):
    class _R:
        status_code = 200
        headers = {}

        def json(self):
            return {"msgArray": [_row(c="2330", ex="tse")]}

    class _S:
        def get(self, *a, **k):
            return _R()
    monkeypatch.setattr(realtime, "_get_session", lambda: _S())
    monkeypatch.setattr(realtime, "_mis_throttle", lambda: None)
    monkeypatch.setattr(realtime, "_mis_breaker_open", lambda: False)
    raw = {}
    realtime._fetch_batch(["tse_2330.tw"], raw=raw)
    assert set(raw) == {"2330"} and raw["2330"]["tr"]["t"] == "09:16:52"
    realtime._fetch_batch(["tse_2330.tw"])                                                  # 沒傳 raw：不存任何東西
    assert not hasattr(realtime, "_mis_diag")
