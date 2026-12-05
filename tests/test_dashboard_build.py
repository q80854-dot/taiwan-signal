"""2026-12-05 首頁拆檔：templates/dashboard.html 必須等於 templates/dashboard/ 分段檔依序串接的結果。"""
import os
import shutil
import importlib.util
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("build_dashboard", os.path.join(ROOT, "scripts", "build_dashboard.py"))
bd = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bd)


def test_dashboard_html_matches_parts():
    assert bd.build() == bd.current(), (
        "templates/dashboard.html 和分段檔不一致。首頁要改 templates/dashboard/ 底下的檔案，"
        "再執行 python scripts/build_dashboard.py 重新產生。")


def test_parts_cover_expected_sections():
    names = bd.part_names()
    assert names[0].startswith("00-") and names[-1].startswith("90-")
    assert len(names) == len(os.listdir(bd.PARTS_DIR)), "分段目錄裡有不符合命名規則、不會被串接的檔案"
    js = [n for n in names if n.endswith(".js")]
    assert js and all(n[:1] in "34" for n in js)
    body = [n for n in names if n.startswith("20-")]
    assert body and open(os.path.join(bd.PARTS_DIR, body[0]), encoding="utf-8").read().rstrip().endswith("<script>")
    tail = open(os.path.join(bd.PARTS_DIR, names[-1]), encoding="utf-8").read()
    assert tail.startswith("</script>")


@pytest.mark.skipif(not shutil.which("node"), reason="沒有 node")
def test_each_js_part_parses_alone(tmp_path):
    """每段 .js 都能單獨通過語法檢查＝切點落在最上層敘述之間（之後新增分段也要守這條）。"""
    for n in bd.part_names():
        if not n.endswith(".js"):
            continue
        p = tmp_path / n
        shutil.copy(os.path.join(bd.PARTS_DIR, n), p)
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, f"{n}: {r.stderr[:500]}"


def test_check_mode_reports_drift(tmp_path, monkeypatch):
    out = tmp_path / "dashboard.html"
    out.write_text(bd.build() + "x", encoding="utf-8")
    monkeypatch.setattr(bd, "OUT", str(out))
    assert bd.main(["--check"]) == 1
    assert bd.main([]) == 0 and bd.main(["--check"]) == 0


def test_bom_and_crlf_rejected(tmp_path, monkeypatch):
    for i, bad in enumerate(("\ufeff<p>x</p>\n", "<p>x</p>\r\n")):
        d = tmp_path / f"d{i}"
        d.mkdir()
        (d / "00-a.html").write_text(bad, encoding="utf-8", newline="")
        monkeypatch.setattr(bd, "PARTS_DIR", str(d))
        with pytest.raises(SystemExit):
            bd.build()
