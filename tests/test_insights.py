# -*- coding: utf-8 -*-
"""区间洞察的边界与只读行为。"""

import copy
import datetime
import os
import sys
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app.period_insights import UsageInsightAnalyzer, filter_records, generate_insights  # noqa: E402


def rec(day, balance, hour=22):
    return {"time": f"2026-11-{day:02d} {hour:02d}:00:00", "balance": float(balance)}


class TestPeriodInsights(unittest.TestCase):
    def test_filter_includes_boundaries_and_rejects_invalid_range(self):
        records = [rec(1, 100), rec(2, 90), rec(3, 80)]
        self.assertEqual(len(filter_records(records, "2026-11-02", "2026-11-03")), 2)
        self.assertEqual(filter_records(records, "bad", "2026-11-03"), [])
        self.assertEqual(filter_records(records, "2026-11-03", "2026-11-02"), [])

    def test_empty_and_invalid_data_are_safe(self):
        result = generate_insights([], today=datetime.date(2026, 11, 4))
        self.assertEqual(result["status"], "empty")
        self.assertIsNone(result["period"]["change_pct"])
        invalid = generate_insights([], current_start="2026-11-04", current_end="2026-11-01")
        self.assertEqual(invalid["status"], "invalid_range")

    def test_range_uses_actual_observations_and_previous_day_baseline(self):
        records = [rec(1, 100), rec(2, 90), rec(3, 80), rec(4, 65)]
        original = copy.deepcopy(records)
        result = generate_insights(records, today=datetime.date(2026, 11, 4),
                                   current_start="2026-11-03", current_end="2026-11-04",
                                   now=datetime.datetime(2026, 11, 4, 23))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["period"]["current_kwh"], 25.0)
        self.assertEqual(result["period"]["current_cost"], 14.5)
        self.assertEqual(result["period"]["reference_days"], 2)
        self.assertTrue(result["period"]["today_partial"])
        self.assertIsNone(result["period"]["change_pct"])
        self.assertEqual(records, original)

    def test_latest_observation_before_now_marks_today_partial(self):
        records = [rec(1, 100), rec(2, 90), rec(3, 80, hour=12)]
        result = generate_insights(records, today=datetime.date(2026, 11, 3),
                                   current_start="2026-11-03", current_end="2026-11-03",
                                   now=datetime.datetime(2026, 11, 3, 13))
        self.assertTrue(result["period"]["today_partial"])
        self.assertTrue(result["period"]["partial_period"])
        self.assertAlmostEqual(result["period"]["daily"][0]["elapsed_days"], 14 / 24)

    def test_partial_future_period_does_not_claim_trend(self):
        records = [rec(day, 100 - 10 * (day - 1)) for day in range(1, 8)]
        result = generate_insights(records, today=datetime.date(2026, 11, 7),
                                   current_start="2026-11-04", current_end="2026-11-10",
                                   now=datetime.datetime(2026, 11, 7, 12))
        self.assertTrue(result["period"]["partial_period"])
        self.assertFalse(result["period"]["comparison_comparable"])
        self.assertIsNone(result["period"]["change_pct"])
        self.assertTrue(any(item["code"] == "insufficient_comparison"
                            for item in result["insights"]))

    def test_rate_uses_existing_occupied_caliber(self):
        records = [rec(day, 100 - 10 * (day - 1)) for day in range(1, 7)]
        result = UsageInsightAnalyzer().build(
            records, datetime.date(2026, 11, 7), "2026-11-01", "2026-11-06",
            [], datetime.datetime(2026, 11, 7, 12))
        self.assertEqual(result["period"]["reference_days"], 5)
        self.assertEqual(result["period"]["occupied_daily_avg"], 10.0)
        self.assertIsNone(result["period"]["holiday_daily_avg"])

    def test_complete_period_compares_equal_observation_days(self):
        records = [rec(day, 200 - 10 * (day - 1)) for day in range(1, 9)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 9),
            current_start="2026-11-07", current_end="2026-11-08",
            now=datetime.datetime(2026, 11, 9, 12))
        self.assertEqual(result["period"]["current_kwh"], 20.0)
        self.assertEqual(result["period"]["previous_kwh"], 20.0)
        self.assertEqual(result["period"]["change_pct"], 0.0)
        self.assertTrue(result["period"]["comparison_comparable"])

    def test_unrelated_records_do_not_leak_into_selected_range(self):
        records = [rec(1, 1000), rec(2, 10), rec(3, 8), rec(4, 6)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 4),
            current_start="2026-11-03", current_end="2026-11-04",
            now=datetime.datetime(2026, 11, 4, 22))
        self.assertEqual(result["period"]["current_kwh"], 4.0)
        self.assertEqual([item["date"] for item in result["period"]["daily"]],
                         ["2026-11-03", "2026-11-04"])

    def test_empty_selected_range_is_distinct_from_no_history(self):
        result = generate_insights(
            [rec(1, 100), rec(2, 90)], today=datetime.date(2026, 11, 10),
            current_start="2026-11-09", current_end="2026-11-10",
            now=datetime.datetime(2026, 11, 10, 12))
        self.assertEqual(result["status"], "no_data_in_range")
        self.assertTrue(any(item["code"] == "no_data_in_range"
                            for item in result["insights"]))

    def test_holiday_and_occupied_days_are_split_without_changing_rate(self):
        records = [rec(day, 100 - 10 * (day - 1)) for day in range(1, 7)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 7),
            current_start="2026-11-03", current_end="2026-11-06",
            now=datetime.datetime(2026, 11, 7, 12),
            school_calendar=[["2026-11-04", "2026-11-05", "测试假期"]])
        self.assertEqual(result["period"]["holiday_days"], 2)
        self.assertEqual(result["period"]["occupied_days"], 2)
        self.assertEqual(result["period"]["occupied_daily_avg"], 10.0)

    def test_partial_today_does_not_compare_partial_sum_with_full_previous(self):
        records = [rec(day, 200 - 10 * (day - 1)) for day in range(1, 8)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 7),
            current_start="2026-11-06", current_end="2026-11-07",
            now=datetime.datetime(2026, 11, 7, 23))
        self.assertIsNone(result["period"]["change_pct"])
        self.assertFalse(result["period"]["comparison_comparable"])

    def test_previous_average_uses_actual_previous_observations(self):
        records = [rec(day, 100 - 10 * (day - 1)) for day in range(1, 7)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 7),
            current_start="2026-11-04", current_end="2026-11-07",
            now=datetime.datetime(2026, 11, 7, 12))
        self.assertEqual(result["period"]["previous_kwh"], 20.0)
        self.assertEqual(result["period"]["previous_days"], 2)
        self.assertEqual(result["period"]["previous_daily_avg"], 10.0)

    def test_previous_gap_is_not_reported_as_comparable(self):
        records = [rec(1, 100), rec(2, 90), rec(3, 80),
                   rec(5, 60), rec(6, 50), rec(7, 40), rec(8, 30)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 8),
            current_start="2026-11-07", current_end="2026-11-08",
            now=datetime.datetime(2026, 11, 8, 22))
        self.assertFalse(result["period"]["comparison_comparable"])
        self.assertIsNone(result["period"]["change_pct"])

    def test_multi_day_gap_is_not_treated_as_a_complete_single_day(self):
        records = [rec(1, 100), rec(3, 80)]
        result = generate_insights(
            records, today=datetime.date(2026, 11, 4),
            current_start="2026-11-03", current_end="2026-11-03",
            now=datetime.datetime(2026, 11, 4, 12))
        self.assertTrue(result["period"]["partial_period"])
        self.assertEqual(result["period"]["daily"][0]["observed_span_days"], 2)
        self.assertFalse(result["period"]["comparison_comparable"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
