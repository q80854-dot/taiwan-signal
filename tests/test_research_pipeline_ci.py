"""2026-11-29 機構級審查（資料治理）：把研究資料管線的核心保證納入 CI 硬閘門。

1) 備份／還原鏈回歸測試（tests/regression_restore_backup.py，44 項斷言）
2) 多程序鎖競爭測試（tests/lock_race_check.py，6 程序×40 次，含殘留鎖）
3) 應抓規格凍結：spec.py 內容（QC 分母）改了卻沒有把 SPEC_VERSION 加一並登記新雜湊 → CI 轉紅

兩支腳本原本是吃 argv 的獨立程式，只在使用者電腦人工執行；這裡以子程序執行，
只用 pytest 的暫存資料夾，不碰正式資料、不連網。
"""
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPE = os.path.join(ROOT, "research", "pipeline")


def _run(script, tmp_path):
    r = subprocess.run([sys.executable, os.path.join("tests", script), str(tmp_path / "work")],
                       cwd=PIPE, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"{script} 失敗：\n{(r.stdout + r.stderr)[-4000:]}"
    return r.stdout


def test_restore_backup_regression(tmp_path):
    out = _run("regression_restore_backup.py", tmp_path)
    assert "FAIL " not in out


def test_lock_race_no_mutual_exclusion_violation(tmp_path):
    out = _run("lock_race_check.py", tmp_path)
    assert "全部通過" in out


# ── 應抓規格凍結 ──
# 每個 SPEC_VERSION 對應的規格內容雜湊。改 spec.py 的規格時：SPEC_VERSION 加一，
# 並在這裡登記新版本的雜湊（同一個 PR、寫進 DECISION_LOG），讓規格變更有硬性可追溯紀錄。
SPEC_HASHES = {
    3: "06e68bcb9753401a",
}


def _spec_hash():
    sys.path.insert(0, PIPE)
    try:
        import spec
    finally:
        sys.path.remove(PIPE)
    payload = {
        "END_HISTORY": spec.END_HISTORY,
        "FINMIND": spec.FINMIND,
        "TPEX": spec.TPEX,
        "DERIVED_NAMES": sorted(spec.DERIVED_NAMES),
        "DERIVED_PREFIXES": list(spec.DERIVED_PREFIXES),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return spec.SPEC_VERSION, hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def test_spec_frozen_per_version():
    ver, h = _spec_hash()
    assert ver in SPEC_HASHES, f"SPEC_VERSION={ver} 尚未登記雜湊；請在 SPEC_HASHES 加入 {ver}: \"{h}\""
    assert SPEC_HASHES[ver] == h, (f"spec.py 規格內容已變更（目前雜湊 {h}），但 SPEC_VERSION 仍是 {ver}。"
                                   f"請把 SPEC_VERSION 加一、在 SPEC_HASHES 登記新雜湊，並寫進 DECISION_LOG。")
