"""A2 驗證報告（設計第 8 節；第 2 版依 Codex 實作審查第 1 輪補齊）。
用法：python security_master_report.py <build 資料夾> <輸出 .md>。只讀建置結果與原始資料；不修改任何資料。"""
import os, sys, json, gzip, csv, collections, re, random, datetime
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
B, OUT = sys.argv[1], sys.argv[2]
DATA = os.path.dirname(os.path.dirname(os.path.dirname(B.rstrip("\\/"))))
def jl(name):
    with gzip.open(os.path.join(B, name), "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f]
def load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)
man = json.load(open(os.path.join(B, "MANIFEST.json"), encoding="utf-8"))
segs = jl("observation_segments.jsonl.gz"); events = jl("events.jsonl.gz"); exc = jl("exclusions.jsonl.gz")
cov = jl("halt_coverage.jsonl.gz"); pst = jl("parse_status.jsonl.gz"); types = jl("security_type_evidence.jsonl.gz")
seg_by_id = {s["segment_id"]: s for s in segs}; seg_by_mc = {(s["market"], s["code"]): s for s in segs}
L = []
def P(s=""): L.append(s)
def tbl(head, rows):
    P("| " + " | ".join(head) + " |"); P("|" + "---|" * len(head))
    for r in rows: P("| " + " | ".join(str(x) for x in r) + " |")
    P()
CHECKS = []
def chk(ok, label): CHECKS.append(("通過" if ok else "**未通過**", label))

P(f"# A2 歷史證券母檔 驗證報告 第 3 版（build `{man['build_id']}`；Codex 實作審查第 3 輪判定 A2 可結案）")
P()
P(f"> 建置程式 commit `{man['code_commit']}`、security_master.py SHA-256 `{man['code_sha256']}`、建置時未提交變更：`{man['code_uncommitted_changes'] or '無'}`。")
P("> 依設計第 6 版第 8 節與 Codex 實作審查第 1 輪產出；數字皆由程式計算。本報告不構成訊號、建立訓練資料、模型訓練或回測的許可。")
import hashlib
def _h(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()
P(f"> 相依程式雜湊：security_master_report.py `{_h(os.path.join(BASE, 'security_master_report.py'))}`；tests/security_master_check.py `{_h(os.path.join(BASE, 'tests', 'security_master_check.py'))}`；cal_util.py `{_h(os.path.join(BASE, 'cal_util.py'))}`。")
P()
# ---- 1 解析與日曆
P("## 1. 行情解析與交易日曆")
tbl(["市場", "狀態", "日數"], [(m, s, n) for (m, s), n in sorted(collections.Counter((r["market"], r["status"]) for r in pst).items())])
P(f"交易日曆來源：{man['params']['calendar_source']}，快照 `{man['params']['calendar']}`。")
P(f"反向差集（資料夾內有行情檔、但不在交易日曆的日期）：{ {m: v for m, v in man['files_not_in_calendar'].items()} }")
P()
P(f"格式修復與去重紀錄：{man['repairs']}")
P()
# ---- 讀 daily_view 一次，收集各種統計
per_day = collections.Counter(); halt_trade = collections.Counter(); halt_trade_ex = []
year_den = collections.Counter(); year_exc = collections.Counter(); year_reason = collections.Counter(); overlap = collections.Counter()
term_rows = collections.defaultdict(list); f11 = []; type_unknown_wo_exc = 0; tpex_in = collections.defaultdict(set)
mix = collections.Counter(); mix_ex = collections.defaultdict(list)
with gzip.open(os.path.join(B, "daily_view.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        m, d, code = r["market"], r["date"], r["code"]; y = d[:4]
        if r["in_table"] == "1":
            per_day[(m, d)] += 1
            if m == "tpex":
                tpex_in[code].add(d)
                if y in ("2010", "2011"):
                    k = "4碼數字" if re.fullmatch(r"\d{4}", code) else ("5碼數字" if re.fullmatch(r"\d{5}", code) else ("6碼數字" if re.fullmatch(r"\d{6}", code) else "其他"))
                    mix[(y, k)] += 1
        if r["halt_status"] == "halt_event_on_date":
            halt_trade[(m, r["in_table"], r["trade_evidence"])] += 1
            if r["trade_evidence"] == "volume_positive" and len(halt_trade_ex) < 6:
                halt_trade_ex.append((d, m, code, r["halt_event_ids"]))
        rs = [x for x in r["excluded_reasons"].split(";") if x]
        year_den[(m, y)] += 1
        if rs:
            year_exc[(m, y)] += 1
        for x in rs:
            year_reason[(m, y, x)] += 1
        overlap[len(rs)] += 1
        if "in_table_after_official_termination" in r["conflict_flags"]:
            term_rows[(m, code)].append(d)
        if code == "6488" and d in ("2015-09-24", "2015-09-25"):
            f11.append((d, m, r["in_table"], r["trade_evidence"], r["halt_status"]))
        if r["security_type_on_date"] == "unknown" and "TYPE_UNKNOWN_ON_DATE" not in rs:
            type_unknown_wo_exc += 1
yr = collections.defaultdict(list)
for (m, d), n in per_day.items():
    yr[(m, d[:4])].append(n)
P("每年每日收錄列數（最小／中位／最大）：")
tbl(["市場", "年", "最小", "中位", "最大"], [(m, y, min(v), sorted(v)[len(v) // 2], max(v)) for (m, y), v in sorted(yr.items())])
# ---- 2 停牌日收錄與成交
P("## 2. 官方停牌事件日（halt_event_on_date）的收錄與成交量三態")
tbl(["市場", "in_table", "成交量", "日數"], [(m, i, t, n) for (m, i, t), n in sorted(halt_trade.items())])
ev_by_id = {e["event_id"]: e for e in events}
P("「停牌事件日仍有成交」原文樣本（日期、市場、代號、事件原文 [起日, 起時, 復日, 復時]、配對）：")
for d, m, code, ids in halt_trade_ex:
    for i in ids.split(";"):
        e = ev_by_id.get(i, {})
        P(f"- {d} {m} {code}：{e.get('raw')}，{e.get('pairing')}，來源 `{e.get('src')}`")
P("判讀：`halt_event_on_date` 包含盤中停牌、復牌邊界日與時段未核對（session_dependent）情形；不推定整日停牌或整日可成交。")
P()
# ---- 3 區段
P("## 3. 觀測區段、身分待查與跨市場")
tbl(["市場", "left_censored", "right_censored", "區段數"], [(m, a, b, n) for (m, a, b), n in sorted(collections.Counter((s["market"], s["left_censored"], s["right_censored"]) for s in segs).items())])
ic = collections.Counter(e["reason"] for e in events if e["type"] == "identity_candidate")
P(f"身分待查候選：{dict(ic)}；標 `identity_link_unconfirmed` 的區段：{sum(1 for s in segs if s['identity_link_unconfirmed'])}")
xm = [x for x in exc if x["reason_code"] == "CROSS_MARKET_CONFLICT"]
P(f"同日同代號兩市場收錄：{len(xm)}")
tc = [e for e in events if e["type"] == "transfer_candidate"]
P(f"轉板候選：{len(tc)}；有中間交易日：{sum(1 for e in tc if e['gap'])}；無中間交易日：{sum(1 for e in tc if not e['gap'])}")
P()
chk(all(seg_by_id[e["from_segment"]]["identity_link_unconfirmed"] and seg_by_id[e["to_segment"]]["identity_link_unconfirmed"] for e in tc),
    "所有轉板候選（含無中間交易日）兩區段皆標 identity_link_unconfirmed")
# ---- 4 終止
P("## 4. 終止事件")
off = [e for e in events if e["type"] == "termination" and e["evidence_level"] == "OFFICIAL"]
tbl(["官方終止（S4）連結", "筆數"], sorted(collections.Counter(e["link"] for e in off).items()))
unl = [e for e in off if e["segment_id"] is None]
elu_term = {(x["code"], x["source"]) for x in exc if x["reason_code"] == "EVENT_LINK_UNRESOLVED" and x["evidence_level"] == "OFFICIAL"}
chk(all((e["code"], e["src"]) in elu_term for e in unl), f"官方終止未連結 {len(unl)} 筆皆產生 EVENT_LINK_UNRESOLVED")
P("**終止後仍被收錄（TERMINATION_CONFLICT）完整清單**：")
rows = []
for (m, code), ds in sorted(term_rows.items()):
    e = next(x for x in off if x["code"] == code and x["segment_id"] == f"{m}:{code}:obs1")
    s = seg_by_mc[(m, code)]
    rows.append((m, code, e["name"], e["raw_date"], e["effective_date"], e["src"], len(ds), ds[0], ds[-1], s["first_seen"], s["last_seen"]))
tbl(["市場", "代號", "終止清單名稱", "終止日原文", "終止日", "來源檔", "衝突日數", "首個衝突日", "末個衝突日", "first_seen", "last_seen"], rows)
nconf = sum(1 for x in exc if x["reason_code"] == "TERMINATION_CONFLICT")
chk(nconf == sum(len(v) for v in term_rows.values()), f"TERMINATION_CONFLICT 排除 {nconf} 列＝daily_view 衝突旗標日數")
P("處置：保留終止事件與行情觀測兩項官方證據、衝突旗標與逐日排除；成因（疑為代號重新使用或重新掛牌）列後續調查。")
P()
ven = [e for e in events if e["type"] == "termination" and e["evidence_level"] == "VENDOR"]
P("供應商終止（S5）連結：" + str(dict(collections.Counter(e["link"] for e in ven))))
P()
# ---- 5 停牌
P("## 5. 官方停牌事件")
oh = [e for e in events if e["type"] == "halt" and e["evidence_level"] == "OFFICIAL"]
tbl(["來源機構", "事件市場", "配對", "筆數"], [(a, b, c, n) for (a, b, c), n in sorted(collections.Counter((e["source_institution"], e["market"], e.get("pairing")) for e in oh).items())])
tbl(["事件市場", "連結", "筆數"], [(a, b, n) for (a, b), n in sorted(collections.Counter((e["market"], e["link"]) for e in oh).items())])
chk(all(e["segment_id"] is None for e in oh if e["date_unparsable"]), "日期解析失敗的官方停牌事件全部未指派區段")
chk(all(e["segment_id"] is None for e in oh if e["market"] == "emerging"), "興櫃停牌事件不連結上櫃區段")
# 2023 依事件當日市場
q23 = set()
with gzip.open(os.path.join(B, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["market"] == "twse" and r["date"][:4] == "2023":
            q23.add((r["date"], r["code"]))
tw23 = {(e["code"], e["start_date"]) for e in oh if e["market"] == "twse" and (e["start_date"] or "")[:4] == "2023"}
v23 = {(e["code"], e["start_date"]) for e in events if e["type"] == "halt" and e["evidence_level"] == "VENDOR" and (e.get("start_date") or "")[:4] == "2023"}
v23_tw = {(c, d) for (c, d) in v23 if (d, c) in q23}
emer23 = {(e["code"], e["start_date"]) for e in oh if e["market"] == "emerging" and (e["start_date"] or "")[:4] == "2023"}
P(f"2023（依事件起日當天是否在證交所行情表判定市場）：官方證交所事件 {len(tw23)} 筆；FinMind 事件 {len(v23)} 筆，其中起日當天代號在證交所行情表者 {len(v23_tw)} 筆。")
P(f"FinMind 有、官方無：{sorted(v23_tw - tw23)}；官方有、FinMind 無：{sorted(tw23 - v23_tw)}。")
P(f"參考：6885 是否在櫃買來源的興櫃事件中：{[x for x in emer23 if x[0] == '6885']}")
P("判讀：差集只列出、不據此升降涵蓋等級；即使差集為零，也不足以升級全年全市場涵蓋。")
P()
# ---- 6 涵蓋
P("## 6. 停牌涵蓋矩陣")
tbl(["市場", "年", "涵蓋"], [(c["market"], c["year"], c["coverage"]) for c in cov])
# ---- 7 排除
P("## 7. 排除統計（逐年、逐市場；分母＝daily_view 該年該市場列數，即區段日，已去重）")
tbl(["reason_code", "排除紀錄筆數"], sorted(collections.Counter(x["reason_code"] for x in exc).items()))
reasons = sorted({k[2] for k in year_reason})
rows = []
for (m, y) in sorted(year_den):
    den = year_den[(m, y)]
    rows.append([m, y, den, year_exc[(m, y)], f"{year_exc[(m, y)] / den:.1%}"] + [year_reason.get((m, y, r), 0) for r in reasons])
tbl(["市場", "年", "區段日（分母）", "被排除區段日", "比例"] + reasons, rows)
P("每個區段日同時命中的排除原因數分布：" + str(dict(sorted(overlap.items()))))
P()
# 回接契約（設計 3.5）：quote_observation 主鍵唯一、daily_view in_table=1 列數＝第一層列數
qkeys = collections.Counter()
with gzip.open(os.path.join(B, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        qkeys[(r["date"], r["market"], r["code"])] += 1
dupk = sum(1 for v in qkeys.values() if v > 1)
chk(dupk == 0, f"quote_observation 主鍵 (date, market, code) 重複＝{dupk}")
chk(sum(per_day.values()) == len(qkeys), f"daily_view in_table=1 列數 {sum(per_day.values()):,}＝quote_observation 主鍵數 {len(qkeys):,}")
chk(type_unknown_wo_exc == 0, f"類別未知但無 TYPE_UNKNOWN_ON_DATE 的區段日＝{type_unknown_wo_exc}")
dv = man["counts"]["daily_view"]
P(f"`possible_trade_day`＝{dv['possible_trade_day']}。**已驗證普通股交易日子集：空集合**（類別證據只有 {sorted({t['evidence_date'] for t in types})}，非觀測交易日）。不宣稱已建立歷史普通股母體，排除統計不代表倖存者偏差已消除。")
P()
# ---- 8 A1 一致性（上櫃候選三類，隨機抽 200 個上櫃 4 碼代號）
P("## 8. A1 候選欄位與母檔一致性（上櫃；隨機抽樣 200 個 4 碼代號，seed=7）")
FM = os.path.join(DATA, "fm", "raw"); fmf = os.listdir(FM)
def fm_dates(ds, code):
    out = set()
    for fn in fmf:
        if fn.startswith(f"{ds}__{code}__") or fn.split(".")[0] == f"{ds}__{code}":
            out |= {r["date"] for r in load(os.path.join(FM, fn)).get("data") or []}
    return out
random.seed(7)
codes = sorted(c for c in tpex_in if re.fullmatch(r"\d{4}", c))
sample = random.sample(codes, min(200, len(codes)))
a1 = collections.Counter()
for code in sample:
    s = seg_by_mc[("tpex", code)]
    inn = tpex_in[code]
    for ds in ("TaiwanStockPrice", "TaiwanStockMarginPurchaseShortSale", "TaiwanStockInstitutionalInvestorsBuySell"):
        fd = {d for d in fm_dates(ds, code) if s["first_seen"] <= d <= man["params"]["market_end"]["tpex"]}
        if ds == "TaiwanStockInstitutionalInvestorsBuySell":
            fd = {d for d in fd if d >= "2014-12-01"}; inn2 = {d for d in inn if d >= "2014-12-01"}
        else:
            inn2 = inn
        a1[(ds, "FinMind 有列、櫃買表未收錄")] += len(fd - inn2)
        a1[(ds, "櫃買表收錄、FinMind 無列")] += len(inn2 - fd)
        a1[(ds, "兩者皆有")] += len(fd & inn2)
tbl(["資料集", "情況", "代號×日"], [(a, b, n) for (a, b), n in sorted(a1.items())])
P("判讀：「FinMind 有列、櫃買表未收錄」的日子不屬於上櫃觀測，A1 候選欄位在這些日子不可用；「櫃買表收錄、FinMind 無列」為 NULL，不補值。")
P()
# ---- 8b 收錄組成
P("## 8b. 櫃買 2010 與 2011 收錄組成（代號樣式只是描述）")
tbl(["年", "代號樣式", "收錄列數"], [(y, k, n) for (y, k), n in sorted(mix.items())])
q = collections.Counter()
with gzip.open(os.path.join(B, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        if r["market"] == "tpex" and r["date"] == "2010-12-31" and re.fullmatch(r"\d{5}", r["code"]) and len(q) < 8:
            q[(r["code"], r["name_on_date"], r["source_file"])] += 1
P(f"2010-12-31 櫃買表 5 碼代號樣本（代號、名稱、來源檔）：{list(q)}")
P("判讀：只能確認代號樣式組成在 2010→2011 明顯改變；證券類別與正式收錄規則未經官方證實。")
P()
# ---- 9 F11
P("## 9. F11")
P(f"6488：{[(s['segment_id'], s['first_seen'], s['last_seen']) for s in segs if s['code'] == '6488']}；{f11}")
P("早於 first_seen 只證明這份行情觀測不足，不能證明當時不存在該證券；維持不可用、成因未證實。")
P()
# ---- 10 整合驗證
P("## 10. 整合驗證檢查")
tbl(["結果", "檢查"], CHECKS)
P("## 11. 實作選擇（供審）")
P("1. 停牌配對：同代號未結事件中、起日 ≤ 復牌日者恰好一筆才配對；兩筆以上標歧義不配對；完全相同列去重（計數見第 1 節）。")
P("2. 欄位錯位修復只限：櫃買、2008–2019、表頭為舊版 7 欄、資料列 8 欄且第 2 欄全空；其他欄數不符停止建置。")
P("3. 櫃買停牌類別空白（2008–2019）→ `tpex_board_unknown`：只在事件起日落在上櫃觀測區段內時連結（`board_inferred_from_observation`），否則未指派。")
P("4. 交易日曆為 VENDOR；反向差集見第 1 節。daily_view 自 first_seen 列到市場期末；區段外未收錄不代表未掛牌。")
open(OUT, "w", encoding="utf-8").write("\n".join(L) + "\n")
print("報告：", OUT)
