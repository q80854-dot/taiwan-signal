"""F24C 階段 1a：data.gov.tw 探路（robots、首頁、至多 4 頁官方 API 說明）。
依 docs/research/F24C_STAGE1_SCOPE_20261118.md 第 3 版（LF 正規化 SHA-256 b59b9812…f784f9）。
第 2 版：依 Codex 程式審查第 1 輪（codex/codex_20261118_f24c_s1a_code_v1_*）改寫。
- 預設不連網：必須加 --execute。
- 認領核准（同一把跨程序鎖內）：重讀核准→核對（識別碼、雜湊、consumed 明確為 false、核准時間不在未來、有效期 ≤ 7 日、未逾期）
  →確認輸出目錄不存在→標為已消耗（寫入認領碼）→建立輸出目錄與請求計數帳。任一步失敗則不送。兩個程序不可能同時認領。
- 每個請求送出前（鎖內）再核對核准仍為本次認領碼，扣額度並寫帳與 manifest 預定列（時間＝實際送出時刻）。
- 所有請求經 datagov_guard.fetch；R1 以 strict 模式＋robots 內容驗證在鎖內完成，任何失敗持久停止。
- 總請求 ≤ 8（含重試）。R2 重新導向 → 停止回報。R3 重新導向 → 放棄該頁、不補選。其他非 2xx 依守門規則持久停止。
- 輸出：TS_DATA/datagov/stage1a/{raw/, manifest.jsonl, ledger.json, r3_candidates.json, summary.json}（範圍文件 §7；執行前不得存在）。
- 回應只當資料：只抽 <a> 連結與 robots 指令，不執行任何內容。檔名由本機產生（序號＋SHA-256 前綴）。
用法：python f24c_stage1a.py            （只檢查核准狀態，不連網）
      python f24c_stage1a.py --execute  （執行一次）"""
import os, sys, re, json, hashlib, datetime, argparse, html.parser, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths, datagov_guard as G

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
SCOPE_DOC = os.path.join(REPO, "docs", "research", "F24C_STAGE1_SCOPE_20261118.md")
EXPECTED_SHA = "b59b9812605353ca75914d6bcd8b5294b3f65a553643d9525d717b6670f784f9"
APPROVAL_ID = "F24C_STAGE1A"
APPROVAL_PATH = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "taiwan-signal", "_approvals", "f24c_stage1a.json")
OUT_ROOT = os.path.join(paths.DATA, "datagov", "stage1a")
MAX_REQ = 8
MAX_R3 = 4
MAX_DAYS = 7
MAX_CRAWL_DELAY = 60.0
R1_URL = "https://data.gov.tw/robots.txt"
R2_URL = "https://data.gov.tw/"
UA_TOKEN = G.UA.split("/")[0].lower()   # taiwan-signal-research
DOC_WORDS = ("開發者", "developer", "說明", "文件", "docs", "documentation", "swagger", "openapi")   # 範圍文件 R3 規則 3
API_WORDS = ("api", "開發者", "developer", "介接", "swagger", "openapi")   # 用途確認：須同時指向 API（比範圍文件更窄，只減不增）
PATH_EXCL = ("dataset", "download", "resource", "rest", "file", "export")
EXT_EXCL = (".csv", ".json", ".xml", ".zip", ".gz", ".xls", ".xlsx", ".ods", ".txt", ".pdf", ".doc", ".docx")
VER_RE = re.compile(r"/v\d+(/|$)", re.I)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def scope_sha(path=SCOPE_DOC):
    return hashlib.sha256(open(path, "rb").read().replace(b"\r\n", b"\n")).hexdigest()


def _write_json_atomic(p, obj):
    tmp = p + f".{os.getpid()}.part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, p)
    if json.load(open(p, encoding="utf-8")) != obj:
        raise OSError(f"寫入後核對不符：{p}")


def load_approval(approval_path=APPROVAL_PATH, scope_doc=SCOPE_DOC, now=None):
    """核對核准紀錄；任何不符 → Stop。"""
    now = now or _now()
    if not os.path.exists(approval_path):
        raise G.Stop(f"找不到核准紀錄（{approval_path}），不送請求")
    try:
        a = json.load(open(approval_path, encoding="utf-8"))
    except Exception as e:
        raise G.Stop(f"核准紀錄無法讀取（{type(e).__name__}）")
    if a.get("approval_id") != APPROVAL_ID:
        raise G.Stop(f"核准紀錄識別碼不符：{a.get('approval_id')!r}")
    sha = scope_sha(scope_doc)
    if sha != EXPECTED_SHA or a.get("scope_sha256_lf") != EXPECTED_SHA:
        raise G.Stop(f"範圍文件雜湊不符（文件 {sha}，核准 {a.get('scope_sha256_lf')}，程式 {EXPECTED_SHA}），不送請求")
    if a.get("consumed") is not False:
        raise G.Stop(f"核准狀態不是「未消耗」（consumed={a.get('consumed')!r}，{a.get('consumed_utc')}），不得執行；要再跑須重新核准")
    if a.get("max_requests") != MAX_REQ or a.get("host") != G.ALLOWED_HOST:
        raise G.Stop("核准紀錄的額度或主機與程式不符")
    try:
        appr = datetime.datetime.fromisoformat(a["approved_utc"]); exp = datetime.datetime.fromisoformat(a["expires_utc"])
    except Exception:
        raise G.Stop("核准紀錄時間欄位無法解析")
    if appr.tzinfo is None or exp.tzinfo is None:
        raise G.Stop("核准紀錄時間缺少時區")
    if appr > now:
        raise G.Stop(f"核准時間在未來（{a['approved_utc']}）")
    if not appr < exp:
        raise G.Stop("核准時間不早於到期時間")
    if exp - appr > datetime.timedelta(days=MAX_DAYS):
        raise G.Stop(f"核准有效期超過 {MAX_DAYS} 日")
    if now >= exp:
        raise G.Stop(f"核准已逾期（{a['expires_utc']}）")
    if len((a.get("user_confirmation") or "").strip()) < 5:
        raise G.Stop("核准紀錄缺少使用者確認出處")
    return a


class Run:
    """一次執行。只能經 claim() 建立。"""

    def __init__(self, out_root, approval_path, token):
        self.dir = out_root
        self.approval_path = approval_path
        self.token = token
        self.manifest = os.path.join(out_root, "manifest.jsonl")
        self.ledger_path = os.path.join(out_root, "ledger.json")
        self.count = 0
        self.seq = 0
        self.tag = None

    def remaining(self):
        return MAX_REQ - self.count

    def log(self, rec):
        rec = dict(rec); rec.setdefault("utc", _now().isoformat())
        with open(self.manifest, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n"); f.flush(); os.fsync(f.fileno())

    def before_send(self, url):
        """在守門鎖內、間隔等待之後、送出之前：核對認領、扣額度並寫帳、寫預定列；任何失敗都不送。"""
        if self.count >= MAX_REQ:
            raise G.Stop(f"已達請求上限 {MAX_REQ}，不送出")
        try:
            a = json.load(open(self.approval_path, encoding="utf-8"))
        except Exception as e:
            raise G.Stop(f"送出前無法重讀核准紀錄（{type(e).__name__}），不送出")
        if a.get("consumed") is not True or a.get("claim_token") != self.token:
            raise G.Stop("核准紀錄的認領碼與本次執行不符，不送出")
        self.count += 1
        self.seq += 1
        try:
            _write_json_atomic(self.ledger_path, {"max_requests": MAX_REQ, "sent": self.count, "claim_token": self.token})
            self.log({"event": "planned", "seq": self.seq, "tag": self.tag, "url": url, "host": G.ALLOWED_HOST, "method": "GET",
                      "precheck": "通過（https、443、精確主機、無查詢參數、路徑無編碼／別名、未見停止紀錄、停止紀錄位置可寫）",
                      "utc": _now().isoformat(), "note": "預定列（連線前）；實際送出時刻見 sending 列"})
        except Exception as e:
            raise G.Stop(f"請求計數帳或 manifest 寫入失敗（{type(e).__name__}），不送出")

    def on_sending(self, url):
        """在守門鎖內、連線完成且間隔等待之後、送出 GET 之前：寫送出前紀錄（實際送出完成時刻見結果列 sent_utc）。失敗 → 不送。"""
        try:
            self.log({"event": "sending", "seq": self.seq, "tag": self.tag, "url": url, "utc": _now().isoformat(),
                      "note": "送出前紀錄；實際送出完成時刻見 result 列 sent_utc"})
        except Exception as e:
            raise G.Stop(f"送出時刻紀錄寫入失敗（{type(e).__name__}），不送出")

    def record(self, info):
        """在守門鎖內：保存原始位元組（及解壓後內容）並寫結果列。成功路徑寫入失敗 → Stop。"""
        try:
            rec = {"event": "result", "seq": self.seq, "tag": self.tag, "url": info.get("url"), "outcome": info.get("outcome"),
                   "reason": info.get("reason"), "phase": info.get("phase"), "status": info.get("status"), "location": info.get("location"),
                   "headers": info.get("headers"), "complete": info.get("complete"), "sent_utc": info.get("sent_utc"),
                   "tls_error": info.get("tls_error")}
            raw = info.get("raw")
            if raw is not None:
                rsha = hashlib.sha256(raw).hexdigest()
                name = f"{self.seq:02d}_{rsha[:12]}.raw"
                with open(os.path.join(self.dir, "raw", name), "wb") as f:
                    f.write(raw); f.flush(); os.fsync(f.fileno())
                rec.update(raw_bytes=len(raw), raw_sha256=rsha, raw_saved_as="raw/" + name)
            body = info.get("body")
            if body is not None:
                bsha = hashlib.sha256(body).hexdigest()
                rec.update(body_bytes=len(body), body_sha256=bsha)
                if raw is None or bsha != rec.get("raw_sha256"):
                    name = f"{self.seq:02d}_{bsha[:12]}.body"
                    with open(os.path.join(self.dir, "raw", name), "wb") as f:
                        f.write(body); f.flush(); os.fsync(f.fileno())
                    rec["body_saved_as"] = "raw/" + name
                else:
                    rec["body_saved_as"] = rec["raw_saved_as"]
            self.log(rec)
        except Exception as e:
            raise G.Stop(f"結果紀錄或保存失敗（{type(e).__name__}）")


def claim(approval_path=APPROVAL_PATH, scope_doc=SCOPE_DOC, out_root=OUT_ROOT):
    """在 data.gov.tw 請求鎖內認領核准（一次性）。"""
    with G.request_lock():
        G.check()
        a = load_approval(approval_path, scope_doc)
        if os.path.exists(out_root):
            raise G.Stop(f"輸出目錄已存在（{out_root}），不覆寫、不續跑")
        token = f"{os.getpid()}_{os.urandom(8).hex()}"
        b = dict(a); b.update(consumed=True, consumed_utc=_now().isoformat(), claim_token=token, claimed_pid=os.getpid())
        try:
            _write_json_atomic(approval_path, b)
        except Exception as e:
            raise G.Stop(f"無法把核准標為已消耗（{type(e).__name__}），不送請求")
        try:
            os.makedirs(os.path.join(out_root, "raw"), exist_ok=False)
            r = Run(out_root, approval_path, token)
            _write_json_atomic(r.ledger_path, {"max_requests": MAX_REQ, "sent": 0, "claim_token": token})
        except Exception as e:
            raise G.Stop(f"核准已消耗，但輸出目錄或計數帳建立失敗（{type(e).__name__}），不送請求")
        return r


def get(run, tag, url, strict=False, validate=None):
    """經守門送出；非 strict 時暫時失敗在額度內重試。回傳結果或 None（額度用完）。"""
    while True:
        if run.remaining() <= 0:
            run.log({"event": "quota_exhausted", "tag": tag, "url": url})
            return None
        run.tag = tag
        try:
            return G.fetch(url, run.before_send, run.record, strict=strict, validate=validate, on_sending=run.on_sending)
        except G.TempFailure:
            if strict:
                raise
            continue


# ---------- robots.txt（RFC 9309，採保守解讀） ----------
_DIRECTIVE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.*?)\s*$")


def parse_robots_text(txt):
    """回傳 (groups, sitemaps, 有內容否)。無法辨識的行、規則出現在 User-agent 前、非空卻無任何已知指令、
    crawl-delay 非數值 → ValueError（呼叫端視為狀態未知）。"""
    groups, sitemaps, cur, last_agent, known, nonempty = [], [], None, False, 0, 0
    for raw in txt.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        nonempty += 1
        m = _DIRECTIVE.match(line)
        if not m:
            raise ValueError(f"無法辨識的行：{raw[:80]!r}")
        k, v = m.group(1).lower(), m.group(2)
        if k == "user-agent":
            known += 1
            if cur is None or not last_agent:
                cur = {"agents": set(), "rules": [], "delay": None}; groups.append(cur)
            cur["agents"].add(v.split("/")[0].strip().lower()); last_agent = True
        elif k in ("allow", "disallow"):
            known += 1
            if cur is None:
                raise ValueError("Allow／Disallow 出現在任何 User-agent 之前")
            if v:
                cur["rules"].append((k == "allow", normalize_pattern(v)))
            last_agent = False
        elif k == "crawl-delay":
            known += 1
            if cur is None:
                raise ValueError("Crawl-delay 出現在任何 User-agent 之前")
            try:
                dly = float(v)
            except ValueError:
                raise ValueError(f"Crawl-delay 非數值：{v!r}")
            if dly < 0:
                raise ValueError("Crawl-delay 為負")
            cur["delay"] = max(cur["delay"] or 0.0, dly); last_agent = False
        elif k == "sitemap":
            known += 1; sitemaps.append(v)
        else:
            last_agent = False   # 未知指令依 RFC 忽略
    if nonempty and not known:
        raise ValueError("內容非空但沒有任何可辨識的 robots 指令")
    return groups, sitemaps, bool(nonempty)


_UNRESERVED = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def normalize_pattern(p):
    """robots 規則路徑正規化（RFC 3986）：%XX 若為未保留字元則還原（%64→d），其餘 %XX 統一大寫；
    非 ASCII 字元依 UTF-8 百分比編碼；格式錯誤的 % → ValueError（無法判定）。"""
    out, i = [], 0
    while i < len(p):
        ch = p[i]
        if ch == "%":
            hx = p[i + 1:i + 3]
            if len(hx) != 2 or not all(c in "0123456789abcdefABCDEF" for c in hx):
                raise ValueError(f"規則含格式錯誤的百分比編碼：{p!r}")
            c = chr(int(hx, 16))
            out.append(c if c in _UNRESERVED else "%" + hx.upper()); i += 3
        elif ord(ch) > 0x7e or ord(ch) < 0x21:
            out.append("".join(f"%{b:02X}" for b in ch.encode("utf-8"))); i += 1
        else:
            out.append(ch); i += 1
    return "".join(out)


def _pat_re(p):
    end = p.endswith("$")
    body = re.escape(p[:-1] if end else p).replace(r"\*", ".*")
    return re.compile(body + ("$" if end else ""))


def _specificity(p):
    """匹配優先度＝字面字元數（不計萬用字元 * 與結尾 $）。"""
    return len((p[:-1] if p.endswith("$") else p).replace("*", ""))


def _group_allows(rules, path):
    """最具體（字面最長）者勝；同具體度時保守視為禁止；無匹配則允許。
    規則已正規化；請求路徑不含 %（預檢已拒絕），因此仍含 %XX 的規則只對應保留或非 ASCII 字元，不會匹配本程式的請求。"""
    best, best_allow = -1, True
    for allow, pat in rules:
        if _pat_re(pat).match(path):
            n = _specificity(pat)
            if n > best or (n == best and not allow):
                best, best_allow = n, allow
    return best_allow


class Robots:
    def __init__(self, txt):
        self.groups, self.sitemaps, self.nonempty = parse_robots_text(txt)
        self.ua_rules = [r for g in self.groups if UA_TOKEN in g["agents"] for r in g["rules"]]
        self.has_ua_group = any(UA_TOKEN in g["agents"] for g in self.groups)
        self.star_rules = [r for g in self.groups if "*" in g["agents"] for r in g["rules"]]
        ds = [g["delay"] for g in self.groups if g["delay"] is not None and (UA_TOKEN in g["agents"] or "*" in g["agents"])]
        self.delay = max(ds) if ds else 0.0

    def allowed(self, url):
        path = urllib.parse.urlsplit(url).path or "/"
        if path == "/robots.txt":
            return True
        ok_ua = _group_allows(self.ua_rules, path) if self.has_ua_group else True
        return ok_ua and _group_allows(self.star_rules, path)


# ---------- 連結抽取與 R3 選取 ----------
class _Links(html.parser.HTMLParser):
    """依 <a> 開始標籤的出現順序收集 (href, 文字)；新的 <a> 開始時結束前一個（HTML 不允許巢狀 <a>）；script／style 內容不計入文字。"""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._cur, self._skip = [], None, 0

    def _close(self):
        if self._cur is not None:
            i, href, parts = self._cur
            self.links[i] = (href, " ".join("".join(parts).split()))
            self._cur = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "a":
            self._close()
            self.links.append(None)
            self._cur = (len(self.links) - 1, dict(attrs).get("href"), [])

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        if tag == "a":
            self._close()

    def handle_data(self, data):
        if self._cur is not None and not self._skip:
            self._cur[2].append(data)

    def close(self):
        super().close()
        self._close()


def extract_links(text):
    p = _Links()
    p.feed(text)
    p.close()
    return [x for x in p.links if x is not None]


def select_r3(cands, allowed):
    """§2 R3 選取規則。cands：[(來源, 基準網址, href, 連結文字)]，按出現順序。回傳 (選中網址, 判定紀錄)。不送任何請求。"""
    chosen, seen, decisions = [], {"/"}, []
    for src, base, href, text in cands:
        d = {"source": src, "href": href, "text": (text or "")[:200]}
        decisions.append(d)
        if not href:
            d["decision"] = "排除：無 href"; continue
        try:
            raw_path = urllib.parse.urlsplit(href.strip()).path
        except ValueError:
            d["decision"] = "排除：網址無法解析"; continue
        if G._BAD_PATH.search(raw_path) or re.search(r"(^|/)\.\.?(/|$)", raw_path):   # 原始 href 有點路徑／編碼／別名 → 不先解析就排除
            d["decision"] = "排除：路徑含編碼、別名或非 ASCII 字元（原始 href）"; continue
        try:
            absu = urllib.parse.urljoin(base, href.strip())
        except ValueError:
            d["decision"] = "排除：網址無法解析"; continue
        ok, why, clean = G.check_common(absu)
        d["url"] = absu
        if not ok:
            d["decision"] = f"排除：{why}"; continue
        if not allowed(clean):
            d["decision"] = "排除：robots 不允許"; continue
        low = (text or "").lower()
        if not low:
            d["decision"] = "排除：無連結文字（無法確認用途）"; continue
        if not any(w.lower() in low for w in DOC_WORDS):
            d["decision"] = "排除：連結文字無說明文件字樣"; continue
        if not any(w in low for w in API_WORDS):
            d["decision"] = "排除：連結文字未指向 API／開發者（無法確認為 API 說明）"; continue
        path = urllib.parse.urlsplit(clean).path.lower()
        if any(x in path for x in PATH_EXCL):
            d["decision"] = "排除：路徑含資料集／下載類字樣"; continue
        if path.endswith(EXT_EXCL):
            d["decision"] = "排除：資料檔或文件檔副檔名"; continue
        if VER_RE.search(path):
            d["decision"] = "排除：路徑含版本段（API 執行端點樣式）"; continue
        key = path.rstrip("/") or "/"
        if key in seen:
            d["decision"] = "略過：重複"; continue
        if len(chosen) >= MAX_R3:
            d["decision"] = "略過：已滿 4 頁"; continue
        seen.add(key); chosen.append(clean)
        d["decision"] = f"選取（第 {len(chosen)} 頁）"
    return chosen, decisions


def run():
    """正式入口：固定路徑；測試掛鉤未復原一律拒絕（無例外、無環境變數放行）。"""
    import socket
    import ssl
    if (G._TARGET is not None or G._TLS is not True or G._create_connection is not socket.create_connection
            or G._ctx_factory is not ssl.create_default_context):
        raise G.Stop("守門測試掛鉤未復原，拒絕正式執行")
    return _run_impl(APPROVAL_PATH, SCOPE_DOC, OUT_ROOT)


def _run_impl(approval_path, scope_doc, out_root):
    """執行本體（離線測試以此入口注入暫存路徑；正式執行只經 run()）。"""
    r = claim(approval_path, scope_doc, out_root)
    summary = {"approval_id": APPROVAL_ID, "scope_sha256_lf": EXPECTED_SHA, "run_dir": r.dir, "claim_token": r.token,
               "started_utc": _now().isoformat(), "status": "running", "r1": None, "r2": None, "r3_selected": [], "r3_results": [], "notes": []}

    def finish(status):
        summary["status"] = status; summary["requests_sent"] = r.count; summary["finished_utc"] = _now().isoformat()
        _write_json_atomic(os.path.join(r.dir, "summary.json"), summary)

    try:
        holder = {}

        def validate_robots(res):   # 在守門鎖內執行；無法判定 → 狀態未知（持久停止）
            ct = (res["headers"].get("content-type") or "").lower()
            if "html" in ct or res["text"].lstrip().startswith("<"):
                raise G._TripSig("robots 無法取得：回應為 HTML 而非 robots.txt（狀態未知）")
            try:
                rb = Robots(res["text"])
            except ValueError as e:
                raise G._TripSig(f"robots 無法判定：{e}（狀態未知）")
            if rb.delay > MAX_CRAWL_DELAY:
                holder["too_slow"] = rb.delay
            holder["robots"] = rb

        res = get(r, "R1", R1_URL, strict=True, validate=validate_robots)
        rb = holder["robots"]
        summary["r1"] = {"ok": True, "crawl_delay": rb.delay, "groups": len(rb.groups), "sitemaps": rb.sitemaps,
                         "has_own_ua_group": rb.has_ua_group, "empty": not rb.nonempty, "bytes": len(res["body"])}
        if "too_slow" in holder:
            summary["notes"].append(f"robots crawl-delay {rb.delay} 秒超過 {MAX_CRAWL_DELAY}，停止回報")
            finish("stopped_crawl_delay"); return 1
        G.MIN_INTERVAL = max(G.MIN_INTERVAL, float(rb.delay))
        summary["r1"]["interval_used"] = G.MIN_INTERVAL

        if not rb.allowed(R2_URL):
            summary["notes"].append("robots 不允許首頁，停止回報")
            finish("stopped_robots_disallow_home"); return 1
        res2 = get(r, "R2", R2_URL)
        if res2 is None:
            finish("stopped_quota"); return 1
        summary["r2"] = {"kind": res2["kind"], "status": res2["status"], "location": res2["location"]}
        if res2["kind"] != "ok":
            summary["notes"].append(f"首頁回應 {res2['kind']} {res2['status']}（不跟隨），無法選取 R3，停止回報")
            finish("stopped_r2_not_ok"); return 1

        cands = [("R1", R1_URL, sm, "") for sm in rb.sitemaps]   # robots 內網址無連結文字，依規則 3 必然無法確認
        cands += [("R2", R2_URL, h, t) for h, t in extract_links(res2["text"])]
        chosen, decisions = select_r3(cands, rb.allowed)
        _write_json_atomic(os.path.join(r.dir, "r3_candidates.json"), {"candidates_total": len(cands), "decisions": decisions})
        summary["r3_selected"] = chosen
        if not chosen:
            summary["notes"].append("1a 未找到可確認的官方 API 說明連結")
            finish("done_no_r3"); return 0
        for u in chosen:
            res3 = get(r, "R3", u)
            if res3 is None:
                summary["r3_results"].append({"url": u, "result": "未送出：額度用完"}); continue
            summary["r3_results"].append({"url": u, "kind": res3["kind"], "status": res3["status"], "location": res3["location"],
                                          "result": "已取得" if res3["kind"] == "ok" else "放棄（不跟隨、不補選）"})
        finish("done"); return 0
    except G.Blocked as e:
        summary["notes"].append(f"持久停止：{e}"); finish("blocked"); raise
    except G.Stop as e:
        summary["notes"].append(f"停止本程式：{e}"); finish("stopped"); raise
    except BaseException as e:
        summary["notes"].append(f"未預期例外：{type(e).__name__}: {e}"); finish("error"); raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--execute", action="store_true", help="實際連網執行一次（會消耗核准）")
    args = ap.parse_args()
    if not args.execute:
        a = load_approval()
        print("核准紀錄有效、範圍文件雜湊相符；未加 --execute，不連網。到期：", a["expires_utc"])
        return 0
    return run()


if __name__ == "__main__":
    G.main_wrapper(main)
