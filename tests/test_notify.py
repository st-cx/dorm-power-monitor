# -*- coding: utf-8 -*-
"""邮件预警测试：SMTP 配置校验、收件人解析、发送链路（全程 mock，不真发邮件）

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app import notify                                        # noqa: E402
from app import service                                       # noqa: E402
from app.notify import _parse_recipients, send_email          # noqa: E402

EMAIL_OK = {
    "enabled": True, "smtp_host": "smtp.qq.com", "smtp_port": 465,
    "ssl": True, "username": "demo@qq.com", "password": "authcode",
    "to_addrs": "demo@qq.com, roommate@163.com",
}


class FakeSMTP:
    """记录调用参数的假 SMTP（SSL 与非 SSL 共用）"""

    last = None

    def __init__(self, host, port, timeout=None, **_):
        self.host, self.port = host, port
        self.logged_in = None
        self.sent = None
        self.starttls_called = False
        FakeSMTP.last = self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self):
        self.starttls_called = True

    def login(self, user, password):
        self.logged_in = (user, password)

    def sendmail(self, from_addr, to_addrs, body):
        self.sent = (from_addr, to_addrs, body)


class TestParseRecipients(unittest.TestCase):
    def test_mixed_separators(self):
        self.assertEqual(
            _parse_recipients("a@qq.com，b@163.com;c@126.com  d@qq.com"),
            ["a@qq.com", "b@163.com", "c@126.com", "d@qq.com"])

    def test_empty(self):
        self.assertEqual(_parse_recipients(None), [])
        self.assertEqual(_parse_recipients("  ,;， "), [])


class TestSendEmail(unittest.TestCase):
    def test_disabled_or_incomplete_is_noop(self):
        with mock.patch.object(notify.smtplib, "SMTP_SSL") as smtp:
            self.assertFalse(send_email({}, "t", "b"))
            self.assertFalse(send_email({**EMAIL_OK, "enabled": False}, "t", "b"))
            for key in ("smtp_host", "username", "password", "to_addrs"):
                broken = {**EMAIL_OK, key: ""}
                self.assertFalse(send_email(broken, "t", "b"), key)
            smtp.assert_not_called()

    def test_ssl_send(self):
        with mock.patch.object(notify.smtplib, "SMTP_SSL", FakeSMTP):
            self.assertTrue(send_email(EMAIL_OK, "低电量", "余额 3 度"))
        smtp = FakeSMTP.last
        self.assertEqual((smtp.host, smtp.port), ("smtp.qq.com", 465))
        self.assertEqual(smtp.logged_in, ("demo@qq.com", "authcode"))
        from_addr, to_addrs, body = smtp.sent
        self.assertEqual(from_addr, "demo@qq.com")
        self.assertEqual(to_addrs, ["demo@qq.com", "roommate@163.com"])
        import base64
        payload = base64.b64decode(body.split("\n\n", 1)[1]).decode("utf-8")
        self.assertIn("余额 3 度", payload)              # 正文按 UTF-8 base64 编码
        self.assertIn("Subject: =?utf-8?", body)        # 主题正确编码，避免乱码
        self.assertFalse(smtp.starttls_called)          # SSL 模式不再 starttls

    def test_starttls_mode(self):
        cfg = {**EMAIL_OK, "ssl": False, "smtp_port": 587}
        with mock.patch.object(notify.smtplib, "SMTP", FakeSMTP):
            self.assertTrue(send_email(cfg, "t", "b"))
        self.assertTrue(FakeSMTP.last.starttls_called)

    def test_bad_port_falls_back(self):
        cfg = {**EMAIL_OK, "smtp_port": "abc"}
        with mock.patch.object(notify.smtplib, "SMTP_SSL", FakeSMTP):
            self.assertTrue(send_email(cfg, "t", "b"))
        self.assertEqual(FakeSMTP.last.port, 465)

    def test_smtp_error_is_contained(self):
        class Boom(FakeSMTP):
            def login(self, user, password):
                raise RuntimeError("认证失败")
        with mock.patch.object(notify.smtplib, "SMTP_SSL", Boom):
            self.assertFalse(send_email(EMAIL_OK, "t", "b"))


class TestWiring(unittest.TestCase):
    def test_send_notification_passes_email_cfg(self):
        with mock.patch.object(notify, "send_desktop_notification",
                               return_value=True) as desk, \
             mock.patch.object(notify, "send_email", return_value=True) as mail:
            notify.send_notification("t", "m", {"enabled": False},
                                     {"enabled": True, **EMAIL_OK})
        desk.assert_called_once()
        mail.assert_called_once()
        self.assertEqual(mail.call_args[0][0]["smtp_host"], "smtp.qq.com")

    def test_notify_if_low_wires_email(self):
        throttle = service.NotifyThrottle(os.path.join(os.devnull, "x.json")
                                          if False else "state-test.json")
        self.addCleanup(lambda: os.path.exists("state-test.json")
                        and os.remove("state-test.json"))
        result = service.FetchResult("1-101", True, balance=3.0)
        cfg = {"notify_enabled": True,
               "alert_rules": {"low_power": {"threshold": 20}},
               "notify_webhook": {"enabled": False},
               "notify_email": {"enabled": True, **EMAIL_OK}}
        with mock.patch.object(service, "send_notification", return_value=True) as sent:
            self.assertTrue(service.notify_if_low(result, cfg, throttle))
        self.assertEqual(sent.call_args[0][2], cfg["notify_webhook"])
        self.assertEqual(sent.call_args[0][3]["smtp_host"], "smtp.qq.com")


if __name__ == "__main__":
    unittest.main(verbosity=2)
