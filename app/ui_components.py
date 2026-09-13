"""可复用 UI 组件（支持主题配色）"""

from typing import Optional

import customtkinter as ctk

from .theme import get_theme, CARD_COLORS, BAR_GREEN, BAR_ORANGE, BAR_RED


class StatCard(ctk.CTkFrame):
    """数据卡片（饱和深色底，两主题通用）"""

    def __init__(self, parent, title: str, value: str = "--", unit: str = "",
                 color: str = "#1f6aa5", icon: str = "⚡",
                 width: int = 200, height: int = 120):
        super().__init__(parent, fg_color=color, corner_radius=12,
                         width=width, height=height)
        self.pack_propagate(False)
        self.default_color = color

        self.lbl_title = ctk.CTkLabel(
            self, text=f"{icon} {title}",
            font=("Microsoft YaHei", 12, "bold"), text_color="#e0e0e0")
        self.lbl_title.pack(anchor="w", padx=15, pady=(12, 0))

        self.lbl_value = ctk.CTkLabel(
            self, text=value, font=("Impact", 30), text_color="white")
        self.lbl_value.pack(anchor="w", padx=15, pady=(2, 0))

        self.lbl_unit = ctk.CTkLabel(
            self, text=unit, font=("Microsoft YaHei", 11), text_color="#cccccc")
        self.lbl_unit.pack(anchor="w", padx=15, pady=(0, 10))

    def update_value(self, val, sub_text: Optional[str] = None,
                     new_color: Optional[str] = None):
        display = f"{val:.2f}" if isinstance(val, (int, float)) else str(val)
        self.lbl_value.configure(text=display)
        if sub_text is not None:
            self.lbl_unit.configure(text=sub_text)
        if new_color:
            self.configure(fg_color=new_color)
        elif new_color is None and self.default_color:
            self.configure(fg_color=self.default_color)

    def reset_color(self):
        self.configure(fg_color=self.default_color)


class CompactCard(ctk.CTkFrame):
    """紧凑型小卡片 — 趋势指标（跟随主题）"""

    def __init__(self, parent, title: str, icon: str = "📊",
                 color: Optional[str] = None, width: int = 160, height: int = 80,
                 theme: Optional[dict] = None):
        t = theme or get_theme("dark")
        bg = color if color is not None else t["card_bg"]
        super().__init__(parent, fg_color=bg, corner_radius=10,
                         width=width, height=height)
        self.pack_propagate(False)
        self.default_color = bg
        self._theme = t

        self.lbl_title = ctk.CTkLabel(
            self, text=f"{icon} {title}", font=("Microsoft YaHei", 10),
            text_color=t["text_secondary"])
        self.lbl_title.pack(anchor="w", padx=10, pady=(8, 0))

        self.lbl_value = ctk.CTkLabel(
            self, text="--", font=("Impact", 22), text_color=t["text"])
        self.lbl_value.pack(anchor="w", padx=10, pady=(2, 0))

        self.lbl_sub = ctk.CTkLabel(
            self, text="", font=("Microsoft YaHei", 9), text_color=t["text_muted"])
        self.lbl_sub.pack(anchor="w", padx=10, pady=(0, 6))

    def set(self, value: str, sub: str = "", color: str = None):
        self.lbl_value.configure(text=value)
        self.lbl_sub.configure(text=sub)
        if color:
            self.configure(fg_color=color)
        else:
            self.configure(fg_color=self.default_color)

    def apply_theme(self, theme: dict):
        self._theme = theme
        self.configure(fg_color=theme["card_bg"])
        self.default_color = theme["card_bg"]
        self.lbl_title.configure(text_color=theme["text_secondary"])
        self.lbl_value.configure(text_color=theme["text"])
        self.lbl_sub.configure(text_color=theme["text_muted"])


class BudgetBar(ctk.CTkFrame):
    """预算进度条（跟随主题）"""

    def __init__(self, parent, width: int = 360, height: int = 24,
                 theme: Optional[dict] = None):
        t = theme or get_theme("dark")
        super().__init__(parent, fg_color=t["bg"], corner_radius=4,
                         width=width, height=height)
        self.pack_propagate(False)
        self._max_width = width - 8
        self._theme = t
        self._bar = ctk.CTkFrame(self, fg_color=BAR_GREEN, corner_radius=3,
                                 width=2, height=height - 8)
        self._bar.place(x=4, y=4)
        self._pct_label = ctk.CTkLabel(
            self, text="0%", font=("Impact", 10), text_color=t["text"])
        self._pct_label.place(relx=0.5, rely=0.5, anchor="center")

    def set_pct(self, pct: float):
        pct = max(0, min(100, pct))
        bar_w = max(2, int(self._max_width * pct / 100))
        self._bar.configure(width=bar_w)
        self._pct_label.configure(text=f"{pct:.0f}%")
        if pct > 80:
            self._bar.configure(fg_color=BAR_RED)
        elif pct > 60:
            self._bar.configure(fg_color=BAR_ORANGE)
        else:
            self._bar.configure(fg_color=BAR_GREEN)

    def apply_theme(self, theme: dict):
        self._theme = theme
        self.configure(fg_color=theme["bg"])
        self._pct_label.configure(text_color=theme["text"])


class StatusLabel(ctk.CTkLabel):
    """状态标签"""

    STATUS_COLORS = {
        "ready": "gray", "connecting": "#3498db",
        "success": "#2ecc71", "error": "#e74c3c", "warning": "#f1c40f",
    }

    def __init__(self, parent, initial_text: str = "● 系统就绪",
                 initial_status: str = "ready"):
        super().__init__(parent, text=initial_text,
                         text_color=self.STATUS_COLORS.get(initial_status, "gray"))
        self._status = initial_status

    def set_status(self, text: str, status: str):
        self.configure(text=text,
                       text_color=self.STATUS_COLORS.get(status, "gray"))
        self._status = status


class TooltipManager:
    """Tooltip 管理 — 单例窗口，防残留，after 回调可取消"""

    def __init__(self):
        self._tip: Optional[ctk.CTkToplevel] = None
        self._tip_label: Optional[ctk.CTkLabel] = None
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
            self._tip = ctk.CTkToplevel(parent)
            self._tip.overrideredirect(True)
            self._tip.attributes("-topmost", True)
            self._tip.configure(fg_color=self._theme["tooltip_bg"])
            # 让 tooltip 不拦截鼠标事件，避免抢走源控件的 <Leave>
            try:
                self._tip.wm_attributes("-disabled", True)
            except Exception:
                pass
            self._tip_label = ctk.CTkLabel(
                self._tip, text="", text_color=self._theme["text"], wraplength=280,
                font=("Microsoft YaHei", 11), justify="left")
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
        self._show_after_id = widget.after(
            200, lambda: self._show_for_widget(widget))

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
