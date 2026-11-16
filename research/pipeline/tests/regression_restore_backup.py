# 回歸測試（2026-11-17，Codex 第 3 輪建議）：還原、備份鏈、隔離後刪除套用、資料夾鎖延後、缺父批次、缺最新批次、publish 衝突與雙邊缺檔。
# 用法：python tests/regression_restore_backup.py <空的暫存資料夾>（在 research/pipeline 下執行；不碰正式資料）
import os, sys, tarfile, io, hashlib, zipfile, json, shutil, subprocess, importlib
sys.path.insert(0, os.getcwd())
S=sys.argv[1]; D=S+"/drive"
def env(data): 
    e=dict(os.environ, TS_DRIVE=D, TS_DATA=data); return e
def sh(args, data):
    mod=args[0][:-3]; fn=args[1]
    code=f"import sys;sys.path.insert(0,'.');"+PRE+f"import {mod} as M\ntry:\n    getattr(M,'{fn}')()\nexcept getattr(__import__('restore_from_drive'),'Fail') as e:\n    print('FAIL',e);sys.exit(1)"
    r=subprocess.run([sys.executable,"-c",code],env=env(data),capture_output=True,text=True)
    return r.returncode, (r.stdout+r.stderr).strip().splitlines()[-1:] 
# build fake cloud set + pc sources
def mk_tar(path, files):
    with tarfile.open(path,"w:xz") as t:
        for n,b in files.items():
            ti=tarfile.TarInfo(n); ti.size=len(b); t.addfile(ti,io.BytesIO(b))
mk_tar("/tmp/rgb/A.tar.xz",{"fm/raw/a.json":b"1","fm/raw/b.json":b"bad","fm/manifest.jsonl":b'{"x":1}\n'})
b=open("/tmp/rgb/A.tar.xz","rb").read(); os.makedirs(D+"/01/A"); open(D+"/01/A/A.tar.xz.p000","wb").write(b)
shaA=hashlib.sha256(b).hexdigest(); open(D+"/01/A/README.txt","w").write(shaA)
pd=D+"/03_電腦抓取_官方資料/pit_parts_2008起_20261115"; os.makedirs(pd)
zipfile.ZipFile("/tmp/rgb/pit_upload.zip","w").writestr("x.csv","p"); zb=open("/tmp/rgb/pit_upload.zip","rb").read()
open(pd+"/pit_upload.zip.p000","wb").write(zb); open(pd+"/parts_sha256.txt","w").write(f"pit_upload.zip.p000 {len(zb)} {hashlib.sha256(zb).hexdigest()}\nWHOLE pit_upload.zip {len(zb)} {hashlib.sha256(zb).hexdigest()}\n")
tw=D+"/03_電腦抓取_官方資料/twse_raw_2008起_分卷_20261114"; os.makedirs(tw); zipfile.ZipFile(tw+"/t.zip","w").writestr("t.csv","t")
zipfile.ZipFile(D+"/03_電腦抓取_官方資料/isin_raw.zip","w").writestr("i.csv","i")
os.makedirs(D+"/02_每日增量備份")
global PRE
PRE=(f"import restore_from_drive as r;r.CLOUD_SETS=[('01/A','A.tar.xz','r:xz','{shaA}')];"
     f"r.TWSE_RAW_EXPECTED={{'t.zip':{os.path.getsize(tw+'/t.zip')}}};r.ISIN=('03_電腦抓取_官方資料/isin_raw.zip',{os.path.getsize(D+'/03_電腦抓取_官方資料/isin_raw.zip')});")
data=S+"/data"
print("1 restore", sh(["restore_from_drive.py","run"],data))
print("1 publish", sh(["restore_from_drive.py","publish"],data))
print("1 seed", sh(["backup.py","seed"],data))
# quarantine b.json, add c.json, extend manifest
os.makedirs(data+"/fm/raw/_quarantine"); os.replace(data+"/fm/raw/b.json", data+"/fm/raw/_quarantine/b.json.q1")
open(data+"/fm/raw/c.json","w").write("new"); open(data+"/fm/manifest.jsonl","a").write('{"y":2}\n')
print("2 backup", sh(["backup.py","run"],data))
# lock fm dir by a live process (parent shell pid) -> deferred
open(data+"/fm/.lock","w").write(f"{os.getppid()}:abcd"); open(data+"/fm/raw/d.json","w").write("d")
os.makedirs(data+"/tpex"); open(data+"/tpex/e.json","w").write("e")
print("3 backup with fm locked", sh(["backup.py","run"],data))
os.remove(data+"/fm/.lock")
print("4 backup after unlock", sh(["backup.py","run"],data))
# fresh restore into data2
d2=S+"/data2"
print("5 restore fresh", sh(["restore_from_drive.py","run"],d2))
tree=[x for x in os.listdir(d2+"/_restore") if x.startswith("tree_")][0]
T=d2+"/_restore/"+tree
print("  b.json in tree:",os.path.exists(T+"/fm/raw/b.json"),"quarantine kept:",os.path.exists(T+"/fm/raw/_quarantine/b.json.q1"),"c,d,e:",[os.path.exists(T+p) for p in ("/fm/raw/c.json","/fm/raw/d.json","/tpex/e.json")])
cert=json.load(open(T+"/RESTORE_CERT.json")); 
mine={k for k in cert["files"] if not k.startswith("twse_pc/")}
real=set()
for root,_,fs in os.walk(data):
    for f in fs:
        rel=os.path.relpath(os.path.join(root,f),data)
        if rel.split("/")[0] in ("_restore","_backup") or f==".lock" or f.startswith(".lock.stale"): continue
        real.add(rel)
print("  drill: in cert not real",sorted(mine-real-{x for x in mine if x.startswith('twse_pc')}),"real not in cert",sorted(real-set(cert["files"])))
# missing parent
bjs=sorted(d for d in os.listdir(D+"/02_每日增量備份") if d.endswith("_pc"))
p=D+"/02_每日增量備份/"+bjs[-1]+"/batch.json"; m=json.load(open(p)); orig=dict(m); m["parent"]="20990101_000000_ffff_pc"; json.dump(m,open(p,"w"))
print("6 missing parent", sh(["restore_from_drive.py","run"],S+"/data3"))
json.dump(orig,open(p,"w"))
h=D+"/02_每日增量備份/PC_HEAD.json"; hh=json.load(open(h)); shutil.move(D+"/02_每日增量備份/"+bjs[-1], S+"/hidden")
print("7 head batch missing", sh(["restore_from_drive.py","run"],S+"/data4"))
shutil.move(S+"/hidden", D+"/02_每日增量備份/"+bjs[-1])
# publish conflict & missing_both on data2
os.makedirs(d2+"/fm/raw",exist_ok=True); open(d2+"/fm/raw/a.json","w").write("DIFFERENT")
print("8 publish conflict", sh(["restore_from_drive.py","publish"],d2), "c copied?", os.path.exists(d2+"/fm/raw/c.json"))
os.remove(d2+"/fm/raw/a.json"); os.remove(T+"/fm/raw/a.json")
print("9 publish missing both", sh(["restore_from_drive.py","publish"],d2))
