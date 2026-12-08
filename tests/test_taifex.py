import taifex as tf


def _fut(c, who, net, lo=0, sh=0):
    return {"Date": "20261006", "ContractCode": c, "Item": who, "OpenInterest(Net)": str(net),
            "OpenInterest(Long)": str(lo), "OpenInterest(Short)": str(sh)}


def test_parse_futures_equivalent_contracts():
    rows = [_fut("臺股期貨", "外資及陸資", "-79,517", 12968, 92485), _fut("小型臺指期貨", "外資及陸資", 4414),
            _fut("微型臺指期貨", "外資及陸資", -3144), _fut("電子期貨", "外資及陸資", 999), _fut("臺股期貨", "投信", 100),
            _fut("小型臺指期貨", "投信", 0), _fut("微型臺指期貨", "投信", 0), _fut("臺股期貨", "自營商", 50)]
    r = tf.parse_futures(rows)
    f = r["items"]["外資及陸資"]
    assert r["date"] == "2026-10-06" and f["tx_net_oi"] == -79517
    assert f["equiv_net_oi"] == round(-79517 + 4414 * 0.25 - 3144 * 0.05)      # 其他契約不計入
    assert r["items"]["投信"]["equiv_net_oi"] == 100
    assert "自營商" not in r["items"]           # 小台、微台缺列：不採用（不讓失真的大台等效上畫面；Codex 12/08 第 8 輪）
    # 缺大台列：整個身份別不採用（原本主數字會是假的 0 口）
    r = tf.parse_futures([_fut("小型臺指期貨", "外資及陸資", 400), _fut("微型臺指期貨", "外資及陸資", 1)])
    assert r == {"date": None, "items": {}}
    # 大台多空欄位空白：留空，不補 0
    rows = [{**_fut("臺股期貨", "外資及陸資", -5), "OpenInterest(Long)": "", "OpenInterest(Short)": ""},
            _fut("小型臺指期貨", "外資及陸資", 0), _fut("微型臺指期貨", "外資及陸資", 0)]
    f = tf.parse_futures(rows)["items"]["外資及陸資"]
    assert f["tx_net_oi"] == -5 and f["tx_long"] is None and f["tx_short"] is None


def test_parse_options_pcr_large():
    o = tf.parse_options([{"ContractCode": "臺指選擇權", "CallPut": "CALL", "Item": "外資及陸資", "Date": "20261006", "OpenInterest(Net)": "37"},
                          {"ContractCode": "臺指選擇權", "CallPut": "PUT", "Item": "外資及陸資", "Date": "20261006", "OpenInterest(Net)": "1,240"},
                          {"ContractCode": "其他", "CallPut": "PUT", "Item": "外資及陸資", "OpenInterest(Net)": "5"}])
    assert o == {"外資及陸資": {"call_net_oi": 37, "put_net_oi": 1240}}
    p = tf.parse_pcr([{"Date": "20261006", "PutCallOIRatio%": "95.47", "PutCallVolumeRatio%": "107.91"},
                      {"Date": "20260907", "PutCallOIRatio%": "90", "PutCallVolumeRatio%": "100"}, {"Date": "bad"}])
    assert [x["date"] for x in p] == ["2026-09-07", "2026-10-06"] and p[-1]["oi_ratio"] == 95.47
    l = tf.parse_large([{"Contract": "TX", "SettlementMonth": "202610", "TypeOfTraders": "0", "Top10Buy": "1", "Top10Sell": "1", "Top5Buy": "1", "Top5Sell": "1", "OIOfMarket": "1"},
                        {"Contract": "TX", "SettlementMonth": "999912", "TypeOfTraders": "0", "Date": "20261006", "Top5Buy": "75582", "Top5Sell": "57108",
                         "Top10Buy": "83651", "Top10Sell": "79298", "OIOfMarket": "121509"}])
    assert l["top10_net"] == 4353 and l["top10_net_pct"] == 3.6


def test_summary_and_hist(monkeypatch):
    class S:
        d = {}
        def get_meta(self, k, default=None): return self.d.get(k, default)
        def set_meta(self, k, v): self.d[k] = v
    _days = ["2026-09-28", "2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06"]
    data = {"futures": {"date": "2026-10-06", "items": {"外資及陸資": {"equiv_net_oi": -80000}}},
            "pcr": [{"date": x, "oi_ratio": 95.0, "vol_ratio": 1} for x in _days], "errors": []}
    monkeypatch.setattr(tf, "get_taifex", lambda force=False: data)
    st = S()
    st.d = {"taifex_hist": {x: {"equiv": {"外資及陸資": -70000 - i}, "v": 2} for i, x in enumerate(_days[:-1])}}
    assert tf.update_hist(st, data) == "2026-10-06" and st.d["taifex_hist"]["2026-10-06"]["pcr_oi"] == 95.0
    s = tf.summary(st)
    assert s["foreign_equiv_net_oi"] == -80000 and "淨空單" in s["foreign_note"]
    assert s["foreign_chg_5d"] == -80000 - (-70000 - 1)           # 往前第 5 個交易日（官方 P/C 清單的交易日）
    # 5 日前那天歷史缺漏：不拿更早的一天冒充「5 日」（Codex 12/08 第 12 輪）
    st.d["taifex_hist"].pop("2026-09-29")
    assert "foreign_chg_5d" not in tf.summary(st)


def test_merge_keep_last_uses_old_when_source_fails():
    old = {"futures": {"date": "2026-10-07", "items": {"外資及陸資": {"equiv_net_oi": -100}}}, "options": {"x": 1}, "pcr": [{"date": "2026-10-07", "oi_ratio": 1}], "large": {"a": 1}}
    new = {"errors": ["futures: empty"], "options": {"y": 2}, "pcr": [], "large": None}
    m = tf.merge_keep_last(new, old)
    assert m["futures"] == old["futures"] and m["pcr"] == old["pcr"] and m["large"] == old["large"]
    assert m["options"] == {"y": 2}
    assert set(m["stale"]) == {"futures", "pcr", "large"}


def test_merge_keep_last_without_old():
    m = tf.merge_keep_last({"errors": []}, None)
    assert m["stale"] == []


def test_parse_futures_csv_fallback():
    csv_text = ("日期,商品名稱,身份別,多方交易口數,多方交易契約金額(千元),空方交易口數,空方交易契約金額(千元),多空交易口數淨額,多空交易契約金額淨額(千元),"
                "多方未平倉口數,多方未平倉契約金額(千元),空方未平倉口數,空方未平倉契約金額(千元),多空未平倉口數淨額,多空未平倉契約金額淨額(千元)\n"
                "2026/10/08,臺股期貨,自營商,1,1,1,1,0,0,5000,1,6000,1,-1000,1\n"
                "2026/10/08,臺股期貨,投信,1,1,1,1,0,0,80000,1,3000,1,77000,1\n"
                "2026/10/08,臺股期貨,外資,1,1,1,1,0,0,12000,1,90000,1,\"-78,000\",1\n"
                "2026/10/08,小型臺指期貨,外資,1,1,1,1,0,0,1,1,1,1,4000,1\n"
                "2026/10/08,微型臺指期貨,外資,1,1,1,1,0,0,1,1,1,1,0,1\n"
                + "".join(f"2026/10/08,{c},{w},1,1,1,1,0,0,1,1,1,1,0,1\n" for c in ("小型臺指期貨", "微型臺指期貨") for w in ("自營商", "投信")))
    r = tf.parse_futures_csv(csv_text)
    assert r["date"] == "2026-10-08"
    assert r["items"]["外資及陸資"]["tx_net_oi"] == -78000 and r["items"]["外資及陸資"]["equiv_net_oi"] == -77000
    assert r["items"]["投信"]["equiv_net_oi"] == 77000 and r["items"]["投信"]["tx_long"] == 80000


def test_need_newer_only_after_publish_time():
    from datetime import datetime
    assert tf._need_newer("2026-10-07", datetime(2026, 10, 8, 16, 0)) is True
    assert tf._need_newer("2026-10-08", datetime(2026, 10, 8, 16, 0)) is False
    assert tf._need_newer("2026-10-07", datetime(2026, 10, 8, 10, 0)) is False     # 盤中不急著找
    assert tf._need_newer("2026-10-09", datetime(2026, 10, 10, 16, 0)) is False    # 週六
    # 過了午夜（例如凌晨 1 點）仍要能判斷資料落後，才會去抓已更新的網站 CSV（2026-10-09 修正前這裡會誤判為 False）
    assert tf._need_newer("2026-10-07", datetime(2026, 10, 9, 1, 0)) is True
    assert tf._expected_date(datetime(2026, 10, 9, 1, 0)) == "2026-10-08"           # 凌晨 → 應有日期是上一個平日


def test_fetch_taifex_uses_web_when_openapi_stale(monkeypatch):
    from datetime import datetime
    old = [{"Date": "20261007", "ContractCode": "臺股期貨", "Item": "投信", "OpenInterest(Net)": "1"}]
    monkeypatch.setattr(tf, "_get", lambda path: old if "Futures" in path else [])
    monkeypatch.setattr(tf, "_tpe_now", lambda: datetime(2026, 10, 8, 18, 0))
    monkeypatch.setattr(tf, "fetch_futures_web", lambda day=None: {"date": "2026-10-08", "items": {"投信": {"equiv_net_oi": 2}}})
    out = tf.fetch_taifex()
    assert out["futures"]["date"] == "2026-10-08" and out["futures_source"] == "期交所網站 CSV"
