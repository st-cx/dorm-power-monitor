"""时间工具"""

import datetime
import functools
from typing import Any, Optional

from .constants import TIME_FORMAT_FULL, TIME_FORMAT_DATE


class TimeUtils:
    """时间解析与格式化"""

    @staticmethod
    def now_str() -> str:
        return datetime.datetime.now().strftime(TIME_FORMAT_FULL)

    @staticmethod
    def parse_time(time_str: str) -> datetime.datetime:
        return datetime.datetime.strptime(time_str, TIME_FORMAT_FULL)

    @staticmethod
    def parse_flexible_time(time_value: Any) -> Optional[datetime.datetime]:
        """宽松解析：datetime / 时间戳 / 多种字符串格式"""
        if time_value is None:
            return None
        if isinstance(time_value, datetime.datetime):
            return time_value
        if isinstance(time_value, (int, float)):
            return TimeUtils._from_timestamp(float(time_value))

        time_str = str(time_value).strip()
        if not time_str:
            return None
        time_str = time_str.removesuffix("Z").replace("T", " ")

        return TimeUtils._parse_string(time_str)

    @staticmethod
    @functools.lru_cache(maxsize=4096)
    def _parse_string(time_str: str) -> Optional[datetime.datetime]:
        """缓存历史记录时间解析；一次分析会在多个统计口径中反复使用同一时间。"""
        for fmt in (TIME_FORMAT_FULL, "%Y-%m-%d %H:%M",
                    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", TIME_FORMAT_DATE):
            try:
                return datetime.datetime.strptime(time_str, fmt)
            except ValueError:
                continue

        if time_str.isdigit():
            return TimeUtils._from_timestamp(float(time_str))
        return None

    @staticmethod
    def _from_timestamp(ts: float) -> Optional[datetime.datetime]:
        if ts > 1_000_000_000_000:  # 毫秒时间戳
            ts /= 1000.0
        try:
            return datetime.datetime.fromtimestamp(ts)
        except (OSError, OverflowError, ValueError):
            return None

    @staticmethod
    def normalize_time_str(time_value: Any) -> Optional[str]:
        parsed = TimeUtils.parse_flexible_time(time_value)
        return TimeUtils.format_time(parsed) if parsed else None

    @staticmethod
    def parse_date(date_str: str) -> datetime.datetime:
        return datetime.datetime.strptime(date_str, TIME_FORMAT_DATE)

    @staticmethod
    def format_time(dt: datetime.datetime) -> str:
        return dt.strftime(TIME_FORMAT_FULL)

    @staticmethod
    def format_date(dt: datetime.datetime) -> str:
        return dt.strftime(TIME_FORMAT_DATE)

    @staticmethod
    def format_ago(dt: datetime.datetime) -> str:
        delta = datetime.datetime.now() - dt
        if delta.total_seconds() < 0:
            return "刚刚"          # 服务器时间超前等异常情况
        if delta.days > 0:
            return f"{delta.days}天前"
        if delta.total_seconds() > 3600:
            return f"{int(delta.total_seconds() // 3600)}小时前"
        return "1小时内"


time_utils = TimeUtils()
