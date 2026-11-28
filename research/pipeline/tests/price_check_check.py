"""F6 price_check 離線測試：以暫存資料夾構造兩市場官方檔、A2 建置、FinMind 檔、v3 明細，逐一驗證設計第 5 版的分類與產物。
用法：python tests/price_check_check.py（不需真實資料；TS_DATA 只為匯入 paths 需要）。"""
import os, sys, csv, gzip, json, hashlib, tempfile, shutil, collections
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
import price_check as P

FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def roc(day, sep):
    y, m, d = day.split("-")
    return f"{int(y) - 1911:03d}年{m}月{d}日" if sep == "twse" else f"{int(y) - 1911}/{m}/{d}"


def twse_json(day, rows, title_date=None, top_date=None, fields=None):
    f = fields or ["證券代號", "證券名稱", "成交股數", "成交筆數", "成交金額", "開盤價", "最高價", "最低價", "收盤價", "漲跌(+/-)"]
    return {"stat": "OK", "date": top_date or day.replace("-", ""), "tables": [
        {"title": "大盤統計", "fields": ["x"], "data": [["y"]]},
        {"title": f"{title_date or roc(day, 'twse')} 每日收盤行情(全部(不含權證、牛熊證、可展延牛熊證))", "fields": f,
         "data": [[c, "名" + c, v, "1", "100", o, h, l, cl, ""] for c, o, h, l, cl, v in rows]}]}


def tpex_json(day, rows, table_date=None):
    f = ["代號", "名稱", "收盤 ", "漲跌", "開盤 ", "最高 ", "最低", "成交股數  ", " 成交金額(元)", " 成交筆數 "]
    return {"stat": "ok", "date": day.replace("-", ""), "tables": [
        {"title": "上櫃股票每日收盤行情(不含定價)", "date": table_date or roc(day, "tpex"), "fields": f,
         "data": [[c, "名" + c, cl, "", o, h, l, v, "100", "1"] for c, o, h, l, cl, v in rows]}]}


def wjson(p, obj, gz=False):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    open(p, "wb").write(gzip.compress(b, mtime=0) if gz else b)


def setup():
    D = tempfile.mkdtemp(prefix="pcdata_")
    tw = os.path.join(D, "twse_pc", "pit_raw"); tp = os.path.join(D, "tpex_daily", "raw"); fm = os.path.join(D, "fm", "raw")
    D1, D2, D3, D4, D5, D6 = "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09"
    # D1：兩市場 ok
    wjson(os.path.join(tw, "mi_20200102.json"), twse_json(D1, [
        ("1101", "10.00", "10.50", "9.90", "10.20", "1,000"),
        ("1102", "10.00", "10.50", "9.90", "10.00", "1,000"),
        ("1103", "--", "--", "--", "--", "205"),
        ("1104", "10.00", "--", "--", "--", "300"),
        ("1105", "--", "--", "--", "--", "0"), ("1105", "10.00", "10.00", "10.00", "10.00", "100"),
        ("1106", "10.00", "10.10", "9.90", "10.20", "100"),
        ("1107", "10.00", "10.00", "10.00", "10.00", "100"),
        ("1109", "10.00", "10.00", "10.00", "10.00", "100"),
        ("1110", "10.00", "10.00", "10.00", "10.00", "100"),
        ("1112", "0.30", "0.30", "0.30", "0.30", "100"),
        ("1113", "10.00", "10.00", "10.00", "10.00", "100"),   # 官方獨有（FinMind 無）
    ]))
    wjson(os.path.join(tp, "otc_2020-01-02.json.gz"), tpex_json(D1, [
        ("6101", "", "", "", "", "0"),
        ("6102", "", "", "", "", "0"),
        ("1109", "10.00", "10.00", "10.00", "10.00", "100"),
    ]), gz=True)
    # D2：上市 ok、上櫃缺檔
    wjson(os.path.join(tw, "mi_20200103.json"), twse_json(D2, [("1101", "10.00", "10.00", "10.00", "10.00", "100")]))
    # D3：上櫃雙檔一 ok 一 table_not_found；上市雙檔皆失敗（不同原因）
    wjson(os.path.join(tp, "otc_2020-01-06.json"), tpex_json(D3, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]))
    wjson(os.path.join(tp, "otc_2020-01-06.json.gz"), {"stat": "ok", "date": "20200106", "tables": []}, gz=True)
    wjson(os.path.join(tw, "mi_20200106.json"), twse_json(D3, [("1101", "1", "1", "1", "1", "1")], top_date="20200105"))
    wjson(os.path.join(tw, "mi_20200106.json.gz"), {"stat": "OK", "date": "20200106", "tables": []}, gz=True)
    # D4：上市雜湊與 A2 不同；上櫃 A2 無觀測（a2_missing）
    wjson(os.path.join(tw, "mi_20200107.json"), twse_json(D4, [("1101", "10.00", "10.00", "10.00", "10.00", "100")]))
    wjson(os.path.join(tp, "otc_2020-01-07.json.gz"), tpex_json(D4, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
    # D5：上市雙檔內容相同（皆 ok）；上櫃 ok
    obj5 = twse_json(D5, [("1101", "10.00", "10.00", "10.00", "10.00", "100")])
    wjson(os.path.join(tw, "mi_20200108.json"), obj5); wjson(os.path.join(tw, "mi_20200108.json.gz"), obj5, gz=True)
    wjson(os.path.join(tp, "otc_2020-01-08.json.gz"), tpex_json(D5, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
    # D6：上市 header_mismatch；上櫃 ok
    wjson(os.path.join(tw, "mi_20200109.json"), twse_json(D6, [("1101", "1", "1", "1", "1", "1")],
                                                          fields=["證券代號", "證券名稱", "成交股數", "成交筆數", "成交金額", "開盤", "最高價", "最低價", "收盤價", "漲跌"]))
    wjson(os.path.join(tp, "otc_2020-01-09.json.gz"), tpex_json(D6, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
    # FinMind
    def fmrow(code, d, o, h, l, c, v):
        return {"date": d, "stock_id": code, "Trading_Volume": v, "Trading_money": 1, "open": o, "max": h, "min": l, "close": c, "spread": 0, "Trading_turnover": 1}
    fmf = collections.defaultdict(list)
    fmf["1101"] += [fmrow("1101", D1, 10.0, 10.5, 9.9, 10.2, 1000), fmrow("1101", D2, 10.0, 10.0, 10.0, 10.0, 100),
                    fmrow("1101", D3, 1, 1, 1, 1, 1), fmrow("1101", D4, 10.0, 10.0, 10.0, 10.0, 100), fmrow("1101", D5, 10.0, 10.0, 10.0, 10.0, 100),
                    fmrow("1101", D6, 1, 1, 1, 1, 1), fmrow("1101", "2020-01-04", 1, 1, 1, 1, 1)]
    fmf["1102"] += [fmrow("1102", D1, 10.0, 10.5, 9.9, 10.004, 1000)]
    fmf["1103"] += [fmrow("1103", D1, 0, 0, 0, 0, 205)]
    fmf["1104"] += [fmrow("1104", D1, 10.0, 10.0, 10.0, 10.0, 300)]
    fmf["1105"] += [fmrow("1105", D1, 0, 0, 0, 0, 0)]
    fmf["1106"] += [fmrow("1106", D1, 10.0, 10.1, 9.9, 10.2, 100)]
    fmf["1107"] += [fmrow("1107", D1, 10.0, 10.0, 10.0, 10.0, 100)]
    fmf["1108"] += [fmrow("1108", D1, 10.0, 10.0, 10.0, 10.0, 100)]
    fmf["1109"] += [fmrow("1109", D1, 10.0, 10.0, 10.0, 10.0, 100)]
    fmf["1111"] += [fmrow("1111", D1, 10.0, 10.0, 10.0, None, 100)]
    fmf["1112"] += [fmrow("1112", D1, 0.1 + 0.2, 0.1 + 0.2, 0.1 + 0.2, 0.1 + 0.2, 100)]
    fmf["6101"] += [fmrow("6101", D1, 0, 0, 0, 0, 100), fmrow("6101", D3, 1, 1, 1, 1, 100), fmrow("6101", D4, 1, 1, 1, 1, 100)]
    fmf["6102"] += [fmrow("6102", D1, 1.0, 1.0, 1.0, 1.0, 100)]
    fmf["9999"] += [fmrow("9999", D1, 43.49, 58.1, 51.2, 56.8, 100), fmrow("9999", D1 + "x", 1, 1, 1, 1, 1)]
    for code, rows in fmf.items():
        wjson(os.path.join(fm, f"TaiwanStockPrice__{code}.json"), {"msg": "success", "status": 200, "data": rows})
    wjson(os.path.join(fm, "TaiwanStockPrice__1110.json"), {"msg": "success", "status": 200, "data": [fmrow("1110", D1, 10.0, 10.0, 10.0, 10.0, 100)]})
    wjson(os.path.join(fm, "TaiwanStockPrice__1110__2008_2019.json"), {"msg": "success", "status": 200, "data": [fmrow("1110", D1, 10.0, 10.0, 10.0, 10.0, 100)]})
    wjson(os.path.join(fm, "TaiwanStockPriceAdj__1101__2008.json"), {"msg": "success", "status": 200, "data": [fmrow("1101", D1, 1, 1, 1, 1, 1)]})
    # A2 建置
    a2 = os.path.join(D, "derived", "security_master", "20200101T000000Z_test"); os.makedirs(a2)
    open(os.path.join(a2, "MANIFEST.json"), "w").write("{}")
    s = lambda p: sha(p)
    qo = [("2020-01-02", "twse", s(os.path.join(tw, "mi_20200102.json"))), ("2020-01-02", "tpex", s(os.path.join(tp, "otc_2020-01-02.json.gz"))),
          ("2020-01-03", "twse", s(os.path.join(tw, "mi_20200103.json"))),
          ("2020-01-07", "twse", "0" * 64),
          ("2020-01-08", "twse", s(os.path.join(tw, "mi_20200108.json.gz"))), ("2020-01-08", "tpex", s(os.path.join(tp, "otc_2020-01-08.json.gz"))),
          ("2020-01-09", "tpex", s(os.path.join(tp, "otc_2020-01-09.json.gz")))]
    with gzip.open(os.path.join(a2, "quote_observation.csv.gz"), "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["date", "market", "code", "name_on_date", "volume_state", "close_state", "source_file", "source_sha256", "table_title"])
        for d, m, h in qo:
            w.writerow([d, m, "X", "", "", "", "", h, ""])
    in_table = [("2020-01-02", "twse", c) for c in ("1101", "1102", "1103", "1104", "1105", "1106", "1109", "1110", "1112", "1113")] + \
               [("2020-01-02", "tpex", c) for c in ("6101", "6102", "1109", "1108")] + \
               [("2020-01-03", "twse", "1101"), ("2020-01-07", "twse", "1101"), ("2020-01-07", "tpex", "6101"),
                ("2020-01-08", "twse", "1101"), ("2020-01-08", "tpex", "6101"), ("2020-01-09", "tpex", "6101")]
    with gzip.open(os.path.join(a2, "daily_view.csv.gz"), "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["date", "market", "code", "segment_id", "in_table"])
        for d, m, c in in_table:
            w.writerow([d, m, c, "", "1"])
        w.writerow(["2020-01-02", "twse", "1107", "", "0"])   # 1107：本次官方表有，但 A2 in_table=0
    # v3 明細
    os.makedirs(os.path.join(D, "qc"))
    v3 = {"C_股價_OHLC不一致_無官方行情、依ISIN推測掛牌前": {"by_dataset": {}, "items": [["TaiwanStockPrice__9999.json", D1, 43.49, 58.1, 51.2, 56.8]]},
          "C_股價_有量但四價皆為0": {"by_dataset": {}, "items": [["TaiwanStockPrice__1103.json", D1, 205.0], ["TaiwanStockPrice__6101.json", D1, 100.0],
                                                             ["TaiwanStockPrice__6101.json", D1, 100.0], ["TaiwanStockPrice__7777.json", D1, 5.0]]},
          "C_股價_部分價格為0": {"by_dataset": {}, "items": []},
          "C_還原股價_OHLC不一致_x": {"by_dataset": {}, "items": [["TaiwanStockPriceAdj__1101__2008.json", D1, 1, 1, 1, 1]]}}
    json.dump(v3, open(os.path.join(D, "qc", "v3_detail.json"), "w", encoding="utf-8"), ensure_ascii=False)
    return D


D = setup()
OUT = os.path.join(D, "derived", "price_check")
out1, summ = P.build(D, OUT)

def rd(name):
    with gzip.open(os.path.join(out1, name), "rt", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))
fmr = rd("finmind_reconciliation.csv.gz"); pan = rd("official_price_panel.csv.gz"); stt = rd("official_read_status.csv.gz"); oo = rd("official_only.csv.gz")
cls = collections.defaultdict(list)
for r in fmr:
    cls[(r["code"], r["date"])].append(r)
C = lambda code, d="2020-01-02": [r["class"] for r in cls[(code, d)]]
R = lambda code, d="2020-01-02": cls[(code, d)][0]

# 守恆
n_in = sum(len(json.load(open(os.path.join(D, "fm", "raw", f), encoding="utf-8"))["data"]) for f in os.listdir(os.path.join(D, "fm", "raw")) if f.startswith("TaiwanStockPrice__"))
check(summ["fm_rows_input"] == n_in == summ["fm_rows_classified"] == len(fmr), f"每個 FinMind 輸入列恰一結果（輸入 {n_in}、輸出 {len(fmr)}）")
check(len({(r["fm_file"], r["fm_row"]) for r in fmr}) == len(fmr), "輸出無重複（檔名＋列索引唯一）")
check(not any("Adj" in r["fm_file"] for r in fmr), "不讀 TaiwanStockPriceAdj")

# 讀取狀態
S = {(r["date"], r["market"]): r for r in stt}
check(S[("2020-01-03", "tpex")]["status"] == "missing_file" and S[("2020-01-03", "tpex")]["status_json"] == "absent" and S[("2020-01-03", "tpex")]["status_gz"] == "absent", "無檔：missing_file、兩檔 absent")
check(S[("2020-01-06", "tpex")]["status"] == "file_conflict" and S[("2020-01-06", "tpex")]["status_json"] == "ok" and S[("2020-01-06", "tpex")]["status_gz"] == "table_not_found", "雙檔一 ok 一失敗 → file_conflict，兩狀態保留")
check(S[("2020-01-06", "twse")]["status"] == "both_failed" and S[("2020-01-06", "twse")]["status_json"] == "date_mismatch" and S[("2020-01-06", "twse")]["status_gz"] == "table_not_found", "雙檔以不同原因失敗 → both_failed，兩原因保留")
check(S[("2020-01-08", "twse")]["status"] == "ok" and S[("2020-01-08", "twse")]["used_file"].endswith(".json.gz") and S[("2020-01-08", "twse")]["sha_json"] and S[("2020-01-08", "twse")]["sha_gz"], "雙檔內容相同 → 採用 .gz，兩雜湊皆記錄")
check(S[("2020-01-09", "twse")]["status"] == "header_mismatch", "必要欄位缺 → header_mismatch")
check(S[("2020-01-07", "twse")]["sha_state"] == "mismatch" and S[("2020-01-07", "tpex")]["sha_state"] == "a2_missing", "A2 雜湊不同 → mismatch；A2 無觀測 → a2_missing")

# 分類
check(C("1101") == ["V1"], f"V1：價格精確相等（{C('1101')}）")
check(C("1102") == ["E1"] and R("1102")["float_repr_only"] == "0" and "close" in R("1102")["reasons"], "E1：官方 10.00 vs FinMind 10.004 不相等，float_repr_only=0")
check(C("1112") == ["E1"] and R("1112")["float_repr_only"] == "1", "E1：0.1+0.2 vs 0.30 → float_repr_only=1（僅診斷，類別仍 E1）")
check(C("1103") == ["V2"] and R("1103")["volume_match"] == "equal", "V2：證交所 -- 有量，量相等")
check(C("6101") == ["V2"] and R("6101")["volume_match"] == "unequal", "V2：櫃買空白、官方量 0、FinMind 量 100 → 價格一致、量不一致（不影響類別）")
check(C("6102") == ["E2"], "E2：官方無 OHLC、FinMind 有價")
check(C("1104") == ["E3"] and "partial" in R("1104")["reasons"], "E3：官方部分缺值")
check(C("1105") == ["E3"] and "official_duplicate" in R("1105")["reasons"] and len(json.loads(R("1105")["official_rows"])) == 2, "E3：官方重複列（含 no_ohlc），official_rows 保存全部 2 列")
check(C("1106") == ["E3"] and "ohlc_inconsistent" in R("1106")["reasons"], "E3：官方 OHLC 不一致")
check(C("1107") == ["U4"] and "presence_twse:ours=1,a2=0" in R("1107")["reasons"], "U4：本次官方表有、A2 in_table=0")
check(C("1108") == ["U4"] and "presence_tpex:ours=0,a2=1" in R("1108")["reasons"], "U4：本次兩表皆無、A2 上櫃 in_table=1")
check(C("1109") == ["U3"], "U3：兩市場表內皆有且 A2 一致")
check(C("9999") == ["U1"], "U1：兩表皆無且 A2 無列（未在任何官方表出現的代號不歸 U3）")
check(C("1110") == ["F1", "F1"], "F1：主檔與 __2008_2019 分段檔同日重複，兩列皆 F1")
check(C("1111") == ["F2"] and "fm_close_invalid" in R("1111")["reasons"], "F2：FinMind 收盤為 null")
check(C("9999", '"2020-01-02x"') == ["F2"] or any(r["class"] == "F2" and "fm_date_invalid" in r["reasons"] for r in fmr), "F2：FinMind 日期無效")
check(C("1101", "2020-01-03") == ["U2"] and "official_tpex_status=missing_file" in R("1101", "2020-01-03")["reasons"], "U2：上市表有此代號、但上櫃缺檔 → 不得進入 E／V")
check(C("1101", "2020-01-06") == ["U2"] and C("6101", "2020-01-06") == ["U2"], "U2：file_conflict／both_failed 當日")
check(C("1101", "2020-01-04") == ["U2"], "U2：非交易日（兩市場皆無檔）")
check(C("1101", "2020-01-07") == ["U4"] and "sha_twse=mismatch" in R("1101", "2020-01-07")["reasons"] and "sha_tpex=a2_missing" in R("1101", "2020-01-07")["reasons"],
      "U4：A2 雜湊不同與 A2 缺觀測都列原因，不視為一致")
check(C("6101", "2020-01-07") == ["U4"], "U4：A2 缺觀測的市場（a2_missing）不得進入 E／V")
check(C("1101", "2020-01-08") == ["V1"], "雙檔相同採用 .gz 後可正常比較 → V1")
check(C("1101", "2020-01-09") == ["U2"] and "official_twse_status=header_mismatch" in R("1101", "2020-01-09")["reasons"], "U2：header_mismatch 當日")

# 官方面板
PN = {(r["date"], r["market"], r["code"], r["row_index"]): r for r in pan}
p1103 = [r for r in pan if r["code"] == "1103"][0]
check(p1103["ohlc_state"] == "no_ohlc" and p1103["price_fields_ok"] == "0" and p1103["volume_raw"] == "205" and p1103["volume_state"] == "num", "面板：no_ohlc 不是有效價格列，量原值與狀態保存")
p1105 = [r for r in pan if r["code"] == "1105"]
check(len(p1105) == 2 and all("official_duplicate" in r["price_issues"] and r["price_fields_ok"] == "0" for r in p1105), "面板：重複列兩列都標 official_duplicate、不可用")
p1101 = [r for r in pan if r["code"] == "1101" and r["date"] == "2020-01-02"][0]
check(p1101["ohlc_state"] == "ohlc_all" and p1101["price_fields_ok"] == "1" and p1101["source_sha256"], "面板：正常列 price_fields_ok=1、有來源雜湊")
check(not [r for r in pan if r["date"] in ("2020-01-06", "2020-01-09") and r["market"] == "twse"], "面板：讀取非 ok 的日期不產生面板列")
check(any(r["code"] == "1113" for r in oo) and not any(r["code"] == "1101" and r["date"] == "2020-01-02" for r in oo), "官方獨有：1113 列入、FinMind 有的不列")

# 官方列判定（單元）
cells, st, iss, ex = P.official_row({"open": "1", "high": "--", "low": "abc", "close": ""})
check(st == "unparsable" and "unparsable" in iss, "ohlc_state 優先序：有 bad 欄 → unparsable")
cells, st, iss, ex = P.official_row({"open": "0", "high": "1", "low": "0", "close": "1", "volume": "", "trades": "x", "money": "1,000"})
check(st == "ohlc_all" and "nonpositive" in iss and ex["volume"][0] == "blank" and ex["trades"][0] == "bad" and ex["money"] == ("num", P.Decimal("1000")), "nonpositive；量等欄三態保存")

# v3 對照
v3r = json.load(open(os.path.join(out1, "v3_reconcile.json"), encoding="utf-8"))
check(v3r["by_category"]["OHLC不一致"]["v3"] == 1 and v3r["by_category"]["OHLC不一致"]["ours"] >= 1, "v3：OHLC 不一致合併相位後可對應")
check(v3r["v3_more"] == 2 and any(e[1] == "TaiwanStockPrice__7777.json" for e in v3r["v3_more_examples"]) and any(e[1] == "TaiwanStockPrice__6101.json" and e[4] == 1 for e in v3r["v3_more_examples"]),
      f"v3：多重集合比對（v3 重複鍵多 1、v3 獨有 1）（v3_more={v3r['v3_more']}）")
check(any(e[1] == "TaiwanStockPrice__6101.json" and e[4] == 2 for e in v3r["v3_duplicate_keys"]), "v3：內部重複鍵與次數列出")
check("還原股價" not in json.dumps(v3r, ensure_ascii=False) and v3r["v3_items"] == 5, f"v3：只取股價類（還原股價不在本案對照；v3 項目 {v3r['v3_items']}）")
vm = rd("v3_mapping.csv.gz")
check(any(r["fm_file"] == "TaiwanStockPrice__9999.json" and r["class"] == "U1" and r["in_v3_detail"] == "1" for r in vm), "v3 對照：每個重現項目連到唯一 FinMind 列與其類別")

# 抽樣
sm = json.load(open(os.path.join(out1, "samples.json"), encoding="utf-8"))
check(all(len(sm[c]["picked"]) == min(10, sm[c]["class_rows"]) for c in P.CLASSES) and sm["V1"]["class_rows"] == summ["classes"]["V1"]["rows"], "抽樣 min(10, n)，空類註明")

# 可重現
out2, _ = P.build(D, OUT)
same = all(sha(os.path.join(out1, f)) == sha(os.path.join(out2, f)) for f in os.listdir(out1) if f != "MANIFEST.json")
check(same, "同輸入兩次建置，除 MANIFEST 外輸出雜湊完全相同")
m1 = json.load(open(os.path.join(out1, "MANIFEST.json"), encoding="utf-8"))
check(m1["a2_build"] == "20200101T000000Z_test" and any(p.endswith("mi_20200102.json") for p, h in m1["inputs"]) and m1["outputs"], "MANIFEST：A2 建置、輸入檔雜湊、輸出雜湊")
dirs = [d for d in os.listdir(OUT) if os.path.isdir(os.path.join(OUT, d))]
check(len(dirs) == 2 and out1 != out2 and not any(d.startswith("pc_") for d in dirs), f"建置目錄不覆寫（兩次各一目錄）、暫存目錄已清除（{dirs}）")

# 抽樣：序號完全依規則
with gzip.open(os.path.join(out1, "finmind_reconciliation.csv.gz"), "rt", encoding="utf-8", newline="") as f:
    order = collections.defaultdict(list)
    for r in csv.DictReader(f):
        order[r["class"]].append([r["date"], r["market_used"], r["code"], r["fm_file"], int(r["fm_row"])])
import random as _rnd
exp_ok = True
for c in P.CLASSES:
    n = len(order[c]); rnd = _rnd.Random(int(hashlib.sha256(c.encode()).hexdigest()[:16], 16))
    idx = set(rnd.sample(range(n), min(10, n))) if n else set()
    exp = [order[c][i] for i in sorted(idx)]
    exp_ok = exp_ok and exp == sm[c]["picked"]
check(exp_ok, "抽樣：各類選中的序號與規則（固定種子、輸出檔順序）完全一致")
sv = json.load(open(os.path.join(out1, "samples_verification.json"), encoding="utf-8"))
check(sv["checked"] == sum(len(sm[c]["picked"]) for c in P.CLASSES) and sv["failed"] == 0,
      f"抽樣核對：逐筆回原始證據重查全部通過（{sv['passed']}/{sv['checked']}；失敗：{[x for x in sv['items'] if not x['passed']][:2]}）")
check(summ["acceptance"]["build_complete"] is True and not os.path.exists(os.path.join(out1, "INCOMPLETE")), "完整輸入 → build_complete=True、無 INCOMPLETE")

# 故意破壞抽樣證據：核對必須失敗
A2DIR = os.path.join(D, "derived", "security_master", "20200101T000000Z_test")
def tamper(mutate, label, expect_key):
    t = tempfile.mkdtemp(prefix="tamper_")
    for f in os.listdir(out1):
        shutil.copy(os.path.join(out1, f), t)
    p = os.path.join(t, "finmind_reconciliation.csv.gz")
    with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
        rr = list(csv.DictReader(f))
    hdr = list(rr[0].keys())
    rr = mutate(rr)
    with gzip.open(p, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=hdr); w.writeheader(); w.writerows(rr)
    v = P.verify_samples(D, t, A2DIR)
    bad = [x for x in v["items"] if not x["passed"]]
    check(v["failed"] > 0 and any(expect_key(x) for x in bad), f"破壞證據：{label} → 核對失敗（失敗 {v['failed']}）")
    shutil.rmtree(t, ignore_errors=True)
def mut(cond, fn):
    def m(rows):
        for r in rows:
            if cond(r): fn(r)
        return rows
    return m
def drop_e3(r):
    o = json.loads(r["official_rows"]); r["official_rows"] = json.dumps(o[:1], ensure_ascii=False)
tamper(mut(lambda r: r["code"] == "1105", drop_e3), "E3 漏掉一列同鍵官方列", lambda x: x["fm_file"].endswith("1105.json"))
tamper(mut(lambda r: r["code"] == "1101" and r["date"] == "2020-01-02", lambda r: r.__setitem__("official_rows", "[]")), "V1 官方證據清空", lambda x: x["class"] == "V1")
tamper(mut(lambda r: r["code"] == "1111", lambda r: r.__setitem__("reasons", r["reasons"].replace("fm_close_invalid", "fm_open_invalid"))), "F2 原因被改", lambda x: x["class"] == "F2")
tamper(mut(lambda r: r["code"] == "1101" and r["date"] == "2020-01-03", lambda r: r.__setitem__("status_tpex", "ok")), "U2 狀態偽造為 ok", lambda x: x["class"] == "U2")
tamper(mut(lambda r: r["code"] == "1109", lambda r: r.__setitem__("a2_tpex", "0")), "U3 的 A2 紀錄被改", lambda x: x["class"] == "U3")
tamper(mut(lambda r: r["code"] == "1101" and r["date"] == "2020-01-07", lambda r: r.__setitem__("sha_state_twse", "match")), "U4 雜湊狀態偽造為 match", lambda x: x["class"] == "U4")
tamper(lambda rows: [r for r in rows if not (r["code"] == "1102")], "抽中列被刪除", lambda x: x["fm_file"].endswith("1102.json"))
tamper(mut(lambda r: r["code"] == "1106", lambda r: r.__setitem__("class", "V1")), "類別被改（E3→V1）", lambda x: x["fm_file"].endswith("1106.json"))
tamper(mut(lambda r: r["fm_file"] == "TaiwanStockPrice__1102.json", lambda r: r.__setitem__("code", "1101")), "輸出代號被改", lambda x: x["fm_file"].endswith("1102.json"))
tamper(mut(lambda r: r["fm_file"] == "TaiwanStockPrice__1102.json", lambda r: r.__setitem__("date", "2020-01-08")), "輸出日期被改", lambda x: x["fm_file"].endswith("1102.json"))
tamper(mut(lambda r: r["fm_file"] == "TaiwanStockPrice__1102.json", lambda r: r.__setitem__("fm_stock_id", "9999")), "輸出 fm_stock_id 被改", lambda x: x["fm_file"].endswith("1102.json"))
# 使用市場：輸出與 samples.json 同時改成相同錯值（U1 原本無市場）→ 仍須失敗
def tamper_market():
    t = tempfile.mkdtemp(prefix="tamper_")
    for f in os.listdir(out1):
        shutil.copy(os.path.join(out1, f), t)
    p = os.path.join(t, "finmind_reconciliation.csv.gz")
    with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
        rr = list(csv.DictReader(f))
    hdr = list(rr[0].keys())
    for r in rr:
        if r["code"] == "9999" and r["class"] == "U1":
            r["market_used"] = "twse"
    with gzip.open(p, "wt", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=hdr); w.writeheader(); w.writerows(rr)
    sj = json.load(open(os.path.join(t, "samples.json"), encoding="utf-8"))
    for x in sj["U1"]["picked"]:
        x[1] = "twse"
    json.dump(sj, open(os.path.join(t, "samples.json"), "w", encoding="utf-8"), ensure_ascii=False)
    v = P.verify_samples(D, t, A2DIR)
    check(v["failed"] > 0 and any(x["class"] == "U1" and not x["passed"] for x in v["items"]), "破壞證據：U1 的使用市場在輸出與抽樣身分同時被改 → 核對失敗")
    shutil.rmtree(t, ignore_errors=True)
tamper_market()
def raw_edit(r):
    o = json.loads(r["official_rows"]); o[0]["raw"]["close"] = "99.99"; r["official_rows"] = json.dumps(o, ensure_ascii=False)
tamper(mut(lambda r: r["fm_file"] == "TaiwanStockPrice__1102.json", raw_edit), "官方證據原始收盤被改", lambda x: x["fm_file"].endswith("1102.json"))
def tix_edit(r):
    o = json.loads(r["official_rows"]); o[0]["table_index"] = 0; r["official_rows"] = json.dumps(o, ensure_ascii=False)
tamper(mut(lambda r: r["fm_file"] == "TaiwanStockPrice__1102.json", tix_edit), "官方證據表索引被改", lambda x: x["fm_file"].endswith("1102.json"))
# 日期規格一致：主流程與獨立核對對同一檔得到相同狀態
dd = tempfile.mkdtemp()
for lab, obj, mk in [("上櫃表內日期多字元", tpex_json("2020-01-15", [("6101", "1", "1", "1", "1", "1")], table_date="109/01/15x"), "tpex"),
                     ("上櫃表內日期用 -", tpex_json("2020-01-15", [("6101", "1", "1", "1", "1", "1")], table_date="109-01-15"), "tpex"),
                     ("上市表名日期用 /", twse_json("2020-01-15", [("1101", "1", "1", "1", "1", "1")], title_date="109/01/15"), "twse"),
                     ("上市表名四位數民國年", twse_json("2020-01-15", [("1101", "1", "1", "1", "1", "1")], title_date="0109年01月15日"), "twse"),
                     ("上櫃表內日期全形數字", tpex_json("2020-01-15", [("6101", "1", "1", "1", "1", "1")], table_date="１０９/０１/１５"), "tpex"),
                     ("上市表名全形數字", twse_json("2020-01-15", [("1101", "1", "1", "1", "1", "1")], title_date="１０９年０１月１５日"), "twse"),
                     ("上櫃正常", tpex_json("2020-01-15", [("6101", "1", "1", "1", "1", "1")]), "tpex"),
                     ("上市正常", twse_json("2020-01-15", [("1101", "1", "1", "1", "1", "1")]), "twse")]:
    pth = os.path.join(dd, "x.json"); wjson(pth, obj)
    a1 = P.parse_one(pth, mk, "2020-01-15")[0]; a2s = P._iv_one(pth, mk, "2020-01-15")[0]
    check(a1 == a2s, f"日期規格一致：{lab}（主流程 {a1}、獨立核對 {a2s}）")
shutil.rmtree(dd, ignore_errors=True)
m2 = json.load(open(os.path.join(out2, "MANIFEST.json"), encoding="utf-8"))
strip = lambda m: {k: v for k, v in m.items() if k not in ("build_time_utc", "build_dir")}
check(strip(m1) == strip(m2), "MANIFEST 除建置時間與目錄名外完全相同（含輸出雜湊）")
check(set(m1["direct_inputs"]) == {"qc/v3_detail.json", "a2/quote_observation.csv.gz", "a2/daily_view.csv.gz"}, "MANIFEST 記錄 v3 明細與 A2 兩檔雜湊")
check("fm_stock_id" in fmr[0] and fmr[0]["fm_stock_id"] == fmr[0]["code"], "輸出原始 stock_id")
check(all(f"{k}_{x}" in pan[0] for k in ("open", "volume", "money") for x in ("raw", "state", "num")) and p1101["open_num"] == "10.00", "面板含逐欄原值、狀態、數值")
check(any(r["class"] == "F2" and r["status_twse"] == "not_queried" for r in fmr), "無效日期列的官方狀態標 not_queried（未查詢）")
shutil.rmtree(D, ignore_errors=True)

# ---------- 第二組資料：補充邊界 ----------
D = setup()
tw = os.path.join(D, "twse_pc", "pit_raw"); tp = os.path.join(D, "tpex_daily", "raw"); fmd = os.path.join(D, "fm", "raw")
E1d, E2d, E3d = "2020-01-10", "2020-01-13", "2020-01-14"
a = twse_json(E1d, [("2101", "10.00", "10.00", "10.00", "10.00", "100")]); b = json.loads(json.dumps(a))
b["tables"][1]["data"][0][3] = "999"   # 只改「成交筆數」（非比較欄）
wjson(os.path.join(tw, "mi_20200110.json"), a); wjson(os.path.join(tw, "mi_20200110.json.gz"), b, gz=True)
wjson(os.path.join(tp, "otc_2020-01-10.json.gz"), tpex_json(E1d, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
wjson(os.path.join(tw, "mi_20200113.json"), twse_json(E2d, [("2101", "10.00", "10.00", "10.00", "10.00", "100")]))
wjson(os.path.join(tp, "otc_2020-01-13.json.gz"), tpex_json(E2d, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
wjson(os.path.join(tw, "mi_20200114.json"), twse_json(E3d, [
    ("2201", "10.00", "10.00", "10.00", "10.00", "100"),
    ("2202", "10.00", "10.00", "10.00", "10.00", "100"), ("2202", "10.00", "10.00", "10.00", "10.00", "100"), ("2202", "--", "--", "--", "--", "0"),
    ("2203", "0.30", "0.30", "0.30", "0.30", "100"), ("2204", "0.30", "0.30", "0.30", "0.30", "100"),
    ("2205", "1.00", "1.00", "1.00", "1.00", "1"), ("2206", "1.00", "1.00", "1.00", "1.00", "1"),
    ("2207", "1.00", "1.00", "1.00", "1.00", "1"), ("2208", "1.00", "1.00", "1.00", "1.00", "1")]))
wjson(os.path.join(tp, "otc_2020-01-14.json.gz"), tpex_json(E3d, [("6101", "1.00", "1.00", "1.00", "1.00", "100")]), gz=True)
def fr(code, d, o, h, l, c, v, sid="same"):
    r = {"date": d, "Trading_Volume": v, "open": o, "max": h, "min": l, "close": c}
    if sid == "same": r["stock_id"] = code
    elif sid is not None: r["stock_id"] = sid
    return r
extra = {"2101": [fr("2101", E1d, 10.0, 10.0, 10.0, 10.0, 100), fr("2101", E2d, 10.0, 10.0, 10.0, 10.0, 100)],
         "2201": [fr("2201", E3d, 10.0, 10.0, 10.0, 10.0, 100)], "2202": [fr("2202", E3d, 10.0, 10.0, 10.0, 10.0, 100)],
         "2203": [fr("2203", E3d, 0.300000001, 0.3, 0.3, 0.3, 100)], "2204": [fr("2204", E3d, 0.3000000011, 0.3, 0.3, 0.3, 100)],
         "2205": [fr("2205", E3d, 1.0, 1.0, 1.0, float("nan"), 1)], "2206": [fr("2206", E3d, 1.0, float("inf"), 1.0, 1.0, 1)],
         "2207": [fr("2207", E3d, 1.0, 1.0, 1.0, 1.0, 1, sid="9999")], "2208": [fr("2208", E3d, 1.0, 1.0, 1.0, 1.0, 1, sid=None)]}
for code, rows in extra.items():
    open(os.path.join(fmd, f"TaiwanStockPrice__{code}.json"), "w", encoding="utf-8").write(json.dumps({"msg": "success", "status": 200, "data": rows}))
open(os.path.join(fmd, "TaiwanStockPrice__BAD.json"), "w").write("{not json")
a2d = os.path.join(D, "derived", "security_master", "20200101T000000Z_test")
with gzip.open(os.path.join(a2d, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
    qo = list(csv.reader(f))
qo += [[E1d, "twse", "X", "", "", "", "", sha(os.path.join(tw, "mi_20200110.json")), ""], [E1d, "tpex", "X", "", "", "", "", sha(os.path.join(tp, "otc_2020-01-10.json.gz")), ""],
       [E2d, "twse", "X", "", "", "", "", sha(os.path.join(tw, "mi_20200113.json")), ""], [E2d, "twse", "Y", "", "", "", "", "1" * 64, ""],
       [E2d, "tpex", "X", "", "", "", "", sha(os.path.join(tp, "otc_2020-01-13.json.gz")), ""],
       [E3d, "twse", "X", "", "", "", "", sha(os.path.join(tw, "mi_20200114.json")), ""], [E3d, "tpex", "X", "", "", "", "", sha(os.path.join(tp, "otc_2020-01-14.json.gz")), ""]]
with gzip.open(os.path.join(a2d, "quote_observation.csv.gz"), "wt", encoding="utf-8", newline="") as f:
    csv.writer(f).writerows(qo)
with gzip.open(os.path.join(a2d, "daily_view.csv.gz"), "rt", encoding="utf-8") as f:
    dvr = list(csv.reader(f))
dvr += [[E2d, "twse", "2101", "", "1"], [E3d, "tpex", "2201", "", "1"]] + [[E3d, "twse", c, "", "1"] for c in ("2202", "2203", "2204", "2205", "2206", "2207", "2208")]
with gzip.open(os.path.join(a2d, "daily_view.csv.gz"), "wt", encoding="utf-8", newline="") as f:
    csv.writer(f).writerows(dvr)
v3 = json.load(open(os.path.join(D, "qc", "v3_detail.json"), encoding="utf-8"))
v3["C_股價_部分價格為0"]["items"] = [[f"TaiwanStockPrice__Z{i:03d}.json", "2020-01-02", 1.0, 0.0, 0.0, 0.0] for i in range(250)]
json.dump(v3, open(os.path.join(D, "qc", "v3_detail.json"), "w", encoding="utf-8"), ensure_ascii=False)
outB, sB = P.build(D, os.path.join(D, "derived", "price_check"))
with gzip.open(os.path.join(outB, "finmind_reconciliation.csv.gz"), "rt", encoding="utf-8", newline="") as f:
    rb = collections.defaultdict(list)
    for r in csv.DictReader(f):
        rb[(r["code"], r["date"])].append(r)
G = lambda code, d=E3d: rb[(code, d)][0]
check(G("2101", E1d)["class"] == "U2" and "official_twse_status=file_conflict" in G("2101", E1d)["reasons"], "雙檔只有非比較欄（成交筆數）不同 → file_conflict")
check(G("2101", E2d)["class"] == "U4" and "sha_twse=a2_multiple" in G("2101", E2d)["reasons"], "A2 同日多個雜湊 → a2_multiple → U4")
check(G("2201")["class"] == "U4" and "presence_twse:ours=1,a2=0" in G("2201")["reasons"] and "presence_tpex:ours=0,a2=1" in G("2201")["reasons"],
      "兩市場均讀得但 A2 市場相反 → U4，兩市場不一致都列原因")
r2202 = G("2202")
check(r2202["class"] == "E3" and len(json.loads(r2202["official_rows"])) == 3 and r2202["volume_match"] == "incomparable_official_duplicate",
      "三列官方重複 → E3、official_rows 3 列、量標不可比較")
check(G("2203")["class"] == "E1" and G("2203")["float_repr_only"] == "1", "差額恰為 1e-9 → float_repr_only=1（含等號）")
check(G("2204")["class"] == "E1" and G("2204")["float_repr_only"] == "0", "差額略大於 1e-9 → float_repr_only=0")
check(G("2205")["class"] == "F2" and "fm_close_invalid" in G("2205")["reasons"], "FinMind NaN → F2")
check(G("2206")["class"] == "F2" and "fm_high_invalid" in G("2206")["reasons"], "FinMind Inf → F2")
check(G("2207")["class"] == "F2" and "fm_stock_id_mismatch" in G("2207")["reasons"] and G("2207")["fm_stock_id"] == "9999", "stock_id 與檔名不符 → F2，輸出原始 stock_id")
check(G("2208")["class"] == "F2" and "fm_stock_id_missing" in G("2208")["reasons"], "stock_id 缺值 → F2（明訂政策）")
check(sB["acceptance"]["build_complete"] is False and any("讀取失敗" in b for b in sB["acceptance"]["blockers"]) and os.path.exists(os.path.join(outB, "INCOMPLETE")),
      "壞 FinMind 檔 → build_complete=False、寫 INCOMPLETE")
with gzip.open(os.path.join(outB, "v3_diff.csv.gz"), "rt", encoding="utf-8", newline="") as f:
    vd = list(csv.DictReader(f))
check(sum(1 for r in vd if r["side"] == "v3_more" and r["fm_file"].startswith("TaiwanStockPrice__Z")) == 250 and sB["v3"]["exact_multiset_match"] is False
      and sB["acceptance"]["needs_explanation"], "v3 差異超過 200 → v3_diff.csv.gz 完整列出 250 筆，並標需說明")
check(sB["samples_verification"]["failed"] == 0 and sB["samples_verification"]["checked"] == sB["samples_verification"]["picked"] > 0,
      f"第二組資料抽樣核對全部通過（{sB['samples_verification']}）")
shutil.rmtree(D, ignore_errors=True)
print(f"\n{'全部通過' if not FAILS else f'失敗 {len(FAILS)} 項'}")
sys.exit(1 if FAILS else 0)
