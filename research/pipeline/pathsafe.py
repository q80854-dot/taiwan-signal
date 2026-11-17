"""相對路徑安全規則（2026-11-17，Codex 第 7 輪 #1）：還原、備份對帳、刪除清單共用同一套。
拒絕：空字串、絕對路徑（/ 或 \\ 開頭）、Windows 磁碟代號（C:）、UNC（//、\\\\）、反斜線、空段、「.」「..」、控制目錄（_restore、_backup、qc）。"""
import re

CONTROL_TOP = {"_restore", "_backup", "qc"}


class Unsafe(ValueError):
    pass


def check(path, allow_control=False):
    p = str(path)
    if not p or "\\" in p or p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        raise Unsafe(f"不安全的路徑：{path}")
    parts = p.split("/")
    if any(x in ("", ".", "..") for x in parts):
        raise Unsafe(f"不安全的路徑：{path}")
    if not allow_control and parts[0] in CONTROL_TOP:
        raise Unsafe(f"控制目錄路徑：{path}")
    return p


def is_control(path):
    return str(path).replace("\\", "/").split("/")[0] in CONTROL_TOP
