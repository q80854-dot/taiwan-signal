"""重現腳本共用的隔離設定：在匯入任何專案模組之前呼叫 setup()，匯入之後呼叫 verify()。

做法與保證（任一項不成立就以非零結束，不會「靜默連到正式環境」）：
1. 乾淨環境：第一次呼叫時以最小環境變數（只留 PATH、HOME、LANG）重新執行本程序，
   所有 DATABASE_URL、Telegram、行情憑證、webhook secret、代理變數都不會帶進來。
2. 停用 python-dotenv：專案 config.py 匯入時會 load_dotenv()，這裡先換成空函式，.env 不會被讀。
3. 攔截網路：socket 的 connect／connect_ex／getaddrinfo／create_connection 一律丟例外
   （含 DNS 與本機 loopback、AF_UNIX）。限制：未攔截 sendto 等無連線 API；本腳本與受測程式路徑不使用它們。
4. DB 指向新建暫存 SQLite。
5. verify() 以明確條件檢查（不用 assert，python -O 也有效）：state_store 走 SQLite 且路徑在暫存目錄、
   config 生效後的 Telegram token 為空、dotenv 為替身、外連實際被擋。
6. 核對受測程式（docs/unified 以外）與預期 SHA 的內容完全相同（HEAD 可以是只多了 docs/unified 的後續提交），
   且沒有已修改或未追蹤的檔案（防止匯入被同名檔遮蔽）；
   git 指令失敗即中止（--any-sha 可跳過 SHA／乾淨度核對，輸出會標明）。
7. 重新執行後再核對：必須是 -I 模式，且環境變數只有白名單內的鍵。
限制：本腳本會匯入 app（因此也會執行會員模組的程式碼，與既有 pytest 相同），但不讀出、不輸出任何會員或站主資料。
"""
import os, sys, socket, subprocess, tempfile, types, platform, datetime, hashlib

EXPECTED_SHA = "a0bb1c6d21cb80e46577fd359337e254e062ad97"
_TMP = None


def _die(msg):
    print("ISOLATION_FAIL", msg); sys.stdout.flush(); os._exit(2)


_ENV_OK = {"PATH", "HOME", "LANG", "REPRO_CLEAN_ENV", "LC_CTYPE"}   # LC_CTYPE 由 Python 啟動時自動加入（PEP 538 locale coercion）


def _reexec_clean():
    if os.environ.get("REPRO_CLEAN_ENV") == "1":
        extra = sorted(set(os.environ) - _ENV_OK)
        if not sys.flags.isolated or extra:
            _die(f"不是乾淨的重新執行：isolated={sys.flags.isolated} 多出的環境變數={extra}")
        return
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
    env["REPRO_CLEAN_ENV"] = "1"
    os.execve(sys.executable, [sys.executable, "-I"] + sys.argv, env)


def _block_network():
    def refuse(*a, **k):
        raise ConnectionRefusedError("[repro 隔離] 禁止任何網路連線")
    socket.socket.connect = refuse
    socket.socket.connect_ex = refuse
    socket.getaddrinfo = refuse
    socket.create_connection = refuse


def setup(repo):
    global _TMP
    _reexec_clean()
    repo = os.path.abspath(repo)
    r1 = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], capture_output=True, text=True)
    r2 = subprocess.run(["git", "-C", repo, "status", "--porcelain", "--untracked-files=all", "--", ".",
                         ":(exclude)docs/unified"], capture_output=True, text=True)
    r3 = subprocess.run(["git", "-C", repo, "diff", "--quiet", EXPECTED_SHA, "HEAD", "--", ".",
                         ":(exclude)docs/unified"], capture_output=True, text=True)
    if r1.returncode or r2.returncode or r3.returncode not in (0, 1):
        _die(f"git 指令失敗：rev-parse={r1.returncode} status={r2.returncode} diff={r3.returncode}")
    head, dirty, code_differs = r1.stdout.strip(), r2.stdout.strip(), r3.returncode == 1
    any_sha = "--any-sha" in sys.argv
    if (code_differs or dirty) and not any_sha:
        _die(f"HEAD={head}：受測程式與 {EXPECTED_SHA} 不同={code_differs}、有未提交或未追蹤檔={bool(dirty)}（其他版本請加 --any-sha）")
    sys.modules["dotenv"] = types.SimpleNamespace(load_dotenv=lambda *a, **k: False, dotenv_values=lambda *a, **k: {},
                                                  _repro_stub=True)
    _TMP = tempfile.mkdtemp(prefix="repro_")
    os.environ.update(DB_PATH=os.path.join(_TMP, "t.db"), DISABLE_SCHEDULER="1")
    _block_network()
    sys.path.insert(0, repo)
    import config
    config.SYSTEM["db_path"] = os.path.join(_TMP, "t.db")
    me = hashlib.sha256(open(sys.argv[0], "rb").read()).hexdigest()[:12]
    from importlib import metadata as _md
    vers = " ".join(f"{n}={_md.version(n)}" for n in ("flask", "werkzeug"))
    print(f"RUN sha={head} code_equals={EXPECTED_SHA[:7]}{' (any-sha)' if code_differs or dirty else ''} script_sha256={me} "
          f"python={platform.python_version()} {vers} "
          f"at={datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}")


def verify():
    import config, state_store
    if state_store.USE_PG or state_store.DATABASE_URL:
        _die("state_store 不是 SQLite")
    tmp = os.path.realpath(_TMP)
    if os.path.commonpath([os.path.realpath(state_store.DB_PATH), tmp]) != tmp:
        _die(f"SQLite 路徑不在暫存目錄：{state_store.DB_PATH}")
    if getattr(config, "TELEGRAM_BOT_TOKEN", None) != "" or getattr(config, "TELEGRAM_CHAT_ID", None) != "":
        _die("config 生效後的 Telegram 設定不為空")
    if not getattr(sys.modules.get("dotenv"), "_repro_stub", False):
        _die("dotenv 不是替身")
    try:
        socket.create_connection(("1.1.1.1", 443), timeout=1)
        _die("外連沒有被擋")
    except ConnectionRefusedError as e:
        if "repro 隔離" not in str(e):
            _die(f"外連被擋但不是隔離層：{e}")
    print("RUN isolation=ok（-I 乾淨環境、dotenv 替身、SQLite 在暫存目錄、Telegram 設定為空、socket 連線與 DNS 已攔截）")


class Results:
    def __init__(self):
        self.rows = []

    def check(self, name, ok, detail):
        self.rows.append((name, bool(ok)))
        print("OUT", name, "REPRODUCED" if ok else "NOT_REPRODUCED", "|", detail)

    def finish(self):
        bad = [n for n, ok in self.rows if not ok]
        print("SUMMARY", f"{len(self.rows) - len(bad)}/{len(self.rows)} 重現", ("未重現：" + ",".join(bad)) if bad else "")
        sys.stdout.flush()
        os._exit(0 if not bad else 1)   # 全部重現＝0；任一項沒重現（例如已修好）＝1；隔離失敗＝2
