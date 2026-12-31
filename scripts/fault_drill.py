#!/usr/bin/env python3
"""故障模擬（本機用，每月重跑一次）：真的啟動網站，接臨時資料庫，斷外網，依序製造四種故障並計時。

    python scripts/fault_drill.py            # 完整版約 8 分鐘；加 --fast 約 90 秒（每次故障 20 秒）

- 只碰自己建立的臨時資料庫與本機迴路，整段在隔離的網路空間裡跑，連不到正式環境，也連不到任何外部來源
  （所以同時也在驗「所有來源都連不上」時網站能不能回應）。需要 root、unshare 與 PostgreSQL 16。
- 故障：資料庫拒絕連線、資料庫接受連線但不回應、工作程序被強制關掉、整個服務被強制關掉後重開。
- 量：故障期間網站有沒有回應、幾秒發現、恢復後幾秒正常；最後核對已確認寫入的資料有沒有少或重複，
  以及可用率紀錄（uptime.py）有沒有照實記下中斷。結果抄進 docs/ops/DRILLS.md。
"""
import asyncio, fcntl, json, os, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("PG_BIN", "/usr/lib/postgresql/16/bin")


def outer():
    """先把臨時資料庫開好，再進到沒有外網的網路空間跑 inner。結束一定關掉並刪除臨時資料庫。"""
    d = tempfile.mkdtemp(prefix="fault_drill_", dir="/var/tmp")
    os.chmod(d, 0o755); os.mkdir(f"{d}/pg"); shutil.chown(f"{d}/pg", "postgres")      # 紀錄檔放外層，資料庫放 pg
    su = lambda c: subprocess.run(["su", "postgres", "-c", c], check=True, stdout=subprocess.DEVNULL)
    try:
        su(f"{BIN}/initdb -D {d}/pg/d -A trust -U bench")
        su(f"{BIN}/pg_ctl -D {d}/pg/d -o '-c listen_addresses= -k {d}/pg' -l {d}/pg/log -w start")
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy") and not k.startswith(("DATABASE_URL", "TELEGRAM_", "SMTP_", "BACKUP_SMTP"))}
        env.update(PGSOCK=f"{d}/pg", OUT=d, FAST="1" if "--fast" in sys.argv else "", PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(["unshare", "-rn", sys.executable, os.path.abspath(__file__), "--inner"], env=env, cwd=d).returncode
    finally:
        try:
            su(f"{BIN}/pg_ctl -D {d}/pg/d -m fast -w stop")
        finally:
            shutil.rmtree(d, ignore_errors=True)


async def proxy(sock, mode_file):
    """資料庫前面的開關：ok 照常轉送、refuse 直接切斷、hang 收下但不回應。"""
    mode = lambda: open(mode_file).read().strip()
    conns = set()

    async def pump(r, w):
        try:
            while b := await r.read(65536):
                while mode() == "hang":
                    await asyncio.sleep(.05)
                w.write(b); await w.drain()
        except Exception:
            pass
        finally:
            w.close()

    async def on(r, w):
        if mode() == "refuse":
            return w.close()
        while mode() == "hang":
            await asyncio.sleep(.05)
        pr, pw = await asyncio.open_unix_connection(sock); conns.add((w, pw))
        await asyncio.gather(pump(r, pw), pump(pr, w)); conns.discard((w, pw))
    await asyncio.start_server(on, "127.0.0.1", 6543)
    while True:
        await asyncio.sleep(.05)
        if mode() == "refuse":
            for a, b in list(conns):
                a.close(); b.close()


def inner():
    x = socket.socket(); fcntl.ioctl(x, 0x8914, struct.pack("16sh", b"lo", 0x41)); x.close()
    assert [n for _, n in socket.if_nameindex()] == ["lo"], "必須在沒有外網的網路空間裡跑"
    D, OUT = os.environ["PGSOCK"], os.environ["OUT"]
    W = ROOT
    FAST = os.environ.get("FAST") == "1"
    HOLD = 20 if FAST else 80
    MODE = f"{OUT}/mode"; open(MODE, "w").write("ok")
    threading.Thread(target=lambda: asyncio.run(proxy(f"{D}/.s.PGSQL.5432", MODE)), daemon=True).start()
    env = {**os.environ, "DATABASE_URL": "postgresql://bench@127.0.0.1:6543/postgres", "PORT": "8088", "PYTHONUNBUFFERED": "1"}
    env.pop("DISABLE_SCHEDULER", None)
    env.update(GOOGLE_CLIENT_ID="drill", GOOGLE_CLIENT_SECRET="drill", SESSION_SECRET="drill" * 8, OWNER_EMAILS="owner@example.com")
    COOKIE = {}
    LOG = open(f"{OUT}/server.log", "ab")
    B = "http://127.0.0.1:8088"
    rec, stop = [], threading.Event()
    def srv(): return subprocess.Popen(["gunicorn", "app:app", "-c", "gunicorn.conf.py", "-b", "127.0.0.1:8088"], cwd=W, env=env, stdout=LOG, stderr=LOG, start_new_session=True)
    def get(p, to=12):
        t = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "Mozilla/5.0", **COOKIE}), timeout=to) as r: c = r.status; r.read()
        except urllib.error.HTTPError as e: c = e.code
        except Exception: c = 0
        return c, time.time() - t, t
    def probe(p, gap):
        while not stop.is_set():
            c, d, t = get(p); rec.append((t, p, c, d)); time.sleep(gap)
    def wait_ok(p, to=120, code=200):
        t = time.time()
        while time.time() - t < to:
            if get(p, 5)[0] == code: return time.time() - t
            time.sleep(.2)
        return None
    import psycopg2
    def direct(q, a=()):
        with psycopg2.connect(host=D, user="bench", dbname="postgres") as c, c.cursor() as k:
            k.execute(q, a); return k.fetchall() if k.description else None
    acked, wfail = [], []
    def writer():
        i = 0; cn = None
        while not stop.is_set():
            i += 1
            while not stop.is_set():
                try:
                    if cn is None: cn = psycopg2.connect(host="127.0.0.1", port=6543, user="bench", dbname="postgres", connect_timeout=3, options="-c statement_timeout=3000", tcp_user_timeout=4000); cn.autocommit = False
                    with cn.cursor() as k: k.execute("INSERT INTO meta(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", (f"drill:{i}", json.dumps(i)))
                    cn.commit(); acked.append(i); break
                except Exception:
                    wfail.append(time.time())
                    try: cn.close()
                    except Exception: pass
                    cn = None; time.sleep(.5)
            time.sleep(.25)
    def loglines(t0, words):
        out = []
        for x in open(f"{OUT}/server.log", encoding="utf-8", errors="replace"):
            try: ts = time.mktime(time.strptime(x[:19], "%Y-%m-%d %H:%M:%S")) + int(x[20:23]) / 1000
            except Exception: continue
            if ts >= t0 and any(w in x for w in words): out.append((ts - t0, x.strip()[24:190]))
        return out
    def stat(a, b, p):
        v = [(c, d) for t, q, c, d in rec if q == p and a <= t < b]; ok = sum(c == 200 for c, _ in v); ds = sorted(d for _, d in v)
        return f"{ok}/{len(v)} 成功，最慢 {ds[-1]:.1f} 秒" if v else "沒有樣本"
    def codes(a, b):
        out = {}
        for t, q, c, _ in rec:
            if q in M and a <= t < b: out[f"{q} {c}"] = out.get(f"{q} {c}", 0) + 1
        return "、".join(f"{k}×{v}" for k, v in sorted(out.items()))
    P = ("/healthz", "/", "/api/public/pulse")
    M = ("/api/me", "/api/my/watchlist")                       # 登入後才有的頁面資料（第二輪，1/1）
    g = srv(); up = wait_ok("/healthz"); print(f"啟動到能回應 {up:.1f} 秒", flush=True)
    mk = ("import time, members; members.upsert_member('drill-m', 'drill@example.com', '演練'); "
          "print('CK' + members.COOKIE + '=' + members.sign({'sub': 'drill-m', 'exp': int(time.time()) + 7200}))")
    ck = subprocess.run([sys.executable, "-c", mk], cwd=W, env={**env, "DISABLE_SCHEDULER": "1"}, capture_output=True, text=True).stdout
    COOKIE["Cookie"] = ck.rsplit("CK", 1)[1].strip()
    def body(p):
        with urllib.request.urlopen(urllib.request.Request(B + p, headers={"User-Agent": "Mozilla/5.0", **COOKIE}), timeout=12) as r: return r.read().decode()
    print("登入後", *(f"{p} {get(p)[0]}" for p in M), "，未登入", end=" ")
    keep = COOKIE.pop("Cookie"); print(get("/api/my/watchlist")[0], flush=True); COOKIE["Cookie"] = keep
    before = {p: body(p) for p in M}
    for p in M: threading.Thread(target=probe, args=(p, 1), daemon=True).start()
    for p, gap in zip(P, (.25, .5, 1)): threading.Thread(target=probe, args=(p, gap), daemon=True).start()
    threading.Thread(target=writer, daemon=True).start()
    time.sleep(5 if FAST else 65)
    for name, md in (("資料庫拒絕連線", "refuse"), ("資料庫不回應", "hang")):
        a = time.time(); open(MODE, "w").write(md); time.sleep(HOLD); b = time.time(); n = len(acked); open(MODE, "w").write("ok")
        while len(acked) == n and time.time() - b < 60: time.sleep(.05)
        w = time.time() - b
        r = None
        while time.time() - b < 90:
            x = get("/api/public/summary")[0]
            if x == 200: r = time.time() - b; break
            time.sleep(.2)
        L = loglines(a, ("db_guard", "資料庫", "OperationalError", "connection"))
        print(f"{name} {b-a:.0f} 秒", *(f"  {p}：{stat(a, b, p)}" for p in P + M), f"  登入頁面故障期間各種回應：{codes(a, b)}", f"  程式第一次記下異常：{L[0][0]:.1f} 秒後，{L[0][1][:110]}" if L else "  日誌沒有記下異常", f"  恢復後 {w:.1f} 秒寫得進去，公開摘要 {r if r is None else round(r,1)} 秒", sep="\n", flush=True)
        time.sleep(5 if FAST else 62)
    def workers(): return [int(x) for x in subprocess.run(["pgrep", "-P", str(g.pid)], capture_output=True, text=True).stdout.split()]
    for name, who in (("工作程序被強制關掉", "worker"), ("整個服務被強制關掉後重開", "all")):
        a = time.time()
        if who == "worker": [os.kill(x, signal.SIGKILL) for x in workers()]
        else: os.killpg(g.pid, signal.SIGKILL); g.wait(); g = srv()
        time.sleep(.5); r = wait_ok("/healthz"); b = time.time()
        wait_ok("/api/public/pulse")
        print(f"{name}：{b-a:.1f} 秒恢復回應，公開資料 {time.time()-a:.1f} 秒", flush=True); time.sleep(5 if FAST else 62)
    stop.set(); time.sleep(4)
    n, d = direct("SELECT COUNT(*), COUNT(DISTINCT key) FROM meta WHERE key LIKE %s", ("drill:%",))[0]
    have = {int(k[0].split(":")[1]) for k in direct("SELECT key FROM meta WHERE key LIKE %s", ("drill:%",))}
    print(f"已確認寫入 {len(acked)} 筆，資料庫裡 {n} 筆、不重複 {d} 筆，遺失 {len(set(acked) - have)} 筆；中途寫入失敗並重試 {len(wfail)} 次")
    ups = direct("SELECT key, value FROM meta WHERE key LIKE %s", ("up_day:%",)); bits = 0
    for _, v in ups: bits |= int(json.loads(v)["b"], 16)
    mins = [i for i in range(1441) if bits >> i & 1]
    print(f"可用率紀錄 {len(ups)} 個程序，記到的分鐘 {mins}")
    print("全部故障過後，登入頁面內容和故障前", "一致" if all(json.loads(body(p)).keys() == json.loads(before[p]).keys() for p in M) else "不同")
    os.killpg(g.pid, signal.SIGTERM)


if __name__ == "__main__":
    sys.exit(inner() if "--inner" in sys.argv else outer())
