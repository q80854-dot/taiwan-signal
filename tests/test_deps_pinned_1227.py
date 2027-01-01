"""12/27 相依套件必須全部固定版本：從 requirements.txt（加上 CI 的 pytest）往下找每一層相依，都要列在 constraints.txt。
CI 的 Python 與正式環境同版本，結果以 CI 為準；本機版本不同的套件不往下找（它的相依清單可能不一樣）。"""
import os
import pathlib
import re
from importlib import metadata

from packaging.requirements import Requirement

ROOT = pathlib.Path(__file__).resolve().parent.parent
KNOWN_UNPINNED = set()       # 2027-01-01 起沒有例外：yfinance 帶進來的 curl-cffi 也固定版本並核對指紋（原本每次部署都會裝當下最新版）


def _norm(n):
    return re.sub(r"[-_.]+", "-", n).lower()


def _pins(name):
    out = {}
    text = re.sub(r"\\\n\s*", " ", (ROOT / name).read_text(encoding="utf-8"))      # 指紋寫在接續行
    for line in text.splitlines():
        line = re.sub(r"\s--hash=sha256:[0-9a-f]{64}", "", line.split("#")[0]).strip()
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


def test_every_pin_has_file_hashes():
    """pip 只要看到一個指紋就要求全部都有；少一個，正式環境會建置失敗。先在這裡擋下來。"""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import lock_hashes as L
    rows = [r for r in L.entries((ROOT / "constraints.txt").read_text(encoding="utf-8")) if r[0] is None]
    assert len(rows) == len(_pins("constraints.txt")) and all(hs for _c, _n, _v, hs in rows), [r[1] for r in rows if not r[3]]
    for f in ("requirements-ci.txt",):
        assert set(_pins(f)) <= set(_pins("constraints.txt"))


def test_only_files_for_production_are_accepted():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    from lock_hashes import fits
    ok = ["a-1-py3-none-any.whl", "a-1-py2.py3-none-any.whl", "a-1-cp314-cp314-manylinux_2_28_x86_64.whl",
          "a-1-cp310-abi3-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"]
    no = ["a-1.tar.gz", "a-1-cp314-cp314t-manylinux_2_28_x86_64.whl", "a-1-cp313-cp313-manylinux_2_28_x86_64.whl",
          "a-1-cp314-cp314-musllinux_1_2_x86_64.whl", "a-1-cp314-cp314-win_amd64.whl", "a-1-cp315-abi3-manylinux_2_28_x86_64.whl"]
    assert all(fits(n, 14) for n in ok) and not any(fits(n, 14) for n in no)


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
