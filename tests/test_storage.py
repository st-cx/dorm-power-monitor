# -*- coding: utf-8 -*-
"""存储层的配置隔离、原子写入与数据版本测试。"""

import json
import os
import shutil
import sys
import tempfile
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app.storage import ConfigManager, DataManager  # noqa: E402


class TestConfigManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="power-storage-test-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_nested_defaults_are_isolated(self):
        defaults = {"nested": {"value": 1}, "items": [1, 2]}
        first = ConfigManager(os.path.join(self.tmp, "missing-1.json")).load(defaults)
        first["nested"]["value"] = 99
        first["items"].append(3)

        second = ConfigManager(os.path.join(self.tmp, "missing-2.json")).load(defaults)

        self.assertEqual(second, {"nested": {"value": 1}, "items": [1, 2]})
        self.assertEqual(defaults, {"nested": {"value": 1}, "items": [1, 2]})

    def test_save_replaces_json_without_leaving_temp_file(self):
        path = os.path.join(self.tmp, "config.json")
        manager = ConfigManager(path)

        self.assertTrue(manager.save({"中文": {"enabled": True}}))

        with open(path, "r", encoding="utf-8") as stream:
            self.assertEqual(json.load(stream), {"中文": {"enabled": True}})
        self.assertEqual([name for name in os.listdir(self.tmp) if name.endswith(".tmp")], [])


class TestDataRevision(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="power-revision-test-")
        self.store = DataManager(os.path.join(self.tmp, "power_data.json"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_revision_changes_only_when_content_changes(self):
        self.store.load()
        initial = self.store.revision
        self.store.load_if_stale()
        self.assertEqual(self.store.revision, initial)

        self.assertTrue(self.store.add_room("1-101")[0])
        after_room = self.store.revision
        self.assertGreater(after_room, initial)

        self.store.add_record("1-101", 100.0, time_str="2026-09-20 12:00:00")
        self.assertGreater(self.store.revision, after_room)

    def test_delete_room_removes_its_recharge_ledger(self):
        self.store.add_room("1-101")
        self.assertTrue(self.store.add_recharge(
            "1-101", 100.0, "2026-09-20 12:00:00", "测试")[0])

        self.assertTrue(self.store.delete_room("1-101")[0])

        reloaded = DataManager(os.path.join(self.tmp, "power_data.json"))
        reloaded.load()
        self.assertNotIn("1-101", reloaded.list_rooms())
        self.assertEqual(reloaded.list_recharges("1-101"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
