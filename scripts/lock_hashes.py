"""把 constraints.txt 每個套件補上檔案指紋（SHA-256）。用法：改完版本後執行 `python scripts/lock_hashes.py`。

pip 看到任何一個指紋就會自動要求「全部都要有、而且逐一相符」：檔案被掉包、或有套件沒列在這裡，安裝直接失敗，
正式環境維持舊版不受影響。只收正式環境裝得上的檔案（Linux x86_64、.python-version 的 Python 版本）；
沒有現成安裝檔的套件才收原始碼包。`--check` 不連網，只檢查每個套件都有指紋。"""
import json
import pathlib
import re
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
FILE = ROOT / "constraints.txt"
PIN = re.compile(r"^([A-Za-z0-9._-]+)==([A-Za-z0-9.]+)")


def entries(text):
    """[(原本的註解行或 None, 名稱, 版本, [指紋])]；反斜線接續的行先併回同一行。"""
    out = []
    for line in re.sub(r"\\\n\s*", " ", text).splitlines():
        m = PIN.match(line)
        out.append((None, m[1], m[2], re.findall(r"--hash=sha256:([0-9a-f]{64})", line)) if m else (line, None, None, []))
    return out


def fits(name, py):
    """這個安裝檔能不能裝在正式環境（CPython 3.xx、glibc Linux x86_64）。"""
    if not name.endswith(".whl"):
        return False
    pys, abis, plats = (x.split(".") for x in name[:-4].split("-")[-3:])
    if not any(p == "any" or "linux" in p and "musl" not in p and p.endswith("x86_64") for p in plats):
        return False
    if "abi3" in abis:
        return any(re.fullmatch(r"cp3(\d*)", p) and int(p[3:] or 0) <= py for p in pys)
    return f"cp3{py}" in abis or "none" in abis and any(p in ("py3", f"cp3{py}", f"py3{py}") for p in pys)


def fetch(name, version, py):
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as r:
        files = [u for u in json.load(r)["urls"] if not u["yanked"]]
    use = [u for u in files if fits(u["filename"], py)] or [u for u in files if u["packagetype"] == "sdist"]
    if not use:
        raise SystemExit(f"{name}=={version}：找不到可以安裝的檔案")
    return sorted(u["digests"]["sha256"] for u in use)


def render(rows):
    return "\n".join(c if c is not None else " \\\n    ".join([f"{n}=={v}", *(f"--hash=sha256:{h}" for h in hs)])
                     for c, n, v, hs in rows) + "\n"


def main(argv):
    rows = entries(FILE.read_text(encoding="utf-8"))
    if "--check" in argv:
        miss = [n for c, n, _v, hs in rows if c is None and not hs]
        print(f"沒有指紋：{miss}" if miss else "每個套件都有指紋")
        return bool(miss)
    py = int((ROOT / ".python-version").read_text().split(".")[1])
    with ThreadPoolExecutor(6) as pool:
        got = list(pool.map(lambda r: r if r[0] is not None else (None, r[1], r[2], fetch(r[1], r[2], py)), rows))
    FILE.write_text(render(got), encoding="utf-8")
    print(f"{sum(1 for r in got if r[0] is None)} 個套件、{sum(len(r[3]) for r in got)} 個指紋")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
