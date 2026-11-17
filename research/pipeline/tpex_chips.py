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


import tpex_guard   # F22：所有櫃買請求經共用守門（tpex_guard.py）


def get(url):
    return tpex_guard.open_json(url)


def log(rec):
    with open(MAN, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


DELIST_FIELDS = ["股票代號", "公司名稱", "終止上櫃日期", "終止上櫃原因", "公司資料網址"]
RECHECK_DAYS = 30      # 每年度名單至少每 30 天重抓一次版本（捕捉官方更正）；今年與去年每次執行都重抓


def delist_check(body):
    try:
        js = json.loads(body)
    except Exception:
        return "不是合法 JSON"
    rows = js.get("data") or []
    if js.get("stat") != "ok" or js.get("totalCount") != len(rows) or len(rows) >= 200:
        return f"stat {js.get('stat')}、totalCount {js.get('totalCount')}、實際 {len(rows)}（可能截斷）"
    if not all(isinstance(r, list) and len(r) == len(DELIST_FIELDS) for r in rows):
        return "欄位數不符"
    return None


def fetch_delisted():
    """終止上櫃公司（伺服器分頁，一年一次查 200 筆；totalCount 必須等於實際筆數，否則失敗、不靜默截斷）。
    2026-11-17 依 Codex 第 3 輪 #10：每份原始回應都以 delist_<年>__F<抓取時間> 存成版本（不覆寫），驗證式續跑（store）；
    今年與去年每次執行都抓新版本（跨年不漏去年最終名單），其他年度超過 30 天就再抓一版；
    各年取「最新且驗證通過」的版本重建 delist_all.json.gz，meta 記每年採用的檔名與 SHA-256。"""
    import store
    man = store.Manifest(MAN)
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    stamp = now.strftime("%Y%m%dT%H%M%S")
    fail = 0
    tpex_guard.check()                                       # 有停止紀錄 → 不送請求
    for y in range(now.year, 1999, -1):
        vers = sorted(k for k, r in man.last.items() if k.startswith(f"delist_{y}__F") and r.get("ok"))
        due = y >= now.year - 1 or not vers or \
            (now - datetime.datetime.strptime(vers[-1].split("__F")[1][:8], "%Y%m%d").replace(tzinfo=now.tzinfo)).days >= RECHECK_DAYS
        if not due:
            continue
        name = f"delist_{y}__F{stamp}"
        url = API + f"company/deListed?date={y}&code=&reason=-1&paging-table=0&paging-size=200&paging-offset=0&paging-order=0&paging-dir=asc&response=json"
        rec = {"name": name, "kind": "delist", "date": str(y), "url": url, "source": "TPEx official", "ok": False}
        for i in range(4):                                     # 暫時性錯誤（例：HTTP 525）重試
            try:
                body = get(url); err = delist_check(body)
                rec.update(sha256=hashlib.sha256(body).hexdigest(), fetched_utc=store.now_utc())
                if err:
                    rec.update(state="failed", msg=err)
                else:
                    store.write_raw(RAW, name, body); rec.update(ok=True, state="validated", rows=len(json.loads(body)["data"]))
                break
            except (tpex_guard.Blocked, tpex_guard.TooManyFailures) as e:   # 不重試；先記 manifest 再往上丟
                try:
                    rec.update(state="blocked_stop" if isinstance(e, tpex_guard.Blocked) else "failure_stop", msg=str(e)[:200]); man.append(rec)
                except Exception:
                    pass
                raise
            except Exception as e:
                rec.update(state="failed", msg=str(e)[:200]); time.sleep(PACE * (3 + i * 3))
        man.append(rec); fail += not rec["ok"]
        time.sleep(PACE)
    allrows, pages = [], []
    for y in range(now.year, 1999, -1):
        vers = sorted(k for k, r in man.last.items() if (k.startswith(f"delist_{y}__F") or k == f"delist_{y}") and r.get("ok"))
        pick = None
        for k in reversed(vers):                                 # 最新且驗證通過（檔案＋SHA＋內容）
            if store.check_existing(RAW, k, man, delist_check)[0] == "done":
                pick = k; break
        if pick is None:
            raise SystemExit(f"{y} 年沒有可用的終止上櫃名單版本，不重建 delist_all（不縮小名單）")
        body = store.read_bytes(store.raw_path(RAW, pick))
        rows = json.loads(body)["data"]
        allrows += [dict(zip(DELIST_FIELDS, r), 查詢年度=y) for r in rows]
        pages.append({"year": y, "file": pick, "sha256": hashlib.sha256(body).hexdigest(), "rows": len(rows)})
    meta = {"built_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "pages": pages, "rows": len(allrows),
            "distinct_codes": len({r["股票代號"] for r in allrows}), "note": "由各年最新驗證版本重建；日期為民國年-月-日；同一代號可能多次出現，不去重"}
    done = os.path.join(RAW, "delist_all.json.gz"); tmp = done + ".part"
    open(tmp, "wb").write(gzip.compress(json.dumps({"meta": meta, "data": allrows}, ensure_ascii=False).encode("utf-8"), 6)); os.replace(tmp, done)
    print("delist", meta["rows"], "rows", meta["distinct_codes"], "codes；本次抓取失敗", fail, flush=True)
    return fail


def main():
    import spec, store, tpex_fetch, locks
    with locks.held(locks.dir_lock(OUT)):                 # 整個執行期間持有資料夾鎖
        f1 = fetch_delisted()
        args = sys.argv[1:]
        if args == ["delist"]:                            # 只更新終止上櫃名單（建母體快照前先跑這個）
            return 1 if f1 else 0
        kinds = args or list(spec.TPEX["tpex_chips"])
        man = store.Manifest(MAN)
        f2 = tpex_fetch.run(RAW, man, {k: spec.TPEX["tpex_chips"][k] for k in kinds}, DAYS, PACE)
    return 1 if (f1 or f2) else 0


if __name__ == "__main__":
    tpex_guard.main_wrapper(main)                         # 封鎖 → 結束碼 3
