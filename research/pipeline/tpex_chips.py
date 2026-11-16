"""櫃買中心官方籌碼與證券主檔資料（2026-11-15，供模型訓練的籌碼特徵核對與倖存者偏差處理）。
使用者：「手邊事情做完以後去下載一下那些資料，到時候要來訓練模型的資料」。
端點（由櫃買網站各頁 tables.init 的 action 找到，已實測；UA 標明用途、低頻）：
  insti   insti/dailyTrade?type=Daily&sect=AL&date=YYYY/MM/DD   三大法人買賣明細（個股，股數）。
          兩種版面：舊版 16 欄（外資、投信、自營自行、自營避險）在 tables[1]；2019 年後 24 欄在 tables[0]。
          實測 2007、2008、2010、2012、2013、2014-11 以前皆 0 列；2014-12-01 起有資料 → 從 2014-11-03 起抓以確認起點。
  margin  margin/balance?date=YYYY/MM/DD                        融資融券餘額（個股，張），2008 起有資料。
  sbl     margin/sbl?date=YYYY/MM/DD                            信用額度總量管制餘額（融券＋借券賣出，股），2013 起有資料（2012-06 為 0）。
  delist  company/deListed?date=YYYY&...&paging-size=200&paging-offset=0   終止上櫃公司（伺服器分頁；page 參數無效），抓 2000～2026 全部。
原樣保存（gzip）＋manifest（網址、時間、SHA-256、筆數、表格日期）；空表照存並標 rows=0；可續跑；新到舊。
驗證：stat=ok、回應日期＝請求日期、有資料時表格日期（民國）＝請求日期、totalCount＝實際列數。"""
import os, sys, json, time, gzip, hashlib, datetime, urllib.request
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths, tpex_ssl   # tpex_ssl：櫃買憑證與 Python 3.13+ 嚴格模式相容（仍完整驗證憑證）
DATA = paths.DATA                           # 資料根目錄（環境變數 TS_DATA），不寫進程式庫
OUT = os.path.join(DATA, "tpex_chips"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN = os.path.join(OUT, "manifest.jsonl")
PACE = 3.0                       # 與 tpex_extra.py（2 秒）同時跑，合計約每秒 0.8 次
UA = "taiwan-signal-research/1.0 (personal research; low rate)"
API = "https://www.tpex.org.tw/www/zh-tw/"
EP = {"insti": "insti/dailyTrade?type=Daily&sect=AL&date={d}&response=json",
      "margin": "margin/balance?date={d}&response=json",
      "sbl": "margin/sbl?date={d}&response=json"}
START = {"insti": "2014-11-03", "margin": "2008-01-02", "sbl": "2012-12-03"}
import cal_util   # 2026-11-16：日曆與截止日改為共用，讓每日增量自動延伸到最新已收盤交易日
DAYS = [d for d in cal_util.trading_days() if "2008-01-02" <= d <= cal_util.last_closed_day()]


def have(kind, d):
    """已抓：.json.gz（本程式寫的）或 .json（雲端備份還原的未壓縮原檔，已由 verify_restore 核對 SHA-256）。"""
    b = os.path.join(RAW, f"{kind}_{d}.json")
    return os.path.exists(b + ".gz") or os.path.exists(b)


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}), timeout=60) as r:
        return r.read()


def log(rec):
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def fetch_day(kind, d):
    url = API + EP[kind].format(d=d.replace("-", "/"))
    rec = {"name": f"{kind}_{d}", "kind": kind, "date": d, "url": url, "source": "TPEx official", "ok": False}
    for i in range(4):
        try:
            body = get(url); js = json.loads(body)
            tabs = [t for t in (js.get("tables") or []) if t.get("fields")]
            t = max(tabs, key=lambda x: len(x.get("data") or [])) if tabs else {}
            n = len(t.get("data") or [])
            want = f"{int(d[:4]) - 1911}/{d[5:7]}/{d[8:]}"
            rec.update(fetched_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(), sha256=hashlib.sha256(body).hexdigest(),
                       stat=js.get("stat"), resp_date=js.get("date"), table_date=t.get("date"), rows=n, total=t.get("totalCount"),
                       title=t.get("title"), nfields=len(t.get("fields") or []))
            if js.get("stat") != "ok":
                rec["error"] = f"stat {js.get('stat')}"
            elif js.get("date") and js.get("date") != d.replace("-", ""):
                rec["error"] = f"resp date {js.get('date')}"
            elif n and t.get("date") and t.get("date") != want:
                rec["error"] = f"table date {t.get('date')} != {want}"
            elif t.get("totalCount") is not None and t.get("totalCount") != n:
                rec["error"] = f"totalCount {t.get('totalCount')} != {n}"
            else:
                rec["ok"] = True
                tmp = os.path.join(RAW, f"{kind}_{d}.json.gz.part")
                open(tmp, "wb").write(gzip.compress(body, 6)); os.replace(tmp, os.path.join(RAW, f"{kind}_{d}.json.gz"))
            break
        except Exception as e:
            rec["error"] = str(e)[:200]; time.sleep(PACE * (3 + i * 3))
    log(rec)
    return rec


def fetch_delisted():
    """終止上櫃公司：網站用伺服器分頁（paging-size／paging-offset，見網站 tables.js 的 #k）。一年一次查 200 筆，
    回傳的 totalCount 必須等於實際筆數，否則中止（不靜默截斷）。
    2026-11-16 依 Codex 審查修正：每年的原始回應原樣存檔（delist_<年>.json.gz，manifest 雜湊可驗）；
    過去年份已存就跳過，「今年」每次執行都重抓並以抓取日命名另存（delist_<年>__F<日期>），名單會隨時間增加；
    年份上限隨今天延伸。delist_all.json.gz 每次由各年最新原始回應重建。"""
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date()
    allrows, pages = [], []
    for y in range(today.year, 1999, -1):
        name = f"delist_{y}" if y < today.year else f"delist_{y}__F{today.isoformat()}"
        path = os.path.join(RAW, name + ".json.gz")
        url = API + f"company/deListed?date={y}&code=&reason=-1&paging-table=0&paging-size=200&paging-offset=0&paging-order=0&paging-dir=asc&response=json"
        if os.path.exists(path):
            body = gzip.decompress(open(path, "rb").read())
        else:
            body = get(url)
            js = json.loads(body)
            rows = js.get("data") or []; total = js.get("totalCount")
            assert js.get("stat") == "ok" and total == len(rows) and total < 200, f"{y}: totalCount {total} ≠ 實際 {len(rows)}"
            tmp = path + ".part"; open(tmp, "wb").write(gzip.compress(body, 6)); os.replace(tmp, path)
            log({"name": name, "kind": "delist", "date": str(y), "ok": True, "rows": len(rows), "total": total, "url": url,
                 "sha256": hashlib.sha256(body).hexdigest(), "fetched_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()})
            time.sleep(PACE)
        js = json.loads(body); rows = js.get("data") or []
        fields = ["股票代號", "公司名稱", "終止上櫃日期", "終止上櫃原因", "公司資料網址"]
        assert all(len(r) == len(fields) for r in rows), y
        allrows += [dict(zip(fields, r), 查詢年度=y) for r in rows]
        pages.append({"year": y, "file": name, "sha256": hashlib.sha256(body).hexdigest(), "rows": len(rows)})
    codes = [r["股票代號"] for r in allrows]
    meta = {"built_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "pages": pages, "rows": len(allrows),
            "distinct_codes": len(set(codes)), "note": "由各年原始回應重建；日期為民國年-月-日；同一代號可能多次出現，不去重"}
    done = os.path.join(RAW, "delist_all.json.gz"); tmp = done + ".part"
    open(tmp, "wb").write(gzip.compress(json.dumps({"meta": meta, "data": allrows}, ensure_ascii=False).encode("utf-8"), 6)); os.replace(tmp, done)
    print("delist", meta["rows"], "rows", meta["distinct_codes"], "codes", flush=True)


if __name__ == "__main__":
    fetch_delisted()
    kinds = sys.argv[1:] or ["insti", "margin", "sbl"]
    todo = [(k, d) for d in reversed(DAYS) for k in kinds if d >= START[k] and not have(k, d)]
    print("todo", len(todo), flush=True)
    n = 0
    for k, d in todo:
        r = fetch_day(k, d); n += 1
        if not r["ok"] or n % 300 == 0:
            print(n, k, d, r.get("ok"), r.get("rows"), r.get("error", ""), flush=True)
        time.sleep(PACE)
    fails = sum(1 for k, d in todo if not have(k, d))
    print("ALL DONE" if not fails else f"FINISHED WITH {fails} FAILURES", flush=True)
    sys.exit(1 if fails else 0)                      # 有失敗就以非零結束碼結束，執行器據此不宣告完成
