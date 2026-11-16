"""資料夾寫入鎖（2026-11-17，Codex 第 3 輪 #5、#11）。
規則：每個寫資料的程式在整個執行期間持有它輸出資料夾的鎖（<資料夾>/.lock，內容＝程序編號:隨機碼）；
備份打包某資料夾前也要拿到該資料夾的鎖（拿不到就把該資料夾延到下次，記在 batch.json 的 deferred），
所以每個被打包的資料夾都是「沒有人在寫」的一致切點。鎖只在擁有者程序已不存在時才回收（保留 .stale 證據），只刪自己的鎖。"""
import os, time, contextlib


def pid_alive(pid):
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code)); k.CloseHandle(h)
        return code.value == 259                          # STILL_ACTIVE
    try:
        os.kill(pid, 0); return True
    except OSError:
        return False


def _owner(path):
    try:
        return int(open(path).read().split(":")[0])
    except Exception:
        return None


def try_acquire(path):
    """拿到回傳 token，拿不到（有活著的擁有者）回傳 None。
    殘留鎖回收要先取得 <鎖>.recover（排他），並在持有期間重新確認擁有者已死，才搬走舊鎖（Codex 第 4 輪 #6：避免兩個回收者互搬）。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    token = f"{os.getpid()}:{os.urandom(4).hex()}"
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, token.encode()); os.close(fd)
            return token
        except FileExistsError:
            owner = _owner(path)
            if owner == os.getpid() or (owner is not None and pid_alive(owner)):
                return None
            rec = path + ".recover"
            try:
                fd = os.open(rec, os.O_CREAT | os.O_EXCL | os.O_WRONLY); os.write(fd, token.encode()); os.close(fd)
            except FileExistsError:
                ro = _owner(rec)
                if ro is not None and not pid_alive(ro):
                    try:
                        os.replace(rec, rec + f".stale_{ro}_{os.urandom(2).hex()}")
                    except FileNotFoundError:
                        pass
                time.sleep(1); continue
            try:
                o2 = _owner(path)                              # 持有回收鎖後再確認一次
                if os.path.exists(path) and (o2 is None or not pid_alive(o2)) and o2 != os.getpid():
                    os.replace(path, path + f".stale_{o2}_{os.urandom(2).hex()}")
            finally:
                os.remove(rec)
    return None


def release(path, token):
    try:
        if open(path).read() == token:
            os.remove(path)
    except FileNotFoundError:
        pass


@contextlib.contextmanager
def held(path, wait_seconds=0):
    """持有鎖；wait_seconds>0 時最多等待這麼久，否則拿不到就丟例外。"""
    t0 = time.time()
    while True:
        tok = try_acquire(path)
        if tok:
            break
        if time.time() - t0 >= wait_seconds:
            raise SystemExit(f"拿不到鎖 {path}（另一個程序正在寫入）")
        time.sleep(10)
    try:
        yield tok
    finally:
        release(path, tok)


def dir_lock(d):
    return os.path.join(d, ".lock")
