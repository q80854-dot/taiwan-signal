"""12/27 相依套件必須全部固定版本：從 requirements.txt（加上 CI 的 pytest）往下找每一層相依，都要列在 constraints.txt。
CI 的 Python 與正式環境同版本，結果以 CI 為準；本機版本不同的套件不往下找（它的相依清單可能不一樣）。"""
import os
import pathlib
import re
from importlib import metadata

from packaging.requirements import Requirement

ROOT = pathlib.Path(__file__).resolve().parent.parent
# 已知例外：yfinance 帶進來的套件。test_no_impersonation_1226 規定它不可出現在 requirements／constraints（站主 12/26 核准的規則），
# 所以版本跟著 yfinance 的相依走；要改成固定版本，先由站主決定那條規則怎麼寫。
KNOWN_UNPINNED = {"curl-cffi"}


def _norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _pins(name):
    out = {}
    for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line and not line.startswith("-"):
            m = re.fullmatch(r"([A-Za-z0-9._-]+)==([A-Za-z0-9.]+)", line)
            assert m, f"{name}：每一行都要是「套件==版本」：{line}"
            out[_norm(m[1])] = m[2]
    return out


def test_files_only_have_exact_versions_and_agree():
    req, con = _pins("requirements.txt"), _pins("constraints.txt")
    assert "-c constraints.txt" in (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert req and all(con.get(k) == v for k, v in req.items())
    assert "pytest" in con and "pytest" not in req


def test_every_dependency_is_pinned():
    con = _pins("constraints.txt")
    todo, seen, missing, other_version = list(_pins("requirements.txt")) + ["pytest"], set(), set(), set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        if n not in con:
            missing.add(n)
            continue
        try:
            d = metadata.distribution(n)
        except metadata.PackageNotFoundError:
            other_version.add(n)
            continue
        if d.version != con[n]:
            other_version.add(n)
            continue
        for r in map(Requirement, d.requires or []):
            if r.marker is None or r.marker.evaluate({"extra": ""}):
                todo.append(_norm(r.name))
    assert missing <= KNOWN_UNPINNED, f"沒有固定版本：{sorted(missing - KNOWN_UNPINNED)}"
    if os.environ.get("GITHUB_ACTIONS") == "true":
        assert not other_version, f"安裝的版本和 constraints.txt 不同：{sorted(other_version)}"
