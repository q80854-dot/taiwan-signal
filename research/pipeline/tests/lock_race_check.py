"""多程序鎖競爭測試（2026-11-17，Codex 第 5 輪 #5）：6 個程序各搶 40 次同一把鎖（含擁有者已死的殘留鎖），檢查從未同時進入。
用法：python tests/lock_race_check.py <空的暫存資料夾>"""
import os, sys, time, random, subprocess
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if len(sys.argv) > 3 and sys.argv[1] == "worker":
    sys.path.insert(0, HERE); import locks
    p, log = sys.argv[2], sys.argv[3]
    for i in range(40):
        tok = None
        while not tok:
            tok = locks.try_acquire(p)
            if not tok:
                time.sleep(random.random() * 0.01)
        open(log, "a").write(f"E{os.getpid()}\n"); time.sleep(random.random() * 0.005); open(log, "a").write(f"X{os.getpid()}\n")
        locks.release(p, tok)
    sys.exit(0)
root = os.path.abspath(sys.argv[1]); bad_total = 0
for case, stale in (("normal", False), ("stale", True)):
    d = os.path.join(root, case); os.makedirs(d); lk = os.path.join(d, ".lock"); log = os.path.join(d, "log")
    if stale:
        open(lk, "w").write("999999:dead")
    ps = [subprocess.Popen([sys.executable, __file__, "worker", lk, log]) for _ in range(6)]
    [p.wait() for p in ps]
    inside, bad = None, 0
    for l in open(log).read().split():
        if l[0] == "E":
            bad += inside is not None; inside = l[1:]
        else:
            bad += inside != l[1:]; inside = None
    print(case, "進入次數", sum(1 for l in open(log).read().split() if l[0] == "E"), "違反互斥", bad)
    bad_total += bad
print("全部通過" if not bad_total else "失敗"); sys.exit(1 if bad_total else 0)
