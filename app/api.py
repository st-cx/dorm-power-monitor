"""学校电费查询 API 客户端"""

import math
import logging
from typing import Dict, Optional, Tuple

import requests

from .constants import API_FIELD_RESAMP, API_USER_TYPE_ID
from .timeutils import TimeUtils

logger = logging.getLogger(__name__)

# 服务器可能返回时间字段的候选键名
_SERVER_TIME_KEYS = ("time", "date", "updateTime", "update_time", "updateDate",
                     "recordTime", "readTime", "lastUpdateTime", "collectTime", "sj")


class APIClient:
    """电费查询接口封装"""

    def __init__(self, api_url: str, timeout: float = 10.0):
        self.api_url = api_url
        self.timeout = timeout
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        # 批量查询房间时复用 TCP 连接，减少重复握手耗时。
        self.session = requests.Session()
        self.session.headers.update(self.headers)

    @staticmethod
    def _extract_server_time(data_field: Dict) -> Optional[str]:
        for key in _SERVER_TIME_KEYS:
            if key in data_field and data_field.get(key) is not None:
                normalized = TimeUtils.normalize_time_str(data_field.get(key))
                if normalized:
                    return normalized
        return None

    def fetch_power_balance_with_time(self, building: str, room: str) \
            -> Tuple[bool, float, str, Optional[str]]:
        """查询余额，返回 (成功, 余额, 消息, 服务器时间)"""
        try:
            data = {"userTypeID": API_USER_TYPE_ID, "building": building, "room": room}
            response = self.session.post(
                self.api_url, data=data, timeout=self.timeout)
            if not response.encoding:
                response.encoding = response.apparent_encoding

            if response.status_code != 200:
                return False, 0, f"HTTP {response.status_code}", None

            try:
                result = response.json()
            except ValueError:
                return False, 0, "API返回格式错误", None

            if not isinstance(result, dict):
                return False, 0, "接口响应格式错误", None
            if not result.get("success", True):
                return False, 0, f"接口返回失败: {result.get('message', 'unknown')}", None

            data_field = result.get("data", {})
            if not isinstance(data_field, dict) or API_FIELD_RESAMP not in data_field:
                return False, 0, "API返回空数据或缺少字段", None

            balance_raw = data_field.get(API_FIELD_RESAMP)
            if balance_raw is None or isinstance(balance_raw, bool):
                return False, 0, "API返回空数据", None

            try:
                balance = float(balance_raw)
                if not math.isfinite(balance):
                    return False, 0, "余额不是有效数值", None
                if balance < 0:
                    return False, 0, f"余额数据异常（负值: {balance}）", None
                source_time = self._extract_server_time(data_field)
                if balance == 0:
                    logger.warning("房间 %s 查询到余额为 0", building + "-" + room)
                return True, balance, ("余额为零，请尽快充值！" if balance == 0
                                       else "获取成功"), source_time
            except (ValueError, TypeError):
                return False, 0, "余额格式错误", None

        except requests.exceptions.Timeout:
            return False, 0, "请求超时", None
        except requests.exceptions.ConnectionError:
            return False, 0, "网络连接错误", None
        except Exception as e:
            return False, 0, f"未知错误: {e}", None

    def fetch_power_balance(self, building: str, room: str) -> Tuple[bool, float, str]:
        success, balance, message, _ = self.fetch_power_balance_with_time(building, room)
        return success, balance, message
