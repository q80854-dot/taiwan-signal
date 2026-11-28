"""F12 階段 0 探測（2026-11-17；規劃 docs/research/F12_FETCH_PLAN_20261117.md 第 2 版，Codex 判定可送核准，使用者已核准含雲端備份）。
硬上限 170 個 HTTP 請求（含重試、頁面、頁面程式）；單執行緒、間隔 ≥3 秒；403／429／驗證或封鎖頁立即全部停止；
逾時、連線錯誤、5xx 單請求最多重試 2 次（10、30 秒）；連續 3 個請求失敗即停止。不偽裝 User-Agent（使用專案登記的研究用 UA）。
用法：python f12_probe.py   輸出到 <TS_DATA>/twse_pc/mi_types_probe/ 與 <TS_DATA>/tpex_types_probe/"""
import os, sys, re, json, gzip, time, hashlib, datetime, urllib.request, urllib.error, html as htmlmod
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import tpex_ssl   # 2026-11-17 診斷：證交所憑證同樣缺 Subject Key Identifier（Python 3.14 嚴格模式拒絕，code 86）；
                  # 只關閉「嚴格格式」檢查，憑證鏈、有效期限、網域名稱照常驗證（不是關閉 SSL 驗證、不是繞過封鎖）

UA = "taiwan-signal-research/1.0 (personal research; low rate)"   # 專案登記的研究用 UA；不偽裝瀏覽器
PACE = 3.0
CAP = 170
BUDGET = {"twse_page": 5, "twse_data": 100, "tpex_page": 5, "tpex_data": 50, "retry": 10}
DATES = ["2008-01-02", "2026-11-13"]
TWSE_PAGE = "https://www.twse.com.tw/zh/trading/historical/mi-index.html"
TPEX_PAGE = "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/pricing.html"
BLOCK_MARKERS = ("captcha", "驗證碼", "請稍後再試", "存取被拒", "access denied", "too many requests", "您的請求")


class Stop(Exception):
    pass


class Budget:
    """請求額度跨次執行累計（ledger 檔）；先前執行與診斷已用的請求都算進 170 上限。"""
    def __init__(self, ledger=None):
        self.ledger = ledger
        prior = json.load(open(ledger, encoding="utf-8")) if (ledger and os.path.exists(ledger)) else {"total": 0, "by_bucket": {}}
        self.used = {k: prior["by_bucket"].get(k, 0) for k in BUDGET}; self.total = prior["total"]
        self.last = 0.0; self.consec_fail = 0; self.log = []

    def save(self):
        if self.ledger:
            json.dump({"total": self.total, "by_bucket": self.used}, open(self.ledger, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    def take(self, bucket):
        if self.total >= CAP or self.used[bucket] >= BUDGET[bucket]:
            raise Stop(f"請求上限已到（{bucket} {self.used[bucket]}/{BUDGET[bucket]}，合計 {self.total}/{CAP}）")
        wait = PACE - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.used[bucket] += 1; self.total += 1; self.last = time.time()


def looks_blocked(body_text):
    t = body_text.lower()
    return any(m.lower() in t for m in BLOCK_MARKERS)


def get(B, url, bucket, accept):
    """回傳 (status, bytes)。403／429／封鎖頁 → Stop；暫時性錯誤重試 2 次（重試計入 retry 預算）。"""
    raise SystemExit("F22（2026-11-17）：已結案探測的連網功能停用；新的櫃買探測須另寫並經 tpex_guard.open_json 連線")
    for attempt in range(3):
        B.take(bucket if attempt == 0 else "retry")
        rec = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "url": url, "bucket": bucket, "attempt": attempt}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
            with urllib.request.urlopen(req, timeout=60) as r:
                body = r.read(); rec["http"] = r.status
            B.log.append(rec); B.consec_fail = 0
            return r.status, body
        except urllib.error.HTTPError as e:
            rec["http"] = e.code; B.log.append(rec)
            if e.code in (403, 429):
                raise Stop(f"HTTP {e.code}：{url}（依規則立即停止，不繞過）")
            if 500 <= e.code < 600 and attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            B.consec_fail += 1
            if B.consec_fail >= 3:
                raise Stop("連續 3 個請求失敗")
            return e.code, b""
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            rec["error"] = type(e).__name__; rec["reason"] = str(getattr(e, "reason", e))[:300]; B.log.append(rec)
            import ssl
            if isinstance(getattr(e, "reason", None), ssl.SSLError):   # 憑證／TLS 錯誤不是暫時性錯誤：不重試，直接停止（Codex 探測審查 #1）
                raise Stop(f"TLS／憑證錯誤（不重試）：{rec['reason']}")
            if attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            B.consec_fail += 1
            if B.consec_fail >= 3:
                raise Stop("連續 3 個請求失敗")
            return None, b""


def parse_options(html_text):
    """查詢頁 <select> 內的 <option value=...>label</option>；回傳 [(select_name, value, label)]。"""
    out = []
    for sm in re.finditer(r"<select[^>]*name=\"?([\w\-]+)\"?[^>]*>(.*?)</select>", html_text, flags=re.S | re.I):
        for om in re.finditer(r"<option[^>]*value=\"([^\"]*)\"[^>]*>(.*?)</option>", sm.group(2), flags=re.S | re.I):
            out.append((sm.group(1), om.group(1), htmlmod.unescape(re.sub(r"<[^>]+>", "", om.group(2))).strip()))
    return out


def check_page(body, kind):
    """查詢頁檢查（主流程；Codex 探測審查第 2 輪）：必須是 HTML、不得命中封鎖特徵，否則停止。"""
    txt = body.decode("utf-8", "replace")
    if not body or "<html" not in txt.lower() or looks_blocked(txt):
        raise Stop(f"{kind} 查詢頁不是預期的 HTML 或疑似封鎖頁，停止")
    return txt


def check_json(body, url):
    """資料回應檢查（主流程）：必須是 JSON 物件；任何非 JSON（含未命中特徵字的 HTML）一律停止。"""
    txt = body.decode("utf-8", "replace")
    if not txt.lstrip().startswith("{"):
        raise Stop(f"資料回應不是 JSON，停止：{url}")
    return json.loads(txt)


def roc(d):
    y, m, dd = d.split("-")
    return f"{int(y) - 1911}年{m}月{dd}日"


def roc_full(d):
    """證交所表名的民國日期格式：年份補滿 3 位（例 097年01月02日、115年11月13日）。"""
    y, m, dd = d.split("-")
    return f"{int(y) - 1911:03d}年{m}月{dd}日"


def validate_twse(j, d, base_codes=None):
    """日期與參數驗證。回傳 (state, codes, titles)。"""
    if not isinstance(j, dict):
        return "parse_error", set(), []
    stat = str(j.get("stat", ""))
    if stat and stat.upper() != "OK":
        return ("no_data" if "沒有符合" in stat or "查詢" in stat else f"stat:{stat[:30]}"), set(), []
    if str(j.get("date", "")) != d.replace("-", ""):
        return "date_mismatch", set(), []
    codes, titles = set(), []
    for t in j.get("tables") or []:
        if t.get("title"):
            titles.append(t.get("title"))           # 含空表標題，一併檢查日期（Codex 探測審查第 2 輪）
        if not t.get("data"):
            continue
        fl = [str(x) for x in (t.get("fields") or [])]
        if "證券代號" in fl:
            i = fl.index("證券代號")
            codes |= {str(r[i]).strip() for r in t["data"]}
    # 每張表名中出現的「所有」日期字樣（寬鬆樣式，含不完整格式如 96年1月2日）都必須逐一等於指定日的完整民國日期
    found = [m for x in titles for m in re.findall(r"\d{1,3}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日", str(x))]
    if not found or any(m.replace(" ", "") != roc_full(d) for m in found):
        return "date_mismatch_title", codes, titles
    if base_codes is not None and codes and codes == base_codes:
        return "param_ignored", codes, titles
    return ("ok" if codes else "no_security_table"), codes, titles


def save(folder, name, body, meta, man):
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, name + ".gz")
    with gzip.open(p, "wb") as f:
        f.write(body)
    meta.update({"file": os.path.basename(p), "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()})
    man.write(json.dumps(meta, ensure_ascii=False) + "\n"); man.flush()


def main():
    import paths, locks
    tw_dir = os.path.join(paths.DATA, "twse_pc", "mi_types_probe"); tp_dir = os.path.join(paths.DATA, "tpex_types_probe")
    os.makedirs(tw_dir, exist_ok=True); os.makedirs(tp_dir, exist_ok=True)
    B = Budget(os.path.join(tw_dir, "request_budget_ledger.json")); summary = {"ua": UA, "cap": CAP, "budget": BUDGET, "dates": DATES, "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    with locks.held(locks.dir_lock(tw_dir)), locks.held(locks.dir_lock(tp_dir)), \
            open(os.path.join(tw_dir, "manifest.jsonl"), "a", encoding="utf-8") as mtw, open(os.path.join(tp_dir, "manifest.jsonl"), "a", encoding="utf-8") as mtp:
        try:
            # ---- 證交所：查詢頁 → 分類代碼
            st, body = get(B, TWSE_PAGE, "twse_page", "text/html")
            save(tw_dir, "query_page_mi-index.html", body, {"kind": "query_page", "url": TWSE_PAGE, "http": st}, mtw)
            opts = parse_options(check_page(body, "證交所"))
            summary["twse_options"] = opts
            json.dump(opts, open(os.path.join(tw_dir, "category_options.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            type_opts = [(v, lab) for (sel, v, lab) in opts if sel.lower() == "type"]
            skip = lambda v, lab: (not v) or v in ("ALL", "ALLBUT0999", "ALLBUT1", "ALLBUT0999_1") or "權證" in lab or "牛證" in lab or "熊證" in lab \
                or lab in ("大盤統計資訊", "收盤指數資訊", "委託及成交統計資訊") or lab.startswith("全部")
            cats = [(v, lab) for v, lab in type_opts if not skip(v, lab)]
            summary["twse_categories_probed"] = cats
            res = {}
            for d in DATES:
                url = f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d.replace('-', '')}&type=ALLBUT0999&response=json"
                st, body = get(B, url, "twse_data", "application/json")
                j = check_json(body, url)
                state, base, titles = validate_twse(j, d)
                save(tw_dir, f"mi_{d}_ALLBUT0999.json", body, {"kind": "baseline", "url": url, "date": d, "type": "ALLBUT0999", "http": st, "state": state, "codes": len(base)}, mtw)
                res[(d, "ALLBUT0999")] = (state, base, titles)
                for v, lab in cats:
                    url = f"https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={d.replace('-', '')}&type={v}&response=json"
                    st, body = get(B, url, "twse_data", "application/json")
                    j = check_json(body, url)
                    state, codes, titles = validate_twse(j, d, base)
                    save(tw_dir, f"mi_{d}_{v}.json", body, {"kind": "category", "url": url, "date": d, "type": v, "label": lab, "http": st,
                                                            "state": state, "codes": len(codes), "titles": titles}, mtw)
                    res[(d, v)] = (state, codes, titles)
            summary["twse_results"] = {f"{d}|{v}": {"state": s, "codes": sorted(c)} for (d, v), (s, c, t) in res.items()}
            # ---- 櫃買：查詢頁 → 是否有分類參數
            st, body = get(B, TPEX_PAGE, "tpex_page", "text/html")
            save(tp_dir, "query_page_pricing.html", body, {"kind": "query_page", "url": TPEX_PAGE, "http": st}, mtp)
            topts = parse_options(check_page(body, "櫃買"))
            summary["tpex_options"] = topts
            json.dump(topts, open(os.path.join(tp_dir, "category_options.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            summary["tpex_note"] = ("查詢頁原始 HTML 找到 select 選項，見 tpex_options" if topts else
                                    "本次候選端點（查詢頁原始 HTML）未找到可用的分類選項；不推論櫃買沒有歷史官方類別來源")
        except Stop as e:
            summary["stopped"] = str(e)
        summary["requests_total"] = B.total; summary["requests_by_bucket"] = B.used
        summary["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        B.save()
        prev = os.path.join(tw_dir, "request_log.json")
        old = json.load(open(prev, encoding="utf-8")) if os.path.exists(prev) else []
        json.dump(old + B.log, open(prev, "w", encoding="utf-8"), ensure_ascii=False, indent=1)   # 累加，不覆蓋前次紀錄
        json.dump(summary, open(os.path.join(tw_dir, "probe_summary.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=list)
    print(json.dumps({k: summary.get(k) for k in ("requests_total", "requests_by_bucket", "stopped", "tpex_note")}, ensure_ascii=False))
    print("分類數：", len(summary.get("twse_categories_probed") or []))


if __name__ == "__main__":
    sys.exit("F22（2026-11-17）：本探測已結案並停用。新的櫃買探測須另寫並經 tpex_guard.open_json 連線。")
