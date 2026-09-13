# -*- coding: utf-8 -*-
"""数据体检工具测试：损坏批次识别与记录删除

运行：python -m unittest discover -s tests -v
"""

import os
import shutil
import sys
import tempfile
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import repair_data                                            # noqa: E402
from app.storage import DataManager                            # noqa: E402


def rec(time_str, balance, source="legacy"):
    return {"time": time_str, "balance": balance, "source": source,
            "time_source": "unknown", "fetched_at": "", "query_status": ""}


class TestCorruptDetector(unittest.TestCase):
    """复现 2025-12 那批真实损坏数据的特征"""

    def setUp(self):
        self.clean = [
            rec("2025-12-08 15:52:01", 460.87, "api"),
            rec("2026-03-09 18:53:06", 188.27, "api"),
            rec("2026-03-17 11:44:27", 128.97, "api"),
        ]
        self.corrupt = [
            rec("2025-12-03 22:06:44", 514.47),
            rec("2025-12-03 22:06:54", 33.83),      # 10 秒掉 480 度
            rec("2025-12-03 22:06:56", 79.37),
            rec("2025-12-24 19:01:09", 358.42),
            rec("2025-12-24 19:01:14", 62.42),      # 5 秒掉 296 度
            rec("2025-12-24 19:01:16", 28.76),
        ]

    def test_detects_burst_with_impossible_jump(self):
        records = sorted(self.clean + self.corrupt, key=lambda r: r["time"])
        found, notes = repair_data.find_corrupt_records(records)
        self.assertEqual(len(found), 6)
        self.assertEqual({r["time"] for r in found},
                         {r["time"] for r in self.corrupt})
        self.assertTrue(any("480" in n for n in notes))

    def test_isolated_record_matching_dirty_value_is_flagged(self):
        lonely = rec("2026-01-08 20:13:33", 358.42)
        records = sorted(self.clean + self.corrupt + [lonely],
                         key=lambda r: r["time"])
        found, _ = repair_data.find_corrupt_records(records)
        self.assertIn(lonely["time"], {r["time"] for r in found})

    def test_clean_data_is_untouched(self):
        # 正常的一天多条记录（后台每 2 小时抓一次）不应被判为损坏
        dense = [rec("2026-09-%02d %02d:00:01" % (10 + i // 4, (i % 4) * 6), 500.0 - i,
                     "api") for i in range(12)]
        # 一次真实充值（隔了几十分钟，跳变大）
        recharge = [rec("2026-09-12 10:14:48", 3.47, "api"),
                    rec("2026-09-12 16:00:01", 158.60, "api")]
        found, _ = repair_data.find_corrupt_records(dense + recharge)
        self.assertEqual(found, [])

    def test_slow_drift_is_not_a_burst(self):
        drift = [rec("2026-09-%02d 12:00:00" % (i + 1), 500.0 - 40 * i, "api")
                 for i in range(5)]
        found, _ = repair_data.find_corrupt_records(drift)
        self.assertEqual(found, [])

    def test_unparsable_time_is_skipped(self):
        records = [rec("坏时间", 100.0), rec("2026-09-10 12:00:00", 100.0, "api")]
        found, _ = repair_data.find_corrupt_records(records)
        self.assertEqual(found, [])


class TestDeleteRecords(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hermes-repair-test-")
        self.store = DataManager(os.path.join(self.tmp, "power_data.json"))
        self.store.add_room("1-101")
        for i in range(5):
            self.store.add_record("1-101", 100.0 - i,
                                  time_str="2026-09-1%d 12:00:00" % i)
        self.store.add_room("1-102")
        self.store.add_record("1-102", 50.0, time_str="2026-09-10 12:00:00")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_delete_exact_records_only(self):
        target = [{"time": "2026-09-11 12:00:00", "balance": 99.0},
                  {"time": "2026-09-13 12:00:00", "balance": 97.0}]
        removed = self.store.delete_records("1-101", target)
        self.assertEqual(removed, 2)
        left = self.store.get_room_data("1-101")
        self.assertEqual(len(left), 3)
        self.assertNotIn("2026-09-11 12:00:00", [r["time"] for r in left])
        self.assertEqual(len(self.store.get_room_data("1-102")), 1)   # 别房间不受影响

    def test_delete_persists_to_db_and_json(self):
        self.store.delete_records("1-101",
                                  [{"time": "2026-09-11 12:00:00", "balance": 99.0}])
        again = DataManager(os.path.join(self.tmp, "power_data.json"))
        times = [r["time"] for r in again.get_room_data("1-101")]
        self.assertNotIn("2026-09-11 12:00:00", times)
        self.assertEqual(len(times), 4)

    def test_delete_unknown_records_is_noop(self):
        self.assertEqual(
            self.store.delete_records("1-101",
                                      [{"time": "2099-01-01 00:00:00", "balance": 1.0}]), 0)
        self.assertEqual(len(self.store.get_room_data("1-101")), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
