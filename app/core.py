"""核心业务引擎 PowerCore：数据、查询、分析、预测，与 UI 解耦"""

import datetime
import logging
import os
from typing import Optional

from .constants import (RECHARGE_THRESHOLD, ANALYSIS_HISTORY_LIMIT,
                        CACHE_TIMEOUT_SECONDS, MIN_DATA_POINTS_FOR_PREDICTION,
                        DEFAULT_PRICE_PER_KWH, DEFAULT_MONTHLY_BUDGET,
                        DEFAULT_CHART_TYPE, DEFAULT_NOTIFY_ENABLED,
                        FALLBACK_DAILY_KWH)
from .storage import config_manager, data_manager
from .timeutils import time_utils
from .utils import room_utils, file_utils
from .api import APIClient
from . import service
from .analysis import (CostCalculator, ConsumptionAnalyzer, export_excel,
                       daily_last_balance, parse_holiday_intervals,
                       is_holiday_date, rate_estimate, calendar_day_gap,
                       suspected_recharges)
from .notify import send_notification
from .predictor import PowerPredictor
from .models import AnalysisResult

logger = logging.getLogger(__name__)

# "可用天数"采用的日均：优先近 30 天窗口，且要求至少有这么多个"在住日"证据，
# 否则退回全历史口径（避免用一两天的新数据下结论）
RECENT_WINDOW_DAYS = 30
MIN_RATE_EVIDENCE_DAYS = 2


class PowerCore:
    """核心数据引擎"""

    def __init__(self):
        self.config = config_manager.load()
        self.data = data_manager.load() or {}
        self.current_room = self.config.get("default_room", "1-101")
        if self.data and self.current_room not in self.data:
            self.current_room = next(iter(self.data), self.current_room)
        self.api_client = APIClient(str(self.config.get("api_url") or ""))
        self.predictor = PowerPredictor()
        self._cache: dict = {}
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

    def _reload_data(self):
        """按需刷新内存数据（指纹未变时零成本）并清除分析缓存"""
        self.data = data_manager.load_if_stale()
        self._cache.clear()

    def refresh_from_disk(self) -> bool:
        """后台任务写了新数据时重载；返回是否真的发生了变化"""
        if not data_manager.has_external_changes():
            return False
        self._reload_data()
        return True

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
        return config_manager.set("room_members", members)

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
        self.predictor.clear_cache()
        return True

    def list_rooms(self) -> list:
        self._reload_data()
        return data_manager.list_rooms()

    def add_room(self, room_id: str) -> tuple:
        return data_manager.add_room(room_id)

    def delete_room(self, room_id: str) -> tuple:
        return data_manager.delete_room(room_id)

    def get_room_overview(self) -> list:
        """全局概览：所有房间的余额/预估天数/人均/本月费用"""
        self._reload_data()
        overview = []
        for room_id, records in sorted(self.data.items()):
            if not records:
                continue
            last = records[-1]
            balance = float(last.get("balance", 0))
            daily_avg = self._quick_daily_avg(records)
            days_left = round(balance / daily_avg, 1) if daily_avg > 0 else 999.0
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
                "risk_color": room_utils.get_risk_color(days_left),
                "latest_time": last.get("time", "--"),
                "stale_days": stale,
                "time_source": last.get("time_source", "unknown"),
                "members": members,
                "month_cost": month_cost,
                "per_person_cost": round(month_cost / members, 2),
                "daily_avg": daily_avg,
            })
        return overview

    def _recent_records(self, records: list, window_days: int = RECENT_WINDOW_DAYS) -> list:
        """近 N 天窗口内的记录（按时间过滤，解析失败的记录不参与）"""
        cutoff = datetime.datetime.now() - datetime.timedelta(days=window_days)
        return [r for r in records
                if (dt := time_utils.parse_flexible_time(r.get("time"))) and dt >= cutoff]

    def _quick_daily_avg(self, records: list) -> float:
        """概览用近期日均：近 30 天窗口 + 充值感知，与主卡片同一口径"""
        if len(records) < 2:
            return FALLBACK_DAILY_KWH
        est = rate_estimate(self._recent_records(records), self._holiday_intervals)
        if est["occupied_avg"] and est["occupied_days"] >= MIN_RATE_EVIDENCE_DAYS:
            return est["occupied_avg"]
        est_full = rate_estimate(records, self._holiday_intervals)
        return est_full["occupied_avg"] or FALLBACK_DAILY_KWH

    # ── 在线查询 ──
    def fetch_online(self) -> tuple:
        """查询当前房间并落库；返回 (成功, 余额, 消息)"""
        result = service.fetch_room(self.api_client, self.current_room,
                                    store=data_manager)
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
            self._maybe_notify(result.balance, result.query_status)

        return True, result.balance, result.message

    def fetch_all_rooms(self) -> tuple:
        """批量查询全部房间；返回 (成功数, 总数, 失败摘要)"""
        rooms = list(data_manager.list_rooms()) or [self.current_room]
        summary = service.fetch_rooms(self.api_client, rooms, store=data_manager)
        self._reload_data()
        return summary.ok_count, summary.total, summary.failure_text()

    def _maybe_notify(self, balance: float, qs: str):
        """低电量 / 预测告急时发送通知（桌面 + Webhook）"""
        rules = self.config.get("alert_rules", {})
        threshold = float(rules.get("low_power", {}).get("threshold", 20))
        webhook = self.webhook_cfg

        if balance <= threshold:
            cost = CostCalculator.kwh_to_cost(balance, self.price_per_kwh)
            send_notification(
                f"⚡ 低电量提醒 - {self.current_room}",
                f"余额: {balance:.1f}度 (约¥{cost:.2f})\n建议尽快充值！",
                webhook, self.config.get("notify_email"))
            return

        # 按预测剩余天数提醒
        pred_rule = rules.get("prediction", {})
        if pred_rule.get("enabled", True):
            try:
                days_limit = float(pred_rule.get("threshold_days", 3))
                records = data_manager.get_room_data(self.current_room)
                if len(records) >= MIN_DATA_POINTS_FOR_PREDICTION:
                    pred = self.predictor.predict_days_left(
                        records, float(balance), self.price_per_kwh)
                    pred_days = pred.get("days_left", 999)
                    if pred_days <= days_limit:
                        msg_tpl = pred_rule.get(
                            "message", "🔮 按当前用电速度，预计 {days} 天内用完电量")
                        send_notification(
                            f"🔮 电量告急 - {self.current_room}",
                            msg_tpl.replace("{days}", f"{pred_days:.1f}")
                            + f"\n当前余额: {balance:.1f}度",
                            webhook, self.config.get("notify_email"))
            except Exception as e:
                logger.warning("预测提醒失败: %s", e)

    # ── 分析 ──
    def analyze(self, use_cache: bool = True) -> Optional[AnalysisResult]:
        records = data_manager.get_room_data(self.current_room)
        if not records:
            return None
        last_sig = f"{records[-1].get('time', '')}|{records[-1].get('fetched_at', '')}"
        ck = f"{self.current_room}_{len(records)}_{self.price_per_kwh}_{last_sig}"
        if use_cache and ck in self._cache:
            cached, ts = self._cache[ck]
            if ts and (datetime.datetime.now() - ts).total_seconds() < CACHE_TIMEOUT_SECONDS:
                return cached

        price = self.price_per_kwh
        budget = self.monthly_budget

        if len(records) < 2:
            result = self._single_record_analysis(records, price, budget)
            self._cache[ck] = (result, datetime.datetime.now())
            return result

        recent = records[-ANALYSIS_HISTORY_LIMIT:]
        balances = [r["balance"] for r in recent]
        times = [time_utils.parse_time(r["time"]) for r in recent]
        last = records[-1]

        base_daily_avg = self._daily_stats(recent)
        current = balances[-1]

        # ── 校历感知: 在住日/假期分口径日均 ──
        # 近期（30天）证据优先：长期历史里混着假期空置与采样稀疏的跨度，
        # 单看它会把"可用天数"算得过分乐观（曾出现 1-102 报 78 天、实际约 10 天）。
        est_full = rate_estimate(records, self._holiday_intervals)
        est_recent = rate_estimate(self._recent_records(records),
                                   self._holiday_intervals)
        occupied_avg, holiday_avg = est_full["occupied_avg"], est_full["holiday_avg"]
        recent_occ = (est_recent["occupied_avg"]
                      if est_recent["occupied_days"] >= MIN_RATE_EVIDENCE_DAYS else None)
        recent_hol = (est_recent["holiday_avg"]
                      if est_recent["holiday_days"] >= MIN_RATE_EVIDENCE_DAYS else None)
        # 空置基线（即"待机功耗"）：只认"基本全在假期"的跨度，也就是宿舍真没人的时段；
        # 不拿"有人住的日子里消耗最低的那天"充数——那不是待机，只是那天少开了空调
        standby = est_full["unoccupied_avg"]
        standby_note = ("按假期空置期实测 %d 天" % est_full["unoccupied_days"]
                        if standby is not None else "暂无空置期数据（放假后会自动测出）")
        is_holiday_now = is_holiday_date(
            datetime.date.today(), self._holiday_intervals)
        if is_holiday_now:
            daily_avg = (recent_hol or holiday_avg
                         or recent_occ or occupied_avg or base_daily_avg)
            avg_note = ("近30天假期日均" if recent_hol else
                        "假期日均" if holiday_avg else
                        "近30天在住日均" if recent_occ else
                        "在住日均(假期无数据)" if occupied_avg else "整体日均")
        else:
            daily_avg = recent_occ or occupied_avg or base_daily_avg
            avg_note = ("近30天在住日均" if recent_occ else
                        "在住日均" if occupied_avg else "整体日均")
        days_left = current / daily_avg if daily_avg > 0 else 999

        # ── 充值账本 ──
        confirmed = data_manager.list_recharges(self.current_room)
        confirmed_total = round(sum(x["amount_kwh"] for x in confirmed), 1)
        total_recharge = confirmed_total if confirmed else self._total_recharge(recent)

        risk_color = room_utils.get_risk_color(days_left)
        anomalies = self._anomalies(records)
        alerts = self._alerts(records, anomalies, daily_avg=daily_avg)
        freshness = self._freshness(last.get("time", ""), last.get("time_source", "unknown"))

        current_cost = CostCalculator.kwh_to_cost(current, price)
        monthly_summary = CostCalculator.monthly_summary(records, price, months=3)

        this_month = datetime.datetime.now().strftime("%Y-%m")
        month_cost = next((m["cost"] for m in monthly_summary
                           if m["month"] == this_month), 0.0)
        budget_pct = (month_cost / budget * 100) if budget > 0 else 0

        # ── 人均分摊 ──
        members = self.room_members()
        per_person_cost = round(month_cost / members, 2)
        per_person_balance = round(current / members, 2)

        daily_breakdown = ConsumptionAnalyzer.daily_breakdown(records, days=30)
        week_over_week = ConsumptionAnalyzer.week_over_week(records)
        peak_offpeak = ConsumptionAnalyzer.peak_vs_offpeak(records)

        predicted_days = engine = confidence = None
        forecast = None
        conf_note = ""
        est_monthly_kwh = est_monthly_cost = 0.0
        est_14d_kwh = est_14d_cost = 0.0
        daily_avg_kwh_pred = daily_avg

        # 预测数据口径: 非假期时剔除假期区间记录，避免假期零消耗拉低预测
        predict_records = records
        if not is_holiday_now and self._holiday_intervals:
            filtered = [r for r in records
                        if (p := time_utils.parse_flexible_time(r.get("time")))
                        and not is_holiday_date(p.date(), self._holiday_intervals)]
            if len(filtered) >= MIN_DATA_POINTS_FOR_PREDICTION:
                predict_records = filtered

        if len(predict_records) >= MIN_DATA_POINTS_FOR_PREDICTION:
            try:
                pred = self.predictor.predict_days_left(
                    predict_records, current, price)
                if pred:
                    predicted_days = pred.get("days_left")
                    engine = pred.get("engine")
                    confidence = pred.get("confidence")
                    forecast = pred.get("forecast_data")
                    conf_note = pred.get("confidence_note", "")
                    est_monthly_kwh = pred.get("est_monthly_kwh", 0)
                    est_monthly_cost = pred.get("est_monthly_cost", 0)
                    est_14d_kwh = pred.get("est_14d_kwh", 0)
                    est_14d_cost = pred.get("est_14d_cost", 0)
                    daily_avg_kwh_pred = pred.get("daily_avg_kwh", daily_avg)
            except Exception as e:
                conf_note = f"预测异常: {e}"

        result = AnalysisResult(
            current=current, daily_avg=daily_avg, standby=standby,
            standby_note=standby_note,
            days_left=days_left, risk_color=risk_color,
            total_recharge=total_recharge,
            history_dates=times, history_vals=balances,
            predicted_days=predicted_days, prediction_engine=engine,
            prediction_confidence=confidence, forecast_data=forecast,
            prediction_confidence_note=conf_note,
            last_update_time=last.get("time", ""),
            last_fetch_time=last.get("fetched_at", last.get("time", "")),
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
        )
        self._cache[ck] = (result, datetime.datetime.now())
        return result

    def _single_record_analysis(self, records, price, budget) -> AnalysisResult:
        last = records[-1]
        balance = float(last.get("balance", 0))
        fallback_days = balance / FALLBACK_DAILY_KWH if balance > 0 else 0.0
        members = self.room_members()
        return AnalysisResult(
            current=balance, daily_avg=FALLBACK_DAILY_KWH,
            standby=None, standby_note="数据不足，暂无法测空置基线",
            days_left=round(min(999.0, fallback_days), 1),
            risk_color=room_utils.get_risk_color(fallback_days),
            history_dates=[time_utils.parse_flexible_time(last.get("time"))],
            history_vals=[balance],
            prediction_confidence_note="数据不足，展示实时余额",
            last_update_time=last.get("time", ""),
            time_source=last.get("time_source", "unknown"),
            data_freshness_text=self._freshness(
                last.get("time", ""), last.get("time_source", "unknown")),
            query_status=last.get("query_status") or self.last_query_info.get("status", "unknown"),
            price_per_kwh=price,
            current_cost=CostCalculator.kwh_to_cost(balance, price),
            monthly_budget=budget,
            room_members=members,
            per_person_balance_kwh=round(balance / members, 2))

    @staticmethod
    def _daily_stats(records: list) -> tuple:
        """整体日均（兜底口径）：所有正向消耗跨度的加权平均，过滤充值日与异常跳变"""
        daily = daily_last_balance(records)
        days = sorted(daily.keys())
        if len(days) < 2:
            return FALLBACK_DAILY_KWH
        total, total_days = 0.0, 0
        for i in range(1, len(days)):
            prev, curr = daily[days[i - 1]][1], daily[days[i]][1]
            gap = calendar_day_gap(daily[days[i - 1]][0], daily[days[i]][0])
            diff = prev - curr
            if diff < -RECHARGE_THRESHOLD or diff > 100 * max(1, gap):
                continue
            if diff > 0:
                total += diff
                total_days += gap
        if total_days == 0:
            return FALLBACK_DAILY_KWH
        return round(total / total_days, 2)

    @staticmethod
    def _total_recharge(recent: list) -> float:
        return round(sum(x["amount_kwh"] for x in suspected_recharges(recent)), 1)

    @staticmethod
    def _freshness(last_time: str, time_source: str) -> str:
        p = time_utils.parse_flexible_time(last_time)
        if not p:
            return "更新时间未知"
        return f"网页时间: {last_time} ({time_utils.format_ago(p)}, {time_source})"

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
                daily_avg: float = None) -> list:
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
        month_cost = self._calc_month_cost(records)
        budget = self.monthly_budget
        pct = month_cost / budget * 100 if budget > 0 else 0
        th = float(budget_rule.get("threshold_pct", 80))
        if pct >= th:
            msg_tpl = budget_rule.get("message", "💰 本月电费已使用 {pct}%")
            alerts.append(msg_tpl.replace("{pct}", f"{pct:.0f}"))
        if anomalies:
            alerts.append(f"📉 检测到{len(anomalies)}条异常")
        return alerts

    def _calc_month_cost(self, records: list) -> float:
        ms = CostCalculator.monthly_summary(records, self.price_per_kwh, 1)
        return ms[0]["cost"] if ms else 0.0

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
        return export_excel(self.current_room, records, path, self.price_per_kwh)

    def restore_backup(self) -> tuple:
        return data_manager.restore_latest_backup(service.default_backup_dir())

    def auto_backup(self) -> Optional[str]:
        """按配置间隔自动备份（auto_backup_days，未配置时每天一次），轮换保留最近 30 份"""
        return service.maybe_auto_backup(self.config)

    def backup_now(self) -> tuple:
        """立即创建一份备份；返回 (成功, 路径或原因)"""
        backup_dir = service.default_backup_dir()
        path = data_manager.create_backup(backup_dir)
        if not path:
            return False, "暂无可备份的数据文件"
        data_manager.prune_backups(backup_dir)
        return True, path

    def backup_status(self) -> dict:
        """备份现状（最近备份时间与份数）"""
        return data_manager.backup_status(service.default_backup_dir())

    # ── 充值账本 ──
    def list_recharges(self) -> list:
        return data_manager.list_recharges(self.current_room)

    def add_recharge(self, amount_kwh: float, time_str: str = None,
                     note: str = "") -> tuple:
        ok, msg = data_manager.add_recharge(
            self.current_room, amount_kwh, time_str, note)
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
        try:
            import csv as csv_mod
            items = []
            with open(csv_path, "r", encoding="utf-8-sig") as f:
                reader = csv_mod.reader(f)
                rows = list(reader)
            if not rows:
                return False, "CSV 文件为空"
            header_skip = not rows[0][0].strip()[:4].replace("-", "").isdigit()
            for row in rows[1 if header_skip else 0:]:
                if len(row) < 2:
                    continue
                t = time_utils.normalize_time_str(row[0].strip())
                if not t:
                    continue
                try:
                    bal = float(row[1].strip())
                except (ValueError, IndexError):
                    continue
                items.append({"time": t, "balance": bal, "is_recharge": False,
                              "source": "csv_import", "time_source": "csv",
                              "query_status": "imported"})
            if not items:
                return False, "CSV 中未解析到有效记录"
            n = data_manager.add_records_batch(self.current_room, items)
            self._reload_data()
            return True, f"成功导入 {n} 条记录"
        except OSError as e:
            return False, f"读取 CSV 失败: {e}"

    def generate_report(self, period: str) -> tuple:
        """生成 HTML 周报/月报"""
        records = data_manager.get_room_data(self.current_room)
        if len(records) < 2:
            return False, "数据不足，无法生成报表"
        now = datetime.datetime.now()
        cutoff = now - datetime.timedelta(days=7 if period == "weekly" else 30)
        title = "近7天用电周报" if period == "weekly" else "近30天用电月报"
        recent = [r for r in records
                  if (p := time_utils.parse_flexible_time(r.get("time"))) and p >= cutoff]
        if len(recent) < 2:
            return False, "该周期内数据不足"
        balances = [float(r["balance"]) for r in recent]
        times = [time_utils.parse_flexible_time(r["time"]) for r in recent]
        valid = [(t, b) for t, b in zip(times, balances) if t is not None]
        if not valid:
            return False, "无有效时间数据"
        v_times, v_bal = zip(*valid)
        start_b, end_b = v_bal[0], v_bal[-1]
        consumed = max(0, start_b - end_b)
        days = max(1, (v_times[-1] - v_times[0]).days)
        daily = consumed / days
        cost_total = CostCalculator.kwh_to_cost(consumed, self.price_per_kwh)
        cost_daily = CostCalculator.kwh_to_cost(daily, self.price_per_kwh)

        name = f"report_{self.current_room}_{now:%Y%m%d_%H%M%S}.html"
        path = os.path.join(file_utils.get_export_directory(), name)
        html = _REPORT_TEMPLATE.format(
            title=title, room=self.current_room, now=now,
            price=self.price_per_kwh, start_b=start_b, end_b=end_b,
            consumed=consumed, cost_total=cost_total, daily=daily,
            cost_daily=cost_daily, days=days,
            start_date=v_times[0], end_date=v_times[-1])
        chart_html = _render_report_chart(v_times, v_bal, title)
        if chart_html:
            html += chart_html
        ms = CostCalculator.monthly_summary(recent, self.price_per_kwh, 1)
        if ms:
            mc = ms[0]
            pct = mc["cost"] / self.monthly_budget * 100 if self.monthly_budget > 0 else 0
            warn = "warn" if pct > 80 else ""
            html += f'<div class="s"><span class="l">本月电费</span><br>'
            html += f'<span class="v {warn}">¥{mc["cost"]:.2f} ({pct:.0f}%预算)</span></div>'
        html += "</body></html>"
        with open(path, "w", encoding="utf-8") as f:
            f.write(html)
        return True, path


def _render_report_chart(times, balances, title: str) -> str:
    """生成报表内嵌趋势图（base64 PNG），失败时返回空串不阻断报表"""
    try:
        import base64
        import io

        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib.font_manager import FontProperties

        cjk = FontProperties(family=["Microsoft YaHei", "SimHei", "sans-serif"])
        fig = Figure(figsize=(7.2, 2.8), dpi=110)
        FigureCanvasAgg(fig)
        ax = fig.add_subplot(111)
        fig.patch.set_facecolor("#1a1a1a")
        ax.set_facecolor("#1f1f1f")
        ax.plot(times, balances, color="#00d2d3", marker="o",
                markersize=2.5, linewidth=1.6)
        ax.fill_between(times, min(balances), balances, alpha=0.12,
                        color="#00d2d3")
        ax.set_title(f"{title} — 余额走势", fontproperties=cjk,
                     color="#eeeeee", fontsize=10)
        ax.tick_params(colors="#aaaaaa", labelsize=7)
        for lbl in ax.get_xticklabels() + ax.get_yticklabels():
            try:
                lbl.set_fontproperties(cjk)
            except Exception:
                pass
        ax.grid(True, color="#444444", linestyle=":", alpha=0.5)
        for spine in ax.spines.values():
            spine.set_color("#555555")
        if hasattr(fig, "autofmt_xdate"):
            fig.autofmt_xdate()
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor=fig.get_facecolor())
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return (f'<div style="text-align:center;margin:16px 0">'
                f'<img src="data:image/png;base64,{b64}" '
                f'style="max-width:100%;border-radius:8px" alt="trend"/></div>')
    except Exception as e:
        logger.warning("生成报表图表失败: %s", e)
        return ""


_REPORT_TEMPLATE = """<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:"Microsoft YaHei",sans-serif;background:#1a1a1a;color:#eee;padding:40px;max-width:700px;margin:auto}}
h1{{color:#00d2d3}}.s{{background:#2b2b2b;padding:16px;border-radius:8px;margin:8px 0}}
.l{{color:#aaa}}.v{{font-size:24px;font-weight:bold;color:#fff}}
.warn{{color:#f39c12}}.danger{{color:#e74c3c}}
</style></head><body><h1>{title} - {room}</h1>
<p>生成时间: {now:%Y-%m-%d %H:%M:%S} | 电费单价: ¥{price}/度</p>
<div class="s"><span class="l">期初余额</span><br><span class="v">{start_b:.2f} 度</span></div>
<div class="s"><span class="l">期末余额</span><br><span class="v">{end_b:.2f} 度</span></div>
<div class="s"><span class="l">总消耗</span><br><span class="v">{consumed:.2f} 度 (¥{cost_total:.2f})</span></div>
<div class="s"><span class="l">日均消耗</span><br><span class="v">{daily:.2f} 度/天 (¥{cost_daily:.2f}/天)</span></div>
<div class="s"><span class="l">统计周期</span><br><span class="v">{days}天 ({start_date:%Y-%m-%d} ~ {end_date:%Y-%m-%d})</span></div>
"""
