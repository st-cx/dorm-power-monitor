"""使用虚拟核心与注入服务测试设置界面；不读配置、不访问网络。"""

import os
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import customtkinter as ctk


class SettingsWindowTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" or os.environ.get("DISPLAY"), "需要桌面 Tk 环境")
    def test_window_interactions_in_isolated_process(self):
        env = dict(os.environ, K31_SETTINGS_UI_PROBE="1")
        completed = subprocess.run(
            [sys.executable, __file__], env=env, capture_output=True,
            text=True, timeout=30, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("SETTINGS-UI-PROBE-OK", completed.stdout)


def run_ui_probe():
    from app.ui.settings_window import SettingsWindow

    class FakeCore:
        current_room = "1-101"
        theme_mode = "dark"
        config = {
            "api_url": "https://energy.example.edu/query",
            "default_room": "1-101", "custom_future_key": "keep",
            "room_members": {"1-101": 4},
            "notify_email": {
                "smtp_host": "smtp.example.com", "smtp_port": 465,
                "username": "sender@example.com", "password": "test-only",
                "to_addrs": "recipient@example.com",
            },
        }
        restore_calls = 0
        reload_calls = 0

        def list_rooms(self):
            return ["1-101"]

        def backup_status(self):
            return {"count": 1, "latest_time": "2026-01-02 03:04:05", "latest_ago": "刚刚"}

        def restore_backup(self):
            self.restore_calls += 1
            return True, "不应在取消时执行"

        def reload_config(self):
            self.reload_calls += 1
            raise AssertionError("主窗口负责重载，设置组件不应重复调用")

    def check(condition, message):
        if not condition:
            raise AssertionError(message)

    def make_window(core, **kwargs):
        window = SettingsWindow(root, core, **kwargs)
        window.attributes("-alpha", 0.0)
        window.geometry("650x570")
        window.update()
        return window

    def pump_until_idle(window, key):
        deadline = time.monotonic() + 3
        while window._busy and time.monotonic() < deadline:
            window.update()
            time.sleep(0.01)
        window.update()
        check(key not in window._busy, f"异步任务未结束: {key}")

    root = ctk.CTk()
    root.withdraw()
    core = FakeCore()
    win = make_window(core)
    check(set(win.forms) == {"基础", "提醒", "通知", "数据"}, "标签页不完整")
    check(win.save_button.winfo_ismapped(), "保存按钮未显示")
    bottom = win.save_button.winfo_rooty() + win.save_button.winfo_height()
    check(bottom <= win.winfo_rooty() + win.winfo_height(), "保存按钮超出小窗口")
    for key in ("webhook_secret", "smtp_password"):
        check(win.entries[key].cget("show") == "•", f"敏感字段未掩码: {key}")
    with patch("app.ui.settings_window.messagebox.askyesno", return_value=False):
        win._restore()
    check(core.restore_calls == 0, "取消恢复仍调用了核心")
    win._close()

    emails = []
    result = SimpleNamespace(success=True, balance=42.5,
                             query_status="confirmed_no_change", write_action="skip_duplicate")
    win = make_window(core, email_sender=lambda cfg, subject, body: emails.append(cfg) or True,
                      query_runner=lambda url, room: result)
    with patch("app.ui.settings_window.messagebox.showinfo"):
        win._test_email()
        pump_until_idle(win, "email_test")
    check(len(emails) == 1 and emails[0]["enabled"], "邮件测试未使用注入配置")
    check(win._action_buttons["email_test"].cget("state") == "normal", "测试按钮未恢复")
    win.vars["webhook_secret"].set("test-key")
    win.webhook_sender = lambda cfg, title, body: (False, "服务拒绝了本次测试")
    with patch("app.ui.settings_window.messagebox.showerror") as error:
        win._test_webhook()
        pump_until_idle(win, "webhook_test")
        check("服务拒绝了本次测试" in error.call_args.args[1], "界面未展示具体失败原因")
    win._test_connection()
    pump_until_idle(win, "query_test")
    check("42.50" in win.diagnostics_label.cget("text"), "诊断余额未显示")
    check("confirmed_no_change" in win.diagnostics_label.cget("text"), "诊断状态未显示")
    win._close()

    saved = []
    win = make_window(core, on_save=lambda config: saved.append(config) or True)
    with patch("app.ui.settings_window.messagebox.showinfo"):
        win._save()
    check(len(saved) == 1 and saved[0]["custom_future_key"] == "keep", "保存未保留扩展键")
    check(saved[0]["default_room"] == "1-101", "保存未同步当前房间")
    check(core.reload_calls == 0 and win._closed, "设置组件重复重载或未关闭")
    print("SETTINGS-UI-PROBE-OK", flush=True)
    # 子进程正常退出，避免 customtkinter 多次创建/销毁窗口的清理问题。
    os._exit(0)


if __name__ == "__main__":
    if os.environ.get("K31_SETTINGS_UI_PROBE") == "1":
        run_ui_probe()
    else:
        unittest.main()
