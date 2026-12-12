# -*- coding: utf-8 -*-
"""预测器测试：重点覆盖"趋势不可用"时的数值陷阱

背景：ARIMA/线性回归对含充值跳变或长期空置的序列会拟合出≈0 的斜率，
原实现用 余额/斜率 求天数会得到天文数字（截断成 999 天）却仍报高置信度。
运行：python -m unittest discover -s tests -v
"""

import datetime
import os
import sys
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

from app.predictor import PowerPredictor                      # noqa: E402


def series(days, start, per_day, recharge_at=None, recharge_amount=0.0,
           skip_every_other=False):
    """构造每日记录；recharge_at 之后余额整体抬高（模拟充值）"""
    recs = []
    base = datetime.datetime.now() - datetime.timedelta(days=days)
    for i in range(days):
        if skip_every_other and i % 2:
            continue
        balance = start - per_day * i
        if recharge_at is not None and i >= recharge_at:
            balance += recharge_amount
        recs.append({
            "time": (base + datetime.timedelta(days=i)).strftime("%Y-%m-%d 12:00:00"),
            "balance": round(balance, 2),
        })
    return recs


class TestTrendGuard(unittest.TestCase):
    def setUp(self):
        self.predictor = PowerPredictor()

    def test_flat_series_never_uses_trend_engine(self):
        """只有充值、没有消耗的序列：不能给出 ARIMA/回归 的天数"""
        recs = series(40, start=500.0, per_day=0.0,
                      recharge_at=20, recharge_amount=100.0)
        result = self.predictor.predict_days_left(recs, 600.0, 0.67)
        self.assertNotIn(result["engine"], ("ARIMA", "LinearRegression"))
        self.assertIsNone(result["days_left"])

    def test_steady_decline_gives_sane_days(self):
        recs = series(40, start=500.0, per_day=10.0)
        balance = recs[-1]["balance"]
        result = self.predictor.predict_days_left(recs, balance, 0.67)
        self.assertGreater(result["days_left"], 1)
        self.assertLess(result["days_left"], 200)
        # 日均 10 度、余额 110 度 → 约 11 天
        self.assertAlmostEqual(result["days_left"], balance / 10.0, delta=8)

    def test_recharge_jump_does_not_blow_up(self):
        """序列中段充值抬高余额（常见诱因）时，仍要给出可信天数"""
        recs = series(45, start=300.0, per_day=8.0,
                      recharge_at=30, recharge_amount=600.0)
        balance = recs[-1]["balance"]
        result = self.predictor.predict_days_left(recs, balance, 0.67)
        self.assertLess(result["days_left"], 999)
        self.assertGreater(result["days_left"], 0)

    def test_sparse_history_falls_back(self):
        """记录稀疏（隔天一条）也不应崩"""
        recs = series(40, start=400.0, per_day=6.0, skip_every_other=True)
        result = self.predictor.predict_days_left(recs, recs[-1]["balance"], 0.67)
        self.assertGreater(result["days_left"], 0)
        self.assertLessEqual(result["days_left"], 999)

    def test_few_records_uses_simple_average(self):
        """少于 10 条时不启用趋势引擎，退化为简单平均"""
        recs = series(4, start=100.0, per_day=5.0)
        result = self.predictor.predict_days_left(recs, 85.0, 0.67)
        self.assertEqual(result["engine"], "SimpleAverage")
        self.assertGreater(result["days_left"], 0)

    def test_single_record_is_pure_fallback(self):
        result = self.predictor.predict_days_left(
            [{"time": "2026-09-10 12:00:00", "balance": 50.0}], 50.0, 0.67)
        self.assertEqual(result["engine"], "Fallback")
        self.assertIsNone(result["days_left"])
        self.assertEqual(result["confidence"], 0.0)

    def test_result_shape_is_stable(self):
        recs = series(30, start=400.0, per_day=9.0)
        result = self.predictor.predict_days_left(recs, recs[-1]["balance"], 0.67)
        for key in ("days_left", "engine", "confidence", "forecast_data",
                    "daily_avg_kwh", "est_monthly_kwh", "est_monthly_cost",
                    "est_14d_kwh", "est_14d_cost"):
            self.assertIn(key, result)
        self.assertGreater(result["est_monthly_kwh"], 0)
        self.assertAlmostEqual(result["est_monthly_cost"],
                               round(result["est_monthly_kwh"] * 0.67, 1), delta=0.2)

    def test_cache_returns_same_object(self):
        recs = series(30, start=400.0, per_day=9.0)
        first = self.predictor.predict_days_left(recs, recs[-1]["balance"], 0.67)
        again = self.predictor.predict_days_left(recs, recs[-1]["balance"], 0.67)
        self.assertIs(first, again)
        self.predictor.clear_cache()
        self.assertIsNot(
            self.predictor.predict_days_left(recs, recs[-1]["balance"], 0.67), first)


if __name__ == "__main__":
    unittest.main(verbosity=2)
