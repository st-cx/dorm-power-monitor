"""用电分析：日聚合共享函数、成本计算、消耗分析、Excel 导出"""

import calendar
import datetime
import logging
from dataclasses import dataclass
from itertools import groupby
from operator import itemgetter
from typing import Dict, List, Optional, Tuple

from .constants import PEAK_HOUR_START, PEAK_HOUR_END, DEFAULT_PRICE_PER_KWH, \
    RECHARGE_THRESHOLD
from .timeutils import TimeUtils

logger = logging.getLogger(__name__)


# ── 校历感知 ──
def parse_holiday_intervals(calendar: list) -> List[Tuple[datetime.date, datetime.date]]:
    """解析校历为日期区间列表 [(start, end)]"""
    intervals = []
    for item in calendar or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        try:
            start = TimeUtils.parse_date(str(item[0])).date()
            end = TimeUtils.parse_date(str(item[1])).date()
            if start <= end:
                intervals.append((start, end))
        except (ValueError, TypeError):
            continue
    intervals.sort()
    return intervals


def is_holiday_date(d: datetime.date, intervals: list) -> bool:
    return any(s <= d <= e for s, e in intervals)


# 在住日均只采信"采样间隔 ≤ N 天"的跨度：跨度越长，中间越可能藏着没被记录到的充值，
# 用 余额差/天数 得到的只是"净消耗"，会系统性低估真实用电速度。
# 后台每 2 小时抓一次后短线数据充足，长跨度只在没有短线数据时才回退使用。
MAX_OCCUPIED_RATE_SPAN_DAYS = 7
MIN_SHORT_SPANS = 2
# "空置基线"（待机功耗）只采信基本全在假期里的跨度：跨度的绝大多数天数属于假期，
# 才说明这段时间宿舍确实没人，测到的消耗才是纯待机（冰箱/路由器等）
MIN_UNOCCUPIED_HOLIDAY_RATIO = 0.8
# 结束于"今天"的跨度，观测时长不足这么久就不采信（样本太短，噪声大）
MIN_PARTIAL_SPAN_DAYS = 0.25


class _Span:
    """相邻两个观测日构成的跨度，消耗按天数分摊到在住/假期"""

    __slots__ = ("start", "end", "gap", "consumed", "occ_days", "hol_days", "partial")

    def __init__(self, start, end, gap, consumed, occ_days, hol_days, partial=False):
        self.start, self.end, self.gap = start, end, gap
        self.consumed = consumed
        self.occ_days, self.hol_days = occ_days, hol_days
        self.partial = partial

    @property
    def mostly_unoccupied(self) -> bool:
        return self.hol_days >= MIN_UNOCCUPIED_HOLIDAY_RATIO * self.gap

    @property
    def occ_consumed(self) -> float:
        return self.consumed * self.occ_days / self.gap if self.gap else 0.0

    @property
    def hol_consumed(self) -> float:
        return self.consumed * self.hol_days / self.gap if self.gap else 0.0


def calendar_day_gap(prev_dt: datetime.datetime, curr_dt: datetime.datetime) -> int:
    """两个观测时刻之间的"日历天数"差。

    必须按日期算，不能用 (curr_dt - prev_dt).days：后台每 2 小时抓一次后，
    每天的"最后一条"时间点几乎相同（例如 22:00:03 与 22:00:01），
    时间戳只差 23 小时 59 分，.days 取整后是 0，会把跨越一整天的一对观测
    误判成"同一天"而丢弃，导致最新的密集数据反而进不了速率计算。
    """
    return (curr_dt.date() - prev_dt.date()).days


def collect_consumption_spans(records: List[Dict], intervals: list, *, today=None) -> List[_Span]:
    """把记录切成"相邻观测日"跨度，过滤充值跳变与异常跳变，并逐日标注在住/假期。

    逐日标注（而不是只看跨度结束那天）很关键：一个跨度可能横跨假期与在校两段，
    例如 7/7 -> 8/28 这 52 天几乎全是暑假，只按结束日归类会把整段算成在住日，
    从而把"宿舍没人"的低消耗混进在住日均，严重拉低真实速率。

    结束于"今天"的跨度标记为 partial：这一天还没走完，拿它算"每日消耗"会系统性偏低
    （12 小时只用了 9 度，被当成一整天的 9 度）。
    """
    today = today or datetime.date.today()
    spans: List[_Span] = []
    for prev_dt, curr_dt, _balance, diff in consumption_intervals(records):
        gap = calendar_day_gap(prev_dt, curr_dt)
        if gap <= 0:
            continue
        if diff > 100 * gap:
            continue                    # 充值跳变 / 异常大跳变不计
        if diff < 0:
            continue                    # 小额上调无法推断消耗
        partial = curr_dt.date() == today
        if partial:
            # 当天还没走完：把已观测时长内的消耗折算成"整天的等效消耗"，
            # 否则 12 小时用的电会被当成一整天的量，速率被系统性低估
            elapsed_days = (curr_dt - prev_dt).total_seconds() / 86400.0
            if elapsed_days < MIN_PARTIAL_SPAN_DAYS:
                continue
            diff = diff * (gap / elapsed_days)
        occ_days = hol_days = 0
        for step in range(1, gap + 1):
            day = (prev_dt + datetime.timedelta(days=step)).date()
            if is_holiday_date(day, intervals):
                hol_days += 1
            else:
                occ_days += 1
        spans.append(_Span(prev_dt.date(), curr_dt.date(), gap, diff,
                           occ_days, hol_days, partial=partial))
    return spans


def rate_estimate(records: List[Dict], intervals: list, *, max_gap=None, today=None) -> Dict[str, Optional[float]]:
    """用电速率估计（含证据量），供 UI 判断这个数字是否可信

    - occupied_avg  ：在住日均，优先采信 ≤7 天的跨度
    - holiday_avg   ：假期日均（按天数分摊）
    - unoccupied_avg：空置基线（即"待机功耗"），只取基本全在假期的跨度
    未走完的当天已按已观测时长折算，不会把半天当成一整天。
    """
    spans = collect_consumption_spans(records, intervals, today=today)
    if max_gap is not None:
        spans = [s for s in spans if s.gap <= max_gap]
    short = [s for s in spans if s.gap <= MAX_OCCUPIED_RATE_SPAN_DAYS]
    occ_spans = short if len(short) >= MIN_SHORT_SPANS else spans

    occ_days = sum(s.occ_days for s in occ_spans)
    occ_consumed = sum(s.occ_consumed for s in occ_spans)
    hol_days = sum(s.hol_days for s in spans)
    hol_consumed = sum(s.hol_consumed for s in spans)
    unocc_spans = [s for s in spans if s.mostly_unoccupied]
    unocc_days = sum(s.gap for s in unocc_spans)
    unocc_consumed = sum(s.consumed for s in unocc_spans)
    return {
        "occupied_avg": round(occ_consumed / occ_days, 2) if occ_days > 0 else None,
        "holiday_avg": round(hol_consumed / hol_days, 2) if hol_days > 0 else None,
        "unoccupied_avg": round(unocc_consumed / unocc_days, 2) if unocc_days > 0 else None,
        "occupied_days": occ_days,
        "holiday_days": hol_days,
        "unoccupied_days": unocc_days,
        "unoccupied_spans": len(unocc_spans),
        "spans": len(spans),
        "short_spans": len(short),
    }



def daily_avg_by_occupancy(records: List[Dict], intervals: list) -> Tuple[Optional[float], Optional[float]]:
    """分别统计在住日/假期日均消耗；无足够数据时返回 None"""
    est = rate_estimate(records, intervals)
    return est["occupied_avg"], est["holiday_avg"]



def suspected_recharges(records: List[Dict], threshold: float = RECHARGE_THRESHOLD) -> List[Dict]:
    """检测疑似充值: 相邻记录余额跳增超过阈值 -> {time, amount_kwh}"""
    out = []
    for i in range(1, len(records)):
        prev, curr = records[i - 1], records[i]
        diff = float(curr.get("balance", 0)) - float(prev.get("balance", 0))
        if diff > threshold:
            out.append({
                "time": curr.get("time", ""),
                "amount_kwh": round(diff, 2),
                "prev_time": prev.get("time", ""),
            })
    return out


# ── 共享日聚合 ──
def daily_last_balance(records: List[Dict]) -> Dict[str, Tuple[datetime.datetime, float]]:
    """每天取最后一次记录: {YYYY-MM-DD: (dt, balance)}"""
    daily: Dict[str, Tuple[datetime.datetime, float]] = {}
    for r in records:
        dt = TimeUtils.parse_flexible_time(r.get("time"))
        if not dt:
            continue
        dk = dt.strftime("%Y-%m-%d")
        bal = float(r["balance"])
        if dk not in daily or dt > daily[dk][0]:
            daily[dk] = (dt, bal)
    return daily


@dataclass(frozen=True)
class Observations:
    """A per-analysis snapshot. Reuse the expensive daily grouping across metrics."""
    intervals: tuple

    @classmethod
    def from_records(cls, records):
        return cls(tuple(consumption_intervals(records)))


def consumption_intervals(records):
    """Yield (previous day-end, day-end, closing balance, observed use).

    A top-up only reveals its net increase. Keep the measured drops around it.
    The first observed date supplies the opening balance for the next interval.
    """
    if isinstance(records, Observations):
        yield from records.intervals
        return
    points = sorted(((dt, float(r["balance"])) for r in records
                     if (dt := TimeUtils.parse_flexible_time(r.get("time")))),
                    key=itemgetter(0))
    previous_close = None
    previous_balance = None
    for _, points_in_day in groupby(points, key=lambda point: point[0].date()):
        topups = 0.0
        for point in points_in_day:
            timestamp, balance = point
            if previous_balance is not None:
                increase = balance - previous_balance
                if increase > RECHARGE_THRESHOLD:
                    topups += increase
            previous_balance = balance
        if previous_close is not None:
            start, opening = previous_close
            used = opening - balance + topups
            if not (topups and used <= 1e-8):
                yield start, timestamp, balance, used
        previous_close = timestamp, balance


def daily_consumption(records: List[Dict]) -> List[Tuple[str, datetime.datetime, float]]:
    return [(end.date().isoformat(), end, used)
            for _, end, _, used in consumption_intervals(records)]


class CostCalculator:
    """电费成本计算"""

    @staticmethod
    def kwh_to_cost(kwh: float, price_per_kwh: float) -> float:
        return round(kwh * price_per_kwh, 2)

    @staticmethod
    def monthly_summary(records: list, price: float, months: int = 3) -> list:
        """总量归入结束月；相邻日平均只使用有相邻基线的已结束日。"""
        today = datetime.date.today()
        by_month = {}
        for start, end, _, used in consumption_intervals(records):
            if used < 0 or end.date() > today:
                continue
            key = end.strftime("%Y-%m")
            by_month.setdefault(key, []).append((start.date(), end.date(), used))

        result = []
        for offset in range(months):
            index = today.year * 12 + today.month - 1 - offset
            year, month = index // 12, index % 12 + 1
            key = f"{year:04d}-{month:02d}"
            spans = by_month.get(key, [])
            observed = [used for start, end, used in spans
                        if (end - start).days == 1 and end < today]
            total = sum(item[2] for item in spans)
            complete = len(observed) == calendar.monthrange(year, month)[1]
            result.append({
                "month": key, "consumed_kwh": round(total, 2),
                "cost": round(total * price, 2),
                "avg_daily": round(sum(observed) / len(observed), 2) if observed else None,
                "observed_days": len(spans), "days_in_average": len(observed),
                "is_complete": complete,
                "coverage_note": f"相邻观测 {len(observed)} 天",
                "baseline_date": spans[0][0].isoformat() if spans else None,
                "first_observed_date": spans[0][1].isoformat() if spans else None,
                "last_observed_date": spans[-1][1].isoformat() if spans else None,
            })
        return result


class ConsumptionAnalyzer:
    """用电消费分析"""

    @staticmethod
    def daily_breakdown(records: list, days: int = 14) -> list:
        """每日消耗明细；days=0 返回全部，正数按日历范围过滤。"""
        cutoff = datetime.date.today() - datetime.timedelta(days=days - 1) if days > 0 else None
        return [{"date": end.date().isoformat(), "consumed": round(used, 2),
                 "balance_end": round(balance, 2), "span_days": (end.date() - start.date()).days,
                 "elapsed_days": (end - start).total_seconds() / 86400,
                 "start_date": start.date().isoformat()}
                for start, end, balance, used in consumption_intervals(records)
                if used >= 0 and (not cutoff or end.date() >= cutoff)]

    @staticmethod
    def peak_vs_offpeak(records: list) -> dict:
        """白天/夜间用电对比（按白天小时数比例分摊每日消耗）"""
        empty = {"peak_avg": 0, "offpeak_avg": 0, "ratio": "N/A", "total_days": 0,
                 "estimated": True, "method": "按白天时长比例估算，非分时段实测"}
        seq = [(d, c) for d, _dt, c in daily_consumption(records) if c >= 0]
        if len(seq) < 1:
            return empty
        peak_hours = max(0, PEAK_HOUR_END - PEAK_HOUR_START)
        peak_ratio = peak_hours / 24
        peak_total = sum(c * peak_ratio for _d, c in seq)
        offpeak_total = sum(c * (1 - peak_ratio) for _d, c in seq)
        valid_days = len(seq)
        peak_avg = round(peak_total / valid_days, 2)
        offpeak_avg = round(offpeak_total / valid_days, 2)
        ratio = f"{peak_avg / offpeak_avg:.1f}:1" if offpeak_avg > 0 else "N/A"
        return {"peak_avg": peak_avg, "offpeak_avg": offpeak_avg,
                "ratio": ratio, "total_days": valid_days, "estimated": True,
                "method": "按白天时长比例估算，非分时段实测"}

    @staticmethod
    def week_over_week(records: list, today=None) -> dict:
        """最近两个已结束的七天窗口；要求每天各有一段相邻观测。"""
        today = today or datetime.date.today()
        valid = {end.date(): used for start, end, _, used in consumption_intervals(records)
                 if (end.date() - start.date()).days == 1 and used >= 0}
        def week(offset):
            return [valid.get(today - datetime.timedelta(days=offset + i))
                    for i in range(1, 8)]
        current, previous = week(0), week(7)
        a, b = (sum(v for v in values if v is not None) for values in (current, previous))
        comparable = None not in current and None not in previous and b > 0
        change = round((a - b) / b * 100, 1) if comparable else None
        return {"this_week": round(a, 2), "last_week": round(b, 2),
                "change_pct": change, "trend": "up" if change and change > 0 else
                "down" if change and change < 0 else "flat"}


def export_excel(room_id: str, records: list, output_path: str,
                 price_per_kwh: float = DEFAULT_PRICE_PER_KWH) -> tuple:
    """导出带格式的 Excel 报表"""
    try:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.chart import LineChart, Reference
        from openpyxl.utils import get_column_letter
    except ImportError:
        return False, "缺少 openpyxl 库，请运行: pip install openpyxl"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = f"{room_id} 用电数据"

    header_font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    header_align = Alignment(horizontal="center", vertical="center")
    cell_font = Font(name="微软雅黑", size=10)
    cell_align = Alignment(horizontal="center")
    thin_border = Border(left=Side(style="thin", color="CCCCCC"),
                         right=Side(style="thin", color="CCCCCC"),
                         top=Side(style="thin", color="CCCCCC"),
                         bottom=Side(style="thin", color="CCCCCC"))

    ws.merge_cells("A1:H1")
    title_cell = ws["A1"]
    title_cell.value = f"宿舍能源分析报告 - {room_id}"
    title_cell.font = Font(name="微软雅黑", bold=True, size=14, color="00d2d3")
    title_cell.alignment = Alignment(horizontal="center")
    ws.row_dimensions[1].height = 30

    ws.merge_cells("A2:H2")
    ws["A2"].value = f"生成时间: {TimeUtils.now_str()}  |  电费单价: {price_per_kwh} 元/度"
    ws["A2"].font = Font(name="微软雅黑", size=9, color="888888")
    ws["A2"].alignment = Alignment(horizontal="center")

    headers = ["日期时间", "余额(度)", "净变动(度)", "净变动金额(元)", "余额上升",
               "数据来源", "时间来源", "查询状态"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=4, column=col, value=h)
        cell.font, cell.fill = header_font, header_fill
        cell.alignment, cell.border = header_align, thin_border

    row = 5
    prev_balance = None
    for rec in records:
        bal = float(rec.get("balance", 0))
        consumed = prev_balance - bal if prev_balance is not None else 0
        cost = round(consumed * price_per_kwh, 2) if prev_balance is not None else 0
        prev_balance = bal
        vals = [rec.get("time", ""), bal, round(consumed, 2), cost,
                "是" if rec.get("is_recharge") or consumed < 0 else "否",
                rec.get("source", ""), rec.get("time_source", ""),
                rec.get("query_status", "")]
        for col, v in enumerate(vals, 1):
            cell = ws.cell(row=row, column=col, value=v)
            cell.font, cell.alignment, cell.border = cell_font, cell_align, thin_border
        row += 1

    for i, w in enumerate([20, 12, 12, 12, 10, 12, 12, 14], 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    row += 1
    total_consumed = sum(consumed for _day, _dt, consumed in daily_consumption(records)
                         if consumed >= 0)
    total_cost = round(total_consumed * price_per_kwh, 2)
    ws.merge_cells(f"A{row}:B{row}")
    ws.cell(row=row, column=1, value="可观测消耗合计").font = Font(name="微软雅黑", bold=True, size=11)
    ws.cell(row=row, column=3, value=round(total_consumed, 2)).font = Font(name="微软雅黑", bold=True, size=11)
    ws.cell(row=row, column=4, value=total_cost).font = Font(name="微软雅黑", bold=True, size=11)
    ws.freeze_panes = "A5"

    if len(records) >= 2:
        ws2 = wb.create_sheet("消耗趋势")
        ws2.cell(row=1, column=1, value="日期").font = Font(bold=True)
        ws2.cell(row=1, column=2, value="消耗(度)").font = Font(bold=True)
        ws2.cell(row=1, column=3, value="说明").font = Font(bold=True)
        r = 2
        for _d, dt, consumed in daily_consumption(records):
            ws2.cell(row=r, column=1, value=dt.strftime("%Y-%m-%d"))
            ws2.cell(row=r, column=2, value=round(max(0.0, consumed), 2))
            ws2.cell(row=r, column=3, value="按日末余额及充值跳升估算，未观测区间内消耗不可还原")
            r += 1
        if r > 3:
            chart = LineChart()
            chart.title = f"{room_id} 每日用电趋势"
            chart.y_axis.title = "度(kWh)"
            chart.x_axis.title = "日期"
            data_ref = Reference(ws2, min_col=2, min_row=1, max_row=r - 1)
            cats_ref = Reference(ws2, min_col=1, min_row=2, max_row=r - 1)
            chart.add_data(data_ref, titles_from_data=True)
            chart.set_categories(cats_ref)
            chart.style = 10
            ws2.add_chart(chart, "D2")

    if not output_path.endswith(".xlsx"):
        output_path += ".xlsx"
    wb.save(output_path)
    return True, output_path
