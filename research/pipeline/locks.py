"""資料夾寫入鎖（2026-11-17；第 6 輪起改用作業系統檔案鎖，Codex 第 6 輪 #2）。
規則：每個寫資料的程式在整個執行期間持有它輸出資料夾的鎖（<資料夾>/.lock）；備份打包某資料夾前也要拿到該資料夾的鎖
（拿不到就延到下次，記在 batch.json 的 deferred），所以每個被打包的資料夾都是「沒有人在寫」的一致切點。
實作：POSIX 用 fcntl.flock、Windows 用 msvcrt.locking（非阻塞、排他）。鎖由作業系統綁在開啟的檔案代號上，
程序結束（含當機）時作業系統自動釋放，不需要「判斷擁有者是否已死再回收」，因此沒有回收競爭。
鎖檔本身（.lock）留在磁碟上是正常的；擁有者資訊另寫 .lock.info（僅供人看，不影響判斷）。"""
import os, time, contextlib

_HELD = {}   # token -> (路徑, 檔案物件)


def _os_lock(f):
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _os_unlock(f):
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def try_acquire(path):
    """拿到回傳 token；別的程序（或本程序的另一個持有者）持有中就回傳 None。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a+")
    try:
        _os_lock(f)
    except OSError:
        f.close()
        return None
    token = f"{os.getpid()}:{os.urandom(4).hex()}"
    _HELD[token] = (path, f)
    try:
        with open(path + ".info", "w") as g:
            g.write(f"{token} {time.strftime('%Y-%m-%dT%H:%M:%S')}\n")
    except OSError:
        pass
    return token


def release(path, token):
    item = _HELD.pop(token, None)
    if not item:
        return
    _, f = item
    try:
        _os_unlock(f)
    finally:
        f.close()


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
        time.sleep(10 if wait_seconds > 60 else 0.5)
    try:
        yield tok
    finally:
        release(path, tok)


def dir_lock(d):
    return os.path.join(d, ".lock")
