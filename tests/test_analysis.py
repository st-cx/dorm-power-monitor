# -*- coding: utf-8 -*-
"""分析层测试：日聚合、成本、消耗统计、校历、疑似充值

运行：python -m unittest discover -s tests -v
"""

import datetime
import os
import sys
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app.analysis import (ConsumptionAnalyzer, CostCalculator,  # noqa: E402
                          daily_avg_by_occupancy, daily_consumption,
                          daily_last_balance, is_holiday_date,
                          parse_holiday_intervals, rate_estimate,
                          suspected_recharges)


def rec(time_str, balance):
    return {"time": time_str, "balance": balance}


class TestDailyAggregation(unittest.TestCase):
    def test_daily_last_balance_keeps_last_of_day(self):
        records = [rec("2026-09-01 08:00:00", 100.0),
                   rec("2026-09-01 20:00:00", 96.0),
                   rec("2026-09-02 09:00:00", 90.0)]
        daily = daily_last_balance(records)
        self.assertEqual(len(daily), 2)
        self.assertEqual(daily["2026-09-01"][1], 96.0)
        self.assertEqual(daily["2026-09-02"][1], 90.0)

    def test_daily_consumption_deltas(self):
        records = [rec("2026-09-01 10:00:00", 100.0),
                   rec("2026-09-02 10:00:00", 92.0),
                   rec("2026-09-03 10:00:00", 80.0)]
        seq = daily_consumption(records)
        self.assertEqual([round(c, 2) for _d, _t, c in seq], [8.0, 12.0])

    def test_invalid_time_ignored(self):
        records = [rec("not-a-time", 50.0), rec("2026-09-01 10:00:00", 100.0)]
        self.assertEqual(len(daily_last_balance(records)), 1)

    def test_daily_breakdown_skips_recharge_days(self):
        # 中间一天余额上升（充值），该日消耗为负应被跳过
        records = [rec("2026-09-01 10:00:00", 100.0),
                   rec("2026-09-02 10:00:00", 90.0),
                   rec("2026-09-03 10:00:00", 500.0),
                   rec("2026-09-04 10:00:00", 490.0)]
        dates = [d["date"] for d in ConsumptionAnalyzer.daily_breakdown(records)]
        self.assertNotIn("2026-09-03", dates)
        self.assertIn("2026-09-02", dates)
        self.assertIn("2026-09-04", dates)


class TestCostCalculator(unittest.TestCase):
    def test_kwh_to_cost(self):
        self.assertEqual(CostCalculator.kwh_to_cost(10.0, 0.67), 6.7)
        self.assertEqual(CostCalculator.kwh_to_cost(3.333, 0.67), 2.23)

    def test_monthly_summary(self):
        """跨月的那段消耗计入"较晚的那个月"（既有口径，此处显式钉住）"""
        today = datetime.date.today()
        this_month = today.strftime("%Y-%m")
        last_month_date = (today.replace(day=1) - datetime.timedelta(days=1))
        records = [
            rec(f"{last_month_date} 10:00:00", 300.0),
            rec(f"{last_month_date} 20:00:00", 280.0),
            rec(f"{this_month}-01 10:00:00", 250.0),
            rec(f"{this_month}-02 10:00:00", 240.0),
        ]
        summary = CostCalculator.monthly_summary(records, 0.67, months=2)
        by_month = {m["month"]: m for m in summary}
        self.assertIn(this_month, by_month)
        # 上月最后一天 280 → 本月 1 日 250 = 30，加上 250 → 240 = 10
        self.assertEqual(by_month[this_month]["consumed_kwh"], 40.0)
        self.assertEqual(by_month[this_month]["cost"], 26.8)
        last_month_key = last_month_date.strftime("%Y-%m")
        self.assertEqual(by_month[last_month_key]["consumed_kwh"], 0.0)


class TestConsumptionAnalyzer(unittest.TestCase):
    def test_peak_vs_offpeak_ratio(self):
        records = [rec("2026-09-01 10:00:00", 100.0),
                   rec("2026-09-02 10:00:00", 76.0)]
        result = ConsumptionAnalyzer.peak_vs_offpeak(records)
        # 24 度/天，白天 8:00-22:00 占 14/24
        self.assertAlmostEqual(result["peak_avg"], 14.0, places=1)
        self.assertAlmostEqual(result["offpeak_avg"], 10.0, places=1)
        self.assertEqual(result["total_days"], 1)

    def test_week_over_week_change(self):
        """与星期几无关：以本周一 0 点为锚点构造数据"""
        now = datetime.datetime.now()
        week_start = (now - datetime.timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        fmt = "%Y-%m-%d %H:%M:%S"
        records = [
            rec((week_start - datetime.timedelta(days=7) + datetime.timedelta(hours=9)).strftime(fmt), 200.0),
            rec((week_start - datetime.timedelta(days=6) + datetime.timedelta(hours=9)).strftime(fmt), 190.0),
            rec((week_start + datetime.timedelta(hours=1)).strftime(fmt), 180.0),
            rec((week_start + datetime.timedelta(hours=25)).strftime(fmt), 165.0),
        ]
        wow = ConsumptionAnalyzer.week_over_week(records)
        self.assertEqual(wow["last_week"], 10.0)     # 200 -> 190
        self.assertEqual(wow["this_week"], 25.0)     # 190 -> 180 -> 165
        self.assertEqual(wow["change_pct"], 150.0)
        self.assertEqual(wow["trend"], "up")

    def test_week_over_week_without_last_week(self):
        records = [rec("2026-01-01 10:00:00", 100.0),
                   rec("2026-01-02 10:00:00", 90.0)]
        wow = ConsumptionAnalyzer.week_over_week(records)
        self.assertIsNone(wow["change_pct"])
        self.assertEqual(wow["trend"], "flat")


class TestRechargeDetection(unittest.TestCase):
    def test_suspected_recharges_over_threshold(self):
        records = [rec("2026-09-01 10:00:00", 30.0),
                   rec("2026-09-01 11:00:00", 130.0),   # +100 疑似充值
                   rec("2026-09-02 10:00:00", 125.0)]   # -5 正常消耗
        out = suspected_recharges(records, threshold=5.0)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["amount_kwh"], 100.0)
        self.assertEqual(out[0]["time"], "2026-09-01 11:00:00")

    def test_small_fluctuation_not_recharge(self):
        records = [rec("2026-09-01 10:00:00", 30.0),
                   rec("2026-09-01 11:00:00", 33.0)]
        self.assertEqual(suspected_recharges(records, threshold=5.0), [])


class TestRateEstimate(unittest.TestCase):
    """速率估计：这是"可用天数"的地基，几个坑都曾真实踩过"""

    def setUp(self):
        self.intervals = parse_holiday_intervals(
            [["2026-07-11", "2026-08-27", "暑假"],
             ["2026-01-24", "2026-02-26", "寒假"]])

    def test_calendar_day_gap_uses_dates_not_timestamps(self):
        """后台每 2 小时抓一次后，"每天最后一条"的时钟点几乎相同，
        时间戳只差 23h59m，.days 取整为 0 —— 必须按日期算成 1 天。"""
        from app.analysis import calendar_day_gap
        a = datetime.datetime(2026, 9, 11, 22, 0, 3)
        b = datetime.datetime(2026, 9, 12, 22, 0, 1)
        self.assertEqual((b - a).days, 0)                 # 旧写法会得到 0
        self.assertEqual(calendar_day_gap(a, b), 1)       # 正确结果

    def test_dense_daily_records_are_counted(self):
        """整点错位的连续多天记录必须全部计入，否则"最近数据"反被丢弃"""
        recs = [
            rec("2026-06-11 08:08:29", 100.0), rec("2026-06-11 22:00:03", 96.0),
            rec("2026-06-12 10:14:48", 94.0), rec("2026-06-12 22:00:01", 90.0),
            rec("2026-06-13 10:28:47", 87.0),
        ]
        est = rate_estimate(recs, [])
        self.assertEqual(est["spans"], 2)                 # 6/11->6/12、6/12->6/13
        self.assertEqual(est["occupied_days"], 2)
        self.assertAlmostEqual(est["occupied_avg"], 4.5, places=2)   # (6+3)/2

    def test_partial_today_is_normalized_to_full_day(self):
        """当天未走完时按已观测时长折算，不能把半天的电当成一整天的量"""
        today = datetime.date.today()
        yesterday = today - datetime.timedelta(days=1)
        recs = [
            rec(yesterday.strftime("%Y-%m-%d") + " 23:00:00", 100.0),
            # 13 小时用了 13 度 → 折算为 24 度/天，而不是 13 度/天
            rec(today.strftime("%Y-%m-%d") + " 12:00:00", 87.0),
        ]
        est = rate_estimate(recs, [])
        self.assertEqual(est["occupied_days"], 1)
        self.assertAlmostEqual(est["occupied_avg"], 24.0, places=1)

    def test_too_short_partial_span_is_skipped(self):
        """观测窗口不足 6 小时的当天跨度不采信（噪声太大）"""
        today = datetime.date.today()
        yesterday = today - datetime.timedelta(days=1)
        recs = [
            rec(yesterday.strftime("%Y-%m-%d") + " 23:00:00", 100.0),
            rec(today.strftime("%Y-%m-%d") + " 01:00:00", 99.0),    # 仅 2 小时
        ]
        self.assertEqual(rate_estimate(recs, [])["spans"], 0)

    def test_long_gap_is_not_used_when_short_spans_exist(self):
        """一段 80 天的旧跨度不能稀释近期真实速率"""
        recs = [rec("2026-01-01 12:00:00", 500.0), rec("2026-03-22 12:00:00", 340.0)]
        for i in range(6):                                # 近 3 天的密集数据
            recs.append(rec((datetime.datetime(2026, 9, 10 + i // 2)
                             ).strftime("%Y-%m-%d") + " 12:00:0%d" % (i % 2),
                            100.0 - 10.0 * i))
        est = rate_estimate(recs, [])
        self.assertEqual(est["short_spans"], 2)           # 两个 1 天跨度
        self.assertGreater(est["occupied_avg"], 15.0)     # 用短线口径（20 度/天）
        self.assertEqual(est["occupied_days"], 2)
        self.assertNotAlmostEqual(est["occupied_avg"], 2.0, places=1)  # 未被长跨度稀释

    def test_gap_spanning_holiday_is_split_by_days(self):
        """横跨假期与在校的跨度按天分摊，不能整段算成在住日"""
        recs = [rec("2026-07-05 12:00:00", 200.0), rec("2026-09-05 12:00:00", 100.0)]
        est = rate_estimate(recs, self.intervals)
        # 跨度 7/6~9/5 共 62 天，其中 7/11~8/27 是假期（48 天），8/28~9/5 在住（14 天）
        self.assertEqual(est["holiday_days"], 48)
        self.assertEqual(est["occupied_days"], 14)
        self.assertAlmostEqual(est["occupied_avg"], 100 / 62, places=2)
        self.assertAlmostEqual(est["holiday_avg"], 100 / 62, places=2)

    def test_recharge_jump_excluded(self):
        recs = [rec("2026-09-01 12:00:00", 50.0), rec("2026-09-02 12:00:00", 20.0),
                rec("2026-09-03 12:00:00", 620.0), rec("2026-09-04 12:00:00", 610.0)]
        est = rate_estimate(recs, [])
        self.assertEqual(est["occupied_days"], 2)         # 充值那一段不计
        self.assertAlmostEqual(est["occupied_avg"], 20.0, places=2)   # (30+10)/2天


class TestHolidayAwareness(unittest.TestCase):
    def setUp(self):
        self.intervals = parse_holiday_intervals(
            [["2026-07-11", "2026-08-27", "暑假"],
             ["2026-01-24", "2026-02-26", "寒假"]])

    def test_parse_and_match(self):
        self.assertEqual(len(self.intervals), 2)
        self.assertTrue(is_holiday_date(datetime.date(2026, 8, 1), self.intervals))
        self.assertFalse(is_holiday_date(datetime.date(2026, 9, 10), self.intervals))

    def test_bad_intervals_are_skipped(self):
        self.assertEqual(parse_holiday_intervals([["x", "y"], None, []]), [])
        # 起止颠倒的区间被丢弃
        self.assertEqual(
            parse_holiday_intervals([["2026-08-10", "2026-08-01"]]), [])

    def test_occupancy_split(self):
        records = [
            rec("2026-07-09 10:00:00", 110.0),   # 在住日
            rec("2026-07-10 10:00:00", 100.0),   # 消耗 10，在住日
            rec("2026-07-11 10:00:00", 98.0),    # 消耗 2，假期首日
            rec("2026-07-12 10:00:00", 96.0),    # 消耗 2，假期日
        ]
        occ, hol = daily_avg_by_occupancy(records, self.intervals)
        self.assertAlmostEqual(occ, 10.0, places=2)
        self.assertAlmostEqual(hol, 2.0, places=2)

    def test_recharge_jump_excluded_from_averages(self):
        records = [rec("2026-09-01 10:00:00", 20.0),
                   rec("2026-09-02 10:00:00", 520.0),   # 充值 500
                   rec("2026-09-03 10:00:00", 510.0)]   # 正常消耗 10
        occ, hol = daily_avg_by_occupancy(records, self.intervals)
        self.assertAlmostEqual(occ, 10.0, places=2)
        self.assertIsNone(hol)


if __name__ == "__main__":
    unittest.main(verbosity=2)
