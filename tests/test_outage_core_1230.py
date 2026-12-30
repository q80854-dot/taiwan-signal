"""12/30 固定斷線測試（二）：台股核心資料 × 四種斷法（逾時、503、空清單、驗證頁）× 三種情境。
程式在 outage_harness.py，每個情境一個獨立程序，記憶體真的是空的。規則：
1. 任何情境都不可以出現例外，也不可以出現和上一份不同的數字（＝不編造、不拿別天的當今天）。
2. LOST 的項目重啟後就是沒有，清單只能變少；其他項目重啟後仍要拿得到上一份。
3. crawler/registry.py 新增一項資料，就要在這裡或 test_outage_frames_1230.py 有斷線測試。"""
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
MODES = ("timeout", "503", "empty", "html")
LIVE_ONLY = {"margin", "taiex", "foreign"}      # 來源斷了就是沒有（加權指數：不開新倉；foreign 是掃描用的，只收當天；網頁看 foreign_web）
LOST = {"valuation", "valuation_otc", "financials"} | LIVE_ONLY          # 上一份只在記憶體，重啟就沒有
STALE_FLAG = {"tse_quote", "otc_quote"}                                  # 內容相同，但要標過期
OTHER = {                                                                # 不走這兩個檔案的項目：寫明由哪個測試負責
    "intraday": "test_twse_mis_fallback.py", "ohlcv": "test_yahoo_fallback_1208.py", "official_hist": "test_official_bars_1228.py",
    "typhoon": "test_outage_b_1230.py", "sector_index": "test_ui_data_1228.py", "cal_us_fred": "test_failover_1229.py"}


def _run(d, mode, phase):
    os.makedirs(d, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "DB_PATH")}
    p = subprocess.run([sys.executable, os.path.join(HERE, "outage_harness.py"), str(d), mode, phase], env=env, capture_output=True, text=True, timeout=180)
    line = [x for x in p.stdout.splitlines() if x.startswith("RESULT ")]
    assert line, p.stderr[-1500:]
    return json.loads(line[0][7:])["items"]


@pytest.fixture(scope="module")
def runs(tmp_path_factory):
    base = tmp_path_factory.mktemp("outage")
    seed = _run(base / "seed", "good", "seed")

    def one(job):
        mode, phase = job
        d = base / f"{phase}_{mode}"
        d.mkdir()
        if phase == "cold":
            for f in ("t.db", "t.db-wal", "t.db-shm"):
                if (base / "seed" / f).exists():
                    shutil.copy(base / "seed" / f, d / f)
        return job, _run(d, mode, "cold" if phase == "blank" else phase)
    with ThreadPoolExecutor(2) as ex:
        return seed, dict(ex.map(one, [(m, p) for m in MODES for p in ("warm", "cold", "blank")]))


D = "2026-12-29"          # 模擬的時鐘是 12/30（三）早上 7 點，最近一個已收盤的交易日
NORMAL = {                # 照 outage_harness.py 的來源內容手算，不是從程式輸出抄回來
    "tse_quote": [1100, D, False], "otc_quote": [700, D, False], "monthly_revenue": [1800, -50.0, "11511", -50.0],     # 1000 / 2000 - 1
    "valuation": [10.5, 1.2, D], "valuation_otc": [11.0, 1.5, D], "financials": [20.0, 40.0],                            # 200 / 1000、400 / 1000
    "inst": [1100, 3000, "20261229"], "foreign": [8000000000, "20261229"], "foreign_web": [8000000000, "20261229"],      # 300 萬股＝3000 張
    "margin": 0.33, "taifex_futures": [D, -1300], "taifex_options": D, "taifex_large": D,                                # 301/300；-1000 - 1000/4 - 1000/20
    "taifex_pcr": [f"('date', '{D}')", "('oi_ratio', 110.0)", "('vol_ratio', 90.0)"],
    "foreign_holding": [50.5, "20261229"], "foreign_holding_otc": [12.3, "20261229"], "tdcc": ["20261229", 20.0],        # 第 12～15 級各 5%
    "dividend": [["1101", "2027-01-01"], ["4500", "2027-01-01"]], "news_tse": ["1101"], "news_otc": [["4500", D, "公告本公司聲請重整"]],
    "holidays": ["2026-01-01"], "vix": [15.5, D], "taiex": [40630.0, D]}


def test_normal_run_gives_the_expected_numbers(runs):
    assert runs[0] == NORMAL


@pytest.mark.parametrize("phase,gone", [("warm", LIVE_ONLY), ("cold", LOST)])
@pytest.mark.parametrize("mode", MODES)
def test_outage_shows_the_last_copy_or_nothing(runs, mode, phase, gone):
    seed, out = runs
    got = out[(mode, phase)]
    want = {k: (None if k in gone else v[:2] + [True] if k in STALE_FLAG else v) for k, v in seed.items()}
    assert got == want


@pytest.mark.parametrize("mode", MODES)
def test_outage_from_scratch_invents_nothing(runs, mode):
    assert {k: v for k, v in runs[1][(mode, "blank")].items() if v is not None} == {}


def test_every_registered_item_has_an_outage_test(runs):
    from calendar_sources import SOURCES as CAL
    from crawler import registry
    from etf_official import SOURCES as ETF
    from macro_official import SOURCES as MACRO
    from tests.test_outage_frames_1230 import OWN
    frames = {m["item"] for t in (CAL, ETF, MACRO) for s, m in t.items() if m.get("item") and s not in OWN}
    missing = {i["key"] for i in registry.ITEMS} - set(runs[0]) - frames - set(OTHER)
    assert not missing, f"這幾項沒有斷線測試：{missing}"
    assert not [f for f in OTHER.values() if not os.path.exists(os.path.join(HERE, f))]
