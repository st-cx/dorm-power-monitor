"""房间号与文件工具"""

import logging
import os
import re
import subprocess
import sys
from typing import Dict, List, Tuple

from .constants import RISK_DAYS_DANGER, RISK_DAYS_WARNING, \
    COLOR_RISK_DANGER, COLOR_RISK_WARNING, COLOR_RISK_SAFE

logger = logging.getLogger(__name__)


class RoomUtils:
    """房间号处理"""

    @staticmethod
    def normalize_room_id(room_id) -> str:
        """统一全角/长破折号为半角连字符，去除空白"""
        if room_id is None:
            return ""
        text = str(room_id).strip()
        for ch in ("\u2014", "\uff0d", "\u2013"):
            text = text.replace(ch, "-")
        return text.replace(" ", "")

    @staticmethod
    def parse_room_id(room_id: str) -> Tuple[str, str]:
        """解析 '楼栋-房间'，非法格式抛 ValueError"""
        normalized = RoomUtils.normalize_room_id(room_id)
        if "-" not in normalized:
            raise ValueError(f"无效的房间号格式: {room_id}")
        building, room = normalized.split("-", 1)
        if not building.strip() or not room.strip():
            raise ValueError(f"无效的房间号格式: {room_id}")
        if not building.isdigit() or not room.isdigit():
            raise ValueError(f"房间号应为纯数字组合（如 1-101）: {room_id}")
        return building, room

    @staticmethod
    def is_valid_room_id(room_id: str) -> bool:
        try:
            RoomUtils.parse_room_id(room_id)
            return True
        except ValueError:
            return False

    @staticmethod
    def get_risk_color(days_left: float) -> str:
        if days_left <= RISK_DAYS_DANGER:
            return COLOR_RISK_DANGER
        if days_left <= RISK_DAYS_WARNING:
            return COLOR_RISK_WARNING
        return COLOR_RISK_SAFE


class FileUtils:
    """文件操作"""

    @staticmethod
    def open_directory(path: str) -> bool:
        try:
            if sys.platform == "win32":
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.run(["open", path])
            else:
                subprocess.run(["xdg-open", path])
            return True
        except Exception:
            return False

    @staticmethod
    def get_script_directory() -> str:
        """项目根目录（本包位于 <root>/app 下）"""
        return os.path.abspath(os.path.dirname(os.path.dirname(__file__)))

    @staticmethod
    def get_export_directory(subdir: str = "电费报表") -> str:
        """用户文档目录下的导出目录（自动创建），避免导出物污染程序目录"""
        base = os.path.join(os.path.expanduser("~"), "Documents")
        if not os.path.isdir(base):
            base = os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")),
                                "Documents")
            if not os.path.isdir(base):
                base = os.path.expanduser("~")
        path = os.path.join(base, subdir)
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            logger.warning("创建导出目录失败: %s，回退到程序目录", e)
            path = FileUtils.get_script_directory()
        return path

    @staticmethod
    def import_from_log(log_path: str, room: str) -> List[Dict]:
        """从旧版 power_monitor.log 解析记录"""
        data = []
        if not os.path.exists(log_path):
            return data
        try:
            with open(log_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            pattern = re.compile(
                r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})"
                r".*(?:刷新成功|balance).*?(\d+\.?\d*)")
            for line in lines:
                m = pattern.search(line)
                if m:
                    try:
                        data.append({
                            "time": m.group(1),
                            "balance": float(m.group(2)),
                            "is_recharge": False,
                            "source": "imported",
                            "time_source": "log_time",
                            "query_status": "imported",
                        })
                    except (ValueError, IndexError):
                        continue
        except Exception as e:
            logger.warning("解析日志文件异常: %s", e)
        return data


room_utils = RoomUtils()
file_utils = FileUtils()
