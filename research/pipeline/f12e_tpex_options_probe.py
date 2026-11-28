"""F12-e 櫃買 afterTrading/otc 完整分類選項清單取得（2026-11-17；規劃 docs/research/F12E_TPEX_TYPE_OPTIONS_20261117.md 第 2 版，
Codex 第 2 輪判定可執行；使用者授權「與 Codex 討論出結果即可決定」）。
執行邊界：
- 只用原有電腦、網路與專案登記研究用 UA。
- 硬上限 5 個 HTTP 請求（含重試、跨重啟累計、送出前記帳）。單執行緒、間隔 ≥3 秒。
- 暫時性錯誤單請求最多重試 2 次（10、30 秒）。每次失敗嘗試都計數，連續 3 次停止。
- 立即停止並終止整次作業（寫 STOPPED 標記，後續步驟拒絕執行）：
  TLS／憑證錯誤、3xx（不跟隨）、403、429、封鎖或驗證內容、內容型態不符、白名單不符。
- 分步執行：每次只跑一步，步驟之間人工離線解析並寫入報告。
  第 3 步網址由人工從已存原始回應取出，程式機械檢查白名單，並確認網址的路徑與查詢字串原文出現在已存的第 1／2 步原始檔。
- 不執行腳本、不載入頁面引用的其他資源、不帶 cookie。
用法：python f12e_tpex_options_probe.py --step 1｜--step 2｜--step 3 --url <網址>"""
import os, sys, json, gzip, time, ssl, hashlib, datetime, argparse, posixpath, urllib.request, urllib.error, urllib.parse
BASE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, BASE)
import tpex_ssl   # 只放寬嚴格 X.509 驗證旗標（櫃買憑證缺 SKI）；憑證鏈與主機名稱驗證保留

UA = "taiwan-signal-research/1.0 (personal research; low rate)"
CAP = 5
PACE = 3.0
HOST = "www.tpex.org.tw"
STEP_URL = {1: "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/stock-pricing.html",
            2: "https://www.tpex.org.tw/rsrc/js/tables.js"}
KIND = {1: "html", 2: "js", 3: "json"}
EXT = {"html": "html", "js": "js", "json": "json"}
BLOCK = ("captcha", "驗證碼", "存取被拒", "access denied", "too many requests", "cf-challenge", "challenge-platform",
         "attention required", "request rejected", "the requested url was rejected")


class Stop(Exception):
    pass


class UsageError(Exception):
    """操作者用法錯誤（步驟順序、重複執行）：不送請求、不寫停止標記。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不自動跟隨重新導向：任何 3xx 交回呼叫端並停止。"""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = None   # F22：移除真實連線器（原為不跟隨重新導向的 opener）；本模組只保留離線模擬用途


class Budget:
    """額度帳：在資料夾鎖內建立；每次 HTTP 請求送出前寫入總數與最後請求時間。"""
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
        self.fail += 1
        if self.fail >= 3:
            raise Stop("連續 3 個 HTTP 請求失敗，立即停止")


def get(B, url, opener=None):
    """回傳 (body, content_type)；暫時性錯誤重試耗盡回傳 (None, None)。"""
    # F22（Codex 第 4 輪 #1）：無條件停用。不論傳入什麼物件，都在呼叫其 open() 之前拒絕
    raise SystemExit("F22（2026-11-17）：已結案探測的連網功能停用；新的櫃買探測須另寫並經 tpex_guard.open_json 連線")
    for attempt in range(3):
        B.take()
        rec = {"seq": B.total, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "url": url, "attempt": attempt, "ua": UA}
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with opener.open(req, timeout=60) as r:
                body = r.read(); rec["http"] = r.status; rec["final_url"] = r.geturl()
                ctype = r.headers.get("Content-Type", "") if getattr(r, "headers", None) is not None else ""
            rec["content_type"] = ctype; B.log.append(rec); B.fail = 0
            return body, ctype
        except urllib.error.HTTPError as e:
            rec["http"] = e.code; B.log.append(rec)
            if e.code in (403, 429):
                raise Stop(f"HTTP {e.code}，立即停止：{url}")
            if 300 <= e.code < 400:
                raise Stop(f"HTTP {e.code} 重新導向（不自動跟隨），立即停止：{url}")
            B.failed()
            if 500 <= e.code < 600 and attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            return None, None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            reason = getattr(e, "reason", e); rec["error"] = type(e).__name__; rec["reason"] = str(reason)[:300]; B.log.append(rec)
            if isinstance(reason, ssl.SSLError):
                raise Stop(f"TLS／憑證錯誤，立即停止：{rec['reason']}")
            B.failed()
            if attempt < 2:
                time.sleep(10 if attempt == 0 else 30); continue
            return None, None


def validate(kind, body, ctype):
    """解析前檢查：封鎖／驗證特徵 → 內容型態。不符即 Stop。"""
    txt = body.decode("utf-8", "replace")
    low = txt.lower(); head = low.lstrip()[:200]; ct = (ctype or "").lower()
    if any(b in low for b in BLOCK):
        raise Stop("命中封鎖或驗證特徵，立即停止")
    if kind == "html":
        if "text/html" not in ct or not (head.startswith("<!doctype html") or head.startswith("<html")):
            raise Stop(f"第 1 步預期 HTML，收到 Content-Type={ctype!r}，立即停止")
        if "stock-pricing" not in low and "tables.init" not in low:
            raise Stop("HTML 不含查詢頁特徵（stock-pricing／tables.init），立即停止")
    elif kind == "js":
        if head.startswith("<"):
            raise Stop("第 2 步預期 JavaScript，內文以 < 開頭（疑似 HTML 頁），立即停止")
        if "javascript" not in ct and "text/plain" not in ct:
            raise Stop(f"第 2 步預期 JavaScript，收到 Content-Type={ctype!r}，立即停止")
    elif kind == "json":
        if not (head.startswith("{") or head.startswith("[")):
            raise Stop("第 3 步預期 JSON，內文不是 JSON，立即停止")
        try:
            json.loads(txt)
        except ValueError:
            raise Stop("第 3 步 JSON 無法解析，立即停止")
    return txt


def check_step3_url(url, raw_texts):
    """第 3 步白名單機械檢查；不符 → Stop（不送出請求）。回傳通過的網址。"""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https":
        raise Stop("白名單：非 https")
    if u.username is not None or u.password is not None or "@" in u.netloc:
        raise Stop("白名單：網址含帳密")
    if u.netloc != HOST or u.hostname != HOST:
        raise Stop(f"白名單：主機不符或帶連接埠（{u.netloc}）")
    try:
        if u.port is not None:
            raise Stop("白名單：非預設連接埠")
    except ValueError:
        raise Stop("白名單：連接埠格式錯誤")
    if u.fragment:
        raise Stop("白名單：網址含片段")
    path = u.path
    if "\\" in path or "%2e" in path.lower() or "%2f" in path.lower():
        raise Stop("白名單：路徑含跳脫字元")
    norm = posixpath.normpath(path)
    if norm != path or "//" in path or "/../" in path + "/" or "/./" in path + "/":
        raise Stop("白名單：路徑未正規化（含 .、.. 或重複斜線）")
    if not path.startswith("/www/zh-tw/"):
        raise Stop("白名單：路徑前綴不是 /www/zh-tw/")
    rel = path + ("?" + u.query if u.query else "")
    if not any(rel in t for t in raw_texts):
        raise Stop("白名單：路徑與查詢參數未原文出現在已存的第 1／2 步原始檔")
    return url


def run(step, url=None, out=None, opener=None):
    raise SystemExit("F22（2026-11-17）：已結案探測的連網功能停用；新的櫃買探測須另寫並經 tpex_guard.open_json 連線")   # F22（Codex 第 4 輪 #1）：無條件停用
    import paths, locks
    out = out or os.path.join(paths.DATA, "tpex_types_probe", "options_probe"); os.makedirs(out, exist_ok=True)
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stop_marker = os.path.join(out, "STOPPED.json")
    result = {"step": step, "run_id": run_id}
    with locks.held(locks.dir_lock(out)):
        if os.path.exists(stop_marker):
            raise Stop("已有停止紀錄（STOPPED.json），整次作業已終止，拒絕執行後續步驟")
        man_path = os.path.join(out, "manifest.jsonl")
        done = [json.loads(l) for l in open(man_path, encoding="utf-8")] if os.path.exists(man_path) else []
        B = Budget(os.path.join(out, "request_budget_ledger.json"))
        try:
            if step in (1, 2):
                if any(r["step"] == step for r in done):
                    raise UsageError(f"第 {step} 步已完成，不重複請求")
                if step == 2 and not any(r["step"] == 1 for r in done):
                    raise UsageError("第 2 步須在第 1 步完成後執行")
                target = STEP_URL[step]
            elif step == 3:
                if any(r["step"] == 3 for r in done):
                    raise UsageError("第 3 步已完成，不重複請求")
                raws = []
                for r in done:
                    if r["step"] in (1, 2):
                        with gzip.open(os.path.join(out, r["file"]), "rb") as f:
                            raws.append(f.read().decode("utf-8", "replace"))
                if not raws:
                    raise UsageError("第 3 步須有已存的第 1／2 步原始檔")
                target = check_step3_url(url or "", raws)
            else:
                raise UsageError("步驟只能是 1、2、3")
            body, ctype = get(B, target, opener)
            if body is None:
                result["state"] = "failed"
            else:
                kind = KIND[step]
                fn = f"step{step}_{kind}__{run_id}.{EXT[kind]}.gz"   # 原始回應先存檔，再驗證
                with gzip.open(os.path.join(out, fn), "wb") as f:
                    f.write(body)
                rec = {"run_id": run_id, "step": step, "url": target, "file": fn, "bytes": len(body), "content_type": ctype,
                       "sha256": hashlib.sha256(body).hexdigest(), "seq": B.total, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
                validate(kind, body, ctype)
                with open(man_path, "a", encoding="utf-8") as m:
                    m.write(json.dumps(rec, ensure_ascii=False) + "\n")
                result.update(state="ok", file=fn, bytes=len(body), sha256=rec["sha256"])
        except Stop as e:
            result.update(state="stopped", reason=str(e))
            json.dump({"run_id": run_id, "step": step, "reason": str(e), "url": url, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat()},
                      open(stop_marker, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        finally:
            result["requests_total"] = B.total
            prev = os.path.join(out, "request_log.json")
            old = json.load(open(prev, encoding="utf-8")) if os.path.exists(prev) else []
            json.dump(old + B.log, open(prev, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return result


if __name__ == "__main__":
    sys.exit("F22（2026-11-17）：F12-e 已結案並停用（STOPPED.json）。新的櫃買探測須另寫並經 tpex_guard.open_json 連線。")
    ap = argparse.ArgumentParser(); ap.add_argument("--step", type=int, required=True); ap.add_argument("--url")
    a = ap.parse_args()
    print(json.dumps(run(a.step, a.url), ensure_ascii=False))
