"""注意股名單的空窗與空清單（2026-12-30，待站主核准）。全部離線。"""
from datetime import datetime

import pytest

import data_fetcher as df
import market_extras as mx
import realtime
import stock_universe as su


@pytest.fixture
def at(monkeypatch):
    monkeypatch.setattr(df, "market_closed_cached", lambda d: d.weekday() > 4 or d.isoformat() == "2027-01-01")
    return lambda s: monkeypatch.setattr(realtime, "now_tpe", lambda: datetime.strptime(s, "%Y-%m-%d %H:%M"))


@pytest.mark.parametrize("when,kept", [
    ("2026-12-29 22:00", True), ("2026-12-30 06:00", True), ("2026-12-30 16:30", True),       # 隔天兩次掃描都還排除
    ("2026-12-31 06:00", False), ("2027-02-20 06:00", False)])                                # 中間已過完一個交易日就不用
def test_empty_notice_keeps_last_published_until_next_trading_day(at, when, kept):
    at("2026-12-29 17:55")
    assert su._keep_notice({"9901", "9902"}) == {"9901", "9902"}
    at(when)
    assert su._keep_notice(set()) == ({"9901", "9902"} if kept else set())


def test_notice_kept_over_holiday_and_replaced_by_new_list(at):
    at("2026-12-31 17:55")
    su._keep_notice({"9901"})
    at("2027-01-04 06:00")                      # 元旦＋週末休市，下一個交易日是週一
    assert su._keep_notice(set()) == {"9901"}
    at("2027-01-04 17:55")
    assert su._keep_notice({"9903"}) == {"9903"}
    at("2027-01-05 06:00")
    assert su._keep_notice(set()) == {"9903"}


def test_otc_notice_uses_its_own_published_day(at):
    at("2026-12-30 13:50")                      # 櫃買前一天的名單到隔天下午才清空
    su._keep_notice({"9904"}, "上櫃", "2026-12-29")
    at("2026-12-30 16:30")
    assert su._keep_notice(set(), "上櫃") == {"9904"} and su._keep_notice(set(), "上市") == set()
    at("2026-12-31 06:00")
    assert su._keep_notice(set(), "上櫃") == set()


def test_scan_exclusion_includes_kept_codes(at, monkeypatch):
    import twse_http
    body = {"notice": [["1", "9901"]]}

    class R:
        status_code = 200

        def __init__(self, u):
            self.u = u

        def json(self):
            return {"stat": "OK", "fields": ["編號", "證券代號"], "data": body["notice"] if "notice" in self.u else [["1", "9905"]]}
    monkeypatch.setattr(twse_http, "get", lambda u, **k: R(u))
    monkeypatch.setattr(su, "_blk_save", lambda *a: None)
    flags = {"otc_attention": {"9904": {"period": "2026-12-29"}}, "otc_disposal": {"9906": {}}, "halt": {}, "altered": [], "errors": []}
    monkeypatch.setattr(mx, "get_flags", lambda force=False: flags)
    at("2026-12-29 18:30")
    assert su._fetch_disposal_and_attention_codes() == {"9901", "9904", "9905", "9906"}
    body["notice"], flags["otc_attention"] = [], {}
    at("2026-12-30 16:30")
    assert su._fetch_disposal_and_attention_codes() == {"9901", "9904", "9905", "9906"}
    at("2026-12-31 16:30")
    assert su._fetch_disposal_and_attention_codes() == {"9905", "9906"}


@pytest.mark.parametrize("path,name,key", [
    ("announcement/punish", "上市處置注意", "twse_disposal"), ("tpex_disposal_information", "上櫃處置注意", "otc_disposal"),
    ("TWT85U", "變更交易", "altered"), ("tpex_cmode", "上櫃變更交易", "altered")])
def test_empty_restriction_list_is_a_failed_read_and_keeps_previous(monkeypatch, path, name, key):
    good = {"announcement/punish": [{"Code": "9905", "DispositionPeriod": "115/12/25～116/01/10"}],
            "tpex_disposal_information": [{"SecuritiesCompanyCode": "9906", "DispositionPeriod": "1151225~1160110"}],
            "TWT85U": [{"Code": "9907"}], "tpex_cmode": [{"SecuritiesCompanyCode": "9908", "AlteredTrading": "Y"}]}
    empty = [None]
    monkeypatch.setattr(mx, "_get", lambda url, timeout=20: [] if empty[0] and empty[0] in url else next((v for k, v in good.items() if k in url), []))
    prev = mx.build_flags()
    assert not prev["errors"]
    empty[0] = path
    v = mx.build_flags()
    assert [e.split(":")[0] for e in v["errors"]] == [name]
    assert set(mx._merge_prev(v, prev)[key]) == set(prev[key])


def test_old_copy_is_not_restamped_as_todays_list(at, monkeypatch):
    """主來源和備援都抓不到時沿用 5 天內的舊名單，但不能把它當成今天公布的而一直續下去。"""
    import twse_http
    monkeypatch.setattr(twse_http, "get", lambda u, **k: (_ for _ in ()).throw(OSError("down")))
    monkeypatch.setattr(su, "_fetch_watch_codes_openapi", lambda *a: None)
    monkeypatch.setattr(su, "_blk_load", lambda label, *a: {"9901"} if label == "注意" else set())
    monkeypatch.setattr(mx, "get_flags", lambda force=False: {"errors": []})
    at("2026-12-29 18:30")
    assert su._fetch_disposal_and_attention_codes() == {"9901"}
    at("2026-12-30 06:00")
    assert su._keep_notice(set()) == set()


def test_unknown_calendar_keeps_list_for_limited_days(at, monkeypatch):
    at("2026-12-29 17:55")
    su._keep_notice({"9901"})
    monkeypatch.setattr(df, "market_closed_cached", lambda d: None)
    at("2027-01-04 06:00")
    assert su._keep_notice(set()) == {"9901"}
    at("2027-01-20 06:00")
    assert su._keep_notice(set()) == set()


@pytest.mark.parametrize("path,row,key", [
    ("announcement/punish", {"Code": "9902", "TradingInfoForAttention": "x", "Date": "1151230"}, "twse_attention"),
    ("tpex_disposal_information", {"SecuritiesCompanyCode": "9902", "TradingInformation": "x", "Date": "1151230"}, "otc_attention")])
def test_attention_list_is_still_read_when_disposal_is_empty(monkeypatch, path, row, key):
    monkeypatch.setattr(mx, "_get", lambda url, timeout=20: [] if path in url else [row])
    v = mx.build_flags()
    assert set(v[key]) == {"9902"} and len(v["errors"]) == 1
