"""櫃買中心官方：盤後定價、盤後零股、鉅額交易 每日資料（2026-11-15，R10 成交量口徑對帳 + 盤後交易特徵）。
證據：00411A 2026-08-26 FinMind 量 67,118,639 ＝ 官方一般 67,010,000 ＋ 盤後定價 14 張（14,000）＋ 盤後零股 1,858 ＋ 盤中零股 92,781。
端點（由櫃買網站 menu.json 與各頁 tables.init 找到，已實測）：
  fix   afterTrading/fixPricing?date=YYYY/MM/DD&response=json            盤後定價行情（成交張數＝張）
  odd   afterTrading/odd?date=YYYY/MM/DD&type=Daily&response=json         盤後零股每日收盤行情（約 2011-01-03 起）
  block blockTrade/quote?date=YYYY/MM/DD&response=json                     鉅額交易（逐筆，需依代號加總）
盤中零股（2020-10-26 起）已由 fetch_tpex.py 抓在 tpex/raw/oddquote_*.json。
原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數、表格日期）；空表照存並記 empty_unresolved；驗證式續跑（tpex_fetch.py）；有失敗以非零結束碼結束。"""
import os, sys, json, time, gzip, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import fmio, paths, tpex_ssl   # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫（2026-11-16 移入 research/pipeline）
OUT = os.path.join(DATA, "tpex_extra"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN = os.path.join(OUT, "manifest.jsonl")
PACE = 2.0
import cal_util, spec, store, tpex_fetch   # 2026-11-17：改用共用的驗證式續跑與標題契約選表（tpex_fetch.py）
DAYS = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= cal_util.last_closed_day()]

def main():
    kinds = sys.argv[1:] or list(spec.TPEX["tpex_extra"])
    import locks
    with locks.held(locks.dir_lock(OUT)):                 # 整個執行期間持有資料夾鎖
        man = store.Manifest(MAN)
        return 1 if tpex_fetch.run(RAW, man, {k: spec.TPEX["tpex_extra"][k] for k in kinds}, DAYS, PACE) else 0


if __name__ == "__main__":
    import tpex_guard
    tpex_guard.main_wrapper(main)                         # F22：封鎖 → 結束碼 3
