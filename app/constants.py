"""全局常量：配置键、阈值、颜色、尺寸"""

APP_TITLE = "⚡ 宿舍能源分析官 V12.0"

# ── 文件 ──
CONFIG_FILE = "config.json"
DATA_FILE = "power_data.json"
BACKUP_DIR = "backup"

# ── 时间格式 ──
TIME_FORMAT_FULL = "%Y-%m-%d %H:%M:%S"
TIME_FORMAT_DATE = "%Y-%m-%d"

# ── API ──
# 校园电费接口地址因学校而异，请填入自己学校电费查询页的接口（见 README「接口配置」）
API_FIELD_RESAMP = "resamp"
API_USER_TYPE_ID = "1"
DEFAULT_API_URL = ""

# ── 分析阈值 ──
RECHARGE_THRESHOLD = 5.0          # 相邻记录差值超过该值视为充值
ANALYSIS_HISTORY_LIMIT = 25       # 趋势图/分析使用的最近记录数
CACHE_TIMEOUT_SECONDS = 300       # 分析结果缓存时长
MIN_DATA_POINTS_FOR_PREDICTION = 10
PREDICTION_HISTORY_LIMIT = 30
PREDICTION_DAYS_AHEAD = 14
FALLBACK_DAILY_KWH = 10.0         # 数据不足时的日均消耗假设值

# ── 风险阈值与颜色 ──
RISK_DAYS_DANGER = 3
RISK_DAYS_WARNING = 7
COLOR_RISK_SAFE = "#2ecc71"
COLOR_RISK_WARNING = "#f1c40f"
COLOR_RISK_DANGER = "#e74c3c"

# ── 默认配置 ──
DEFAULT_ROOM_ID = "1-101"
DEFAULT_SCHOOL_CALENDAR = [
    ["2026-01-24", "2026-02-26", "寒假"],
    ["2026-07-11", "2026-08-27", "暑假"],
]
DEFAULT_PRICE_PER_KWH = 0.58
DEFAULT_MONTHLY_BUDGET = 150.0
DEFAULT_CHART_TYPE = "line"
DEFAULT_NOTIFY_ENABLED = True

# ── 时段定义 ──
PEAK_HOUR_START = 8
PEAK_HOUR_END = 22

# 配色统一由 theme.py 提供（深/浅两套），此处不再重复定义颜色常量

# ── 卡片尺寸 ──
W_CARD, H_CARD = 250, 130
W_COMPACT, H_COMPACT = 150, 80
