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
import paths, store, finmind_fetch
DATA = paths.DATA
OUT = os.path.join(DATA, "universe"); RAW = os.path.join(OUT, "raw"); os.makedirs(RAW, exist_ok=True)
MAN_PATH = os.path.join(OUT, "manifest.jsonl")


def build():
    man = store.Manifest(MAN_PATH)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
    src, notes = {}, {}
    p = os.path.join(DATA, "fm", "manifest.jsonl")
    if os.path.exists(p):
        for l in open(p, encoding="utf-8-sig"):
            r = json.loads(l)
            if r.get("ok") and r.get("dataset") == "TaiwanStockPriceAdj":
                src.setdefault(str(r["ticker"]), set()).add("fm_priceadj")
    else:
        notes["fm_priceadj"] = "fm/manifest.jsonl 不存在"
    for ds, tag in (("TaiwanStockInfo", "stockinfo"), ("TaiwanStockDelisting", "delisting")):
        name = f"{ds}__ALL__F{today}"
        finmind_fetch.save(RAW, man, name, finmind_fetch.API.format(ds=ds), "universe_master")
        rec = man.last.get(name)
        f = store.raw_path(RAW, name)
        if not rec or not rec.get("ok") or f is None or not rec.get("rows"):
            raise SystemExit(f"{ds} 抓不到或為空，無法建立母體快照（不縮小分母）")
        for r in json.loads(store.read_bytes(f))["data"]:
            if ds == "TaiwanStockInfo" and (r.get("type") not in ("twse", "tpex") or r.get("industry_category") in ("大盤", "Index")):
                continue
            src.setdefault(str(r["stock_id"]), set()).add(tag)
    td = os.path.join(DATA, "tpex_chips", "raw", "delist_all.json.gz")
    if os.path.exists(td):
        for r in json.load(gzip.open(td)).get("data") or []:
            src.setdefault(str(r["股票代號"]).strip(), set()).add("tpex_delist")
    else:
        notes["tpex_delist"] = "delist_all.json.gz 尚不存在"
    notes["twse_isin"] = "not_included：ISIN 名冊格式待電腦端確認後加入（加入時 SPEC_VERSION 加一）"
    tick = {k: sorted(v) for k, v in sorted(src.items())}
    tags = ["fm_priceadj", "stockinfo", "delisting", "tpex_delist"]
    body = {"tickers": tick, "by_source": {t: sum(t in v for v in tick.values()) for t in tags},
            "missing_by_source": {t: [k for k, v in tick.items() if t not in v] for t in tags},
            "notes": notes, "source_files": {k: v.get("sha256") for k, v in man.last.items() if k.endswith(today)}}
    blob = json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")
    uid = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + hashlib.sha256(blob).hexdigest()[:8]
    path = os.path.join(OUT, f"universe_{uid}.json")
    if os.path.exists(path):
        raise SystemExit(f"快照 {uid} 已存在，不覆寫")
    open(path + ".part", "wb").write(blob); os.replace(path + ".part", path)
    cur = os.path.join(OUT, "CURRENT.txt"); open(cur + ".part", "w").write(uid); os.replace(cur + ".part", cur)
    print("母體快照", uid, len(tick), "代號", body["by_source"], flush=True)
    return uid, sorted(tick)


def load(uid=None):
    uid = uid or open(os.path.join(OUT, "CURRENT.txt")).read().strip()
    return uid, sorted(json.load(open(os.path.join(OUT, f"universe_{uid}.json"), encoding="utf-8"))["tickers"])


if __name__ == "__main__":
    build()
