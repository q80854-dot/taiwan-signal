"""回歸測試（2026-11-17，Codex 第 3、4 輪）：還原、備份鏈、隔離、鎖、pending、publish。不碰正式資料、不連網。
用法：python tests/regression_restore_backup.py <空的暫存資料夾>（在 research/pipeline 下執行）。任何斷言失敗 → 非零結束碼。"""
import os, sys, tarfile, io, hashlib, zipfile, json, shutil, subprocess, datetime, gzip
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
S = os.path.abspath(sys.argv[1]); D = S + "/drive"; B = S + "/build"
for d in (S + "/drive", B):
    os.makedirs(d, exist_ok=True)
FAILS = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label, flush=True)
    if not cond:
        FAILS.append(label)


def call(mod, fn, data, extra_env=None):
    code = (f"import sys;sys.path.insert(0,{HERE!r});" + PRE + f"import {mod} as M\n"
            f"try:\n    getattr(M,{fn!r})()\nexcept getattr(__import__('restore_from_drive'),'Fail') as e:\n    print('FAIL',e);sys.exit(1)")
    env = dict(os.environ, TS_DRIVE=D, TS_DATA=data, **(extra_env or {}))
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=HERE)
    return r.returncode, (r.stdout + r.stderr)


def mk_tar(path, files):
    with tarfile.open(path, "w:xz") as t:
        for n, b in files.items():
            ti = tarfile.TarInfo(n); ti.size = len(b); t.addfile(ti, io.BytesIO(b))


# ---- 夾具：一個雲端封存＋證交所電腦端資料
mk_tar(B + "/A.tar.xz", {"fm/raw/a.json": b"1", "fm/raw/b.json": b"bad", "fm/manifest.jsonl": b'{"x":1}\n'})
b = open(B + "/A.tar.xz", "rb").read(); os.makedirs(D + "/01/A"); open(D + "/01/A/A.tar.xz.p000", "wb").write(b)
shaA = hashlib.sha256(b).hexdigest(); open(D + "/01/A/README.txt", "w").write(shaA)
pd = D + "/03_電腦抓取_官方資料/pit_parts_2008起_20261115"; os.makedirs(pd)
zipfile.ZipFile(B + "/pit_upload.zip", "w").writestr("x.csv", "p"); zb = open(B + "/pit_upload.zip", "rb").read()
open(pd + "/pit_upload.zip.p000", "wb").write(zb)
open(pd + "/parts_sha256.txt", "w").write(f"pit_upload.zip.p000 {len(zb)} {hashlib.sha256(zb).hexdigest()}\nWHOLE pit_upload.zip {len(zb)} {hashlib.sha256(zb).hexdigest()}\n")
tw = D + "/03_電腦抓取_官方資料/twse_raw_2008起_分卷_20261114"; os.makedirs(tw); zipfile.ZipFile(tw + "/t.zip", "w").writestr("t.csv", "t")
zipfile.ZipFile(D + "/03_電腦抓取_官方資料/isin_raw.zip", "w").writestr("i.csv", "i")
os.makedirs(D + "/02_每日增量備份")
PRE = (f"import restore_from_drive as r;r.CLOUD_SETS=[('01/A','A.tar.xz','r:xz','{shaA}')];"
       f"r.TWSE_RAW_EXPECTED={{'t.zip':{os.path.getsize(tw + '/t.zip')}}};"
       f"r.ISIN=('03_電腦抓取_官方資料/isin_raw.zip',{os.path.getsize(D + '/03_電腦抓取_官方資料/isin_raw.zip')});")
data = S + "/data"
rc, o = call("restore_from_drive", "run", data); check(rc == 0, "A 還原成功")
rc, o = call("restore_from_drive", "publish", data); check(rc == 0, "A 發布成功")
rc, o = call("backup", "seed", data); check(rc == 0, "A seed 成功")
rc, o = call("backup", "seed", data)
logs = [json.loads(l) for l in open(data + "/_backup/batches.jsonl")]
check(sum(r["state"] == "base_from_restore" for r in logs) == 1, "K seed 重跑不重複建基底")
# B 隔離＋新增＋manifest 追加
os.makedirs(data + "/fm/raw/_quarantine"); os.replace(data + "/fm/raw/b.json", data + "/fm/raw/_quarantine/b.json.q1")
open(data + "/fm/raw/c.json", "w").write("new"); open(data + "/fm/manifest.jsonl", "a").write('{"y":2}\n')
rc, o = call("backup", "run", data); check(rc == 0, "B 備份成功")
head = json.load(open(D + "/02_每日增量備份/PC_HEAD.json"))["head"]
bj = json.load(open(f"{D}/02_每日增量備份/{head}/batch.json"))
check(bj["deleted"] == ["fm/raw/b.json"] and bj["base"] and bj["parent"].startswith("restore:"), "B 移除清單與基底已記錄")
# C 資料夾被活著的程序鎖住 → 延後
import locks as _locks                                    # 由本測試程序真的持有作業系統鎖
_tok = _locks.try_acquire(data + "/fm/.lock"); open(data + "/fm/raw/d.json", "w").write("d")
os.makedirs(data + "/tpex"); open(data + "/tpex/e.json", "w").write("e")
rc, o = call("backup", "run", data)
head = json.load(open(D + "/02_每日增量備份/PC_HEAD.json"))["head"]
check(rc == 0 and json.load(open(f"{D}/02_每日增量備份/{head}/batch.json"))["deferred_dirs"] == ["fm"], "C 被鎖資料夾延後")
_locks.release(data + "/fm/.lock", _tok); os.remove(data + "/fm/.lock")
# O 殘留鎖（擁有者已死）可回收
open(data + "/fm/.lock", "w").write("999999:dead")
rc, o = call("backup", "run", data); check(rc == 0 and "延後 []" in o, "O 殘留鎖回收並備份 fm")
# J 提交中斷：刪掉最後一筆 batch log → 下次對帳補記，不分叉
lines = open(data + "/_backup/batches.jsonl").read().splitlines()
open(data + "/_backup/batches.jsonl", "w").write("\n".join(lines[:-1]) + "\n")
open(data + "/tpex/f.json", "w").write("f")
rc, o = call("backup", "run", data); check(rc == 0 and "已補記中斷的批次" in o, "J 中斷後對帳補記")
# E 全新還原（指定預期 HEAD）＋演練比對
head = json.load(open(D + "/02_每日增量備份/PC_HEAD.json"))["head"]
d2 = S + "/data2"
rc, o = call("restore_from_drive", "run", d2, {"TS_EXPECT_HEAD": head}); check(rc == 0, "E 全新還原成功（鏈無分叉）")
T = d2 + "/_restore/" + [x for x in os.listdir(d2 + "/_restore") if x.startswith("tree_")][0]
check(not os.path.exists(T + "/fm/raw/b.json") and os.path.exists(T + "/fm/raw/_quarantine/b.json.q1"), "E 隔離檔不復活、證據保留")
r = subprocess.run([sys.executable, HERE + "/drill_compare.py", d2, data], capture_output=True, text=True)
check(r.returncode == 0, "E 演練比對通過")
rc, o = call("restore_from_drive", "run", S + "/d_h", {"TS_EXPECT_HEAD": "20990101_000000_ffff_pc"}); check(rc != 0, "H 預期 HEAD 不符即失敗")
# F 移除清單逃出暫存區
p = f"{D}/02_每日增量備份/{head}/batch.json"; orig = open(p).read(); m = json.loads(orig)
open(S + "/victim.txt", "w").write("v"); m["deleted"] = ["../../../victim.txt"]; open(p, "w").write(json.dumps(m))
rc, o = call("restore_from_drive", "run", S + "/d_f"); check(rc != 0 and os.path.exists(S + "/victim.txt"), "F 不安全移除路徑被拒、外部檔未被刪")
open(p, "w").write(orig)
# I 缺父批次
m = json.loads(orig); m["parent"] = "20990101_000000_ffff_pc"; open(p, "w").write(json.dumps(m))
rc, o = call("restore_from_drive", "run", S + "/d_i"); check(rc != 0, "I 缺父批次即失敗"); open(p, "w").write(orig)
# G 只剩 HEAD、批次全不見
hold = S + "/hold"; os.makedirs(hold)
for x in os.listdir(D + "/02_每日增量備份"):
    if x.endswith("_pc"):
        shutil.move(f"{D}/02_每日增量備份/{x}", f"{hold}/{x}")
rc, o = call("restore_from_drive", "run", S + "/d_g"); check(rc != 0, "G 只剩 HEAD 時失敗")
for x in os.listdir(hold):
    shutil.move(f"{hold}/{x}", f"{D}/02_每日增量備份/{x}")
# N publish 衝突與雙邊缺檔
os.makedirs(d2 + "/fm/raw", exist_ok=True); open(d2 + "/fm/raw/a.json", "w").write("DIFFERENT")
rc, o = call("restore_from_drive", "publish", d2); check(rc != 0 and not os.path.exists(d2 + "/fm/raw/c.json"), "N 衝突時不動正式資料夾")
os.remove(d2 + "/fm/raw/a.json"); os.remove(T + "/fm/raw/a.json")
rc, o = call("restore_from_drive", "publish", d2); check(rc != 0, "N 雙邊缺檔即失敗")
# L 多格式：好 .json.gz＋壞 .json → done 且最後紀錄 ok
os.environ["TS_DATA"] = S + "/dl"
import store
raw = S + "/dl/x/raw"; os.makedirs(raw); man = store.Manifest(S + "/dl/x/manifest.jsonl")
body = b'{"status":200,"data":[{"date":"2026-11-13","v":1}]}'
store.write_raw(raw, "N1", body); man.append({"name": "N1", "ok": True, "state": "validated", "sha256": hashlib.sha256(body).hexdigest()})
open(raw + "/N1.json", "w").write("broken")
st, _ = store.check_existing(raw, "N1", man, store.finmind_validator("2026-11-13"))
check(st == "done" and store.Manifest(S + "/dl/x/manifest.jsonl").last["N1"]["ok"], "L 一好一壞：隔離壞檔、請求仍為 ok")
# M pending 證據可攜（以相對路徑在新根目錄解析）
os.makedirs(S + "/dl/cal", exist_ok=True)
today = datetime.date.today(); days = [(today - datetime.timedelta(days=i)).isoformat() for i in range(20, 0, -1)]
json.dump({"dates": days}, open(S + "/dl/cal/trading_dates.json", "w"))
q = days[-2]; eb = b'{"status":200,"data":[]}'
ev = store.write_pending(raw, f"DS__D{q}", eb)
man.append({"name": f"DS__D{q}", "ok": False, "state": "pending_empty", "evidence": ev, "query_date": q,
            "url": f"https://api.finmindtrade.com/api/v4/data?dataset=DS&start_date={q}",
            "sha256": hashlib.sha256(eb).hexdigest(), "first_pending_utc": store.now_utc()})
shutil.copytree(S + "/dl", S + "/dl_moved"); shutil.rmtree(S + "/dl")
os.environ["TS_DATA"] = S + "/dl_moved"
import importlib, paths
importlib.reload(paths)
import cal_util; importlib.reload(cal_util)
import verify_restore; importlib.reload(verify_restore)
r0 = store.Manifest(S + "/dl_moved/x/manifest.jsonl").last[f"DS__D{q}"]
check(verify_restore.pending_ok(S + "/dl_moved/x/raw", r0, f"DS__D{q}"), "M pending 證據搬到新根目錄仍可驗")
# ---- 第 5 輪新增 ----
r_ok = dict(r0)
check(not verify_restore.pending_ok(S + "/dl_moved/x/raw", r_ok, f"OTHER__D{q}"), "M2 pending 名稱／資料集不符即失敗")
r_old = dict(r0); r_old["first_pending_utc"] = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=21, hours=23)).isoformat()
check(not verify_restore.pending_ok(S + "/dl_moved/x/raw", r_old, f"DS__D{q}"), "M3 待查 21 天 23 小時即逾期")
# pending → failed → pending 保留首次時間（直接驗 finmind_fetch 的沿用規則）
import finmind_fetch
man2 = store.Manifest(S + "/dl_moved/x/manifest2.jsonl"); t0 = "2026-01-01T00:00:00+00:00"
man2.append({"name": "Z", "ok": False, "state": "pending_empty", "first_pending_utc": t0})
finmind_fetch.fetch = lambda url: (False, b"", {"status": None, "msg": "x"})
finmind_fetch.PACE = 0
finmind_fetch.save(S + "/dl_moved/x/raw", man2, "Z", "u", "daily", want_date=q, pending_empty=True)
finmind_fetch.fetch = lambda url: (True, b'{"status":200,"data":[]}', {"status": 200, "data": []})
finmind_fetch.save(S + "/dl_moved/x/raw", man2, "Z", "u", "daily", want_date=q, pending_empty=True)
check(man2.last["Z"].get("first_pending_utc") == t0, "M4 待查→失敗→待查 保留首次時間")
# verify 真正 CLI：好檔通過、壞檔失敗（.json 與 .json.gz）
V = S + "/vcli"; os.makedirs(V + "/x/raw")
good = b'{"status":200,"data":[]}'
open(V + "/x/raw/G1.json", "wb").write(good); store.write_raw(V + "/x/raw", "G2", good)
open(V + "/x/manifest.jsonl", "w").write("".join(json.dumps({"name": n, "ok": True, "state": "validated", "sha256": hashlib.sha256(good).hexdigest()}) + "\n" for n in ("G1", "G2")))
r = subprocess.run([sys.executable, HERE + "/verify_restore.py", "x/manifest.jsonl"], env=dict(os.environ, TS_DATA=V), capture_output=True, text=True)
check(r.returncode == 0 and "全部通過" in r.stdout, "V1 verify CLI：.json 與 .json.gz 正確檔通過")
open(V + "/x/raw/G1.json", "wb").write(b"tampered")
r = subprocess.run([sys.executable, HERE + "/verify_restore.py", "x/manifest.jsonl"], env=dict(os.environ, TS_DATA=V), capture_output=True, text=True)
check(r.returncode != 0 and "sha_mismatch" in r.stdout, "V2 verify CLI：竄改檔失敗")
# qc/ 不備份、演練仍通過
os.makedirs(data + "/qc"); open(data + "/qc/report.json", "w").write("{}")
rc, o = call("backup", "run", data); check(rc == 0, "Q1 有 qc/ 時備份成功")
head = json.load(open(D + "/02_每日增量備份/PC_HEAD.json"))["head"]
rc, o = call("restore_from_drive", "run", S + "/d_q", {"TS_EXPECT_HEAD": head}); check(rc == 0, "Q2 有 qc/ 時還原成功")
r = subprocess.run([sys.executable, HERE + "/drill_compare.py", S + "/d_q", data], capture_output=True, text=True)
check(r.returncode == 0, "Q3 有 qc/ 時演練比對通過")
# 中斷：batch.json 已寫、HEAD 未更新 → 下次備份補記並校正 HEAD，不分叉
hp = D + "/02_每日增量備份/PC_HEAD.json"; h_before = open(hp).read()
open(data + "/tpex/g.json", "w").write("g")
rc, o = call("backup", "run", data)
newhead = json.load(open(hp))["head"]
open(hp, "w").write(h_before)                                   # 模擬 HEAD 未更新
lines = open(data + "/_backup/batches.jsonl").read().splitlines()
open(data + "/_backup/batches.jsonl", "w").write("\n".join(lines[:-1]) + "\n")   # 也模擬 log 未寫
open(data + "/tpex/h.json", "w").write("h")
rc, o = call("backup", "run", data)
check(rc == 0 and "已補記中斷的批次" in o, "J2 HEAD 未更新的中斷也能補記")
rc, o = call("restore_from_drive", "run", S + "/d_j2", {"TS_EXPECT_HEAD": json.load(open(hp))["head"]})
check(rc == 0, "J2 補記後鏈無分叉、可還原")
# 破損尾列：連續兩次備份都正常
open(data + "/_backup/batches.jsonl", "a").write('{"tag": "half')
open(data + "/tpex/i.json", "w").write("i"); rc1, o1 = call("backup", "run", data)
open(data + "/tpex/j.json", "w").write("j"); rc2, o2 = call("backup", "run", data)
check(rc1 == 0 and rc2 == 0 and any(x.startswith("batches.jsonl.corrupt_") for x in os.listdir(data + "/_backup")), "T 破損尾列另存證據並修復，之後可連續備份")
# 用舊憑證重跑 seed → 拒絕（不讓鏈退回舊基底）
rc, o = call("backup", "seed", data); check(rc != 0, "K2 舊還原憑證重跑 seed 被拒")
# 全新機器：還原（含新版批次）→ publish → seed（continue_from_head）→ 備份接續
d5 = S + "/d5"; head = json.load(open(hp))["head"]
rc, o = call("restore_from_drive", "run", d5, {"TS_EXPECT_HEAD": head}); ok1 = rc == 0
rc, o = call("restore_from_drive", "publish", d5); ok2 = rc == 0
rc, o = call("backup", "seed", d5); ok3 = rc == 0
os.makedirs(d5 + "/tpex", exist_ok=True); open(d5 + "/tpex/k.json", "w").write("k")
rc, o = call("backup", "run", d5)
check(ok1 and ok2 and ok3 and rc == 0 and f"父 {head}" in o, "K3 還原含新版批次後 seed 接續、備份接在 HEAD 之後")
# 指定預期 HEAD 但雲端沒有 PC_HEAD
shutil.move(hp, S + "/head_hold")
rc, o = call("restore_from_drive", "run", S + "/d_nh", {"TS_EXPECT_HEAD": head}); check(rc != 0, "H2 指定預期 HEAD 但無 PC_HEAD 即失敗")
shutil.move(S + "/head_hold", hp)
# ---- 第 6 輪新增 ----
# R1 log 已寫、ledger 未寫的中斷：備份 transient.json → 把 ledger 回復成提交前 → 刪除 transient.json → 備份必須記錄移除
open(data + "/tpex/transient.json", "w").write("t")
shutil.copyfile(data + "/_backup/ledger.json", S + "/ledger_before.json")
rc, o = call("backup", "run", data)
shutil.copyfile(S + "/ledger_before.json", data + "/_backup/ledger.json")
os.remove(data + "/tpex/transient.json")
rc, o = call("backup", "run", data)
head = json.load(open(hp))["head"]; bjx = json.load(open(f"{D}/02_每日增量備份/{head}/batch.json"))
check(rc == 0 and "已重播 ledger" in o and "tpex/transient.json" in bjx["deleted"], "R1 log 已寫但 ledger 未寫：重播後正確記錄移除")
rc, o = call("restore_from_drive", "run", S + "/d_r1", {"TS_EXPECT_HEAD": head})
T1 = S + "/d_r1/_restore/" + [x for x in os.listdir(S + "/d_r1/_restore") if x.startswith("tree_")][0]
check(rc == 0 and not os.path.exists(T1 + "/tpex/transient.json"), "R1 還原後已刪檔不復活")
# P 請求身分嚴格比對
check(verify_restore.request_matches("DS__TX__D2026-11-13", "2026-11-13", "https://x/?dataset=DS&start_date=2026-11-13&data_id=TX")
      and not verify_restore.request_matches("DS__TX__D2026-11-13", "2026-11-13", "https://x/?dataset=DS&start_date=2026-11-13&data_id=TXO")
      and not verify_restore.request_matches("DS__D2026-11-13", "2026-11-13", "https://x/?dataset=DS&start_date=2026-11-13&end_date=2099-01-01")
      and not verify_restore.request_matches("DS__D2026-11-13", "2026-11-13", "https://x/?dataset=DS&start_date=2026-11-13&start_date=2026-11-12")
      and not verify_restore.request_matches("DS__D2026-11-13", "2026-11-13", "https://x/?dataset=DS&start_date=2026-11-13&data_id=X"),
      "P pending 請求身分：錯代號、錯範圍、重複參數、多餘代號皆拒絕")
# ---- 第 7 輪新增 ----
# S1 舊憑證 seed 被拒時 ledger 不動；改回舊內容後仍須備份
led_before = open(data + "/_backup/ledger.json").read()
open(data + "/fm/raw/a.json", "w").write("2"); rc, o = call("backup", "run", data)
led_mid = open(data + "/_backup/ledger.json").read()
open(data + "/fm/raw/a.json", "w").write("1")                    # 改回與舊還原憑證相同的內容
rc, o = call("backup", "seed", data)
check(rc != 0 and open(data + "/_backup/ledger.json").read() == led_mid, "S1 舊憑證 seed 被拒且 ledger 完全未變動")
rc, o = call("backup", "run", data)
head = json.load(open(hp))["head"]
fl = [json.loads(l)["path"] for l in open(f"{D}/02_每日增量備份/{head}/files.jsonl")]
check(rc == 0 and "fm/raw/a.json" in fl, "S1 改回舊內容仍被備份")
# U 對帳入口拒絕不安全或大小不符的批次
import backup as _bk
importlib.reload(_bk)
def _mk_batch(tag, files, deleted, parent, fake_bytes=None):
    folder = f"{D}/02_每日增量備份/{tag}"; os.makedirs(folder)
    arcp = f"{folder}/incr_{tag}.tar.xz"
    with tarfile.open(arcp, "w:xz") as t:
        for n, b in files.items():
            ti = tarfile.TarInfo(n); ti.size = len(b); t.addfile(ti, io.BytesIO(b))
    fj = "".join(json.dumps({"path": n, "bytes": (fake_bytes or len(b)), "sha256": hashlib.sha256(b).hexdigest()}) + "\n" for n, b in files.items()).encode()
    open(f"{folder}/files.jsonl", "wb").write(fj)
    return {"tag": tag, "parent": parent, "archive": f"incr_{tag}.tar.xz", "archive_sha256": hashlib.sha256(open(arcp, "rb").read()).hexdigest(),
            "bytes": os.path.getsize(arcp), "file_count": len(files), "files_jsonl_sha256": hashlib.sha256(fj).hexdigest(), "deleted": deleted}
os.environ["TS_DRIVE"] = D
importlib.reload(_bk)
cases = [("29990101_000001_aaa1_pc", {"ok/x.json": b"1"}, ["../victim"], None),
         ("29990101_000002_aaa2_pc", {"C:/outside": b"1"}, [], None),
         ("29990101_000003_aaa3_pc", {"x\\..\\outside": b"1"}, [], None),
         ("29990101_000004_aaa4_pc", {"ok/y.json": b"1"}, [], 999)]
res = []
for tag, files, dl, fb in cases:
    try:
        m = _mk_batch(tag, files, dl, head, fb)
    except Exception as ex:
        res.append(True); continue
    try:
        _bk.verify_batch(tag, m); res.append(False)
    except SystemExit:
        res.append(True)
    shutil.rmtree(f"{D}/02_每日增量備份/{tag}")
check(all(res), f"U 對帳拒絕：../ 刪除、C: 路徑、反斜線、大小不符（{res}）")
# ---- 2026-11-17 還原演練發現（CODEX_REVIEW_REQUEST_20261117_restore_order.md）----
# W 電腦端 zip 底稿必須在 _pc 增量批次之前解壓：批次的新版內容與移除清單都不能被舊 zip 蓋回
open(data + "/twse_pc/twse_raw/t.csv", "w").write("t_newer")    # zip 底稿內是 "t"
os.remove(data + "/twse_pc/isin_raw/i.csv")                      # zip 底稿內有此檔
rc, o = call("backup", "run", data)
head = json.load(open(hp))["head"]
rc, o = call("restore_from_drive", "run", S + "/d_w", {"TS_EXPECT_HEAD": head})
TW = S + "/d_w/_restore/" + [x for x in os.listdir(S + "/d_w/_restore") if x.startswith("tree_")][0]
check(rc == 0 and open(TW + "/twse_pc/twse_raw/t.csv").read() == "t_newer", "W1 _pc 批次的新版內容不被舊 zip 底稿蓋回")
check(rc == 0 and not os.path.exists(TW + "/twse_pc/isin_raw/i.csv"), "W2 _pc 批次的移除清單可移除 zip 底稿的檔案")
pcl = [json.loads(l) for l in open(S + "/d_w/_restore/restore_log.jsonl", encoding="utf-8") if '"pc_extract"' in l]
check(pcl and all(x.get("overwrote_existing") == 0 for x in pcl), "W3 zip 底稿解壓時暫存區無既有同名檔")
r = subprocess.run([sys.executable, HERE + "/drill_compare.py", S + "/d_w", data], capture_output=True, text=True)
check(r.returncode == 0, "W4 演練比對通過")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
