"""充值金额、充值日消耗和历史范围的回归测试；数据全部隔离。"""
import datetime
import math
import unittest
from types import SimpleNamespace

from test_core import CoreTestBase
from app.core import PowerCore
from app.analysis import daily_consumption, ConsumptionAnalyzer
from app.storage import DataManager
from app.main import CyberApp, ChartHover
from matplotlib.figure import Figure
from matplotlib.backends.backend_agg import FigureCanvasAgg


class TestRechargeDay(unittest.TestCase):
    def test_recharge_day_keeps_consumption_before_and_after_payment(self):
        records = [
            {"time": "2026-10-10 22:00:00", "balance": 68.90},
            {"time": "2026-10-11 21:35:47", "balance": 47.95},
            {"time": "2026-10-11 22:48:17", "balance": 682.87},
            {"time": "2026-10-11 23:50:00", "balance": 680.87},
        ]
        seq = daily_consumption(records)
        self.assertAlmostEqual(seq[-1][2], 22.95, places=2)

    def test_all_daily_bars_are_available(self):
        start = datetime.datetime.now() - datetime.timedelta(days=100)
        records = [{"time": (start + datetime.timedelta(days=i)).strftime("%Y-%m-%d %H:%M:%S"),
                    "balance": 1000 - i} for i in range(101)]
        self.assertEqual(len(ConsumptionAnalyzer.daily_breakdown(records, days=0)), 100)


class TestFullHistory(CoreTestBase):
    def test_all_range_retains_more_than_25_records(self):
        self.seed_daily(days=100, start=1500, per_day=3)
        self.assertEqual(len(PowerCore().analyze(False).history_vals), 100)

    def test_actual_payment_survives_reload_and_price_change(self):
        self.seed_daily(days=3)
        core = PowerCore()
        when = "2026-10-11 22:48:17"
        self.assertTrue(core.add_recharge(634.92, when, "用户确认", amount_yuan=400)[0])
        reloaded = DataManager(self.store.data_file)
        reloaded.load()
        self.assertEqual(reloaded.list_recharges(core.current_room)[0]["amount_yuan"], 400)
        self.cfg.set("price_per_kwh", 0.80)
        core.reload_config()
        self.assertEqual(core.analyze(False).confirmed_recharge_yuan, 400)

    def test_correction_updates_existing_payment_without_duplicate(self):
        self.seed_daily(days=3)
        core = PowerCore()
        when = "2026-10-11 22:48:17"
        core.add_recharge(634.92, when, "自动确认")
        self.assertTrue(core.update_recharge(when, amount_yuan=400)[0])
        self.assertEqual(len(core.list_recharges()), 1)
        self.assertEqual(core.list_recharges()[0]["amount_kwh"], 634.92)
        self.assertEqual(core.analyze(False).confirmed_recharge_yuan, 400)

    def test_external_payment_correction_invalidates_cache(self):
        self.seed_daily(days=3)
        core = PowerCore()
        when = "2026-10-11 22:48:17"
        core.add_recharge(634.92, when, "自动确认")
        core.analyze()
        other = DataManager(self.store.data_file)
        other.load()
        other.update_recharge(core.current_room, when, amount_yuan=400)
        self.assertTrue(core.refresh_from_disk())
        self.assertEqual(core.analyze().confirmed_recharge_yuan, 400)

    def test_nonfinite_recharge_rejected(self):
        for amount in (math.nan, math.inf):
            self.assertFalse(self.store.add_recharge("1-101", amount)[0])

    def test_single_balance_record_still_shows_payment_and_empty_metrics(self):
        self.store.add_record("1-101", 682.87, time_str="2026-10-11 22:48:17")
        core = PowerCore()
        core.add_recharge(634.92, "2026-10-11 22:48:17", amount_yuan=400)
        result = core.analyze(False)
        self.assertEqual(result.confirmed_recharge_yuan, 400)
        self.assertEqual(result.peak_offpeak["peak_avg"], 0)


class TestRangeSwitch(unittest.TestCase):
    def test_short_range_never_falls_back_to_all(self):
        now = datetime.datetime.now()
        dates = [now - datetime.timedelta(days=80), now]
        selected, values = CyberApp._filter_points(None, dates, [100, 50], 7)
        self.assertEqual(selected, [now])
        self.assertEqual(values, [50])

    def test_empty_room_range_switch_does_not_crash(self):
        app = SimpleNamespace(_last_result=None, _chart_range_days=0,
                              _draw_chart=lambda r: self.fail("Cannot plot None"))
        CyberApp.on_range_changed(app, "7天")
        self.assertEqual(app._chart_range_days, 7)

    def test_hover_is_reattached_after_chart_redraw(self):
        fig = Figure()
        ax = fig.add_subplot()
        hover = ChartHover(ax, FigureCanvasAgg(fig), {"tooltip_bg": "black", "text": "white"})
        ax.clear()
        hover.clear()
        self.assertIn(hover.annot, ax.texts)


if __name__ == "__main__":
    unittest.main()
