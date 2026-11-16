"""還原演練比對（2026-11-17，Codex 第 4 輪重要 #7）。用法：python drill_compare.py <演練資料根目錄> <正式資料根目錄>
演練根目錄必須已由 restore_from_drive.py run 產生還原憑證（_restore/CURRENT_TREE.txt）。排除規則與 backup.py 相同
（頂層 _restore、_backup、qc、.tmp.drive*；檔名 .part、.lock、.lock.*）。
通過條件（否則非零結束碼）：憑證中每個檔都在正式資料夾存在且 SHA-256 相同；正式資料夾中不在憑證的檔（未備份）為 0。"""
import os, sys, json, hashlib

SKIP_TOP = {"_restore", "_backup", "qc"}   # 與 backup.py 相同


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def walk(root):
    for r, dirs, files in os.walk(root):
        if os.path.relpath(r, root) == ".":
            dirs[:] = [d for d in dirs if d not in SKIP_TOP and not d.startswith(".tmp.drive")]
        for n in files:
            if n.endswith(".part") or n == ".lock" or n.startswith(".lock."):
                continue
            yield os.path.relpath(os.path.join(r, n), root).replace("\\", "/")


def main(drill, prod):
    rid = open(os.path.join(drill, "_restore", "CURRENT_TREE.txt")).read().strip()
    cert = json.load(open(os.path.join(drill, "_restore", f"tree_{rid}", "RESTORE_CERT.json"), encoding="utf-8"))["files"]
    missing = [k for k in cert if not os.path.exists(os.path.join(prod, k))]
    differ = [k for k in cert if k not in missing and sha(os.path.join(prod, k)) != cert[k][1]]
    unbacked = sorted(set(walk(prod)) - set(cert))
    out = {"restore_id": rid, "cert_files": len(cert), "missing_in_prod": len(missing), "differ": len(differ),
           "unbacked_in_prod": len(unbacked), "examples": {"missing": missing[:10], "differ": differ[:10], "unbacked": unbacked[:10]}}
    print(json.dumps(out, ensure_ascii=False))
    ok = not (missing or differ or unbacked)
    print("演練通過" if ok else "演練未通過")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
