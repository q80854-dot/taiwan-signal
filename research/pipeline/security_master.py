"""A2 歷史證券母檔建置（2026-11-17；設計：docs/research/A2_SECURITY_MASTER_DESIGN_20261117.md 第 6 版，Codex 判定可進入實作）。
用法：python security_master.py            建置到 <TS_DATA>/derived/security_master/<build_id>/
只讀原始資料，不修改原始資料；不構成訊號、訓練資料、模型訓練或回測的許可。
三層：quote_observation（行情收錄）、observation_segment（觀測區段，非證券身分）、event（終止、停牌、轉板候選、身分待查）；
加上停牌涵蓋矩陣、類別證據（按日期）、每日檢視 daily_view、排除清單 exclusions。"""
import os, sys, re, json, gzip, csv, hashlib, datetime, collections, subprocess
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import isin_classify   # F25：共用 ISIN 資料列格式判定（含境外註冊）

SESSION_OPEN = (9, 0)      # 暫定一般交易時段（session_unverified；設計 3.3）
SESSION_CLOSE = (13, 30)
LONG_ABSENCE_ALERT = 20    # 只觸發告警，不切分（設計 3.2）
OBS_START = "2008-01-02"

# ---------------------------------------------------------------- 解析工具
def parse_date(s):
    """民國或西元日期 → 'YYYY-MM-DD'；無法解析回 None。接受 yyy/mm/dd、yy-mm-dd、yyy年mm月dd日、YYYY-MM-DD、YYYYMMDD。"""
    if s is None:
        return None
    s = str(s).strip()
    if s in ("", "-", "--", "—"):
        return None
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s) or re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    m7 = re.fullmatch(r"(\d{3})(\d{2})(\d{2})", s)          # 民國 yyymmdd（櫃買 2011 年停牌檔，例 1000929）
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    elif m7:
        y, mo, d = int(m7.group(1)) + 1911, int(m7.group(2)), int(m7.group(3))
    else:
        m = re.fullmatch(r"(\d{2,3})[/\-年](\d{1,2})[/\-月](\d{1,2})日?", s)
        if not m:
            return None
        y, mo, d = int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3))
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return None


def parse_time(s):
    """'8:00'、'13:30'、'09:00:00' → (h, m)；空或 '-' → None。"""
    if s is None:
        return None
    s = str(s).strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", s) or re.fullmatch(r"(\d{1,2})(\d{2})\d{2}", s)   # 也接受 HMMSS／HHMMSS（例 80000、173000）
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return (h, mi) if 0 <= h <= 23 and 0 <= mi <= 59 else None


def num_state(x):
    """成交股數三態：positive／zero／missing（設計 3.1）。"""
    if x is None:
        return "missing"
    s = str(x).replace(",", "").strip()
    if s in ("", "-", "--", "---", "N/A"):
        return "missing"
    try:
        v = float(s)
    except ValueError:
        return "missing"
    return "positive" if v > 0 else ("zero" if v == 0 else "missing")


# ---------------------------------------------------------------- 純邏輯（單元測試對象）
def day_relation(ev, d):
    """設計 3.3 a～f：單一官方停牌事件對日子 d 的關係。ev 需含 start_date、start_time、resume_recorded、resume_date、resume_time、date_unparsable。
    回傳 none／end_unknown／on_date／on_date_session_dependent／excluded_unparsable（日期解析失敗的事件退出逐日計算）。"""
    if ev.get("date_unparsable"):
        return "excluded_unparsable"
    S = ev["start_date"]
    if not ev["resume_recorded"]:
        return "end_unknown" if d >= S else "none"
    R = ev["resume_date"]
    if d < S or d > R:
        return "none"
    if S < d < R:
        return "on_date"
    if d == S == R:
        return "on_date"
    if d == S and S < R:
        t = ev.get("start_time")
        return "on_date_session_dependent" if (t is not None and t >= SESSION_CLOSE) else "on_date"
    if S < d == R:
        t = ev.get("resume_time")
        return "on_date_session_dependent" if (t is not None and t <= SESSION_OPEN) else "on_date"
    return "on_date"   # 不應到達；保守


def halt_status_for_day(relations, coverage_available, unparsable_in_range=False):
    """設計 3.3 日狀態優先順序（五種）。relations：該日所有官方事件關係。時段未核對 → 不產生 halted_full_day_confirmed。"""
    rs = set(relations)
    if rs & {"on_date", "on_date_session_dependent"}:
        st = "halt_event_on_date"
    elif "end_unknown" in rs:
        st = "halt_end_unknown"
    elif coverage_available:
        st = "no_official_record_in_verified_scope"
    else:
        st = "coverage_unknown"
    if unparsable_in_range and st == "no_official_record_in_verified_scope":
        st = "coverage_unknown"
    return st


def link_event(market, code, segments_by_mc, event_date):
    """設計 3.2 事件連結：每個 market+code 最多一個觀測區段。market=None（VENDOR）時依可唯一判定的市場連結。
    回傳 (segment_id 或 None, 標記)。"""
    if market is not None:
        seg = segments_by_mc.get((market, code))
        if seg is None:
            return None, "no_segment"
        if event_date is None:
            return seg["segment_id"], "date_unparsable"
        if event_date < seg["first_seen"]:
            return seg["segment_id"], "before_first_seen"
        if event_date > seg["last_seen"]:
            return seg["segment_id"], "after_last_seen"
        return seg["segment_id"], "in_segment"
    cands = [m for m in ("twse", "tpex") if (m, code) in segments_by_mc]
    if len(cands) != 1:
        return None, "link_conflict"
    sid, pos = link_event(cands[0], code, segments_by_mc, event_date)
    return sid, pos + "|market_inferred"


def coverage_init(file_exists, rows):
    """設計 3.4 初始化：none／zero_rows_unverified／partial_or_unverified（available 只能經全年全市場驗證升級）。"""
    if not file_exists:
        return "none"
    return "zero_rows_unverified" if rows == 0 else "partial_or_unverified"


def transfer_gap(cal, a_last, b_first):
    """設計 7 TRANSFER_UNCONFIRMED：A 市場 last_seen 的次一交易日至 B 市場 first_seen 前一交易日；無中間交易日回 None（不產生倒置區間）。"""
    mid = [d for d in cal if a_last < d < b_first]
    return (mid[0], mid[-1]) if mid else None


def pair_halt_rows(rows):
    """官方停牌列配對（第 2 次實作，Codex 實作審查第 1 輪）。rows 依來源順序（年度檔遞增、檔內列序），欄位：
    code、name、category、s_date_raw、s_time_raw、r_date_raw、r_time_raw、src、row_no。
    - 完全相同的列（代號、類別與四個原始欄位都相同）先去重，計數另記。
    - 同列有起有復 → 一筆事件（pairing=same_row）。
    - 只有停牌列 → 開啟一筆未結事件。
    - 只有復牌列 → 該代號未結事件中，起日 ≤ 復牌日者**恰好一筆**才配對（paired_rows）；
      零筆 → 起點無法解析（resume_row_without_start）；兩筆以上 → 歧義，不配對，復牌列標 resume_row_ambiguous（起點未定），未結事件維持未記載復牌。"""
    events = []; open_by_code = collections.defaultdict(list); seen = set(); dup = 0
    def mk(r, sd, st, rd, rt, rec):
        s = parse_date(sd); rr = parse_date(rd) if rec else None
        return {"code": r["code"], "name": r["name"], "category_raw": r.get("category", ""), "start_date": s, "start_time": parse_time(st),
                "resume_recorded": rec, "resume_date": rr, "resume_time": parse_time(rt) if rec else None,
                "date_unparsable": (s is None) or (rec and rr is None), "raw": [sd, st, rd, rt], "src": f"{r['src']}#{r.get('row_no')}"}
    blank = lambda x: str(x).strip() in ("", "-", "--")
    for r in rows:
        k = (r["code"], r.get("category", ""), str(r["s_date_raw"]), str(r["s_time_raw"]), str(r["r_date_raw"]), str(r["r_time_raw"]))
        if k in seen:
            dup += 1; continue
        seen.add(k)
        has_s, has_r = not blank(r["s_date_raw"]), not blank(r["r_date_raw"])
        if has_s and has_r:
            ev = mk(r, r["s_date_raw"], r["s_time_raw"], r["r_date_raw"], r["r_time_raw"], True); ev["pairing"] = "same_row"; events.append(ev)
        elif has_s:
            ev = mk(r, r["s_date_raw"], r["s_time_raw"], None, None, False); ev["pairing"] = "start_row"
            events.append(ev); open_by_code[r["code"]].append(ev)
        elif has_r:
            rd = parse_date(r["r_date_raw"])
            # 類別相容（Codex 實作審查第 2 輪）：只有「有價證券類別」原文完全相同（含兩者皆空白）才可配對；
            # 不同類別、或空白對已知類別，一律不配對（保留不確定性，不繼承一端類別）。
            cat = str(r.get("category", "")).strip()
            cands = [ev for ev in open_by_code.get(r["code"], [])
                     if ev["start_date"] and rd and ev["start_date"] <= rd and str(ev.get("category_raw", "")).strip() == cat]
            if len(cands) == 1:
                ev = cands[0]; open_by_code[r["code"]].remove(ev)
                ev["resume_recorded"] = True; ev["resume_date"] = rd; ev["resume_time"] = parse_time(r["r_time_raw"])
                ev["raw"] = ev["raw"][:2] + [r["r_date_raw"], r["r_time_raw"]]
                ev["date_unparsable"] = ev["start_date"] is None or rd is None
                ev["pairing"] = "paired_rows"; ev["src"] += f"+{r['src']}#{r.get('row_no')}"
            else:
                ev = mk(r, None, None, r["r_date_raw"], r["r_time_raw"], True)
                ev["pairing"] = "resume_row_without_start" if not cands else "resume_row_ambiguous"
                events.append(ev)
    pair_halt_rows.last_duplicates = dup
    return events


def event_market_of(source_inst, category_raw):
    """停牌事件的市場（Codex 實作審查第 1 輪 #6）：區分來源機構與事件市場。
    證交所來源 → twse；櫃買來源：類別含「興櫃」→ emerging；類別有其他內容 → tpex；類別空白（2008–2019）→ tpex_board_unknown。"""
    if source_inst == "twse":
        return "twse"
    c = str(category_raw or "").strip()
    if "興櫃" in c:
        return "emerging"
    return "tpex" if c else "tpex_board_unknown"


# ---------------------------------------------------------------- 讀取來源
def _load(p):
    b = open(p, "rb").read()
    return json.loads(gzip.decompress(b) if p.endswith(".gz") else b)


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def read_quotes(DATA, market, days, inputs):
    """第一層 quote_observation。回傳 obs[date]={code:(name, volume_state, close_state)}、status[date]、meta[date]=(檔案, SHA-256, 表名)、
    以及反向差集 extra（資料夾內有檔、但不在交易日曆的日期；交易日曆屬 VENDOR）。"""
    if market == "twse":
        folder = os.path.join(DATA, "twse_pc", "pit_raw"); key = lambda d: "mi_" + d.replace("-", "")
        title_pat = "每日收盤行情"; fcode, fname, fvol, fclose = "證券代號", "證券名稱", "成交股數", "收盤價"
        pat = re.compile(r"mi_(\d{4})(\d{2})(\d{2})")
    else:
        folder = os.path.join(DATA, "tpex_daily", "raw"); key = lambda d: "otc_" + d
        title_pat = "上櫃股票每日收盤行情"; fcode, fname, fvol, fclose = "代號", "名稱", "成交股數", "收盤"
        pat = re.compile(r"otc_(\d{4})-(\d{2})-(\d{2})")
    files = {}
    for f in os.listdir(folder):
        stem = f.split(".")[0]
        if f.endswith((".json", ".json.gz")) and (stem not in files or f.endswith(".gz")):
            files[stem] = f
    obs, status, meta = {}, {}, {}
    for d in days:
        f = files.get(key(d))
        if not f:
            status[d] = "missing_file"; continue
        p = os.path.join(folder, f)
        try:
            j = _load(p)
            tab = next((t for t in j.get("tables") or [] if title_pat in str(t.get("title") or "") and t.get("data")), None)
            if tab is None:
                status[d] = "table_not_found"; continue
            fl = [str(x).replace("<br>", "").strip() for x in tab["fields"]]
            ic, iname, iv, iclose = fl.index(fcode), fl.index(fname), fl.index(fvol), fl.index(fclose)
            day = {}
            for r in tab["data"]:
                code = str(r[ic]).strip()
                if code:
                    day[code] = (str(r[iname]).strip(), num_state(r[iv]), num_state(r[iclose]))
            sha = _sha(p)
            obs[d] = day; status[d] = "ok"; meta[d] = (os.path.relpath(p, DATA), sha, tab.get("title"))
            inputs.append((os.path.relpath(p, DATA), sha))
        except Exception as e:  # 解析失敗整日標 unparsed
            status[d] = f"parse_error:{type(e).__name__}"
    extra = sorted({f"{m.group(1)}-{m.group(2)}-{m.group(3)}" for m in (pat.fullmatch(s) for s in files) if m} - set(days))
    return obs, status, meta, extra


TPEX_OLD_HALT_HEADER = ["編號", "有價證券代號", "有價證券名稱", "暫停交易日期", "暫停交易時間", "恢復交易日期", "恢復交易時間"]


def read_official_halts(DATA, inputs, repairs):
    out = {"twse": [], "tpex": []}; cov = {}
    for market, folder in (("twse", os.path.join(DATA, "twse_pc", "twse_raw")), ("tpex", os.path.join(DATA, "tpex", "raw"))):
        rows = []
        for y in range(2008, 2027):
            p = os.path.join(folder, f"halt_{y}.json")
            if not os.path.exists(p):
                cov[(market, y)] = coverage_init(False, 0); continue
            j = _load(p); inputs.append((os.path.relpath(p, DATA), _sha(p)))
            data = j.get("data")
            fields = j.get("fields")
            if data is None and j.get("tables"):
                t = j["tables"][0]; data = t.get("data") or []; fields = t.get("fields")
            data = data or []
            cov[(market, y)] = coverage_init(True, len(data))
            fl = [str(x).strip() for x in (fields or [])]
            # 櫃買 2008–2019 已核對格式：表頭為舊版 7 欄，資料列 8 欄且第 2 欄全為空字串（2020 年起表頭才有的「有價證券類別」）
            # → 依 2020 版欄序對齊，並記錄修復。其他任何欄數不符一律停止，不猜測欄位。
            if (market == "tpex" and 2008 <= y <= 2019 and fl == TPEX_OLD_HALT_HEADER and data
                    and all(len(r) == 8 and str(r[1]).strip() == "" for r in data)):
                fl = fl[:1] + ["有價證券類別"] + fl[1:]
                repairs.append({"file": os.path.relpath(p, DATA), "repair": "insert_blank_category_column", "rows": len(data)})
            if data and any(len(r) != len(fl) for r in data):
                raise SystemExit(f"{market} halt_{y}：資料列欄數與表頭不一致，停止（不猜測欄位）")
            ic = next(i for i, x in enumerate(fl) if x.endswith("代號"))
            iname = next(i for i, x in enumerate(fl) if x.endswith("名稱"))
            icat = fl.index("有價證券類別") if "有價證券類別" in fl else None
            isd, ist = fl.index("暫停交易日期"), fl.index("暫停交易時間")
            ird, irt = fl.index("恢復交易日期"), fl.index("恢復交易時間")
            for n, r in enumerate(data, 1):
                rows.append({"code": str(r[ic]).strip(), "name": str(r[iname]).strip(), "category": (str(r[icat]).strip() if icat is not None else ""),
                             "s_date_raw": r[isd], "s_time_raw": r[ist], "r_date_raw": r[ird], "r_time_raw": r[irt],
                             "src": f"{os.path.relpath(p, DATA)}", "row_no": n})
        evs = pair_halt_rows(rows)
        for e in evs:
            e["source_institution"] = market
            e["event_market"] = event_market_of(market, e.get("category_raw"))
        out[market] = evs
        repairs.append({"source": market, "duplicate_rows_removed": pair_halt_rows.last_duplicates})
    return out, cov


def read_tpex_delist(DATA, inputs):
    """只讀原始年度檔 delist_YYYY__F<抓取時間>.json.gz；同年度多次抓取取最新一次；delist_all 是衍生彙整檔，不讀。"""
    folder = os.path.join(DATA, "tpex_chips", "raw"); ev = []; latest = {}
    for f in os.listdir(folder):
        m = re.fullmatch(r"delist_(\d{4})__F(\d{8}T\d{6})\.json\.gz", f)
        if m and (m.group(1) not in latest or m.group(2) > latest[m.group(1)][0]):
            latest[m.group(1)] = (m.group(2), f)
    seen = set()
    for y in sorted(latest):
        f = latest[y][1]; p = os.path.join(folder, f); inputs.append((os.path.relpath(p, DATA), _sha(p)))
        for r in _load(p).get("data") or []:
            k = (str(r[0]).strip(), r[2])
            if k in seen:
                continue
            seen.add(k)
            ev.append({"code": k[0], "name": r[1], "effective_date": parse_date(r[2]), "raw_date": r[2], "basis": r[3], "src": f})
    return ev


def read_vendor(DATA, inputs):
    u = os.path.join(DATA, "universe", "raw"); dl = []
    for f in os.listdir(u):
        if f.startswith("TaiwanStockDelisting"):
            p = os.path.join(u, f); inputs.append((os.path.relpath(p, DATA), _sha(p)))
            dl = [{"code": r["stock_id"], "name": r.get("stock_name"), "effective_date": parse_date(r["date"]), "src": f} for r in _load(p).get("data") or []]
    sus = []; bm = os.path.join(DATA, "fm", "backer_market")
    for f in sorted(os.listdir(bm)):
        if f.startswith("TaiwanStockSuspended"):
            p = os.path.join(bm, f); inputs.append((os.path.relpath(p, DATA), _sha(p)))
            for r in _load(p).get("data") or []:
                sus.append({"code": r["stock_id"], "start_date": parse_date(r.get("date")), "resume_date": parse_date(r.get("resume_date")), "src": f})
    return dl, sus


def read_isin_types(DATA, inputs):
    """S3 現行名冊：只證明擷取當日（台北時間）的類別。回傳 {(market, code): (類別區段, CFI, 擷取日)}。"""
    folder = os.path.join(DATA, "twse_pc", "isin_raw"); man = {}
    mp = os.path.join(folder, "manifest.jsonl")
    for l in open(mp, encoding="utf-8-sig"):
        e = json.loads(l); man[e["name"]] = e
    out = {}
    for name, market in (("listed_twse", "twse"), ("listed_tpex", "tpex")):
        p = os.path.join(folder, name + ".html"); inputs.append((os.path.relpath(p, DATA), _sha(p)))
        raw = open(p, "rb").read()
        try:
            html = raw.decode("utf-8")
        except UnicodeDecodeError:
            html = raw.decode("cp950", errors="replace")
        fetched = man.get(name, {}).get("fetched_utc", "")[:19]
        tpe = (datetime.datetime.fromisoformat(fetched) + datetime.timedelta(hours=8)).date().isoformat() if fetched else None
        section = None
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, flags=re.S | re.I):
            tds = [re.sub(r"<[^>]+>", "", x).replace("&nbsp;", " ").strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
            if len(tds) == 1 or (len(tds) >= 1 and all(not x for x in tds[1:])):
                if tds and tds[0]:
                    section = tds[0].strip()
                continue
            if len(tds) >= 6:
                m = re.match(r"(\S+)[\s　]+(.+)", tds[0])
                if m and isin_classify.ISIN_RE.match(tds[1]):   # F25：以 ISIN 格式判資料列，含境外註冊（開曼 KYG 等），不可只認 TW
                    out[(market, m.group(1))] = (section, tds[5], tpe)
    return out


# ---------------------------------------------------------------- 建置
def _git(*args):
    try:
        return subprocess.run(["git", "-C", BASE, *args], capture_output=True, text=True).stdout.strip()
    except Exception:
        return None


def build(DATA, out_root):
    import cal_util
    t0 = datetime.datetime.now(datetime.timezone.utc)
    inputs, repairs = [], []
    cal_all = [d for d in cal_util.trading_days() if d >= OBS_START]
    obs, pstat, meta, extra, ends = {}, {}, {}, {}, {"twse": "2026-11-13", "tpex": "2026-11-16"}
    for m in ("twse", "tpex"):
        days = [d for d in cal_all if d <= ends[m]]
        obs[m], pstat[m], meta[m], extra[m] = read_quotes(DATA, m, days, inputs)
    cal = {m: [d for d in cal_all if d <= ends[m]] for m in obs}
    calidx = {m: {d: i for i, d in enumerate(cal[m])} for m in cal}

    # 第二層：觀測區段（不切分）
    segs = {}; absences = collections.defaultdict(list); names = collections.defaultdict(list)
    for m in obs:
        seen = collections.defaultdict(list)
        for d in cal[m]:
            for code, (nm, _, _) in obs[m].get(d, {}).items():
                seen[code].append(d)
                if not names[(m, code)] or names[(m, code)][-1][1] != nm:
                    names[(m, code)].append((d, nm))
        for code, ds in seen.items():
            sid = f"{m}:{code}:obs1"; first, last = ds[0], ds[-1]; dset = set(ds)
            segs[(m, code)] = {"segment_id": sid, "market": m, "code": code, "first_seen": first, "last_seen": last,
                               "left_censored": first == cal[m][0], "right_censored": last == cal[m][-1], "observed_days": len(ds),
                               "identity_link_unconfirmed": []}
            run, alerts = [], []
            for d in cal[m][calidx[m][first]:calidx[m][last] + 1]:
                if d not in dset and pstat[m].get(d) == "ok":
                    absences[sid].append(d); run.append(d); continue
                if len(run) >= LONG_ABSENCE_ALERT:
                    alerts.append((run[0], run[-1], len(run)))
                run = []
            segs[(m, code)]["absent_days"] = len(absences[sid]); segs[(m, code)]["long_absence_alerts"] = alerts

    # 第三層：事件
    events = []; ev_id = 0
    def add(e):
        nonlocal ev_id
        ev_id += 1; e["event_id"] = f"E{ev_id:06d}"; events.append(e); return e
    for e in read_tpex_delist(DATA, inputs):            # S4 官方終止
        sid, pos = link_event("tpex", e["code"], segs, e["effective_date"])
        if e["effective_date"] is None:
            sid, pos = None, "date_unparsable"
        add({"type": "termination", "market": "tpex", "evidence_level": "OFFICIAL", "segment_id": sid, "link": pos,
             "date_unparsable": e["effective_date"] is None, **e})
    vdl, vsus = read_vendor(DATA, inputs)
    for e in vdl:                                       # S5 供應商終止
        sid, pos = link_event(None, e["code"], segs, e["effective_date"])
        add({"type": "termination", "market": None, "evidence_level": "VENDOR", "segment_id": sid, "link": pos,
             "date_unparsable": e["effective_date"] is None, **e})
    halts, cov = read_official_halts(DATA, inputs, repairs)
    for inst, evs in halts.items():                     # S6、S7 官方停牌
        for e in evs:
            em = e["event_market"]
            if em == "emerging":
                sid, pos = None, "emerging_event"
            elif e["date_unparsable"]:
                sid, pos = None, "unparsable_halt"      # 設計：解析失敗一律未指派
            elif em == "tpex_board_unknown":
                sid, pos = link_event("tpex", e["code"], segs, e["start_date"])
                if pos != "in_segment":                 # 類別空白：只在事件日落在上櫃觀測區段內時連結
                    sid, pos = None, "board_unknown_" + pos
                else:
                    pos = "in_segment|board_inferred_from_observation"
            else:
                sid, pos = link_event(em, e["code"], segs, e["start_date"])
            endm = cal["tpex" if em != "twse" else "twse"][-1]
            st = e["start_time"]
            e["restrict_from"] = f"{e['start_date']}T{st[0]:02d}:{st[1]:02d}" if (e["start_date"] and st) else (f"{e['start_date']}T00:00" if e["start_date"] else None)
            rt = e["resume_time"]
            e["restrict_to"] = (f"{e['resume_date']}T{rt[0]:02d}:{rt[1]:02d}" if (e["resume_date"] and rt) else
                                (f"{e['resume_date']}T23:59:59" if e["resume_date"] else f"{endm}T23:59:59"))
            e["restrict_derived"] = True
            add({"type": "halt", "market": em, "evidence_level": "OFFICIAL", "segment_id": sid, "link": pos, **e})
    for e in vsus:                                      # S8 供應商停牌（只列、只交叉核對）
        sid, pos = link_event(None, e["code"], segs, e["start_date"])
        add({"type": "halt", "market": None, "evidence_level": "VENDOR", "segment_id": sid, "link": pos,
             "date_unparsable": e["start_date"] is None, "resume_recorded": e["resume_date"] is not None, **e})
    for code in sorted({c for (_, c) in segs}):         # 轉板候選、身分待查
        if ("twse", code) in segs and ("tpex", code) in segs:
            a, b = segs[("tpex", code)], segs[("twse", code)]
            for x, y in ((a, b), (b, a)):
                if x["last_seen"] < y["first_seen"]:
                    add({"type": "transfer_candidate", "evidence_level": "CANDIDATE", "code": code, "from_segment": x["segment_id"],
                         "to_segment": y["segment_id"], "gap": transfer_gap(cal[y["market"]], x["last_seen"], y["first_seen"])})
                    add({"type": "identity_candidate", "evidence_level": "CANDIDATE", "code": code, "reason": "cross_market_sequential",
                         "segments": [x["segment_id"], y["segment_id"]]})
                    x["identity_link_unconfirmed"].append(y["segment_id"]); y["identity_link_unconfirmed"].append(x["segment_id"])
            if not (a["last_seen"] < b["first_seen"] or b["last_seen"] < a["first_seen"]):
                add({"type": "identity_candidate", "evidence_level": "CANDIDATE", "code": code, "reason": "two_markets_overlapping_ranges",
                     "segments": [a["segment_id"], b["segment_id"]]})
                a["identity_link_unconfirmed"].append(b["segment_id"]); b["identity_link_unconfirmed"].append(a["segment_id"])
    for (m, code), seg in segs.items():
        if len(names[(m, code)]) > 1:
            add({"type": "identity_candidate", "evidence_level": "CANDIDATE", "code": code, "reason": "name_change",
                 "segments": [seg["segment_id"]], "names": names[(m, code)]})
        for al in seg["long_absence_alerts"]:
            add({"type": "identity_candidate", "evidence_level": "CANDIDATE", "code": code, "reason": "long_absence_alert",
                 "segments": [seg["segment_id"]], "absence": al})

    types = read_isin_types(DATA, inputs)               # 類別證據（按日期）

    # 排除清單
    exc = []
    def X(scope, market, code, s, e, reason, source, level, note=""):
        exc.append({"scope": scope, "market": market, "code": code, "period_start": s, "period_end": e, "reason_code": reason,
                    "source": source, "evidence_level": level, "note": note})
    X("market", "emerging", None, OBS_START, ends["tpex"], "EMERGING_NO_HISTORY", "twse_pc/isin_raw/emerging.html", "OFFICIAL", "只有現行名冊")
    for m in obs:
        for y in range(2008, 2027):
            ys = [d for d in cal[m] if d[:4] == str(y)]
            if ys and cov[(m, y)] != "available":
                X("market", m, None, ys[0], ys[-1], "HALT_COVERAGE_UNKNOWN", f"{m}:halt_{y}", "OFFICIAL", cov[(m, y)])
        for d in cal[m]:
            if pstat[m].get(d) != "ok":
                X("market", m, None, d, d, "UNPARSED_DAY", m, "OBSERVED", pstat[m].get(d) or "")
    official_term = {}
    for e in events:
        if e["type"] == "termination" and e["evidence_level"] == "OFFICIAL" and e["segment_id"] and e["effective_date"]:
            official_term[e["segment_id"]] = min(official_term.get(e["segment_id"], "9999"), e["effective_date"])
    for (m, code), seg in segs.items():
        sid = seg["segment_id"]
        # 類別未知：依每日類別結果，涵蓋 daily_view 全部輸出日（first_seen 至市場觀測期末），扣掉有證據的日子
        ev_days = {types[(m, code)][2]} if (m, code) in types else set()
        run = []
        for d in cal[m][calidx[m][seg["first_seen"]]:]:
            if d in ev_days:
                if run:
                    X("segment", m, code, run[0], run[-1], "TYPE_UNKNOWN_ON_DATE", "twse_pc/isin_raw", "OFFICIAL", "無涵蓋該日的類別證據")
                run = []
            else:
                run.append(d)
        if run:
            X("segment", m, code, run[0], run[-1], "TYPE_UNKNOWN_ON_DATE", "twse_pc/isin_raw", "OFFICIAL", "無涵蓋該日的類別證據")
        if not seg["right_censored"] and sid not in official_term:
            i = calidx[m][seg["last_seen"]] + 1
            if i < len(cal[m]):
                X("segment", m, code, cal[m][i], cal[m][-1], "TERMINATION_UNCONFIRMED", "observed", "OBSERVED")
        if sid in official_term:
            for d in cal[m]:
                if d >= official_term[sid] and code in obs[m].get(d, {}):
                    X("segment", m, code, d, d, "TERMINATION_CONFLICT", "tpex_chips delist + tpex_daily", "OFFICIAL")
    for code in {c for (_, c) in segs}:
        if ("twse", code) in segs and ("tpex", code) in segs:
            both = {d for d in cal["twse"] if code in obs["twse"].get(d, {})} & {d for d in cal["tpex"] if code in obs["tpex"].get(d, {})}
            for d in sorted(both):
                X("code", None, code, d, d, "CROSS_MARKET_CONFLICT", "quotes", "OBSERVED")
    for e in events:
        if e["type"] == "transfer_candidate" and e["gap"]:
            X("code", None, e["code"], e["gap"][0], e["gap"][1], "TRANSFER_UNCONFIRMED", "observed", "CANDIDATE")
        if e["type"] == "termination" and e["evidence_level"] == "OFFICIAL" and e["segment_id"] is None:
            X("market_code", "tpex", e["code"], e["effective_date"] or cal["tpex"][0], ends["tpex"], "EVENT_LINK_UNRESOLVED", e["src"], "OFFICIAL", e["link"])
        if e["type"] == "halt" and e["evidence_level"] == "OFFICIAL" and e["market"] != "emerging":
            mk = "twse" if e["market"] == "twse" else "tpex"
            if e["segment_id"] is None:
                s = e["start_date"] or cal[mk][0]
                en = e["resume_date"] or ends[mk]
                X("market_code", mk, e["code"], s, en, "EVENT_LINK_UNRESOLVED", e["src"], "OFFICIAL", e["link"])
            elif not e["resume_recorded"]:
                X("segment", mk, e["code"], e["start_date"], ends[mk], "HALT_END_UNKNOWN", e["src"], "OFFICIAL")
        if e["type"] in ("termination", "halt") and e["evidence_level"] == "VENDOR" and e["segment_id"] is None and e["link"] == "link_conflict":
            s = e.get("effective_date") or e.get("start_date") or OBS_START
            en = e.get("resume_date") or ends["tpex"]
            for m in ("twse", "tpex"):
                X("market_code", m, e["code"], s, en, "EVENT_LINK_UNRESOLVED", e["src"], "VENDOR", "link_conflict")

    # 輸出
    build_id = t0.strftime("%Y%m%dT%H%M%SZ") + "_" + os.urandom(2).hex()
    out = os.path.join(out_root, build_id); os.makedirs(out)
    with gzip.open(os.path.join(out, "quote_observation.csv.gz"), "wt", encoding="utf-8", newline="") as fh:   # 第一層
        w = csv.writer(fh)
        w.writerow(["date", "market", "code", "name_on_date", "volume_state", "close_state", "source_file", "source_sha256", "table_title"])
        for m in obs:
            for d in cal[m]:
                if d in meta[m]:
                    src, sha, title = meta[m][d]
                    for code, (nm, vs, cs) in sorted(obs[m][d].items()):
                        w.writerow([d, m, code, nm, vs, cs, src, sha, title])
    halts_by_seg = collections.defaultdict(list); unparsable_by_mc = collections.defaultdict(list)
    for e in events:
        if e["type"] == "halt" and e["evidence_level"] == "OFFICIAL" and e["market"] != "emerging":
            if e["date_unparsable"]:
                unparsable_by_mc[("twse" if e["market"] == "twse" else "tpex", e["code"])].append(e)
            elif e["segment_id"]:
                halts_by_seg[e["segment_id"]].append(e)
    vendor_term = {}
    for e in events:
        if e["type"] == "termination" and e["evidence_level"] == "VENDOR" and e["segment_id"] and e["effective_date"]:
            vendor_term[e["segment_id"]] = min(vendor_term.get(e["segment_id"], "9999"), e["effective_date"])
    exc_by = collections.defaultdict(list)
    for x in exc:
        exc_by[(x["market"], x["code"])].append(x)
    stats = collections.Counter()
    with gzip.open(os.path.join(out, "daily_view.csv.gz"), "wt", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["date", "market", "code", "segment_id", "in_table", "termination_evidence", "trade_evidence", "halt_status",
                    "halt_event_ids", "conflict_flags", "security_type_on_date", "excluded_reasons", "possible_trade_day"])
        for (m, code), seg in sorted(segs.items()):
            sid = seg["segment_id"]; hev = halts_by_seg.get(sid, []); unp = unparsable_by_mc.get((m, code), [])
            rel_exc = exc_by.get((m, code), []) + exc_by.get((m, None), []) + exc_by.get((None, code), [])
            ot, vt = official_term.get(sid), vendor_term.get(sid)
            other = "twse" if m == "tpex" else "tpex"
            for d in cal[m][calidx[m][seg["first_seen"]]:]:
                ok = pstat[m].get(d) == "ok"
                row = obs[m].get(d, {}).get(code) if ok else None
                in_table = (1 if row else 0) if ok else ""
                term = "official_terminated" if (ot and d >= ot) else ("vendor_candidate" if (vt and d >= vt) else "none")
                trade = ("volume_" + row[1]) if row else "n/a"
                rels, ids = [], []
                for e in hev:
                    r = day_relation(e, d)
                    if r != "none":
                        rels.append(r); ids.append(e["event_id"])
                unp_in = any((e["start_date"] or cal[m][0]) <= d <= (e["resume_date"] or ends[m]) for e in unp)
                hs = halt_status_for_day(rels, cov.get((m, int(d[:4]))) == "available", unp_in)
                flags = []
                if row and ot and d >= ot:
                    flags.append("in_table_after_official_termination")
                if unp_in:
                    flags.append("unparsable_halt_event")
                if code in obs.get(other, {}).get(d, {}):
                    flags.append("cross_market_same_day")
                if seg["identity_link_unconfirmed"]:
                    flags.append("identity_link_unconfirmed")
                reasons = sorted({x["reason_code"] for x in rel_exc if x["period_start"] <= d <= x["period_end"]})
                t = types.get((m, code))
                stype = f"{t[0]}|{t[1]}" if (t and t[2] == d) else "unknown"
                possible = int(in_table == 1 and term == "none" and trade == "volume_positive" and hs == "no_official_record_in_verified_scope"
                               and not flags and not reasons)
                w.writerow([d, m, code, sid, in_table, term, trade, hs, ";".join(ids), ";".join(flags), stype, ";".join(reasons), possible])
                stats["rows"] += 1; stats[f"halt_status:{hs}"] += 1; stats[f"trade:{trade}"] += 1; stats["possible_trade_day"] += possible
                if stype == "unknown" and "TYPE_UNKNOWN_ON_DATE" not in reasons:
                    stats["ERROR_type_unknown_without_exclusion"] += 1
    def dump(name, rows):
        with gzip.open(os.path.join(out, name), "wt", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False, default=list) + "\n")
    dump("observation_segments.jsonl.gz", list(segs.values()))
    dump("segment_absences.jsonl.gz", [{"segment_id": k, "absent_dates": v} for k, v in absences.items()])
    dump("events.jsonl.gz", events)
    dump("exclusions.jsonl.gz", exc)
    dump("halt_coverage.jsonl.gz", [{"market": m, "year": y, "coverage": v} for (m, y), v in sorted(cov.items())])
    dump("security_type_evidence.jsonl.gz", [{"market": m, "code": c, "section": v[0], "cfi": v[1], "evidence_date": v[2], "valid_from": v[2],
                                               "valid_to": v[2], "source": f"twse_pc/isin_raw/listed_{m}.html"} for (m, c), v in sorted(types.items())])
    dump("parse_status.jsonl.gz", [{"market": m, "date": d, "status": s} for m in pstat for d, s in sorted(pstat[m].items())])
    me = os.path.join(BASE, "security_master.py")
    deps = ["security_master.py", "cal_util.py", "finmind_auth.py", "paths.py", "locks.py", "isin_classify.py"]   # 建置時實際載入的本地程式（F20：建置當下記錄；只記檔案雜湊）
    manifest = {"build_id": build_id, "created_utc": t0.isoformat(), "design": "docs/research/A2_SECURITY_MASTER_DESIGN_20261117.md 第 6 版",
                "code_commit": _git("rev-parse", "HEAD"), "code_sha256": _sha(me),
                "code_uncommitted_changes": _git("status", "--porcelain", "--", "security_master.py") or "",
                "build_time_dependencies": {d: {"sha256": _sha(os.path.join(BASE, d)),
                                                "last_commit": _git("log", "-1", "--format=%H", "--", d),
                                                "uncommitted": _git("status", "--porcelain", "--", d) or ""} for d in deps},
                "params": {"SESSION_OPEN": SESSION_OPEN, "SESSION_CLOSE": SESSION_CLOSE, "session_unverified": True,
                           "LONG_ABSENCE_ALERT": LONG_ABSENCE_ALERT, "OBS_START": OBS_START, "market_end": ends,
                           "calendar": cal_util.snapshot_id(), "calendar_source": "FinMind TaiwanStockTradingDate（VENDOR）"},
                "repairs": repairs, "files_not_in_calendar": extra,
                "counts": {"segments": len(segs), "events": collections.Counter(f"{e['type']}:{e['evidence_level']}" for e in events),
                           "exclusions": collections.Counter(x["reason_code"] for x in exc), "daily_view": stats,
                           "parse_status": {m: collections.Counter(pstat[m].values()) for m in pstat}},
                "inputs": sorted(set(inputs))}
    json.dump(manifest, open(os.path.join(out, "MANIFEST.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=list)
    return out, manifest


if __name__ == "__main__":
    import paths, locks
    root = os.path.join(paths.DATA, "derived", "security_master"); os.makedirs(root, exist_ok=True)
    with locks.held(locks.dir_lock(root)):
        out, man = build(paths.DATA, root)
    print("建置完成：", out)
    print(json.dumps(man["counts"], ensure_ascii=False, default=list))