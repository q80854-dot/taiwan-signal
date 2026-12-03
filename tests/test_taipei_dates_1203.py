"""使用者 12/03：日期不要用 UTC，一律用臺北時間計算。"""
import re
from pathlib import Path
from datetime import datetime, timezone, timedelta

from state_store import tpe_date_of


def test_tpe_date_of_converts_utc():
    # 臺北 12/04 06:00 的掃描＝UTC 12/03 22:00
    assert tpe_date_of("2026-12-03T22:00:00+00:00") == "2026-12-04"
    assert tpe_date_of("2026-12-03T22:00:00Z") == "2026-12-04"
    assert tpe_date_of("2026-12-03T22:00:00") == "2026-12-04"        # 無時區視為 UTC
    assert tpe_date_of("2026-12-03T08:30:00+00:00") == "2026-12-03"
    assert tpe_date_of("2026-12-03") == "2026-12-03"
    assert tpe_date_of(None) == "" and tpe_date_of("壞資料xxxxxxxx") == "壞資料xxxxxxxx"[:10]


def test_market_alert_fresh_uses_taipei(monkeypatch):
    import market_alerts as ma
    fake = datetime(2026, 12, 3, 17, 0, tzinfo=timezone.utc)          # 臺北 12/04 01:00
    class _D(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake.astimezone(tz) if tz else fake.replace(tzinfo=None)
    monkeypatch.setattr(ma, "datetime", _D)
    assert ma._today_tpe().isoformat() == "2026-12-04"


def test_no_utc_today_in_production_code():
    root = Path(__file__).resolve().parents[1]
    bad = re.compile(r"now\(timezone\.utc\)\.(date\(\)|strftime\(\"%Y-%m-%d)")
    hits = []
    for p in root.glob("*.py"):
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if bad.search(line):
                hits.append(f"{p.name}:{i}")
    assert not hits, hits


def test_frontend_signal_dates_use_taipei():
    html = (Path(__file__).resolve().parents[1] / "templates" / "dashboard.html").read_text(encoding="utf-8")
    assert "const x8RefDate=" in html
    assert "String(h.generated_at||'').slice(0,10)" not in html
    assert "(h.generated_at||'').slice(0,10)" not in html
    assert "completed_at||'').slice(0,10)" not in html
