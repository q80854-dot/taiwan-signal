"""12/27 站主決定 A4（被擋冷卻 30 分起跳）、A5（手動匯入官方檔案）、B9（畫線跟著還原價換算）。"""
import json
import time
import uuid
from datetime import datetime

import pytest

import app as appmod
import block_cooldown as bc
import data_fetcher as df
import manual_import as mi
import members
import owner_audit
import taifex
from tests._appsrc import dashboard_part
from tests.test_kline_indicators_1224 import _between, _node, needs_node

NOW = datetime(2026, 12, 25, 20, 0, tzinfo=mi._TPE)          # 週五
HEAD = ("證券代號,證券名稱,外陸資買進股數(不含外資自營商),外陸資賣出股數(不含外資自營商),外陸資買賣超股數(不含外資自營商),"
        "外資自營商買進股數,外資自營商賣出股數,外資自營商買賣超股數,投信買進股數,投信賣出股數,投信買賣超股數,自營商買賣超股數,"
        "自營商買進股數(自行買賣),自營商賣出股數(自行買賣),自營商買賣超股數(自行買賣),自營商買進股數(避險),自營商賣出股數(避險),"
        "自營商買賣超股數(避險),三大法人買賣超股數").split(",")


def t86(n=1100, title="115年12月25日 三大法人買賣超日報", head=HEAD, extra=()):
    def row(c, f, t, tot):
        v = ["0"] * 17
        v[2], v[8], v[16] = f, t, tot
        return ",".join([f'="{c}"', f"股票{c}"] + [f'"{x}"' for x in v]) + ","
    rows = [row(str(1101 + i), "1,500,000", "-200,000", "1,300,000") for i in range(n)] + [row(*e) for e in extra]
    return "\r\n".join([f'"{title}"', ",".join(f'"{h}"' for h in head) + ",", *rows, '"說明:"', '"本統計資訊含一般、零股…"']).encode("cp950")


def fut(day="2026/12/25", who=("自營商", "投信", "外資"), net=100, prods=("臺股期貨", "小型臺指期貨", "微型臺指期貨")):
    h = "日期,商品名稱,身份別,多方未平倉口數,空方未平倉口數,多空未平倉口數淨額"
    return "\r\n".join([h] + [f"{day},{p},{w},{net + 50},50,{net}" for p in prods for w in who]).encode("cp950")


@pytest.fixture
def store(monkeypatch):
    from state_store import store as s
    monkeypatch.setattr(mi, "_now", lambda: NOW)
    monkeypatch.setattr(taifex, "_tpe_now", lambda: NOW.replace(tzinfo=None))
    monkeypatch.setattr(df, "_is_tw_market_holiday", lambda d: False)
    monkeypatch.setattr(df, "prev_trading_day", lambda n: "2026-12-24")
    monkeypatch.setattr(df, "_inst_day_memo", {})
    monkeypatch.setitem(taifex._cache, "v", None)
    with s._conn() as c:
        c.execute("DELETE FROM inst_daily WHERE trade_date=?", ("2026-12-25",))
    for k in (mi.INST_KEY, mi.LOG_KEY, "taifex_last", "taifex_hist"):
        s.set_meta(k, None)
    return s


# ── A5 解析與檢查 ──
def test_t86_same_numbers_as_automatic_fetch(store):
    p = mi.parse(t86(extra=[("030001", "9,000", "0", "9,000"), ("00632R", "-2,000", "0", "-2,000")]))
    assert (p["kind"], p["date"], p["rows"]) == ("inst", "2026-12-25", 1101)
    assert p["data"]["1101"]["foreign_net"] == 1500 and p["data"]["1101"]["trust_net"] == -200 and p["data"]["1101"]["dealer_net"] == 0
    assert "030001" not in p["data"] and p["data"]["00632R"]["total_net"] == -2, "權證不收、ETF 要收"


@pytest.mark.parametrize("raw,why", [
    (b"", "空的"), (b"PK\x03\x04xx", "不是 CSV"), (b"<!DOCTYPE html><html>", "網頁"), (t86(n=50), "只讀到 50 檔"),
    (t86(title="115年12月28日 三大法人買賣超日報"), "未來"), (t86(title="115年12月19日 三大法人買賣超日報"), "休市日"),
    (t86(title="105年12月23日 三大法人買賣超日報"), "太久以前"), (t86(title="115年12月25日 每日收盤行情"), "標題"),
    (t86(head=HEAD[:4] + ["投信買賣超股數"] + HEAD[5:]), "欄位"), (fut(who=("自營商", "投信")), "缺少外資及陸資"),
    (fut(prods=("臺股期貨",)), "沒有臺股、小型、微型期貨"), (fut(day="2026/12/28"), "日期無效"), (b"x" * (mi.MAX_BYTES + 1), "4 MB")],
    ids=["empty", "zip", "html", "few", "future", "weekend", "old", "title", "head", "who", "prod", "fut-future", "big"])
def test_bad_files_refused_with_reason(store, raw, why):
    with pytest.raises(mi.Bad, match=why):
        mi.preview(store, raw)


def test_preview_never_writes_then_apply_keeps_originals(store):
    store.upsert_inst_daily("2026-12-25", {"1101": {"name": "台泥", "foreign_net": 1, "trust_net": 2, "total_net": 3},
                                           "9999": {"name": "只有我們有", "foreign_net": 7, "trust_net": 7, "total_net": 7}})
    raw = t86()
    pv = mi.preview(store, raw)
    assert (pv["added"], pv["changed"], pv["todo"]) == (1099, 1, True) and pv["sample"][0]["old"] == 3 and pv["sample"][0]["new"] == 1300
    assert len(store.get_inst_day("2026-12-25")) == 2 and not store.get_meta(mi.LOG_KEY)
    with pytest.raises(mi.Bad, match="不同"):
        mi.apply(store, raw, "0" * 64)
    assert mi.apply(store, raw, pv["sha"])["added"] == 1099
    got = store.get_inst_day("2026-12-25")
    assert got["1101"]["total_net"] == 1300 and got["1101"]["name"] == "台泥" and got["9999"]["total_net"] == 7 and len(got) == 1101
    assert store.get_meta(mi.INST_KEY)["2026-12-25"]["rows"]["1101"][0] == [1, 2, 3]
    assert "20261225" in df._inst_day_memo and mi.recent(store)[0]["date"] == "2026-12-25"
    with pytest.raises(mi.Bad, match="相同"):
        mi.apply(store, raw, pv["sha"])


def test_no_write_when_originals_cannot_be_saved(store, monkeypatch):
    raw = t86()
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda k, v: False if k == mi.INST_KEY else real(k, v))
    with pytest.raises(RuntimeError):
        mi.apply(store, raw, mi.parse(raw)["sha"])
    assert not store.get_inst_day("2026-12-25")


def test_old_day_keeps_its_originals_even_when_log_is_full(store):
    """紀錄滿 40 天時匯入更早的日子：這次的原值不可以被裁掉（裁掉就不能還原）。"""
    log = {f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}": {"at": f"2026-12-01T00:00:{i:02d}", "rows": {}} for i in range(40)}
    store.set_meta(mi.INST_KEY, log)
    store.upsert_inst_daily("2026-12-25", {"1101": {"name": "台泥", "foreign_net": 1, "trust_net": 2, "total_net": 3}})
    raw = t86()
    mi.apply(store, raw, mi.parse(raw)["sha"])
    got = store.get_meta(mi.INST_KEY)
    assert got["2026-12-25"]["done"] and got["2026-12-25"]["rows"]["1101"][0] == [1, 2, 3]
    assert len(got) == 40 and "2027-01-01" not in got, "裁掉的是最早處理的那一天"


def test_parallel_imports_keep_both_originals(store):
    from concurrent.futures import ThreadPoolExecutor
    days = {"2026-12-25": "115年12月25日", "2026-12-24": "115年12月24日", "2026-12-23": "115年12月23日"}
    for d in days:
        store.upsert_inst_daily(d, {"1101": {"name": "台泥", "foreign_net": 1, "trust_net": 2, "total_net": 3}})
    raws = [t86(title=f"{z} 三大法人買賣超日報") for z in days.values()]
    with ThreadPoolExecutor(3) as ex:
        list(ex.map(lambda b: mi.apply(store, b, mi.parse(b)["sha"]), raws))
    kept = store.get_meta(mi.INST_KEY)
    assert all(kept[d]["rows"]["1101"][0] == [1, 2, 3] for d in days)
    with store._conn() as c:
        c.execute("DELETE FROM inst_daily WHERE trade_date IN ('2026-12-23','2026-12-24')")


def test_futures_same_equivalent_but_different_contracts_is_a_change(store):
    raw = fut()
    mi.apply(store, raw, mi.parse(raw)["sha"])
    v = taifex._cache["v"]
    v["futures"]["items"]["投信"]["tx_net_oi"] -= 1
    pv = mi.preview(store, raw)
    assert pv["todo"] and pv["changed"] == 1 and any("臺股期貨淨額" in s["name"] and s["new"] - s["old"] == 1 for s in pv["sample"])


def test_futures_newer_database_beats_stale_memory(store, monkeypatch):
    raw = fut()
    mi.apply(store, raw, mi.parse(raw)["sha"])
    monkeypatch.setitem(taifex._cache, "v", {"futures": {"date": "2026-12-23", "items": {}}})
    with pytest.raises(mi.Bad, match="較新"):
        mi.preview(store, fut(day="2026/12/24"))


def test_futures_history_failure_is_reported_not_hidden(store, monkeypatch):
    real = store.set_meta
    monkeypatch.setattr(store, "set_meta", lambda k, v: False if k == "taifex_hist" else real(k, v))
    raw = fut()
    rec = mi.apply(store, raw, mi.parse(raw)["sha"])
    assert "歷史" in rec["note"] and taifex._cache["v"]["futures"]["date"] == "2026-12-25", "資料庫與畫面一致，並說明缺哪一塊"
    monkeypatch.setitem(taifex._cache, "v", None)
    store.set_meta("taifex_last", None)
    monkeypatch.setattr(store, "set_meta", lambda k, v: False if k.startswith("taifex") else real(k, v))
    with pytest.raises(RuntimeError):
        mi.apply(store, raw, mi.parse(raw)["sha"])
    assert not (taifex._cache["v"] or {}).get("futures")


def test_futures_import_updates_page_and_history_but_never_goes_back(store, monkeypatch):
    monkeypatch.setitem(taifex._cache, "v", {"futures": {"date": "2026-12-24", "items": {"投信": {"equiv_net_oi": 5}}, "v": 2},
                                             "pcr": [{"date": "2026-12-24", "oi_ratio": 90}], "stale": ["futures", "pcr"]})
    raw = fut()
    pv = mi.preview(store, raw)
    assert pv["todo"] and pv["have"] == "2026-12-24" and all(s["old"] is None for s in pv["sample"]), "不同天的數字不拿來對照"
    mi.apply(store, raw, pv["sha"])
    v = taifex._cache["v"]
    assert v["futures"]["date"] == "2026-12-25" and v["futures"]["items"]["外資及陸資"]["equiv_net_oi"] == 130
    assert v["pcr"] and v["stale"] == ["pcr"] and "手動匯入" in v["futures_source"]
    assert store.get_meta("taifex_hist")["2026-12-25"]["equiv"]["投信"] == 130
    with pytest.raises(mi.Bad, match="較新"):
        mi.preview(store, fut(day="2026/12/24"))


def test_endpoint_owner_only_size_limit_and_audit(store, monkeypatch):
    import protect
    url = "/api/admin/manual_import"
    with monkeypatch.context() as m:                                    # 會員制開啟：訪客與一般會員都進不來
        m.setattr(members, "enabled", lambda: True)
        members.ensure_tables()
        m.setattr(protect, "RATE_LIMIT", 10 ** 6)
        c, sub = appmod.app.test_client(), "mi-" + uuid.uuid4().hex[:6]
        assert c.post(url, data=t86(), headers={"X-TS": "1"}).status_code == 401
        members.upsert_member(sub, sub + "@example.com", "測試")
        c.set_cookie(members.COOKIE, members.sign({"sub": sub, "exp": int(time.time()) + 3600}))
        assert c.post(url, data=t86(), headers={"X-TS": "1"}).status_code == 403
    protect.clear_cache()
    c = appmod.app.test_client()
    kept = []
    monkeypatch.setattr(owner_audit, "keep", lambda n, r: kept.append(n))
    raw = t86(n=2400)
    assert len(raw) > 200_000
    assert c.post(url, data=raw).status_code == 403, "少了防跨站標頭"
    r = c.post(url, data=raw, headers={"X-TS": "1"})
    assert r.status_code == 200 and r.get_json()["rows"] == 2400
    assert c.post(url + "?sha=" + r.get_json()["sha"], data=raw, headers={"X-TS": "1"}).get_json()["added"] == 2400
    assert c.post(url, data=b"x" * (mi.MAX_BYTES + 10), headers={"X-TS": "1"}).status_code == 413
    assert c.post(url, data=b"<html>", headers={"X-TS": "1"}).status_code == 400
    assert kept[:2] == ["manual_import_preview", "manual_import"] and {"manual_import", "manual_import_preview"} <= set(owner_audit.NAMES)


def test_other_endpoints_keep_small_body_limit():
    assert appmod.app.config["MAX_CONTENT_LENGTH"] == 256 * 1024


# ── A4 冷卻 ──
def test_cooldown_starts_at_30_minutes_and_doubles():
    assert [bc.secs(n) // 60 for n in (1, 2, 3, 4, 5, 9, 99)] == [30, 60, 120, 240, 360, 360, 360]
    assert bc.label(1800) == "30 分鐘" and bc.label(7200) == "2 小時"


def test_cooldown_survives_restart_and_resets_on_success(monkeypatch):
    from state_store import store as s
    t = [1_800_000_000.0]
    monkeypatch.setattr(bc.time, "time", lambda: t[0])
    k, st = "bc_test", {"until": 0.0, "since": None, "n": 0, "loaded": True}
    assert bc.hit(st, k) == 1800
    t[0] += 1801
    st2 = {"until": 0.0, "since": None, "n": 0}                      # 重啟：冷卻剛過，可以試，但接著加長
    bc.load(st2, k)
    assert st2["until"] < t[0] and st2["n"] == 1 and bc.hit(st2, k) == 3600
    st3 = {"until": 0.0, "since": None, "n": 0}
    bc.load(st3, k)
    assert st3["until"] == t[0] + 3600
    bc.clear(st3, k)
    assert st3["n"] == 0 and bc.hit(st3, k) == 1800
    t[0] += bc.FORGET + 4000                                          # 一天以上沒再試：重新算
    assert bc.hit(st3, k) == 1800
    bc.hit(st3, k)
    t[0] += 3601                                                      # 冷卻剛過就重啟，之後一天以上沒再被擋：也要重新算
    st4 = {"until": 0.0, "since": None, "n": 0}
    bc.load(st4, k)
    t[0] += bc.FORGET + 1
    assert st4["n"] == 2 and bc.hit(st4, k) == 1800
    s.set_meta(k, None)


@pytest.mark.parametrize("status,body,left", [(500, b"oops", 3), (200, b"  ", 3), (200, None, 0), (200, b"<!DOCTYPE html><p>x", 0)])
def test_only_real_answers_reset_the_block_count(monkeypatch, status, body, left):
    """HTTP 500 或空白回應不算恢復：下次再被擋要接著加長，不能退回 30 分鐘。"""
    st = {"until": 1.0, "since": 1.0, "n": 3, "loaded": True}
    monkeypatch.setattr(taifex, "_web_block", st)
    monkeypatch.setattr(bc, "_save", lambda *a: None)
    monkeypatch.setattr(taifex, "_is_challenge", lambda r: False)
    monkeypatch.setattr(taifex.requests, "post", lambda *a, **k: type("R", (), {"status_code": status, "content": fut() if body is None else body})())
    try:
        taifex.fetch_futures_web(NOW)
    except RuntimeError:
        pass
    assert st["n"] == left


# ── B9 畫線換算 ──
@needs_node
def test_drawing_follows_adjusted_price():
    js = dashboard_part("35d-kline-draw")
    src = _between(js, "const DR=", "/* 畫面狀態")
    out = _node(src + """
      const o={t:'tl',p:[['2026-01-02',100],['2026-02-02',110]],r:100,c:1,w:2},a=DR.adj(o,95),z=DR.adj(a,95);
      console.log(JSON.stringify([a,z===a,o.p[0][1],DR.adj(o,100.1)===o,DR.adj(o,undefined)===o,DR.adj({t:'h',p:[['2026-01-02',5]]},9).p[0][1],DR.adj(o,0.5)===o,DR.adj(o,10).p]))""")
    a, same, orig, tiny, none, no_r, silly, split = out if isinstance(out, list) else json.loads(out)
    assert a["p"] == [["2026-01-02", 95], ["2026-02-02", 104.5]] and a["r"] == 95 and same and orig == 100
    assert tiny and none and no_r == 5 and silly and split == [["2026-01-02", 10], ["2026-02-02", 11]]


@needs_node
def test_drawing_on_latest_bar_uses_previous_close_as_base():
    """畫在最新一根：當天收盤還會變，用前一根當基準並記下日期；之後除權息才換算得到。"""
    js = dashboard_part("35d-kline-draw")
    src = _between(js, "const DR=", "/* 畫面狀態") + "function drBase(it)" + js.split("function drBase(it)", 1)[1].split("\n", 1)[0]
    out = _node("const D={'2026-12-24':50,'2026-12-25':52,_last:'2026-12-25',_prev:'2026-12-24'};function drDay(){return D;}" + src + """
      const a=drBase({t:'h',p:[['2026-12-25',52]]}),b=drBase({t:'h',p:[['2026-12-24',50]],r:1,rd:'2026-12-01'}),z=DR.adj(a,45);
      console.log(JSON.stringify([a.r,a.rd,b.r,b.rd===undefined,z.p[0][1],z.rd]))""")
    assert (out if isinstance(out, list) else json.loads(out)) == [50, "2026-12-24", 50, True, 46.8, "2026-12-24"]


def test_drawing_base_date_is_validated():
    import drawings
    it = {"t": "h", "p": [["2026-12-25", 52.0]], "c": 1, "w": 2, "r": 50.0, "rd": "2026-12-24"}
    assert drawings.clean([it])[0]["rd"] == "2026-12-24" and "rd" not in drawings.clean([{**it, "rd": None}])[0]
    for bad in ("2026-13-01", "<b>", 5, ["2026-12-24"]):
        with pytest.raises(drawings.Bad):
            drawings.clean([{**it, "rd": bad}])
