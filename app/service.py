"""抓取服务：把「查询 → 判定 → 落库」收拢到唯一实现。

GUI 手动查询、--silent 静默模式、auto_query.py 后台任务三个入口共用这一份逻辑，
避免各写一遍导致行为漂移（去重规则、query_status 判定必须完全一致）。

通知不在这里：GUI 有基于预测的告警规则，后台任务有冷却节流，两者诉求不同，
由调用方在拿到 FetchResult 之后自行决定。
"""

import datetime
import json
import logging
import os
import time
import sqlite3
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from .constants import BACKUP_DIR, DATA_DIR
from .notify import send_notification
from . import storage
from .storage import write_json_atomic
from .timeutils import time_utils
from .utils import room_utils

logger = logging.getLogger(__name__)

DEFAULT_STATE_FILE = os.path.join(DATA_DIR, "auto_query_state.json")


def default_backup_dir() -> str:
    """备份目录锚定在程序目录（不受启动时工作目录影响）"""
    return BACKUP_DIR


# 网络未就绪类失败（唤醒后网卡尚未连上）值得等待重试；房间号错误等重试无意义
_NETWORK_ERROR_MARKS = ("超时", "timeout", "timed out", "连接错误", "connection",
                        "不可达", "unreachable", "网络")


def _is_network_error(message: str) -> bool:
    text = (message or "").lower()
    return any(mark.lower() in text for mark in _NETWORK_ERROR_MARKS)


@dataclass
class FetchResult:
    """单次房间查询的结果"""

    room_id: str
    success: bool
    balance: float = 0.0
    message: str = ""
    query_status: str = "unknown"     # initial_record/balance_changed/time_advanced/confirmed_no_change/fetch_failed
    write_action: str = "none"        # append/update_time/skip_duplicate/skip_debounce/error

    @property
    def changed(self) -> bool:
        return self.query_status in ("balance_changed", "time_advanced", "initial_record")


@dataclass
class FetchSummary:
    """一批房间的查询汇总"""

    results: List[FetchResult] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.success)

    @property
    def failures(self) -> List[FetchResult]:
        return [r for r in self.results if not r.success]

    @property
    def changed_count(self) -> int:
        return sum(1 for r in self.results if r.success and r.changed)

    def failure_text(self) -> str:
        return "; ".join(f"{r.room_id}: {r.message}" for r in self.failures)


def classify_query_status(room_id: str, balance: float, source_time: Optional[str],
                          records: Optional[list] = None) -> str:
    """判定本次查询相对上一条记录的性质"""
    history = records if records is not None else storage.data_manager.get_room_data(room_id)
    if not history:
        return "initial_record"
    prev = history[-1]
    if abs(float(prev.get("balance", 0)) - float(balance)) > 0.001:
        return "balance_changed"
    norm_src = time_utils.normalize_time_str(source_time) if source_time else None
    if norm_src and norm_src != prev.get("time"):
        return "time_advanced"
    return "confirmed_no_change"


def fetch_room(client, room_id: str, store=None) -> FetchResult:
    """查询单个房间并落库；client 可注入（测试用假客户端）"""
    store = store or storage.data_manager
    try:
        building, room = room_utils.parse_room_id(room_id)
    except ValueError as e:
        return FetchResult(room_id, False, message=f"房间号格式错误: {e}",
                           query_status="fetch_failed")
    # 客户端显式携带了空接口地址（通常是 config.json 的 api_url 还没填）时，
    # 给出可操作的报错，而不是抛出难懂的请求异常
    api_url = getattr(client, "api_url", None)
    if api_url is not None and not str(api_url).strip():
        return FetchResult(room_id, False,
                           message="尚未配置电费接口地址（config.json 的 api_url），见 README「接口配置」",
                           query_status="fetch_failed")

    try:
        success, balance, message, source_time = client.fetch_power_balance_with_time(
            building, room)
    except Exception as e:                      # 客户端本身异常时也归为查询失败
        return FetchResult(room_id, False, message=f"未知错误: {e}",
                           query_status="fetch_failed")

    if not success:
        return FetchResult(room_id, False, message=message,
                           query_status="fetch_failed")

    query_status = classify_query_status(room_id, balance, source_time,
                                         records=store.get_room_data(room_id))
    try:
        written = store.add_record(
            room_id, balance, time_str=source_time, source="api",
            time_source="api_time" if source_time else "local_time",
            query_status=query_status)
    except (OSError, sqlite3.Error) as exc:
        logger.warning("读数写入失败: %s", exc)
        return FetchResult(room_id, False, message="本地数据保存失败，请检查磁盘或访问权限",
                           query_status="storage_failed", write_action="error")
    if written.get("action") == "error":
        return FetchResult(room_id, False, message=written.get("reason", "保存读数失败"),
                           query_status="storage_failed", write_action="error")
    if written.get("action") in ("append", "update_time") and written.get("saved") is False:
        message += "（数据库已保存，JSON 镜像待更新）"
    return FetchResult(room_id, True, balance=balance, message=message,
                       query_status=query_status,
                       write_action=written.get("action", "none"))


def fetch_rooms(client, rooms: List[str], store=None,
                on_result: Optional[Callable[[FetchResult], None]] = None,
                history_file: Optional[str] = None,
                trigger: str = "manual") -> FetchSummary:
    """批量查询；on_result 可用于逐条打日志"""
    summary = FetchSummary()
    for room_id in rooms:
        result = fetch_room(client, room_id, store=store)
        summary.results.append(result)
        if history_file:
            from .query_history import append_history
            append_history(result, history_file, trigger=trigger)
        if on_result:
            on_result(result)
    return summary


def resolve_rooms(cfg: dict, store=None, override: Optional[str] = None) -> List[str]:
    """查询目标房间：命令行指定 > 已登记房间 > 配置默认房间"""
    store = store or storage.data_manager
    if override:
        return [room_utils.normalize_room_id(override)]
    rooms = list(store.list_rooms())
    if rooms:
        return rooms
    default = str(cfg.get("default_room") or "").strip()
    return [default] if default else []


# ── 自动备份 ──
BACKUP_INTERVAL_HOURS = 24.0        # 每天最多备份一次，保护粒度与数据增长节奏一致
DEFAULT_BACKUP_KEEP_DAYS = 30.0


def maybe_auto_backup(cfg: dict, store=None, backup_dir: Optional[str] = None,
                      logger_: Optional[logging.Logger] = None) -> Optional[str]:
    """每日自动备份一次（防抖：未到 24 小时不重复备份）

    轮换规则：保留最近 30 份，且至少保留最近 auto_backup_days 天（默认 30 天）；
    只有备份数量超过 30 份时才会真正删除旧文件。
    """
    log = logger_ or logger
    store = store or storage.data_manager
    target = backup_dir or default_backup_dir()
    path = store.maybe_auto_backup(target, min_interval_hours=BACKUP_INTERVAL_HOURS, keep=None)
    try:
        keep_days = float(cfg.get("auto_backup_days", DEFAULT_BACKUP_KEEP_DAYS)
                          or DEFAULT_BACKUP_KEEP_DAYS)
    except (TypeError, ValueError):
        keep_days = DEFAULT_BACKUP_KEEP_DAYS
    store.prune_backups_by_age(target, days=max(1.0, keep_days))
    if path:
        log.info("已自动备份数据: %s", os.path.basename(path))
    return path


# ── 低电量通知节流 ──
class NotifyThrottle:
    """同一房间在冷却期内只提醒一次（后台每 2 小时跑一次，不去重会反复打扰）"""

    def __init__(self, state_file: str = DEFAULT_STATE_FILE,
                 cooldown_hours: float = 12.0):
        self.state_file = state_file
        self.cooldown_hours = cooldown_hours
        self._state = self._load()
        self._dirty = False

    def _load(self) -> dict:
        try:
            with open(self.state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    def allow(self, room_id: str) -> bool:
        """是否允许现在提醒（不写入）"""
        last = self._state.get(room_id)
        if not last:
            return True
        last_dt = time_utils.parse_flexible_time(last)
        if not last_dt:
            return True
        elapsed = datetime.datetime.now() - last_dt
        return elapsed.total_seconds() >= self.cooldown_hours * 3600

    def mark(self, room_id: str):
        self._state[room_id] = time_utils.now_str()
        self._dirty = True

    def flush(self):
        if not self._dirty:
            return
        try:
            write_json_atomic(self.state_file, self._state, indent=2)
            self._dirty = False
        except OSError as e:
            logger.warning("写入通知状态失败: %s", e)


def notify_if_low(result: FetchResult, cfg: dict, throttle: NotifyThrottle) -> bool:
    """余额低于阈值时提醒（受冷却节流约束）；返回是否真的发出了提醒"""
    if not result.success or not cfg.get("notify_enabled", True):
        return False
    rules = cfg.get("alert_rules", {}) or {}
    lp = rules.get("low_power", {}) or {}
    try:
        threshold = float(lp.get("threshold", 20.0))
    except (TypeError, ValueError):
        threshold = 20.0
    if result.balance > threshold or not throttle.allow(result.room_id):
        return False
    price = cfg.get("price_per_kwh")
    cost = f" (约¥{result.balance * float(price):.2f})" if price else ""
    delivered = send_notification(
        f"⚡ 低电量提醒 - {result.room_id}",
        f"剩余 {result.balance:.1f} 度{cost}\n低于阈值 {threshold:.0f} 度，请及时充值",
        cfg.get("notify_webhook"), cfg.get("notify_email"))
    if not delivered:
        return False
    throttle.mark(result.room_id)
    return True


def run_fetch_once(cfg: dict, client, *, store=None, state_file: str = DEFAULT_STATE_FILE,
                   notify: bool = True, cooldown_hours: float = 12.0,
                   backup: bool = True, rooms: Optional[List[str]] = None,
                   backup_dir: Optional[str] = None, retry_delay: float = 60.0,
                   logger_: Optional[logging.Logger] = None,
                   on_result: Optional[Callable[[FetchResult], None]] = None,
                   history_file: Optional[str] = None) -> FetchSummary:
    """后台任务的完整一轮：查全部房间 → 低电量提醒 → 自动备份

    机器刚从休眠唤醒时网络往往还没就绪，全部房间都因网络问题失败时等待
    retry_delay 秒再重试一次（0 表示不重试）。
    """
    store = store or storage.data_manager
    log = logger_ or logger
    if rooms is None:
        rooms = resolve_rooms(cfg, store=store)
    if not rooms:
        log.warning("没有可查询的房间（配置与数据均为空）")
    summary = fetch_rooms(client, rooms, store=store, on_result=on_result,
                          history_file=history_file, trigger="background")

    if retry_delay > 0 and summary.total and summary.ok_count == 0 \
            and all(_is_network_error(r.message) for r in summary.failures):
        log.warning("全部房间因网络问题失败，%.0f 秒后重试一次", retry_delay)
        time.sleep(retry_delay)
        retry = fetch_rooms(client, rooms, store=store, on_result=on_result,
                            history_file=history_file, trigger="background_retry")
        log.info("重试结果：成功 %d/%d", retry.ok_count, retry.total)
        summary = retry

    if notify:
        throttle = NotifyThrottle(state_file, cooldown_hours)
        for result in summary.results:
            try:
                if notify_if_low(result, cfg, throttle):
                    log.info("已发送低电量提醒: %s %.2f 度", result.room_id, result.balance)
            except Exception as e:
                log.warning("发送提醒失败 %s: %s", result.room_id, e)
        throttle.flush()
    if backup:
        try:
            maybe_auto_backup(cfg, store=store, backup_dir=backup_dir, logger_=log)
        except Exception as e:
            log.warning("自动备份失败: %s", e)
    return summary


def run_silent() -> int:
    """静默模式：不创建界面，直接抓取一轮（等价于后台任务，供计划任务调用）"""
    from .api import APIClient
    from .constants import DEFAULT_API_URL, QUERY_HISTORY_FILE
    from .storage import config_manager

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    cfg = config_manager.load()
    client = APIClient(str(cfg.get("api_url") or DEFAULT_API_URL), timeout=10.0)
    summary = run_fetch_once(cfg, client, history_file=QUERY_HISTORY_FILE)
    return 0 if summary.ok_count else 1
