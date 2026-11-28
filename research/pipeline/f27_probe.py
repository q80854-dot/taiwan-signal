"""F27 階段 0：證交所官方終止上市名單探測（docs/research/F27_TWSE_DELIST_FETCH_PLAN_20261118.md，規劃第 11 版以後）。
程式第 29 版：依 Codex 程式審查第 1–28 輪與獨立第二審（codex/codex_20261118_f27_code_v1_*～v28_*）修正。
**執行須使用者核准**（一次性核准紀錄 _approvals/f27_stage0.json，status=active，綁定資料根目錄）。一次只做一個網址（必要時含一次重試）。
用法：
  python f27_probe.py status
  python f27_probe.py approve <核准ID> <有效小時數≤168>   （只在使用者於對話中核准階段 0 後執行；於請求鎖內寫核准紀錄）
  python f27_probe.py get page https://www.twse.com.tw/zh/listed/suspend-listing.html
  python f27_probe.py get data <依頁面所見的資料端點網址>
（類別 page／data 由操作者依網址性質指定；同主機其他資源與互斥資料選項的範圍控制由逐一人工選定網址負責，見規劃 §3.1。）
控制狀態（帳本、全域未結案、停止紀錄副本、請求鎖、核准）在固定目錄 %LOCALAPPDATA%/taiwan-signal，不隨 TS_DATA 改變；
原始回應存 TS_DATA/twse_pc/delist_raw/probe_<UTC>_<核准ID>/。"""
import os, sys, re, json, gzip, time, math, hashlib, datetime, subprocess, urllib.parse, threading, secrets
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import locks

HOST = "www.twse.com.tw"
UA = "taiwan-signal-research/1.0 (personal research; low rate)"
CAPS = {"page": 1, "data": 3, "retry": 2}
TOTAL = 6
MAX_CONSEC = 2
MAX_PER_URL = 2          # 同一實際請求目標（主機與埠固定，以「路徑＋查詢」計）在同一核准下最多 2 次嘗試（§3.3）
CHILD_GO_WAIT = 10.0     # 須與 f27_child.GO_WAIT 一致
HERE = os.path.dirname(os.path.abspath(__file__))
PLAN_DOC = os.path.normpath(os.path.join(HERE, "..", "..", "docs", "research", "F27_TWSE_DELIST_FETCH_PLAN_20261118.md"))
CHILD = os.path.join(HERE, "f27_child.py")
APPROVAL_ID = "F27_STAGE0"
import f27_child as _CH                    # 封鎖標記單一來源（子程序讀取本文時即時比對）
BLOCK_MARK, STRONG_MARK = _CH.BLOCK_MARK, _CH.STRONG_MARK
PROBE_DIR = re.compile(r"probe_\d{8}T\d{6}Z_(?P<aid>[A-Za-z0-9_-]{2,40})")
_RUN = {"id": None, "trip_failed": False}  # 本次執行的未結案標記與停止紀錄寫入失敗旗標
_BAD_PATH = re.compile(r"(\\|//|;|/\.\.?(/|$))")


class Stop(BaseException):
    pass


class Unknown(Exception):
    pass


class Config:
    def __init__(self, data_dir=None, fixed_dir=None, approval_path=None, plan_doc=PLAN_DOC, test=None, child_script=CHILD,
                 pace=5.0, t_term=55.0, t_kill=58.0, deadline=60.0, retry_wait=10.0, max_bytes=5_242_880, socket_timeout=30.0,
                 child_cutoff=None, legacy_roots=None):
        if data_dir is None:
            import paths
            data_dir = paths.DATA
        self.data_root = os.path.normcase(os.path.abspath(data_dir))
        if legacy_roots is None:
            legacy_roots = []
        if not fixed_dir:
            try:
                fixed_dir = _CH.control_root()             # ProgramData 已知資料夾（整台電腦共用）；環境變數不一致即拒絕
                legacy_roots = list(legacy_roots) + [os.path.join(_CH.local_appdata(), "taiwan-signal")]   # 切換前的舊控制位置
            except Exception as e:
                raise Stop(f"固定控制目錄無法確認（{e}）：拒送")
        self.base = os.path.join(data_dir, "twse_pc", "delist_raw")
        self.ctl = os.path.join(fixed_dir, "_guard", "f27")
        self.guards = [os.path.join(data_dir, "_guard", "f27_blocked.json"), os.path.join(fixed_dir, "_guard", "f27_blocked.json")]
        self.inflight = os.path.join(self.ctl, "inflight.json")
        self.lock = os.path.join(fixed_dir, "_guard", "f27_request.lock")
        self.approval_path = approval_path or os.path.join(fixed_dir, "_approvals", "f27_stage0.json")
        self.plan_doc, self.test, self.child_script = plan_doc, test, child_script
        self.pace, self.t_term, self.t_kill, self.deadline = pace, t_term, t_kill, deadline
        self.retry_wait, self.max_bytes, self.socket_timeout = retry_wait, max_bytes, socket_timeout
        self.child_cutoff = t_term if child_cutoff is None else child_cutoff   # 放行後幾秒起子程序不得再啟動網路步驟
        self.legacy_roots = list(legacy_roots)        # 舊控制位置（LocalAppData）：有任何 F27 狀態或無法確認 → 拒送


def _utc():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _atomic(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + f".{os.getpid()}.part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1); f.flush(); os.fsync(f.fileno())
    os.replace(tmp, path)


def exists_strict(p):
    """存在 → True；確定不存在 → False；無法確認（權限、I/O 等）→ Unknown。"""
    try:
        os.stat(p); return True
    except FileNotFoundError:
        return False
    except OSError as e:
        raise Unknown(f"{p}：{type(e).__name__}")


def plan_sha(path):
    return hashlib.sha256(open(path, "rb").read().replace(b"\r\n", b"\n")).hexdigest()


# ---------------- 網址（送出前檢查；不符不計額度） ----------------
def check_url(url):
    if not isinstance(url, str) or any(ord(c) < 0x21 or ord(c) > 0x7e for c in url) or "\\" in url:
        return False, "網址原值含控制字元、空白、非 ASCII 或反斜線（解析前檢查）"
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError as e:
        return False, f"網址無法解析：{e}"
    if u.scheme != "https":
        return False, "非 https"
    if (u.hostname or "").lower() != HOST or u.netloc.lower() not in (HOST, HOST + ":443"):
        return False, f"主機不在白名單：{u.netloc}"
    if port not in (None, 443):
        return False, f"連接埠 {port}"
    if u.username or u.password or u.fragment:
        return False, "含帳密或片段"
    full = (u.path or "/") + ("?" + u.query if u.query else "")
    if _BAD_PATH.search(u.path or "/") or any(ord(c) < 0x21 or ord(c) > 0x7e for c in full):
        return False, "路徑含別名或非 ASCII 字元"
    return True, full


# ---------------- 請求鎖 ----------------
def lock_acquire(cfg):
    """回傳鎖檔物件；被其他程序佔用回傳 None；其他錯誤 → Unknown（呼叫端寫停止紀錄）。與 locks.try_acquire 同一機制可互斥。"""
    try:
        os.makedirs(os.path.dirname(cfg.lock), exist_ok=True)
        f = open(cfg.lock, "a+")
    except OSError as e:
        raise Unknown(f"請求鎖檔無法開啟：{type(e).__name__}")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        f.close()
        if e.errno in (13, 11, 35, 36):      # EACCES／EAGAIN／EWOULDBLOCK／EDEADLK：被佔用
            return None
        raise Unknown(f"請求鎖無法確認：errno {e.errno}")
    return f


def lock_release(f):
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


# ---------------- 停止紀錄與未結案 ----------------
def guards_present(cfg):
    """回傳已存在的停止紀錄；任一無法確認 → Unknown（呼叫端視同停送）。"""
    return [g for g in cfg.guards if exists_strict(g)]


def trip(cfg, reason, detail=None):
    """寫兩處停止紀錄；回傳寫入失敗的路徑清單（非空時呼叫端不得關閉 in_flight）。"""
    rec = {"reason": reason, "detail": detail, "utc": _utc(), "pid": os.getpid()}
    bad = []
    for g in cfg.guards:
        r = dict(rec)
        try:                                          # 既有停止紀錄（含其歷史）保留在 history，後來的拒送不覆蓋原始停送原因與細節
            with open(g, encoding="utf-8") as f:
                old = json.load(f)
            if isinstance(old, dict):
                hist = old.get("history") if isinstance(old.get("history"), list) else []
                r["history"] = hist + [{k: v for k, v in old.items() if k != "history"}]
        except FileNotFoundError:
            pass
        except Exception as e:                        # 既有紀錄讀不到：照寫新紀錄，並註明舊紀錄無法保留
            r["history_unreadable"] = f"{type(e).__name__}: {e}"[:200]
        try:
            _atomic(g, r)
        except Exception:
            bad.append(g)
    if bad:
        # 停止紀錄有寫不成的：另在全域未結案檔加一筆封存項（gate 第一步即檢查，存在即封存停送），使拒送狀態可持久
        try:
            items = read_inflight(cfg)
        except Exception:
            items = []
        try:
            _atomic(cfg.inflight, {"items": items + [{"state": "seal", "reason": reason, "utc": rec["utc"]}]})
        except Exception:
            bad.append(cfg.inflight)
        _RUN["trip_failed"] = True
    return bad


def pid_alive(pid):
    """True／False；查詢失敗回傳 None（未知）。"""
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0); return True
        except ProcessLookupError:
            return False
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    h = k32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False if ctypes.get_last_error() == 87 else None    # 87＝參數錯誤（無此程序）
    code = wintypes.DWORD()
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    ok = k32.GetExitCodeProcess(h, ctypes.byref(code)); k32.CloseHandle(wintypes.HANDLE(h))
    return (code.value == 259) if ok else None    # 259＝STILL_ACTIVE


def read_inflight(cfg):
    if not exists_strict(cfg.inflight):
        return []
    j = json.load(open(cfg.inflight, encoding="utf-8"))
    if not isinstance(j, dict) or not isinstance(j.get("items"), list):
        raise ValueError("inflight 格式不符")
    return j["items"]


# ---------------- 核准與帳本 ----------------
def read_approval_raw(cfg):
    """單次讀取核准檔：不存在回傳 None；無法讀取或解析 → Unknown。"""
    if not exists_strict(cfg.approval_path):
        return None
    try:
        a = json.load(open(cfg.approval_path, encoding="utf-8"))
    except Exception as e:
        raise Unknown(f"核准紀錄無法解析：{type(e).__name__}")
    if not isinstance(a, dict):
        raise Unknown("核准紀錄不是物件")
    return a


def validate_approval(cfg, a, now=None):
    """驗證核准內容（不讀檔）。不符 → Stop；時間欄位無法解析 → Unknown。"""
    try:
        t_ok = datetime.datetime.fromisoformat(a["approved_utc"]); t_exp = datetime.datetime.fromisoformat(a["expires_utc"])
    except Exception as e:
        raise Unknown(f"核准紀錄時間欄位無法解析：{type(e).__name__}")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    if a.get("stage") != APPROVAL_ID or not a.get("approval_id"):
        raise Stop("核准紀錄階段或識別碼不符")
    if a.get("status") != "active":
        raise Stop(f"核准狀態為 {a.get('status')!r}，不得執行")
    if a.get("data_root") != cfg.data_root:
        raise Stop("核准綁定的資料根目錄與本次不同")
    if a.get("plan_sha256_lf") != plan_sha(cfg.plan_doc):
        raise Stop("規劃文件內容與核准時不同")
    if a.get("caps") != CAPS or a.get("total") != TOTAL or a.get("host") != HOST:
        raise Stop("核准額度或主機與程式不符")
    if t_ok > now or t_exp <= now or (t_exp - t_ok) > datetime.timedelta(days=7):
        raise Stop("核准未生效、已逾期或有效期超過 7 日")
    return a


def load_approval(cfg, now=None):
    a = read_approval_raw(cfg)
    if a is None:
        raise Stop(f"找不到核准紀錄（{cfg.approval_path}），不送請求")
    return validate_approval(cfg, a, now)


def approval_check(cfg, bound):
    """單次讀取後判定：bound 不為 None 時，核准檔缺失或內容與 bound 不同 → 寫停止紀錄並停送（執行中被更換）；
    內容相同但已自然逾期 → 拒送（不需停止紀錄）。回傳有效核准。"""
    try:
        a = read_approval_raw(cfg)
    except Unknown as e:
        trip(cfg, "approval_unconfirmed", str(e)); raise Stop(f"{e}：停送")
    if bound is not None and a != bound:
        trip(cfg, "approval_changed_during_run", bound.get("approval_id")); raise Stop("同一次執行中核准紀錄被更換或移除：停送")
    if a is None:
        raise Stop(f"找不到核准紀錄（{cfg.approval_path}），不送請求")
    try:
        return validate_approval(cfg, a)
    except Unknown as e:
        trip(cfg, "approval_unconfirmed", str(e)); raise Stop(f"{e}：停送")


def ledger_path(cfg, aid):
    return os.path.join(cfg.ctl, f"ledger_{aid}.json")


def new_ledger(cfg, aid):
    return {"approval_id": aid, "data_root": cfg.data_root, "total": 0, "by_bucket": {k: 0 for k in CAPS}, "consec_fail": 0,
            "last_go": 0.0, "last_go_mono": None, "last_net_mono": None, "out_dir": None, "entries": []}


def load_ledger(cfg, aid):
    """帳本在核准建立時就寫入；有效核准卻缺帳本 → 無法確認（可能被刪除而重置額度）→ 呼叫端封存停送。"""
    p = ledger_path(cfg, aid)
    if not exists_strict(p):
        raise ValueError("核准對應的帳本不存在（不得視為首次執行）")
    L = json.load(open(p, encoding="utf-8"))
    if L.get("data_root") != cfg.data_root:
        raise ValueError("帳本綁定的資料根目錄不符")
    return _validate_ledger(L, aid)


def _validate_ledger(L, aid):
    """帳本結構、計數與逐筆欄位、節流欄位一致性（不含資料根目錄）。"""
    ents = L.get("entries")
    cf = L.get("consec_fail")
    if not (isinstance(cf, int) and not isinstance(cf, bool) and 0 <= cf <= MAX_CONSEC):
        raise ValueError("帳本 consec_fail 不符")
    _int = lambda x: isinstance(x, int) and not isinstance(x, bool)
    if not all(_int(L.get("by_bucket", {}).get(k)) and L["by_bucket"][k] >= 0 for k in CAPS) or not _int(L.get("total")):
        raise ValueError("帳本計數型別不符")
    if (L.get("approval_id") != aid or set(L.get("by_bucket", {})) != set(CAPS)
            or not isinstance(ents, list) or L.get("total") != len(ents) or L["total"] != sum(L["by_bucket"].values())
            or any(L["by_bucket"][k] != sum(1 for e in ents if e.get("bucket") == k) for k in CAPS)
            or any(L["by_bucket"][k] > CAPS[k] for k in CAPS) or L["total"] > TOTAL):
        raise ValueError("帳本內容不一致")
    for i, e in enumerate(ents, 1):
        ok_u, tgt = check_url(e.get("url") or "")
        if (not isinstance(e, dict) or not isinstance(e.get("n"), int) or isinstance(e.get("n"), bool) or e.get("n") != i or e.get("bucket") not in CAPS or not ok_u or e.get("target") != tgt
                or e.get("approval_id") != aid or e.get("state") not in ("in_flight", "closed") or not e.get("reserved_utc")):
            raise ValueError(f"帳本第 {i} 筆欄位不符")
    for e in ents:
        datetime.datetime.fromisoformat(e["reserved_utc"])          # 無法解析 → 例外 → 無法確認
    _check_pace_fields(L)
    return L


def _check_pace_fields(L):
    lg = L.get("last_go")
    if not (isinstance(lg, (int, float)) and not isinstance(lg, bool) and math.isfinite(lg) and lg >= 0):
        raise ValueError("帳本節流欄位 last_go 不符")
    for k in ("last_go_mono", "last_net_mono", "pace_reset_until_mono", "stale_ack"):
        v = L.get(k)
        if v is not None and not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)):
            raise ValueError(f"帳本節流欄位 {k} 不符")
    ents = [e for e in (L.get("entries") or []) if isinstance(e, dict) and (e.get("state") == "closed" or e.get("go_utc"))]
    if ents:
        # 每筆已放行或已結案的嘗試都會更新節流基準：有這類紀錄卻是初始值 → 不一致（剛保留、尚未放行者除外）
        if not (lg > 0 and all(isinstance(L.get(k), (int, float)) and not isinstance(L[k], bool) and L[k] > 0 for k in ("last_go_mono", "last_net_mono"))):
            raise ValueError("帳本有嘗試紀錄但節流基準為初始值或非正數")
        gos = [datetime.datetime.fromisoformat(e["go_utc"]).timestamp() for e in ents if isinstance(e, dict) and e.get("go_utc")]
        if gos and lg < max(gos) - 1e-6:
            raise ValueError("帳本 last_go 早於最後一次放行紀錄")


def pace_history(cfg):
    """所有核准帳本中的節流基準（取最大值），使節流跨核准延續；任一帳本無法讀取 → Unknown。"""
    h = {"last_go": 0.0, "last_go_mono": None, "last_net_mono": None, "pace_reset_until_mono": None, "stale_ack": None, "stale_max": None}
    if not exists_strict(cfg.ctl):
        return h
    reg_p = os.path.join(cfg.ctl, "approval_ids.json")
    try:
        reg = json.load(open(reg_p, encoding="utf-8"))["ids"] if exists_strict(reg_p) else []
    except Exception as e:
        raise Unknown(f"核准 ID 登記檔無法讀取：{type(e).__name__}")
    for rid in reg:                                       # 登記過的核准都必須有可讀帳本（否則節流歷史無法確認）
        if not exists_strict(ledger_path(cfg, rid)):
            raise Unknown(f"登記核准 {rid} 的帳本不存在：節流歷史無法確認")
    for fn in sorted(os.listdir(cfg.ctl)):
        if fn.startswith("ledger_") and fn.endswith(".json"):
            try:
                L = json.load(open(os.path.join(cfg.ctl, fn), encoding="utf-8"))
                _validate_ledger(L, fn[len("ledger_"):-len(".json")])    # 歷史帳本也做完整結構與計數驗證
            except Exception as e:
                raise Unknown(f"帳本 {fn} 無法確認：{type(e).__name__}")
            now_m = time.monotonic()
            for k in h:
                v = L.get(k)
                if not (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)):
                    continue
                if k in ("last_go_mono", "last_net_mono") and v > now_m:
                    h["stale_max"] = v if h.get("stale_max") is None else max(h["stale_max"], v)   # 舊開機值：不參與本開機基準
                    continue
                h[k] = v if h[k] is None else max(h[k], v)
    return h


def stage_done(L):
    return L["total"] >= TOTAL or all(L["by_bucket"][k] >= CAPS[k] for k in ("page", "data"))


# ---------------- Job Object ----------------
class Job:
    """Windows Job Object（KILL_ON_JOB_CLOSE）：主程序結束或 close() 時作業系統終止 Job 內程序。"""
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.k32 = k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("a", "b", "c", "d", "e", "f")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.h = k32.CreateJobObjectW(None, None)
        if not self.h:
            raise OSError("CreateJobObject 失敗")
        info = EXT(); info.Basic.LimitFlags = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(self.h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.close(); raise OSError("SetInformationJobObject 失敗")
        self._ct, self._wt = ctypes, wintypes

    def assign(self, proc):
        ph = self._wt.HANDLE(int(proc._handle))
        if not self.k32.AssignProcessToJobObject(self.h, ph):
            raise OSError(f"AssignProcessToJobObject 失敗（{self._ct.get_last_error()}）")
        inj = self._wt.BOOL()
        if not self.k32.IsProcessInJob(ph, self.h, self._ct.byref(inj)) or not inj.value:
            raise OSError("子程序未在 Job 內")

    def close(self):
        if self.h:
            self.k32.CloseHandle(self.h); self.h = None


# ---------------- 單次嘗試 ----------------
def is_block_page(body, status=None):
    """任何狀態碼、含部分本文都檢查；強標記或一般標記出現在回應任何位置即判（§3.3「回應含封鎖頁標記即停送」）。"""
    t = body.decode("utf-8", "replace").lower()
    return (any(m in t for m in STRONG_MARK) or any(k in t for k in BLOCK_MARK)
            or any(m in body for m in _CH._MARK_BYTES_BIG5))         # 中文標記另比對 Big5 位元組


def _spawn(cfg, wd, url_path, accept):
    job = {"path": url_path, "ua": UA, "accept": accept, "max_bytes": cfg.max_bytes, "socket_timeout": cfg.socket_timeout}
    if cfg.test is not None:
        job["test"] = cfg.test                       # 只有測試替身子程序讀取；正式子程序不讀
    _atomic(os.path.join(wd, "job.json"), job)
    exe = getattr(sys, "_base_executable", None) or sys.executable   # venv 的 python.exe 是轉向啟動器（PID 不是實際子程序）；子程序只用標準函式庫
    proc = subprocess.Popen([exe, "-I", cfg.child_script, wd], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    proc.lines = []; proc.pipe_eof = False; proc.pipe_err = None

    def reader():
        try:
            for ln in proc.stdout:
                proc.lines.append(ln.decode("utf-8", "replace").rstrip("\r\n"))
            proc.pipe_eof = True
        except Exception as e:
            proc.pipe_err = f"{type(e).__name__}: {e}"
    proc.reader = threading.Thread(target=reader, daemon=True); proc.reader.start()
    return proc


def _valid_head(h):
    return (isinstance(h, dict) and isinstance(h.get("status"), int) and 100 <= h["status"] <= 599
            and isinstance(h.get("headers"), list) and all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)
                                                           for x in h["headers"]))


def _pipe_state(proc):
    """回傳 (net_mono, resp_seen, head, bad)。任何無法辨識或格式不符的行 → bad。"""
    net, resp, head, bad = None, False, None, False
    for ln in list(proc.lines):
        if ln.startswith("NET "):
            try:
                v = float(ln[4:])
                if not math.isfinite(v):
                    raise ValueError
                net = v if net is None else net
            except ValueError:
                bad = True
        elif ln in ("RESP", "BLOCK"):
            resp = True
        elif ln == "DONE" or ln in ("ERR local_write", "ERR tls_verify", "ERR io", "ERR deadline", "ERR http_parse", "ERR addr"):
            pass
        elif ln.startswith("HEAD "):
            try:
                h = json.loads(ln[5:])
            except ValueError:
                h = None
            if _valid_head(h) and head is None:
                head = h
            else:
                bad = True
        else:
            bad = True
    return net, resp, head, bad


def head_stop(head):
    st = head.get("status") or 0
    if st in (403, 429):
        return f"http_{st}"
    enc = ",".join(v for k, v in head.get("headers", []) if k.lower() == "content-encoding").strip().lower()
    if enc and enc != "identity":
        return "unexpected_content_encoding"          # 已要求 identity；壓縮本文無法檢查封鎖標記
    te = ",".join(v for k, v in head.get("headers", []) if k.lower() == "transfer-encoding").strip().lower()
    if te and te not in ("chunked", "identity"):
        return "unexpected_transfer_encoding"         # 例如 gzip, chunked：http.client 不解分塊、本文為壓縮位元組，無法檢查封鎖標記
    if 300 <= st < 400:
        locs = [v for k, v in head.get("headers", []) if k.lower() == "location"]
        if len(locs) > 1:
            return "redirect_multiple_location"
        raw = locs[0] if locs else ""
        if raw.startswith("/") and not raw.startswith("//"):
            ok_rel = all(0x21 <= ord(c) <= 0x7e for c in raw) and "\\" not in raw
            if not ok_rel or not check_url(f"https://{HOST}{raw}")[0]:
                return "redirect_invalid_location"
        elif not check_url(raw)[0]:
            # 只接受「站內絕對路徑」或「完整且通過白名單的 https 網址」；其他（空值、https://、//主機、相對片段、無法解析）一律停送
            try:
                has_host = raw.lower().startswith(("http://", "https://")) and bool(urllib.parse.urlsplit(raw).hostname)
            except ValueError:
                return "redirect_unparsable"
            return "redirect_off_whitelist" if has_host else "redirect_invalid_location"
    return None


def _end(proc, how="kill", wait=None):
    """發出終止請求（terminate／kill；Windows 上同為 TerminateProcess，非同步）。任何例外都不外拋，記入 proc.end_errors，
    讓呼叫端照常寫停止紀錄；是否已退出一律另以 poll() 確認。"""
    if not hasattr(proc, "end_errors"):
        proc.end_errors = []
    try:
        if proc.poll() is None:
            (proc.terminate if how == "terminate" else proc.kill)()
    except BaseException as e:                         # 終止請求失敗：記錄，仍繼續觀察退出
        proc.end_errors.append(f"{how}: {type(e).__name__}: {e}"[:200])
    if wait:
        try:
            proc.wait(wait)
        except BaseException as e:                     # 含 TimeoutExpired
            proc.end_errors.append(f"wait: {type(e).__name__}: {e}"[:200])


def _end_info(proc):
    """終止錯誤與是否確認退出（寫入停止紀錄細節）。"""
    try:
        exited = proc.poll() is not None
    except BaseException:
        exited = None
    return {"end_errors": list(getattr(proc, "end_errors", [])), "exit_confirmed": exited}


def _monitor(cfg, proc, wd, t0):
    """回傳 (head, stop, killed, exited_in_time)。標頭經管道即時取得並套停送規則；
    退出必須在期限內確認（確認時刻以退出偵測後重新取得的單調時間為準）。"""
    head, stop, killed, termed = None, None, False, False

    def take_head():
        nonlocal head, stop, killed
        if head is None:
            _, resp, h, bad = _pipe_state(proc)
            if h is not None:
                head = h; stop = stop or head_stop(head)
            elif bad:
                stop = stop or "head_delivery_failed"
        if not stop and "BLOCK" in list(proc.lines):  # 每輪獨立檢查（標頭已收到後到的 BLOCK 也立即處理）
            stop = "block_page"
        if stop and proc.poll() is None:
            _end(proc, "kill"); killed = True
    while True:
        if time.monotonic() - t0 >= cfg.deadline:
            take_head()
            return head, stop, True, False
        take_head()
        if proc.poll() is not None:
            t_exit = time.monotonic() - t0
            proc.t_exit = t_exit
            proc.reader.join(1.0)
            take_head()
            _, resp, _, bad = _pipe_state(proc)        # 只用管道（不讀暫存檔；暫存檔在已知停送原因落盤後才讀）
            got_resp = resp
            if not stop and "BLOCK" in list(proc.lines):
                stop = "block_page"
            if not stop:
                if proc.pipe_err or not proc.pipe_eof:
                    stop = "pipe_unconfirmed"                   # 管道讀取故障或未讀完：不得判為可重試
                elif bad or (head is None and got_resp):
                    stop = "head_delivery_failed"               # 已收到回應但標頭未能交付或格式不符
            return head, stop, killed or termed, t_exit <= cfg.deadline
        el = time.monotonic() - t0
        if el >= cfg.t_kill:
            _end(proc, "kill"); killed = True
        elif el >= cfg.t_term and not termed:
            _end(proc, "terminate"); termed = True
        time.sleep(0.02)


WORK_FILES = ("head.json", "done.json", "body.part", "error.json", "tls.json", "dns_calls.log", "tcp_connects.log")


def _read_work(wd):
    """一次讀完子程序暫存檔（之後不再讀）。存在性以 exists_strict 確認：無法確認 → Unknown；任何讀取失敗直接拋出
    （呼叫端以暫存檔讀取失敗封存，不得當成檔案不存在）。"""
    jp = lambda n: os.path.join(wd, n)
    ex = {n: exists_strict(jp(n)) for n in WORK_FILES}

    def js(n):
        with open(jp(n), encoding="utf-8") as f:
            return json.load(f)

    def lines_of(n):
        with open(jp(n), encoding="utf-8") as f:
            return sum(1 for _ in f)
    w = {"exists": ex}
    if ex["body.part"]:
        with open(jp("body.part"), "rb") as f:
            w["body"] = f.read()
    else:
        w["body"] = b""
    w["done"] = js("done.json") if ex["done.json"] else None
    w["err"] = js("error.json") if ex["error.json"] else None
    w["tls"] = js("tls.json") if ex["tls.json"] else None
    w["dns_calls"] = lines_of("dns_calls.log") if ex["dns_calls.log"] else 0
    w["tcp_connects"] = lines_of("tcp_connects.log") if ex["tcp_connects.log"] else 0
    return w


def _file_stop(wd, head, w=None):
    """已收到回應（有回應暫存檔，或錯誤紀錄停在標頭交付／本文階段）卻沒有交付標頭 → head_delivery_failed。"""
    if head is not None:
        return None
    w = w if w is not None else _read_work(wd)
    got = any(w["exists"][n] for n in ("head.json", "done.json", "body.part"))
    return "head_delivery_failed" if got or (w["err"] or {}).get("stage") in ("deliver_head", "body") else None


def _classify(wd, head, stop, killed, lines=(), w=None):
    """回傳 (結果, 失敗, 可重試, 停止原因, 本文, partial)。子程序結果以管道的 DONE／ERR 為準（不依賴本機紀錄能否寫入）。"""
    lines = list(lines)
    pipe_done = "DONE" in lines
    errs = [ln[4:] for ln in lines if ln.startswith("ERR ")]
    pipe_err = "local_write" if "local_write" in errs else (errs[0] if errs else None)   # 任何一則 ERR local_write 都優先
    w = w if w is not None else _read_work(wd)
    body, done, err = w["body"], w["done"], w["err"]
    complete = bool(done) and not done.get("over_cap") and not done.get("short_read") and not killed
    partial = not complete
    if stop:
        return "stopped", True, False, stop, body, partial
    if pipe_err == "local_write" or (err and err.get("kind") == "local_write"):
        return "local_write_failed", True, False, "local_write_failed", body, True
    if not killed and head is not None and not pipe_done and pipe_err is None:
        # 子程序自行結束、已交付標頭，卻沒有完成或錯誤的確認 → 結果無法確認，不得重試
        return "outcome_unconfirmed", True, False, "child_outcome_unconfirmed", body, True
    if pipe_done and not done:
        return "local_write_failed", True, False, "local_write_failed", body, True
    if pipe_err == "tls_verify":
        return "tls_verify_error", True, False, "tls_verify_error", body, partial
    if pipe_err == "http_parse":
        return "response_unparsable", True, False, "response_unparsable", body, True   # 伺服器有回應但無法解析：停送
    if pipe_err == "addr":
        return "non_global_address", True, False, "non_global_address", body, True     # 解析到非公網位址：停送
    if pipe_err == "deadline" and head is None:
        return "deadline_abort", True, True, None, body, True
    if pipe_err == "deadline" and head is not None and head["status"] < 400 and not (body and is_block_page(body, head["status"])):
        return "deadline_abort", True, True, None, body, True     # 本文讀到一半截止（與逾時同等；4xx／5xx／封鎖頁照下方原規則）
    if err and err.get("kind") == "tls_verify":
        return "tls_verify_error", True, False, "tls_verify_error", body, partial
    if body and is_block_page(body, head.get("status") if head else None):
        return "block_page", True, False, "block_page", body, partial
    if head is None and not killed and not any(ln == "DONE" or ln.startswith(("NET ", "ERR ")) for ln in lines):
        # 子程序自行結束卻沒有任何回報（未授權、run 之前失敗等）：結果無法確認，停送（不當網路錯誤重試）
        return "child_no_outcome", True, False, "child_no_outcome", body, True
    if head is None:
        return ("timeout" if killed else "io_error"), True, True, None, body, True
    st = head["status"]
    if st >= 500:
        return "http_5xx", True, True, None, body, partial
    if 400 <= st < 500:
        return "http_4xx", True, False, None, body, partial
    if not complete:
        why = "over_cap" if done and done.get("over_cap") else ("short_read" if done and done.get("short_read") else "body_incomplete")
        return why, True, True, None, body, True
    return "ok", False, False, None, body, False


def legacy_f27_state(cfg):
    """舊控制位置（控制目錄改到 ProgramData 之前的 LocalAppData）中的 F27 狀態：停止紀錄、控制子目錄、核准檔。
    回傳存在者清單；無法確認 → Unknown。"""
    found = []
    for root in cfg.legacy_roots:
        for p in (os.path.join(root, "_guard", "f27_blocked.json"), os.path.join(root, "_guard", "f27"),
                  os.path.join(root, "_approvals", "f27_stage0.json")):
            if exists_strict(p):
                found.append(p)
    return found


def foreign_probe_dirs(cfg):
    """TS_DATA 輸出資料夾中，核准 ID 不在本固定控制目錄登記檔內的探測輸出（＝別的控制目錄留下的前次跡象）。
    任何無法確認 → Unknown。"""
    if not exists_strict(cfg.base):
        return []
    reg_p = os.path.join(cfg.ctl, "approval_ids.json")
    try:
        ids = json.load(open(reg_p, encoding="utf-8"))["ids"] if exists_strict(reg_p) else []
        names = os.listdir(cfg.base)
    except Unknown:
        raise
    except Exception as e:
        raise Unknown(f"輸出資料夾或登記檔無法確認：{type(e).__name__}")
    out = []
    for nm in names:
        if not nm.startswith("probe_"):
            continue
        mt = PROBE_DIR.fullmatch(nm)
        if not mt or mt.group("aid") not in ids:
            out.append(nm)
    return out


def _gate(cfg, bucket, target=None, bound=None):
    """每次嘗試前（含重試）在鎖內重新確認全部狀態。回傳 (核准, 帳本)。"""
    try:
        items = read_inflight(cfg)
    except Exception as e:
        trip(cfg, "inflight_unconfirmed", str(e)); raise Stop("全域未結案檔無法確認：封存停送")
    items = [x for x in items if not (x.get("state") == "run" and _RUN["id"] and x.get("run_id") == _RUN["id"])]
    if items:
        alive = {str(x.get("child_pid")): pid_alive(x.get("child_pid")) for x in items}
        trip(cfg, "unclosed_reservation", {"items": items, "child_alive": alive})
        raise Stop("發現未結案保留：封存停送（須使用者確認後解除）")
    try:
        lg = legacy_f27_state(cfg)
    except Unknown as e:
        trip(cfg, "legacy_state_unconfirmed", str(e)); raise Stop(f"舊控制位置的 F27 狀態無法確認（{e}）：封存停送")
    if lg:
        trip(cfg, "legacy_f27_state", lg)
        raise Stop(f"舊控制位置有 F27 狀態（{lg[:3]}）：封存停送（須使用者確認遷移）")
    try:
        fp = foreign_probe_dirs(cfg)
    except Unknown as e:
        trip(cfg, "foreign_history_unconfirmed", str(e)); raise Stop(f"輸出資料夾前次跡象無法確認（{e}）：封存停送")
    if fp:
        trip(cfg, "foreign_probe_history", fp)
        raise Stop(f"輸出資料夾有本控制目錄未登記的前次探測（{fp[:3]}）：封存停送（須使用者確認）")
    try:
        g = guards_present(cfg)
    except Unknown as e:
        trip(cfg, "guard_unconfirmed", str(e)); raise Stop(f"停止紀錄無法確認（{e}）：停送")
    if g:
        raise Stop(f"F27 停止紀錄存在（{g}），須使用者確認後解除")
    a = approval_check(cfg, bound)
    try:
        L = load_ledger(cfg, a["approval_id"])
    except Exception as e:
        trip(cfg, "ledger_unconfirmed", str(e)); raise Stop(f"帳本無法確認（{e}）：停送")
    if any(e.get("state") != "closed" for e in L["entries"]):
        trip(cfg, "ledger_unclosed_entry", None); raise Stop("帳本有未結案項目：封存停送")
    if L["total"] >= TOTAL:
        raise Stop("總額度已用罄")
    if L["consec_fail"] >= MAX_CONSEC:
        raise Stop("連續失敗已達上限")
    if L["by_bucket"][bucket] >= CAPS[bucket]:
        raise Stop(f"{bucket} 子額度已用罄（其他類別仍可）")
    if target is not None and sum(1 for e in L["entries"] if e.get("target") == target) >= MAX_PER_URL:
        raise Stop(f"同一網址已嘗試 {MAX_PER_URL} 次（§3.3 上限，以實際請求目標計），不再送出")
    return a, L


def _same_approval(cfg, a):
    try:
        cur = json.load(open(cfg.approval_path, encoding="utf-8"))
    except Exception:
        return False
    return cur == a


def _consume(cfg, a, why):
    """只在核准檔仍是本次扣額的同一紀錄時才標 consumed；否則寫停止紀錄，不覆寫他人核准。"""
    if not _same_approval(cfg, a):
        trip(cfg, "approval_changed_during_run", a.get("approval_id"))
        raise Stop("結案時發現核准紀錄被更換：停送（保留不結案，下次封存）")
    a2 = dict(a); a2.update(status="consumed", consumed_utc=_utc(), consumed_reason=why)
    _atomic(cfg.approval_path, a2); a.update(a2)


def _finish_entry(cfg, a, L, entry, stop_now, trip_bad=None):
    """停止紀錄（已在存證前寫入；trip_bad 為那次寫入失敗的路徑）→ 關閉保留 → 移出全域未結案。
    停止紀錄任一處寫入失敗 → 保留 in_flight 並停（不以重寫成功為由結案）。"""
    aid = a["approval_id"]
    if not _same_approval(cfg, a):                    # 一般結案前也核對：請求期間核准被更換 → 停送且不結案該筆保留
        trip(cfg, "approval_changed_during_run", aid)
        _atomic(ledger_path(cfg, aid), L)
        raise Stop("結案前發現核准紀錄被更換：停送（保留不結案，下次封存）")
    if stop_now:
        bad = trip_bad if trip_bad is not None else trip(cfg, stop_now, entry.get("url"))
        if bad:
            _atomic(ledger_path(cfg, aid), L)
            raise Stop(f"停送（{stop_now}），停止紀錄寫入失敗（{bad}）：in_flight 保留，下次執行封存停送")
        _consume(cfg, a, stop_now)
    entry["state"] = "closed"
    _atomic(ledger_path(cfg, aid), L)
    _atomic(cfg.inflight, {"items": [x for x in read_inflight(cfg) if not (x.get("approval_id") == aid and x.get("n") == entry["n"])]})


def _pace_wait(cfg, L):
    """回傳還需等待的秒數。同一開機期間以系統單調時間計上次放行與上次實際解析開始；牆鐘為輔取較長。
    重開機（帳本單調時間值大於目前值）：尚未處理過的一批舊值 → 把本帳本的兩個單調基準設為「現在」（＝只等一次 pace），
    記下已處理的舊值上限 stale_ack 並寫回帳本；之後不再觸發。其他帳本中大於目前值的舊值一律不併入。"""
    hist = pace_history(cfg)
    now_m = time.monotonic()
    olds = [v for v in (hist.get("stale_max"), L.get("last_go_mono"), L.get("last_net_mono")) if v is not None and v > now_m]
    acks = [x for x in (L.get("stale_ack"), hist.get("stale_ack")) if isinstance(x, (int, float))]
    ack = max(acks) if acks else None
    if L["last_go"] < hist["last_go"]:
        L["last_go"] = hist["last_go"]
    for k in ("last_go_mono", "last_net_mono"):        # 跨核准延續：只併入本開機可能的值
        v = hist.get(k)
        if v is not None and v <= now_m and (L.get(k) is None or L[k] > now_m or v > L[k]):
            L[k] = v
    if olds and (ack is None or max(olds) > ack):
        L["last_go_mono"] = L["last_net_mono"] = now_m
        L["stale_ack"] = max(olds)
        _atomic(ledger_path(cfg, L["approval_id"]), L)
    for k in ("last_go_mono", "last_net_mono"):        # 已處理過的舊值仍殘留在本帳本（記憶體）→ 保守視為「現在」
        if L.get(k) is not None and L[k] > now_m:
            L[k] = now_m
    refs = [x for x in (L.get("last_go_mono"), L.get("last_net_mono")) if x is not None]
    w = max([0.0] + [r + cfg.pace - now_m for r in refs])
    if L["last_go"]:
        w = max(w, L["last_go"] + cfg.pace - time.time())
    return w


def _abort_unreleased(cfg, a, L, entry, proc, why):
    _end(proc, "kill", wait=5)
    now_m = time.monotonic()                          # GO 可能已送達：以終止後時刻作保守節流基準（≥ 任何可能的解析開始）
    L["last_go"] = max(L["last_go"], time.time()); L["last_go_mono"] = max(L.get("last_go_mono") or 0.0, now_m)
    L["last_net_mono"] = max(L.get("last_net_mono") or 0.0, now_m)
    entry.update(result="not_released", reason=why)
    trip(cfg, why.split(":")[0], {"url": entry.get("url"), **_end_info(proc)})
    _atomic(ledger_path(cfg, a["approval_id"]), L)   # 保留已扣額度與保守節流基準；該筆維持 in_flight（下次封存，須使用者確認）
    raise Stop(f"未放行：{why}（該筆保留不結案）")


def attempt_once(cfg, bucket, url, url_path, accept, job, bound=None):
    """在請求鎖內呼叫。回傳 (紀錄, 可重試, 核准)。停送以 Stop 結束。bound＝本次執行綁定的核准（重試時傳入）。"""
    a, L = _gate(cfg, bucket, url_path, bound)
    aid = a["approval_id"]
    # 節流在建立子程序之前完成（子程序只等放行 10 秒）
    while True:
        w = _pace_wait(cfg, L)
        if w <= 0:
            break
        time.sleep(min(w, 0.5))
    a, L = _gate(cfg, bucket, url_path, a)          # 等待後再確認一次（同一核准）
    if not L["out_dir"]:
        L["out_dir"] = "probe_" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + aid
    out_dir = os.path.join(cfg.base, L["out_dir"])
    n = L["total"] + 1
    wd = os.path.join(out_dir, f"work_{n}")
    try:
        os.makedirs(wd, exist_ok=False)
        proc = _spawn(cfg, wd, url_path, accept)
    except Exception as e:
        trip(cfg, "spawn_failed", f"{type(e).__name__}: {e}"); raise Stop(f"工作資料夾或子程序建立失敗：{e}")
    try:
        job.assign(proc)
    except Exception as e:
        _end(proc, "kill", wait=5)
        trip(cfg, "job_assign_failed", {"error": str(e), **_end_info(proc)}); raise Stop(f"子程序加入 Job Object 失敗：{e}")
    token = secrets.token_hex(16)
    nb = (L["last_net_mono"] + cfg.pace) if L.get("last_net_mono") is not None else None
    entry = {"n": n, "bucket": bucket, "url": url, "target": url_path, "state": "in_flight", "not_before_mono": nb, "child_pid": proc.pid, "reserved_utc": _utc(), "approval_id": aid,
             "token_sha256": hashlib.sha256(token.encode()).hexdigest()}
    L["total"] += 1; L["by_bucket"][bucket] += 1; L["entries"].append(entry)
    try:
        _atomic(ledger_path(cfg, aid), L)
        items = read_inflight(cfg); items.append(entry)
        _atomic(cfg.inflight, {"items": items})
    except Exception as e:
        _end(proc, "kill", wait=5)
        trip(cfg, "reservation_write_failed", {"error": str(e), **_end_info(proc)}); raise Stop(f"保留寫入失敗：{e}")
    # 放行前：剩餘節流（應為 0；若需等待且超過子程序放行等待餘裕則不放行）與單次讀取的核准比對
    w = _pace_wait(cfg, L)
    if w > CHILD_GO_WAIT - 3:
        _abort_unreleased(cfg, a, L, entry, proc, "pace_exceeds_child_wait")
    if w > 0:
        time.sleep(w)
    try:
        cur = read_approval_raw(cfg)
        if cur != a:
            why = "approval_changed_before_release"
        else:
            validate_approval(cfg, cur)
            why = "guard_present_before_release" if guards_present(cfg) else None
    except (Stop, Unknown) as e:
        why = f"approval_invalid_before_release: {e}"
    if why:
        _abort_unreleased(cfg, a, L, entry, proc, why)
    t0 = time.monotonic()
    cutoff = t0 + cfg.child_cutoff                    # 子程序自行強制：此刻之後不得再啟動網路步驟（不依賴主程序及時排程）
    try:
        proc.stdin.write(f"GO {token} {cutoff!r}\n".encode()); proc.stdin.flush()
    except Exception as e:
        _abort_unreleased(cfg, a, L, entry, proc, f"go_write_failed: {type(e).__name__}")
    t_wall = time.time()
    L["last_go"] = t_wall; L["last_go_mono"] = t0
    entry["go_utc"] = datetime.datetime.fromtimestamp(t_wall, datetime.timezone.utc).isoformat()   # 與 last_go 同一採樣
    head, stop, killed, exited = _monitor(cfg, proc, wd, t0)
    elapsed = time.monotonic() - t0
    net_mono = _pipe_state(proc)[0]
    end_mono = time.monotonic()
    # 下一次節流基準：解析結束回報（≥ 實際解析開始）；沒有回報（解析中被終止等）→ 以退出確認後的時刻（≥ 任何可能的解析開始）
    base = net_mono if net_mono is not None and net_mono <= end_mono else end_mono
    L["last_net_mono"] = max(base, L.get("last_net_mono") or 0.0)
    if not exited:
        _end(proc, "kill")                            # 終止請求失敗也不跳過下面的停止紀錄
        info = _end_info(proc)
        trip(cfg, stop or "child_not_exited_in_time",
             {"why": "child_not_exited_in_time", "pid": proc.pid, "known_stop": stop, "url": url, **info})   # 已知原因優先
        entry.update(result="exit_unconfirmed", stop_reason=stop or "child_not_exited_in_time", end_errors=info["end_errors"])
        _atomic(ledger_path(cfg, aid), L)             # 該筆保留（in_flight）帶著原始停送原因與終止錯誤；不讀暫存檔、不產生正式存證
        raise Stop("子程序未能在期限內確認退出：已封存停送（in_flight 保留）" + (f"；停送原因 {stop}" if stop else ""))
    end_errors = list(getattr(proc, "end_errors", []))
    if end_errors and not stop:
        stop = "termination_request_failed"           # 如期退出但終止請求曾失敗：一律停送（不重試）
    gdetail = {"url": url, "end_errors": end_errors} if end_errors else url
    trip_bad = None
    if stop:
        trip_bad = trip(cfg, stop, gdetail)           # 監看階段已知的停送原因（如 403）：讀取任何暫存檔之前先寫停止紀錄
    try:
        w = _read_work(wd)                            # 暫存檔只在此讀一次（嚴格存在性）；之後的分類與存證都用這份結果
        if not stop:
            stop = _file_stop(wd, head, w)
            if stop:
                trip_bad = trip(cfg, stop, gdetail)
        res, failed, retryable, stop_reason, body, partial = _classify(wd, head, stop, killed, proc.lines, w)
    except Exception as e:
        # 暫存檔讀取失敗：結果無法確認 → 停送、保留 in_flight（不結案）；已知停送原因優先保留
        trip(cfg, stop or "record_read_failed", f"record_read_failed: {type(e).__name__}: {e}")
        try:
            _atomic(ledger_path(cfg, aid), L)
        except Exception:
            pass
        raise Stop(f"暫存檔讀取失敗（{type(e).__name__}）：停送（該筆保留不結案）" + (f"；停送原因 {stop}" if stop else ""))
    L["consec_fail"] = L["consec_fail"] + 1 if failed else 0
    stop_now = stop_reason or (L["consec_fail"] >= MAX_CONSEC and "consecutive_failures") or (L["total"] >= TOTAL and "quota_exhausted")
    if stop_now and trip_bad is None:
        trip_bad = trip(cfg, stop_now, gdetail)       # 存證前寫停止紀錄，不受後續存證寫入成敗影響
    jp = lambda nm: os.path.join(wd, nm)
    raw = os.path.join(out_dir, f"req_{n}.bin.gz")
    try:
        with open(raw + ".part", "wb") as rf:
            with gzip.GzipFile(filename="", mode="wb", fileobj=rf, mtime=0) as gz:
                gz.write(body)
            rf.flush(); os.fsync(rf.fileno())
        os.replace(raw + ".part", raw)
        rec = {"n": n, "bucket": bucket, "url": url, "reserved_utc": entry["reserved_utc"], "go_utc": entry["go_utc"], "end_utc": _utc(),
           "elapsed_s": elapsed, "exit_confirm_s": getattr(proc, "t_exit", None), "go_mono": t0, "net_start_mono": net_mono, "result": res,
           "status": head.get("status") if head else None, "reason": head.get("reason") if head else None,
           "headers": head.get("headers") if head else None,
           "tls": w["tls"],
           "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest(), "partial": partial, "killed": killed, "dns_calls": w["dns_calls"],
           "tcp_connects": w["tcp_connects"], "end_errors": end_errors, "raw_file": os.path.basename(raw),
           "error": w["err"]}
        _atomic(os.path.join(out_dir, f"req_{n}.json"), rec)
    except Exception as e:
        # 存證寫入失敗：寫停止紀錄、保留 in_flight（不結案），停送
        trip(cfg, stop_now or "record_write_failed", f"record_write_failed: {type(e).__name__}: {e}")   # 保留原停送原因
        try:
            _atomic(ledger_path(cfg, aid), L)
        except Exception:
            pass
        raise Stop(f"存證寫入失敗（{type(e).__name__}）：停送（該筆保留不結案）" + (f"；停送原因 {stop_now}" if stop_now else ""))
    entry.update(result=res, end_utc=rec["end_utc"])
    _finish_entry(cfg, a, L, entry, stop_now, trip_bad)
    if stop_now:
        raise Stop(f"停送：{stop_now}（{url}）")
    return rec, (failed and retryable), a


def get(cfg, bucket, url, accept="text/html,application/json,text/csv,*/*"):
    if bucket not in ("page", "data"):
        raise Stop("類別只能是 page 或 data")
    ok, url_path = check_url(url)
    if not ok:
        raise Stop(f"網址未通過白名單檢查（不計額度）：{url_path}")
    try:
        lk = lock_acquire(cfg)
    except Unknown as e:
        trip(cfg, "lock_unconfirmed", str(e)); raise Stop(f"{e}：停送")
    if lk is None:
        raise Stop("拿不到 F27 請求鎖（另一個 F27 程序執行中），不送請求")
    job = None
    _RUN["id"] = secrets.token_hex(8); _RUN["trip_failed"] = False
    try:
        try:
            items = read_inflight(cfg)
            _atomic(cfg.inflight, {"items": items + [{"state": "run", "run_id": _RUN["id"], "utc": _utc(), "pid": os.getpid()}]})
        except Exception as e:
            trip(cfg, "run_marker_unwritable", str(e)); raise Stop(f"本次執行未結案標記無法寫入（{e}）：停送")
        job = Job()
        recs = []
        rec, retry, a0 = attempt_once(cfg, bucket, url, url_path, accept, job)
        recs.append(rec)
        if retry:
            time.sleep(cfg.retry_wait)
            try:
                rec, _, a0 = attempt_once(cfg, "retry", url, url_path, accept, job, bound=a0)
                recs.append(rec)
            except Stop as e:
                if "子額度已用罄" not in str(e) and "同一網址已嘗試" not in str(e):
                    raise
        # 階段結束：頁面與資料子額度都用罄（重試只能接在同一次失敗之後，之後已無可用嘗試）→ 核准 consumed
        try:
            a = approval_check(cfg, a0)
        except Stop as e:
            if "逾期" in str(e):            # 同一紀錄自然逾期：本次已完成，不需結案動作
                return recs
            raise
        try:
            L = load_ledger(cfg, a["approval_id"])
        except Exception as e:
            trip(cfg, "ledger_unconfirmed", str(e)); raise Stop(f"帳本無法確認（{e}）：停送")
        if stage_done(L):
            _consume(cfg, a, "stage_done")
        return recs
    except Unknown as e:
        trip(cfg, "state_unconfirmed", str(e)); raise Stop(f"狀態無法確認（{e}）：停送")
    finally:
        if job is not None:
            job.close()
        if not _RUN["trip_failed"]:                   # 停止狀態都已持久化（或無停送）才清除本次標記；否則保留，下次封存
            try:
                _atomic(cfg.inflight, {"items": [x for x in read_inflight(cfg) if x.get("run_id") != _RUN["id"]]})
            except Exception:
                pass
        _RUN["id"] = None
        lock_release(lk)


def approve(cfg, approval_id, hours):
    """在請求鎖內寫一次性核准紀錄（只在使用者於對話中核准階段 0 後執行）。已有 active 核准、停止紀錄或未結案時拒絕。"""
    if not (0 < hours <= 168) or not re.fullmatch(r"[A-Za-z0-9_-]{2,40}", approval_id):
        raise Stop("核准 ID 或有效時數不合規（≤168 小時）")
    lk = lock_acquire(cfg)
    if lk is None:
        raise Stop("拿不到 F27 請求鎖，不寫核准")
    try:
        if guards_present(cfg) or read_inflight(cfg):
            raise Stop("有停止紀錄或未結案保留，不寫核准")
        try:
            lg = legacy_f27_state(cfg)
        except Unknown as e:
            raise Stop(f"舊控制位置的 F27 狀態無法確認（{e}），不寫核准")
        if lg:
            raise Stop(f"舊控制位置有 F27 狀態（{lg[:3]}），不寫核准（須使用者確認遷移）")
        try:
            fp = foreign_probe_dirs(cfg)
        except Unknown as e:
            raise Stop(f"輸出資料夾前次跡象無法確認（{e}），不寫核准")
        if fp:
            raise Stop(f"輸出資料夾有本控制目錄未登記的前次探測（{fp[:3]}），不寫核准（須使用者確認）")
        if exists_strict(cfg.approval_path):
            old = json.load(open(cfg.approval_path, encoding="utf-8"))
            if old.get("status") == "active":
                raise Stop("已有 active 核准，不覆寫")
        reg_p = os.path.join(cfg.ctl, "approval_ids.json")
        reg = json.load(open(reg_p, encoding="utf-8")) if exists_strict(reg_p) else {"ids": []}
        if approval_id in reg["ids"] or exists_strict(ledger_path(cfg, approval_id)):
            raise Stop("核准 ID 不可重複使用（已登記或已有帳本）")
        now = datetime.datetime.now(datetime.timezone.utc)
        rec = {"approval_id": approval_id, "stage": APPROVAL_ID, "status": "active", "plan_sha256_lf": plan_sha(cfg.plan_doc),
               "caps": CAPS, "total": TOTAL, "host": HOST, "data_root": cfg.data_root, "approved_utc": now.isoformat(),
               "expires_utc": (now + datetime.timedelta(hours=hours)).isoformat()}
        try:
            hist = pace_history(cfg)                         # 登記新 ID 之前取得（此時登記檔只含既有核准）
        except Unknown as e:
            raise Stop(f"節流歷史無法確認（{e}），不寫核准")
        reg["ids"].append(approval_id)
        _atomic(reg_p, reg)                                  # 先登記 ID 與初始帳本，再寫核准（核准存在即必有帳本）
        nl = new_ledger(cfg, approval_id); nl.update({k: hist[k] for k in ("last_go", "last_go_mono", "last_net_mono", "stale_ack")})
        _atomic(ledger_path(cfg, approval_id), nl)
        _atomic(cfg.approval_path, rec)
        return rec
    finally:
        lock_release(lk)


def status(cfg):
    out = {"guards": None, "inflight": None, "approval": None, "ledger": None}
    try:
        out["guards"] = guards_present(cfg)
    except Unknown as e:
        out["guards"] = f"無法確認：{e}"
    try:
        out["inflight"] = read_inflight(cfg)
    except Exception as e:
        out["inflight"] = f"無法讀取：{e}"
    try:
        a = json.load(open(cfg.approval_path, encoding="utf-8")); out["approval"] = {k: a.get(k) for k in ("approval_id", "status", "expires_utc")}
        L = load_ledger(cfg, a["approval_id"]); out["ledger"] = {k: L[k] for k in ("total", "by_bucket", "consec_fail", "out_dir")}
    except Exception as e:
        out["ledger"] = f"無法讀取：{e}"
    return out


def main(argv, config_factory=Config):
    try:
        cfg = config_factory()
    except Stop as e:
        print(f"停止：{e}"); return 3
    if cfg.test is not None or cfg.child_script != CHILD:
        raise SystemExit("正式執行不得帶測試設定或替身子程序")
    if len(argv) == 3 and argv[0] == "approve":
        try:
            print(json.dumps(approve(cfg, argv[1], float(argv[2])), ensure_ascii=False, indent=1))
        except (Stop, ValueError) as e:
            print(f"停止：{e}"); return 3
        return 0
    if len(argv) >= 1 and argv[0] == "status":
        print(json.dumps(status(cfg), ensure_ascii=False, indent=1)); return 0
    if len(argv) == 3 and argv[0] == "get":
        try:
            for r in get(cfg, argv[1], argv[2]):
                print(json.dumps({k: r[k] for k in ("n", "bucket", "result", "status", "bytes", "partial", "elapsed_s")}, ensure_ascii=False))
        except Stop as e:
            print(f"停止：{e}"); return 3
        return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
