"""后台轻量电费抓取（无 GUI）：查询余额并写入 power_data.db / power_data.json

只负责"把数据查下来"，不启动界面、不做分析；软件打开时读同一份数据自动分析。
抓取流程本身在 app/service.py（与 GUI 手动查询、--silent 共用同一实现）。

用法：
    pythonw auto_query.py                # 计划任务调用（无控制台窗口）
    python  auto_query.py                # 手动运行（有输出）
    python  auto_query.py --room 1-101  # 只查指定房间
    python  auto_query.py --no-notify    # 低电量不发桌面通知
    python  auto_query.py --verbose      # 控制台同步打印日志
    python  auto_query.py --retry-delay 0  # 网络失败时不等待重试
"""

import argparse
import logging
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# config.json / power_data.json / power_data.db 均为相对路径，必须先切到软件目录
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.api import APIClient                       # noqa: E402
from app.constants import DEFAULT_API_URL           # noqa: E402
from app.service import run_fetch_once              # noqa: E402
from app.storage import config_manager              # noqa: E402

LOG_FILE = os.path.join(BASE_DIR, "auto_query.log")
STATE_FILE = os.path.join(BASE_DIR, "auto_query_state.json")
LOG_MAX_BYTES = 512 * 1024


def _setup_logging(verbose: bool) -> logging.Logger:
    """日志写文件；超限则轮转为 auto_query.log.old（长期运行不无限增长）"""
    if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
        try:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        except OSError:
            pass
    logger = logging.getLogger("auto_query")
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    if verbose:
        stream = logging.StreamHandler(sys.stdout)
        stream.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(stream)
    logger.propagate = False
    return logger


def main() -> int:
    parser = argparse.ArgumentParser(description="后台电费抓取（无 GUI）")
    parser.add_argument("--room", help="只查询指定房间，如 1-101")
    parser.add_argument("--no-notify", action="store_true", help="不发送低电量通知")
    parser.add_argument("--verbose", action="store_true", help="日志同时输出到控制台")
    parser.add_argument("--retry-delay", type=float, default=60.0,
                        help="全部房间因网络问题失败后等待多少秒重试一次（0=不重试）")
    args = parser.parse_args()

    logger = _setup_logging(args.verbose)
    cfg = config_manager.load()
    client = APIClient(str(cfg.get("api_url") or DEFAULT_API_URL), timeout=10.0)
    rooms = [args.room] if args.room else None

    logger.info("==== 开始查询 ====")
    summary = run_fetch_once(
        cfg, client, state_file=STATE_FILE, notify=not args.no_notify,
        rooms=rooms, retry_delay=args.retry_delay, logger_=logger,
        on_result=lambda r: logger.info(
            "%s %s", r.room_id,
            f"余额={r.balance:.2f} 状态={r.query_status} 写入={r.write_action}"
            if r.success else f"查询失败: {r.message}"))
    logger.info("==== 完成：成功 %d/%d ====", summary.ok_count, summary.total)
    if summary.failures:
        logger.warning("失败房间: %s", summary.failure_text())
    return 0 if summary.ok_count else 1


if __name__ == "__main__":
    sys.exit(main())
