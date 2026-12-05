"""2026-12-03：部署或重啟打斷補發掃描時，新實例開機後補跑（12/02 18:30 場次被連續部署打斷而整個漏掉）。"""
from _appsrc import app_source  # app.py＋scheduled_jobs.py（2026-12-05 拆分後兩檔合讀）
from datetime import datetime

import app as A
import scheduled_jobs


def _t(s):
    return datetime.fromisoformat(s + "+08:00")


def test_catchup_window_and_conditions():
    f = A._addon_catchup_slots
    assert f(_t("2026-12-02T19:26"), set(), False) == ["1830"]          # 12/02 的情形
    assert f(_t("2026-12-02T18:32"), set(), False) == []                # 開始 3 分鐘內：排程本身還在跑
    assert f(_t("2026-12-02T21:51"), set(), False) == []                # 過了截止（22:00 場次將開始）
    assert f(_t("2026-12-02T19:26"), {"1830"}, False) == []             # 已完成
    assert f(_t("2026-12-02T19:26"), set(), True) == []                 # 本程序有掃描在跑
    assert f(_t("2026-12-05T19:26"), set(), False) == []                # 週六
    assert f(_t("2026-12-03T07:00"), set(), False) == ["0600"]
    assert f(_t("2026-12-03T08:15"), set(), False) == []                # 不與 08:20 定案搶
    assert f(_t("2026-12-03T23:00"), {"1830"}, False) == ["2200"]


def test_boot_catchup_runs_missing_slot_once(monkeypatch):
    import data_fetcher
    import scanner as sc
    from state_store import store
    ran, alerts = [], []
    monkeypatch.setattr(data_fetcher, "get_market_session", lambda: {"session": "post"})
    monkeypatch.setattr(scheduled_jobs, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: _t("2026-12-02T19:26"))}))
    monkeypatch.setattr(store, "get_meta", lambda k, d=None: None)
    monkeypatch.setattr(type(sc.scanner), "is_scanning", property(lambda self: False))
    monkeypatch.setattr(scheduled_jobs, "job_addon_scan", lambda slot, attempt=0, reason="": ran.append((slot, reason)))
    monkeypatch.setattr(scheduled_jobs, "_alert_once", lambda k, m, *a, **kw: alerts.append(m))
    A.job_addon_boot_catchup()
    assert ran == [("1830", "開機補跑")] and len(alerts) == 1


def test_boot_catchup_scheduled_after_old_lease_expires():
    import scanner
    src = app_source()
    i = src.index("scheduler.add_job(job_addon_boot_catchup")
    assert "timedelta(seconds=360)" in src[i:i + 200]
    assert 360 > scanner.LEASE_TTL_SEC + 120                          # 舊實例執行權過期後才補跑


def test_yfinance_inplace_warnings_filtered_after_yfinance_import():
    """yfinance 匯入時插入的 default 規則不可蓋掉 inplace 棄用警告的忽略規則（正式站日誌洗版）。
    在獨立程序驗證（pytest 自己的警告外掛會改寫過濾清單）。"""
    import os
    import subprocess
    import sys
    code = (
        "import io, contextlib, warnings\n"
        "import app\n"
        "import pandas as pd, yfinance.utils as u\n"
        "df = pd.DataFrame({'a': [2, 1]})\n"
        "buf = io.StringIO()\n"
        "with contextlib.redirect_stderr(buf):\n"
        "    exec(compile('df.sort_index(inplace=True)', u.__file__, 'exec'), {'df': df, '__name__': 'yfinance.utils'})\n"
        "print('LEAK' if 'inplace' in buf.getvalue() else 'CLEAN')\n")
    env = dict(os.environ, DISABLE_SCHEDULER="1")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=240, env=env,
                         cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert out.stdout.strip().splitlines()[-1] == "CLEAN", out.stdout[-500:] + out.stderr[-1500:]


def test_llm_http_error_logged_on_one_line():
    src = open("llm.py", encoding="utf-8").read()
    assert "r.text[:200]}\")" not in src
