"""F6：A3／A4 股價逐列對帳（docs/research/F6_A3A4_PRICE_DESIGN_20261118.md 第 5 版，Codex 判定可實作）。
官方日行情（證交所 MI「每日收盤行情」、櫃買「上櫃股票每日收盤行情」）為價格權威；FinMind TaiwanStockPrice 只作交叉核對。
只讀本機、不連網。產物：TS_DATA/derived/price_check/<UTC>_<隨機碼>/。
用法：python price_check.py [--a2 <A2 建置識別碼>]（預設取 derived/security_master 下最新建置）"""
import os, sys, re, csv, gzip, json, math, random, hashlib, argparse, datetime, collections, subprocess, tempfile, shutil
from decimal import Decimal, InvalidOperation
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import locks

PRICE = ("open", "high", "low", "close")
FM_COL = {"open": "open", "high": "max", "low": "min", "close": "close", "volume": "Trading_Volume"}
MARKETS = ("twse", "tpex")
SPEC = {
    "twse": dict(folder=("twse_pc", "pit_raw"), prefix="mi_", title="每日收盤行情",
                 f={"code": "證券代號", "name": "證券名稱", "volume": "成交股數", "trades": "成交筆數", "money": "成交金額",
                    "open": "開盤價", "high": "最高價", "low": "最低價", "close": "收盤價"}),
    "tpex": dict(folder=("tpex_daily", "raw"), prefix="otc_", title="上櫃股票每日收盤行情",
                 f={"code": "代號", "name": "名稱", "volume": "成交股數", "trades": "成交筆數", "money": "成交金額(元)",
                    "open": "開盤", "high": "最高", "low": "最低", "close": "收盤"}),
}
BLANKS = {"", "--", "---", "----", "－", "—", "－－", "——"}
CLASSES = ("F1", "F2", "U2", "U4", "U3", "U1", "E3", "V2", "E2", "V1", "E1")
FLOAT_EPS = Decimal("1e-9")
V3_CATS = ("價格欄位缺值或非數字", "價格為負", "有量但四價皆為0", "部分價格為0", "OHLC不一致")


# ---------------- 共用 ----------------
def sha_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def load_json_file(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)


def gz_writer(p):
    """可重現的 gzip 文字輸出：mtime=0、不寫檔名。"""
    raw = open(p, "wb")
    gz = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0)
    import io
    tw = io.TextIOWrapper(gz, encoding="utf-8", newline="")
    tw._raw_handles = (gz, raw)
    return tw


def gz_close(tw):
    tw.flush(); tw.close()
    gz, raw = tw._raw_handles
    raw.close()


def cell(x):
    """官方欄位三態：('num', Decimal)／('blank', None)／('bad', None)。"""
    if x is None:
        return ("blank", None)
    s = str(x).replace(",", "").replace("<br>", "").strip()
    if s in BLANKS:
        return ("blank", None)
    try:
        d = Decimal(s)
    except InvalidOperation:
        return ("bad", None)
    if not d.is_finite():
        return ("bad", None)
    return ("num", d)


def fm_num(x):
    """FinMind 數值：只接受 JSON 數字（不含布林）且有限；回傳 Decimal(repr) 或 None。"""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return Decimal(repr(x)) if isinstance(x, float) else Decimal(x)


def v3_num(x):
    """重現 qc_v3.num：只接受 JSON 數字（不含布林），回 float。"""
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    return None


def v3_numl(x):
    v = v3_num(x)
    if v is not None:
        return v
    if isinstance(x, str):
        try:
            return float(x)
        except ValueError:
            return None
    return None


def v3_items(name, r):
    """重現 qc_v3.check_file 的股價篩選（相位分類不重現；OHLC 不一致合併為單一類）。回傳 [(類別, 值元組)]。"""
    d = r.get("date")
    p = [v3_num(r.get(x)) for x in ("open", "max", "min", "close")]
    v = v3_numl(r.get("Trading_Volume")) or 0
    if any(x is None for x in p):
        return [("價格欄位缺值或非數字", ())]
    o, h, l, c = p
    if min(p) < 0:
        return [("價格為負", (o, h, l, c))]
    z = sum(1 for x in p if x == 0)
    if z == 4:
        return [("有量但四價皆為0", (v,))] if v > 0 else []
    if z:
        return [("部分價格為0", (o, h, l, c))]
    if not (h + 1e-9 >= max(o, c, l) and l - 1e-9 <= min(o, c)):
        return [("OHLC不一致", (o, h, l, c))]
    return []


def valid_date(s):
    try:
        return isinstance(s, str) and len(s) == 10 and datetime.date.fromisoformat(s).isoformat() == s
    except ValueError:
        return False


# ---------------- 官方讀取 ----------------
def _roc_ok(text, day, pat):
    m = re.search(pat, str(text or ""))
    if not m:
        return False
    y, mo, dd = int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))
    return f"{y:04d}-{mo:02d}-{dd:02d}" == day


def parse_one(path, market, day):
    """解析單一官方檔。回傳 (狀態, 內容)；內容＝dict(title, table_index, fields, rows=[原始列])。"""
    sp = SPEC[market]
    try:
        j = load_json_file(path)
    except Exception as e:
        return f"parse_error:{type(e).__name__}", None
    try:
        idx = next((i for i, t in enumerate(j.get("tables") or []) if isinstance(t, dict)
                    and sp["title"] in str(t.get("title") or "") and isinstance(t.get("data"), list) and t.get("data")), None)
        if idx is None:
            return "table_not_found", None
        t = j["tables"][idx]
        fields = [str(x).replace("<br>", "").strip() for x in (t.get("fields") or [])]
        need = sp["f"]
        if any(v not in fields for v in need.values()):
            return "header_mismatch", None
        ymd = day.replace("-", "")
        if market == "twse":
            ok_date = str(j.get("date") or "") == ymd and _roc_ok(t.get("title"), day, r"^\s*([0-9]{2,3})年([0-9]{1,2})月([0-9]{1,2})日")   # 只接受 ASCII 數字
        else:
            ok_date = str(j.get("date") or "") == ymd and _roc_ok(t.get("date"), day, r"^\s*([0-9]{2,3})/([0-9]{1,2})/([0-9]{1,2})\s*$")   # 只接受 ASCII 數字
        if not ok_date:
            return "date_mismatch", None
        pos = {k: fields.index(v) for k, v in need.items()}
        rows = []
        for ri, r in enumerate(t["data"]):
            if not isinstance(r, list):
                return "parse_error:RowNotList", None
            rows.append({k: (str(r[i]) if i < len(r) and r[i] is not None else None) for k, i in pos.items()} | {"_ri": ri})
        full = json.dumps({"top_date": j.get("date"), "title": t.get("title"), "date": t.get("date"), "fields": t.get("fields"), "data": t.get("data")},
                          ensure_ascii=False, sort_keys=True)
        return "ok", {"title": t.get("title"), "table_index": idx, "fields": fields, "rows": rows, "full": full}
    except Exception as e:
        return f"parse_error:{type(e).__name__}", None


def read_market_day(DATA, market, day, listing):
    """同日同市場的讀取（D2）。回傳 dict(status, status_json, status_gz, used, sha_json, sha_gz, content)。"""
    sp = SPEC[market]
    stem = sp["prefix"] + (day.replace("-", "") if market == "twse" else day)
    folder = os.path.join(DATA, *sp["folder"])
    pj, pg = os.path.join(folder, stem + ".json"), os.path.join(folder, stem + ".json.gz")
    hj, hg = (stem + ".json") in listing, (stem + ".json.gz") in listing
    res = {"status": None, "status_json": "absent", "status_gz": "absent", "used": None, "sha_json": None, "sha_gz": None, "content": None}
    cj = cg = None
    if hj:
        res["sha_json"] = sha_file(pj); res["status_json"], cj = parse_one(pj, market, day)
    if hg:
        res["sha_gz"] = sha_file(pg); res["status_gz"], cg = parse_one(pg, market, day)
    if not hj and not hg:
        res["status"] = "missing_file"
    elif hj and hg:
        sj, sg = res["status_json"], res["status_gz"]
        if sj == "ok" and sg == "ok":
            same = cj["full"] == cg["full"] and cj["table_index"] == cg["table_index"]   # 標題、表日期、原始欄位、全部原始資料列完全相同
            if same:
                res.update(status="ok", used=os.path.relpath(pg, DATA), content=cg)
            else:
                res["status"] = "file_conflict"
        elif sj == "ok" or sg == "ok":
            res["status"] = "file_conflict"
        else:
            res["status"] = "both_failed"
    else:
        st, c, p = (res["status_json"], cj, pj) if hj else (res["status_gz"], cg, pg)
        res["status"] = st
        if st == "ok":
            res.update(used=os.path.relpath(p, DATA), content=c)
    res["sha_used"] = (res["sha_gz"] if res["used"] and res["used"].endswith(".gz") else res["sha_json"]) if res["used"] else None
    return res


def official_row(r):
    """官方列 → 面板欄位（D3）。"""
    cells = {k: cell(r.get(k)) for k in PRICE}
    states = [cells[k][0] for k in PRICE]
    if "bad" in states:
        st = "unparsable"
    elif all(s == "num" for s in states):
        st = "ohlc_all"
    elif all(s == "blank" for s in states):
        st = "no_ohlc"
    else:
        st = "ohlc_partial"
    issues = []
    if st == "unparsable":
        issues.append("unparsable")
    if st == "ohlc_partial":
        issues.append("partial")
    nums = [cells[k][1] for k in PRICE if cells[k][0] == "num"]
    if any(x <= 0 for x in nums):
        issues.append("nonpositive")
    if st == "ohlc_all":
        o, h, l, c = (cells[k][1] for k in PRICE)
        if h < max(o, c, l) or l > min(o, c):
            issues.append("ohlc_inconsistent")
    extra = {k: cell(r.get(k)) for k in ("volume", "trades", "money")}
    return cells, st, issues, extra


# ---------------- A2 輸入 ----------------
def a2_latest(DATA):
    root = os.path.join(DATA, "derived", "security_master")
    builds = sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "MANIFEST.json")))
    return builds[-1]


# ---------------- 分類 ----------------
def classify(fm, st, ours, a2, sha_state, off_rows):
    """D4。fm：dict(dup, f2_reasons, prices{k:Decimal}, ...)；st/ours/a2/sha_state：dict 以市場為鍵；off_rows：dict 市場→[官方列紀錄]。
    回傳 (類別, reasons, 使用市場或 None)。"""
    reasons = []
    if fm["dup"]:
        reasons.append("fm_duplicate_key")
    reasons += fm["f2_reasons"]
    for m in MARKETS:
        if st[m] != "ok":
            reasons.append(f"official_{m}_status={st[m]}")
    for m in MARKETS:
        if st[m] == "ok":
            if sha_state[m] != "match":
                reasons.append(f"sha_{m}={sha_state[m]}")
            if ours[m] != a2[m]:
                reasons.append(f"presence_{m}:ours={int(ours[m])},a2={int(a2[m])}")
        else:
            reasons.append(f"presence_{m}:ours=unknown,a2={int(a2[m])}")
    if fm["dup"]:
        return "F1", reasons, None
    if fm["f2_reasons"]:
        return "F2", reasons, None
    if any(st[m] != "ok" for m in MARKETS):
        return "U2", reasons, None
    if any(sha_state[m] != "match" or ours[m] != a2[m] for m in MARKETS):
        return "U4", reasons, None
    present = [m for m in MARKETS if ours[m]]
    if len(present) == 2:
        return "U3", reasons + ["present_in_both"], None
    if not present:
        return "U1", reasons + ["absent_in_both_tables"], None
    m = present[0]
    rows = off_rows[m]
    issues = sorted({i for r in rows for i in r["issues"]})
    if issues:
        return "E3", reasons + [f"official_issues={','.join(issues)}"], m
    r = rows[0]
    fp = fm["prices"]
    if r["ohlc_state"] == "no_ohlc":
        if all(fp[k] == 0 for k in PRICE):
            return "V2", reasons, m
        return "E2", reasons + ["fm_nonzero_price_vs_official_no_ohlc"], m
    if all(fp[k] == r["prices"][k] for k in PRICE):
        return "V1", reasons, m
    return "E1", reasons + ["price_mismatch:" + ",".join(k for k in PRICE if fp[k] != r["prices"][k])], m


def float_repr_only(fp, op):
    diffs = [abs(fp[k] - op[k]) for k in PRICE if fp[k] != op[k]]
    return bool(diffs) and all(d <= FLOAT_EPS for d in diffs)


# ---------------- 抽樣核對（獨立重算，不共用主流程的讀檔、解析與分類函式） ----------------
_IV_BLANK = {"", "--", "---", "----", "－", "—", "－－", "——"}


def _iv_num(s):
    """獨立的官方欄位解析：('num', Decimal)／('blank', None)／('bad', None)。"""
    t = "" if s is None else str(s)
    t = t.replace(",", "").replace("<br>", "").strip()
    if t in _IV_BLANK:
        return ("blank", None)
    try:
        v = Decimal(t)
        return ("num", v) if v.is_finite() else ("bad", None)
    except InvalidOperation:
        return ("bad", None)


def _iv_fm(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or (isinstance(x, float) and not math.isfinite(x)):
        return None
    return Decimal(repr(x)) if isinstance(x, float) else Decimal(x)


def _iv_one(path, market, day):
    """獨立讀單一官方檔 → (狀態, (完整表字串, 表索引, 欄位, 資料列))。"""
    sp = SPEC[market]
    try:
        b = open(path, "rb").read()
        j = json.loads(gzip.decompress(b) if path.endswith(".gz") else b)
    except Exception:
        return "parse_error", None
    tabs = j.get("tables") if isinstance(j, dict) else None
    idx = None
    for i, t in enumerate(tabs or []):
        if isinstance(t, dict) and sp["title"] in str(t.get("title") or "") and isinstance(t.get("data"), list) and len(t["data"]) > 0:
            idx = i; break
    if idx is None:
        return "table_not_found", None
    t = tabs[idx]
    fl = [str(x).replace("<br>", "").strip() for x in (t.get("fields") or [])]
    if not all(v in fl for v in sp["f"].values()):
        return "header_mismatch", None
    y, mo, dd = day.split("-")
    roc_y = int(y) - 1911
    if str(j.get("date") or "") != y + mo + dd:
        return "date_mismatch", None
    # 日期規格（與主流程相同、獨立撰寫）：上市＝表名開頭「民國年(2–3 位)年 月(1–2 位)月 日(1–2 位)日」；上櫃＝表內 date 全字串「年/月/日」（前後可空白）
    if market == "twse":
        m = re.match(r"\s*([0-9]{2,3})年([0-9]{1,2})月([0-9]{1,2})日", str(t.get("title") or ""))
    else:
        m = re.fullmatch(r"\s*([0-9]{2,3})/([0-9]{1,2})/([0-9]{1,2})\s*", str(t.get("date") or ""))
    if not m or (int(m.group(1)), int(m.group(2)), int(m.group(3))) != (roc_y, int(mo), int(dd)):
        return "date_mismatch", None
    if any(not isinstance(r, list) for r in t["data"]):
        return "parse_error", None
    full = json.dumps({"top_date": j.get("date"), "title": t.get("title"), "date": t.get("date"), "fields": t.get("fields"), "data": t.get("data")},
                      ensure_ascii=False, sort_keys=True)
    return "ok", (full, idx, fl, t["data"])


def _iv_market(DATA, market, day):
    """獨立重算某市場某日的摘要狀態、採用檔、雜湊與 代號→[(列索引, 原始列)]。"""
    sp = SPEC[market]
    stem = sp["prefix"] + (day.replace("-", "") if market == "twse" else day)
    folder = os.path.join(DATA, *sp["folder"])
    pj, pg = os.path.join(folder, stem + ".json"), os.path.join(folder, stem + ".json.gz")
    ej, eg = os.path.exists(pj), os.path.exists(pg)
    rj = _iv_one(pj, market, day) if ej else ("absent", None)
    rg = _iv_one(pg, market, day) if eg else ("absent", None)
    if not ej and not eg:
        st, use = "missing_file", None
    elif ej and eg:
        if rj[0] == "ok" and rg[0] == "ok":
            st, use = ("ok", (pg, rg[1])) if (rj[1][0] == rg[1][0] and rj[1][1] == rg[1][1]) else ("file_conflict", None)
        elif rj[0] == "ok" or rg[0] == "ok":
            st, use = "file_conflict", None
        else:
            st, use = "both_failed", None
    else:
        r, p = (rj, pj) if ej else (rg, pg)
        st, use = r[0], ((p, r[1]) if r[0] == "ok" else None)
    res = {"status": st, "status_json": rj[0], "status_gz": rg[0], "rows": {}, "file": None, "sha": None, "fields": None, "table_index": None}
    if use:
        p, (full, idx, fl, data) = use
        res.update(file=os.path.relpath(p, DATA), sha=sha_file(p), fields=fl, table_index=idx)
        ic = fl.index(sp["f"]["code"])
        for i, row in enumerate(data):
            c = str(row[ic]).strip() if ic < len(row) and row[ic] is not None else ""
            if c:
                res["rows"].setdefault(c, []).append((i, row))
    return res


def _iv_status_eq(recorded, indep):
    """parse_error 只比前綴（主流程附例外名稱）。"""
    if indep == "parse_error":
        return recorded.startswith("parse_error")
    return recorded == indep


def _iv_expected(fm_dup, f2, st, ours, a2, ss, mrows):
    """獨立依 D4 優先序重算類別。mrows：市場→(欄位, [(列索引, 原始列)])。"""
    if fm_dup:
        return "F1"
    if f2:
        return "F2"
    if any(st[m] != "ok" for m in MARKETS):
        return "U2"
    if any(ss[m] != "match" or ours[m] != a2[m] for m in MARKETS):
        return "U4"
    pres = [m for m in MARKETS if ours[m]]
    if len(pres) == 2:
        return "U3"
    if not pres:
        return "U1"
    m = pres[0]
    fl, rows = mrows[m]
    f = SPEC[m]["f"]
    if len(rows) > 1:
        return "E3"
    row = rows[0][1]
    vals = {k: _iv_num(row[fl.index(f[k])] if fl.index(f[k]) < len(row) else None) for k in PRICE}
    kinds = [vals[k][0] for k in PRICE]
    if "bad" in kinds or (len(set(kinds)) > 1):
        return "E3"
    nums = [vals[k][1] for k in PRICE if vals[k][0] == "num"]
    if any(x <= 0 for x in nums):
        return "E3"
    if kinds[0] == "num":
        o, h, l, c = (vals[k][1] for k in PRICE)
        if h < max(o, c, l) or l > min(o, c):
            return "E3"
    return ("no_ohlc" if kinds[0] == "blank" else "ohlc_all"), vals


def verify_samples(DATA, out, a2_dir):
    """D10 抽樣核對：每筆樣本從原始證據獨立重算（FinMind 原值與重複、F2 原因、兩市場讀取狀態、同鍵官方列、A2 in_table、A2 雜湊、
    依優先序重算類別），與輸出紀錄逐項比對；抽中但找不到或重複的列也算失敗。"""
    samples = json.load(open(os.path.join(out, "samples.json"), encoding="utf-8"))
    want = collections.Counter((c, x[3], int(x[4])) for c, v in samples.items() for x in v["picked"])
    picked_id = {(c, x[3], int(x[4])): (x[0], x[1], x[2]) for c, v in samples.items() for x in v["picked"]}
    found = collections.defaultdict(list)
    with gzip.open(os.path.join(out, "finmind_reconciliation.csv.gz"), "rt", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            k = (r["class"], r["fm_file"], int(r["fm_row"]))
            if k in want:
                found[k].append(r)
    keys_dc = {(r["date"], r["code"]) for v in found.values() for r in v}
    keys_d = {d for d, _c in keys_dc}
    a2in = collections.defaultdict(set)
    with gzip.open(os.path.join(a2_dir, "daily_view.csv.gz"), "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if (r["date"], r["code"]) in keys_dc and r["in_table"] == "1":
                a2in[(r["date"], r["code"])].add(r["market"])
    a2sha = collections.defaultdict(set)
    with gzip.open(os.path.join(a2_dir, "quote_observation.csv.gz"), "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["date"] in keys_d:
                a2sha[(r["date"], r["market"])].add(r["source_sha256"])
    fm_dir = os.path.join(DATA, "fm", "raw")
    fm_list = sorted(os.listdir(fm_dir))
    mcache = {}
    results = []
    for k in sorted(want):
        cls, fn, ri = k
        recs = found.get(k, [])
        if len(recs) != 1 or want[k] != 1:
            results.append({"class": cls, "fm_file": fn, "fm_row": ri, "passed": False,
                            "checks": [[f"抽中列在輸出中出現 {len(recs)} 次、抽中 {want[k]} 次（須各 1）", False]]})
            continue
        r = recs[0]
        checks, ok = [], True
        def chk(cond, what):
            nonlocal ok
            checks.append([what, bool(cond)]); ok = ok and bool(cond)
        try:
            raw = load_json_file(os.path.join(fm_dir, fn))["data"][ri]
            if not isinstance(raw, dict):
                raw = {}
            code = fn.split("__")[1].split(".")[0]                       # 代號：由檔名獨立取得
            dv0 = raw.get("date")
            d = dv0 if isinstance(dv0, str) else json.dumps(dv0)          # 日期：由原始列獨立取得
            chk(r["code"] == code, f"輸出代號＝檔名代號（{code}）")
            chk(r["date"] == d, f"輸出日期＝原始列日期（{d}）")
            chk(r["fm_stock_id"] == ("" if raw.get("stock_id") is None else str(raw.get("stock_id"))), "輸出 fm_stock_id＝原始 stock_id")
            pid = picked_id.get(k)
            chk(pid is not None and pid[0] == d and pid[2] == code and pid[1] == r["market_used"], "samples.json 抽樣身分（日期、市場、代號）相符")
            for col, src in (("fm_open", "open"), ("fm_high", "max"), ("fm_low", "min"), ("fm_close", "close"), ("fm_volume", "Trading_Volume")):
                chk(json.dumps(raw.get(src)) == r[col], f"FinMind 原值 {src} 相符")
            dv = raw.get("date")
            date_ok = isinstance(dv, str) and len(dv) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", dv) is not None and valid_date(dv)
            # F1：獨立計數同代號同日（所有該代號價格檔）
            n_same = 0
            if date_ok:
                for g in fm_list:
                    if re.fullmatch(r"TaiwanStockPrice__" + re.escape(code) + r"(__[^.]+)?\.json(\.gz)?", g):
                        n_same += sum(1 for x in (load_json_file(os.path.join(fm_dir, g)).get("data") or []) if isinstance(x, dict) and x.get("date") == dv)
            fm_dup = date_ok and n_same > 1
            # F2：獨立重算原因
            f2 = set()
            if not date_ok:
                f2.add("fm_date_invalid")
            for kk, src in (("open", "open"), ("high", "max"), ("low", "min"), ("close", "close")):
                if _iv_fm(raw.get(src)) is None:
                    f2.add(f"fm_{kk}_invalid")
            if _iv_fm(raw.get("Trading_Volume")) is None:
                f2.add("fm_volume_invalid")
            sid = raw.get("stock_id")
            if sid is None:
                f2.add("fm_stock_id_missing")
            elif str(sid) != code:
                f2.add("fm_stock_id_mismatch")
            rec_f2 = {x for x in r["reasons"].split(";") if x.startswith("fm_") and x != "fm_duplicate_key" and not x.startswith("fm_nonzero")}
            chk(rec_f2 == f2, f"F2 原因獨立重算相符（重算 {sorted(f2)}）")
            # 兩市場：獨立重算狀態、出現、A2、雜湊
            st, ours, a2, ss, mrows = {}, {}, {}, {}, {}
            for m in MARKETS:
                if not date_ok:
                    st[m] = "not_queried"; ours[m] = False; ss[m] = None
                    chk(r[f"status_{m}"] == "not_queried", f"{m} 無效日期標未查詢")
                    a2[m] = False
                    continue
                if (m, d) not in mcache:
                    mcache[(m, d)] = _iv_market(DATA, m, d)
                im = mcache[(m, d)]
                st[m] = im["status"]
                chk(_iv_status_eq(r[f"status_{m}"], im["status"]), f"{m} 讀取狀態獨立重算相符（重算 {im['status']}）")
                chk(_iv_status_eq(r[f"status_json_{m}"], im["status_json"]) and _iv_status_eq(r[f"status_gz_{m}"], im["status_gz"]), f"{m} 各檔狀態相符")
                a2[m] = m in a2in.get((d, code), set())
                chk(r[f"a2_{m}"] == str(int(a2[m])), f"{m} A2 in_table 由 daily_view 重現")
                if im["status"] == "ok":
                    ours[m] = code in im["rows"]
                    chk(r[f"ours_{m}"] == str(int(ours[m])), f"{m} 本次出現由原始檔重現")
                    shas = a2sha.get((d, m), set())
                    ss[m] = "a2_missing" if not shas else ("a2_multiple" if len(shas) > 1 else ("match" if im["sha"] in shas else "mismatch"))
                    chk(r[f"sha_state_{m}"] == ss[m] and r[f"sha_used_{m}"] == im["sha"], f"{m} 雜湊狀態由 quote_observation 重現（{ss[m]}）")
                    mrows[m] = (im["fields"], im["rows"].get(code, []))
                else:
                    ours[m] = False; ss[m] = None
                    chk(r[f"ours_{m}"] == "unknown", f"{m} 讀取失敗時出現標未知")
            exp = _iv_expected(fm_dup, f2, st, ours, a2, ss, mrows)
            sub = None
            if isinstance(exp, tuple):
                sub, vals = exp
                fp = {kk: _iv_fm(raw.get(src)) for kk, src in (("open", "open"), ("high", "max"), ("low", "min"), ("close", "close"))}
                if sub == "no_ohlc":
                    exp = "V2" if all(fp[x] == 0 for x in PRICE) else "E2"
                else:
                    exp = "V1" if all(fp[x] == vals[x][1] for x in PRICE) else "E1"
            chk(exp == cls, f"依優先序獨立重算類別＝{exp}")
            exp_market = ([m for m in MARKETS if ours.get(m)][0] if exp in ("E3", "V1", "V2", "E1", "E2") else "")
            chk(r["market_used"] == exp_market and (pid is not None and pid[1] == exp_market), f"使用市場獨立重算＝{exp_market or '（無）'}，與輸出及抽樣身分相符")
            # 官方同鍵列：完整集合與定位
            if cls in ("E3", "V1", "V2", "E1", "E2"):
                m = r["market_used"]
                rec = json.loads(r["official_rows"])
                im = mcache.get((m, d)) if m in MARKETS else None
                exp_rows = dict(mrows.get(m, (None, []))[1]) if m in mrows else {}
                chk(bool(exp_rows) and sorted(o["row_index"] for o in rec) == sorted(exp_rows), f"官方同鍵列完整（重算列索引 {sorted(exp_rows)}）")
                fl = im["fields"] if im else []
                for o in rec:
                    row = exp_rows.get(o.get("row_index"))
                    same = (im is not None and row is not None and o.get("market") == m and o.get("file") == im["file"]
                            and o.get("table_index") == im["table_index"])
                    if same:
                        for kk in ("open", "high", "low", "close", "volume"):
                            ix = fl.index(SPEC[m]["f"][kk])
                            orig = row[ix] if ix < len(row) else None
                            same = same and (o.get("raw") or {}).get(kk) == (None if orig is None else str(orig))
                    chk(same, f"官方證據內容（市場、檔、表索引、列索引、原始欄位）相符（列 {o.get('row_index')}）")
        except Exception as e:
            checks.append([f"核對例外 {type(e).__name__}: {e}", False]); ok = False
        results.append({"class": cls, "fm_file": fn, "fm_row": ri, "date": r.get("date"), "code": r.get("code"), "passed": ok, "checks": checks})
    n_pick = sum(want.values())
    return {"picked": n_pick, "checked": len(results), "passed": sum(1 for x in results if x["passed"]),
            "failed": sum(1 for x in results if not x["passed"]) + max(0, n_pick - len(results)), "items": results}


# ---------------- 建置 ----------------
FM_COLS = ["fm_file", "fm_row", "code", "fm_stock_id", "date", "fm_open", "fm_high", "fm_low", "fm_close", "fm_volume", "class", "reasons", "market_used",
           "status_twse", "status_json_twse", "status_gz_twse", "ours_twse", "a2_twse", "sha_used_twse", "a2_sha_twse", "sha_state_twse",
           "status_tpex", "status_json_tpex", "status_gz_tpex", "ours_tpex", "a2_tpex", "sha_used_tpex", "a2_sha_tpex", "sha_state_tpex",
           "a2_build", "official_rows", "diff", "float_repr_only", "volume_match", "volume_diff"]
PANEL_COLS = (["date", "market", "code", "name", "table_index", "row_index", "source_file", "source_sha256", "table_title"]
              + [f"{k}_{x}" for k in ("open", "high", "low", "close", "volume", "trades", "money") for x in ("raw", "state", "num")]
              + ["ohlc_state", "price_issues", "price_fields_ok"])
STATUS_COLS = ["date", "market", "status", "status_json", "status_gz", "used_file", "sha_json", "sha_gz", "a2_sha", "sha_state"]


def _s(x):
    return "" if x is None else str(x)


def build(DATA, out_root, a2_build=None, now=None):
    a2_build = a2_build or a2_latest(DATA)
    a2_dir = os.path.join(DATA, "derived", "security_master", a2_build)
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(out_root, f"{stamp}_{os.urandom(2).hex()}")
    os.makedirs(out_root, exist_ok=True)
    with locks.held(locks.dir_lock(out_root), wait_seconds=0):
        os.makedirs(out, exist_ok=False)
        tmp = tempfile.mkdtemp(prefix="pc_", dir=out_root)
        try:
            summary = _build(DATA, out, tmp, a2_build, a2_dir)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return out, summary


def _build(DATA, out, tmp, a2_build, a2_dir):
    inputs = []   # (相對路徑, sha256)
    # --- A2：每日每市場的來源 SHA 集合 ---
    a2_sha = collections.defaultdict(set)
    qo = os.path.join(a2_dir, "quote_observation.csv.gz")
    with gzip.open(qo, "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            a2_sha[(r["date"], r["market"])].add(r["source_sha256"])
    # --- A2：in_table=1 依年份分桶 ---
    a2_bucket = {}
    dv = os.path.join(a2_dir, "daily_view.csv.gz")
    a2_dup = 0
    with gzip.open(dv, "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["in_table"] == "1":
                y = r["date"][:4]
                if y not in a2_bucket:
                    a2_bucket[y] = open(os.path.join(tmp, f"a2_{y}.tsv"), "w", encoding="utf-8")
                a2_bucket[y].write(f"{r['date']}\t{r['market']}\t{r['code']}\n")
    for fh in a2_bucket.values():
        fh.close()
    a2_manifest_sha = sha_file(os.path.join(a2_dir, "MANIFEST.json"))
    # --- FinMind：依年份分桶，並重現 v3 篩選 ---
    fm_dir = os.path.join(DATA, "fm", "raw")
    fm_files = sorted(f for f in os.listdir(fm_dir) if re.fullmatch(r"TaiwanStockPrice__[^_].*\.json(\.gz)?", f) and not f.startswith("TaiwanStockPriceAdj"))
    fm_bucket, fm_total, v3_ours = {}, 0, collections.Counter()
    fm_badfile = []
    v3_rowmap = []   # (類別, 檔名, 日期, 值元組, 列索引)
    for fn in fm_files:
        p = os.path.join(fm_dir, fn)
        inputs.append((os.path.relpath(p, DATA), sha_file(p)))
        code = fn.split("__")[1].split(".")[0]
        try:
            j = load_json_file(p)
            rows = j.get("data") if isinstance(j, dict) else None
            if not isinstance(rows, list):
                raise ValueError("no data list")
        except Exception as e:
            fm_badfile.append((fn, f"{type(e).__name__}: {e}")); continue
        for ri, r in enumerate(rows):
            fm_total += 1
            if not isinstance(r, dict):
                r = {}
            d = r.get("date")
            y = d[:4] if valid_date(d) else "bad"
            vals = {k: r.get(FM_COL[k]) for k in FM_COL}
            rec = {"f": fn, "i": ri, "code": code, "sid": r.get("stock_id"), "date": d if isinstance(d, str) else json.dumps(d), "v": vals}
            if y not in fm_bucket:
                fm_bucket[y] = open(os.path.join(tmp, f"fm_{y}.jsonl"), "w", encoding="utf-8")
            fm_bucket[y].write(json.dumps(rec, ensure_ascii=False) + "\n")
            for cat, vt in v3_items(fn, r):
                v3_rowmap.append((cat, fn, d, vt, ri))
                v3_ours[(cat, fn, d, vt)] += 1
    for fh in fm_bucket.values():
        fh.close()
    # --- 官方檔清單 ---
    listing = {m: set(os.listdir(os.path.join(DATA, *SPEC[m]["folder"]))) for m in MARKETS}
    off_days = {m: set() for m in MARKETS}
    for m in MARKETS:
        pre = SPEC[m]["prefix"]
        for f in listing[m]:
            mm = re.fullmatch(re.escape(pre) + (r"(\d{4})(\d{2})(\d{2})" if m == "twse" else r"(\d{4})-(\d{2})-(\d{2})") + r"\.json(\.gz)?", f)
            if mm:
                off_days[m].add(f"{mm.group(1)}-{mm.group(2)}-{mm.group(3)}")
    years = sorted(set(fm_bucket) | {y for y in a2_bucket} | {d[:4] for m in MARKETS for d in off_days[m]})
    # --- 輸出 ---
    w_fm = gz_writer(os.path.join(out, "finmind_reconciliation.csv.gz")); c_fm = csv.writer(w_fm); c_fm.writerow(FM_COLS)
    w_pn = gz_writer(os.path.join(out, "official_price_panel.csv.gz")); c_pn = csv.writer(w_pn); c_pn.writerow(PANEL_COLS)
    w_st = gz_writer(os.path.join(out, "official_read_status.csv.gz")); c_st = csv.writer(w_st); c_st.writerow(STATUS_COLS)
    w_oo = gz_writer(os.path.join(out, "official_only.csv.gz")); c_oo = csv.writer(w_oo); c_oo.writerow(["date", "market", "code", "ohlc_state", "price_fields_ok", "source_file", "row_index"])
    cls_rows, cls_codes, cls_dates = collections.Counter(), collections.defaultdict(set), collections.defaultdict(set)
    status_count = collections.Counter()
    vol_match = collections.Counter()
    panel_count = collections.Counter()
    official_only_n = 0
    missing_code = []
    fm_out_n = 0
    row_class = {}   # (檔名, 列索引) → 類別；只存 v3 重現項目涉及的列（供 v3 對照）
    v3_rowkeys = {(fn, ri) for _c, fn, _d, _v, ri in v3_rowmap}
    # 處理順序：有效年份遞增，無效日期桶（bad）最後
    years = [y for y in years if y != "bad"] + (["bad"] if "bad" in years else [])
    for y in years:
        # FinMind 年桶
        recs = []
        if y in fm_bucket:
            with open(os.path.join(tmp, f"fm_{y}.jsonl"), encoding="utf-8") as f:
                recs = [json.loads(l) for l in f]
        a2set = set()
        if y in a2_bucket:
            with open(os.path.join(tmp, f"a2_{y}.tsv"), encoding="utf-8") as f:
                for l in f:
                    d, m, c = l.rstrip("\n").split("\t"); a2set.add((d, m, c))
        if y == "bad":
            days = []
        else:
            days = sorted({r["date"] for r in recs} | {d for m in MARKETS for d in off_days[m] if d[:4] == y} | {d for (d, m, c) in a2set})
        # 官方讀取
        day_info = {}
        for d in days:
            for m in MARKETS:
                ri = read_market_day(DATA, m, d, listing[m])
                shas = a2_sha.get((d, m), set())
                if ri["status"] == "ok":
                    ss = "a2_missing" if not shas else ("a2_multiple" if len(shas) > 1 else ("match" if ri["sha_used"] in shas else "mismatch"))
                else:
                    ss = None
                ri["sha_state"] = ss; ri["a2_sha"] = ";".join(sorted(shas))
                rows_by_code = collections.defaultdict(list)
                if ri["status"] == "ok":
                    for r in ri["content"]["rows"]:
                        code = (r.get("code") or "").strip()
                        if code:
                            rows_by_code[code].append(r)
                        else:
                            cells, ost, issues, extra = official_row(r)
                            allc = dict(cells) | extra
                            c_pn.writerow([d, m, "", _s(r.get("name")).strip(), ri["content"]["table_index"], r["_ri"], ri["used"], ri["sha_used"],
                                           ri["content"]["title"]]
                                          + [v for k in ("open", "high", "low", "close", "volume", "trades", "money")
                                             for v in (_s(r.get(k)), allc[k][0], _s(allc[k][1]))]
                                          + [ost, ";".join(issues + ["missing_code"]), 0])
                            missing_code.append([d, m, ri["used"], r["_ri"]])
                    for code in sorted(rows_by_code):
                        dup = len(rows_by_code[code]) > 1
                        for r in rows_by_code[code]:
                            cells, ost, issues, extra = official_row(r)
                            if dup:
                                issues = issues + ["official_duplicate"]
                            r["_p"] = {"ohlc_state": ost, "issues": issues, "prices": {k: cells[k][1] for k in PRICE},
                                       "ok": ost == "ohlc_all" and not issues, "extra": extra}
                            allc = dict(cells) | extra
                            c_pn.writerow([d, m, code, _s(r.get("name")).strip(), ri["content"]["table_index"], r["_ri"], ri["used"], ri["sha_used"],
                                           ri["content"]["title"]]
                                          + [v for k in ("open", "high", "low", "close", "volume", "trades", "money")
                                             for v in (_s(r.get(k)), allc[k][0], _s(allc[k][1]))]
                                          + [ost, ";".join(issues), int(r["_p"]["ok"])])
                            panel_count[(m, ost, r["_p"]["ok"])] += 1
                ri["rows_by_code"] = rows_by_code
                day_info[(d, m)] = ri
                status_count[(m, ri["status"])] += 1
                c_st.writerow([d, m, ri["status"], ri["status_json"], ri["status_gz"], _s(ri["used"]), _s(ri["sha_json"]), _s(ri["sha_gz"]), ri["a2_sha"], _s(ss)])
                for fn_ext, k in ((".json", "sha_json"), (".json.gz", "sha_gz")):
                    if ri[k]:
                        stem = SPEC[m]["prefix"] + (d.replace("-", "") if m == "twse" else d)
                        inputs.append((os.path.join(*SPEC[m]["folder"], stem + fn_ext), ri[k]))
        # FinMind 主鍵重複（同年同日）
        keycount = collections.Counter((r["code"], r["date"]) for r in recs)
        fm_codes_by_day = collections.defaultdict(set)
        results = []   # (排序鍵, 輸出列, 類別, 代號, 日期, 檔名, 列索引)
        for r in recs:
            d, code = r["date"], r["code"]
            fm_codes_by_day[d].add(code)
            f2 = []
            if y == "bad":
                f2.append("fm_date_invalid")
            prices = {}
            for k in PRICE:
                v = fm_num(r["v"][k])
                if v is None:
                    f2.append(f"fm_{k}_invalid")
                prices[k] = v
            vol = fm_num(r["v"]["volume"])
            if vol is None:
                f2.append("fm_volume_invalid")
            if r.get("sid") is None:
                f2.append("fm_stock_id_missing")   # 設計擴充：無 stock_id 無法確認列屬於檔名代號
            elif str(r["sid"]) != code:
                f2.append("fm_stock_id_mismatch")   # 設計擴充：列內代號與檔名不符
            fm = {"dup": keycount[(code, d)] > 1, "f2_reasons": f2, "prices": prices}
            st, ours, a2, ss, offr, info = {}, {}, {}, {}, {}, {}
            for m in MARKETS:
                ri = day_info.get((d, m)) if y != "bad" else None
                st[m] = ri["status"] if ri else ("not_queried" if y == "bad" else "missing_file")
                ours[m] = (code in ri["rows_by_code"]) if (ri and ri["status"] == "ok") else False
                a2[m] = (d, m, code) in a2set
                ss[m] = ri["sha_state"] if ri else None
                offr[m] = [x["_p"] | {"_ri": x["_ri"], "raw": {k: x.get(k) for k in ("open", "high", "low", "close", "volume")}} for x in ri["rows_by_code"].get(code, [])] if ri and ri["status"] == "ok" else []
                info[m] = ri
            cls, reasons, mused = classify(fm, st, ours, a2, ss, offr)
            diff, fro, vm, vd = "", "", "", ""
            if mused:
                o = offr[mused][0]
                if cls == "E1":
                    diff = json.dumps({k: str(prices[k] - o["prices"][k]) for k in PRICE if prices[k] != o["prices"][k]})
                    fro = int(float_repr_only(prices, o["prices"]))
                ov = o["extra"]["volume"]
                if len(offr[mused]) > 1:
                    vm = "incomparable_official_duplicate"
                elif vol is not None and ov[0] == "num":
                    vm = "equal" if vol == ov[1] else "unequal"; vd = "" if vm == "equal" else str(vol - ov[1])
                else:
                    vm = "incomparable"
                vol_match[(mused, vm)] += 1
            orows = []
            for m in MARKETS:
                for x in offr[m]:
                    orows.append({"market": m, "file": info[m]["used"], "table_index": info[m]["content"]["table_index"], "row_index": x["_ri"], "raw": x["raw"]})
            def row_m(m):
                ri = info[m]
                na = "not_queried" if y == "bad" else "absent"
                return [st[m], ri["status_json"] if ri else na, ri["status_gz"] if ri else na,
                        ("unknown" if st[m] != "ok" else int(ours[m])), int(a2[m]), _s(ri["sha_used"] if ri else None), (ri["a2_sha"] if ri else ""), _s(ss[m])]
            outrow = ([r["f"], r["i"], code, _s(r.get("sid")), d] + [json.dumps(r["v"][k]) for k in ("open", "high", "low", "close", "volume")]
                      + [cls, ";".join(reasons), _s(mused)] + row_m("twse") + row_m("tpex")
                      + [a2_build, json.dumps(orows, ensure_ascii=False), diff, fro, vm, vd])
            results.append(((d, _s(mused), code, r["f"], r["i"]), outrow, cls, code, d, r["f"], r["i"]))
        results.sort(key=lambda x: x[0])   # 輸出順序＝(日期, 使用市場, 代號, 檔名, 列索引)；抽樣依此順序
        for _k, outrow, cls, code, d, fn, ri_ in results:
            c_fm.writerow(outrow)
            fm_out_n += 1
            cls_rows[cls] += 1; cls_codes[cls].add(code); cls_dates[cls].add(d)
            if (fn, ri_) in v3_rowkeys:
                row_class[(fn, ri_)] = cls
        del results
        # 官方獨有
        for d in days:
            for m in MARKETS:
                ri = day_info[(d, m)]
                if ri["status"] != "ok":
                    continue
                for code in sorted(ri["rows_by_code"]):
                    if code not in fm_codes_by_day.get(d, ()):
                        for x in ri["rows_by_code"][code]:
                            c_oo.writerow([d, m, code, x["_p"]["ohlc_state"], int(x["_p"]["ok"]), ri["used"], x["_ri"]])
                            official_only_n += 1
        del recs, day_info
    for w in (w_fm, w_pn, w_st, w_oo):
        gz_close(w)
    # --- v3 對照（多重集合） ---
    v3 = json.load(open(os.path.join(DATA, "qc", "v3_detail.json"), encoding="utf-8"))
    v3c = collections.Counter()
    v3_dupkeys = collections.Counter()
    for k, v in v3.items():
        if not k.startswith("C_股價_") or not isinstance(v, dict):
            continue
        base = k[len("C_股價_"):]
        cat = "OHLC不一致" if base.startswith("OHLC不一致") else base
        if cat not in V3_CATS:
            continue
        for it in v.get("items", []):
            key = (cat, it[0], it[1], tuple(float(x) for x in it[2:]))
            v3c[key] += 1
    for key, n in v3c.items():
        if n > 1:
            v3_dupkeys[key] = n
    both = {k: min(v3c[k], v3_ours[k]) for k in set(v3c) | set(v3_ours) if min(v3c[k], v3_ours[k]) > 0}
    v3_more = {k: v3c[k] - v3_ours.get(k, 0) for k in v3c if v3c[k] > v3_ours.get(k, 0)}
    ours_more = {k: v3_ours[k] - v3c.get(k, 0) for k in v3_ours if v3_ours[k] > v3c.get(k, 0)}
    w_v3 = gz_writer(os.path.join(out, "v3_mapping.csv.gz")); c_v3 = csv.writer(w_v3)
    c_v3.writerow(["v3_category", "fm_file", "date", "values", "fm_row", "class", "in_v3_detail"])
    mapping = collections.Counter()
    used = collections.Counter()
    for cat, fn, d, vt, ri in sorted(v3_rowmap, key=lambda x: (x[0], x[1], str(x[2]), x[4])):
        key = (cat, fn, d, vt)
        used[key] += 1
        in_v3 = int(used[key] <= v3c.get(key, 0))
        cls = row_class.get((fn, ri), "")
        c_v3.writerow([cat, fn, d, json.dumps(vt), ri, cls, in_v3])
        mapping[(cat, cls, in_v3)] += 1
    gz_close(w_v3)
    w_vd = gz_writer(os.path.join(out, "v3_diff.csv.gz")); c_vd = csv.writer(w_vd)
    c_vd.writerow(["side", "v3_category", "fm_file", "date", "values", "count"])
    for side, dct in (("v3_more", v3_more), ("ours_more", ours_more)):
        for k, n in sorted(dct.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][2]), x[0][3])):
            c_vd.writerow([side, k[0], k[1], k[2], json.dumps(list(k[3])), n])
    gz_close(w_vd)
    v3_rec = {"pairs_matched": sum(both.values()), "v3_items": sum(v3c.values()), "ours_items": sum(v3_ours.values()),
              "v3_more": sum(v3_more.values()), "ours_more": sum(ours_more.values()),
              "v3_more_examples": [list(k[:3]) + [list(k[3]), n] for k, n in sorted(v3_more.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][2])))[:200]],
              "ours_more_examples": [list(k[:3]) + [list(k[3]), n] for k, n in sorted(ours_more.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][2])))[:200]],
              "diff_file": "v3_diff.csv.gz（完整逐鍵差異；examples 只是前 200 個）",
              "exact_multiset_match": not v3_more and not ours_more,
              "v3_duplicate_keys": [list(k[:3]) + [list(k[3]), n] for k, n in sorted(v3_dupkeys.items(), key=lambda x: (x[0][0], x[0][1], str(x[0][2])))],
              "by_category": {cat: {"v3": sum(n for k, n in v3c.items() if k[0] == cat), "ours": sum(n for k, n in v3_ours.items() if k[0] == cat)} for cat in V3_CATS},
              "mapping": [{"v3_category": a, "class": b, "in_v3_detail": c, "rows": n} for (a, b, c), n in sorted(mapping.items())],
              "note": "v3 的 OHLC 不一致相位（ISIN 推測掛牌前／後／身分未知）不重現，合併為單一類比較"}
    json.dump(v3_rec, open(os.path.join(out, "v3_reconcile.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    # --- 抽樣（D10）：類別內依輸出順序編號，以固定種子抽 min(10, n) 個序號，再讀輸出檔取出 ---
    picks = {}
    for cls in CLASSES:
        n = cls_rows[cls]
        rnd = random.Random(int(hashlib.sha256(cls.encode()).hexdigest()[:16], 16))
        picks[cls] = set(rnd.sample(range(n), min(10, n))) if n else set()
    seen = collections.Counter(); picked = collections.defaultdict(list)
    with gzip.open(os.path.join(out, "finmind_reconciliation.csv.gz"), "rt", encoding="utf-8", newline="") as f:
        rd = csv.reader(f); hdr = next(rd); ix = {h: i for i, h in enumerate(hdr)}
        for row in rd:
            c = row[ix["class"]]
            if seen[c] in picks[c]:
                picked[c].append([row[ix["date"]], row[ix["market_used"]], row[ix["code"]], row[ix["fm_file"]], int(row[ix["fm_row"]])])
            seen[c] += 1
    samples = {cls: {"class_rows": cls_rows[cls], "picked": picked[cls], "note": "" if cls_rows[cls] else "空類",
                     "order": "類別內依輸出檔順序（年份遞增、無效日期最後；年內依 日期、使用市場、代號、檔名、列索引）"} for cls in CLASSES}
    json.dump(samples, open(os.path.join(out, "samples.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    verif = verify_samples(DATA, out, a2_dir)
    json.dump(verif, open(os.path.join(out, "samples_verification.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    # --- 摘要 ---
    summary = {
        "a2_build": a2_build, "a2_manifest_sha256": a2_manifest_sha,
        "fm_files": len(fm_files), "fm_bad_files": fm_badfile, "fm_rows_input": fm_total, "fm_rows_classified": fm_out_n,
        "classes": {c: {"rows": cls_rows[c], "codes": len(cls_codes[c]), "dates": len(cls_dates[c])} for c in CLASSES},
        "read_status": {f"{m}:{s}": n for (m, s), n in sorted(status_count.items())},
        "panel": {f"{m}:{s}:{'ok' if ok else 'not_ok'}": n for (m, s, ok), n in sorted(panel_count.items(), key=str)},
        "volume_match": {f"{m}:{v}": n for (m, v), n in sorted(vol_match.items())},
        "official_only_rows": official_only_n,
        "v3": {k: v3_rec[k] for k in ("pairs_matched", "v3_items", "ours_items", "v3_more", "ours_more", "exact_multiset_match")},
        "official_rows_without_code": missing_code,
        "samples_verification": {"picked": verif["picked"], "checked": verif["checked"], "passed": verif["passed"], "failed": verif["failed"]},
    }
    blockers = []
    if fm_badfile:
        blockers.append(f"FinMind 檔讀取失敗 {len(fm_badfile)} 個：輸入不完整，列數守恆只涵蓋已讀到的列；official_only 可能多報")
    if fm_out_n != fm_total:
        blockers.append(f"分類列數 {fm_out_n} ≠ 輸入列數 {fm_total}")
    if verif["failed"] or verif["checked"] != verif["picked"]:
        blockers.append(f"抽樣核對失敗 {verif['failed']} 筆（抽中 {verif['picked']}、核對 {verif['checked']}）")
    notes = []
    if not v3_rec["exact_multiset_match"]:
        notes.append(f"v3 與本次重現的多重集合不完全相同（v3 多 {v3_rec['v3_more']}、本次多 {v3_rec['ours_more']}），完整差異見 v3_diff.csv.gz，須於結果文件逐類說明")
    summary["acceptance"] = {"build_complete": not blockers, "blockers": blockers, "needs_explanation": notes}
    if blockers:
        open(os.path.join(out, "INCOMPLETE"), "w", encoding="utf-8").write("\n".join(blockers) + "\n")
    json.dump(summary, open(os.path.join(out, "summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    # --- MANIFEST ---
    here = os.path.dirname(os.path.abspath(__file__))
    deps = {f: sha_file(os.path.join(here, f)) for f in ("price_check.py", "locks.py")}
    try:
        git = subprocess.run(["git", "-C", here, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", here, "status", "--porcelain", "--", "price_check.py"], capture_output=True, text=True).stdout.strip()
    except Exception:
        git, dirty = "", "unknown"
    man = {"build_time_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "build_dir": os.path.basename(out),
           "design": "docs/research/F6_A3A4_PRICE_DESIGN_20261118.md v5", "a2_build": a2_build, "a2_manifest_sha256": a2_manifest_sha,
           "file_selection_rule": "同日同市場 .json 與 .json.gz 皆解析；皆 ok 且表格相同採 .gz；一 ok 一失敗或內容不同為 file_conflict；皆失敗為 both_failed",
           "inputs": sorted(set(inputs)),
           "direct_inputs": {"qc/v3_detail.json": sha_file(os.path.join(DATA, "qc", "v3_detail.json")),
                             "a2/quote_observation.csv.gz": sha_file(os.path.join(a2_dir, "quote_observation.csv.gz")),
                             "a2/daily_view.csv.gz": sha_file(os.path.join(a2_dir, "daily_view.csv.gz"))},
           "code": deps, "git_commit": git, "price_check_uncommitted": bool(dirty),
           "outputs": {f: sha_file(os.path.join(out, f)) for f in sorted(os.listdir(out))}}
    json.dump(man, open(os.path.join(out, "MANIFEST.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, sort_keys=True)
    return summary


def main():
    import paths
    ap = argparse.ArgumentParser()
    ap.add_argument("--a2", default=None)
    a = ap.parse_args()
    out, summ = build(paths.DATA, os.path.join(paths.DATA, "derived", "price_check"), a.a2)
    print("建置完成：", out)
    print(json.dumps(summ["classes"], ensure_ascii=False))


if __name__ == "__main__":
    main()
