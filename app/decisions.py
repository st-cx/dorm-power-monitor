"""Pure presentation-independent rules for readings, planning and splitting receipts."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from .timeutils import TimeUtils


def reading_outdated(timestamp, now=None):
    when = TimeUtils.parse_flexible_time(timestamp)
    if when is None:
        return True
    age = (now or datetime.now()) - when
    return age < -timedelta(minutes=5) or age >= timedelta(days=3)


def reading_status(result, rules, now=None):
    """Return a status, an action and a semantic color, in order of urgency."""
    if result is None:
        return "等待读数", "查询余额或导入历史记录后，这里会显示用电情况。", "text_secondary"
    if reading_outdated(result.last_update_time, now):
        return "待核实", "读数已过期或时间异常，请重新查询后再安排充值。", "warning"
    low = float(rules.get("low_power", {}).get("threshold", 20))
    if result.current <= low:
        return "电量偏低", f"已到低电量提醒线（{low:g} 度），建议及时充值。", "danger"
    if result.days_left is None:
        return "待估算", "积累至少两天有效用电记录后，可以估算可用天数。", "text_secondary"
    prediction = rules.get("prediction", {})
    if prediction.get("enabled", True) and result.days_left <= float(
        prediction.get("threshold_days", 3)
    ):
        return "即将用完", f"读数时预计还可用 {result.days_left:.1f} 天，建议安排充值。", "danger"
    threshold = float(rules.get("over_budget", {}).get("threshold_pct", 80))
    if result.monthly_budget > 0 and result.budget_pct >= threshold:
        return (
            "预算提醒",
            f"本月观测电费已占预算的 {result.budget_pct:.0f}%，可在用电分析中查看。",
            "warning",
        )
    high = float(rules.get("high_consumption", {}).get("threshold", 15))
    if result.daily_avg and 0 < high < result.daily_avg:
        return "用量偏高", f"日均用电超过 {high:g} 度，建议查看最近的用电变化。", "warning"
    return "电量充足", f"按{result.effective_avg_note}的用量估算，天数从最近一次读数算起。", "accent"


@dataclass(frozen=True)
class Plan:
    rate: float
    days_left: float
    target_kwh: float
    missing_kwh: float
    price_gap: Decimal


def estimate_plan(result, horizon, percent=100, now=None):
    """Linear what-if from the last observation. Never book a payment here."""
    if (
        not result
        or not result.daily_avg
        or result.daily_avg <= 0
        or reading_outdated(result.last_update_time, now)
    ):
        return None
    if horizon <= 0 or percent <= 0:
        raise ValueError("天数和用量比例必须为正数")
    rate = Decimal(str(result.daily_avg)) * Decimal(percent) / 100
    target = rate * horizon
    balance = Decimal(str(result.current))
    gap = max(target - balance, Decimal(0))
    cost = (gap * Decimal(str(result.price_per_kwh))).quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    return Plan(float(rate), float(balance / rate), float(target), float(gap), cost)


def as_yuan(cents):
    return f"¥{cents // 100}.{cents % 100:02d}"


@dataclass(frozen=True)
class Split:
    total: int
    paid_count: int
    unpriced: int
    parts: tuple[int, ...]

    @property
    def breakdown(self):
        if not self.paid_count:
            return "暂无可分摊付款"
        if len(set(self.parts)) == 1:
            return "每人 " + as_yuan(self.parts[0])
        return "，".join(
            f"{count} 人各 {as_yuan(value)}" for value, count in Counter(self.parts).items()
        )

    def text(self, room, period):
        lines = [
            f"{room} 宿舍 · {period}电费分摊",
            f"已录 {self.paid_count} 笔实付，共 {as_yuan(self.total)}",
            f"按 {len(self.parts)} 人均分，{self.breakdown}",
        ]
        if self.unpriced:
            lines.append(f"另有 {self.unpriced} 笔付款金额待补，未计入。")
        return "\n".join(lines)


def split_payments(receipts, members):
    """One integer-cent total. Largest and smallest shares differ by at most 1 cent."""
    if not 1 <= members <= 10000:
        raise ValueError("请检查房间人数设置")
    known = [Decimal(str(x["amount_yuan"])) for x in receipts if x.get("amount_yuan") is not None]
    if any(not amount.is_finite() or amount <= 0 for amount in known):
        raise ValueError("请核对付款金额")
    cents = sum(int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP)) for amount in known)
    each, extra = divmod(cents, members)
    return Split(
        cents, len(known), len(receipts) - len(known), (each + 1,) * extra + (each,) * (members - extra)
    )


def for_month(rows, month):
    return [x for x in rows if month == "全部" or x["time"][:7] == month]
