"""用户决定充值、查账与恢复数据时依赖的边界。"""
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.analysis import CostCalculator
from app.notify import send_notification
from app.period_insights import generate_insights
from app.predictor import PowerPredictor, HAS_SKLEARN
from app.query_history import load_history
from app.reports import generate_report
from app.service import FetchResult, NotifyThrottle, notify_if_low
from app.storage import DataManager


class DecisionTests(unittest.TestCase):
    @unittest.skipUnless(HAS_SKLEARN, "线性回归为可选依赖")
    def test_five_kwh_per_day_has_a_forty_six_day_horizon(self):
        opening = dt.date(2026, 9, 1)
        records = [{"time": str(opening + dt.timedelta(days=i)), "balance": 300 - 5*i}
                   for i in range(15)]
        result = PowerPredictor()._linear_regression(records, 230, 0.63)
        self.assertAlmostEqual(result["days_left"], 46)
        self.assertAlmostEqual(result["forecast_data"][0][1], 225)

    def test_complete_month_requires_previous_month_end(self):
        end = dt.date.today().replace(day=1) - dt.timedelta(days=1)
        base = end.replace(day=1) - dt.timedelta(days=1)
        records = [{"time": str(base + dt.timedelta(days=i)), "balance": 200-i}
                   for i in range(end.day + 1)]
        complete = CostCalculator.monthly_summary(records, 1, 2)[1]
        self.assertTrue(complete["is_complete"])
        self.assertEqual(complete["baseline_date"], str(base))
        self.assertEqual(complete["days_in_average"], end.day)
        incomplete = CostCalculator.monthly_summary(records[1:], 1, 2)[1]
        self.assertFalse(incomplete["is_complete"])
        self.assertEqual(incomplete["baseline_date"], str(base + dt.timedelta(days=1)))

    def test_gap_entering_a_report_is_not_charged_to_that_period(self):
        records = [{"time": "2026-11-01", "balance": 100}, {"time": "2026-11-10", "balance": 40}]
        period = generate_insights(records, today=dt.date(2026,11,15), current_start="2026-11-09",
                                   current_end="2026-11-14")["period"]
        self.assertEqual(period["reference_days"], 0)
        self.assertIsNone(period["current_daily_avg"])
        self.assertFalse(period["comparison_comparable"])

    def test_html_observed_use_survives_top_up(self):
        start = dt.date.today() - dt.timedelta(days=4)
        records = [{"time": str(start + dt.timedelta(days=i)) + " " + time, "balance": val}
                   for i, time, val in [(0,"19:00",100), (1,"12:00",90),
                                        (1,"18:00",190), (2,"19:00",185)]]
        with tempfile.TemporaryDirectory() as tmp, patch("app.reports.file_utils.get_export_directory", return_value=tmp), patch("app.reports._render_report_chart", return_value=""):
            ok, path = generate_report("1-101", records, 0.6, 100, "weekly")
            self.assertTrue(ok, path)
            self.assertIn("15.00 度 (¥9.00)", Path(path).read_text(encoding="utf-8"))

    def test_no_notification_receipt_leaves_cooldown_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            throttle = NotifyThrottle(str(Path(tmp)/"state.json"))
            result = FetchResult("1-101", True, 3)
            with patch("app.service.send_notification", return_value=False):
                self.assertFalse(notify_if_low(result, {}, throttle))
                self.assertTrue(throttle.allow(result.room_id))
            with patch("app.notify.send_desktop_notification", return_value=False), patch("app.notify.send_email", return_value=True):
                self.assertTrue(send_notification("t", "m", email_cfg={"enabled":True}))

    def test_opening_preserves_distinct_near_equal_readings(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = DataManager(str(Path(tmp)/"power_data.json"))
            store.add_records_batch("1-101", [{"time":"2026-11-01 10:00:00","balance":10},
                                               {"time":"2026-11-02 10:00:00","balance":9.995}])
            self.assertEqual(len(store.load()["1-101"]), 2)

    def test_two_processes_preserve_both_rooms_and_diagnostics(self):
        worker = """
from app.constants import QUERY_HISTORY_FILE
from app.query_history import append_history
from app.service import FetchResult
from app.storage import data_manager
import sys
room = sys.argv[1]
for i in range(12):
    data_manager.add_record(room, 100-i, time_str=f'2026-11-01 {i:02}:00:00')
    append_history(FetchResult(room, True, 100-i), QUERY_HISTORY_FILE)
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, DORM_POWER_DATA_DIR=tmp)
            jobs = [subprocess.Popen([sys.executable, "-c", worker, room],
                                     cwd=Path(__file__).resolve().parents[1], env=env)
                    for room in ("1-101","1-102")]
            self.assertEqual([job.wait(timeout=35) for job in jobs], [0,0])
            mirror = json.loads((Path(tmp)/"power_data.json").read_text(encoding="utf-8"))
            store = DataManager(str(Path(tmp)/"power_data.json"))
            persisted = store.load()
            self.assertEqual(set(persisted), {"1-101", "1-102"})
            for room, rows in persisted.items():
                self.assertEqual([r["balance"] for r in rows], list(range(100,88,-1)))
                self.assertEqual([r["balance"] for r in mirror[room]], [r["balance"] for r in rows])
            self.assertEqual(len(load_history(str(Path(tmp)/"query_history.json"))),24)
