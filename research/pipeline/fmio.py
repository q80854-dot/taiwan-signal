"""讀取 fm/raw 原始回應的共用小工具：同一份資料可能是 .json 或 .json.gz（2026-11-14 起壓縮存檔，內容不變）。"""
import glob as _glob, gzip, json, os


def load(p):
    if p.endswith(".gz"):
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)
    if not os.path.exists(p) and os.path.exists(p + ".gz"):
        return load(p + ".gz")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def glob(pattern):
    """pattern 以 .json 結尾：同時找 .json 與 .json.gz，同名只回一個（優先未壓縮）。"""
    seen = {}
    for p in _glob.glob(pattern) + _glob.glob(pattern + ".gz"):
        k = p[:-3] if p.endswith(".gz") else p
        seen.setdefault(k, p)
    return sorted(seen.values())


def base(p):
    """檔名去掉 .gz 與 .json，方便取 資料集__代號__批次。"""
    b = os.path.basename(p)
    return b[:-3] if b.endswith(".gz") else b
