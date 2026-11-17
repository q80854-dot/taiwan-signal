"""F24／F12-c：證交所 ISIN 官方證券編碼 → 權威證券類型分類（2026-11-17；規劃 docs/research/F24_AUTHORITATIVE_CLASS_SOURCES_20261117.md 第 2 版，Codex 第 2 輪可執行）。
來源：twse_pc/isin_raw/listed_{twse,tpex}.html、emerging.html（isin.twse.com.tw 官方，證交所；**不是櫃買，不在 F22 封鎖內**）。只讀本機、不連網。
原則（Codex F24 必修）：
- 以官方分組（section，中文大類）為分類主軸，CFICode（ISO 10962，保留完整六碼）作交叉核對。
- 兩者一致才給確定分類；CFI 空、沒看過的 section、或 CFI 與分組衝突 → 標「待確認」，**不退回「4 碼」代號猜測**。
- 分類≠可交易：全額交割、暫停買賣等交易狀態不改變證券類型，本模組只定類型，不判可否交易、不決定母體資格。
- 這是擷取當日（台北）**快照**，非逐日歷史：觀測日≠分類生效日；不得用最新分類回填歷史。
用法：python isin_classify.py build   或   from isin_classify import load, classify_code, common_stock_set"""
import os, re, json, gzip, csv, hashlib, datetime
BASE = os.path.dirname(os.path.abspath(__file__))

ISIN_FILES = (("listed_twse", "twse"), ("listed_tpex", "tpex"), ("emerging", "emerging"))

# 正規化後的類型 → 期望的 CFICode 條件（交叉核對用）。回傳 True 表示 CFI 支持該類型。
def _cfi_common(c):      return c[:2] == "ES"                      # 權益-普通股
def _cfi_preferred(c):   return c[:2] in ("EP", "ER", "EF")        # 權益-特別股／可轉換特別股
def _cfi_etf(c):         return c[:2] in ("CE", "CB", "CI")        # 集合投資-ETF 類
def _cfi_etn(c):         return c[:2] in ("CM", "DX") or c[:1] == "D"  # ETN（本資料為 CMXXXU）
def _cfi_warrant(c):     return c[:2] == "RW"                      # 權利-認購售權證
def _cfi_beneficiary(c): return c[:1] in ("D", "C")               # 受益證券（債務或集合投資型）
def _cfi_tdr(c):         return c[:2] in ("EM", "ED") or c[:1] == "E"  # 存託憑證

# section 關鍵字 → (正規化類型, 交叉核對函式, is_common 預設)
# is_common：True=普通股；False=明確非普通股；None=由分類另判（待確認）
SECTION_RULES = [
    (("股票", "創新板"),   "普通股",   _cfi_common,      True),
    (("特別股",),          "特別股",   _cfi_preferred,   False),
    (("ETF",),             "ETF",      _cfi_etf,         False),
    (("ETN",),             "ETN",      _cfi_etn,         False),
    (("認購", "認售", "權證"), "權證",  _cfi_warrant,     False),
    (("受益證券", "受益憑證", "不動產投資信託"), "受益證券", _cfi_beneficiary, False),
    (("存託憑證", "TDR"),  "存託憑證", _cfi_tdr,         False),
]


def classify(section, cfi):
    """回傳 (sec_type, is_common, flag)。
    flag：ok｜cfi_empty｜cfi_section_conflict｜section_unknown。is_common：True／False／None(待確認)。"""
    sec = (section or "").strip()
    cfi = (cfi or "").strip()
    if not sec:
        return ("待確認", None, "section_unknown")
    rule = None
    for keys, label, chk, isc in SECTION_RULES:
        if any(k in sec for k in keys):
            rule = (label, chk, isc); break
    if rule is None:
        return ("待確認", None, "section_unknown")        # 沒看過的官方分組：不猜
    label, chk, isc = rule
    if not cfi:
        return ("待確認", None, "cfi_empty")               # 分組有、CFI 空：待確認，不逕判
    if not chk(cfi):
        return ("待確認", None, "cfi_section_conflict")    # 分組與 CFI 衝突：待確認
    return (label, isc, "ok")                              # 分組與 CFI 一致：確定


def _sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _rows(html):
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
        tds = [re.sub(r"<[^>]+>", "", x).replace("&nbsp;", " ").replace("　", " ").strip()
               for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
        yield tds


def load(DATA, inputs=None):
    """解析 ISIN → {(market, code): record}。record 含官方欄位＋sec_type／is_common／flag／snapshot_date／source／source_sha。
    market 為證券實際所屬市場（twse／tpex／emerging）。inputs（可選）附加 (相對路徑, sha) 供上游記錄。"""
    folder = os.path.join(DATA, "twse_pc", "isin_raw")
    man = {}
    mp = os.path.join(folder, "manifest.jsonl")
    if os.path.exists(mp):
        for l in open(mp, encoding="utf-8-sig"):
            if l.strip():
                e = json.loads(l); man[e["name"]] = e
    out = {}
    for name, market in ISIN_FILES:
        p = os.path.join(folder, name + ".html")
        if not os.path.exists(p):
            continue
        sha = _sha(p)
        if inputs is not None:
            inputs.append((os.path.relpath(p, DATA), sha))
        raw = open(p, "rb").read()
        try:
            html = raw.decode("utf-8")
        except UnicodeDecodeError:
            html = raw.decode("cp950", errors="replace")
        fetched = man.get(name, {}).get("fetched_utc", "")[:19]
        snap = (datetime.datetime.fromisoformat(fetched) + datetime.timedelta(hours=8)).date().isoformat() if fetched else None
        section = None
        for tds in _rows(html):
            if len(tds) == 1 or (tds and all(not x for x in tds[1:])):
                if tds and tds[0]:
                    section = tds[0].strip()
                continue
            if len(tds) >= 6 and tds[1].startswith("TW"):
                m = re.match(r"(\S+)[\s ]+(.+)", tds[0])
                if not m:
                    continue
                code, nm = m.group(1), m.group(2).strip()
                cfi = tds[5].strip()
                sec_type, is_common, flag = classify(section, cfi)
                out[(market, code)] = {
                    "market": market, "code": code, "name": nm, "isin": tds[1],
                    "list_date": tds[2], "market_label": tds[3], "industry": tds[4] or None,
                    "cfi": cfi, "section": section, "sec_type": sec_type,
                    "is_common": is_common, "flag": flag, "snapshot_date": snap,
                    "source": f"twse_pc/isin_raw/{name}.html", "source_sha256": sha}
    return out


def classify_code(DATA, market, code, table=None):
    """查單一 (market, code)。回傳 record 或 None（不在現行名冊快照）。"""
    t = table if table is not None else load(DATA)
    return t.get((market, code))


def common_stock_set(DATA, market, table=None):
    """回傳某市場在快照中 is_common==True 的代號集合（僅快照時點，非逐日歷史）。"""
    t = table if table is not None else load(DATA)
    return {code for (m, code), r in t.items() if m == market and r["is_common"] is True}


FIELDS = ["market", "code", "name", "isin", "list_date", "market_label", "industry",
          "cfi", "section", "sec_type", "is_common", "flag", "snapshot_date", "source", "source_sha256"]


def build(DATA, observed_tpex=None):
    """輸出分類表與摘要到 derived/isin_classify/<stamp>/。observed_tpex（可選）：觀測母體代號集合，用來算涵蓋。回傳摘要 dict。"""
    import collections
    table = load(DATA)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(DATA, "derived", "isin_classify", stamp); os.makedirs(out, exist_ok=True)
    recs = [table[k] for k in sorted(table)]
    with gzip.open(os.path.join(out, "isin_classification.csv.gz"), "wt", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader()
        for r in recs:
            w.writerow(r)
    by_market = collections.defaultdict(lambda: collections.Counter())
    flags = collections.defaultdict(lambda: collections.Counter())
    for r in recs:
        by_market[r["market"]][r["sec_type"]] += 1
        if r["flag"] != "ok":
            flags[r["market"]][r["flag"]] += 1
    summary = {"snapshot_dates": {m: next((r["snapshot_date"] for r in recs if r["market"] == m), None) for m in ("twse", "tpex", "emerging")},
               "counts_by_market_type": {m: dict(c) for m, c in by_market.items()},
               "flags_by_market": {m: dict(c) for m, c in flags.items()},
               "stamp": stamp}
    if observed_tpex is not None:
        cov = collections.Counter()
        unresolved = []
        for code in sorted(observed_tpex):
            r = table.get(("tpex", code))
            if r is not None:                                  # 快照中仍在上櫃
                if r["is_common"] is True:
                    cov["在櫃_普通股"] += 1
                elif r["is_common"] is False:
                    cov["在櫃_非普通股_" + r["sec_type"]] += 1
                else:
                    cov["在櫃_待確認_" + r["flag"]] += 1
                    unresolved.append({"code": code, "state": "在櫃_待確認", "flag": r["flag"], "section": r["section"], "cfi": r["cfi"]})
                continue
            # 不在上櫃快照：查是否轉到其他市場（轉板／代號異動；Codex F24 #2）。歷史上櫃期間類型不由此證實。
            alt = table.get(("twse", code)) or table.get(("emerging", code))
            if alt is not None:
                cov[f"現於{alt['market']}市場_{alt['sec_type']}"] += 1
                unresolved.append({"code": code, "state": f"現於{alt['market']}市場", "now_market": alt["market"],
                                   "now_sec_type": alt["sec_type"], "note": "可能轉板或代號異動；歷史上櫃期間的類型未證實"})
            else:
                cov["完全不在現行快照"] += 1
                unresolved.append({"code": code, "state": "完全不在現行快照", "note": "可能已下市；逐日歷史類型未知"})
        summary["observed_tpex_total"] = len(observed_tpex)
        summary["observed_tpex_coverage"] = dict(cov)
        with gzip.open(os.path.join(out, "observed_tpex_unresolved.jsonl.gz"), "wt", encoding="utf-8") as f:
            for u in unresolved:
                f.write(json.dumps(u, ensure_ascii=False) + "\n")
    json.dump(summary, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return summary, out


def _latest_observed_tpex(DATA):
    """從最新的 security_master 觀測區段取得觀測到的上櫃代號集合（只讀 A2 衍生輸出）。無則回 None。"""
    root = os.path.join(DATA, "derived", "security_master")
    if not os.path.isdir(root):
        return None
    builds = sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)))
    for b in reversed(builds):
        seg = os.path.join(root, b, "observation_segments.jsonl.gz")
        if os.path.exists(seg):
            codes = set()
            for l in gzip.open(seg, "rt", encoding="utf-8"):
                if l.strip():
                    r = json.loads(l)
                    if r.get("market") == "tpex":
                        codes.add(r["code"])
            return codes, b
    return None


if __name__ == "__main__":
    import sys, paths
    DATA = paths.DATA
    ot = _latest_observed_tpex(DATA)
    observed, obuild = (ot if ot else (None, None))
    summary, out = build(DATA, observed)
    print(json.dumps({"out": os.path.relpath(out, DATA), "observed_build": obuild, **summary}, ensure_ascii=False, indent=1))
