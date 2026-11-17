"""櫃買中心連線共用守門（F22，2026-11-17；Codex F22 第 1 輪必修 #3–#8）。研究資料管線所有櫃買請求都必須經過 open_json()。
規則：
- 封鎖訊號：401／403／429、任何 3xx（不跟隨）、回應標頭 cf-mitigated＝challenge、
  拒絕或驗證內容（HTML 驗證頁、JSON 內拒絕訊息、5xx 搭配驗證頁或驗證標頭）。
  → 寫停止紀錄（兩處）並丟 Blocked。
- Blocked 與 TooManyFailures 繼承 BaseException，一般的 `except Exception` 攔不下來，不會被當成暫時性錯誤重試。
- 停止紀錄寫入失敗也照樣丟 Blocked。各程式主程式遇 Blocked 以結束碼 3 結束，run_daily.ps1 據此跳過其餘櫃買程式。
- 停止紀錄寫在兩處：TS_DATA/_guard 與固定位置 %LOCALAPPDATA%/taiwan-signal/_guard。
  任一存在 → 不送請求。換資料根目錄、還原舊資料都不會解除。
  只有 tpex_guard_release.py 依使用者確認紀錄才可移除，移除時移到 released/ 留存。
- 跨程序共用請求鎖：檢查停止紀錄、確認停止紀錄可寫、送出、讀取、封鎖判定與寫停止紀錄都在同一把鎖內。
- 內文無法完整判定（讀取中斷且無內容、錯誤內文不完整）→ 不當作「已確認無驗證訊號」，停止本程式。
- 每個程序累計：連續 3 次 HTTP 嘗試失敗（逾時、連線中斷、5xx 等）→ 丟 TooManyFailures，停止該程式。不寫停止紀錄。
  不跨程式、不跨排程累計。下次排程會重新計數。
- UA 固定為專案登記研究用 UA（逐字）：taiwan-signal-research/1.0 (personal research; low rate)"""
import os, json, time, datetime, contextlib, urllib.request, urllib.error
import paths, locks, tpex_ssl

UA = "taiwan-signal-research/1.0 (personal research; low rate)"
FIXED_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "taiwan-signal", "_guard")
GUARDS = [os.path.join(paths.DATA, "_guard", "tpex_blocked.json"), os.path.join(FIXED_DIR, "tpex_blocked.json")]
REQ_LOCK = os.path.join(FIXED_DIR, "tpex_request.lock")
LOCK_WAIT = 300.0
BLOCK_MARK = ("captcha", "驗證碼", "存取被拒", "拒絕存取", "access denied", "forbidden", "too many requests", "rate limit",
              "just a moment", "cf-challenge", "challenge-platform", "attention required", "request rejected", "verify you are human")
MAX_CONSEC_FAIL = 3
EXIT_BLOCKED = 3
_consec = 0


class Blocked(BaseException):
    """櫃買拒絕或驗證：不得被一般例外處理攔下重試。"""


class TooManyFailures(BaseException):
    """連續 HTTP 失敗或拿不到請求鎖：停止該程式（不寫停止紀錄）。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=tpex_ssl.CTX), _NoRedirect())


def check():
    for g in GUARDS:
        if os.path.exists(g):
            raise Blocked(f"櫃買停止紀錄存在（{g}），不送任何請求；須使用者確認後以 tpex_guard_release.py 解除")


def trip(reason, url):
    rec = {"reason": reason, "url": url, "utc": datetime.datetime.now(datetime.timezone.utc).isoformat(), "pid": os.getpid()}
    errs = []
    for g in GUARDS:
        try:
            os.makedirs(os.path.dirname(g), exist_ok=True)
            tmp = g + f".{os.getpid()}.part"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=1)
            os.replace(tmp, g)
        except Exception as e:   # 寫入失敗也必須停止
            errs.append(f"{g}：{type(e).__name__}")
    raise Blocked(f"{reason}：{url}" + (f"（停止紀錄寫入失敗：{'；'.join(errs)}）" if errs else "（已寫停止紀錄）"))


@contextlib.contextmanager
def request_lock():
    end = time.time() + LOCK_WAIT
    while True:
        tok = locks.try_acquire(REQ_LOCK)
        if tok:
            break
        if time.time() >= end:
            raise TooManyFailures(f"{LOCK_WAIT:.0f} 秒內拿不到櫃買請求鎖，停止")
        time.sleep(0.5)
    try:
        yield
    finally:
        locks.release(REQ_LOCK, tok)


def _failed(what):
    global _consec
    _consec += 1
    if _consec >= MAX_CONSEC_FAIL:
        raise TooManyFailures(f"連續 {_consec} 次 HTTP 嘗試失敗（最後：{what}），停止")


def _has_mark(text):
    low = text.lower()
    return any(m in low for m in BLOCK_MARK)


def preflight():
    """送出請求前確認兩處停止紀錄都可寫（Codex F22 第 2 輪 #5）：任一處不可寫 → 不送請求。"""
    for gpath in GUARDS:
        d = os.path.dirname(gpath)
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, f".writable.{os.getpid()}")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
        except Exception as e:
            raise TooManyFailures(f"停止紀錄位置不可寫（{d}：{type(e).__name__}），為確保封鎖時能持久停止，不送請求")


MAX_BODY = 64 * 1024 * 1024   # 歷史最大單一回應遠小於此；超過即停止


def _read_all(fp, headers=None):
    """讀完整內文；回傳 (bytes, 是否完整)。（Codex F22 第 3 輪 #1）
    - 用不帶長度的 read()：http.client 在宣告長度未讀滿或分塊中斷時會丟 IncompleteRead（帶長度的 read(n) 不會）。
    - 另以 Content-Length 核對實際位元組數；不符即視為不完整。
    - 讀取中斷時回傳已取得的部分。"""
    import http.client
    try:
        body = fp.read()
    except http.client.IncompleteRead as e:
        return (e.partial or b""), False
    except Exception:
        return b"", False
    body = body or b""
    cl = headers.get("Content-Length") if headers is not None else None
    if cl is not None:
        try:
            if int(cl) != len(body):
                return body, False
        except ValueError:
            return body, False
    return body, True


def _judge_partial(part, url, where):
    """內文不完整：有驗證／HTML 跡象 → 封鎖；JSON 開頭 → 交回呼叫端當暫時性錯誤；
    其他（空白或不明內容）→ 無法判定，停止本程式（不視為已確認無驗證訊號）。"""
    head = part[:4096].decode("utf-8", "replace").lstrip()
    if head.startswith("<") or _has_mark(part.decode("utf-8", "replace")):
        trip(f"{where}：不完整內文含 HTML 或驗證內容", url)
    if not head.startswith(("{", "[")):
        raise TooManyFailures(f"{where}：內文讀取不完整且不是 JSON 開頭（{'空白' if not head else '不明內容'}），無法判定是否為驗證回應，停止本程式")


def _judge_json_body(body, url):
    head = body[:4096].decode("utf-8", "replace").lstrip()
    txt = body.decode("utf-8", "replace")
    if not head.startswith(("{", "[")):
        if head.startswith("<") or _has_mark(txt):
            trip("JSON 端點回傳 HTML 或驗證內容", url)
        return
    try:
        js = json.loads(txt)
    except ValueError:
        if _has_mark(txt):
            trip("回應不是合法 JSON 且含驗證或拒絕內容", url)
        return
    if isinstance(js, dict):
        # 控制欄位＝資料列以外的一切（tables／data 只有在是清單時才視為資料）；不論 stat 是否為 ok 都檢查（第 2 輪 #3）
        ctrl = {k: v for k, v in js.items() if not (k in ("tables", "data") and isinstance(v, list))}
        for tab in js.get("tables") if isinstance(js.get("tables"), list) else []:
            if isinstance(tab, dict):
                ctrl.setdefault("_tables_meta", []).append({k: v for k, v in tab.items() if not (k == "data" and isinstance(v, list))})
            else:
                ctrl.setdefault("_tables_meta", []).append(tab)
        if _has_mark(json.dumps(ctrl, ensure_ascii=False)):
            trip(f"JSON 回應的控制欄位含拒絕或驗證訊息（stat={js.get('stat')!r}）", url)
        if str(js.get("stat", "")).lower() not in ("ok", "") and _has_mark(txt):
            trip(f"JSON 回應 stat={js.get('stat')!r} 且內文含拒絕或驗證訊息", url)
    elif _has_mark(txt):   # 陣列等其他結構：整份檢查
        trip("JSON 陣列回應含拒絕或驗證訊息", url)


def _inspect_error(e, url):
    code = e.code
    if code in (401, 403, 429) or 300 <= code < 400:
        trip(f"HTTP {code}", url)
    hdr = e.headers
    if hdr is not None and "challenge" in str(hdr.get("cf-mitigated", "")).lower():
        trip(f"HTTP {code} 且標頭 cf-mitigated＝challenge", url)
    if e.fp is None:
        raise TooManyFailures(f"HTTP {code} 沒有可讀內文，無法判定是否為驗證回應，停止本程式")
    body, complete = _read_all(e, hdr)
    if _has_mark(body.decode("utf-8", "replace")):
        trip(f"HTTP {code} 回應含驗證或拒絕內容", url)
    if not complete:
        raise TooManyFailures(f"HTTP {code} 內文讀取不完整（含宣告長度不符），無法判定是否為驗證回應，停止本程式")
    if not body.strip():
        raise TooManyFailures(f"HTTP {code} 內文為空，無法判定是否為驗證回應，停止本程式")
    if len(body) > MAX_BODY:
        raise TooManyFailures(f"HTTP {code} 內文超過 {MAX_BODY} bytes，無法完整判定，停止本程式")


def open_json(url, opener=None):
    """GET 一個櫃買 JSON 端點。檢查停止紀錄、可寫性、送出、讀取、封鎖判定、寫停止紀錄全部在同一把跨程序請求鎖內（第 2 輪 #1）。
    封鎖訊號 → trip（Blocked）；暫時性錯誤照常丟出（計入連續失敗）；無法判定 → TooManyFailures；成功回傳原始位元組。"""
    global _consec
    with request_lock():
        check()
        preflight()
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            r = (opener or OPENER).open(req, timeout=60)
        except urllib.error.HTTPError as e:
            _inspect_error(e, url)
            _failed(f"HTTP {e.code}")
            raise
        except (Blocked, TooManyFailures):
            raise
        except Exception as e:
            _failed(type(e).__name__)
            raise
        with r:
            hdr = getattr(r, "headers", None)
            if hdr is not None and "challenge" in str(hdr.get("cf-mitigated", "")).lower():   # 先看標頭再讀內文
                trip("回應標頭 cf-mitigated＝challenge", url)
            body, complete = _read_all(r, hdr)
        if not complete:
            _judge_partial(body, url, "回應")
            _failed("內文讀取中斷")
            raise ConnectionError("回應內文讀取中斷（不完整內文為 JSON 開頭，視為暫時性錯誤）")
        if len(body) > MAX_BODY:
            raise TooManyFailures(f"回應超過 {MAX_BODY} bytes，超出預期，停止本程式")
        _judge_json_body(body, url)
        _consec = 0
        return body


def main_wrapper(fn):
    """主程式外層：Blocked → 結束碼 3（run_daily.ps1 據此跳過其餘櫃買程式）；TooManyFailures → 結束碼 1。"""
    import sys
    try:
        rc = fn()
    except Blocked as e:
        print(f"櫃買封鎖停止：{e}", flush=True); sys.exit(EXIT_BLOCKED)
    except TooManyFailures as e:
        print(f"櫃買連線失敗停止：{e}", flush=True); sys.exit(1)
    sys.exit(rc)
