import os
import subprocess
import sys
import tempfile
import unittest


PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class ViewSmokeTests(unittest.TestCase):
    def test_empty_app_and_views_build_without_real_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, DORM_POWER_DATA_DIR=tmp)
            code = r'''
import customtkinter as ctk
from unittest.mock import patch
from app.main import CyberApp
with patch("app.tray.TrayManager.start"):
    app = CyberApp()
    app.withdraw()
    app.update_idletasks()
    assert hasattr(app, "insights_view")
    assert hasattr(app, "history_view")
    assert app.core.analyze() is None
    app.insights_view.refresh()
    app.history_view.refresh()
    settings = app.open_config()
    settings.update()
    assert settings.save_button.winfo_ismapped()
    settings._close()
    app.quit_app()
print("VIEWS-OK", flush=True)
import os
os._exit(0)
'''
            completed = subprocess.run([sys.executable, "-c", code], cwd=PROJECT,
                                       env=env, capture_output=True, text=True,
                                       timeout=30)
            self.assertEqual(completed.returncode, 0,
                             completed.stdout + completed.stderr)
            self.assertIn("VIEWS-OK", completed.stdout)


if __name__ == "__main__":
    unittest.main()
