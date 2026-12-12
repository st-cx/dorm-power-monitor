import unittest

from app.settings_schema import (
    SettingsValidationError, build_config, build_notification_test_config,
    calendar_text, form_values, interval_hours,
)


def valid_values(**overrides):
    values = form_values({
        "api_url": "https://energy.example.edu/query",
        "custom_future_key": {"preserved": True},
        "room_members": {"1-101": 4, "2-202": 6},
        "notify_email": {
            "smtp_host": "smtp.example.com", "smtp_port": 465,
            "username": "sender@example.com", "password": "private-token",
            "to_addrs": "recipient@example.com",
        },
        "school_calendar": [["2026-01-24", "2026-02-26", "寒假"]],
    }, ["1-101", "2-202"], "1-101")
    values.update(overrides)
    return values


class SettingsSchemaTests(unittest.TestCase):
    def test_round_trip_preserves_unshown_keys_and_members(self):
        original = {"custom_future_key": {"preserved": True}, "default_room": "1-101"}
        config = build_config(original, valid_values())
        self.assertEqual(config["custom_future_key"], {"preserved": True})
        self.assertEqual(config["room_members"], {"1-101": 4, "2-202": 6})
        self.assertEqual(config["school_calendar"], [["2026-01-24", "2026-02-26", "寒假"]])
        self.assertEqual(config["notify_email"]["smtp_port"], 465)
        self.assertEqual(config["default_room"], "1-101")
        self.assertNotIn("api_url", original)

    def test_numeric_validation_is_explicit(self):
        cases = [
            ({"price_per_kwh": "abc"}, "电费单价请输入数字"),
            ({"price_per_kwh": "0"}, "电费单价必须大于0"),
            ({"monthly_budget": "-1"}, "月度预算必须大于0"),
            ({"low_threshold": "nan"}, "低电量阈值必须是有限数值"),
            ({"budget_threshold": "0"}, "预算提醒比例必须不小于1"),
            ({"smtp_port": "465.5"}, "SMTP 端口必须是整数"),
            ({"members": {"1-101": "0"}}, "人数应在 1–100 之间"),
            ({"members": {"1-101": "abc"}}, "人数必须是整数"),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(SettingsValidationError, expected):
                    build_config({}, valid_values(**overrides))

    def test_calendar_rejects_bad_dates_order_and_overlap(self):
        cases = ["2026-01-24,2026-02-26",
                 "2026-02-30,2026-03-02,寒假",
                 "2026-03-01,2026-02-01,寒假",
                 "2026-01-01,2026-02-01,寒假\n2026-02-01,2026-03-01,重叠"]
        for text in cases:
            with self.subTest(text=text):
                with self.assertRaises(SettingsValidationError):
                    build_config({}, valid_values(calendar=text))
        parsed = build_config({}, valid_values(
            calendar="# 假期\n2026-01-24，2026-02-26，寒假"))["school_calendar"]
        self.assertEqual(calendar_text(parsed), "2026-01-24,2026-02-26,寒假")

    def test_auto_query_requires_tray(self):
        values = valid_values(interval="2小时", minimize_to_tray=False)
        with self.assertRaisesRegex(SettingsValidationError, "最小化到托盘"):
            build_config({}, values)
        values["minimize_to_tray"] = True
        self.assertEqual(build_config({}, values)["auto_query_interval_hours"], 2.0)
        self.assertEqual(interval_hours("关闭"), 0.0)
        with self.assertRaises(SettingsValidationError):
            interval_hours("每小时")

    def test_webhook_enabled_requires_appropriate_secret(self):
        with self.assertRaisesRegex(SettingsValidationError, "SendKey"):
            build_config({}, valid_values(webhook_enabled=True, webhook_secret=""))
        with self.assertRaisesRegex(SettingsValidationError, "http"):
            build_config({}, valid_values(
                webhook_enabled=True, webhook_type="自定义URL", webhook_secret="not-a-url"))
        config = build_config({}, valid_values(
            webhook_enabled=True, webhook_type="自定义URL",
            webhook_secret="https://hooks.example.com/energy"))
        self.assertEqual(config["notify_webhook"]["url"], "https://hooks.example.com/energy")

    def test_email_validation_only_required_when_enabled(self):
        config = build_config({}, valid_values(email_enabled=False, smtp_password=""))
        self.assertFalse(config["notify_email"]["enabled"])
        with self.assertRaisesRegex(SettingsValidationError, "SMTP 授权码"):
            build_config({}, valid_values(email_enabled=True, smtp_password=""))
        with self.assertRaisesRegex(SettingsValidationError, "收件邮箱格式"):
            build_config({}, valid_values(email_enabled=True, smtp_to="bad-address"))

    def test_message_placeholders_are_checked(self):
        with self.assertRaisesRegex(SettingsValidationError, "占位符无效"):
            build_config({}, valid_values(budget_message="已使用 {percent}%"))
        with self.assertRaisesRegex(SettingsValidationError, "低电量提示语"):
            build_config({}, valid_values(low_message=""))

    def test_notification_tests_force_only_selected_channel(self):
        email = build_notification_test_config(valid_values(email_enabled=False), "email")
        self.assertTrue(email["enabled"])
        self.assertEqual(email["smtp_port"], 465)
        webhook = build_notification_test_config(valid_values(
            webhook_enabled=False, webhook_secret="secret"), "webhook")
        self.assertEqual(webhook, {"type": "serverchan", "key": "secret", "enabled": True})
        with self.assertRaises(SettingsValidationError):
            build_notification_test_config(valid_values(), "desktop")


if __name__ == "__main__":
    unittest.main()
