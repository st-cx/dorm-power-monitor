"""设置表单的配置转换与校验，不依赖界面、数据库或网络。"""

import copy
import datetime
import math
import re
from urllib.parse import urlparse


THEME_OPTIONS = {"深色": "dark", "浅色": "light", "跟随系统": "system"}
THEME_LABELS = {value: label for label, value in THEME_OPTIONS.items()}
WEBHOOK_OPTIONS = {"Server酱": "serverchan", "自定义URL": "custom"}
WEBHOOK_LABELS = {value: label for label, value in WEBHOOK_OPTIONS.items()}
INTERVAL_OPTIONS = ("关闭", "1小时", "2小时", "4小时", "6小时", "12小时")


class SettingsValidationError(ValueError):
    """表单输入不合法，message 可直接展示给用户。"""


def interval_label(value) -> str:
    try:
        hours = float(value or 0)
    except (TypeError, ValueError):
        hours = 0
    return "关闭" if hours <= 0 else f"{hours:g}小时"


def interval_hours(label) -> float:
    text = str(label or "").strip()
    if text in ("", "关闭", "0", "0小时"):
        return 0.0
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*小时", text)
    if not match:
        raise SettingsValidationError("自动查询间隔无效，请从下拉列表中选择")
    return float(match.group(1))


def _text(values, key, default=""):
    return str(values.get(key, default) or "").strip()


def _number(values, key, label, *, minimum=0, maximum=None, allow_zero=True):
    raw = _text(values, key)
    if not raw:
        raise SettingsValidationError(f"请填写{label}")
    try:
        number = float(raw)
    except (TypeError, ValueError):
        raise SettingsValidationError(f"{label}请输入数字") from None
    if not math.isfinite(number):
        raise SettingsValidationError(f"{label}必须是有限数值")
    lower_ok = number >= minimum if allow_zero else number > minimum
    if not lower_ok:
        operator = "不小于" if allow_zero else "大于"
        raise SettingsValidationError(f"{label}必须{operator}{minimum:g}")
    if maximum is not None and number > maximum:
        raise SettingsValidationError(f"{label}不能大于{maximum:g}")
    return number


def _integer(values, key, label, *, minimum=1, maximum=65535):
    number = _number(values, key, label, minimum=minimum, maximum=maximum)
    if not number.is_integer():
        raise SettingsValidationError(f"{label}必须是整数")
    return int(number)


def parse_calendar(text):
    """解析“开始,结束,名称”校历，拒绝被静默丢弃的错误行。"""
    calendar = []
    periods = []
    for line_number, raw in enumerate(str(text or "").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = [part.strip() for part in re.split(r"[,，]", line)]
        if len(parts) < 3 or not all(parts[:3]):
            raise SettingsValidationError(
                f"校历第 {line_number} 行格式错误，应为：开始日期,结束日期,名称")
        try:
            start = datetime.date.fromisoformat(parts[0])
            end = datetime.date.fromisoformat(parts[1])
        except ValueError:
            raise SettingsValidationError(
                f"校历第 {line_number} 行日期无效，请使用 YYYY-MM-DD") from None
        if start > end:
            raise SettingsValidationError(f"校历第 {line_number} 行开始日期晚于结束日期")
        name = ",".join(parts[2:]).strip()
        calendar.append([start.isoformat(), end.isoformat(), name])
        periods.append((start, end, line_number))
    for index, (start, end, line_number) in enumerate(periods):
        for other_start, other_end, other_line in periods[index + 1:]:
            if start <= other_end and other_start <= end:
                raise SettingsValidationError(
                    f"校历第 {line_number} 行与第 {other_line} 行日期重叠")
    return calendar


def calendar_text(calendar):
    lines = []
    for item in calendar or []:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            lines.append(f"{item[0]},{item[1]},{item[2]}")
    return "\n".join(lines)


def _url(value, label, *, required=False):
    text = str(value or "").strip()
    if not text:
        if required:
            raise SettingsValidationError(f"请填写{label}")
        return ""
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SettingsValidationError(f"{label}需以 http:// 或 https:// 开头")
    return text


def _recipients(value):
    recipients = [item for item in re.split(r"[,;，；\s]+", str(value or "").strip()) if item]
    if not recipients:
        raise SettingsValidationError("开启邮件提醒前，请填写至少一个收件邮箱")
    for address in recipients:
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
            raise SettingsValidationError(f"收件邮箱格式不正确：{address}")
    return ",".join(recipients)


def build_config(original, values):
    """将扁平表单值合并回完整配置，未展示的键原样保留。"""
    if not isinstance(original, dict):
        raise SettingsValidationError("原配置格式不正确，无法保存")
    cfg = copy.deepcopy(original)
    api_url = _text(values, "api_url")
    if api_url:
        _url(api_url, "电费接口地址")
    price = _number(values, "price_per_kwh", "电费单价", minimum=0, allow_zero=False)
    budget = _number(values, "monthly_budget", "月度预算", minimum=0, allow_zero=False)
    low = _number(values, "low_threshold", "低电量阈值", minimum=0)
    high = _number(values, "high_threshold", "高消耗阈值", minimum=0, allow_zero=False)
    budget_pct = _number(values, "budget_threshold", "预算提醒比例", minimum=1, maximum=1000)
    prediction_days = _number(values, "prediction_days", "预测提醒天数", minimum=0)
    auto_backup_days = _number(values, "auto_backup_days", "备份保留天数", minimum=1, maximum=3650)
    port = _integer(values, "smtp_port", "SMTP 端口")
    hours = interval_hours(values.get("interval"))
    if hours not in (0, 1, 2, 4, 6, 12):
        raise SettingsValidationError("自动查询间隔仅支持关闭、1、2、4、6、12小时")
    if hours and not values.get("minimize_to_tray"):
        raise SettingsValidationError("使用软件内自动查询时，请同时开启“关闭窗口最小化到托盘”")
    theme = THEME_OPTIONS.get(values.get("theme"))
    if not theme:
        raise SettingsValidationError("请选择有效的外观主题")
    webhook_type = WEBHOOK_OPTIONS.get(values.get("webhook_type"))
    if not webhook_type:
        raise SettingsValidationError("请选择有效的手机推送类型")
    webhook_secret = _text(values, "webhook_secret")
    webhook = {"type": webhook_type, "enabled": bool(values.get("webhook_enabled"))}
    if webhook_type == "serverchan":
        if webhook["enabled"] and not webhook_secret:
            raise SettingsValidationError("开启 Server酱 前，请填写 SendKey")
        webhook["key"] = webhook_secret
    else:
        if webhook["enabled"]:
            _url(webhook_secret, "自定义 Webhook 地址", required=True)
        elif webhook_secret:
            _url(webhook_secret, "自定义 Webhook 地址")
        webhook["url"] = webhook_secret

    email_enabled = bool(values.get("email_enabled"))
    host = _text(values, "smtp_host")
    username = _text(values, "smtp_username")
    password = _text(values, "smtp_password")
    recipients = _text(values, "smtp_to")
    if email_enabled:
        missing = []
        if not host:
            missing.append("SMTP 服务器")
        if not username:
            missing.append("发件邮箱账号")
        if not password:
            missing.append("SMTP 授权码")
        if missing:
            raise SettingsValidationError("开启邮件提醒前，请填写：" + "、".join(missing))
        recipients = _recipients(recipients)
    if host and (any(char.isspace() for char in host) or "/" in host):
        raise SettingsValidationError("SMTP 服务器只需填写主机名，例如 smtp.qq.com")

    member_values = values.get("members", {})
    members = copy.deepcopy(cfg.get("room_members", {}) or {})
    for room, raw in member_values.items():
        try:
            count = int(str(raw).strip())
        except (TypeError, ValueError):
            raise SettingsValidationError(f"房间 {room} 的人数必须是整数") from None
        if not 1 <= count <= 100:
            raise SettingsValidationError(f"房间 {room} 的人数应在 1–100 之间")
        members[room] = count

    cfg.update({
        "api_url": api_url,
        "price_per_kwh": price,
        "monthly_budget": budget,
        "notify_enabled": bool(values.get("desktop_enabled")),
        "school_calendar": parse_calendar(values.get("calendar", "")),
        "room_members": members,
        "theme_mode": theme,
        "auto_query_interval_hours": hours,
        "minimize_to_tray": bool(values.get("minimize_to_tray")),
        "auto_backup_days": auto_backup_days,
        "notify_webhook": webhook,
        "notify_email": {
            "enabled": email_enabled,
            "smtp_host": host,
            "smtp_port": port,
            "ssl": bool(values.get("smtp_ssl")),
            "username": username,
            "password": password,
            "to_addrs": recipients,
        },
    })
    rules = copy.deepcopy(cfg.get("alert_rules", {}) or {})
    rules.update({
        "low_power": {"threshold": low, "message": _text(values, "low_message")},
        "high_consumption": {"threshold": high, "message": _text(values, "high_message")},
        "over_budget": {"threshold_pct": budget_pct,
                        "message": _text(values, "budget_message")},
        "prediction": {
            "enabled": bool(values.get("prediction_enabled")),
            "threshold_days": prediction_days,
            "message": _text(values, "prediction_message") or
                       "🔮 按当前用电速度，预计 {days} 天内用完电量",
        },
    })
    for key, label in (("low_power", "低电量"), ("high_consumption", "高消耗"),
                       ("over_budget", "超预算")):
        if not rules[key]["message"]:
            raise SettingsValidationError(f"请填写{label}提示语")
    try:
        rules["over_budget"]["message"].format(pct=80)
        rules["prediction"]["message"].format(days=3)
    except (KeyError, ValueError):
        raise SettingsValidationError("提示语中的占位符无效：预算用 {pct}，预测用 {days}") from None
    cfg["alert_rules"] = rules
    return cfg


def build_notification_test_config(values, channel):
    """只校验待测试的渠道，并强制启用该渠道用于单次测试。"""
    if channel == "webhook":
        webhook_type = WEBHOOK_OPTIONS.get(values.get("webhook_type"))
        secret = _text(values, "webhook_secret")
        if webhook_type == "serverchan":
            if not secret:
                raise SettingsValidationError("请先填写 Server酱 SendKey")
            return {"type": webhook_type, "key": secret, "enabled": True}
        if webhook_type == "custom":
            return {"type": webhook_type, "enabled": True,
                    "url": _url(secret, "自定义 Webhook 地址", required=True)}
        raise SettingsValidationError("请选择有效的手机推送类型")
    if channel != "email":
        raise SettingsValidationError("不支持的通知测试类型")
    host = _text(values, "smtp_host")
    username = _text(values, "smtp_username")
    password = _text(values, "smtp_password")
    if not all((host, username, password)):
        raise SettingsValidationError("请先完整填写 SMTP 服务器、发件账号和授权码")
    if any(char.isspace() for char in host) or "/" in host:
        raise SettingsValidationError("SMTP 服务器只需填写主机名，例如 smtp.qq.com")
    return {
        "enabled": True,
        "smtp_host": host,
        "smtp_port": _integer(values, "smtp_port", "SMTP 端口"),
        "ssl": bool(values.get("smtp_ssl")),
        "username": username,
        "password": password,
        "to_addrs": _recipients(values.get("smtp_to")),
    }


def form_values(config, rooms, current_room):
    """从配置生成安全默认值；不会回填或输出任何敏感信息。"""
    cfg = config if isinstance(config, dict) else {}
    rules = cfg.get("alert_rules", {}) or {}
    low = rules.get("low_power", {}) or {}
    high = rules.get("high_consumption", {}) or {}
    over = rules.get("over_budget", {}) or {}
    prediction = rules.get("prediction", {}) or {}
    webhook = cfg.get("notify_webhook", {}) or {}
    email = cfg.get("notify_email", {}) or {}
    members = cfg.get("room_members", {}) or {}
    webhook_type = webhook.get("type", "serverchan")
    return {
        "api_url": str(cfg.get("api_url", "") or ""),
        "price_per_kwh": str(cfg.get("price_per_kwh", 0.58)),
        "monthly_budget": str(cfg.get("monthly_budget", 150)),
        "low_threshold": str(low.get("threshold", 20)),
        "low_message": str(low.get("message", "⚠️ 电量不足，请及时充值")),
        "high_threshold": str(high.get("threshold", 15)),
        "high_message": str(high.get("message", "📈 今日用电量异常偏高")),
        "budget_threshold": str(over.get("threshold_pct", 80)),
        "budget_message": str(over.get("message", "💰 本月电费已使用 {pct}%，注意控制")),
        "prediction_enabled": bool(prediction.get("enabled", True)),
        "prediction_days": str(prediction.get("threshold_days", 3)),
        "prediction_message": str(prediction.get(
            "message", "🔮 按当前用电速度，预计 {days} 天内用完电量")),
        "desktop_enabled": bool(cfg.get("notify_enabled", True)),
        "members": {room: str(members.get(room, 4)) for room in rooms or [current_room]},
        "theme": THEME_LABELS.get(cfg.get("theme_mode"), "深色"),
        "interval": interval_label(cfg.get("auto_query_interval_hours", 0)),
        "minimize_to_tray": bool(cfg.get("minimize_to_tray", False)),
        "webhook_enabled": bool(webhook.get("enabled", False)),
        "webhook_type": WEBHOOK_LABELS.get(webhook_type, "Server酱"),
        "webhook_secret": str(webhook.get("key" if webhook_type == "serverchan" else "url", "") or ""),
        "email_enabled": bool(email.get("enabled", False)),
        "smtp_host": str(email.get("smtp_host", "smtp.qq.com") or ""),
        "smtp_port": str(email.get("smtp_port", 465)),
        "smtp_ssl": bool(email.get("ssl", True)),
        "smtp_username": str(email.get("username", "") or ""),
        "smtp_password": str(email.get("password", "") or ""),
        "smtp_to": str(email.get("to_addrs", "") or ""),
        "calendar": calendar_text(cfg.get("school_calendar", [])),
        "auto_backup_days": str(cfg.get("auto_backup_days", 30)),
    }
