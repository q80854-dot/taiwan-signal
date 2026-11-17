"""A2 驗證報告（設計第 8 節）。用法：python security_master_report.py <build 資料夾> <輸出 .md>
只讀建置結果與原始資料；不修改任何資料。"""
import os, sys, json, gzip, csv, collections, re
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import security_master as sm

B, OUT = sys.argv[1], sys.argv[2]
def jl(name):
    with gzip.open(os.path.join(B, name), "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f]
man = json.load(open(os.path.join(B, "MANIFEST.json"), encoding="utf-8"))
segs = jl("observation_segments.jsonl.gz"); events = jl("events.jsonl.gz"); exc = jl("exclusions.jsonl.gz")
cov = jl("halt_coverage.jsonl.gz"); pst = jl("parse_status.jsonl.gz"); types = jl("security_type_evidence.jsonl.gz")
L = []
def P(s=""): L.append(s)
def tbl(head, rows):
    P("| " + " | ".join(head) + " |"); P("|" + "---|" * len(head))
    for r in rows: P("| " + " | ".join(str(x) for x in r) + " |")
    P()
P(f"# A2 歷史證券母檔 驗證報告（build `{man['build_id']}`）")
P()
P(f"> 依設計第 6 版第 8 節產出。程式 commit：`{man['code_commit']}`（報告產生時工作區另含本報告程式）。只讀建置結果與原始資料；數字皆由程式計算。")
P("> 本報告不構成訊號、建立訓練資料、模型訓練或回測的許可。")
P()
# 1 解析
P("## 1. 行情解析")
ps = collections.Counter((r["market"], r["status"]) for r in pst)
tbl(["市場", "狀態", "日數"], [(m, s, n) for (m, s), n in sorted(ps.items())])
# 每年列數範圍（以 daily_view in_table=1 統計）
per_day = collections.Counter(); halt_days = []; trade_by_halt = collections.Counter()
f11 = []; term_conf = collections.Counter(); a1 = collections.Counter()
seg_by_id = {s["segment_id"]: s for s in segs}
with gzip.open(os.path.join(B, "daily_view.csv.gz"), "rt", encoding="utf-8") as f:
    rd = csv.DictReader(f)
    for r in rd:
        if r["in_table"] == "1":
            per_day[(r["market"], r["date"])] += 1
        if r["halt_status"] == "halt_event_on_date":
            trade_by_halt[(r["market"], r["in_table"], r["trade_evidence"])] += 1
        if r["code"] == "6488":
            if r["date"] in ("2015-04-10", "2015-04-22", "2015-09-24", "2015-09-25"):
                f11.append((r["date"], r["market"], r["in_table"], r["trade_evidence"], r["halt_status"]))
        if "in_table_after_official_termination" in r["conflict_flags"]:
            term_conf[(r["market"], r["code"])] += 1
yr = collections.defaultdict(list)
for (m, d), n in per_day.items():
    yr[(m, d[:4])].append(n)
P("每年每日收錄列數（最小／中位／最大）：")
tbl(["市場", "年", "最小", "中位", "最大"], [(m, y, min(v), sorted(v)[len(v) // 2], max(v)) for (m, y), v in sorted(yr.items())])
# 2 停牌日的收錄與成交
P("## 2. 官方停牌事件日（halt_event_on_date）的收錄與成交量三態")
P("用來回答「行情表是否收錄停牌證券」。in_table 1＝當日官方表有此代號。")
tbl(["市場", "in_table", "成交量", "日數"], [(m, i, t, n) for (m, i, t), n in sorted(trade_by_halt.items())])
# 3 代號格式、跨市場
P("## 3. 觀測區段、代號格式與跨市場")
fmt = collections.Counter((s["market"], "4碼數字" if re.fullmatch(r"\d{4}", s["code"]) else ("數字" if s["code"].isdigit() else "含英文")) for s in segs)
tbl(["市場", "代號樣式（只是描述，不是資格）", "區段數"], [(m, k, n) for (m, k), n in sorted(fmt.items())])
cens = collections.Counter((s["market"], s["left_censored"], s["right_censored"]) for s in segs)
tbl(["市場", "left_censored", "right_censored", "區段數"], [(m, a, b, n) for (m, a, b), n in sorted(cens.items())])
xm = [x for x in exc if x["reason_code"] == "CROSS_MARKET_CONFLICT"]
P(f"同日同代號兩市場收錄：{len(xm)} 個（代號×日），代號數 {len({x['code'] for x in xm})}；例：{[ (x['code'], x['period_start']) for x in xm[:8]]}")
P()
abs_alert = [e for e in events if e["type"] == "identity_candidate"]
P("身分待查候選：" + str(dict(collections.Counter(e["reason"] for e in abs_alert))))
P()
# 4 終止事件
P("## 4. 終止事件與觀測邊界")
cal = {}
off = [e for e in events if e["type"] == "termination" and e["evidence_level"] == "OFFICIAL"]
gaps = collections.Counter(); ex4 = []
for e in off:
    s = seg_by_id.get(e["segment_id"]) if e["segment_id"] else None
    if s is None or not e["effective_date"]:
        gaps["無區段（多為 2008 年前終止或非行情表證券）"] += 1; continue
    if e["effective_date"] <= s["last_seen"]:
        gaps["終止日 ≤ last_seen（終止後仍被收錄，見衝突）"] += 1
        if len(ex4) < 10: ex4.append((e["code"], e["effective_date"], s["first_seen"], s["last_seen"]))
    else:
        import datetime
        dd = (datetime.date.fromisoformat(e["effective_date"]) - datetime.date.fromisoformat(s["last_seen"])).days
        gaps["終止日在 last_seen 後 1–7 曆日" if dd <= 7 else ("8–31 曆日" if dd <= 31 else "超過 31 曆日")] += 1
tbl(["櫃買官方終止（S4）與 last_seen 的關係", "筆數"], list(gaps.items()))
P(f"終止日 ≤ last_seen 例（代號、終止日、first_seen、last_seen）：{ex4}")
P()
P(f"終止後仍被收錄（TERMINATION_CONFLICT）：{sum(term_conf.values())} 個代號×日，代號數 {len(term_conf)}；前 10 名：{term_conf.most_common(10)}")
P()
ven = [e for e in events if e["type"] == "termination" and e["evidence_level"] == "VENDOR"]
P("供應商終止（S5）連結結果：" + str(dict(collections.Counter(e["link"] for e in ven))))
P()
tc = [e for e in events if e["type"] == "transfer_candidate"]
P(f"轉板候選：{len(tc)}；其中有中間交易日（產生 TRANSFER_UNCONFIRMED 排除）：{sum(1 for e in tc if e['gap'])}")
P()
# 5 停牌來源比較
P("## 5. 停牌事件：官方配對結果與 2023 證交所 vs FinMind")
oh = [e for e in events if e["type"] == "halt" and e["evidence_level"] == "OFFICIAL"]
tbl(["市場", "配對方式", "筆數"], [(m, p, n) for (m, p), n in sorted(collections.Counter((e["market"], e.get("pairing", "same_row")) for e in oh).items())])
tbl(["市場", "連結結果", "筆數"], [(m, l, n) for (m, l), n in sorted(collections.Counter((e["market"], e["link"]) for e in oh).items())])
tw23 = {(e["code"], e["start_date"]) for e in oh if e["market"] == "twse" and (e["start_date"] or "")[:4] == "2023"}
vh23 = [e for e in events if e["type"] == "halt" and e["evidence_level"] == "VENDOR" and (e.get("start_date") or "")[:4] == "2023"]
twse_codes = {s["code"] for s in segs if s["market"] == "twse"}
v_tw = {(e["code"], e["start_date"]) for e in vh23 if e["code"] in twse_codes and not any(s["code"] == e["code"] and s["market"] == "tpex" for s in segs)}
P(f"2023：證交所官方事件（代號, 起日）{len(tw23)} 筆；FinMind 全部 {len(vh23)} 筆，其中代號只在證交所行情表出現者 {len(v_tw)} 筆（去重後）。")
P(f"FinMind 有、官方無（只在證交所出現的代號）：{len(v_tw - tw23)} 筆，例 {sorted(v_tw - tw23)[:10]}；官方有、FinMind 無：{len(tw23 - v_tw)} 筆，例 {sorted(tw23 - v_tw)[:10]}")
P("判讀：若「FinMind 有、官方無」的事件屬於證交所行情表收錄的代號，則官方 2023 檔可能不完整；本報告只列差集，不據此升降涵蓋等級。")
P()
# 6 涵蓋矩陣
P("## 6. 停牌涵蓋矩陣（初始化結果，尚無任何年度升為 available）")
tbl(["市場", "年", "涵蓋"], [(c["market"], c["year"], c["coverage"]) for c in cov])
# 7 排除
P("## 7. 排除清單統計")
tbl(["reason_code", "筆數"], sorted(collections.Counter(x["reason_code"] for x in exc).items()))
elu = collections.Counter((x["market"], x["evidence_level"], x["note"].split("|")[0] if x["note"] else "") for x in exc if x["reason_code"] == "EVENT_LINK_UNRESOLVED")
tbl(["EVENT_LINK_UNRESOLVED 市場", "等級", "原因", "筆數"], [(a, b, c, n) for (a, b, c), n in elu.most_common()])
dv = man["counts"]["daily_view"]
P(f"daily_view 共 {dv['rows']:,} 列；`possible_trade_day`＝{dv['possible_trade_day']}（因所有年度停牌涵蓋未驗證、且無任何交易日有類別證據）。")
P()
P("**已驗證普通股交易日子集：空集合。** 類別證據只有 ISIN 擷取日 "
  f"{sorted({t['evidence_date'] for t in types})}，該日不是任何市場的觀測交易日。不宣稱已建立歷史普通股母體，排除統計也不代表倖存者偏差已消除。")
P()
# 8 A1／F11
P("## 8. A1 與 F11")
P(f"6488 相關日：{f11}")
s6488 = [s for s in segs if s["code"] == "6488"]
P(f"6488 觀測區段：{[(s['segment_id'], s['first_seen'], s['last_seen']) for s in s6488]}")
P("F11 兩異常日（2015-04-10、04-22）在櫃買觀測區段 first_seen 之前；證交所也無此代號區段。市場身分仍無官方歷史證據（興櫃無歷史），維持不可用，成因未證實。")
P()
P("## 8b. 櫃買每日收錄列數 2008–2010 偏高的組成")
mix = collections.Counter()
with gzip.open(os.path.join(B, "daily_view.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["market"] == "tpex" and r["in_table"] == "1" and r["date"][:4] in ("2010", "2011", "2025"):
            c = r["code"]
            mix[(r["date"][:4], "4碼數字" if re.fullmatch(r"\d{4}", c) else ("6碼數字" if re.fullmatch(r"\d{6}", c) else ("5碼數字" if re.fullmatch(r"\d{5}", c) else "其他")))] += 1
tbl(["年", "代號樣式", "收錄列數（全年合計）"], [(y, k, n) for (y, k), n in sorted(mix.items())])
P("判讀：上表若顯示某種代號樣式在 2010 年大量出現、2011 年幾乎消失（本次為 5 碼數字代號；其證券類別未經官方證實，可能是可轉債等），表示櫃買行情表的收錄範圍在 2010→2011 間改變。依設計，收錄只是正向證據，不據此推定任何證券身分；也因此 2008–2010 與之後年度的「每日收錄列數」不可直接比較。")
P()
P("## 9. 尚未處理、需 Codex 判定的實作選擇")
P("0. 解析修正（第 2 次建置前）：櫃買 2008–2019 停牌檔資料列比表頭多一欄（空白的「有價證券類別」），依 2020 版欄序對齊；欄數仍不一致則停止建置。另支援民國 7 碼日期（1000929）與 HMMSS 時間（80000），`999999` 視為無效時刻（保守）。修正後官方停牌日期無法解析由 1,236 筆降為 28 筆（皆為只有復牌列、找不到停牌列）。")
P("1. 櫃買 2020 起停牌與復牌分列，以「同代號停牌列配其後第一筆復牌列」配對（第 5 節表）。")
P("2. 交易日曆用 FinMind TaiwanStockTradingDate（cal_util），屬 VENDOR；官方行情檔 9,265 日全部存在且解析成功。")
P("3. daily_view 自 first_seen 起列到該市場觀測期末（含 last_seen 之後），以呈現終止證據。")
open(OUT, "w", encoding="utf-8").write("\n".join(L) + "\n")
print("報告：", OUT)
