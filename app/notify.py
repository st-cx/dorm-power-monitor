"""Windows 桌面通知 + Webhook 推送（Server酱 / 自定义）+ 邮件预警"""

import logging
import re
import socket
import smtplib
import subprocess
from email.header import Header
from email.mime.text import MIMEText
from typing import Optional

import requests

logger = logging.getLogger(__name__)

APP_ID = "HermesPowerMonitor"


def _network_error(exc):
    if isinstance(exc, (requests.Timeout, socket.timeout, TimeoutError)):
        return "连接超时，请检查网络或稍后重试"
    if isinstance(exc, requests.exceptions.SSLError):
        return "安全连接校验失败，请检查证书和 SSL 设置"
    if isinstance(exc, (requests.ConnectionError, ConnectionError, socket.gaierror)):
        return "无法连接服务器，请检查网络、服务器地址和端口"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "SMTP 认证失败，请检查账号和授权码（不是邮箱登录密码）"
    if isinstance(exc, smtplib.SMTPSenderRefused):
        return "发件地址被服务器拒绝，请检查发件账号"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "全部收件地址被服务器拒绝，请检查收件邮箱"
    if isinstance(exc, smtplib.SMTPHeloError):
        return "SMTP 握手失败，请检查服务器与端口"
    if isinstance(exc, smtplib.SMTPException):
        return "SMTP 服务返回错误，请核对服务器、端口及加密方式"
    return f"{type(exc).__name__}，请检查配置或查看程序日志"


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
    """Webhook 推送，保留原有布尔返回接口。"""
    ok, _ = send_webhook_result(webhook_cfg, title, message)
    return ok


def send_webhook_result(webhook_cfg: dict, title: str, message: str) -> tuple:
    """返回 (是否成功, 用户可读原因)，供设置页展示测试反馈。"""
    if not webhook_cfg or not webhook_cfg.get("enabled"):
        return False, "未启用手机推送"
    wtype = (webhook_cfg.get("type") or "").lower()
    try:
        if wtype == "serverchan":
            key = (webhook_cfg.get("key") or "").strip()
            if not key:
                return False, "请填写 Server酱 SendKey"
            resp = requests.post(
                f"https://sctapi.ftqq.com/{key}.send",
                data={"title": title, "desp": message}, timeout=10)
            try:
                resp.raise_for_status()
            except requests.HTTPError:
                return False, f"Server酱返回 HTTP {resp.status_code}，请检查 SendKey 和服务状态"
            try:
                result = resp.json()
            except ValueError:
                return False, "Server酱返回了无法识别的响应"
            ok = result.get("code") == 0
            if not ok:
                logger.warning("Server酱推送失败，返回码: %s", result.get("code"))
                return False, "Server酱拒绝推送，请检查 SendKey、额度或账户状态"
            return True, "手机推送已发送"
        if wtype == "custom":
            url = (webhook_cfg.get("url") or "").strip()
            if not url:
                return False, "请填写自定义 Webhook 地址"
            resp = requests.post(url, json={"title": title, "message": message},
                                 timeout=10)
            if resp.status_code >= 400:
                return False, f"Webhook 返回 HTTP {resp.status_code}，请检查地址和接收服务"
            return True, "手机推送已发送"
        return False, "不支持的手机推送类型"
    except Exception as e:
        reason = _network_error(e)
        logger.warning("Webhook 推送异常: %s", type(e).__name__)
        return False, reason


def send_notification(title: str, message: str, webhook_cfg: Optional[dict] = None,
                      email_cfg: Optional[dict] = None) -> bool:
    """桌面通知 + Webhook 推送 + 邮件预警（按配置启用）"""
    ok = send_desktop_notification(title, message)
    if webhook_cfg and webhook_cfg.get("enabled"):
        try:
            ok = send_webhook(webhook_cfg, title, message) or ok
        except Exception as e:
            logger.warning("Webhook 推送失败: %s", e)
    if email_cfg and email_cfg.get("enabled"):
        try:
            ok = send_email(email_cfg, title, message) or ok
        except Exception as e:
            logger.warning("邮件推送失败: %s", e)
    return ok


# ── 邮件预警 ──
def _parse_recipients(raw: str) -> list:
    """收件人支持逗号/分号/空白分隔，兼容中英文标点"""
    return [a for a in (x.strip() for x in
                        re.split(r"[,;，；\s]+", raw or "")) if a]


def send_email(email_cfg: dict, subject: str, body: str) -> bool:
    """通过 SMTP 发送邮件，保留原有布尔返回接口。"""
    ok, _ = send_email_result(email_cfg, subject, body)
    return ok


def send_email_result(email_cfg: dict, subject: str, body: str) -> tuple:
    """返回 (是否成功, 用户可读原因)，不会返回授权码或邮件正文。

    email_cfg 结构（config.json 的 notify_email 节）：
        {"enabled": true, "smtp_host": "smtp.qq.com", "smtp_port": 465,
         "ssl": true, "username": "you@qq.com",
         "password": "SMTP授权码（不是邮箱登录密码）", "to_addrs": "a@qq.com,b@163.com"}
    QQ/163 等邮箱需在其网页设置里开启 SMTP 并生成授权码。
    """
    if not email_cfg or not email_cfg.get("enabled"):
        return False, "未启用邮件提醒"
    host = str(email_cfg.get("smtp_host") or "").strip()
    username = str(email_cfg.get("username") or "").strip()
    password = str(email_cfg.get("password") or "").strip()
    recipients = _parse_recipients(str(email_cfg.get("to_addrs") or ""))
    if not (host and username and password and recipients):
        logger.warning("邮件配置不完整（smtp_host/username/password/to_addrs），跳过发送")
        return False, "请完整填写 SMTP 服务器、账号、授权码和收件邮箱"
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
            refused = server.sendmail(username, recipients, message.as_string())
            if refused:
                logger.warning("部分邮件收件人被拒绝，共 %s 个", len(refused))
                return False, f"{len(refused)} 个收件地址被服务器拒绝，请检查收件邮箱"
        logger.info("预警邮件已发送至 %s", recipients)
        return True, "测试邮件已发送"
    except Exception as e:
        reason = _network_error(e)
        logger.warning("邮件发送失败: %s", type(e).__name__)
        return False, reason
