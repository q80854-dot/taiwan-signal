"""F12 階段 0 離線重驗（Codex 探測審查第 1 輪 #2–#4）。只讀已保存的探測原始檔，不連網。
- 嚴格日期：回應 date 欄＝指定日，且表名含完整民國日期（三位年份）。
- 參數生效：同日不同分類的「資料列內容雜湊」不得相同；不得等於基準表。
- 查詢頁與資料回應的封鎖頁檢查；資料回應必須是 JSON 物件。
- no_security_table 逐筆列出原始 stat、date、表格結構。
- 稽核：第 1 次執行的零位元檔已被第 2 次同名覆寫；由 request_log 建 manifest 與請求的對照（抓取時間、序號）。
用法：python f12_probe_revalidate.py <輸出 .md>"""
import os, sys, json, gzip, hashlib, collections
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import f12_probe as p
D = os.path.join(os.environ["TS_DATA"], "twse_pc", "mi_types_probe")
OUT = sys.argv[1]
man = [json.loads(l) for l in open(os.path.join(D, "manifest.jsonl"), encoding="utf-8")]
log = json.load(open(os.path.join(D, "request_log.json"), encoding="utf-8"))
L = []; P = L.append
P("## 附錄 A：離線重驗（Codex 探測審查第 1 輪後補；未增加任何網路請求）")
P("")
# 稽核：manifest 行與請求紀錄對照
seq = {}
for i, r in enumerate(log, 1):
    seq.setdefault(r["url"], []).append((i, r["utc"], r.get("http"), r.get("error"), r.get("reason")))
zero = [m for m in man if m.get("bytes") == 0]
P(f"- 請求紀錄共 {len(log)} 筆（第 1 次 9 筆皆 URLError；第 2 次 94 筆皆 HTTP 200）；另 1 次 TLS 診斷記於 diagnostic_log.jsonl。")
P(f"- **覆寫事實**：第 1 次執行寫入 {len(zero)} 筆零位元內容的 manifest 紀錄（檔名 {[m['file'] for m in zero]}）；第 2 次執行以相同檔名寫入成功內容，**覆寫**了該零位元檔。第 1 次的 manifest 行仍保留，但其 SHA-256（空內容）已無法對應現檔。歷次原始檔並未全部完整保留。")
# 以最後一筆 manifest 為準重驗
latest = {}
for idx, m in enumerate(man):
    if m.get("kind") in ("baseline", "category", "query_page"):
        latest[(m.get("date"), m.get("type") or m["kind"])] = (idx, m)
rows = []; content_hash = {}; issues = collections.Counter(); nst = []
for (d, t), (idx, m) in sorted(latest.items(), key=lambda x: str(x[0])):
    fp = os.path.join(D, m["file"])
    body = gzip.open(fp).read()
    sha_ok = hashlib.sha256(body).hexdigest() == m["sha256"]
    req = seq.get(m["url"], [])
    when = req[-1][1] if req else None; rno = req[-1][0] if req else None
    txt = body.decode("utf-8", "replace")
    if m["kind"] == "query_page":
        try:
            p.check_page(body, "查詢頁"); res = "page_ok"
        except p.Stop:
            res = "page_check_failed"
        rows.append((t, d, m["kind"], len(body), sha_ok, rno, when, res))
        continue
    try:
        j = p.check_json(body, m["url"])          # 與主流程相同的規則：非 JSON 即停止
    except p.Stop:
        issues["non_json"] += 1; rows.append((t, d, m["kind"], len(body), sha_ok, rno, when, "non_json")); continue
    st, codes, titles = p.validate_twse(j, d)
    data_rows = [r for tb in (j.get("tables") or []) for r in (tb.get("data") or []) if "證券代號" in [str(x) for x in (tb.get("fields") or [])]]
    h = hashlib.sha256(json.dumps(data_rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest() if data_rows else None
    if h:
        content_hash.setdefault((d, h), []).append(t)
    if st == "no_security_table":
        nst.append((d, t, j.get("stat"), j.get("date"), [(tb.get("title"), len(tb.get("data") or [])) for tb in (j.get("tables") or []) if tb.get("title")]))
    rows.append((t, d, m["kind"], len(body), sha_ok, rno, when, st))
dups = {k: v for k, v in content_hash.items() if len(v) > 1}
# 櫃買查詢頁（另一資料夾）
TPD = os.path.join(os.environ["TS_DATA"], "tpex_types_probe")
for l in open(os.path.join(TPD, "manifest.jsonl"), encoding="utf-8"):
    m = json.loads(l)
    if m.get("kind") == "query_page":
        body = gzip.open(os.path.join(TPD, m["file"])).read()
        try:
            p.check_page(body, "櫃買查詢頁"); res = "page_ok"
        except p.Stop:
            res = "page_check_failed"
        req = seq.get(m["url"], [])
        rows.append(("tpex_query_page", None, "query_page", len(body), hashlib.sha256(body).hexdigest() == m["sha256"],
                     req[-1][0] if req else None, req[-1][1] if req else None, res))
P(f"- 重驗 {len(rows)} 個最新檔：SHA-256 與 manifest 一致 {sum(1 for r in rows if r[4])}／{len(rows)}；嚴格日期後的狀態分布 {dict(collections.Counter(r[7] for r in rows))}。")
P(f"- **參數生效（內容層級）**：同日不同分類資料列內容完全相同的組合 {len(dups)} 個 {[(k[0], v) for k, v in dups.items()][:10]}。")
P(f"- 查詢頁封鎖檢查：{[(r[0], r[7]) for r in rows if r[2] == 'query_page']}；非 JSON 資料回應：{issues.get('non_json', 0)}。")
P("")
P("**no_security_table 逐筆**（只代表解析器未找到含「證券代號」欄的明細表，**不代表**當日該分類無證券，也不代表分類尚未存在）：")
P("")
P("| 日期 | 分類 | 原始 stat | 原始 date | 回應中有標題的表（標題, 列數） |")
P("|---|---|---|---|---|")
for d, t, s, dd, tabs in nst:
    P(f"| {d} | {t} | {s} | {dd} | {tabs} |")
P("")
P("**manifest ↔ 請求紀錄對照**（manifest 缺逐筆抓取時間與序號，由請求紀錄補建；序號＝request_log 第幾筆）：")
P("")
P("| 分類 | 日期 | 類型 | 位元組 | 雜湊一致 | 請求序號 | 抓取時間（UTC） | 重驗狀態 |")
P("|---|---|---|---|---|---|---|---|")
for r in rows:
    P("| " + " | ".join(str(x) for x in r) + " |")
open(OUT, "w", encoding="utf-8").write("\n".join(L) + "\n")
print("附錄：", OUT)
