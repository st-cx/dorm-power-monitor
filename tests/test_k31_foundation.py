import os
import sys
import tempfile
import unittest


PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)


class TestApplicationPaths(unittest.TestCase):
    def test_data_files_are_anchored_to_project_directory(self):
        from app import constants

        root = os.path.abspath(PROJECT)
        for filename in (constants.CONFIG_FILE, constants.DATA_FILE,
                         constants.BACKUP_DIR, constants.QUERY_HISTORY_FILE):
            self.assertTrue(os.path.isabs(filename))
            self.assertEqual(os.path.commonpath((root, filename)), root)


class TestAtomicWrites(unittest.TestCase):
    def test_write_creates_missing_parent_and_rollback_preserves_original(self):
        from app.storage import write_json_atomic

        with tempfile.TemporaryDirectory(dir=PROJECT) as tmp:
            path = os.path.join(tmp, "nested", "data.json")
            write_json_atomic(path, {"ok": True})
            with self.assertRaises(OSError):
                write_json_atomic(path, {"bad": True},
                                  _replace=lambda source, target: (_ for _ in ()).throw(
                                      OSError("simulated failure")))
            import json
            with open(path, encoding="utf-8") as stream:
                self.assertEqual(json.load(stream), {"ok": True})
            self.assertFalse(any(name.endswith(".tmp") for name in
                                 os.listdir(os.path.dirname(path))))


if __name__ == "__main__":
    unittest.main()
