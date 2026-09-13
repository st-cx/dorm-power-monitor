"""历史数据体检与修复：找出"日志导入损坏"的假记录

背景：早期版本用 `power_monitor.log` 正则导入历史，日志里一次刷屏会写入多条数字，
解析器把不同房间/不同字段的数字当成余额记了下来，形成这种典型特征：

    2025-12-03 22:06:44   514.47
    2025-12-03 22:06:54    33.83   <- 10 秒内掉了 480 度，物理上不可能
    2025-12-03 22:06:56    79.37

这类记录会连带产生一串假的"疑似充值"，污染充值账本与用电统计。

判定规则（保守，两条同时满足才认定）：
  1. 同一房间内连续多条记录时间间隔 < 2 分钟（真实电表不会有这种刷屏，
     应用自身还有 30 秒去抖，后台任务 2 小时一次）；
  2. 该批记录内部出现 > 100 度的余额跳变。
另外：余额与"损坏批"中任一条完全相同的记录也一并视为同一批脏数据。

用法：
    python repair_data.py            # 只体检并列出可疑记录（默认，不修改任何数据）
    python repair_data.py --apply    # 先自动备份，再删除可疑记录
"""

import argparse
import datetime
import os
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.service import default_backup_dir                       # noqa: E402
from app.storage import data_manager                             # noqa: E402
from app.timeutils import TimeUtils                              # noqa: E402

BURST_SECONDS = 120          # 视为"同一次刷屏"的时间间隔
JUMP_THRESHOLD = 100.0       # 秒级跳变阈值（度）


def find_bursts(records):
    """把记录按时间切成连续批次（相邻间隔 0~BURST_SECONDS 秒），返回批次列表

    只认"正向且足够近"的间隔：时间倒退（数据乱序）时另起一批，
    否则一条早于上一条的记录会被误并进同一批并造出假跳变。
    """
    bursts, current = [], []
    for rec in records:
        dt = TimeUtils.parse_flexible_time(rec.get("time"))
        if dt is None:
            continue
        if current:
            prev_dt = TimeUtils.parse_flexible_time(current[-1].get("time"))
            gap = (dt - prev_dt).total_seconds() if prev_dt else None
            if gap is not None and 0 <= gap <= BURST_SECONDS:
                current.append(rec)
                continue
        if current:
            bursts.append(current)
        current = [rec]
    if current:
        bursts.append(current)
    return bursts


def find_corrupt_records(records):
    """返回 (可疑记录列表, 说明列表)"""
    records = sorted(records, key=lambda r: TimeUtils.parse_flexible_time(r.get("time"))
                     or datetime.datetime.min)
    suspicious, notes, seed_values = [], [], set()
    for burst in find_bursts(records):
        if len(burst) < 2:
            continue
        balances = [float(r.get("balance", 0)) for r in burst]
        jumps = [abs(balances[i] - balances[i - 1]) for i in range(1, len(balances))]
        if jumps and max(jumps) > JUMP_THRESHOLD:
            suspicious.extend(burst)
            seed_values.update(round(b, 2) for b in balances)
            notes.append("%s ~ %s 共 %d 条，最大跳变 %.2f 度（间隔 %.0f 秒内）" % (
                burst[0]["time"], burst[-1]["time"], len(burst), max(jumps),
                (TimeUtils.parse_flexible_time(burst[-1]["time"])
                 - TimeUtils.parse_flexible_time(burst[0]["time"])).total_seconds()))
    # 余额值与脏数据完全相同的孤立记录（同一批被误记的数字）
    seen = {(r.get("time"), round(float(r.get("balance", 0)), 2)) for r in suspicious}
    for rec in records:
        key = (rec.get("time"), round(float(rec.get("balance", 0)), 2))
        if key in seen:
            continue
        if round(float(rec.get("balance", 0)), 2) in seed_values:
            suspicious.append(rec)
            notes.append("%s 余额 %.2f 与损坏批次中的数值相同" % (rec["time"], rec["balance"]))
    suspicious.sort(key=lambda r: r.get("time", ""))
    return suspicious, notes


def main() -> int:
    parser = argparse.ArgumentParser(description="历史数据体检与修复")
    parser.add_argument("--apply", action="store_true",
                        help="确认删除可疑记录（会先自动备份）")
    args = parser.parse_args()

    rooms = data_manager.list_rooms()
    total_found = 0
    for room in rooms:
        records = data_manager.get_room_data(room)
        suspicious, notes = find_corrupt_records(records)
        if not suspicious:
            print("[OK]   %s：%d 条记录，未发现损坏批次" % (room, len(records)))
            continue
        total_found += len(suspicious)
        print("[WARN] %s：%d 条记录中发现 %d 条可疑" % (room, len(records), len(suspicious)))
        for note in notes:
            print("       - %s" % note)
        for rec in suspicious:
            print("         · %s  %8.2f  [%s]" % (rec["time"], rec["balance"],
                                                  rec.get("source", "")))
        if args.apply:
            backup = data_manager.create_backup(default_backup_dir())
            if backup:
                print("       [备份] %s" % os.path.basename(backup))
            removed = data_manager.delete_records(room, suspicious)
            print("       [已删除] %d 条（可用界面「恢复备份」回滚）" % removed)

    print()
    if total_found == 0:
        print("数据干净，无需修复。")
        return 0
    if args.apply:
        print("已修复 %d 条损坏记录。" % total_found)
    else:
        print("发现 %d 条可疑记录。确认无误后运行：python repair_data.py --apply"
              % total_found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
