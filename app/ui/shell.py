"""Window navigation and common room/query controls."""

import datetime as dt

import customtkinter as ctk

from ..ui_components import StatusLabel
from .art import icon
from .kit import button, focus_button, font, frame, label, select

HOME, USAGE, PLAN, INSIGHTS, COMPARE, LEDGER, HISTORY, TOOLS = (
    "📊 概览",
    "📈 消耗分析",
    "🔮 预测",
    "💡 洞察",
    "🏠 对比",
    "账本",
    "🔎 诊断",
    "数据工具",
)
PAGES = {
    HOME: ("用电概览", "home"),
    USAGE: ("用电分析", "chart"),
    PLAN: ("用电预测", "trend"),
    INSIGHTS: ("周期对比", "compare"),
    COMPARE: ("房间对比", "rooms"),
    LEDGER: ("充值分摊", "wallet"),
    HISTORY: ("查询记录", "log"),
    TOOLS: ("数据工具", "tools"),
}


class Navigation:
    """Keep pages alive after first use. Initialize expensive plots only when visible."""

    def __init__(self, app):
        self.app = app
        self.current = HOME
        self.pages = {}
        self.buttons = {}
        t = app.t
        rail = frame(app, t["rail"], width=158)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        frame(app, t["border"], width=1).pack(side="left", fill="y")
        brand = frame(rail)
        brand.pack(fill="x", padx=17, pady=(21, 20))
        label(brand, "", image=icon("brand", t["accent"], 32), width=32, height=32).pack(side="left")
        label(brand, "宿舍用电", t["text"], 18, True).pack(side="left", padx=(9, 0))
        app.btn_settings = button(
            rail,
            t,
            "  偏好设置",
            app.open_config,
            style="quiet",
            glyph="settings",
            height=39,
            width=126,
            anchor="w",
            border_spacing=9,
        )
        app.btn_settings.pack(side="bottom", fill="x", padx=12, pady=(0, 10))
        button(
            rail,
            t,
            "  浅色模式" if t["mode"] == "dark" else "  深色模式",
            app.toggle_theme,
            style="quiet",
            glyph="sun" if t["mode"] == "dark" else "moon",
            height=39,
            width=128,
            anchor="w",
            border_spacing=9,
        ).pack(side="bottom", fill="x", padx=12, pady=(0, 3))
        frame(rail, t["border"], height=1).pack(side="bottom", fill="x", padx=18, pady=9)
        for key, (name, glyph) in PAGES.items():
            if key in (HOME, COMPARE):
                label(rail, "用电" if key == HOME else "管理", t["text_muted"], 11, True).pack(
                    anchor="w", padx=24, pady=(0 if key == HOME else 13, 5)
                )
            btn = ctk.CTkButton(
                rail,
                text="  " + name,
                command=lambda key=key: self.set(key),
                width=128,
                height=38,
                corner_radius=10,
                font=font(14),
                anchor="w",
                border_spacing=9,
                border_width=1,
                border_color=t["rail"],
                image=icon(glyph, t["text_secondary"], 18),
                fg_color=t["rail"],
                hover_color=t["row_bg"],
                text_color=t["text_secondary"],
            )
            self.buttons[key] = focus_button(btn, t["blue"])
            btn.pack(fill="x", padx=12, pady=1)
        content = frame(app)
        content.pack(fill="both", expand=True, padx=22)
        self.build_header(content)
        footer = frame(content, height=36)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        app.lbl_status = StatusLabel(footer, t)
        app.lbl_status.pack(side="right", padx=(10, 2))
        app.lbl_advice = label(footer, "", t["text_muted"], 11)
        app.lbl_advice.pack(side="left", padx=3)
        self.body = frame(content)
        self.body.pack(fill="both", expand=True)
        self._highlight(HOME, True)

    def build_header(self, parent):
        app = self.app
        t = app.t
        header = frame(parent, height=77)
        header.pack(fill="x")
        header.pack_propagate(False)
        app.btn_fetch = button(
            header, t, "查询余额", app.run_fetch, style="primary", glyph="refresh", width=110, height=37
        )
        app.btn_fetch.pack(side="right")
        app.btn_fetch_all = button(header, t, "查询全部房间", app.run_fetch_all, width=108, height=37)
        app.btn_fetch_all.pack(side="right", padx=(16, 8))
        add = button(header, t, "", app.add_room_dialog, width=35, height=35, glyph="plus")
        add.pack(side="right", padx=(5, 0))
        app.room_select = select(header, t, [app.core.current_room], app.on_room_selected, 113)
        app.room_select.pack(side="right")
        self.title = label(header, "", t["text"], 22, True)
        self.title.pack(side="left", padx=(1, 15))
        self.today = label(header, "", t["text_muted"], 12)
        self.today.pack(side="left", pady=(6, 0))
        app.tooltip.bind_tooltip(add, "新增房间")
        app.tooltip.bind_tooltip(app.btn_fetch, "查询当前房间的电量  Ctrl+Q")
        app.tooltip.bind_tooltip(app.btn_fetch_all, "依次查询全部房间  Ctrl+Shift+Q")
        app.refresh_room_selector()
        if app._fetch_in_progress:
            app.btn_fetch.configure(state="disabled")
            app.btn_fetch_all.configure(state="disabled")

    def date(self):
        now = dt.date.today()
        self.today.configure(text=f"{now.month}月{now.day}日   周{'一二三四五六日'[now.weekday()]}")

    def _highlight(self, key, active):
        t = self.app.t
        title, glyph = PAGES[key]
        fg = t["accent" if active else "text_secondary"]
        bg = t["active" if active else "rail"]
        self.buttons[key].configure(
            image=icon(glyph, fg, 18),
            fg_color=bg,
            border_color=bg,
            text_color=fg,
            hover_color=t["active" if active else "row_bg"],
            font=font(14, active),
        )
        if active:
            self.title.configure(text=title)

    def get(self):
        return self.current

    def set(self, key):
        if key not in PAGES:
            raise ValueError(key)
        if self.current != key:
            self._highlight(self.current, False)
            self.pages[self.current].pack_forget()
            self.current = key
            self._highlight(key, True)
        if key not in self.pages:
            self.app._create_page(key)
        self.pages[key].pack(fill="both", expand=True)
        self.app._on_tab_changed()

    def page(self, key):
        self.pages[key] = frame(self.body)
        return self.pages[key]
