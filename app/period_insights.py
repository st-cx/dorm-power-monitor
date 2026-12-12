"""只读区间洞察；复用旧版分析口径，不依赖界面或数据库。"""

import datetime
from typing import Dict, Iterable, List, Optional

from .analysis import (consumption_intervals,
                       parse_holiday_intervals, rate_estimate)
from .timeutils import TimeUtils


def _date(value) -> Optional[datetime.date]:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    parsed = TimeUtils.parse_flexible_time(value)
    return parsed.date() if parsed else None


def filter_records(records: Iterable[Dict], start=None, end=None) -> List[Dict]:
    """包含起止日的本地日期筛选；无效范围返回空列表。"""
    start_date, end_date = _date(start), _date(end)
    if not start_date or not end_date or start_date > end_date:
        return []
    return [record for record in records or []
            if _date(record.get("time")) and start_date <= _date(record["time"]) <= end_date]


def _item(code, title, detail, level="info"):
    return {"code": code, "title": title, "detail": detail, "level": level}


def _period_rows(records, start, end, today):
    rows = []
    for opening, closing, balance, used in consumption_intervals(records):
        day = closing.date()
        if used < 0 or not start <= day <= min(end, today):
            continue
        gap = (day - opening.date()).days
        rows.append({"date": day.isoformat(), "kwh": round(used, 2), "balance_end": balance,
                     "partial": day == today, "observed_span_days": gap,
                     "within_period": opening.date() >= start - datetime.timedelta(days=1),
                     "elapsed_days": (closing - opening).total_seconds() / 86400})
    return rows


def _summary(rows):
    usable = [item for item in rows if item["within_period"]]
    adjacent = [item for item in usable if item["observed_span_days"] == 1]
    elapsed = sum(item["elapsed_days"] for item in adjacent)
    return (round(sum(item["kwh"] for item in usable), 2),
            round(sum(item["kwh"] for item in adjacent) / elapsed, 2) if elapsed else None)


class UsageInsightAnalyzer:
    """区间分析器；不把不完整周期直接与完整周期比较。"""

    def build(self, records, today, start, end, school_calendar=None, now=None,
              price_per_kwh=0.58, previous_records=None, previous_start=None,
              previous_end=None):
        start_date, end_date = _date(start), _date(end)
        if not start_date or not end_date or start_date > end_date:
            return {"status": "invalid_range", "period": {}, "insights": [
                _item("invalid_range", "日期范围无效", "请选择有效的开始和结束日期。", "warning")]}
        all_records = list(records or [])
        daily = _period_rows(all_records, start_date, end_date, today)
        span_days = (end_date - start_date).days + 1
        observed_days = max(0, (min(end_date, today) - start_date).days + 1)
        previous_end = _date(previous_end) or start_date - datetime.timedelta(days=1)
        previous_start = _date(previous_start) or previous_end - datetime.timedelta(days=span_days - 1)
        history = all_records if previous_records is None else previous_records
        previous = _period_rows(history, previous_start, previous_end, today)
        current_kwh, current_avg = _summary(daily)
        previous_kwh, previous_avg = _summary(previous)
        def missing(rows, start, length):
            observed = {item["date"] for item in rows if item["observed_span_days"] == 1}
            dates = (start + datetime.timedelta(days=i) for i in range(length))
            return [day.isoformat() for day in dates if day.isoformat() not in observed]
        missing_dates = missing(daily, start_date, observed_days)
        previous_length = (previous_end - previous_start).days + 1
        previous_missing = missing(previous, previous_start, previous_length)
        today_partial = start_date <= today <= end_date
        partial = end_date >= today or bool(missing_dates)
        comparable = (not partial and previous_end < today and not previous_missing
                      and previous_length == span_days)
        change_pct = (round((current_kwh - previous_kwh) / previous_kwh * 100, 1)
                      if comparable and previous_kwh > 0 else None)
        intervals = parse_holiday_intervals(school_calendar or [])
        estimate = rate_estimate(all_records, intervals, today=today) if daily else {}
        price = max(0.0, float(price_per_kwh))
        holiday_days = sum(any(begin <= start_date + datetime.timedelta(days=i) <= finish
                               for begin, finish in intervals) for i in range(observed_days))
        eligible = sum(item["within_period"] for item in daily)
        period = {
            "start": start_date.isoformat(), "end": end_date.isoformat(),
            "current_kwh": current_kwh, "previous_kwh": previous_kwh,
            "current_cost": round(current_kwh * price, 2), "previous_cost": round(previous_kwh * price, 2),
            "current_days": observed_days, "previous_days": sum(item["within_period"] for item in previous),
            "comparison_days": span_days if comparable else 0, "reference_days": eligible,
            "change_pct": change_pct, "partial_period": partial, "comparison_comparable": comparable,
            "current_daily_avg": current_avg, "previous_daily_avg": previous_avg,
            "occupied_daily_avg": estimate.get("occupied_avg"), "holiday_daily_avg": estimate.get("holiday_avg"),
            "holiday_days": holiday_days, "occupied_days": max(0, observed_days - holiday_days),
            "daily": daily, "complete_days": sum(not item["partial"] and item["observed_span_days"] == 1 for item in daily),
            "today_partial": today_partial, "missing_dates": missing_dates, "previous_missing_dates": previous_missing,
        }
        if not daily and all_records:
            status = "no_data_in_range"
            insights = [_item("no_data_in_range", "所选区间没有消耗数据",
                              "请选择包含余额记录的其他日期范围。")]
        elif not daily:
            status = "empty"
            insights = [_item("no_data", "暂无用电记录",
                              "至少积累两个不同日期的余额记录后才会生成洞察。")]
        else:
            status = "ok"
            insights = []
            if not comparable:
                insights.append(_item("insufficient_comparison", "暂不作升降结论",
                    "当前周期尚未结束、存在缺失日期或上一周期缺少可比日；仅展示实际观测值。"))
            elif change_pct is None:
                insights.append(_item("insufficient_comparison", "无法计算升降比例",
                    "上一周期消耗为零，请直接比较两个区间的用电量。"))
            elif change_pct >= 20:
                insights.append(_item("usage_increase", "用电量有所上升",
                    f"与上一等长周期相比增加 {change_pct:.1f}%，请结合在住情况判断。", "warning"))
            elif change_pct <= -20:
                insights.append(_item("usage_decrease", "用电量有所下降",
                    f"与上一等长周期相比减少 {abs(change_pct):.1f}%。"))
            if today_partial:
                insights.append(_item("partial_today", "今天仍在累计",
                    "今天的消耗截至最后一次观测，不参与涨跌判断。"))
            if period["complete_days"] < 3:
                insights.append(_item("insufficient_reference", "参考样本较少",
                    "完整消耗日不足 3 天，趋势仅供观察。"))
        return {"status": status, "period": period, "insights": insights}


def generate_insights(records, today=None, current_start=None, current_end=None,
                      school_calendar=None, now=None, price_per_kwh=0.58,
                      reference_records=None, previous_records=None,
                      previous_start=None, previous_end=None):
    """生成结构化区间洞察。reference_records 为未筛选的完整历史。"""
    today = _date(today) or datetime.date.today()
    end_date = _date(current_end) or today
    current_start = current_start or end_date - datetime.timedelta(days=6)
    return UsageInsightAnalyzer().build(
        records if reference_records is None else reference_records,
        today, current_start, current_end or today, school_calendar, now,
        price_per_kwh, previous_records, previous_start, previous_end)
