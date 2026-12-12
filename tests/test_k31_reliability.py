import datetime
import json
import os
import runpy
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)
TEST_TMP = os.path.join(PROJECT, "tests", ".tmp")
os.makedirs(TEST_TMP, exist_ok=True)

from app.analysis import ConsumptionAnalyzer, CostCalculator
from app.storage import DataManager


class RuntimePathTests(unittest.TestCase):
    def test_gui_entry_uses_its_own_directory(self):
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory(prefix="power-other-cwd-", dir=TEST_TMP) as other:
            try:
                os.chdir(other)
                runpy.run_path(os.path.join(PROJECT, "main.py"), run_name="k31_path_test")
                from app import constants
                self.assertEqual(os.getcwd(), other)
                self.assertEqual(constants.DATA_FILE, os.path.join(PROJECT, "power_data.json"))
                self.assertEqual(constants.CONFIG_FILE, os.path.join(PROJECT, "config.json"))
            finally:
                os.chdir(original_cwd)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="power-k31-backup-", dir=TEST_TMP)
        self.data_file = os.path.join(self.tmp, "power_data.json")
        self.db_file = os.path.join(self.tmp, "power_data.db")
        self.backup_dir = os.path.join(self.tmp, "backup")
        self.config_file = os.path.join(self.tmp, "config.json")
        with open(self.config_file, "w", encoding="utf-8") as stream:
            json.dump({"price_per_kwh": 0.58}, stream)
        self.store = DataManager(self.data_file, self.config_file)
        self.store.add_room("1-101")
        self.store.add_record("1-101", 100, time_str="2026-09-10 10:00:00")
        self.store.add_record("1-101", 90, time_str="2026-09-11 10:00:00")
        self.store.add_recharge("1-101", 50, "2026-09-11 12:00:00", amount_yuan=29)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_backup_contains_consistent_database_json_and_manifest(self):
        json_path = self.store.create_backup(self.backup_dir)
        self.assertIsNotNone(json_path)
        prefix = json_path[:-5]
        db_path = prefix + ".db"
        manifest_path = prefix + ".manifest.json"
        self.assertTrue(os.path.isfile(db_path))
        self.assertTrue(os.path.isfile(manifest_path))
        with sqlite3.connect(db_path) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM records").fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM recharges").fetchone()[0], 1)
        conn.close()
        with open(json_path, encoding="utf-8") as stream:
            mirror = json.load(stream)
        self.assertEqual(len(mirror["1-101"]), 2)
        self.assertEqual(len(mirror["recharges"]["1-101"]), 1)
        with open(manifest_path, encoding="utf-8") as stream:
            manifest = json.load(stream)
        self.assertEqual(manifest["format_version"], 2)
        self.assertTrue(self.store.verify_backup(json_path)[0])
        self.assertTrue(os.path.isfile(prefix + ".config.json"))

    def test_restore_uses_verified_database_snapshot(self):
        self.store.add_record("1-101", 80, time_str="2026-09-12 10:00:00")
        json_path = self.store.create_backup(self.backup_dir)
        self.store.add_record("1-101", 70, time_str="2026-09-13 10:00:00")
        with open(self.config_file, "w", encoding="utf-8") as stream:
            json.dump({"price_per_kwh": 0.7}, stream)
        restored, _ = self.store.restore_backup(json_path, self.backup_dir)
        self.assertTrue(restored)
        self.assertEqual(len(self.store.get_room_data("1-101")), 3)
        self.assertTrue(self.store.verify_backup(json_path)[0])
        with open(self.config_file, encoding="utf-8") as stream:
            self.assertEqual(json.load(stream)["price_per_kwh"], 0.58)
        self.assertTrue(os.path.isdir(os.path.join(self.backup_dir, "before_restore")))

    def test_restore_rejects_tampered_snapshot_without_touching_live_data(self):
        json_path = self.store.create_backup(self.backup_dir)
        before = len(self.store.get_room_data("1-101"))
        with open(json_path, "w", encoding="utf-8") as stream:
            json.dump({"1-101": []}, stream)
        restored, message = self.store.restore_backup(json_path)
        self.assertFalse(restored)
        self.assertIn("校验", message)
        self.assertEqual(len(self.store.get_room_data("1-101")), before)

    def test_backup_rotation_removes_the_whole_snapshot(self):
        json_path = self.store.create_backup(self.backup_dir)
        removed = self.store.prune_backups(self.backup_dir, keep=0)
        self.assertEqual(removed, 1)
        for suffix in (".json", ".db", ".manifest.json", ".config.json"):
            self.assertFalse(os.path.exists(json_path[:-5] + suffix))

    def test_invalid_legacy_backup_is_rejected(self):
        json_path = os.path.join(self.backup_dir, "power_data_20260910_100000.json")
        os.makedirs(self.backup_dir)
        with open(json_path, "w", encoding="utf-8") as stream:
            json.dump({"1-101": [{"time": "invalid", "balance": 100}]}, stream)
        self.assertFalse(self.store.verify_backup(json_path)[0])

    def test_backup_manifest_cannot_move_a_checked_file(self):
        json_path = self.store.create_backup(self.backup_dir)
        manifest_path = json_path[:-5] + ".manifest.json"
        with open(manifest_path, encoding="utf-8") as stream:
            manifest = json.load(stream)
        manifest["files"]["data.json"] = "renamed.json"
        os.rename(json_path, os.path.join(self.backup_dir, "renamed.json"))
        with open(manifest_path, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream)
        self.assertFalse(self.store.verify_backup(json_path)[0])

    def test_restore_aborts_when_protection_snapshot_cannot_be_created(self):
        json_path = self.store.create_backup(self.backup_dir)
        self.store.add_record("1-101", 80, time_str="2026-09-12 10:00:00")
        with mock.patch.object(self.store, "create_backup", return_value=None):
            restored, message = self.store.restore_backup(json_path, self.backup_dir)
        self.assertFalse(restored)
        self.assertIn("留底", message)
        self.assertEqual(len(self.store.get_room_data("1-101")), 3)

    def test_restore_rolls_back_data_and_config_after_write_failure(self):
        json_path = self.store.create_backup(self.backup_dir)
        self.store.add_record("1-101", 80, time_str="2026-09-12 10:00:00")
        with open(self.config_file, "w", encoding="utf-8") as stream:
            json.dump({"price_per_kwh": 0.7}, stream)
        replace_bytes = self.store._replace_file_bytes
        failed = [False]

        def fail_restore_write(path, payload):
            if not failed[0]:
                failed[0] = True
                raise OSError("simulated config failure")
            return replace_bytes(path, payload)

        with mock.patch.object(self.store, "_replace_file_bytes",
                               side_effect=fail_restore_write):
            restored, message = self.store.restore_backup(json_path, self.backup_dir)
        self.assertFalse(restored)
        self.assertIn("回滚", message)
        self.assertNotIn("回滚未完成", message)
        with sqlite3.connect(self.db_file) as conn:
            balances = [row[0] for row in conn.execute(
                "SELECT balance FROM records ORDER BY time")]
        conn.close()
        self.assertEqual(balances, [100, 90, 80])
        self.assertEqual(len(self.store.get_room_data("1-101")), 3)
        with open(self.config_file, encoding="utf-8") as stream:
            self.assertEqual(json.load(stream)["price_per_kwh"], 0.7)

    def test_restore_rolls_back_mirror_write_failure(self):
        json_path = self.store.create_backup(self.backup_dir)
        self.store.add_record("1-101", 80, time_str="2026-09-12 10:00:00")
        with mock.patch.object(self.store, "_write_json_or_raise",
                               side_effect=OSError("simulated mirror failure")):
            restored, message = self.store.restore_backup(json_path, self.backup_dir)
        self.assertFalse(restored)
        self.assertIn("回滚", message)
        with open(self.data_file, encoding="utf-8") as stream:
            mirror = json.load(stream)
        self.assertEqual(len(mirror["1-101"]), 3)
        self.assertEqual(len(self.store.get_room_data("1-101")), 3)

    def test_restore_rolls_back_transaction_failure(self):
        json_path = self.store.create_backup(self.backup_dir)
        self.store.add_record("1-101", 80, time_str="2026-09-12 10:00:00")
        with mock.patch.object(self.store, "_INSERT_RECORD",
                               "INSERT INTO missing_table VALUES (1)"):
            restored, message = self.store.restore_backup(json_path, self.backup_dir)
        self.assertFalse(restored)
        self.assertIn("回滚", message)
        with sqlite3.connect(self.db_file) as conn:
            balances = [row[0] for row in conn.execute(
                "SELECT balance FROM records ORDER BY time")]
        conn.close()
        self.assertEqual(balances, [100, 90, 80])

    def test_backup_manifest_must_reference_only_existing_snapshot(self):
        json_path = self.store.create_backup(self.backup_dir)
        manifest_path = json_path[:-5] + ".manifest.json"
        with open(manifest_path, encoding="utf-8") as stream:
            manifest = json.load(stream)
        manifest["sha256"]["extra.json"] = manifest["sha256"][os.path.basename(json_path)]
        with open(manifest_path, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream)
        self.assertFalse(self.store.verify_backup(json_path)[0])


class AnalysisTests(unittest.TestCase):
    def test_monthly_average_distinguishes_partial_and_complete_months(self):
        today = datetime.date.today()
        first = today.replace(day=1)
        previous_end = first - datetime.timedelta(days=1)
        previous_start = previous_end.replace(day=1)
        records = []
        for day in range(previous_end.day + 1):
            date = previous_start + datetime.timedelta(days=day)
            records.append({"time": f"{date:%Y-%m-%d} 23:00:00",
                            "balance": 1000 - day})
        summary = {item["month"]: item for item in CostCalculator.monthly_summary(records, 0.6, 2)}
        previous = summary[f"{previous_end:%Y-%m}"]
        current = summary[f"{first:%Y-%m}"]
        self.assertEqual(previous["observed_days"], previous_end.day - 1)
        self.assertEqual(previous["days_in_average"], previous_end.day - 1)
        self.assertFalse(previous["is_complete"])  # 首日缺少上月末基线
        self.assertEqual(current["observed_days"], 1)
        self.assertEqual(current["days_in_average"], 1)
        self.assertEqual(current["avg_daily"], 1.0)

    def test_peak_split_is_explicitly_an_estimate(self):
        records = [{"time": "2026-09-01 10:00:00", "balance": 100},
                   {"time": "2026-09-02 10:00:00", "balance": 90}]
        result = ConsumptionAnalyzer.peak_vs_offpeak(records)
        self.assertTrue(result["estimated"])
        self.assertIn("时长比例", result["method"])

    def test_incomplete_previous_month_is_not_marked_complete(self):
        today = datetime.date.today()
        previous_end = today.replace(day=1) - datetime.timedelta(days=1)
        start = previous_end.replace(day=5)
        records = []
        for day in range((previous_end - start).days + 1):
            date = start + datetime.timedelta(days=day)
            records.append({"time": f"{date:%Y-%m-%d} 23:00:00",
                            "balance": 1000 - day})
        summary = {item["month"]: item for item in
                   CostCalculator.monthly_summary(records, 0.6, 2)}
        previous = summary[f"{previous_end:%Y-%m}"]
        self.assertFalse(previous["is_complete"])
        self.assertEqual(previous["days_in_average"], previous_end.day - 5)

    def test_month_with_missing_day_is_not_complete(self):
        today = datetime.date.today()
        previous_end = today.replace(day=1) - datetime.timedelta(days=1)
        start = previous_end.replace(day=1)
        records = []
        for day in range(previous_end.day + 1):
            date = start + datetime.timedelta(days=day)
            if date.day == 15:
                continue
            records.append({"time": f"{date:%Y-%m-%d} 23:00:00",
                            "balance": 1000 - day})
        summary = {item["month"]: item for item in
                   CostCalculator.monthly_summary(records, 0.6, 2)}
        previous = summary[f"{previous_end:%Y-%m}"]
        self.assertFalse(previous["is_complete"])
        self.assertEqual(previous["days_in_average"], previous_end.day - 3)

    def test_partial_current_month_uses_only_observed_days(self):
        today = datetime.date.today()
        if today.day < 3:
            self.skipTest("需要当月至少三天")
        start = today.replace(day=2)
        records = []
        for day in range(today.day - 1):
            date = start + datetime.timedelta(days=day)
            records.append({"time": f"{date:%Y-%m-%d} 23:00:00",
                            "balance": 1000 - day})
        current = CostCalculator.monthly_summary(records, 0.6, 1)[0]
        self.assertFalse(current["is_complete"])
        self.assertEqual(current["days_in_average"], max(0, current["observed_days"] - 1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
