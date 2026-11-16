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


def _create(path, token):
    """原子建立「已含內容」的鎖檔（Codex 第 5 輪 #5）：先寫暫存檔，再以硬連結建立鎖路徑；鎖檔一出現就一定有擁有者。"""
    tmp = f"{path}.tmp_{os.getpid()}_{os.urandom(3).hex()}"
    with open(tmp, "w") as f:
        f.write(token)
    try:
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    finally:
        os.remove(tmp)


def _dead(path):
    """擁有者確定已不存在才算殘留；讀不到擁有者（理論上不會發生）時，只有超過 1 小時才算殘留。"""
    o = _owner(path)
    if o is None:
        try:
            return time.time() - os.path.getmtime(path) > 3600
        except FileNotFoundError:
            return False
    return o != os.getpid() and not pid_alive(o)


def try_acquire(path):
    """拿到回傳 token，拿不到（有活著的擁有者）回傳 None。
    殘留鎖回收：先取得 <鎖>.recover（同樣原子建立），持有期間重新確認擁有者已死才搬走舊鎖；
    recover 鎖本身殘留時，搬走後重新競爭建立，只有一個程序能建立成功。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    token = f"{os.getpid()}:{os.urandom(4).hex()}"
    rec = path + ".recover"
    for _ in range(5):
        if _create(path, token):
            return token
        if not _dead(path):
            return None
        if not _create(rec, token):
            if _dead(rec):
                try:
                    os.replace(rec, rec + f".stale_{os.urandom(3).hex()}")
                except FileNotFoundError:
                    pass
            time.sleep(0.5); continue
        try:
            if os.path.exists(path) and _dead(path):
                os.replace(path, path + f".stale_{_owner(path)}_{os.urandom(2).hex()}")
        finally:
            release(rec, token)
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
