"""Windows 桌面通知 + Webhook 推送（Server酱 / 自定义）+ 邮件预警"""

import logging
import re
import smtplib
import subprocess
from email.header import Header
from email.mime.text import MIMEText
from typing import Optional

import requests

logger = logging.getLogger(__name__)

APP_ID = "HermesPowerMonitor"


def _ps_escape(text: str) -> str:
    """PowerShell 单引号字符串转义"""
    return text.replace("'", "''")


def send_desktop_notification(title: str, message: str) -> bool:
    """发送 Windows 桌面通知（win10toast 优先，PowerShell 兜底）"""
    try:
        from win10toast import ToastNotifier
        ToastNotifier().show_toast(title, message, duration=5, threaded=True)
        return True
    except ImportError:
        pass

    # 将标题/正文转义后传入，防止内容被解析为脚本
    ps_script = (
        "$null = [Windows.UI.Notifications.ToastNotificationManager, "
        "Windows.UI.Notifications, ContentType = WindowsRuntime]\n"
        "$template = [Windows.UI.Notifications.ToastNotificationManager]"
        "::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)\n"
        "$textNodes = $template.GetElementsByTagName('text')\n"
        f"$null = $textNodes.Item(0).AppendChild($template.CreateTextNode('{_ps_escape(title)}'))\n"
        f"$null = $textNodes.Item(1).AppendChild($template.CreateTextNode('{_ps_escape(message)}'))\n"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($template)\n"
        f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show($toast)\n"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                       capture_output=True, timeout=10)
        return True
    except Exception as e:
        logger.warning("桌面通知发送失败: %s", e)
        return False


def send_webhook(webhook_cfg: dict, title: str, message: str) -> bool:
    """Webhook 推送。webhook_cfg:
    {"type": "serverchan", "key": "SCT...", "enabled": true}
    {"type": "custom", "url": "https://...", "enabled": true}
    """
    if not webhook_cfg or not webhook_cfg.get("enabled"):
        return False
    wtype = (webhook_cfg.get("type") or "").lower()
    try:
        if wtype == "serverchan":
            key = (webhook_cfg.get("key") or "").strip()
            if not key:
                return False
            resp = requests.post(
                f"https://sctapi.ftqq.com/{key}.send",
                data={"title": title, "desp": message}, timeout=10)
            result = resp.json()
            ok = result.get("code") == 0
            if not ok:
                logger.warning("Server酱推送失败: %s", result.get("message"))
            return ok
        if wtype == "custom":
            url = (webhook_cfg.get("url") or "").strip()
            if not url:
                return False
            resp = requests.post(url, json={"title": title, "message": message},
                                 timeout=10)
            return resp.status_code < 400
    except Exception as e:
        logger.warning("Webhook 推送异常: %s", e)
    return False


def send_notification(title: str, message: str, webhook_cfg: Optional[dict] = None,
                      email_cfg: Optional[dict] = None) -> bool:
    """桌面通知 + Webhook 推送 + 邮件预警（按配置启用）"""
    ok = send_desktop_notification(title, message)
    if webhook_cfg and webhook_cfg.get("enabled"):
        try:
            send_webhook(webhook_cfg, title, message)
        except Exception as e:
            logger.warning("Webhook 推送失败: %s", e)
    if email_cfg and email_cfg.get("enabled"):
        try:
            send_email(email_cfg, title, message)
        except Exception as e:
            logger.warning("邮件推送失败: %s", e)
    return ok


# ── 邮件预警 ──
def _parse_recipients(raw: str) -> list:
    """收件人支持逗号/分号/空白分隔，兼容中英文标点"""
    return [a for a in (x.strip() for x in
                        re.split(r"[,;，；\s]+", raw or "")) if a]


def send_email(email_cfg: dict, subject: str, body: str) -> bool:
    """通过 SMTP 发送预警邮件。

    email_cfg 结构（config.json 的 notify_email 节）：
        {"enabled": true, "smtp_host": "smtp.qq.com", "smtp_port": 465,
         "ssl": true, "username": "you@qq.com",
         "password": "SMTP授权码（不是邮箱登录密码）", "to_addrs": "a@qq.com,b@163.com"}
    QQ/163 等邮箱需在其网页设置里开启 SMTP 并生成授权码。
    """
    if not email_cfg or not email_cfg.get("enabled"):
        return False
    host = str(email_cfg.get("smtp_host") or "").strip()
    username = str(email_cfg.get("username") or "").strip()
    password = str(email_cfg.get("password") or "").strip()
    recipients = _parse_recipients(str(email_cfg.get("to_addrs") or ""))
    if not (host and username and password and recipients):
        logger.warning("邮件配置不完整（smtp_host/username/password/to_addrs），跳过发送")
        return False
    try:
        port = int(email_cfg.get("smtp_port") or 465)
    except (TypeError, ValueError):
        port = 465
    use_ssl = bool(email_cfg.get("ssl", True))

    message = MIMEText(body, "plain", "utf-8")
    message["Subject"] = Header(subject, "utf-8")
    message["From"] = username
    message["To"] = ", ".join(recipients)
    try:
        if use_ssl:
            server = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if not use_ssl and port != 25 and email_cfg.get("tls", True):
                server.starttls()
            server.login(username, password)
            server.sendmail(username, recipients, message.as_string())
        logger.info("预警邮件已发送至 %s", recipients)
        return True
    except Exception as e:
        logger.warning("邮件发送失败: %s", e)
        return False
