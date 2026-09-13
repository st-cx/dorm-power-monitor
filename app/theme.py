"""主题系统：深色/浅色配色表 + 系统外观检测"""

import logging

logger = logging.getLogger(__name__)

# 状态卡片/进度条使用的饱和色（深色底白字，两种主题通用）
CARD_COLORS = {
    "card_bal": "#2C3E50",
    "card_days": "#27AE60",
    "card_cost": "#8E44AD",
    "card_pred": "#E67E22",
}
BAR_GREEN, BAR_ORANGE, BAR_RED = "#27AE60", "#F39C12", "#E74C3C"

DARK = {
    "mode": "dark",
    "bg": "#1a1a1a",            # 窗口背景
    "card_bg": "#2b2b2b",       # 卡片/面板背景
    "row_bg": "#1f1f1f",        # 列表行背景
    "text": "#dddddd",          # 主文字
    "text_secondary": "#aaaaaa",
    "text_muted": "#888888",
    "accent": "#00d2d3",
    "chart_line": "#00d2d3",
    "chart_fill": "#00d2d3",
    "chart_pred": "#E67E22",
    "chart_bar": "#3498db",
    "chart_bar_hi": "#e74c3c",
    "chart_text": "white",
    "grid": "#2b2b2b",
    "axis_line": "#7fb3ff",     # 网页更新时间竖线
    "axis_line2": "#f39c12",    # 本地查询时间竖线
    "tooltip_bg": "#1a1a1a",
}

LIGHT = {
    "mode": "light",
    "bg": "#f2f3f5",
    "card_bg": "#ffffff",
    "row_bg": "#ffffff",
    "text": "#2b2b2b",
    "text_secondary": "#555555",
    "text_muted": "#888888",
    "accent": "#008a8b",
    "chart_line": "#008a8b",
    "chart_fill": "#8fdcdd",
    "chart_pred": "#c96a12",
    "chart_bar": "#2f7fc1",
    "chart_bar_hi": "#d64541",
    "chart_text": "#333333",
    "grid": "#dddddd",
    "axis_line": "#4a7fc1",
    "axis_line2": "#c98a12",
    "tooltip_bg": "#ffffff",
}

THEMES = {"dark": DARK, "light": LIGHT}


def _windows_system_theme() -> str:
    """读取 Windows 应用外观设置（1=浅色 0=深色）"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return "light" if value == 1 else "dark"
    except Exception as e:
        logger.debug("读取系统主题失败: %s", e)
        return "dark"


def get_theme(mode: str) -> dict:
    """按配置返回配色表；system 模式解析为当前系统外观"""
    m = (mode or "dark").strip().lower()
    if m == "system":
        m = _windows_system_theme()
    return dict(THEMES.get(m, DARK))
