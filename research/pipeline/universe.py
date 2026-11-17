"""應抓代號母體快照（2026-11-17，Codex 第 2 輪 I01／R04、總計畫 A4）。
來源（聯集；任何來源有的代號都在分母內，某來源沒有＝來源缺口，不縮小分母）：
  fm_priceadj  FinMind 主歷史 TaiwanStockPriceAdj 抓成功的代號（<DATA>/fm/manifest.jsonl）
  stockinfo    FinMind TaiwanStockInfo（type＝twse／tpex，排除興櫃與大盤指數）—— 每次建快照時重抓（檔名含抓取日）
  delisting    FinMind TaiwanStockDelisting（全部）—— 同上
  tpex_delist  櫃買官方終止上櫃名單（<DATA>/tpex_chips/raw/delist_all.json.gz，有就納入）
  twse_isin    證交所 ISIN 名冊：本模組尚未解析（格式待電腦端確認），快照中記為 not_included 與原因
快照：<DATA>/universe/universe_<UTC時間>_<內容雜湊前8碼>.json（原子寫入、不覆寫）；CURRENT.txt 指向最新快照。
抓取程式把快照 ID 記進每筆 manifest；QC 用同一個快照當逐檔資料的分母。"""
import os, sys, json, gzip, hashlib, datetime
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import paths, store, finmind_fetch, locks
DATA = paths.DATA
OUT = os.path.join(DATA, "universe"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN_PATH = os.path.join(OUT, "manifest.jsonl")


def build(allow_missing=()):
    """持有 universe 資料夾鎖、並在讀取期間持有 tpex_chips 資料夾鎖（固定來源版本；Codex 第 4 輪 #6）。"""
    with locks.held(locks.dir_lock(OUT), wait_seconds=3600), locks.held(locks.dir_lock(os.path.join(DATA, "tpex_chips")), wait_seconds=3600):
        return _build(allow_missing)


def _build(allow_missing=()):
    """建新快照：重抓兩份 FinMind 主檔（檔名含建立時間，每次都重抓）、讀 fm 主歷史與櫃買終止上櫃名單，與前一版快照聯集（不縮小）。
    必要來源（stockinfo、delisting、tpex_delist、fm_priceadj）缺少就停止，除非列在 allow_missing（會記在快照 notes）。"""
    man = store.Manifest(MAN_PATH)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    src, notes, files = {}, {}, {}
    p = os.path.join(DATA, "fm", "manifest.jsonl")
    if os.path.exists(p):
        last = {}
        for l in open(p, encoding="utf-8-sig"):
            r = json.loads(l)
            if r.get("dataset") == "TaiwanStockPriceAdj" and r.get("ticker"):
                last[str(r["ticker"])] = r                       # 取每個代號的最後一筆紀錄
        for t, r in last.items():
            if r.get("ok"):
                src.setdefault(t, set()).add("fm_priceadj")
        files["fm/manifest.jsonl"] = hashlib.sha256(open(p, "rb").read()).hexdigest()
    elif "fm_priceadj" not in allow_missing:
        raise SystemExit("fm/manifest.jsonl 不存在（主歷史尚未還原），不能建立母體快照")
    else:
        notes["fm_priceadj"] = "缺少（allow_missing）"
    for ds, tag in (("TaiwanStockInfo", "stockinfo"), ("TaiwanStockDelisting", "delisting")):
        name = f"{ds}__ALL__F{stamp}"
        finmind_fetch.save(RAW, man, name, finmind_fetch.API.format(ds=ds), "universe_master")
        rec = man.last.get(name); f = store.raw_path(RAW, name)
        if not rec or not rec.get("ok") or f is None or not rec.get("rows"):
            raise SystemExit(f"{ds} 抓不到或為空，無法建立母體快照（不縮小分母）")
        files[f"universe/raw/{os.path.basename(f)}"] = rec["sha256"]
        for r in json.loads(store.read_bytes(f))["data"]:
            if ds == "TaiwanStockInfo" and (r.get("type") not in ("twse", "tpex") or r.get("industry_category") in ("大盤", "Index")):
                continue
            src.setdefault(str(r["stock_id"]), set()).add(tag)
    td = os.path.join(DATA, "tpex_chips", "raw", "delist_all.json.gz")
    if os.path.exists(td):
        files["tpex_chips/raw/delist_all.json.gz"] = hashlib.sha256(open(td, "rb").read()).hexdigest()
        for r in json.load(gzip.open(td)).get("data") or []:
            src.setdefault(str(r["股票代號"]).strip(), set()).add("tpex_delist")
    elif "tpex_delist" not in allow_missing:
        raise SystemExit("櫃買終止上櫃名單 delist_all.json.gz 不存在：請先跑 tpex_chips.py delist（執行順序見 PC 說明）")
    else:
        notes["tpex_delist"] = "缺少（allow_missing）"
    notes["twse_isin"] = "not_included：ISIN 名冊格式待電腦端確認後加入（加入時 SPEC_VERSION 加一）"
    cur = os.path.join(OUT, "CURRENT.txt")
    if os.path.exists(cur):                                    # 與前一版聯集：母體只增不減（縮減須人工審查）
        prev_id = open(cur).read().strip()
        prev = json.load(open(os.path.join(OUT, f"universe_{prev_id}.json"), encoding="utf-8"))["tickers"]
        for t in prev:
            src.setdefault(t, set()).add("prev_snapshot")
        notes["previous_snapshot"] = prev_id
    tick = {k: sorted(v) for k, v in sorted(src.items())}
    tags = ["fm_priceadj", "stockinfo", "delisting", "tpex_delist"]
    body = {"tickers": tick, "by_source": {t: sum(t in v for v in tick.values()) for t in tags + ["prev_snapshot"]},
            "missing_by_source": {t: [k for k, v in tick.items() if t not in v] for t in tags},
            "notes": notes, "source_files": files}
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    uid = stamp + "_" + hashlib.sha256(blob).hexdigest()[:8]
    path = os.path.join(OUT, f"universe_{uid}.json")
    if os.path.exists(path):
        raise SystemExit(f"快照 {uid} 已存在，不覆寫")
    open(path + ".part", "wb").write(blob); os.replace(path + ".part", path)
    open(cur + ".part", "w").write(uid); os.replace(cur + ".part", cur)
    print("母體快照", uid, len(tick), "代號", body["by_source"], flush=True)
    return uid, sorted(tick)


def load(uid=None):
    uid = uid or open(os.path.join(OUT, "CURRENT.txt")).read().strip()
    return uid, sorted(json.load(open(os.path.join(OUT, f"universe_{uid}.json"), encoding="utf-8"))["tickers"])


if __name__ == "__main__":
    build()
