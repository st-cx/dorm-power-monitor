import datetime
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock


PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import app.core as core_mod
from app.core import PowerCore
from app.query_history import append_history, load_history, query_history_summary
from app.service import FetchResult
from app.storage import ConfigManager, DataManager


class K31IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = DataManager(os.path.join(self.tmp.name, "power_data.json"))
        self.cfg = ConfigManager(os.path.join(self.tmp.name, "config.json"))
        self.original_store = core_mod.data_manager
        self.original_cfg = core_mod.config_manager
        core_mod.data_manager = self.store
        core_mod.config_manager = self.cfg
        self.store.add_room("1-101")
        self.store.add_record("1-101", 100, time_str="2026-11-01 10:00:00")
        self.store.add_record("1-101", 90, time_str="2026-11-02 10:00:00")

    def tearDown(self):
        core_mod.data_manager = self.original_store
        core_mod.config_manager = self.original_cfg
        self.tmp.cleanup()

    def test_selected_backup_round_trip_through_core(self):
        with mock.patch.object(core_mod.service, "default_backup_dir",
                               return_value=os.path.join(self.tmp.name, "backup")):
            core = PowerCore()
            ok, path = core.backup_now()
            self.assertTrue(ok, path)
            self.store.add_record("1-101", 80, time_str="2026-11-03 10:00:00")
            ok, message = core.restore_backup_from(path)
            self.assertTrue(ok, message)
            self.assertEqual(len(core.data["1-101"]), 2)
            self.assertTrue(core.verify_backup(path)[0])
            self.assertEqual(len(core.list_backups()), 1)

    def test_query_history_is_bounded_and_summarized(self):
        path = os.path.join(self.tmp.name, "history.json")
        for index in range(502):
            append_history(FetchResult("1-101", index % 3 != 0,
                                       balance=index, message="test"), path)
        entries = load_history(path)
        self.assertEqual(len(entries), 500)
        self.assertEqual(entries[0]["balance"], 2)
        self.assertGreater(query_history_summary(entries)["success_rate"], 0)

    def test_monthly_empty_average_is_safe(self):
        from app.analysis import CostCalculator
        summary = CostCalculator.monthly_summary([], 0.58, 1)[0]
        self.assertIsNone(summary["avg_daily"])


if __name__ == "__main__":
    unittest.main()
