"""交易日曆（2026-11-16 重建）。資料來源：FinMind TaiwanStockTradingDate（2008 起），快取在 <資料根目錄>/cal/trading_dates.json。
trading_days()：2008-01-02 起全部交易日（含已公告的未來交易日）。快取超過 1 天自動重抓；抓不到時用舊快取並警告，沒有快取就停止（不猜）。
last_closed_day()：已收盤且資料已公布的最新交易日＝台北時間 21:30（融資融券公布時間）以後的今天，否則前一交易日。"""
import os, sys, json, time, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import finmind_auth, paths, locks
CACHE = os.path.join(paths.DATA, "cal", "trading_dates.json")
TPE = datetime.timezone(datetime.timedelta(hours=8))


def snapshot_id():
    """目前日曆快取的內容雜湊（QC 報告記錄用哪一版日曆）。"""
    import hashlib
    return hashlib.sha256(open(CACHE, "rb").read()).hexdigest()[:12] if os.path.exists(CACHE) else None


def trading_days():
    """TS_CAL_OFFLINE=1 時只讀快取（QC 用，不連網、不寫檔）；快取不存在就停止。"""
    if os.environ.get("TS_CAL_OFFLINE") == "1":
        if not os.path.exists(CACHE):
            raise SystemExit("離線模式但沒有交易日曆快取")
        d = json.load(open(CACHE))
        if len(d["dates"]) != len(set(d["dates"])) or d["dates"] != sorted(d["dates"]):
            raise SystemExit("交易日曆快取有重複或未排序")
        return d["dates"]
    fresh = os.path.exists(CACHE) and time.time() - os.path.getmtime(CACHE) < 86400
    if not fresh:
        url = "https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockTradingDate&start_date=2008-01-01"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=finmind_auth.headers()), timeout=120) as r:
                d = json.loads(r.read())
            if d.get("status") != 200 or not d.get("data"):
                raise RuntimeError(f"交易日曆回應異常：{d.get('msg')}")
            ds = [x["date"] for x in d["data"]]
            if len(ds) != len(set(ds)) or max(ds) < datetime.date.today().isoformat():
                raise RuntimeError("交易日曆有重複日期或未涵蓋今天")
            os.makedirs(os.path.dirname(CACHE), exist_ok=True)
            lk = locks.dir_lock(os.path.dirname(CACHE)); tok = locks.try_acquire(lk)
            if not tok:                                       # 別人正在寫日曆：沿用現有快取
                if os.path.exists(CACHE):
                    return json.load(open(CACHE))["dates"]
                raise SystemExit("交易日曆正被其他程序更新且尚無快取")
            tmp = CACHE + ".part"
            json.dump({"fetched_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                       "dates": sorted(x["date"] for x in d["data"])}, open(tmp, "w"))
            os.replace(tmp, CACHE); locks.release(lk, tok)
        except Exception as e:
            if not os.path.exists(CACHE):
                raise SystemExit(f"交易日曆抓不到且沒有快取：{e}")
            print("警告：交易日曆更新失敗，沿用舊快取：", e, flush=True)
    return json.load(open(CACHE))["dates"]


def last_closed_day():
    now = datetime.datetime.now(TPE); today = now.date().isoformat()
    days = [d for d in trading_days() if d <= today]
    if days and days[-1] == today and now.hour * 60 + now.minute < 21 * 60 + 30:
        days = days[:-1]
    return days[-1]
