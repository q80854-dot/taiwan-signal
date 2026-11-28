"""isin_classify 分類與解析離線測試（F24／F12-c）。不連網：用自製小 ISIN HTML。
用法：python tests/isin_classify_check.py（需 TS_DATA 僅為 import paths，不讀真實資料）。"""
import os, sys, io, re, tempfile, json, gzip
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import isin_classify as ic
FAILS = []
def check(c, label):
    print(("PASS " if c else "FAIL ") + label); (None if c else FAILS.append(label))

# 1 classify() 規則
cases = [
    ("股票", "ESVUFR", "普通股", True, "ok"),
    ("股票", "ESVTFR", "普通股", True, "ok"),            # 仍 ES 開頭 → 普通股
    ("創新板", "ESVUFR", "普通股", True, "ok"),          # 創新板併入普通股（CFI 一致）
    ("特別股", "EPNRAR", "特別股", False, "ok"),
    ("特別股", "EFXXXX", "特別股", False, "ok"),          # EF＝可轉換特別股（本機證據集）
    ("ETF", "CEOIEU", "ETF", False, "ok"),
    ("ETN", "CMXXXU", "ETN", False, "ok"),
    ("上櫃認購(售)權證", "RWSCCA", "權證", False, "ok"),
    ("上櫃認購（售）權證", "RWSCCA", "權證", False, "ok"),      # 全形括號正規化後仍判權證
    ("受益證券-資產基礎證券", "DAFUFR", "受益證券", False, "ok"),
    ("受益證券-不動產投資信託", "CBXXXX", "受益證券", False, "ok"),  # CB＝不動產投資信託受益證券
    ("臺灣存託憑證(TDR)", "EDSTAR", "存託憑證", False, "ok"),
    ("股票", "CEOIEU", "待確認", None, "cfi_section_conflict"),   # 分組股票但 CFI 是 ETF → 衝突
    ("特別股", "ESVUFR", "待確認", None, "cfi_section_conflict"), # 分組特別股但 CFI 普通股 → 衝突
    ("ETN", "DAFUFR", "待確認", None, "cfi_section_conflict"),    # ETN 只接受 CM；D 開頭不再誤收
    ("臺灣存託憑證(TDR)", "ESVUFR", "待確認", None, "cfi_section_conflict"), # TDR 只接受 ED
    ("股票", "", "待確認", None, "cfi_empty"),                    # CFI 空 → 待確認
    ("股票", "ES123", "待確認", None, "cfi_malformed"),           # 非六碼 → 待確認
    ("股票", "ESVUF1", "待確認", None, "cfi_malformed"),          # 含數字非六碼英文 → 待確認
    # 未知標題即使含既有關鍵字，也一律待確認（Codex F24B #1：明確列舉、不子字串）
    ("特別股專區", "EPNRAR", "待確認", None, "section_unknown"),
    ("受益證券", "DAFUFR", "待確認", None, "section_unknown"),         # 非完整官方標題
    ("上市認購(售)權證A", "RWSCCA", "待確認", None, "section_unknown"),
    ("某沒看過的分組", "ESVUFR", "待確認", None, "section_unknown"),
    ("", "ESVUFR", "待確認", None, "section_unknown"),
    (None, None, "待確認", None, "section_unknown"),
]
for sec, cfi, et, eic, efl in cases:
    st, isc, fl = ic.classify(sec, cfi)
    check((st, isc, fl) == (et, eic, efl), f"classify({sec!r},{cfi!r}) → {st},{isc},{fl}（期望 {et},{eic},{efl}）")

# 2 不退回代號猜測：待確認時 is_common 一律 None（不因 4 碼就判普通股）
st, isc, fl = ic.classify("股票", "")        # 4 碼普通股但 CFI 空
check(isc is None, "CFI 空的股票列 → is_common=None（不退回 4 碼猜測）")

# 3 解析小 ISIN HTML（含分組標題列、資料列、跨市場）
def mini(rows):
    out = ['<table>']
    for r in rows:
        if isinstance(r, str):
            out.append(f'<tr><td>{r}</td><td></td><td></td><td></td><td></td><td></td><td></td></tr>')
        else:
            code, name, isin, ld, mk, ind, cfi = r
            out.append(f'<tr><td>{code}　{name}</td><td>{isin}</td><td>{ld}</td><td>{mk}</td><td>{ind}</td><td>{cfi}</td><td></td></tr>')
    out.append('</table>'); return "\n".join(out)

d = tempfile.mkdtemp(); folder = os.path.join(d, "twse_pc", "isin_raw"); os.makedirs(folder)
open(os.path.join(folder, "manifest.jsonl"), "w", encoding="utf-8").write(
    '\n'.join(json.dumps({"name": n, "fetched_utc": "2026-11-14T15:44:00Z"}) for n in ("listed_twse", "listed_tpex", "emerging")))
tpex_html = mini(["股票", ("1240", "茂生農經", "TW0001240000", "1990/06/25", "上櫃", "農業科技業", "ESVUFR"),
                  ("6741", "91APP", "KYG3774F1066", "2021/01/01", "上櫃", "資訊服務業", "ESVUFR"),  # 境外註冊 KYG → 不可漏
                  ("5202", "怪怪", "TW0005202000", "2000/01/01", "上櫃", "資訊服務業", ""),      # CFI 空 → 待確認
                  "ETF", ("00411A", "主動統一", "TW00000411A0", "2024/01/01", "上櫃", "", "CEOIEU"),
                  "特別股", ("8349A", "恒耀特", "TW0008349A03", "2020/01/01", "上櫃", "", "EPNRAR")])
twse_html = mini(["股票", ("2330", "台積電", "TW0002330008", "1994/09/05", "上市", "半導體業", "ESVUFR")])
open(os.path.join(folder, "listed_tpex.html"), "w", encoding="cp950", errors="replace").write(tpex_html)
open(os.path.join(folder, "listed_twse.html"), "w", encoding="cp950", errors="replace").write(twse_html)
open(os.path.join(folder, "emerging.html"), "w", encoding="cp950", errors="replace").write(
    mini([("1260", "富味鄉", "TW0001260008", "2015/01/01", "興櫃", "", "ESVUFR")]))  # 興櫃無分組 → 待確認
t, status = ic.load(d)
check(all(s["exists"] and s["rows_parsed"] > 0 for s in status.values()), "load：三個來源檔都在且有解析到列")
check(t[("tpex", "1240")]["is_common"] is True and t[("tpex", "1240")]["sec_type"] == "普通股", "解析：1240 → 普通股")
check(("tpex", "6741") in t and t[("tpex", "6741")]["is_common"] is True, "解析：境外註冊 KYG 6741 不被漏掉、判普通股")
check(t[("tpex", "1240")]["industry"] == "農業科技業" and t[("tpex", "1240")]["cfi"] == "ESVUFR", "解析：保留產業別與完整 CFI")
check(t[("tpex", "1240")]["snapshot_date"] == "2026-11-14", "解析：快照日取自 manifest（台北日）")
check(t[("tpex", "5202")]["is_common"] is None and t[("tpex", "5202")]["flag"] == "cfi_empty", "解析：CFI 空 → 待確認")
check(t[("tpex", "00411A")]["sec_type"] == "ETF" and t[("tpex", "00411A")]["is_common"] is False, "解析：ETF → 非普通股")
check(t[("tpex", "8349A")]["sec_type"] == "特別股", "解析：特別股")
check(("twse", "2330") in t and t[("twse", "2330")]["is_common"] is True, "解析：跨市場 twse 2330 普通股")
check(ic.common_stock_set(d, "tpex", t) == {"1240", "6741"}, "common_stock_set：含 KYG 普通股、不含待確認")

# 4 build：涵蓋分類（跨市場分流、三態字串、輸入完整）
observed = {"1240", "6741", "5202", "00411A", "2330", "9999"}   # 2330 快照同代號見於 twse；9999 未找到
summary, out = ic.build(d, observed)
cov = summary["observed_tpex_coverage"]
check(cov.get("在櫃_普通股") == 2, "build：在櫃普通股 2（1240、6741）")
check(cov.get("在櫃_待確認_cfi_empty") == 1, "build：在櫃待確認 1（5202）")
check(cov.get("在櫃_非普通股_ETF") == 1, "build：在櫃非普通股 ETF 1（00411A）")
check(cov.get("快照同代號見於twse_普通股") == 1, "build：2330 快照同代號見於 twse 普通股")
check(cov.get("未於所讀快照找到") == 1, "build：9999 未於所讀快照找到")
check(summary["inputs_complete"] is True and summary["source_status"]["emerging"]["rows_parsed"] == 1, "build：inputs_complete=True（含 manifest、非空、有快照日）")
import csv as _csv, io as _io
rows = list(_csv.DictReader(_io.TextIOWrapper(gzip.open(os.path.join(out, "isin_classification.csv.gz")), encoding="utf-8-sig")))
byc = {(r["market"], r["code"]): r["is_common"] for r in rows}
check(byc[("tpex", "1240")] == "true", "build：CSV 1240 → true")
check(byc[("tpex", "00411A")] == "false", "build：CSV 00411A → false")
check(byc[("tpex", "5202")] == "unknown", "build：CSV 5202 → unknown")
check({r["is_common"] for r in rows} <= {"true", "false", "unknown"}, "build：CSV is_common 僅三態字串（無空欄）")

# 5 缺來源檔 → inputs_complete False，不得宣稱完整涵蓋
d2 = tempfile.mkdtemp(); f2 = os.path.join(d2, "twse_pc", "isin_raw"); os.makedirs(f2)
open(os.path.join(f2, "manifest.jsonl"), "w", encoding="utf-8").write(json.dumps({"name": "listed_tpex", "fetched_utc": "2026-11-14T15:44:00Z"}))
open(os.path.join(f2, "listed_tpex.html"), "w", encoding="cp950", errors="replace").write(tpex_html)   # 只有上櫃，缺上市/興櫃
summary2, _ = ic.build(d2, {"2330"})
check(summary2["inputs_complete"] is False and set(summary2["missing_source_files"]) == {"listed_twse", "emerging"},
      "build：缺上市/興櫃來源 → inputs_complete False 並列出缺檔")
check(summary2["observed_tpex_coverage"].get("未於所讀快照找到") == 1, "build：輸入不完整時 2330 標未於所讀快照找到（不誤判下市）")

# 6 三檔齊全，但各種完整性缺陷 → inputs_complete 仍須 False（Codex F24B 第 3 輪）
def mkfolder(manifest_lines, files):
    dd = tempfile.mkdtemp(); ff = os.path.join(dd, "twse_pc", "isin_raw"); os.makedirs(ff)
    open(os.path.join(ff, "manifest.jsonl"), "w", encoding="utf-8").write("\n".join(manifest_lines))
    for nm, html in files.items():
        open(os.path.join(ff, nm + ".html"), "w", encoding="cp950", errors="replace").write(html)
    return dd
ALL = {"listed_tpex": tpex_html, "listed_twse": twse_html,
       "emerging": mini([("1260", "富味鄉", "TW0001260008", "2015/01/01", "興櫃", "", "ESVUFR")])}
def man_line(n, utc="2026-11-14T15:44:00Z"):
    return json.dumps({"name": n, "fetched_utc": utc})
# (a) 缺一檔的 manifest 紀錄
d_a = mkfolder([man_line("listed_tpex"), man_line("listed_twse")], ALL)        # emerging 無 manifest
s_a, _ = ic.build(d_a)
check(s_a["inputs_complete"] is False and s_a["source_status"]["emerging"]["has_manifest"] is False, "完整性：缺 manifest 紀錄 → inputs_complete False")
# (b) 缺 fetched_utc → 快照日 None
d_b = mkfolder([man_line("listed_tpex"), man_line("listed_twse"), json.dumps({"name": "emerging"})], ALL)
s_b, _ = ic.build(d_b)
check(s_b["inputs_complete"] is False and s_b["source_status"]["emerging"]["snapshot_date"] is None, "完整性：缺 fetched_utc/快照日 → inputs_complete False")
# (c) 某檔空、零解析列
d_c = mkfolder([man_line("listed_tpex"), man_line("listed_twse"), man_line("emerging")], {**ALL, "emerging": mini([])})
s_c, _ = ic.build(d_c)
check(s_c["inputs_complete"] is False and s_c["source_status"]["emerging"]["rows_parsed"] == 0, "完整性：空檔/零解析列 → inputs_complete False")
# (d) 全部齊備 → True（對照）
d_d = mkfolder([man_line("listed_tpex"), man_line("listed_twse"), man_line("emerging")], ALL)
s_d, _ = ic.build(d_d)
check(s_d["inputs_complete"] is True, "完整性：三檔齊全且有 manifest/快照日/列 → inputs_complete True")

# 7 正規化與 TDR 未知標題反例
check(ic.classify("股 票", "ESVUFR")[0] == "普通股", "正規化：標題內部空白去除後完全比對")
check(ic.classify("臺灣存託憑證(TDR)主板", "EDSTAR") == ("待確認", None, "section_unknown"), "未知標題含 TDR 關鍵字 → 待確認")

print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
