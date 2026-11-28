"""data.gov.tw 連線守門（F24C 階段 1a，2026-11-18；依 docs/research/F24C_STAGE1_SCOPE_20261118.md 第 3 版）。
第 2 版：依 Codex 程式審查第 1 輪（codex/codex_20261118_f24c_s1a_code_v1_*）改寫。
與 tpex_guard 完全分開：不讀、不改、不解除 tpex_guard 的停止紀錄。

連線用 http.client 分階段進行，才能精確區分「尚未收到狀態列」：
  A. DNS＋TCP 連線（socket.create_connection）：DNS 解析失敗、連線被拒、連線逾時 → 暫時失敗；其他錯誤 → 狀態未知。
  B. TLS 交握：任何失敗 → 狀態未知（持久停止）。
  C. 送出請求、D. 等待狀態列與標頭、E. 讀內文：任何失敗 → 狀態未知（持久停止）。
不使用 urllib：天然不跟隨重新導向、不讀環境代理、不帶 cookie。

判定優先順序（範圍文件 §6）：
  1. 封鎖訊號（401／403／429、cf-mitigated＝challenge、驗證／拒絕頁、Location 指向封鎖主機）→ 持久停止。
     內文不完整時，若已讀到的部分含拒絕／驗證字樣，以封鎖為原因。
  2. 已收到狀態列或標頭後的讀取中斷、不完整、無法判定、超過上限、無法解碼、壓縮異常（含串接或尾隨資料）→ 持久停止（狀態未知）。
  3. R1（strict=True）任何失敗、任何非 2xx、內容驗證失敗 → 在同一把鎖內持久停止。
  4. 暫時失敗＝階段 A 的 DNS／連線被拒／連線逾時，或完整讀取且無封鎖訊號的 5xx → 累計；連續 3 次停止本程式。
  5. 其他（含 404 等其他 4xx、1xx、無法歸類的例外）→ 狀態未知，持久停止。

2xx 封鎖頁辨識（不靠全頁任意子字串）：
  - 驗證機制特有的標記（challenge-platform、cf_chl、/cdn-cgi/challenge、g-recaptcha、hcaptcha 等）出現在任何位置 → 封鎖。
  - <title> 含拒絕／驗證字樣 → 封鎖。
  - 可見文字短（< 1,500 字元）且含拒絕／驗證字樣（含 Access denied、Forbidden、Too many requests、拒絕存取）→ 封鎖。
  - 長篇說明頁只是提到 rate limit、403、captcha 等字 → 不據以停止。
其他規則：停止紀錄兩處；任一存在即不送；送出前確認兩處可寫；「檢查→預檢→間隔→記錄預定→送出→讀取→判定→記錄結果→寫停止紀錄」
全部在同一把跨程序鎖內；Blocked／Stop 繼承 BaseException；UA 逐字；Accept-Encoding: identity；單一回應 5,242,880 位元組（讀取時即限制，
壓縮前後皆限）；請求間隔 ≥ 3 秒；只允許 https、443、GET、主機精確等於 data.gov.tw、無查詢參數、路徑不得含編碼或別名字元。"""
import os, re, json, time, html, datetime, contextlib, socket, ssl, zlib, hashlib, http.client, urllib.parse
import paths, locks

UA = "taiwan-signal-research/1.0 (personal research; low rate)"
ALLOWED_HOST = "data.gov.tw"
BLOCKED_SUFFIX = "tpex.org.tw"
MAX_BYTES = 5_242_880
MIN_INTERVAL = 3.0
MAX_CONSEC_FAIL = 3
EXIT_BLOCKED = 3
LOCK_WAIT = 300.0
CONNECT_TIMEOUT = 30.0
IO_TIMEOUT = 60.0
SHORT_PAGE = 1500
FIXED_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "taiwan-signal", "_guard")
GUARDS = [os.path.join(paths.DATA, "_guard", "datagov_blocked.json"), os.path.join(FIXED_DIR, "datagov_blocked.json")]
REQ_LOCK = os.path.join(FIXED_DIR, "datagov_request.lock")
BLOCK_MARK = ("captcha", "驗證碼", "存取被拒", "拒絕存取", "access denied", "forbidden", "too many requests", "rate limit",
              "just a moment", "cf-challenge", "challenge-platform", "attention required", "request rejected", "verify you are human",
              "cf_chl", "請求過多", "存取遭拒", "blocked")
# 只收 Cloudflare 驗證頁專有標記。recaptcha／hcaptcha／turnstile 也常見於一般網站的表單（例如意見回饋），
# 若列入「出現即停」會誤判正常首頁；這類頁面仍由「標題含驗證字樣」或「短頁含驗證字樣」規則把關。
STRONG_MARK = ("challenge-platform", "cf_chl", "__cf_chl", "/cdn-cgi/challenge", "cf-challenge", "challenges.cloudflare.com")

# 測試掛鉤：正式執行時必須維持 None／True（f24c_stage1a 執行前會核對）。
_TARGET = None       # (host, port)：改連的位址（只換目的地，其餘流程相同）
_TLS = True
_create_connection = socket.create_connection
_ctx_factory = ssl.create_default_context   # 測試掛鉤：正式執行必須是 ssl.create_default_context

_consec = 0
_last_send = 0.0      # 上一個 GET 實際送出的時刻（間隔以此為準）
_last_connect = 0.0   # 上一次開始連線的時刻（連線嘗試也間隔 ≥ 3 秒）
_clock = time.monotonic
_sleep = time.sleep


class Blocked(BaseException):
    """封鎖或狀態未知：已寫（或嘗試寫）停止紀錄；不得被一般例外處理攔下。"""


class Stop(BaseException):
    """停止本程式（不寫停止紀錄）。"""


class TempFailure(Exception):
    """暫時失敗（已計數）；呼叫端可在額度內重試。"""


class _TripSig(Exception):
    def __init__(self, reason):
        super().__init__(reason); self.reason = reason


class _TempSig(Exception):
    def __init__(self, reason):
        super().__init__(reason); self.reason = reason


def _now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def is_blocked_host(host):
    h = (host or "").lower().rstrip(".")
    return h == BLOCKED_SUFFIX or h.endswith("." + BLOCKED_SUFFIX)


_BAD_PATH = re.compile(r"(%|\\|//|;|/\.\.?(/|$))")


def check_common(url):
    """§2 共同條件（不送請求）。回傳 (是否通過, 原因, 正規網址)。路徑含百分比編碼、反斜線、//、;、點路徑者一律拒絕（防別名）。"""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
        host = (u.hostname or "").lower()
    except ValueError as e:
        return False, f"網址無法解析：{e}", None
    if is_blocked_host(host):
        return False, "封鎖主機", None
    if u.scheme.lower() != "https":
        return False, "非 HTTPS", None
    if port not in (None, 443):
        return False, f"連接埠 {port} 非 443", None
    if host != ALLOWED_HOST:
        return False, f"主機 {host} 不在白名單", None
    if u.username or u.password:
        return False, "網址含帳密", None
    if u.query:
        return False, "含查詢參數", None
    path = u.path or "/"
    if _BAD_PATH.search(path) or any(ord(c) < 0x21 or ord(c) > 0x7e for c in path):
        return False, "路徑含編碼、別名或非 ASCII 字元", None
    return True, "通過", urllib.parse.urlunsplit(("https", ALLOWED_HOST, path, "", ""))


def check():
    for g in GUARDS:
        if os.path.exists(g):
            raise Blocked(f"data.gov.tw 停止紀錄存在（{g}），不送任何請求；須使用者確認後以 datagov_guard_release.py 解除")


def trip(reason, url):
    rec = {"reason": reason, "url": url, "utc": _now(), "pid": os.getpid()}
    errs = []
    for g in GUARDS:
        try:
            os.makedirs(os.path.dirname(g), exist_ok=True)
            tmp = g + f".{os.getpid()}.part"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
            os.replace(tmp, g)
        except Exception as e:
            errs.append(f"{g}：{type(e).__name__}")
    raise Blocked(f"{reason}：{url}" + (f"（停止紀錄寫入失敗：{'；'.join(errs)}）" if errs else "（已寫停止紀錄）"))


def preflight():
    for gpath in GUARDS:
        d = os.path.dirname(gpath)
        try:
            os.makedirs(d, exist_ok=True)
            probe = os.path.join(d, f".writable.{os.getpid()}")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
        except Exception as e:
            raise Stop(f"停止紀錄位置不可寫（{d}：{type(e).__name__}），為確保封鎖時能持久停止，不送請求")


@contextlib.contextmanager
def request_lock():
    end = time.time() + LOCK_WAIT
    while True:
        tok = locks.try_acquire(REQ_LOCK)
        if tok:
            break
        if time.time() >= end:
            raise Stop(f"{LOCK_WAIT:.0f} 秒內拿不到 data.gov.tw 請求鎖，停止")
        time.sleep(0.5)
    try:
        yield
    finally:
        locks.release(REQ_LOCK, tok)


def _temp(what):
    global _consec
    _consec += 1
    if _consec >= MAX_CONSEC_FAIL:
        raise Stop(f"連續 {_consec} 次暫時失敗（最後：{what}），停止本程式")
    raise TempFailure(what)


def _pace_connect():
    global _last_connect
    wait = _last_connect + MIN_INTERVAL - _clock()
    if _last_connect and wait > 0:
        _sleep(wait)
    _last_connect = _clock()


def _wait_send():
    """等到距上一個 GET「送出完成」至少 MIN_INTERVAL。只等待、不更新基準；基準在送出完成後由 _mark_sent 更新。"""
    wait = _last_send + MIN_INTERVAL - _clock()
    if _last_send and wait > 0:
        _sleep(wait)


def _mark_sent():
    global _last_send
    _last_send = _clock()


def _has(text, marks):
    low = text.lower()
    return any(m in low for m in marks)


def _charset(headers):
    ct = headers.get("content-type", "") or ""
    m = re.search(r"charset\s*=\s*\"?([A-Za-z0-9_.:-]+)", ct, re.I)
    return m.group(1) if m else None


def _visible(txt):
    """可見文字：去 script／style 與標籤後，解碼 HTML 字元參照（&#32;、&amp; 等）。"""
    t = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", txt)
    t = re.sub(r"(?s)<[^>]*>", " ", t)
    return " ".join(html.unescape(t).split())


def _title(txt):
    m = re.search(r"(?is)<title[^>]*>(.*?)</title\s*>", txt)
    return " ".join(html.unescape(m.group(1)).split()) if m else ""


def _marks_in(txt):
    """原文或解碼字元參照後的文字，任一含拒絕／驗證字樣即為真。"""
    return _has(txt, BLOCK_MARK) or _has(txt, STRONG_MARK) or _has(html.unescape(txt), BLOCK_MARK)


def is_block_page_2xx(txt):
    """2xx 封鎖頁辨識：特有標記任何位置、標題含拒絕字樣、或短頁含拒絕字樣。回傳原因或 None。"""
    if _has(txt, STRONG_MARK):
        return "驗證機制特有標記"
    if _has(_title(txt), BLOCK_MARK):
        return "頁面標題含拒絕或驗證字樣"
    vis = _visible(txt)
    if len(vis) < SHORT_PAGE and _has(vis, BLOCK_MARK):
        return "短頁含拒絕或驗證字樣"
    return None


CHUNK = 65536


def _read_limited(resp):
    """分段讀內文，讀取時即限制；中斷或逾時時保留已讀內容。回傳 (raw, 是否完整, 問題描述)。"""
    buf = bytearray()
    try:
        while True:
            part = resp.read1(min(CHUNK, MAX_BYTES + 1 - len(buf)))   # read1：有多少先拿多少，逾時時少丟資料
            if not part:
                break
            buf += part
            if len(buf) > MAX_BYTES:
                return bytes(buf), False, f"超過 {MAX_BYTES} 位元組上限"
    except http.client.IncompleteRead as e:
        return bytes(buf) + (e.partial or b""), False, "讀取中斷（內容不完整）"
    except Exception as e:
        return bytes(buf), False, f"讀取失敗（{type(e).__name__}）"
    raw = bytes(buf)
    cl = resp.getheader("Content-Length")
    if cl is not None:
        try:
            if int(cl) != len(raw):
                return raw, False, f"Content-Length {cl} 與實際 {len(raw)} 不符"
        except ValueError:
            return raw, False, f"Content-Length 無法解析（{cl!r}）"
    return raw, True, None


ZCHUNK = 16384


def _decompress(raw, enc):
    """回傳 (body, 問題, 已解出部分)。分段解壓，任何問題都保留已解出的內容（最多上限）供辨識拒絕原因。
    只接受單一 gzip／deflate 串流；串接、尾隨資料、不完整、超限、解壓錯誤皆為問題。"""
    enc = (enc or "").strip().lower()
    if enc in ("", "identity"):
        return raw, None, raw
    if enc not in ("gzip", "x-gzip", "deflate"):
        return None, f"未知的內容壓縮方式 {enc!r}", b""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS if "gzip" in enc else zlib.MAX_WBITS)
    out = bytearray()
    i = 0
    try:
        while i < len(raw):
            chunk = raw[i:i + ZCHUNK]; i += len(chunk)
            snap = d.copy()   # 本段開始前的解壓器狀態：出錯時用來逐位元組重播，取回錯誤點之前的內容
            try:
                out += d.decompress(chunk, MAX_BYTES + 1 - len(out))
            except zlib.error as e:
                for k in range(len(chunk)):
                    try:
                        out += snap.decompress(chunk[k:k + 1], MAX_BYTES + 1 - len(out))
                    except zlib.error:
                        break
                    if len(out) > MAX_BYTES:
                        break
                return None, f"解壓失敗（{e}）", bytes(out[:MAX_BYTES])
            if len(out) > MAX_BYTES or d.unconsumed_tail:
                return None, f"解壓後超過 {MAX_BYTES} 位元組上限", bytes(out[:MAX_BYTES])
            if d.eof:
                break
        if not d.eof:
            out += d.flush()
            if len(out) > MAX_BYTES:
                return None, f"解壓後超過 {MAX_BYTES} 位元組上限", bytes(out[:MAX_BYTES])
            if not d.eof:
                return None, "壓縮內容不完整", bytes(out)
        if d.unused_data or i < len(raw):
            return None, "壓縮串流後有串接或尾隨資料", bytes(out)
        return bytes(out), None, bytes(out)
    except zlib.error as e:
        return None, f"解壓失敗（{e}）", bytes(out)


def _decode_lenient(data, hdr):
    cs = _charset(hdr) or "utf-8"
    try:
        return data.decode(cs, "replace")
    except LookupError:
        return data.decode("utf-8", "replace")


def _partial_text(raw, hdr):
    """不完整內文的盡力解讀（只用來決定停止原因）：依宣告字集、必要時先解壓已讀部分。"""
    _, _, part = _decompress(raw[:MAX_BYTES], hdr.get("content-encoding"))
    data = part if part else raw[:MAX_BYTES]
    return _decode_lenient(data, hdr) + "\n" + _decode_lenient(raw[:MAX_BYTES], hdr)


def tls_context():
    """data.gov.tw 專用 SSL context：CERT_REQUIRED＋主機名稱驗證（預設值），不安裝全域 opener。"""
    ctx = _ctx_factory()
    if ctx.verify_mode != ssl.CERT_REQUIRED or not ctx.check_hostname:
        raise _TripSig("狀態未知：SSL context 未要求憑證與主機名稱驗證")
    return ctx


def tls_error_info(e, ctx=None):
    """TLS 失敗的診斷資訊（D0-a）：例外類型、verify_code、verify_message、完整字串、OpenSSL 版本、當時 verify_flags。"""
    d = {"type": type(e).__name__, "str": str(e), "openssl": ssl.OPENSSL_VERSION}   # 例外字串全文
    if isinstance(e, ssl.SSLCertVerificationError):
        d["verify_code"] = getattr(e, "verify_code", None)
        d["verify_message"] = getattr(e, "verify_message", None)
    if isinstance(e, ssl.SSLError):
        d["ssl_reason"] = getattr(e, "reason", None); d["ssl_library"] = getattr(e, "library", None)
    if ctx is not None:
        d["verify_flags"] = int(ctx.verify_flags); d["verify_x509_strict"] = bool(ctx.verify_flags & getattr(ssl, "VERIFY_X509_STRICT", 0))
        d["check_hostname"] = ctx.check_hostname; d["verify_mode"] = int(ctx.verify_mode)
    return d


def tls_reason(info_tls):
    if info_tls.get("verify_code") is not None:
        return f"狀態未知：TLS 憑證驗證失敗（verify_code={info_tls['verify_code']}，{info_tls.get('verify_message')}）"
    return f"狀態未知：TLS 交握失敗（{info_tls['type']}：{info_tls['str'][:200]}）"   # 停止原因只取前 200 字；全文在 tls_error


def _exchange(url, info, on_sending=None):
    """實際送出一個 GET。成功回傳 dict(kind=ok|redirect)；封鎖／未知丟 _TripSig；暫時失敗丟 _TempSig。info 隨時補充可記錄的欄位。"""
    u = urllib.parse.urlsplit(url)
    host, port = (_TARGET or (ALLOWED_HOST, 443))
    # A. DNS＋TCP（連線嘗試之間也間隔 ≥ 3 秒）
    _pace_connect()
    try:
        sock = _create_connection((host, port), timeout=CONNECT_TIMEOUT)
    except (socket.gaierror, ConnectionRefusedError, TimeoutError, socket.timeout) as e:
        info["phase"] = "A_connect"
        raise _TempSig(f"連線階段失敗（{type(e).__name__}），尚未送出請求")
    except Exception as e:
        info["phase"] = "A_connect"
        raise _TripSig(f"狀態未知：連線階段無法歸類的失敗（{type(e).__name__}）")
    try:
        # B. TLS
        if _TLS:
            ctx = None
            try:
                ctx = tls_context()
                sock = ctx.wrap_socket(sock, server_hostname=ALLOWED_HOST)
            except _TripSig as t:
                info["phase"] = "B_tls"
                info["tls_error"] = {"type": "UnsafeContext", "str": t.reason, "openssl": ssl.OPENSSL_VERSION}
                raise
            except Exception as e:
                info["phase"] = "B_tls"
                info["tls_error"] = tls_error_info(e, ctx)
                raise _TripSig(tls_reason(info["tls_error"]))
        sock.settimeout(IO_TIMEOUT)
        conn = http.client.HTTPConnection(ALLOWED_HOST, 443, timeout=IO_TIMEOUT)
        conn.sock = sock
        # C. 送出：等待→寫送出前紀錄→（紀錄耗時後）再等待→送出；間隔基準＝上一個 GET 送出完成的時刻
        _wait_send()
        if on_sending:
            on_sending(url)   # 失敗 → Stop（尚未送出任何 HTTP 位元組）
        _wait_send()          # 紀錄寫入若耗時，這裡補足；正常情況不等待
        try:
            _mark_sent()      # 開始送出即設基準（送出失敗也算一次送出嘗試）
            conn.putrequest("GET", u.path or "/", skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", ALLOWED_HOST)
            conn.putheader("User-Agent", UA)
            conn.putheader("Accept", "*/*")
            conn.putheader("Accept-Encoding", "identity")
            conn.putheader("Connection", "close")
            conn.endheaders()
            _mark_sent()      # 送出完成時再更新基準（較晚者，較保守）
            info["sent_utc"] = _now()
        except Exception as e:
            _mark_sent()
            info["phase"] = "C_send"
            raise _TripSig(f"狀態未知：送出請求失敗（{type(e).__name__}）")
        # D. 狀態列與標頭
        try:
            resp = conn.getresponse()
        except Exception as e:
            info["phase"] = "D_status"
            raise _TripSig(f"狀態未知：已送出請求但未取得完整狀態列與標頭（{type(e).__name__}）")
        info["phase"] = "E_body"
        code = resp.status
        hdr = {k.lower(): v for k, v in resp.getheaders()}
        info.update(status=code, headers={k: hdr[k] for k in ("content-type", "content-length", "content-encoding", "location", "cf-mitigated", "server", "date") if k in hdr})
        # E. 內文（先讀，供不完整時判斷原因優先序）
        raw, complete, problem = _read_limited(resp)
        info["raw"] = raw; info["complete"] = complete
        partial_txt = _partial_text(raw, hdr) if not complete else ""
        if code in (401, 403, 429):
            raise _TripSig(f"HTTP {code}")
        if "challenge" in str(hdr.get("cf-mitigated", "")).lower():
            raise _TripSig(f"HTTP {code} 且標頭 cf-mitigated＝challenge")
        loc_abs = None
        if 300 <= code < 400 and hdr.get("location"):
            try:
                loc_abs = urllib.parse.urljoin(url, hdr["location"])
                lh = urllib.parse.urlsplit(loc_abs).hostname
            except Exception:
                raise _TripSig(f"狀態未知：Location 無法解析（{hdr['location']!r}）")
            info["location"] = loc_abs
            if is_blocked_host(lh):
                raise _TripSig(f"重新導向指向封鎖主機（{loc_abs}）")
        if not complete:
            if _marks_in(partial_txt):
                raise _TripSig(f"HTTP {code} 內文不完整，已讀部分含拒絕或驗證內容（{problem}）")
            raise _TripSig(f"狀態未知：{problem}")
        body, prob, part = _decompress(raw, hdr.get("content-encoding"))
        if prob:
            if part and _marks_in(_decode_lenient(part, hdr)):
                raise _TripSig(f"HTTP {code} 壓縮內容異常，已解出部分含拒絕或驗證內容（{prob}）")
            raise _TripSig(f"狀態未知：{prob}")
        info["body"] = body
        cs = _charset(hdr)
        try:
            txt = body.decode(cs or "utf-8")
        except (LookupError, UnicodeDecodeError):
            if _marks_in(body.decode("utf-8", "replace")):
                raise _TripSig(f"HTTP {code} 內容無法解碼且含拒絕或驗證字樣")
            raise _TripSig(f"狀態未知：內容無法以 {cs or 'utf-8'} 解碼")
        if 200 <= code < 300:
            why = is_block_page_2xx(txt)
            if why:
                raise _TripSig(f"HTTP {code} 判定為封鎖頁（{why}）")
            return {"kind": "ok", "status": code, "headers": info["headers"], "raw": raw, "body": body, "text": txt, "location": None}
        if _marks_in(txt):
            raise _TripSig(f"HTTP {code} 回應含拒絕或驗證內容")
        if 300 <= code < 400:
            return {"kind": "redirect", "status": code, "headers": info["headers"], "raw": raw, "body": body, "text": txt, "location": loc_abs}
        if 500 <= code < 600:
            raise _TempSig(f"HTTP {code}（完整讀取、無封鎖訊號）")
        raise _TripSig(f"狀態未知：無法歸類的狀態碼 HTTP {code}")
    finally:
        try:
            sock.close()
        except Exception:
            pass


def fetch(url, before_send, record, strict=False, validate=None, on_sending=None):
    """GET 一個網址（不跟隨重新導向）。全部步驟在同一把跨程序鎖內：
    檢查停止紀錄→可寫確認→預檢→before_send(網址)（扣額度、寫預定列；失敗則不連線）→連線（連線嘗試間隔 ≥ 3 秒）
    →等待 GET 間隔→on_sending(網址)（寫送出前紀錄；失敗則不送）→再等待（補足紀錄耗時）→送出（完成後更新間隔基準、記 sent_utc）
    →讀取→判定→validate(結果)
    →record(info)（寫結果列與保存內容）→必要時寫停止紀錄。
    strict=True（R1）：任何非 ok 結果、暫時失敗、validate 失敗都在鎖內持久停止。
    回傳 ok 或 redirect 結果；暫時失敗丟 TempFailure（已計數）或 Stop（滿 3 次）。"""
    global _consec
    with request_lock():
        check()
        preflight()
        ok, why, clean = check_common(url)
        if not ok:
            if why == "封鎖主機":
                trip("請求目標為封鎖主機（未送出）", url)
            raise Stop(f"預檢不通過（{why}）：{url}")
        before_send(clean)   # 扣額度、寫預定列（連線之前）
        info = {"url": clean, "outcome": None}
        try:
            res = _exchange(clean, info, on_sending)
            if strict and res["kind"] != "ok":
                raise _TripSig(f"R1 失敗：HTTP {res['status']} {res['kind']}（不跟隨）")
            if validate:
                validate(res)
        except _TripSig as t:
            info["outcome"] = "blocked"; info["reason"] = t.reason
            _safe_record(record, info)
            trip(t.reason, clean)
        except _TempSig as t:
            info["outcome"] = "temp_failure"; info["reason"] = t.reason
            _safe_record(record, info)
            if strict:
                trip(f"R1 失敗：{t.reason}", clean)
            _temp(t.reason)
        except (Blocked, Stop):
            raise
        except Exception as e:   # 優先順序第 5 點：無法歸類 → 狀態未知
            info["outcome"] = "blocked"; info["reason"] = f"狀態未知：無法歸類的例外（{type(e).__name__}: {e}）"
            _safe_record(record, info)
            trip(info["reason"], clean)
        info["outcome"] = res["kind"]
        record(info)   # 寫入失敗 → Stop（由 record 丟出）
        _consec = 0
        return res


def _safe_record(record, info):
    try:
        record(info)
    except BaseException:
        pass   # 失敗路徑上記錄失敗不得阻止停止


def main_wrapper(fn):
    import sys
    try:
        rc = fn()
    except Blocked as e:
        print(f"data.gov.tw 持久停止：{e}", flush=True); sys.exit(EXIT_BLOCKED)
    except Stop as e:
        print(f"data.gov.tw 停止本程式：{e}", flush=True); sys.exit(1)
    sys.exit(rc)
