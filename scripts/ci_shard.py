"""把測試檔分成幾組，讓 CI 同時跑（2026-12-27 站主決定 D6）。

用法：python scripts/ci_shard.py pytest 2 3    → 印出「全套」第 2 組（共 3 組）的測試檔
      python scripts/ci_shard.py browser 1 3   → 印出「需要瀏覽器」的測試檔第 1 組（共 3 組）
每個檔案剛好分到一組；清單由掃描 tests/ 得到，新增測試檔不用改設定。WEIGHT 是比較慢的檔案大約幾秒，
只影響分得平不平均，沒列到的當 0.4 秒；數字過時也不會漏跑。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 以 _have_playwright 決定略過的測試檔＝需要瀏覽器
_BROWSER = re.compile(r"(skipif\(not |if not )_have_playwright\(\)")
DEFAULT = 0.4
WEIGHT = {        # 2026-12-27 實測（單檔執行、不連外網）；pytest 工作沒有瀏覽器，那幾個檔案會略過，不用列
    "pytest": {"test_perf_load_1220.py": 157, "test_landing_p1b.py": 50, "test_display_fixes_1202b.py": 45,
               "test_rank_phase_1203.py": 30, "test_review_fix_1204b.py": 25, "test_p2sec_1206.py": 22,
               "test_privacy_internal_1203.py": 19, "test_material_news_1130.py": 16, "test_data_reliability_1204.py": 16,
               "test_attack_sim.py": 15, "test_upgrade_1221_load.py": 10, "test_finmind_data.py": 7,
               "test_privacy_audit_1203.py": 7, "test_google_only_1226.py": 6, "test_exit_study.py": 6,
               "test_monitoring_1201.py": 5, "test_lm_audit_1220.py": 5, "test_rs_study.py": 4},
    "browser": {"test_design_polish_1220_browser.py": 72, "test_landing_browser.py": 68, "test_ux_devices_1220_browser.py": 31,
                "test_ui_audit_1220_browser.py": 26, "test_landing_requests_1206.py": 19, "test_u03_b7_1220.py": 17,
                "test_radar_1220_browser.py": 6, "test_research_browser.py": 3},
}


def files(kind):
    d = os.path.join(ROOT, "tests")
    out = []
    for fn in sorted(os.listdir(d)):
        if fn.startswith("test_") and fn.endswith(".py"):
            with open(os.path.join(d, fn), encoding="utf-8") as f:
                if kind == "pytest" or _BROWSER.search(f.read()):
                    out.append("tests/" + fn)
    return out


def split(kind, n):
    """慢的先放、每次放進目前最輕的一組；同樣的輸入永遠得到同樣的分法。"""
    w = WEIGHT[kind]
    groups, load = [[] for _ in range(n)], [0.0] * n
    for f in sorted(files(kind), key=lambda f: (-w.get(os.path.basename(f), DEFAULT), f)):
        i = load.index(min(load))
        groups[i].append(f)
        load[i] += w.get(os.path.basename(f), DEFAULT)
    return [sorted(g) for g in groups]


if __name__ == "__main__":
    kind, k, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    if kind not in WEIGHT or not 1 <= k <= n:
        sys.exit("用法：ci_shard.py pytest|browser <第幾組> <共幾組>")
    got = split(kind, n)[k - 1]
    if not got:
        sys.exit("這一組沒有測試檔：組數設太多")       # 沒有檔名時 pytest 會改跑全部，寧可失敗
    print(" ".join(got))
