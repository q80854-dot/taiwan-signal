"""1/2 抓取成功率：證交所整台沒有回應時少送、隔一會兒補問；休市日的 ETF 淨值檔只有少數幾檔也收。"""
from datetime import datetime

import pytest
import requests

import etf_official as E
import market_extras as M


ROW = {"Code": "9901", "Name": "測試股A", "SecuritiesCompanyCode": "9902", "CompanyName": "測試股B"}


def _server(monkeypatch, silent_for, state):
    """silent_for：證交所開放資料前幾次請求沒有回應。"""
    def get(url, timeout=20):
        state["urls"].append(url)
        if url.startswith(M.OPENAPI):
            state["n"] += 1
            if state["n"] <= silent_for:
                raise requests.ReadTimeout("read timed out")
        if url.endswith("announcement/notice"):
            return [{**ROW, "TradingInfoForAttention": "甲"}, {**ROW, "TradingInfoForAttention": "乙"}]
        if url.endswith("TWT85U"):
            return [ROW]
        if url.endswith("tpex_cmode"):
            return [{**ROW, "AlteredTrading": "Y"}]
        return [ROW]
    monkeypatch.setattr(M, "_get", get)


def _run(monkeypatch, silent_for):
    st = {"n": 0, "urls": []}
    _server(monkeypatch, silent_for, st)
    return M.build_flags(datetime(2027, 1, 4, 19, 3)), st


def test_normal_run_asks_each_list_once(monkeypatch):
    v, st = _run(monkeypatch, 0)
    assert v["errors"] == [] and len(st["urls"]) == len(set(st["urls"])) == 12


def test_silent_host_is_left_alone_then_everything_is_asked_again(monkeypatch):
    want, _ = _run(monkeypatch, 0)
    v, st = _run(monkeypatch, 2)
    assert v["errors"] == []
    assert len([u for u in st["urls"] if u.startswith(M.OPENAPI)]) == 2 + 8      # 兩次沒回應就停，補問時每份各一次
    for k in ("altered", "halt", "twse_attention", "twse_disposal", "otc_disposal", "names"):
        assert v[k] == want[k], k
    assert v["altered"] == ["9901", "9902"]                                       # 補問上市不會蓋掉上櫃的
    assert v["twse_attention"]["9901"]["reason"] == "甲；乙"


def test_still_silent_keeps_failures_and_stops(monkeypatch):
    v, st = _run(monkeypatch, 999)
    assert len([u for u in st["urls"] if u.startswith(M.OPENAPI)]) == 3            # 補問第一項就沒回應，其餘不再送
    assert M._failed_names(v) == {"暫停交易", "變更交易", "停資停券", "首五日無漲跌幅", "當沖標的", "可借券", "上市處置注意"}
    assert M.flags_state(v) == "partial" and v["otc_disposal"]


def test_refused_is_not_asked_again(monkeypatch):
    n = []
    monkeypatch.setattr(M, "_get", lambda url, timeout=20: n.append(url) or (_ for _ in ()).throw(RuntimeError("HTTP 403")))
    v = M.build_flags(datetime(2027, 1, 4, 19, 3))
    assert len(n) == 12 and len(v["errors"]) == 10


@pytest.mark.parametrize("now,few", [
    (datetime(2027, 1, 2, 7, 14), True),       # 前一天元旦休市
    (datetime(2027, 1, 3, 7, 14), True),
    (datetime(2027, 1, 4, 7, 14), True),       # 前一天週日
    (datetime(2027, 1, 4, 20, 14), False),
    (datetime(2027, 1, 5, 7, 14), False),
])
def test_when_a_small_nav_file_is_expected(now, few, monkeypatch):
    import freshness
    monkeypatch.setattr(freshness, "_holiday_strict", lambda d: (d.month, d.day) == (1, 1))
    assert E._few_ok(now) is few


def test_calendar_unknown_still_needs_a_full_file(monkeypatch):
    import freshness

    def boom(d):
        raise RuntimeError("行事曆無法確定")
    monkeypatch.setattr(freshness, "_holiday_strict", boom)
    assert E._few_ok(datetime(2027, 1, 1, 20, 14)) is False


HEAD = "日期,基金統編,基金淨值,幣別,受益憑證代號\n"


def test_small_file_updates_only_what_it_has(monkeypatch):
    raw = (HEAD + "20270101,11111111,21.5,TWD,00998\n").encode("utf-8")
    old = {"items": {"00998": {"id": "11111111", "ccy": "TWD", "d": "2026-12-31", "nav": 20.0},
                     "00999": {"id": "22222222", "ccy": "TWD", "d": "2026-12-31", "nav": 30.0}}, "period": "2026-12-31"}
    monkeypatch.setattr(E, "_today", lambda: datetime(2027, 1, 2).date())
    monkeypatch.setattr(E, "_get", lambda url: raw)
    monkeypatch.setattr(E, "_closes", lambda: {})
    monkeypatch.setattr(E, "_merge", lambda kind, rows, keep, each: [each(c, r, None) for c, r in rows.items()])
    monkeypatch.setattr(E, "_few_ok", lambda: True)
    got = E._refresh_nav(old)
    assert got["items"]["00998"]["nav"] == 21.5 and got["items"]["00999"]["nav"] == 30.0
    assert got["period"] == "2026-12-31" and set(got["ids"]) == {"00998", "00999"}
    assert E._refresh_nav({**old, "ids": {"00997": "33333333"}})["ids"]["00997"] == "33333333"      # 沒有淨值、只有統編的也留著
    for body in ("", "20270101,11111111,-,TWD,00998\n"):      # 只有表頭、或列出來的都沒有淨值：算沒拿到
        monkeypatch.setattr(E, "_get", lambda url, body=body: (HEAD + body).encode("utf-8"))
        with pytest.raises(E.SourceError):
            E._refresh_nav(old)
    monkeypatch.setattr(E, "_get", lambda url: (HEAD + "20270101,44444444,10.1,USD,T9901Y\n").encode("utf-8"))
    assert E._refresh_nav(old)["items"] == old["items"]          # 檔案裡這天沒有 ETF：沒有新的，照舊
    monkeypatch.setattr(E, "_get", lambda url: raw)
    for first, few in ((old, False), ({}, True)):             # 平日、或還沒有上一份：照舊要求完整
        monkeypatch.setattr(E, "_few_ok", lambda few=few: few)
        with pytest.raises(E.SourceError):
            E._refresh_nav(first)
