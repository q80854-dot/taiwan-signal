"""F12-d 櫃買 afterTrading/otc 分類參數探測（2026-11-17；規劃 docs/research/F12D_TPEX_ENDPOINT_20261117.md 第 2 版，
Codex 判定可送核准；使用者核准 30 個請求，只存本機、不做雲端備份）。
執行邊界：只用原有電腦、網路與專案登記研究用 UA；硬上限 30 個 HTTP 請求（含重試、跨重啟累計）；單執行緒、間隔 ≥3 秒；
暫時性錯誤（逾時、連線中斷、5xx）單請求最多重試 2 次（10、30 秒）；連續 3 個請求失敗停止；
TLS／憑證錯誤、403、429、非 JSON、封鎖或驗證頁立即停止。不沿用 f12_probe.py 或 tpex_fetch.fetch_day()。
用法：python f12d_tpex_otc_probe.py"""
import os, sys, re, json, gzip, time, ssl, hashlib, datetime, urllib.request, urllib.error
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import tpex_ssl   # 只放寬嚴格 X.509 驗證旗標（櫃買憑證缺 SKI）；憑證鏈與主機名稱驗證保留

UA = "taiwan-signal-research/1.0 (personal research; low rate)"
CAP = 30
PACE = 3.0
DATES = ["2008-01-02", "2026-11-13"]
TYPES = ["EW", "AL", "02", "03", "04", "05"]   # 猜測的候選值；EW 為已知基準
URL = "https://www.tpex.org.tw/www/zh-tw/afterTrading/otc?date={d}&type={t}&response=json"
BLOCK = ("captcha", "驗證碼", "存取被拒", "access denied", "too many requests")


class Stop(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不自動跟隨重新導向：任何 3xx 都交回呼叫端（Codex F12-d 審查第 1 輪 #2），由呼叫端停止。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = None   # F22：移除真實連線器（原為不跟隨重新導向的 opener）；本模組只保留離線模擬用途


class Budget:
    """額度帳：須在資料夾鎖內建立（讀帳）；每次 HTTP 請求前寫入總數與最後請求時間，跨重啟維持上限與間隔。"""
    def __init__(self, ledger):
        self.ledger = ledger
        prior = json.load(open(ledger, encoding="utf-8")) if os.path.exists(ledger) else {}
        self.total = prior.get("total", 0); self.last = prior.get("last_request_epoch", 0.0)
        self.fail = 0; self.log = []

    def take(self):
        if self.total >= CAP:
            raise Stop(f"請求上限已到 {self.total}/{CAP}")
        w = PACE - (time.time() - self.last)
        if w > 0:
            time.sleep(w)
        self.total += 1; self.last = time.time()
        json.dump({"total": self.total, "cap": CAP, "last_request_epoch": self.last}, open(self.ledger, "w", encoding="utf-8"))

    def failed(self):
        """每一次失敗的 HTTP 嘗試都計數；連續第 3 次立即停止（Codex #1）。"""
        self.fail += 1
        if self.fail >= 3:
            raise Stop("連續 3 個 HTTP 請求失敗，立即停止")


def get(B, url, opener=None):
    # F22（Codex 第 3 輪 #2）：本模組已無真實 opener；拒絕 None 與任何 urllib OpenerDirector（真實連線器），只接受離線模擬替身
    if opener is None or isinstance(opener, urllib.request.OpenerDirector):
        raise SystemExit("F22（2026-11-17）：已結案探測的連網功能停用；新的櫃買探測須另寫並經 tpex_guard.open_json 連線")
    for attempt in range(3):
        B.take()
        rec = {"seq": B.total, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "url": url, "attempt": attempt, "ua": UA}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with opener.open(req, timeout=60) as r:
                body = r.read(); rec["http"] = r.status; rec["final_url"] = r.geturl()
            B.log.append(rec); B.fail = 0
            return body
        except urllib.error.HTTPError as e:
            rec["http"] = e.code; B.log.append(rec)
            if e.code in (403, 429):
                raise Stop(f"HTTP {e.code}，立即停止：{url}")
            if 300 <= e.code < 400:
                raise Stop(f"HTTP {e.code} 重新導向（不自動跟隨），立即停止：{url}")
            B.failed()
            if 500 <= e.code < 600 and attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            return None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            reason = getattr(e, "reason", e); rec["error"] = type(e).__name__; rec["reason"] = str(reason)[:300]; B.log.append(rec)
            if isinstance(reason, ssl.SSLError):
                raise Stop(f"TLS／憑證錯誤，立即停止：{rec['reason']}")
            B.failed()
            if attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            return None

def roc_slash(d):
    y, m, dd = d.split("-")
    return f"{int(y) - 1911}/{m}/{dd}"


def check(body, d):
    """回傳 dict：非 JSON 或封鎖頁 → Stop。"""
    txt = body.decode("utf-8", "replace")
    if not txt.lstrip().startswith("{"):
        raise Stop("回應不是 JSON，立即停止")
    if any(b in txt.lower() for b in BLOCK) and '"tables"' not in txt:
        raise Stop("疑似封鎖或驗證頁，立即停止")
    j = json.loads(txt)
    info = {"stat": j.get("stat"), "top_date": j.get("date"), "top_date_ok": j.get("date") == d.replace("-", "")}
    tabs = []
    for t in j.get("tables") or []:
        fl = [str(x).replace("<br>", "").strip() for x in (t.get("fields") or [])]
        codes = sorted(str(r[fl.index("代號")]).strip() for r in (t.get("data") or []) if "代號" in fl)
        tabs.append({"title": t.get("title"), "table_date": t.get("date"), "table_date_ok": t.get("date") == roc_slash(d),
                     "category": t.get("category"), "totalCount": t.get("totalCount"), "rows": len(t.get("data") or []),
                     "fields": fl, "row_widths": sorted({len(r) for r in (t.get("data") or [])}),
                     "codes_sha256": hashlib.sha256(json.dumps(codes).encode()).hexdigest(), "n_codes": len(codes)})
    info["tables"] = tabs
    info["content_sha256"] = hashlib.sha256(json.dumps([t.get("data") for t in j.get("tables") or []], ensure_ascii=False).encode()).hexdigest()
    return info


def main():
    import paths, locks
    out = os.path.join(paths.DATA, "tpex_types_probe", "otc_type_probe"); os.makedirs(out, exist_ok=True)
    summary = {"ua": UA, "cap": CAP, "dates": DATES, "types": TYPES, "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "results": []}
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with locks.held(locks.dir_lock(out)), open(os.path.join(out, "manifest.jsonl"), "a", encoding="utf-8") as man:
        B = Budget(os.path.join(out, "request_budget_ledger.json"))   # 在鎖內讀帳（Codex #3）
        try:
            for t in TYPES:
                for d in DATES:
                    url = URL.format(d=d.replace("-", "/"), t=t)
                    body = get(B, url)
                    if body is None:
                        summary["results"].append({"type": t, "date": d, "state": "failed"}); continue
                    fn = f"otc_{d}_type-{t}__{run_id}.json.gz"   # 執行批次分開存檔，不覆寫
                    with gzip.open(os.path.join(out, fn), "wb") as f:
                        f.write(body)
                    info = check(body, d)
                    rec = {"run_id": run_id, "file": fn, "url": url, "type": t, "date": d, "bytes": len(body),
                           "sha256": hashlib.sha256(body).hexdigest(), "seq": B.total, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), **info}
                    man.write(json.dumps(rec, ensure_ascii=False) + "\n"); man.flush()
                    summary["results"].append({k: rec[k] for k in ("type", "date", "stat", "top_date_ok", "content_sha256")} |
                                              {"tables": [{k: x[k] for k in ("title", "table_date_ok", "category", "rows", "codes_sha256")} for x in info["tables"]]})
        except Stop as e:
            summary["stopped"] = str(e)
        summary["requests_total"] = B.total
        prev = os.path.join(out, "request_log.json")
        old = json.load(open(prev, encoding="utf-8")) if os.path.exists(prev) else []
        json.dump(old + B.log, open(prev, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        json.dump(summary, open(os.path.join(out, f"probe_summary__{run_id}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({"requests_total": B.total, "stopped": summary.get("stopped")}, ensure_ascii=False))
    for r in summary["results"]:
        print(r.get("type"), r.get("date"), r.get("stat"), r.get("top_date_ok"), [(x["category"], x["rows"], x["table_date_ok"]) for x in r.get("tables", [])])


if __name__ == "__main__":
    sys.exit("F22（2026-11-17）：本探測已結案並停用。新的櫃買探測須另寫並經 tpex_guard.open_json 連線。")
