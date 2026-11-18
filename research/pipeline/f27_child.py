"""F27 階段 0 的單次請求子程序（docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md §3.1）。
由 f27_probe.py 以 `python -I f27_child.py <工作資料夾>` 啟動；不可單獨使用。
- 啟動後**只等待**標準輸入的放行記號「GO <一次性記號> <截止單調時刻>」（截止後不得再啟動解析後連線或送出請求）；收到前不匯入網路模組、不做 DNS 或連線。標準輸入關閉或 10 秒未放行 → 自行結束。
- **放行驗證**：全域未結案檔（固定控制目錄）必須有一筆 in_flight 保留，其 child_pid＝本程序 PID、token_sha256＝記號雜湊；
  固定目錄的停止紀錄不得存在。否則不連線、自行結束（防止直接啟動本程式繞過核准、額度與停送）。
- **正式連線固定**：https、www.twse.com.tw、443、CERT_REQUIRED＋主機名驗證（只清除 VERIFY_X509_STRICT）；job.json 只提供路徑（自驗）、
  UA、讀取上限與逾時；主機、埠、協定一律不讀 job.json。測試替身另在 tests/ 下。
- **即時交付**（標準輸出管道，一行一則）：第一次解析（DNS）**結束後**「NET <單調時間>」（≥ 實際解析開始；子程序在解析入口自行等到保留紀錄的 not_before_mono）；收到狀態列與標頭後先送「RESP」、再送「HEAD <JSON>」，然後才寫檔。
- TLS 交握後、送出請求前記錄 TLS 資訊與對方憑證鏈；本文邊收邊寫 body.part，讀取量 ≤ 上限＋1；有 Content-Length 時核對讀足。"""
import math, sys, os, json, re, threading, time, hashlib

HOST = "www.twse.com.tw"
PORT = 443
GO_WAIT = 10.0
_BAD_PATH = re.compile(r"(\\|//|;|/\.\.?(/|$))")
FOLDERID_PROGRAMDATA = "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97"   # 整台電腦共用（不隨 Windows 帳號改變）
FOLDERID_LOCALAPPDATA = "F1B32785-6FBA-4FCF-9D55-7B8E7F157091"   # 每個帳號各自一份（僅供診斷，不作控制目錄）


def known_folder(folder_id):
    """以 Windows 已知資料夾 API（SHGetKnownFolderPath）取得資料夾；不讀環境變數。"""
    import ctypes, uuid
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]
    g = GUID.from_buffer_copy(uuid.UUID(folder_id).bytes_le)
    shell32 = ctypes.WinDLL("shell32"); ole32 = ctypes.WinDLL("ole32")
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    p = ctypes.c_void_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p))
    try:
        if hr != 0 or not p.value:
            raise OSError(f"SHGetKnownFolderPath 失敗（{hr}）")
        return ctypes.wstring_at(p.value)
    finally:
        if p.value:
            ole32.CoTaskMemFree(p)


def local_appdata():
    return known_folder(FOLDERID_LOCALAPPDATA)


def control_root():
    """F27 固定控制根目錄＝<ProgramData 已知資料夾>\\taiwan-signal：**整台電腦共用一份**控制狀態與請求鎖
    （換 Windows 帳號也看得到前次的停止紀錄、未結案保留與核准；其他帳號依 ProgramData 預設權限不能改寫建立者的檔案 →
    無法取得請求鎖或寫入 → 拒送）。環境變數 PROGRAMDATA 若有設定且與已知資料夾不一致 → 拒絕；不退回任何其他目錄。"""
    base = known_folder(FOLDERID_PROGRAMDATA)
    env = os.environ.get("PROGRAMDATA")
    if env is not None and os.path.normcase(os.path.abspath(env)) != os.path.normcase(os.path.abspath(base)):
        raise RuntimeError("PROGRAMDATA 環境變數與系統已知資料夾不一致")
    return os.path.join(base, "taiwan-signal")
TEST_DROP_HEAD = False          # 只有測試替身會設為 True（模擬標頭交付失敗）
TEST_FAIL_BODY_WRITE = False    # 只有測試替身會設為 True（模擬本機暫存本文寫入失敗）
TEST_FAIL_BODY_CLOSE = False    # 只有測試替身會設為 True（模擬本文檔關閉失敗）
TEST_AFTER_TCP_DELAY = 0.0      # 只有測試替身會設定（TCP 連上後延遲：模擬跨截止）
TEST_SEND_DELAY = 0.0           # 只有測試替身會設定（送出入口檢查通過後、實際送出前延遲：驗證殘餘窗口由主程序終止約束）
TEST_AFTER_SEND_DELAY = 0.0     # 只有測試替身會設定（送出返回後、開始讀標頭前延遲：模擬跨截止）
TEST_BODY_READ_DELAY = 0.0      # 只有測試替身會設定（讀完第一段本文後延遲：模擬跨截止）
TEST_TCP_LOG_DELAY = 0.0        # 只有測試替身會設定（TCP 連線紀錄寫入時延遲：模擬寫檔跨過截止）
TEST_AFTER_CUT = {}             # 只有測試替身會設定（{步驟: 秒}：該步驟的截止檢查通過後延遲，模擬檢查後被暫停）
TEST_ALLOW_LOOPBACK = False     # 只有測試替身會設為 True（本機假伺服器在 127.0.0.1；正式一律要求公網位址）


class NonGlobalAddress(Exception):
    """解析結果不是公網位址（本機、私有、保留網段等）：不連線、停送。"""


class LocalWriteError(Exception):
    """本機暫存寫入失敗（與網路讀取失敗分開分類：主程序一律停送）。"""
# 封鎖頁標記（主程序 f27_probe 由此匯入，單一來源）：本文任何位置出現即判封鎖
BLOCK_MARK = ("captcha", "驗證碼", "存取被拒", "拒絕存取", "access denied", "too many requests", "rate limit", "just a moment",
              "attention required", "request rejected", "verify you are human", "請求過多", "存取遭拒")
STRONG_MARK = ("challenge-platform", "cf_chl", "__cf_chl", "/cdn-cgi/challenge", "cf-challenge", "challenges.cloudflare.com")
_MARK_BYTES_UTF8 = tuple(m.encode("utf-8") for m in BLOCK_MARK + STRONG_MARK)   # 比對前本文轉小寫（UTF-8 中文位元組皆 ≥0x80，不受影響）
_MARK_BYTES_BIG5 = tuple(m.encode("big5") for m in BLOCK_MARK if any(ord(c) > 127 for c in m))   # 中文標記的 Big5 版本：以**原始位元組**比對
# （Big5 第二位元組可能落在 0x41–0x5A〔英文大寫範圍〕，轉小寫會破壞字元，故不得先轉小寫）
_MARK_BYTES = _MARK_BYTES_UTF8 + _MARK_BYTES_BIG5
_TAIL = max(len(m) for m in _MARK_BYTES)


def _atomic(path, obj):
    if TEST_DROP_HEAD and path.endswith("head.json"):
        raise OSError("測試注入：標頭寫檔失敗")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def _say(line):
    sys.stdout.write(line + "\n"); sys.stdout.flush()


class DeadlineError(Exception):
    """已過主程序指定的截止時刻：不得再啟動新的網路步驟（解析後連線、送出請求）。"""


def wait_go():
    """回傳 (一次性記號, 截止單調時刻)；未放行或格式不符回傳 None。
    放行記號格式：GO <記號> <截止單調時刻>（系統單調時間；由主程序在放行時算出）。"""
    got = {}

    def rd():
        try:
            got["line"] = sys.stdin.readline()
        except Exception:
            got["line"] = ""
    t = threading.Thread(target=rd, daemon=True); t.start(); t.join(GO_WAIT)
    parts = got.get("line", "").strip().split(" ")
    if len(parts) != 3 or parts[0] != "GO" or len(parts[1]) < 32:
        return None
    try:
        cutoff = float(parts[2])
    except ValueError:
        return None
    if not math.isfinite(cutoff):
        return None
    return parts[1], cutoff


def authorized(token, ctl=None):
    try:
        ctl = ctl or os.path.join(control_root(), "_guard")
        if os.path.exists(os.path.join(ctl, "f27_blocked.json")):
            return False
        items = json.load(open(os.path.join(ctl, "f27", "inflight.json"), encoding="utf-8"))["items"]
    except Exception:
        return False
    ts = hashlib.sha256(token.encode()).hexdigest()
    hit = [x for x in items if x.get("state") == "in_flight" and x.get("child_pid") == os.getpid() and x.get("token_sha256") == ts]
    return hit[0] if len(hit) == 1 else None


def path_ok(p):
    return isinstance(p, str) and p.startswith("/") and not _BAD_PATH.search(p.split("?", 1)[0]) and all(0x21 <= ord(c) <= 0x7e for c in p)


def make_ctx(cafile=None):
    import ssl
    ctx = ssl.create_default_context(cafile=cafile)
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)   # 只在本程序的專用 context（§3.2）
    if ctx.verify_mode != ssl.CERT_REQUIRED or not ctx.check_hostname:
        raise RuntimeError("TLS context 未要求憑證與主機名驗證")
    return ctx


def prod_conn(timeout):
    import http.client
    return http.client.HTTPSConnection(HOST, PORT, timeout=timeout, context=make_ctx())


def _tls_info(conn):
    s = conn.sock
    if s is None or not hasattr(s, "version"):
        return {"tls": False}
    info = {"tls": True, "version": s.version(), "cipher": list(s.cipher() or [])}
    pc = s.getpeercert() or {}
    info.update(subject=pc.get("subject"), issuer=pc.get("issuer"), notBefore=pc.get("notBefore"), notAfter=pc.get("notAfter"),
                subjectAltName=pc.get("subjectAltName"))
    chain = []
    try:
        for c in (s.get_verified_chain() or []):
            der = c if isinstance(c, (bytes, bytearray)) else c.public_bytes()
            chain.append(hashlib.sha256(der).hexdigest())
    except Exception as e:
        info["chain_error"] = type(e).__name__
    info["verified_chain_sha256"] = chain
    return info


def _local(fn):
    """本機紀錄寫入：任何 OSError 一律轉為 LocalWriteError（主程序停送）。"""
    try:
        return fn()
    except OSError as e:
        raise LocalWriteError(f"{type(e).__name__}: {e}")


def run(wd, conn_factory, not_before=None, cutoff=None):
    """放行且驗證通過後呼叫。conn_factory(timeout) 回傳尚未連線的 HTTP(S)Connection。
    not_before：保留紀錄中的最早解析時刻（系統單調時間）；子程序在呼叫底層解析器前自行等到此刻（節流由子程序在解析入口強制）。
    第一次解析**結束後**才回報「NET <單調時間>」：回報值 ≥ 實際解析開始，主程序以它＋節流秒數作為下一次的 not_before。
    cutoff：主程序給的截止單調時刻。每個網路步驟的入口（解析前、解析後、TCP 連線前、TLS 交握前、實際送出前、開始讀回應標頭前、
    每次開始讀本文前）各檢查一次（只依**檢查當下**的單調時鐘），
    已過即中止、不啟動該步驟（不依賴主程序及時終止）；每次檢查後把 socket 逾時設為 min(原逾時設定〔正式 30 秒〕, 當下剩餘時間)，
    下限 1 毫秒。HTTP 讀取（getresponse／read1）時作用於每一次底層讀取，不是整個 HTTP 呼叫的共用絕對截止；
    TCP 連線、TLS 交握、sendall 則是該次整個操作的逾時上限。
    每次嘗試只解析 IPv4、只連**第一個位址一次**（不做多位址回退：一次嘗試＝至多一次 TCP 連線）。
    保證邊界：檢查只依檢查當下的單調時鐘保證「已過截止就不開始該呼叫」；一次 getresponse()／read1() 內的多次底層讀取不逐次檢查；
    每個 API 呼叫入口（解析、TCP、TLS、送出、getresponse、read1）前有兩次時間判斷（入口檢查；解析為緊接呼叫的最後判斷，
    其餘為設定逾時時的剩餘時間計算——已耗盡即中止）；最後一次判斷到 API 呼叫（含 settimeout 內部設定 socket 模式）之間
    仍有排程窗口，作業系統搶占沒有文件保證的延遲上限：若子程序恰在此被暫停，該步驟仍可能在截止後發生（使用者層程式無法消除）——
    此殘餘窗口由主程序的 terminate／kill（Job Object）約束，且該次已計入額度。"""
    def _cut(step):
        if cutoff is not None and time.monotonic() >= cutoff:
            raise DeadlineError(step)
        if TEST_AFTER_CUT.get(step):
            time.sleep(TEST_AFTER_CUT[step])

    def _last(step):
        """系統呼叫前的最後一次時間判斷（DNS 用：getaddrinfo 沒有逾時可設，直接判斷）。"""
        if cutoff is not None and time.monotonic() >= cutoff:
            raise DeadlineError(f"{step}:remain")

    def _remain(base, step):
        """設定逾時前的第二次時間判斷（緊接系統呼叫）：剩餘時間已耗盡 → 中止、不呼叫該步驟；
        剩餘為正但不足 1 毫秒 → 以 1 毫秒設定（0 會使 socket 變成非阻塞）。"""
        if cutoff is None:
            return base
        r = cutoff - time.monotonic()
        if r <= 0:
            raise DeadlineError(f"{step}:remain")
        return max(0.001, min(base, r))
    for k in ("SSL_CERT_FILE", "SSL_CERT_DIR"):      # 不讓環境變數加入額外的受信任憑證來源（匯入 ssl 之前清除）
        os.environ.pop(k, None)
    import socket, ssl, http.client, ipaddress
    job = json.load(open(os.path.join(wd, "job.json"), encoding="utf-8"))
    dns_log = os.path.join(wd, "dns_calls.log")
    inner = socket.getaddrinfo

    first = {"v": True}

    def gai(*a, **k):
        def _log():
            with open(dns_log, "a") as f:              # 記錄（驗收用）在等待與解析之前完成
                f.write(f"{a[0]}\n")
        _local(_log)                                   # 寫不成 → LocalWriteError（主程序停送）
        if not first["v"]:
            _cut("before_dns")
            _last("before_dns")                        # 第二次判斷：緊接底層解析呼叫
            r = inner(*a, **k)
            _cut("after_dns")
            return r
        first["v"] = False
        if not_before is not None:
            while time.monotonic() < not_before:
                time.sleep(min(0.05, max(0.0, not_before - time.monotonic())))
        _cut("before_dns")
        _last("before_dns")                            # 第二次判斷：緊接底層解析呼叫
        try:
            r = inner(*a, **k)                         # 底層解析（此呼叫與上面的等待之間沒有其他 I/O）
        finally:
            _say(f"NET {time.monotonic()!r}")
        _cut("after_dns")                              # 解析耗時超過截止 → 不連線
        return r
    socket.getaddrinfo = gai
    stage = "prepare"
    try:
        if not path_ok(job.get("path")):
            raise ValueError("路徑未通過檢查")
        conn = conn_factory(float(job.get("socket_timeout", 30)))
        stage = "connect"
        infos = socket.getaddrinfo(conn.host, conn.port, socket.AF_INET, socket.SOCK_STREAM)   # 經 gai（解析前後檢查截止）
        if not infos:
            raise OSError("解析無 IPv4 位址")
        af, st, pr, _, sa = infos[0]                   # 只連第一個位址一次（不回退到其他位址）
        ip = ipaddress.ip_address(sa[0])
        bad_addr = (not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                    or ip.is_unspecified or ip.is_private)   # is_global 會放過部分多播網段（如 224.0.0.5），另行排除
        if bad_addr and not (TEST_ALLOW_LOOPBACK and ip.is_loopback):
            raise NonGlobalAddress(sa[0])              # 非公網位址：不連線
        def _tcp_log():
            with open(os.path.join(wd, "tcp_connects.log"), "a") as f:
                f.write(f"{sa[0]}:{sa[1]}\n")
            if TEST_TCP_LOG_DELAY:
                time.sleep(TEST_TCP_LOG_DELAY)
        _local(_tcp_log)                               # 連線嘗試紀錄與 socket 準備都在最後一次截止檢查之前
        sock = socket.socket(af, st, pr)
        try:
            _cut("before_tcp")                         # 最後一次檢查：緊接 settimeout 與 connect（之間無 I/O）
            sock.settimeout(_remain(conn.timeout, "before_tcp"))
            sock.connect(sa)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            if TEST_AFTER_TCP_DELAY:
                time.sleep(TEST_AFTER_TCP_DELAY)
            if isinstance(conn, http.client.HTTPSConnection):
                _cut("before_tls")
                sock.settimeout(_remain(conn.timeout, "before_tls"))
                sock = conn._context.wrap_socket(sock, server_hostname=conn.host)   # 交握（憑證與主機名驗證）
        except BaseException:
            sock.close()
            raise
        conn.sock = sock
        real_send = conn.send

        def guarded_send(data):                        # 實際送出（sendall）前最後一道截止檢查
            _cut("before_send")
            if TEST_SEND_DELAY:
                time.sleep(TEST_SEND_DELAY)
            conn.sock.settimeout(_remain(conn.timeout, "before_send"))
            return real_send(data)
        conn.send = guarded_send
        stage = "tls_record"
        _local(lambda: _atomic(os.path.join(wd, "tls.json"), _tls_info(conn)))
        stage = "send"
        conn.putrequest("GET", job["path"], skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", HOST)
        conn.putheader("User-Agent", job["ua"])
        conn.putheader("Accept", job.get("accept", "*/*"))
        conn.putheader("Accept-Encoding", "identity")
        conn.putheader("Connection", "close")
        conn.endheaders()                              # 送出經 guarded_send（入口檢查截止）
        sk = conn.sock                                 # 保留參照（Connection: close 時 conn 會放掉 sock，回應仍用同一 socket）
        if TEST_AFTER_SEND_DELAY:
            time.sleep(TEST_AFTER_SEND_DELAY)
        stage = "await_response"
        _cut("before_response")                        # 截止後不開始讀回應
        sk.settimeout(_remain(conn.timeout, "before_response"))   # 讀標頭以截止前剩餘時間為上限
        resp = conn.getresponse()
        if resp.headers.defects:                       # 標頭有解析缺陷（例如缺冒號的行）：不交付標頭，以無法解析停送
            raise http.client.HTTPException(f"header defects: {[type(d).__name__ for d in resp.headers.defects][:5]}")
        # 訊息框架（RFC 9112 §6.3）：任何框架不明確 → 不交付標頭，以無法解析停送
        cls = resp.headers.get_all("Content-Length") or []
        tes = resp.headers.get_all("Transfer-Encoding") or []
        if tes and cls:
            raise http.client.HTTPException("transfer-encoding and content-length both present")
        if tes:
            # 只接受 http.client 會實際啟用分塊解碼的寫法（單一欄、值不分大小寫恰為 chunked、無任何前後空白）
            if len(tes) != 1 or tes[0].lower() != "chunked":
                raise http.client.HTTPException(f"unsupported transfer-encoding: {tes[:3]!r}")
        cl_val = None
        if cls:
            vals = {v.strip(" \t") for v in ",".join(cls).split(",")}   # 只去除 HTTP 允許的可選空白（SP、HTAB）
            if len(vals) != 1 or not all(re.fullmatch(r"[0-9]{1,15}", v) for v in vals):
                # 非純數字、多個相異值、或超過 15 位（遠大於讀取上限；也避開整數字串轉換上限）→ 框架不明確
                raise http.client.HTTPException(f"invalid content-length: {[v[:20] for v in sorted(vals)[:3]]!r}")
            try:
                cl_val = int(next(iter(vals)))            # 驗證後的唯一長度：本文定界與短讀檢查一律用此值
            except ValueError as e:                       # 理論上不會發生（已限 15 位）；保險起見一律走無法解析停送
                raise http.client.HTTPException(f"content-length conversion: {type(e).__name__}")
        stage = "deliver_head"
        _say("RESP")
        head = {"status": resp.status, "reason": resp.reason, "headers": [[k, v] for k, v in resp.getheaders()], "utc": time.time()}
        if not TEST_DROP_HEAD:
            _say("HEAD " + json.dumps(head, ensure_ascii=True))
        _local(lambda: _atomic(os.path.join(wd, "head.json"), head))
        stage = "body"
        cap = int(job["max_bytes"]); n = 0; over = False; over_length = False
        lim = cap if cl_val is None else min(cap, cl_val)   # 有驗證後長度時，以其定界（不超過讀取上限）
        cl = None if cl_val is None else str(cl_val)
        tail = b""; blocked = False

        def put(f, data):
            try:
                if TEST_FAIL_BODY_WRITE:
                    raise OSError("測試注入：暫存本文寫入失敗")
                f.write(data); f.flush()
            except OSError as e:
                raise LocalWriteError(f"{type(e).__name__}: {e}")
        try:
            f = open(os.path.join(wd, "body.part"), "wb")
        except OSError as e:
            raise LocalWriteError(f"{type(e).__name__}: {e}")
        try:
          while True:
                _cut("before_read")                       # 每次開始讀本文前檢查截止，並重算剩餘時間
                sk.settimeout(_remain(conn.timeout, "before_read"))
                chunk = resp.read1(min(65536, lim + 1 - n))
                if TEST_BODY_READ_DELAY and n == 0:
                    time.sleep(TEST_BODY_READ_DELAY)
                if not chunk:
                    break
                raw_w = tail + chunk                      # 跨讀取區塊也能比對（保留前一塊尾端的原始位元組）
                window = raw_w.lower()
                if any(m in window for m in _MARK_BYTES_UTF8) or any(m in raw_w for m in _MARK_BYTES_BIG5):
                    _say("BLOCK"); blocked = True     # 先回報（早於任何寫入），再盡力保存並停止讀取
                    put(f, chunk[:max(0, cap - n)]); n = min(cap, n + len(chunk))
                    break
                tail = raw_w[-_TAIL:]
                if n + len(chunk) > lim:
                    put(f, chunk[:lim - n]); n = lim
                    if cl_val is not None and lim == cl_val:
                        over_length = True            # 實收超過宣告長度：框架違反，不得視為完整
                    else:
                        over = True
                    break
                put(f, chunk); n += len(chunk)
        finally:
            try:
                if TEST_FAIL_BODY_CLOSE:
                    raise OSError("測試注入：本文檔關閉失敗")
                f.close()
            except OSError as e:
                raise LocalWriteError(f"close: {type(e).__name__}: {e}")
        short = ((not over) and cl_val is not None and n < cl_val) or over_length
        _local(lambda: _atomic(os.path.join(wd, "done.json"), {"bytes": n, "over_cap": over, "content_length": cl, "short_read": short or blocked,
                                                                "blocked": blocked, "over_length": over_length, "utc": time.time()}))
        _say("DONE")                                   # 完成（含本機紀錄都已落盤）的正面確認
    except DeadlineError as e:
        _say("ERR deadline")                           # 截止：未啟動該網路步驟
        try:
            _atomic(os.path.join(wd, "error.json"), {"kind": "deadline", "stage": stage, "step": str(e)})
        except Exception:
            _say("ERR local_write")
    except NonGlobalAddress as e:
        _say("ERR addr")
        try:
            _atomic(os.path.join(wd, "error.json"), {"kind": "addr", "stage": stage, "addr": str(e)})
        except Exception:
            _say("ERR local_write")
    except LocalWriteError as e:
        _say("ERR local_write")                        # 先經管道交付，不依賴 error.json 能否寫入
        try:
            _atomic(os.path.join(wd, "error.json"), {"kind": "local_write", "stage": stage, "msg": str(e)[:300]})
        except Exception:
            pass
    except ssl.SSLCertVerificationError as e:
        _say("ERR tls_verify")
        try:
            _atomic(os.path.join(wd, "error.json"), {"kind": "tls_verify", "stage": stage, "type": type(e).__name__, "msg": str(e)[:300],
                                                      "verify_code": getattr(e, "verify_code", None)})
        except Exception:
            _say("ERR local_write")                    # 錯誤紀錄寫不成也是本機寫入失敗 → 主程序停送
    except Exception as e:
        parse = stage == "await_response" and isinstance(e, http.client.HTTPException) and not isinstance(e, ConnectionError)
        _say("ERR http_parse" if parse else "ERR io")  # 已收到伺服器資料但狀態列／標頭無法解析 → 停送（不當一般網路錯誤重試）
        try:
            _atomic(os.path.join(wd, "error.json"), {"kind": "http_parse" if parse else "io", "stage": stage, "type": type(e).__name__, "msg": str(e)[:300]})
        except Exception:
            _say("ERR local_write")                    # 錯誤紀錄寫不成 → 不得當成可重試的一般網路錯誤


def main():
    if len(sys.argv) != 2:
        os._exit(2)
    wd = sys.argv[1]
    go = wait_go()
    if go is None:
        _atomic(os.path.join(wd, "never_released.json"), {"utc": time.time()})
        os._exit(0)
    token, cutoff = go
    ent = authorized(token)
    if not ent:
        _atomic(os.path.join(wd, "unauthorized.json"), {"utc": time.time()})
        os._exit(0)
    run(wd, prod_conn, ent.get("not_before_mono"), cutoff)


if __name__ == "__main__":
    main()
