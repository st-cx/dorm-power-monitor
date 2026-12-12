"""可复用 UI 组件（支持主题配色）"""


import customtkinter as ctk

from .theme import get_theme
from .ui.art import icon
from .ui.kit import font, frame, label


class StatCard(ctk.CTkFrame):
    """A value and its unit form a single baseline in the balance panel."""

    def __init__(self, parent, theme, unit, size=22, color=None):
        super().__init__(parent, fg_color="transparent", width=1, height=1, corner_radius=0)
        self.lbl_value = label(self, "—", color or theme["hero_text"], size, True, numeric=True)
        self.lbl_value.pack(side="left")
        self.unit = label(self, unit, theme["hero_muted"], 13 if size >= 30 else 11)
        self.unit.pack(side="left", padx=(5, 0), anchor="s", pady=(0, round(size * 0.15)))

    def update_value(self, value):
        self.lbl_value.configure(text=f"{value:.2f}" if isinstance(value, float) else str(value))


class CompactCard(ctk.CTkFrame):
    def __init__(self, parent, theme, title, glyph, tone):
        super().__init__(
            parent,
            fg_color=theme["card_bg"],
            corner_radius=13,
            border_width=1,
            border_color=theme["border"],
            width=1,
            height=1,
        )
        self._theme = theme
        self.lbl_title = label(
            self,
            title,
            theme["text_secondary"],
            12,
            image=icon(glyph, theme[tone], 16),
            compound="left",
            padx=0,
        )
        self.lbl_title.pack(anchor="w", padx=16, pady=(10, 0))
        self.lbl_value = label(self, "—", theme["text"], 21, True, numeric=True)
        self.lbl_value.pack(anchor="w", padx=16, pady=(1, 0))
        self.lbl_sub = label(self, "", theme["text_muted"], 11)
        self.lbl_sub.pack(anchor="w", padx=16, pady=(1, 10))

    def set(self, value, sub="", color=None):
        t = self._theme
        self.configure(fg_color=color or t["card_bg"])
        self.lbl_title.configure(text_color="#f2f2f2" if color else t["text_secondary"])
        self.lbl_value.configure(text=value, text_color="#ffffff" if color else t["text"])
        self.lbl_sub.configure(text=sub, text_color="#f2f2f2" if color else t["text_muted"])


class BudgetBar(ctk.CTkFrame):
    def __init__(self, parent, theme):
        super().__init__(parent, fg_color="transparent", height=24, width=1)
        self._theme = theme
        self._pct_label = label(self, "—", theme["accent"], 13, True, numeric=True)
        self._pct_label.pack(side="right", padx=(10, 0))
        self._track = frame(self, theme["surface"], corner_radius=5, height=8)
        self._track.pack(side="left", fill="x", expand=True)
        self._bar = frame(self._track, theme["accent"], corner_radius=5, height=8)
        self._bar.place(x=0, y=0, relwidth=0, relheight=1)

    def set_pct(self, pct, limit=80):
        value = max(0, pct or 0)
        color = self._theme["danger" if value >= 100 else "warning" if value >= limit else "accent"]
        self._pct_label.configure(text=f"{value:.0f}%" if pct is not None else "—", text_color=color)
        self._bar.configure(fg_color=color)
        self._bar.place(relwidth=min(1, value / 100), relheight=1, x=0, y=0)


class StatusLabel(ctk.CTkLabel):
    def __init__(self, parent, theme):
        self._theme = theme
        super().__init__(
            parent,
            text="已读取本地记录",
            font=font(11),
            height=20,
            text_color=theme["text_muted"],
            anchor="e",
        )

    def set_status(self, text, status):
        key = {
            "ready": "text_muted",
            "connecting": "blue",
            "success": "accent",
            "error": "danger",
            "warning": "warning",
        }.get(status, "text_muted")
        self.configure(text=text.removeprefix("● "), text_color=self._theme[key])


class TooltipManager:
    """Tooltip 管理 — 单例窗口，防残留，after 回调可取消"""

    def __init__(self):
        self._tip: ctk.CTkToplevel | None = None
        self._tip_label: ctk.CTkLabel | None = None
        self._widget_text: dict = {}
        self._show_after_id = None
        self._show_widget = None
        self._hide_after_id = None
        self._hide_widget = None
        self._active_widget = None
        self._theme = get_theme("dark")

    def apply_theme(self, theme: dict):
        self._theme = theme
        if self._tip and self._tip.winfo_exists():
            self._tip.configure(fg_color=theme["tooltip_bg"])
            self._tip_label.configure(text_color=theme["text"])

    def _ensure_tip(self, parent) -> ctk.CTkToplevel:
        if self._tip is None or not self._tip.winfo_exists():
            self._tip = ctk.CTkToplevel(parent.winfo_toplevel())
            self._tip.overrideredirect(True)
            self._tip.attributes("-topmost", True)
            self._tip.configure(fg_color=self._theme["tooltip_bg"])
            # 让 tooltip 不拦截鼠标事件，避免抢走源控件的 <Leave>
            try:
                self._tip.wm_attributes("-disabled", True)
            except Exception:
                pass
            self._tip_label = ctk.CTkLabel(
                self._tip,
                text="",
                text_color=self._theme["text"],
                wraplength=280,
                font=("Microsoft YaHei", 11),
                justify="left",
            )
            self._tip_label.pack(padx=14, pady=8)
            self._tip.withdraw()
        return self._tip

    def bind_tooltip(self, widget, text: str):
        self._widget_text[widget] = text
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<Motion>", self._on_motion, add="+")

    # ── 事件 ──
    def _on_enter(self, event):
        self._active_widget = event.widget
        self._cancel_hide()
        self._schedule_show(event.widget)

    def _on_motion(self, event):
        if self._tip and self._tip.winfo_exists() and self._tip.winfo_viewable():
            self._tip.geometry(f"+{event.x_root + 16}+{event.y_root + 14}")

    def _on_leave(self, event):
        self._active_widget = None
        self._cancel_scheduled()
        self._cancel_hide()
        # 短延迟隐藏，给用户回到相邻控件的时间
        self._hide_widget = event.widget
        self._hide_after_id = event.widget.after(250, self._hide_current)

    # ── 调度 ──
    def _schedule_show(self, widget):
        self._cancel_scheduled()
        self._show_widget = widget
        self._show_after_id = widget.after(200, lambda: self._show_for_widget(widget))

    def _cancel_scheduled(self):
        if self._show_after_id and self._show_widget:
            try:
                self._show_widget.after_cancel(self._show_after_id)
            except Exception:
                pass
        self._show_after_id = None
        self._show_widget = None

    def _cancel_hide(self):
        if self._hide_after_id and self._hide_widget:
            try:
                self._hide_widget.after_cancel(self._hide_after_id)
            except Exception:
                pass
        self._hide_after_id = None
        self._hide_widget = None

    def _show_for_widget(self, widget):
        self._show_after_id = None
        self._show_widget = None
        if widget != self._active_widget:
            return
        text = self._widget_text.get(widget, "")
        if not text:
            return
        self._cancel_hide()
        tip = self._ensure_tip(widget)
        self._tip_label.configure(text=text)
        x = widget.winfo_pointerx() + 16
        y = widget.winfo_pointery() + 14
        sw, sh = widget.winfo_screenwidth(), widget.winfo_screenheight()
        if x + 300 > sw:
            x = sw - 310
        if y + 100 > sh:
            y = sh - 110
        tip.geometry(f"+{x}+{y}")
        tip.deiconify()
        tip.lift()

    def _hide_current(self):
        self._hide_after_id = None
        self._hide_widget = None
        if self._tip and self._tip.winfo_exists():
            try:
                self._tip.withdraw()
            except Exception:
                pass

    def destroy_all(self):
        self._active_widget = None
        self._cancel_scheduled()
        self._cancel_hide()
        if self._tip and self._tip.winfo_exists():
            try:
                self._tip.destroy()
            except Exception:
                pass
        self._tip = None
        self._tip_label = None
        self._widget_text.clear()
