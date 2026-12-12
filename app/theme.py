"""Semantic colors for the desktop, exported charts and status indicators."""

import logging

logger = logging.getLogger(__name__)

DARK = dict(
    mode="dark",
    bg="#0E151D",
    rail="#121C26",
    card_bg="#18232F",
    row_bg="#1E2D3B",
    surface="#243544",
    border="#293946",
    text="#F2F7FB",
    text_secondary="#B9C8D6",
    text_muted="#92A8BB",
    accent="#60E6C2",
    on_accent="#092C26",
    hover="#80F1D2",
    active="#153D3A",
    warning="#FFC078",
    danger="#FF8E89",
    blue="#89BFFF",
    hero="#123C39",
    hero_text="#F2FFFA",
    hero_muted="#A3D5C8",
    hero_pop="#80F4C6",
    chart_line="#55DFBC",
    chart_fill="#44D9B0",
    chart_pred="#FFBA70",
    chart_bar="#6AABF6",
    chart_bar_hi="#FFB268",
    chart_text="#A6BCCE",
    grid="#324452",
    tooltip_bg="#263949",
)
LIGHT = dict(
    mode="light",
    bg="#F1F5F8",
    rail="#FBFDFE",
    card_bg="#FFFFFF",
    row_bg="#F2F6F9",
    surface="#E5EDF3",
    border="#DCE5EC",
    text="#132B37",
    text_secondary="#455D6C",
    text_muted="#546F80",
    accent="#007663",
    on_accent="#FFFFFF",
    hover="#006452",
    active="#DDF5EC",
    warning="#A75208",
    danger="#BD393F",
    blue="#2162B6",
    hero="#123C39",
    hero_text="#F2FFFA",
    hero_muted="#A3D5C8",
    hero_pop="#80F4C6",
    chart_line="#008C73",
    chart_fill="#26BB94",
    chart_pred="#C76B13",
    chart_bar="#4686DA",
    chart_bar_hi="#D47F2F",
    chart_text="#557080",
    grid="#D9E3E9",
    tooltip_bg="#F7FBFF",
)
THEMES = {"dark": DARK, "light": LIGHT}


def _windows_system_theme():
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "light" if value else "dark"
    except (OSError, ImportError):
        return "dark"


def get_theme(mode: str) -> dict:
    mode = (mode or "dark").strip().lower()
    return dict(THEMES.get(_windows_system_theme() if mode == "system" else mode, DARK))
