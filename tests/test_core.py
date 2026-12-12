# -*- coding: utf-8 -*-
"""核心引擎测试：分析口径、告警、查询落库、外部写入感知、房间切换

做法：把 app.core 里的 config_manager / data_manager 单例替换为临时实例，
既能测到真实计算路径，又完全不触碰用户数据。
运行：python -m unittest discover -s tests -v
"""

import csv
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

import app.core as core_mod                                  # noqa: E402
from app.core import PowerCore                               # noqa: E402
from app.storage import ConfigManager, DataManager           # noqa: E402
from app.utils import FileUtils                              # noqa: E402


class FakeClient:
    def __init__(self, success=True, balance=100.0, message="ok", source_time=None):
        self.success = success
        self.balance = balance
        self.message = message
        self.source_time = source_time

    def fetch_power_balance_with_time(self, building, room):
        return self.success, self.balance, self.message, self.source_time


class CoreTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hermes-core-test-")
        self.backup_dir = os.path.join(self.tmp, "backup")
        self.store = DataManager(os.path.join(self.tmp, "power_data.json"))
        self.cfg = ConfigManager(os.path.join(self.tmp, "config.json"))
        self._orig_store = core_mod.data_manager
        self._orig_cfg = core_mod.config_manager
        core_mod.data_manager = self.store
        core_mod.config_manager = self.cfg
        self._orig_export = FileUtils.get_export_directory
        FileUtils.get_export_directory = staticmethod(
            lambda subdir="": self.tmp)
        # 备份目录必须指向临时目录：默认实现锚定在项目目录，否则会污染真实备份
        self._backup_patch = mock.patch.object(
            core_mod.service, "default_backup_dir", lambda: self.backup_dir)
        self._backup_patch.start()
        self._notify = mock.patch.object(core_mod, "send_notification",
                                         return_value=True).start()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        mock.patch.stopall()
        FileUtils.get_export_directory = self._orig_export
        core_mod.data_manager = self._orig_store
        core_mod.config_manager = self._orig_cfg
        shutil.rmtree(self.tmp, ignore_errors=True)

    def seed_daily(self, room="1-101", days=20, start=500.0, per_day=10.0,
                   end_offset_days=0):
        """写入连续 N 天的每日消耗记录（每天一条）"""
        self.store.add_room(room)
        base = datetime.datetime.now() - datetime.timedelta(days=(days - 1 + end_offset_days))
        for i in range(days):
            when = base + datetime.timedelta(days=i)
            self.store.add_record(
                room, start - per_day * i,
                time_str=when.strftime("%Y-%m-%d 12:00:00"),
                query_status="balance_changed")
        return start - per_day * (days - 1)


class TestAnalyze(CoreTestBase):
    def test_daily_math_and_risk(self):
        final = self.seed_daily(days=20, start=400.0, per_day=10.0)
        core = PowerCore()
        result = core.analyze(use_cache=False)

        self.assertAlmostEqual(result.current, final, places=2)
        self.assertAlmostEqual(result.daily_avg, 10.0, places=1)
        self.assertAlmostEqual(result.days_left, final / 10.0, places=1)
        self.assertEqual(result.risk_color, "#2ecc71")   # 余额充足 -> 绿色
        self.assertEqual(len(result.history_vals), 20)
        self.assertGreater(result.per_person_balance_kwh, 0)

    def test_single_record_fallback(self):
        self.store.add_room("1-101")
        self.store.add_record("1-101", 50.0, time_str="2026-09-10 10:00:00")
        result = PowerCore().analyze(use_cache=False)

        self.assertAlmostEqual(result.current, 50.0, places=2)
        self.assertIsNone(result.daily_avg)
        self.assertIsNone(result.days_left)
        self.assertIn("数据不足", result.prediction_confidence_note)

    def test_analyze_without_data_returns_none(self):
        self.assertIsNone(PowerCore().analyze(use_cache=False))

    def test_low_power_and_budget_alerts(self):
        self.seed_daily(days=20, start=200.0, per_day=8.0)   # 末日余额 48
        cfg = self.cfg.load()
        cfg["alert_rules"]["low_power"]["threshold"] = 60.0  # 触发低电量
        cfg["monthly_budget"] = 10.0                         # 触发超预算
        self.cfg.save(cfg)

        result = PowerCore().analyze(use_cache=False)
        joined = " ".join(result.alerts)
        self.assertIn("电量不足", joined)
        self.assertIn("本月电费", joined)
        self.assertGreater(result.budget_pct, 80)

    def test_cache_reuse_and_invalidation(self):
        self.seed_daily(days=12)
        core = PowerCore()
        first = core.analyze()
        self.assertIs(core.analyze(), first)             # 命中缓存
        self.store.add_record("1-101", 1.0, time_str="2026-09-10 23:59:00")
        core._reload_data()
        self.assertIsNot(core.analyze(), first)

    def test_overview_keeps_cache_when_data_is_unchanged(self):
        """概览只读不应让下一次主分析重复执行重型预测。"""
        self.seed_daily(days=12)
        core = PowerCore()
        first = core.analyze()

        core.get_room_overview()

        self.assertIs(core.analyze(), first)


class TestFetchOnline(CoreTestBase):
    def test_success_writes_record_and_status(self):
        self.store.add_room("1-101")
        self.store.add_record("1-101", 100.0, time_str="2026-09-10 10:00:00")
        core = PowerCore()
        core.api_client = FakeClient(balance=95.5)

        ok, balance, msg = core.fetch_online()
        self.assertTrue(ok)
        self.assertEqual(balance, 95.5)
        self.assertEqual(core.last_query_info["status"], "balance_changed")
        self.assertEqual(core.last_query_info["write_action"], "append")
        self.assertEqual(len(self.store.get_room_data("1-101")), 2)

    def test_failure_is_reported_without_writing(self):
        self.store.add_room("1-101")
        core = PowerCore()
        core.api_client = FakeClient(success=False, message="请求超时")

        ok, balance, msg = core.fetch_online()
        self.assertFalse(ok)
        self.assertEqual(msg, "请求超时")
        self.assertEqual(core.last_query_info["status"], "fetch_failed")
        self.assertEqual(self.store.get_room_data("1-101"), [])

    def test_query_history_stays_in_the_store_data_directory(self):
        core = PowerCore()
        core.api_client = FakeClient(balance=95.5)
        with mock.patch("app.query_history.append_history") as history:
            core.fetch_online()
        history_path = history.call_args[0][1]
        self.assertEqual(os.path.dirname(history_path), self.tmp)

    def test_low_balance_triggers_notification(self):
        self.store.add_room("1-101")
        core = PowerCore()
        core.api_client = FakeClient(balance=5.0)        # 低于阈值 20
        core.fetch_online()
        self._notify.assert_called_once()
        self.assertIn("低电量", self._notify.call_args[0][0])

    def test_fetch_all_rooms_summary(self):
        for room in ("1-101", "1-102"):
            self.store.add_room(room)
        core = PowerCore()
        core.api_client = FakeClient(balance=77.0)

        ok_n, total, failed = core.fetch_all_rooms()
        self.assertEqual((ok_n, total), (2, 2))
        self.assertEqual(failed, "")
        self.assertEqual(core.current_room, "1-101")     # 批量后仍停留在原房间


class TestExternalSync(CoreTestBase):
    def test_refresh_from_disk_detects_background_writes(self):
        self.seed_daily(days=5)
        core = PowerCore()
        self.assertFalse(core.refresh_from_disk())        # 无变化

        other = DataManager(os.path.join(self.tmp, "power_data.json"))
        other.add_record("1-101", 1.23, time_str="2026-09-11 08:00:00",
                         query_status="balance_changed")
        self.assertTrue(core.refresh_from_disk())         # 感知到外部写入
        self.assertFalse(core.refresh_from_disk())        # 指纹已更新，不再重复刷新
        self.assertTrue(any(abs(r["balance"] - 1.23) < 1e-6
                            for r in core.data["1-101"]))


class TestRoomsAndConfig(CoreTestBase):
    def test_switch_room_persists_and_validates(self):
        self.store.add_room("1-102")
        core = PowerCore()
        self.assertTrue(core.switch_room("1-102"))
        self.assertEqual(core.current_room, "1-102")
        self.assertEqual(self.cfg.get("default_room"), "1-102")
        self.assertFalse(core.switch_room("bad-id"))
        self.assertEqual(core.current_room, "1-102")

    def test_room_members_and_overview(self):
        self.seed_daily(days=10)
        core = PowerCore()
        core.set_room_members("1-101", 6)
        self.assertEqual(core.room_members("1-101"), 6)

        overview = core.get_room_overview()
        self.assertEqual(len(overview), 1)
        row = overview[0]
        for key in ("room", "balance", "days_left", "month_cost",
                    "per_person_cost", "risk_color"):
            self.assertIn(key, row)
        self.assertAlmostEqual(row["per_person_cost"],
                               round(row["month_cost"] / 6, 2), places=2)


class TestImportExport(CoreTestBase):
    def test_import_csv_skips_header_and_bad_rows(self):
        self.store.add_room("1-101")
        path = os.path.join(self.tmp, "in.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time", "balance"])
            w.writerow(["2026-09-01 10:00:00", "100.5"])
            w.writerow(["2026-09-02 10:00:00", "95.0"])
            w.writerow(["坏数据", "abc"])
        core = PowerCore()
        ok, msg = core.import_csv(path)
        self.assertTrue(ok, msg)
        self.assertEqual(len(self.store.get_room_data("1-101")), 2)

    def test_export_csv_path(self):
        self.seed_daily(days=3)
        core = PowerCore()
        ok, path = core.export_csv()
        self.assertTrue(ok, path)
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.startswith(self.tmp))

    def test_backup_now_and_status(self):
        self.seed_daily(days=3)
        core = PowerCore()
        ok, path = core.backup_now()
        self.assertTrue(ok, path)
        self.assertTrue(os.path.exists(path))
        self.assertTrue(path.startswith(self.backup_dir))

        status = core.backup_status()
        self.assertEqual(status["count"], 1)
        self.assertTrue(status["latest_ago"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
