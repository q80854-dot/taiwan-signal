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

# ISIN 格式：2 碼國碼（含境外註冊，如開曼 KYG）＋9 碼英數＋1 碼檢核。不可只認 TW（會漏掉 KYG 等境外註冊普通股；Codex F24B #1）。
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
# CFICode（ISO 10962）：恰 6 個大寫英文字母（含 X 表不適用）。
CFI_RE = re.compile(r"^[A-Z]{6}$")

# 各正規化類型接受的 CFI 前兩碼，**取自本機官方原檔實際出現者**（證據型；非 ISO 全集推測）。
# 新前綴 → 不在集合 → 待確認，供審查，不逕放行。
CFI_ACCEPT = {
    "普通股":   {"ES"},
    "特別股":   {"EP", "EF"},        # 本機：EPNRAR（特別股）、EF（可轉換特別股）
    "ETF":      {"CE"},
    "ETN":      {"CM"},
    "權證":     {"RW"},
    "受益證券": {"DA", "CB"},        # 本機：DAFU（基礎受益證券）、CB（指數投資型受益證券）
    "存託憑證": {"ED"},
}
# is_common 預設（確定分類時）：只有普通股 True，其餘明確類型 False。
_IS_COMMON = {"普通股": True}


# 官方分組標題 → 正規化類型。取自本機官方快照的**實際標題**，正規化後**完全比對**（Codex F24B #1）。
# 未列即待確認，不用子字串優先命中（避免「未知特別股分組」被誤分類）。
SECTION_TITLES = {
    "股票": "普通股",
    "創新板": "普通股",
    "特別股": "特別股",
    "ETF": "ETF",
    "ETN": "ETN",
    "上市認購(售)權證": "權證",
    "上櫃認購(售)權證": "權證",
    "受益證券-不動產投資信託": "受益證券",
    "受益證券-資產基礎證券": "受益證券",
    "臺灣存託憑證(TDR)": "存託憑證",
}
# 正規化：去所有空白、全形括號→半形（容忍（售）這類變體），再完全比對。
_FW = {"（": "(", "）": ")", "　": ""}


def _norm_section(s):
    s = (s or "")
    for a, b in _FW.items():
        s = s.replace(a, b)
    return re.sub(r"\s", "", s)


def _section_type(sec):
    """官方分組 → 正規化類型；沒看過的分組回 None（→ 待確認，不猜）。正規化後完全比對，不用子字串。"""
    if not sec:
        return None
    return SECTION_TITLES.get(_norm_section(sec))


def classify(section, cfi):
    """回傳 (sec_type, is_common, flag)。
    flag：ok｜cfi_empty｜cfi_malformed｜cfi_section_conflict｜section_unknown。is_common：True／False／None(待確認)。"""
    sec = (section or "").strip()
    cfi = (cfi or "").strip()
    if not sec:
        return ("待確認", None, "section_unknown")
    label = _section_type(sec)
    if label is None:
        return ("待確認", None, "section_unknown")        # 沒看過的官方分組：不猜
    if not cfi:
        return ("待確認", None, "cfi_empty")               # 分組有、CFI 空：待確認
    if not CFI_RE.match(cfi):
        return ("待確認", None, "cfi_malformed")           # CFI 非六碼英文字母：待確認
    if cfi[:2] not in CFI_ACCEPT[label]:
        return ("待確認", None, "cfi_section_conflict")    # CFI 前綴不在該類型的本機證據集：待確認
    return (label, _IS_COMMON.get(label, False), "ok")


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
    status = {}
    for name, market in ISIN_FILES:
        p = os.path.join(folder, name + ".html")
        st = {"exists": os.path.exists(p), "rows_parsed": 0, "snapshot_date": None, "has_manifest": name in man}
        status[name] = st
        if not st["exists"]:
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
        st["snapshot_date"] = snap
        section = None
        for tds in _rows(html):
            if len(tds) == 1 or (tds and all(not x for x in tds[1:])):
                if tds and tds[0]:
                    section = tds[0].strip()
                continue
            if len(tds) >= 6 and ISIN_RE.match(tds[1]):       # 以 ISIN 格式判資料列（含 KYG 等境外註冊）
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
                st["rows_parsed"] += 1
    return out, status


def classify_code(DATA, market, code, table=None):
    """查單一 (market, code)。回傳 record 或 None（不在現行名冊快照）。"""
    t = table if table is not None else load(DATA)[0]
    return t.get((market, code))


def common_stock_set(DATA, market, table=None):
    """回傳某市場在快照中 is_common==True 的代號集合（僅快照時點，非逐日歷史）。"""
    t = table if table is not None else load(DATA)[0]
    return {code for (m, code), r in t.items() if m == market and r["is_common"] is True}


# 三態 is_common 的 CSV 契約：true／false／unknown（不用空字串，避免下游把空當 False）。
def _iscommon_str(v):
    return "true" if v is True else ("false" if v is False else "unknown")


FIELDS = ["market", "code", "name", "isin", "list_date", "market_label", "industry",
          "cfi", "section", "sec_type", "is_common", "flag", "snapshot_date", "source", "source_sha256"]


def build(DATA, observed_tpex=None):
    """輸出分類表與摘要到 derived/isin_classify/<stamp>/。observed_tpex（可選）：觀測母體代號集合，用來算涵蓋。回傳摘要 dict。"""
    import collections
    table, status = load(DATA)
    # 輸入完整＝三個檔都在、都有解析到列、都有快照日、都有 manifest（Codex F24B #3：不只看檔案存在）。
    missing = [n for n, s in status.items() if not s["exists"]]
    inputs_complete = all(s["exists"] and s["rows_parsed"] > 0 and s["snapshot_date"] and s["has_manifest"] for s in status.values())
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(DATA, "derived", "isin_classify", stamp); os.makedirs(out, exist_ok=True)
    recs = [table[k] for k in sorted(table)]
    with gzip.open(os.path.join(out, "isin_classification.csv.gz"), "wt", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS); w.writeheader()
        for r in recs:
            w.writerow({**r, "is_common": _iscommon_str(r["is_common"])})
    by_market = collections.defaultdict(lambda: collections.Counter())
    flags = collections.defaultdict(lambda: collections.Counter())
    for r in recs:
        by_market[r["market"]][r["sec_type"]] += 1
        if r["flag"] != "ok":
            flags[r["market"]][r["flag"]] += 1
    summary = {"snapshot_dates": {m: next((r["snapshot_date"] for r in recs if r["market"] == m), None) for m in ("twse", "tpex", "emerging")},
               "counts_by_market_type": {m: dict(c) for m, c in by_market.items()},
               "flags_by_market": {m: dict(c) for m, c in flags.items()},
               "inputs_complete": inputs_complete, "missing_source_files": missing,
               "source_status": status, "stamp": stamp}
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
            # 不在上櫃快照：查同代號是否見於其他市場。單憑同代號不能證明同一證券或已轉板（Codex F24B #2）。
            alt = table.get(("twse", code)) or table.get(("emerging", code))
            if alt is not None:
                cov[f"快照同代號見於{alt['market']}_{alt['sec_type']}"] += 1
                unresolved.append({"code": code, "state": f"快照同代號見於{alt['market']}", "now_market": alt["market"],
                                   "now_sec_type": alt["sec_type"], "note": "同代號不代表同一證券；歷史上櫃期間類型未證實"})
            else:
                cov["未於所讀快照找到"] += 1
                unresolved.append({"code": code, "state": "未於所讀快照找到", "note": "原因及歷史類型待確認"})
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
