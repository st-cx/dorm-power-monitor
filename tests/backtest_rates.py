"""只读回放。每个时点只用当时已知的读数预测下一观测日的用电。"""
import datetime as dt
import json
from pathlib import Path
import sqlite3
import statistics
import sys

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from app.analysis import consumption_intervals, is_holiday_date, parse_holiday_intervals, rate_estimate
from app.predictor import PowerPredictor


def replay_room(records, calendar):
    model = PowerPredictor()
    errors = []
    for opening, end, _, used in consumption_intervals(records):
        elapsed = (end - opening).total_seconds() / 86400
        if (end.date() - opening.date()).days != 1 or not 20/24 <= elapsed <= 28/24:
            continue
        if not 0 <= used <= 100 or any(is_holiday_date(t.date(), calendar) for t in (opening, end)):
            continue
        known = [r for r in records if r["time"] <= str(opening)]
        if len(known) < 30 or known[-1]["balance"] <= 0:
            continue
        rates = []
        for days in (30, 7, 14):
            cutoff = str(opening - dt.timedelta(days=days))
            window = [r for r in known if r["time"] >= cutoff]
            rate = rate_estimate(window, calendar, max_gap=7, today=opening.date())
            rates.append(rate["occupied_avg"] if rate["occupied_days"] >= 2 else None)
        if not rates[0]:
            continue
        prediction = model.predict_days_left(known, known[-1]["balance"])
        if not prediction["daily_avg_kwh"]:
            continue
        rates = [r or rates[0] for r in rates] + [prediction["daily_avg_kwh"]]
        errors.append([abs(rate * elapsed - used) for rate in rates])
    return errors


def main():
    config = json.loads((PROJECT / "config.json").read_text(encoding="utf-8"))
    calendar = parse_holiday_intervals(config.get("school_calendar", []))
    db = sqlite3.connect((PROJECT / "power_data.db").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    earlier, final = [], []
    try:
        for room, in db.execute("SELECT room_id FROM rooms ORDER BY room_id"):
            rows = [dict(r) for r in db.execute(
                "SELECT time,balance FROM records WHERE room_id=? ORDER BY time,id", (room,))]
            errors = replay_room(rows, calendar)
            earlier.extend(errors[:-10])
            final.extend(errors[-10:])
    finally:
        db.close()
    print("平均绝对误差（度）   30天     7天    14天    对照模型")
    for label, sample in (("较早时段", earlier), ("各房间末10段", final)):
        mae = [statistics.mean(column) for column in zip(*sample)]
        print(label, len(sample), *(f"{value:.3f}" for value in mae))


if __name__ == "__main__":
    main()
