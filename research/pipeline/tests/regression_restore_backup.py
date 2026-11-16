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
open(data + "/fm/.lock", "w").write(f"{os.getpid()}:abcd"); open(data + "/fm/raw/d.json", "w").write("d")
os.makedirs(data + "/tpex"); open(data + "/tpex/e.json", "w").write("e")
rc, o = call("backup", "run", data)
head = json.load(open(D + "/02_每日增量備份/PC_HEAD.json"))["head"]
check(rc == 0 and json.load(open(f"{D}/02_每日增量備份/{head}/batch.json"))["deferred_dirs"] == ["fm"], "C 被鎖資料夾延後")
os.remove(data + "/fm/.lock")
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
            "sha256": hashlib.sha256(eb).hexdigest(), "first_pending_utc": store.now_utc()})
shutil.copytree(S + "/dl", S + "/dl_moved"); shutil.rmtree(S + "/dl")
os.environ["TS_DATA"] = S + "/dl_moved"
import importlib, paths
importlib.reload(paths)
import cal_util; importlib.reload(cal_util)
import verify_restore; importlib.reload(verify_restore)
r0 = store.Manifest(S + "/dl_moved/x/manifest.jsonl").last[f"DS__D{q}"]
check(verify_restore.pending_ok(S + "/dl_moved/x/raw", r0, f"DS__D{q}"), "M pending 證據搬到新根目錄仍可驗")
print("全部通過" if not FAILS else f"失敗 {len(FAILS)} 項：{FAILS}")
sys.exit(1 if FAILS else 0)
