"""F12 階段 0 探測分析：同日集合核對（缺漏、額外、跨分類重複）與對照組歸屬。只讀探測原始檔。
用法：python f12_probe_analysis.py <輸出 .md>"""
import os, sys, json, gzip, collections, re
D = os.path.join(os.environ["TS_DATA"], "twse_pc", "mi_types_probe")
OUT = sys.argv[1]
man = [json.loads(l) for l in open(os.path.join(D, "manifest.jsonl"), encoding="utf-8")]
summ = json.load(open(os.path.join(D, "probe_summary.json"), encoding="utf-8"))
labels = {v: lab for v, lab in summ["twse_categories_probed"]}
def codes_names(file):
    j = json.loads(gzip.open(os.path.join(D, file)).read())
    out = {}; titles = []
    for t in j.get("tables") or []:
        fl = [str(x) for x in (t.get("fields") or [])]
        if t.get("data") and "證券代號" in fl:
            i, n = fl.index("證券代號"), fl.index("證券名稱"); titles.append(t.get("title"))
            for r in t["data"]:
                out[str(r[i]).strip()] = str(r[n]).strip()
    return out, titles
latest = {}
for m in man:
    if m.get("kind") in ("baseline", "category") and m.get("http") == 200:
        latest[(m["date"], m["type"])] = m
L = []; P = L.append
P("# F12 階段 0 探測報告（證交所 MI_INDEX 分類表；2026-11-17）")
P("")
P(f"> 請求累計 {summ['requests_total']}／170（{summ['requests_by_bucket']}）；停止原因：{summ.get('stopped') or '無（正常完成）'}；UA：專案登記的研究用 UA（不偽裝瀏覽器）。")
P(f"> 第 1 次執行 9 個請求全因 TLS 嚴格模式失敗（診斷：證交所憑證缺 Subject Key Identifier，code 86），改用 tpex_ssl（僅關閉嚴格格式檢查）後重跑；額度跨次累計。")
P(f"> 櫃買：{summ.get('tpex_note')}")
P("")
for d in ("2008-01-02", "2026-11-13"):
    base, bt = codes_names(latest[(d, "ALLBUT0999")]["file"])
    cat_codes = {}; titles = {}
    for (dd, v), m in latest.items():
        if dd == d and v != "ALLBUT0999" and m["state"] == "ok":
            cat_codes[v], titles[v] = codes_names(m["file"])
    member = collections.defaultdict(list)
    for v, cs in cat_codes.items():
        for c in cs:
            member[c].append(v)
    union = set(member)
    P(f"## {d}")
    P("")
    P(f"- 基準表（ALLBUT0999）代號數 {len(base)}；有資料的分類 {len(cat_codes)} 個；分類聯集代號數 {len(union)}。")
    miss = sorted(set(base) - union); extra = sorted(union - set(base))
    P(f"- **缺漏**（基準表有、不在任何分類）：{len(miss)}；例 {[(c, base[c]) for c in miss[:15]]}")
    P(f"- **額外**（分類有、基準表沒有）：{len(extra)}；例 {extra[:15]}")
    dup = {c: vs for c, vs in member.items() if len(vs) > 1}
    combo = collections.Counter(tuple(sorted(vs)) for vs in dup.values())
    P(f"- **跨分類重複**：{len(dup)} 個代號；組合分布（前 10）：{[(tuple(f'{x}{labels.get(x, x)}' for x in k), n) for k, n in combo.most_common(10)]}")
    # 標題是否含分類名
    bad_title = [v for v, ts in titles.items() if not any(labels.get(v, "") in str(t) for t in ts)]
    P(f"- 表名未含分類名稱的分類：{[(v, labels.get(v), titles[v][:1]) for v in bad_title][:10]}")
    # 對照組（名稱只是線索）
    ctl = []
    for c, nm in base.items():
        if c == "2330": ctl.append(("代號 2330", c, nm))
    for pat, tag in (("特", "名稱含「特」"), ("ETF", "名稱含 ETF"), ("DR", "名稱含 DR")):
        for c, nm in sorted(base.items()):
            if pat in nm:
                ctl.append((tag, c, nm)); break
    for c, nm in sorted(base.items()):
        if c.endswith("T") and len(c) == 6:
            ctl.append(("代號 6 碼且結尾 T", c, nm)); break
    P("- **對照組**（候選由基準表依名稱或代號樣式挑選；名稱只是線索，不是身分證明）：")
    for tag, c, nm in ctl:
        P(f"  - {tag}：{c} {nm} → 分類 {[f'{v}{labels.get(v, v)}' for v in member.get(c, [])] or '不在任何分類'}")
    P("")
P("## 分類回應狀態")
P("")
st = collections.Counter((m["date"], m["state"]) for m in latest.values())
P(str(dict(st)))
P("")
P("無資料（no_security_table）的分類：" + str(sorted((m["date"], m["type"], labels.get(m["type"])) for m in latest.values() if m["state"] != "ok")))
open(OUT, "w", encoding="utf-8").write("\n".join(L) + "\n")
print("報告：", OUT)
