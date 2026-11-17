"""櫃買中心（上櫃）官方每日收盤行情 2008-01-02 ~ 2026-11-13（使用者 2026-11-15 同意補官方 PIT 資料）。
用途：判斷「每一天哪些股票正式在上櫃市場交易」（切掉興櫃期間）＋與 FinMind 股價逐筆核對。
來源：https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date=YYYY/MM/DD&type=EW&response=json（雲端可連）
禮貌抓取：每次間隔 3 秒、單執行緒；原樣保存（gzip）並記錄網址、時間、SHA-256（原始回應）；可中斷後重跑接續。"""
import os, sys, json, time, gzip, hashlib, datetime, urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import fmio, paths, tpex_ssl   # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA）（2026-11-16 移入 research/pipeline）

OUT = os.path.join(DATA, "tpex_daily"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN = os.path.join(OUT, "manifest.jsonl")
PACE = 3.0
import cal_util, store, tpex_fetch   # 2026-11-17：改用共用的驗證式續跑與標題契約選表（tpex_fetch.py，kind＝otc）
DAYS = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= cal_util.last_closed_day()]

def main():
    import locks
    with locks.held(locks.dir_lock(OUT)):                 # 整個執行期間持有資料夾鎖
        man = store.Manifest(MAN)
        return 1 if tpex_fetch.run(RAW, man, {"otc": "2008-01-02"}, DAYS, PACE) else 0


if __name__ == "__main__":
    import tpex_guard
    tpex_guard.main_wrapper(main)                         # F22：封鎖 → 結束碼 3
