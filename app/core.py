"""核心业务引擎 PowerCore：数据、查询、分析、预测，与 UI 解耦"""

import datetime
import logging
import os
import threading
from typing import Optional

from .constants import (RECHARGE_THRESHOLD, PREDICTION_DAYS_AHEAD,
                        CACHE_TIMEOUT_SECONDS,
                        DEFAULT_PRICE_PER_KWH, DEFAULT_MONTHLY_BUDGET,
                        DEFAULT_CHART_TYPE, DEFAULT_NOTIFY_ENABLED,
                        COLOR_RISK_UNKNOWN)
from .storage import config_manager, data_manager
from .timeutils import time_utils
from .utils import room_utils, file_utils
from .api import APIClient
from . import service
from .analysis import (Observations, CostCalculator, ConsumptionAnalyzer, export_excel,
                       parse_holiday_intervals,
                       is_holiday_date, rate_estimate, calendar_day_gap,
                       suspected_recharges)
from .notify import send_notification
from .models import AnalysisResult

logger = logging.getLogger(__name__)

# 两天的有效跨度才启动估算。更短窗口缺少证据时再回看长期记录。
RECENT_WINDOW_DAYS = 30
MIN_RATE_EVIDENCE_DAYS = 2


class PowerCore:
    """核心数据引擎"""

    def __init__(self):
        self.config = config_manager.load()
        self.data = data_manager.load() or {}
        self._data_revision = data_manager.revision
        self.current_room = self.config.get("default_room", "1-101")
        if self.data and self.current_room not in self.data:
            self.current_room = next(iter(self.data), self.current_room)
        self.api_client = APIClient(str(self.config.get("api_url") or ""))
        self._cache: dict = {}
        self._fetch_lock = threading.Lock()
        self.last_query_info = {"status": "init", "message": ""}
        self._holiday_intervals = parse_holiday_intervals(
            self.config.get("school_calendar", []))

    # ── 配置属性 ──
    @property
    def price_per_kwh(self) -> float:
        return float(self.config.get("price_per_kwh", DEFAULT_PRICE_PER_KWH))

    @property
    def monthly_budget(self) -> float:
        return float(self.config.get("monthly_budget", DEFAULT_MONTHLY_BUDGET))

    @property
    def chart_type(self) -> str:
        return str(self.config.get("chart_type", DEFAULT_CHART_TYPE))

    @property
    def notify_enabled(self) -> bool:
        return bool(self.config.get("notify_enabled", DEFAULT_NOTIFY_ENABLED))

    def reload_config(self):
        """设置面板保存后重载配置"""
        self.config = config_manager.load()
        self.api_client = APIClient(str(self.config.get("api_url") or ""))
        self._holiday_intervals = parse_holiday_intervals(
            self.config.get("school_calendar", []))
        self._cache.clear()

    def _reload_data(self) -> bool:
        """按需刷新内存数据；仅在内容版本变化时清除分析/预测缓存。"""
        latest = data_manager.load_if_stale()
        revision = data_manager.revision
        changed = revision != self._data_revision
        self.data = latest
        if changed:
            self._data_revision = revision
            self._cache.clear()
        return changed

    def refresh_from_disk(self) -> bool:
        """后台任务写了新数据时重载；返回是否真的发生了变化"""
        if data_manager.revision != self._data_revision:
            return self._reload_data()
        if not data_manager.has_external_changes():
            return False
        return self._reload_data()

    def set_chart_type(self, value: str):
        self.config["chart_type"] = value
        config_manager.set("chart_type", value)

    # ── 人均分摊 ──
    def room_members(self, room_id: str = None) -> int:
        room = room_id or self.current_room
        members = self.config.get("room_members", {}) or {}
        n = int(members.get(room, 4))
        return max(1, n)

    def set_room_members(self, room_id: str, n: int) -> bool:
        members = dict(self.config.get("room_members", {}) or {})
        members[room_id] = max(1, int(n))
        self.config["room_members"] = members
        saved = config_manager.set("room_members", members)
        if saved:
            self._cache.clear()
        return saved

    @property
    def theme_mode(self) -> str:
        return str(self.config.get("theme_mode", "dark"))

    @property
    def auto_query_interval_hours(self) -> float:
        try:
            return max(0.0, float(self.config.get("auto_query_interval_hours", 0)))
        except (TypeError, ValueError):
            return 0.0

    @property
    def webhook_cfg(self) -> dict:
        return self.config.get("notify_webhook", {}) or {}

    @property
    def minimize_to_tray(self) -> bool:
        return bool(self.config.get("minimize_to_tray", False))

    # ── 房间管理 ──
    def switch_room(self, room_id: str) -> bool:
        if not room_utils.is_valid_room_id(room_id):
            return False
        self.current_room = room_id
        self.config["default_room"] = room_id
        config_manager.set("default_room", room_id)
        self._cache.clear()
        return True

    def list_rooms(self) -> list:
        self._reload_data()
        return data_manager.list_rooms()

    def add_room(self, room_id: str) -> tuple:
        room_id = room_utils.normalize_room_id(room_id)
        if not room_utils.is_valid_room_id(room_id):
            return False, "请按 楼栋-房号 填写，例如 1-101"
        result = data_manager.add_room(room_id)
        if result[0]:
            self._reload_data()
        return result

    def delete_room(self, room_id: str) -> tuple:
        result = data_manager.delete_room(room_id)
        if result[0]:
            self._reload_data()
        return result

    def get_room_overview(self) -> list:
        """全局概览：所有房间的余额/预估天数/人均/本月费用"""
        self._reload_data()
        overview = []
        for room_id, records in sorted(self.data.items()):
            if not records:
                continue
            last = records[-1]
            balance = float(last.get("balance", 0))
            daily_avg, _, _ = self._usage_rate(records)
            days_left = balance / daily_avg if daily_avg else None
            parsed = time_utils.parse_flexible_time(last.get("time"))
            stale = (datetime.datetime.now() - parsed).days if parsed else -1
            members = self.room_members(room_id)
            ms = CostCalculator.monthly_summary(records, self.price_per_kwh, 1)
            month_cost = ms[0]["cost"] if ms else 0.0
            overview.append({
                "room": room_id,
                "balance": balance,
                "days_left": days_left,
                "cost_val": CostCalculator.kwh_to_cost(balance, self.price_per_kwh),
                "risk_color": room_utils.get_risk_color(days_left) if days_left is not None else COLOR_RISK_UNKNOWN,
                "latest_time": last.get("time", "--"),
                "stale_days": stale,
                "time_source": last.get("time_source", "unknown"),
                "members": members,
                "month_cost": month_cost,
                "month_observed": bool(ms and ms[0]["observed_days"]),
                "per_person_cost": round(month_cost / members, 2),
                "daily_avg": daily_avg,
            })
        return overview

    def _recent_records(self, records: list, window_days: int = RECENT_WINDOW_DAYS) -> list:
        """近 N 天窗口内的记录（按时间过滤，解析失败的记录不参与）"""
        cutoff = datetime.datetime.now() - datetime.timedelta(days=window_days)
        return [r for r in records
                if (dt := time_utils.parse_flexible_time(r.get("time"))) and dt >= cutoff]

    def _usage_rate(self, records, observations=None):
        """Select a rate once for the dashboard, room comparison and reminders."""
        week = rate_estimate(self._recent_records(records, 7), self._holiday_intervals, max_gap=7)
        recent = rate_estimate(self._recent_records(records), self._holiday_intervals, max_gap=7)
        full = rate_estimate(observations or records, self._holiday_intervals, max_gap=7)
        categories = [("occupied", "在校期间")]
        if is_holiday_date(datetime.date.today(), self._holiday_intervals):
            categories.insert(0, ("holiday", "校历假期"))
        for key, label in categories:
            for estimate, window in ((week, "近7天"), (recent, "近30天"), (full, "历史")):
                rate = estimate[key + "_avg"]
                if estimate[key + "_days"] >= MIN_RATE_EVIDENCE_DAYS and rate is not None:
                    return rate or None, window + label, full
        return None, "有效观测不足", full

    # ── 在线查询 ──
    def fetch_online(self, room_id=None) -> tuple:
        """查询当前房间并落库；返回 (成功, 余额, 消息)"""
        with self._fetch_lock:
            return self._fetch_online_locked(room_id or self.current_room)

    def _fetch_online_locked(self, room_id) -> tuple:
        from .query_history import append_history
        result = service.fetch_room(self.api_client, room_id,
                                    store=data_manager)
        append_history(result, self.query_history_file, trigger="manual")
        if not result.success:
            self.last_query_info = {"status": result.query_status,
                                    "message": result.message}
            return False, 0, result.message

        self.last_query_info = {
            "status": result.query_status, "message": result.message,
            "write_action": result.write_action}
        self._reload_data()

        if self.notify_enabled and result.query_status in (
                "balance_changed", "initial_record"):
            self._maybe_notify(room_id, result.balance)

        return True, result.balance, result.message

    def fetch_all_rooms(self) -> tuple:
        """批量查询全部房间；返回 (成功数, 总数, 失败摘要)"""
        with self._fetch_lock:
            rooms = list(data_manager.list_rooms()) or [self.current_room]
            summary = service.fetch_rooms(self.api_client, rooms, store=data_manager,
                                          history_file=self.query_history_file,
                                          trigger="manual_all")
            self._reload_data()
            return summary.ok_count, summary.total, summary.failure_text()

    def _maybe_notify(self, room_id: str, balance: float):
        """低电量 / 预测告急时发送通知（桌面 + Webhook）"""
        rules = self.config.get("alert_rules", {})
        threshold = float(rules.get("low_power", {}).get("threshold", 20))
        webhook = self.webhook_cfg

        if balance <= threshold:
            cost = CostCalculator.kwh_to_cost(balance, self.price_per_kwh)
            send_notification(
                f"⚡ 低电量提醒 - {room_id}",
                f"余额: {balance:.1f}度 (约¥{cost:.2f})\n建议尽快充值！",
                webhook, self.config.get("notify_email"))
            return

        # 按预测剩余天数提醒
        pred_rule = rules.get("prediction", {})
        if pred_rule.get("enabled", True):
            try:
                days_limit = float(pred_rule.get("threshold_days", 3))
                records = data_manager.get_room_data(room_id)
                daily_avg, _, _ = self._usage_rate(records)
                if daily_avg:
                    pred_days = balance / daily_avg
                    if pred_days <= days_limit:
                        msg_tpl = pred_rule.get(
                            "message", "🔮 按当前用电速度，预计 {days} 天内用完电量")
                        send_notification(
                            f"🔮 电量告急 - {room_id}",
                            msg_tpl.replace("{days}", f"{pred_days:.1f}")
                            + f"\n当前余额: {balance:.1f}度",
                            webhook, self.config.get("notify_email"))
            except Exception as e:
                logger.warning("预测提醒失败: %s", e)

    # ── 分析 ──
    def analyze(self, use_cache: bool = True) -> Optional[AnalysisResult]:
        self._reload_data()
        records = data_manager.get_room_data(self.current_room)
        if not records:
            return None
        last_sig = f"{records[-1].get('time', '')}|{records[-1].get('fetched_at', '')}"
        ck = f"{self.current_room}_{len(records)}_{self.price_per_kwh}_{last_sig}"
        if use_cache and ck in self._cache:
            cached, ts = self._cache[ck]
            if ts.date() == datetime.date.today() and (datetime.datetime.now() - ts).total_seconds() < CACHE_TIMEOUT_SECONDS:
                return cached

        price = self.price_per_kwh
        budget = self.monthly_budget

        balances = [r["balance"] for r in records]
        times = [time_utils.parse_flexible_time(r["time"]) for r in records]
        current, last = balances[-1], records[-1]
        observations = Observations.from_records(records)
        daily_avg, avg_note, est_full = self._usage_rate(records, observations)
        days_left = current / daily_avg if daily_avg else None
        occupied_avg, holiday_avg = est_full["occupied_avg"], est_full["holiday_avg"]
        standby = est_full["unoccupied_avg"]
        standby_note = (f"含假期的观测跨度共 {est_full['unoccupied_days']} 天"
                        if standby is not None else "暂无假期观测")
        is_holiday_now = is_holiday_date(datetime.date.today(), self._holiday_intervals)

        # ── 充值账本 ──
        confirmed = data_manager.list_recharges(self.current_room)
        confirmed_total = round(sum(x["amount_kwh"] for x in confirmed), 1)
        total_recharge = confirmed_total if confirmed else 0.0
        paid_total = round(sum(x.get("amount_yuan") or 0 for x in confirmed), 2)

        risk_color = room_utils.get_risk_color(days_left) if days_left is not None else COLOR_RISK_UNKNOWN
        anomalies = self._anomalies(records)
        freshness = self._freshness(last.get("time", ""), last.get("time_source", "unknown"))

        current_cost = CostCalculator.kwh_to_cost(current, price)
        monthly_summary = CostCalculator.monthly_summary(observations, price, months=3)

        this_month = datetime.datetime.now().strftime("%Y-%m")
        month_cost = next((m["cost"] for m in monthly_summary
                           if m["month"] == this_month), 0.0)
        alerts = self._alerts(records, anomalies, daily_avg=daily_avg, month_cost=month_cost)
        budget_pct = (month_cost / budget * 100) if budget > 0 else 0

        # ── 人均分摊 ──
        members = self.room_members()
        per_person_cost = round(month_cost / members, 2)
        per_person_balance = round(current / members, 2)

        daily_history = ConsumptionAnalyzer.daily_breakdown(observations, days=0)
        cutoff = (datetime.date.today() - datetime.timedelta(days=29)).isoformat()
        daily_breakdown = [entry for entry in daily_history if entry["date"] >= cutoff]
        week_over_week = ConsumptionAnalyzer.week_over_week(observations)
        peak_offpeak = ConsumptionAnalyzer.peak_vs_offpeak(observations)

        forecast = None
        if daily_avg:
            forecast = [(times[-1] + datetime.timedelta(days=i), max(0.0, current - i * daily_avg))
                        for i in range(1, PREDICTION_DAYS_AHEAD + 1)]

        result = AnalysisResult(
            current=current, daily_avg=daily_avg, standby=standby,
            standby_note=standby_note,
            days_left=days_left, risk_color=risk_color,
            total_recharge=total_recharge,
            history_dates=times, history_vals=balances,
            forecast_data=forecast, prediction_engine="观测日均",
            prediction_confidence_note=avg_note if daily_avg else "数据不足，暂无法估算天数",
            last_update_time=last.get("time", ""),
            last_fetch_time=last.get("fetched_at") or "",
            data_freshness_text=freshness,
            time_source=last.get("time_source", "unknown"),
            query_status=last.get("query_status") or self.last_query_info.get("status", "unknown"),
            anomalies=anomalies, alerts=alerts,
            price_per_kwh=price, current_cost=current_cost,
            monthly_cost=month_cost, monthly_budget=budget,
            budget_pct=budget_pct, week_over_week=week_over_week,
            peak_offpeak=peak_offpeak, daily_breakdown=daily_breakdown,
            monthly_summary=monthly_summary,
            room_members=members, per_person_cost=per_person_cost,
            per_person_balance_kwh=per_person_balance,
            holiday_avg=holiday_avg, occupied_avg=occupied_avg,
            is_holiday_now=is_holiday_now, effective_avg_note=avg_note,
            confirmed_recharges=confirmed_total,
            confirmed_recharge_yuan=paid_total,
            recharge_unknown_payments=sum(x.get("amount_yuan") is None for x in confirmed),
            daily_history=daily_history,
        )
        self._cache[ck] = (result, datetime.datetime.now())
        return result

    @staticmethod
    def _freshness(last_time: str, time_source: str) -> str:
        p = time_utils.parse_flexible_time(last_time)
        if not p:
            return "更新时间未知"
        source = {"api_time": "学校更新时间", "local_time": "本地采样时间"}.get(time_source, "记录时间")
        return f"{source}  {last_time}  ·  {time_utils.format_ago(p)}"

    @staticmethod
    def _anomalies(records: list) -> list:
        out = []
        if len(records) < 2:
            return out
        for i in range(1, len(records)):
            prev, curr = records[i - 1], records[i]
            p_t = time_utils.parse_flexible_time(prev.get("time"))
            c_t = time_utils.parse_flexible_time(curr.get("time"))
            if not p_t or not c_t:
                continue
            if c_t < p_t:
                out.append(f"时间倒退: {curr.get('time')}")
            diff = float(curr.get("balance", 0)) - float(prev.get("balance", 0))
            gap_days = calendar_day_gap(p_t, c_t)
            # 跳变阈值要跟时间跨度挂钩：隔了 81 天掉 160 度是正常消耗，不是异常；
            # 秒级掉上百度的属于导入损坏（用 repair_data.py 清理）
            if abs(diff) > max(120.0, 100.0 * max(1, gap_days)):
                out.append(f"异常跳变: {prev.get('balance')} -> {curr.get('balance')}"
                           f"（{max(1, gap_days)}天）")
            if diff > RECHARGE_THRESHOLD:
                out.append(f"疑似充值: +{diff:.2f}度")
            if gap_days >= 7:
                out.append(f"跨天断层: {gap_days}天")
        seen = set()
        return [x for x in out if not (x in seen or seen.add(x))][:8]

    def _alerts(self, records: list, anomalies: list,
                daily_avg: float = None, month_cost: float = 0.0) -> list:
        alerts = []
        if not records:
            return alerts
        last = records[-1]
        balance = float(last.get("balance", 0))
        rules = self.config.get("alert_rules", {})
        lp = rules.get("low_power", {})
        if balance <= float(lp.get("threshold", 20)):
            alerts.append(lp.get("message", "⚠️ 电量不足"))
        hc = rules.get("high_consumption", {})
        hc_th = float(hc.get("threshold", 15) or 0)
        if daily_avg is not None and 0 < hc_th < daily_avg:
            alerts.append(f"{hc.get('message', '📈 用电量异常偏高')}"
                          f" ({daily_avg:.1f}度/天 > 阈值{hc_th:g})")
        p = time_utils.parse_flexible_time(last.get("time"))
        if p and (datetime.datetime.now() - p).days >= 3:
            alerts.append(f"🕘 数据已{(datetime.datetime.now() - p).days}天未更新")
        budget_rule = rules.get("over_budget", {})
        budget = self.monthly_budget
        pct = month_cost / budget * 100 if budget > 0 else 0
        th = float(budget_rule.get("threshold_pct", 80))
        if pct >= th:
            msg_tpl = budget_rule.get("message", "💰 本月电费已使用 {pct}%")
            alerts.append(msg_tpl.replace("{pct}", f"{pct:.0f}"))
        if anomalies:
            alerts.append(f"📉 检测到{len(anomalies)}条异常")
        return alerts

    # ── 数据导入导出 ──
    def import_legacy(self) -> tuple:
        log_path = os.path.join(file_utils.get_script_directory(), "power_monitor.log")
        if not os.path.exists(log_path):
            return False, "未找到旧版日志"
        try:
            items = file_utils.import_from_log(log_path, self.current_room)
            if not items:
                return False, "日志中未找到匹配记录"
            existing = {r["time"] for r in data_manager.get_room_data(self.current_room)}
            batch = [x for x in items if x["time"] not in existing]
            if batch:
                n = data_manager.add_records_batch(self.current_room, batch)
                self._reload_data()
                return True, f"成功导入 {n} 条记录"
            return True, "未发现新数据"
        except Exception as e:
            return False, f"导入失败: {e}"

    def export_csv(self) -> tuple:
        name = f"export_{self.current_room}_{datetime.datetime.now():%Y%m%d_%H%M%S}.csv"
        path = os.path.join(file_utils.get_export_directory(), name)
        return data_manager.export_room_csv(self.current_room, path)

    def export_excel(self) -> tuple:
        records = data_manager.get_room_data(self.current_room)
        if not records:
            return False, "无数据可导出"
        name = f"report_{self.current_room}_{datetime.datetime.now():%Y%m%d_%H%M%S}.xlsx"
        path = os.path.join(file_utils.get_export_directory(), name)
        try:
            return export_excel(self.current_room, records, path, self.price_per_kwh)
        except OSError as error:
            return False,f"无法保存 Excel 文件，请检查文件是否被占用。{error}"

    def restore_backup(self, json_path=None) -> tuple:
        return self.restore_backup_from(json_path)

    def restore_backup_from(self, json_path: str = None) -> tuple:
        backup_dir = service.default_backup_dir()
        result = (data_manager.restore_backup(json_path, backup_dir) if json_path
                  else data_manager.restore_latest_backup(backup_dir))
        if result[0]:
            self._reload_data()
        return result

    def list_backups(self) -> list:
        return data_manager.list_backups(service.default_backup_dir())

    def verify_backup(self, json_path: str) -> tuple:
        return data_manager.verify_backup(json_path)

    @property
    def query_history_file(self) -> str:
        return os.path.join(os.path.dirname(data_manager.data_file), "query_history.json")

    def last_successful_query(self, room_id):
        from .query_history import load_history
        return next((entry["time"] for entry in reversed(load_history(self.query_history_file))
                     if entry.get("room_id") == room_id and entry.get("success") and entry.get("time")), "")

    def auto_backup(self) -> Optional[str]:
        """按配置间隔自动备份（auto_backup_days，未配置时每天一次），轮换保留最近 30 份"""
        return service.maybe_auto_backup(self.config)

    def backup_now(self) -> tuple:
        """立即创建一份备份；返回 (成功, 路径或原因)"""
        backup_dir = service.default_backup_dir()
        path = data_manager.create_backup(backup_dir)
        if not path:
            return False, "暂无可备份的数据文件"
        # Rotation belongs to daily maintenance, which honors the configured age.
        return True, path

    def backup_status(self) -> dict:
        """备份现状（最近备份时间与份数）"""
        return data_manager.backup_status(service.default_backup_dir())

    # ── 充值账本 ──
    def list_recharges(self) -> list:
        return data_manager.list_recharges(self.current_room)

    def add_recharge(self, amount_kwh: float, time_str: str = None,
                     note: str = "", amount_yuan: float = None) -> tuple:
        ok, msg = data_manager.add_recharge(
            self.current_room, amount_kwh, time_str, note, amount_yuan=amount_yuan)
        if ok:
            self._reload_data()
        return ok, msg

    def update_recharge(self, time_str: str, *, amount_yuan: float,
                        note: str = None) -> tuple:
        ok, msg = data_manager.update_recharge(
            self.current_room, time_str, amount_yuan=amount_yuan, note=note)
        if ok:
            self._reload_data()
        return ok, msg

    def delete_recharge(self, time_str: str) -> tuple:
        ok, msg = data_manager.delete_recharge(self.current_room, time_str)
        if ok:
            self._reload_data()
        return ok, msg

    def suspected_recharges_for_room(self, room_id: str = None) -> list:
        """自动检测的疑似充值（供用户确认），排除已入账本的"""
        room = room_id or self.current_room
        records = data_manager.get_room_data(room)
        suspected = suspected_recharges(records)
        confirmed_times = {x["time"] for x in data_manager.list_recharges(room)}
        return [x for x in suspected if x["time"] not in confirmed_times]

    def import_csv(self, csv_path: str) -> tuple:
        """从 CSV 补录记录（列: time,balance，可含表头）"""
        from .imports import read_balances
        try:
            items, invalid = read_balances(csv_path)
            if not items:
                return False, "没有有效读数，请检查日期和余额两列"
            n = data_manager.add_records_batch(self.current_room, items)
            self._reload_data()
            return True, f"导入 {n} 条，跳过 {len(items)-n} 条重复、{invalid} 条无效记录"
        except (OSError, ValueError) as exc:
            return False, f"无法导入 CSV，{exc}"

    def generate_report(self, period: str) -> tuple:
        from .reports import generate_report
        room = self.current_room
        return generate_report(room, data_manager.get_room_data(room), self.price_per_kwh,
                               self.monthly_budget, period)
