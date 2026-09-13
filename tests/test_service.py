# -*- coding: utf-8 -*-
"""抓取服务测试：classify 判定、落库、批量汇总、通知节流、自动备份

全部使用临时目录与假客户端，不联网、不触碰真实数据。
运行：python -m unittest discover -s tests -v
"""

import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app import service                                  # noqa: E402
from app.storage import DataManager                      # noqa: E402


class FakeClient:
    """可编排的假 API 客户端"""

    def __init__(self, responses):
        # responses: {room_id: (success, balance, message, source_time)}
        self.responses = responses
        self.calls = []

    def fetch_power_balance_with_time(self, building, room):
        room_id = f"{building}-{room}"
        self.calls.append(room_id)
        if room_id not in self.responses:
            return False, 0, "接口无此房间", None
        return self.responses[room_id]


class BoomClient:
    def fetch_power_balance_with_time(self, building, room):
        raise RuntimeError("网络炸了")


class ServiceTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hermes-service-test-")
        self.store = DataManager(os.path.join(self.tmp, "power_data.json"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestClassify(ServiceTestBase):
    def test_no_history_is_initial(self):
        self.assertEqual(
            service.classify_query_status("1-101", 100.0, None, records=[]),
            "initial_record")

    def test_balance_changed(self):
        records = [{"time": "2026-09-10 10:00:00", "balance": 100.0}]
        self.assertEqual(
            service.classify_query_status("1-101", 99.0, None, records=records),
            "balance_changed")

    def test_time_advanced_when_balance_same(self):
        records = [{"time": "2026-09-10 10:00:00", "balance": 100.0}]
        self.assertEqual(
            service.classify_query_status(
                "1-101", 100.0, "2026-09-10 12:00:00", records=records),
            "time_advanced")

    def test_confirmed_no_change(self):
        records = [{"time": "2026-09-10 10:00:00", "balance": 100.0}]
        self.assertEqual(
            service.classify_query_status("1-101", 100.0, None, records=records),
            "confirmed_no_change")
        self.assertEqual(
            service.classify_query_status(
                "1-101", 100.0, "2026-09-10 10:00:00", records=records),
            "confirmed_no_change")


class TestFetchRoom(ServiceTestBase):
    def test_success_writes_record(self):
        client = FakeClient({"1-101": (True, 88.5, "成功", None)})
        result = service.fetch_room(client, "1-101", store=self.store)

        self.assertTrue(result.success)
        self.assertEqual(result.balance, 88.5)
        self.assertEqual(result.query_status, "initial_record")
        self.assertEqual(result.write_action, "append")
        records = self.store.get_room_data("1-101")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["source"], "api")
        self.assertEqual(records[0]["time_source"], "local_time")

    def test_api_time_source_marked(self):
        client = FakeClient({"1-101": (True, 88.5, "成功", "2026-09-10 12:00:00")})
        result = service.fetch_room(client, "1-101", store=self.store)
        self.assertEqual(result.query_status, "initial_record")
        self.assertEqual(
            self.store.get_room_data("1-101")[0]["time_source"], "api_time")

    def test_second_fetch_same_balance_is_skipped(self):
        client = FakeClient({"1-101": (True, 88.5, "成功", None)})
        service.fetch_room(client, "1-101", store=self.store)
        again = service.fetch_room(client, "1-101", store=self.store)
        self.assertEqual(again.query_status, "confirmed_no_change")
        # 30 秒内重复查询走去抖(skip_debounce)，间隔更久则走去重(skip_duplicate)
        self.assertTrue(again.write_action.startswith("skip"),
                        f"unexpected action: {again.write_action}")
        self.assertEqual(len(self.store.get_room_data("1-101")), 1)

    def test_invalid_room_id(self):
        result = service.fetch_room(FakeClient({}), "abc", store=self.store)
        self.assertFalse(result.success)
        self.assertEqual(result.query_status, "fetch_failed")
        self.assertIn("房间号", result.message)

    def test_api_failure_is_reported(self):
        client = FakeClient({"1-101": (False, 0, "请求超时", None)})
        result = service.fetch_room(client, "1-101", store=self.store)
        self.assertFalse(result.success)
        self.assertEqual(result.message, "请求超时")
        self.assertEqual(self.store.get_room_data("1-101"), [])

    def test_unconfigured_api_url_gives_actionable_error(self):
        class ConfiguredButEmpty:
            api_url = ""                     # config.json 里 api_url 还没填
            def fetch_power_balance_with_time(self, building, room):
                return True, 100.0, "ok", None
        result = service.fetch_room(ConfiguredButEmpty(), "1-101", store=self.store)
        self.assertFalse(result.success)
        self.assertIn("尚未配置", result.message)

    def test_client_exception_is_contained(self):
        result = service.fetch_room(BoomClient(), "1-101", store=self.store)
        self.assertFalse(result.success)
        self.assertIn("网络炸了", result.message)


class TestFetchRooms(ServiceTestBase):
    def test_summary_counts_and_callback(self):
        client = FakeClient({
            "1-101": (True, 88.5, "ok", None),
            "1-103": (True, 12.0, "ok", None),
        })
        seen = []
        summary = service.fetch_rooms(
            client, ["1-101", "1-102", "1-103"], store=self.store,
            on_result=seen.append)

        self.assertEqual(summary.total, 3)
        self.assertEqual(summary.ok_count, 2)
        self.assertEqual(len(summary.failures), 1)
        self.assertIn("1-102", summary.failure_text())
        self.assertEqual([r.room_id for r in seen], ["1-101", "1-102", "1-103"])

    def test_resolve_rooms_prefers_registered(self):
        self.store.add_room("1-300")
        self.assertEqual(
            service.resolve_rooms({"default_room": "1-999"}, store=self.store),
            ["1-300"])
        self.assertEqual(
            service.resolve_rooms({}, store=self.store, override="1—101"),
            ["1-101"])

    def test_resolve_rooms_falls_back_to_default(self):
        self.assertEqual(
            service.resolve_rooms({"default_room": "1-101"}, store=self.store),
            ["1-101"])
        self.assertEqual(service.resolve_rooms({}, store=self.store), [])


class TestNotifyThrottle(ServiceTestBase):
    def test_cooldown_and_persistence(self):
        state_file = os.path.join(self.tmp, "state.json")
        throttle = service.NotifyThrottle(state_file, cooldown_hours=12.0)
        self.assertTrue(throttle.allow("1-101"))
        throttle.mark("1-101")
        throttle.flush()
        self.assertFalse(throttle.allow("1-101"))
        self.assertTrue(throttle.allow("1-102"))
        self.assertTrue(os.path.exists(state_file))
        with open(state_file, encoding="utf-8") as f:
            self.assertIn("1-101", json.load(f))

        # 新实例读取同一状态文件后仍受冷却约束
        again = service.NotifyThrottle(state_file, cooldown_hours=12.0)
        self.assertFalse(again.allow("1-101"))

        # 冷却时间设为 0 时立即可再提醒
        no_wait = service.NotifyThrottle(state_file, cooldown_hours=0.0)
        self.assertTrue(no_wait.allow("1-101"))

    def test_broken_state_file_is_tolerated(self):
        state_file = os.path.join(self.tmp, "bad.json")
        with open(state_file, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertTrue(service.NotifyThrottle(state_file).allow("1-101"))


class TestNotifyIfLow(ServiceTestBase):
    def _result(self, balance, ok=True):
        return service.FetchResult("1-101", ok, balance=balance, message="ok")

    def test_notifies_below_threshold_once(self):
        cfg = {"notify_enabled": True,
               "alert_rules": {"low_power": {"threshold": 20}},
               "price_per_kwh": 0.67}
        throttle = service.NotifyThrottle(os.path.join(self.tmp, "s.json"))
        with mock.patch.object(service, "send_notification", return_value=True) as sent:
            self.assertTrue(service.notify_if_low(self._result(15.0), cfg, throttle))
            self.assertFalse(service.notify_if_low(self._result(14.0), cfg, throttle))
        self.assertEqual(sent.call_count, 1)
        self.assertIn("1-101", sent.call_args[0][0])

    def test_silent_when_disabled_or_above_threshold(self):
        throttle = service.NotifyThrottle(os.path.join(self.tmp, "s.json"))
        disabled = {"notify_enabled": False,
                    "alert_rules": {"low_power": {"threshold": 20}}}
        enabled = {"notify_enabled": True,
                   "alert_rules": {"low_power": {"threshold": 20}}}
        with mock.patch.object(service, "send_notification", return_value=True) as sent:
            self.assertFalse(service.notify_if_low(self._result(5.0), disabled, throttle))
            self.assertFalse(service.notify_if_low(self._result(99.0), enabled, throttle))
            self.assertFalse(
                service.notify_if_low(self._result(5.0, ok=False), enabled, throttle))
        sent.assert_not_called()


class FlakyClient:
    """前 N 次返回网络错误，之后恢复正常（模拟休眠唤醒后网卡未就绪）"""

    def __init__(self, fail_times, balance=88.5, message="请求超时"):
        self.fail_times = fail_times
        self.balance = balance
        self.message = message
        self.calls = 0

    def fetch_power_balance_with_time(self, building, room):
        self.calls += 1
        if self.calls <= self.fail_times:
            return False, 0, self.message, None
        return True, self.balance, "ok", None


class TestRetryOnNetworkFailure(ServiceTestBase):
    def test_retries_once_after_network_failure(self):
        client = FlakyClient(fail_times=1)          # 第一轮全失败
        self.store.add_room("1-101")
        summary = service.run_fetch_once(
            {}, client, store=self.store, rooms=["1-101"], notify=False,
            backup=False, retry_delay=0.01, logger_=mock.Mock())
        self.assertEqual(summary.ok_count, 1)       # 重试后成功
        self.assertEqual(client.calls, 2)
        self.assertEqual(len(self.store.get_room_data("1-101")), 1)

    def test_no_retry_when_failure_is_not_network(self):
        client = FlakyClient(fail_times=99, message="接口无此房间")
        summary = service.run_fetch_once(
            {}, client, store=self.store, rooms=["1-101"], notify=False,
            backup=False, retry_delay=0.01, logger_=mock.Mock())
        self.assertEqual(summary.ok_count, 0)
        self.assertEqual(client.calls, 1)           # 非网络问题不浪费一次重试

    def test_retry_disabled_with_zero_delay(self):
        client = FlakyClient(fail_times=1)
        summary = service.run_fetch_once(
            {}, client, store=self.store, rooms=["1-101"], notify=False,
            backup=False, retry_delay=0, logger_=mock.Mock())
        self.assertEqual(summary.ok_count, 0)
        self.assertEqual(client.calls, 1)

    def test_partial_failure_does_not_trigger_retry(self):
        client = FakeClient({"1-101": (True, 88.5, "ok", None),
                             "1-102": (False, 0, "请求超时", None)})
        summary = service.run_fetch_once(
            {}, client, store=self.store, rooms=["1-101", "1-102"],
            notify=False, backup=False, retry_delay=0.01, logger_=mock.Mock())
        self.assertEqual(summary.ok_count, 1)
        self.assertEqual(len(client.calls), 2)      # 只查了一轮


class TestBackupRotation(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.backup_dir = os.path.join(self.tmp, "backup")
        self.store.add_room("1-101")
        self.store.add_record("1-101", 100.0, time_str="2026-09-10 10:00:00")

    def test_prune_by_age_keeps_newest(self):
        os.makedirs(self.backup_dir, exist_ok=True)
        now = datetime.datetime.now()
        paths = []
        for i in range(6):
            p = os.path.join(self.backup_dir, f"power_data_2026090{i}_120000.json")
            with open(p, "w", encoding="utf-8") as f:
                f.write("{}")
            stamp = (now - datetime.timedelta(days=100 - i * 10)).timestamp()
            os.utime(p, (stamp, stamp))
            paths.append(p)
        removed = self.store.prune_backups_by_age(self.backup_dir, days=25, keep_min=2)
        left = self.store._backup_files(self.backup_dir)
        self.assertEqual(len(left), 2)              # 超过 25 天的都清掉，但至少留 2 份
        self.assertGreaterEqual(removed, 1)
        self.assertTrue(all(p in left for p in paths[-2:]))

    def test_daily_interval_blocks_second_backup(self):
        first = service.maybe_auto_backup({"auto_backup_days": 30},
                                          store=self.store,
                                          backup_dir=self.backup_dir)
        self.assertIsNotNone(first)
        second = service.maybe_auto_backup({"auto_backup_days": 30},
                                           store=self.store,
                                           backup_dir=self.backup_dir)
        self.assertIsNone(second)                   # 同一天不重复备份


class TestAutoBackup(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.backup_dir = os.path.join(self.tmp, "backup")
        self.store.add_room("1-101")
        self.store.add_record("1-101", 100.0, time_str="2026-09-10 10:00:00")

    def test_backup_created_then_gated_by_interval(self):
        first = service.maybe_auto_backup({"auto_backup_days": 7},
                                          store=self.store,
                                          backup_dir=self.backup_dir)
        self.assertIsNotNone(first)
        self.assertTrue(os.path.exists(first))
        self.assertTrue(first.startswith(self.backup_dir))
        # 刚备份过，第二次不再产生新备份
        second = service.maybe_auto_backup({"auto_backup_days": 7},
                                           store=self.store,
                                           backup_dir=self.backup_dir)
        self.assertIsNone(second)

    def test_invalid_interval_falls_back(self):
        ok = service.maybe_auto_backup({"auto_backup_days": "abc"},
                                       store=self.store, backup_dir=self.backup_dir)
        self.assertIsNotNone(ok)

    def test_default_backup_dir_is_anchored_to_project(self):
        self.assertEqual(
            os.path.dirname(service.default_backup_dir()), PROJECT)


class TestRunFetchOnce(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.backup_dir = os.path.join(self.tmp, "backup")

    def test_full_round_with_backup_and_notify(self):
        state_file = os.path.join(self.tmp, "state.json")
        client = FakeClient({"1-101": (True, 8.0, "ok", None)})
        self.store.add_room("1-101")
        logs = []
        with mock.patch.object(service, "send_notification", return_value=True) as sent:
            summary = service.run_fetch_once(
                {"notify_enabled": True,
                 "alert_rules": {"low_power": {"threshold": 20}},
                 "auto_backup_days": 1},
                client, store=self.store, state_file=state_file,
                backup_dir=self.backup_dir,
                logger_=mock.Mock(), on_result=logs.append)
        self.assertEqual(summary.ok_count, 1)
        self.assertEqual(len(logs), 1)
        self.assertEqual(sent.call_count, 1)               # 低电量提醒
        self.assertTrue(os.path.exists(state_file))        # 节流状态已落盘
        self.assertTrue(any(f.startswith("power_data_")
                            for f in os.listdir(self.backup_dir)))   # 已自动备份

    def test_no_rooms_is_handled(self):
        log = mock.Mock()
        summary = service.run_fetch_once({}, FakeClient({}), store=self.store,
                                         logger_=log, backup=False)
        self.assertEqual(summary.total, 0)
        log.warning.assert_called()

    def test_room_override_limits_scope(self):
        client = FakeClient({"1-101": (True, 1.0, "ok", None),
                             "1-102": (True, 2.0, "ok", None)})
        summary = service.run_fetch_once({}, client, store=self.store,
                                         rooms=["1-101"], notify=False,
                                         backup=False)
        self.assertEqual([r.room_id for r in summary.results], ["1-101"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
