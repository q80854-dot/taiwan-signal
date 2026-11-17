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
    ("受益證券-基礎證券", "DAFUFR", "受益證券", False, "ok"),
    ("受益證券-指數投資", "CBXXXX", "受益證券", False, "ok"),  # CB＝指數投資型受益證券
    ("臺灣存託憑證(TDR)", "EDSTAR", "存託憑證", False, "ok"),
    ("股票", "CEOIEU", "待確認", None, "cfi_section_conflict"),   # 分組股票但 CFI 是 ETF → 衝突
    ("特別股", "ESVUFR", "待確認", None, "cfi_section_conflict"), # 分組特別股但 CFI 普通股 → 衝突
    ("ETN", "DAFUFR", "待確認", None, "cfi_section_conflict"),    # ETN 只接受 CM；D 開頭不再誤收
    ("存託憑證", "ESVUFR", "待確認", None, "cfi_section_conflict"), # TDR 只接受 ED；E 開頭不再全收
    ("股票", "", "待確認", None, "cfi_empty"),                    # CFI 空 → 待確認
    ("股票", "ES123", "待確認", None, "cfi_malformed"),           # 非六碼 → 待確認
    ("股票", "ESVUF1", "待確認", None, "cfi_malformed"),          # 含數字非六碼英文 → 待確認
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
open(os.path.join(folder, "emerging.html"), "w", encoding="cp950").write(mini([]))
t, missing = ic.load(d)
check(not missing, "load：三個來源檔都在 → missing 空")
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
check(summary["inputs_complete"] is True, "build：inputs_complete=True")
import csv as _csv, io as _io
rows = list(_csv.DictReader(_io.TextIOWrapper(gzip.open(os.path.join(out, "isin_classification.csv.gz")), encoding="utf-8-sig")))
vals = {r["is_common"] for r in rows}
check(vals <= {"true", "false", "unknown"} and "unknown" in vals, "build：CSV is_common 三態字串 true/false/unknown（無空欄）")

# 5 缺來源檔 → inputs_complete False，不得宣稱完整涵蓋
d2 = tempfile.mkdtemp(); f2 = os.path.join(d2, "twse_pc", "isin_raw"); os.makedirs(f2)
open(os.path.join(f2, "manifest.jsonl"), "w", encoding="utf-8").write(json.dumps({"name": "listed_tpex", "fetched_utc": "2026-11-14T15:44:00Z"}))
open(os.path.join(f2, "listed_tpex.html"), "w", encoding="cp950", errors="replace").write(tpex_html)   # 只有上櫃，缺上市/興櫃
summary2, _ = ic.build(d2, {"2330"})
check(summary2["inputs_complete"] is False and set(summary2["missing_source_files"]) == {"listed_twse", "emerging"},
      "build：缺上市/興櫃來源 → inputs_complete False 並列出缺檔")
check(summary2["observed_tpex_coverage"].get("未於所讀快照找到") == 1, "build：輸入不完整時 2330 標未於所讀快照找到（不誤判下市）")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
