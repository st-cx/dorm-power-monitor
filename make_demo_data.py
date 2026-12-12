"""生成一套合成演示数据，用于无校园网环境下预览界面效果。

写入当前目录的 power_data.db / power_data.json（已存在时拒绝执行，避免覆盖真实数据），
房间号等均为虚构。用法：
    python make_demo_data.py            # 生成
    python make_demo_data.py --force    # 覆盖已有演示数据
"""

import argparse
import datetime
import os
import random
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from app.storage import data_manager                # noqa: E402

PRICE = 0.58
# (房间, 人数, 基础日均, 噪声幅度) —— 全部为虚构数据
ROOMS = [
    ("1-101", 4, 16.0, 6.0),
    ("1-102", 4, 9.0, 3.0),
    ("1-103", 3, 5.0, 2.0),
]
DAYS = 60
RECHARGE_WHEN_BELOW = 25.0
RECHARGE_AMOUNTS = [200.0, 150.0, 180.0]


def gen_room(room_id, base, noise, rng):
    """按"逐时消耗 → 余额下降 → 低于阈值就充值"的方式造 60 天历史"""
    balance = rng.uniform(280, 320)
    now = datetime.datetime.now().replace(second=0, microsecond=0)
    start = now - datetime.timedelta(days=DAYS)
    recharge_i = 0
    day = start
    while day <= now:
        weekday = day.weekday()
        # 周末在家更多，开学季比考试季用电高，叠加随机噪声
        factor = 1.25 if weekday >= 5 else 1.0
        daily = max(0.8, rng.gauss(base * factor, noise))
        # 一天记录 2~4 次（模拟后台定时抓取），消耗按时段分摊
        n_snapshots = rng.randint(2, 4)
        for k in range(n_snapshots):
            hour = 8 + k * (14 // max(1, n_snapshots)) + rng.randint(0, 2)
            ts = day.replace(hour=min(22, hour), minute=rng.randint(0, 59))
            if ts > now:
                continue
            balance -= daily / n_snapshots
            if balance <= RECHARGE_WHEN_BELOW:
                balance += RECHARGE_AMOUNTS[recharge_i % len(RECHARGE_AMOUNTS)]
                recharge_i += 1
            data_manager.add_record(
                room_id, round(max(0.0, balance), 2),
                time_str=ts.strftime("%Y-%m-%d %H:%M:%S"),
                source="api", time_source="local_time",
                query_status="balance_changed")
        day += datetime.timedelta(days=1)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成合成演示数据")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的演示数据")
    args = parser.parse_args()

    existing = [f for f in (data_manager.data_file, data_manager.db_file)
                if os.path.exists(f)]
    if existing and not args.force:
        print("[中止] 已存在 %s，如需重新生成请加 --force" % "、".join(existing))
        return 1

    rng = random.Random(2026)          # 固定种子，生成的演示数据可复现
    for room_id, _members, base, noise in ROOMS:
        if room_id not in data_manager.list_rooms():
            data_manager.add_room(room_id)
        gen_room(room_id, base, noise, rng)
        print("[OK] %s：%d 条记录" % (room_id, len(data_manager.get_room_data(room_id))))
    print("演示数据已生成（房间与数值均为虚构）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
