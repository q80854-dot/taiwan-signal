"""2026-12-27 財經日曆：台灣央行 2027 年會議日期、手動日期過期提醒、重要性與篩選。"""
import json
import pathlib
import shutil
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = (ROOT / "templates" / "dashboard" / "34-radar-market.js").read_text(encoding="utf-8")
DIAG = (ROOT / "templates" / "dashboard" / "40-diagnostics.js").read_text(encoding="utf-8")


def _run(expr, now_utc="2026-12-27T04:00:00Z", cal=None, ec=None, wl=()):
    if not shutil.which("node"):
        pytest.skip("no node")
    head = "\n".join(x for x in SRC.splitlines()[:10] if x.startswith(("const x7Wk", "const x7Today", "const x7Add")))
    body = SRC[SRC.index("// 聯準會官網 FOMC 行事曆"):SRC.index("// 12/26 FRED API 使用條款要求")]
    cal = cal or {"ex": {"items": []}, "holidays": {"dates": [], "names": {}, "us_dates": []}}
    js = (f"Date.now=()=>Date.parse({json.dumps(now_utc)});const v5F=(v,d)=>Number(v).toFixed(d),v5E=x=>String(x??'');"
          + head + "\n" + body
          + f";var _x7={{c:{{ec:{json.dumps(ec)},cal:{json.dumps(cal)},s:null,wl:new Set({json.dumps(list(wl))})}}}};"
          + f"console.log(JSON.stringify({expr}))")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_cbc_2027_dates_without_invented_time():
    evs = [e for e in _run("c7Events()") if "理監事" in e["t"]]
    d27 = {e["date"]: e for e in evs if e["date"] >= "2027"}
    assert set(d27) == {"2027-03-18", "2027-06-17", "2027-09-23", "2027-12-16"}
    for e in d27.values():
        assert e["time"] == "" and e["tl"] == "會後公布" and "14:00" not in e["note"] and "下午 2 時" not in e["note"]
        assert e["imp"] == 3 and e["until"] == "23:59"


def test_manual_date_lists_flag_when_all_passed():
    names = [x["n"] for x in _run("c16Exp('2026-12-27')")]
    assert "密西根大學消費者信心" in names and "FOMC 會議紀要公布日" in names
    assert "台灣央行理監事會" not in names and "FOMC 會議日程" not in names
    assert _run("c16Exp('2026-11-01')") == []
    assert len(_run("c16Exp('2028-01-01')")) == 5


def test_reminder_only_on_owner_ops_page():
    assert "c16OpsCard()" in DIAG
    assert SRC.count("c16OpsCard") == 1                       # 只有定義；會員的日曆頁不呼叫
    assert "c16OpsCard" not in (ROOT / "templates" / "dashboard" / "34e-calendar.js").read_text(encoding="utf-8")


def test_market_page_description():
    core = (ROOT / "templates" / "dashboard" / "30-core.js").read_text(encoding="utf-8")
    assert '"market": ["市場", "利率、通膨、匯率與台股現況，一頁看完"]' in core
