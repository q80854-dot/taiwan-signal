"""驗收項目必須有足夠的品項覆蓋與可對帳委託，不能空集合通過。"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

import acceptance as A
from engine import catalog, store as es
import freshness
from state_store import store

TPE = timezone(timedelta(hours=8))
NOW = datetime(2031, 4, 1, 12, tzinfo=TPE)
DAYS = sorted((NOW.date() - timedelta(days=i)).isoformat()
              for i in range(1, 36)
              if (NOW.date() - timedelta(days=i)).weekday() < 5)
KEYS = sorted(k for k, d in catalog.DATASETS.items()
              if k not in catalog.SAME_DATA and d.period == "day"
              and catalog.SLOT_NIGHT in d.slots and d.market != "TAIFEX")


def rows(keys, days):
    return [{"dataset": k, "data_date": d, "first_seen_at": d + "T22:00:00+08:00"}
            for k in keys for d in days]


def ontime(data):
    class Cursor:
        def execute(self, sql, params):
            return self

        def fetchall(self):
            return data

    @contextmanager
    def db():
        yield Cursor()

    with patch.object(es, "_db", db), patch.object(freshness, "is_trading_day", lambda d: d.weekday() < 5):
        return A.ontime(NOW)


class AcceptanceCoverageTests(unittest.TestCase):
    def test_ontime_cannot_pass_with_unobserved_datasets(self):
        result = ontime(rows(KEYS[:1], DAYS))
        self.assertEqual(result["status"], "short")
        self.assertIn("100%", result["value"])
        self.assertIn("尚無紀錄", result["how"])

    def test_ontime_each_dataset_needs_history(self):
        self.assertEqual(ontime(rows(KEYS[:-1], DAYS) + rows(KEYS[-1:], DAYS[-1:]))["status"], "short")

    def test_ontime_all_datasets_with_full_history_can_pass(self):
        self.assertEqual(ontime(rows(KEYS, DAYS))["status"], "met")

    def test_ontime_missing_day_after_first_observation_is_failure(self):
        data = [r for r in rows(KEYS, DAYS) if r["data_date"] != DAYS[-2]]
        self.assertEqual(ontime(data)["status"], "missed")

    def test_desk_empty_success_is_not_evidence(self):
        for status, n, bad, expected in [
            ("ok", 0, 0, "none"), ("ok", 2, 0, "met"),
            ("bad", 0, 1, "missed"), ("unk", 0, 0, "unk"),
        ]:
            with self.subTest(status=status, n=n, bad=bad):
                with patch.object(store, "read_meta", return_value=("ok", {
                    "s": status, "n": n, "bad": bad, "at": int(NOW.timestamp())})):
                    self.assertEqual(A.desk(NOW)["status"], expected)
