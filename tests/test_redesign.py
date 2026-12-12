"""Regression cases for the room panel, settlement and data integrity."""

import datetime as dt
import json
import sqlite3
import unittest
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_core import CoreTestBase

from app.api import APIClient
from app.core import PowerCore
from app.decisions import (
    estimate_plan,
    for_month,
    reading_outdated,
    reading_status,
    split_payments,
)
from app.imports import read_balances
from app.query_history import load_history
from app.reports import generate_report
from app.snapshots import verify_backup

NOW = dt.datetime(2026, 12, 12, 12)


def reading():
    return SimpleNamespace(
        current=50,
        daily_avg=10,
        days_left=5,
        price_per_kwh=0.63,
        last_update_time=NOW,
        monthly_budget=150,
        budget_pct=15,
        effective_avg_note="近7天在校期间",
    )


class DecisionTests(unittest.TestCase):
    def test_only_verified_payments_are_split(self):
        result = split_payments([{"amount_yuan": 100}, {"amount_kwh": 200, "amount_yuan": None}], 3)
        self.assertEqual(result.parts, (3334, 3333, 3333))
        self.assertEqual(result.total, 10000)
        self.assertEqual(result.unpriced, 1)
        self.assertIn("未计入", result.text("1-101", "本月"))

    def test_cents_are_conserved_for_all_room_sizes(self):
        for members in range(1, 31):
            for paid in (0.01, 0.47, 5.99, 49.50, 129.98):
                result = split_payments([dict(amount_yuan=paid)], members)
                self.assertEqual(sum(result.parts), round(paid * 100))
                self.assertEqual(len(result.parts), members)
                self.assertLessEqual(max(result.parts) - min(result.parts), 1)

    def test_missing_payment_is_not_zero(self):
        result = split_payments([{"amount_kwh": 5}], 4)
        self.assertEqual(result.paid_count, 0)
        self.assertNotIn("¥", result.breakdown)

    def test_months_do_not_mix_across_years(self):
        items = [dict(time=f"{year}-01-12", amount_yuan=year) for year in (2025, 2026)]
        self.assertEqual(for_month(items, "2026-01"), items[1:])
        self.assertEqual(for_month(items, "全部"), items)

    def test_simulation_does_not_mutate_actual_rate(self):
        value = reading()
        a, b = (estimate_plan(value, 7, f, NOW) for f in (80, 120))
        self.assertEqual(a.price_gap, Decimal("3.78"))
        self.assertEqual(b.missing_kwh, 34)
        self.assertEqual(value.daily_avg, 10)
        self.assertEqual(estimate_plan(value, 3, 100, NOW).price_gap, 0)

    def test_missing_or_invalid_time_hides_simulation(self):
        for when in (NOW - dt.timedelta(days=3), NOW + dt.timedelta(hours=1), None):
            rec = reading()
            rec.last_update_time = when
            self.assertTrue(reading_outdated(when, NOW))
            self.assertIsNone(estimate_plan(rec, 14, now=NOW))
            self.assertEqual(reading_status(rec, {}, NOW)[0], "待核实")

    def test_no_rate_no_days(self):
        rec = reading()
        rec.daily_avg = None
        rec.days_left = None
        self.assertIsNone(estimate_plan(rec, 30, now=NOW))
        self.assertEqual(reading_status(rec, {}, NOW)[0], "待估算")

    def test_low_power_takes_priority_over_budget(self):
        rec = reading()
        rec.current = 15
        rec.budget_pct = 150
        self.assertEqual(reading_status(rec, {}, NOW)[2], "danger")

    def test_api_rejects_booleans_and_non_object_payloads(self):
        client = APIClient("https://example.invalid")
        for data in ([], None, dict(data={"resamp": True}), dict(data=["resamp"])):
            response = Mock(status_code=200, encoding="utf8")
            response.json.return_value = data
            with patch.object(client.session, "post", return_value=response):
                self.assertFalse(client.fetch_power_balance_with_time("1", "101")[0])


class WorkspaceTests(CoreTestBase):
    def test_external_correction_with_same_id_and_time_refreshes_dashboard(self):
        self.seed_daily(days=5)
        core = PowerCore()
        previous = core.analyze().current
        db = sqlite3.connect(self.store.db_file)
        try:
            db.execute("UPDATE records SET balance=42 WHERE id=(SELECT max(id) FROM records)")
            db.commit()
        finally:
            db.close()
        self.assertNotEqual(previous, 42)
        self.assertTrue(core.refresh_from_disk())
        self.assertEqual(core.analyze().current, 42)

    def test_import_ignores_invalid_balance_and_blank_lines(self):
        path = Path(self.tmp) / "input.csv"
        path.write_text(
            "\n时间,余额\n2026-11-01,NaN\n2026-11-02,inf\n2026-11-03,-1\n2026-11-04,0\n",
            encoding="utf-8-sig",
        )
        rows, bad = read_balances(path)
        self.assertEqual(bad, 3)
        self.assertEqual([x["balance"] for x in rows], [0])
        c = PowerCore()
        self.assertTrue(c.import_csv(path)[0])
        self.assertTrue(c.import_csv(path)[0])
        self.assertEqual(len(c.data[c.current_room]), 1)

    def test_invalid_encoding_returns_a_useful_error(self):
        path = Path(self.tmp) / "input.csv"
        path.write_bytes(b"\xff\xff")
        ok, note = PowerCore().import_csv(path)
        self.assertFalse(ok)
        self.assertIn("UTF-8", note)

    def test_invalid_room_is_not_persisted(self):
        core = PowerCore()
        self.assertFalse(core.add_room("a-1")[0])
        self.assertNotIn("a-1", core.list_rooms())

    def test_tiny_amounts_cannot_be_rounded_to_zero_on_disk(self):
        self.store.add_room("1-101")
        for kwh, paid in ((0.001, 10), (5, 0.001)):
            self.assertFalse(self.store.add_recharge("1-101", kwh, amount_yuan=paid)[0])
        self.assertFalse(self.store.list_recharges("1-101"))

    def test_invalid_history_rows_do_not_break_page(self):
        path = Path(self.tmp) / "history.json"
        path.write_text('[null,42,[],{"success":true}]')
        self.assertEqual(load_history(path), [{"success": True}])

    def test_snapshot_with_invalid_manifest_does_not_crash(self):
        self.seed_daily(days=3)
        path = self.store.create_backup(self.backup_dir)
        Path(path).with_suffix(".manifest.json").write_text("[]")
        self.assertFalse(verify_backup(path)[0])

    def test_reversed_snapshot_roles_are_rejected(self):
        self.seed_daily(days=3)
        path = self.store.create_backup(self.backup_dir)
        manifest = Path(path).with_suffix(".manifest.json")
        obj = json.loads(manifest.read_text("utf8"))
        files = obj["files"]
        files["data.db"], files["data.json"] = files["data.json"], files["data.db"]
        manifest.write_text(json.dumps(obj))
        self.assertFalse(verify_backup(path)[0])

    def test_manual_backup_preserves_recent_extras(self):
        self.seed_daily(days=3)
        with patch.object(self.store, "prune_backups") as prune:
            self.assertTrue(PowerCore().backup_now()[0])
            prune.assert_not_called()

    def test_report_is_offline_and_includes_timing_and_cost(self):
        self.seed_daily(days=10)
        core = PowerCore()
        ok, path = generate_report("1-101", core.data["1-101"], 0.63, 150, "weekly")
        self.assertTrue(ok, path)
        html = Path(path).read_text("utf8")
        self.assertIn("70.00 度 (¥44.10)", html)
        self.assertIn("相邻日读数", html)
        self.assertNotIn("https://", html)
        ET.fromstring(html[html.index("<svg") : html.index("</svg>") + 6])
