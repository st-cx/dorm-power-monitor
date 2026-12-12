"""数据模型"""

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class AnalysisResult:
    """一次完整分析的结果，UI 直接消费"""

    current: float
    daily_avg: Optional[float]
    standby: Optional[float]       # 空置基线（待机功耗），无空置期数据时为 None
    days_left: Optional[float]
    risk_color: str

    # 历史与趋势
    standby_note: str = ""         # 空置基线的口径说明
    total_recharge: float = 0.0
    history_dates: list = field(default_factory=list)
    history_vals: list = field(default_factory=list)

    # 预测
    prediction_engine: Optional[str] = None
    forecast_data: Optional[List] = None
    prediction_confidence_note: str = ""

    # 数据新鲜度
    last_update_time: str = ""
    last_fetch_time: str = ""
    data_freshness_text: str = ""
    time_source: str = ""
    query_status: str = ""

    # 异常与提醒
    anomalies: list = field(default_factory=list)
    alerts: list = field(default_factory=list)

    # 成本与预算
    price_per_kwh: float = 0.58
    current_cost: float = 0.0
    monthly_cost: float = 0.0
    monthly_budget: float = 150.0
    budget_pct: float = 0.0

    # 消耗分析
    week_over_week: dict = field(default_factory=dict)
    peak_offpeak: dict = field(default_factory=dict)
    daily_breakdown: list = field(default_factory=list)
    monthly_summary: list = field(default_factory=list)

    # 人均分摊
    room_members: int = 4
    per_person_cost: float = 0.0          # 本月人均电费(元)
    per_person_balance_kwh: float = 0.0   # 人均剩余电量(度)

    # 校历感知
    holiday_avg: Optional[float] = None   # 假期日均
    occupied_avg: Optional[float] = None  # 在住日均
    is_holiday_now: bool = False
    effective_avg_note: str = ""          # 当前日均口径说明

    # 充值账本
    confirmed_recharges: float = 0.0      # 已确认充值累计(度)
    confirmed_recharge_yuan: float = 0.0  # 有实际付款凭据的金额，不按当前电价倒推
    recharge_unknown_payments: int = 0
    daily_history: list = field(default_factory=list)
