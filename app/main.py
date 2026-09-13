"""宿舍能源分析官 — 主界面与入口"""

import datetime
import logging
import os
import sys
import threading
from typing import Optional

import matplotlib
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from tkinter import filedialog, messagebox

import customtkinter as ctk

matplotlib.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
matplotlib.rcParams["axes.unicode_minus"] = False

try:
    import ctypes
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

from .constants import (APP_TITLE, W_CARD, H_CARD, W_COMPACT, H_COMPACT,
                        PEAK_HOUR_START, PEAK_HOUR_END,
                        DEFAULT_PRICE_PER_KWH, DEFAULT_MONTHLY_BUDGET)
from .models import AnalysisResult
from .ui_components import (StatCard, CompactCard, BudgetBar, StatusLabel,
                            TooltipManager)
from .theme import get_theme
from .timeutils import time_utils
from .utils import room_utils, file_utils
from .notify import send_desktop_notification, send_email
from .tray import TrayManager, AutoQueryScheduler
from .core import PowerCore
from .storage import config_manager

logger = logging.getLogger(__name__)

ctk.set_default_color_theme("blue")

# 图表范围选项: (显示名, 天数, 0=全部)
CHART_RANGES = [("7天", 7), ("30天", 30), ("90天", 90), ("全部", 0)]


class ChartHover:
    """matplotlib 悬停提示：显示最近数据点数值与日期"""

    def __init__(self, ax, canvas, theme: dict):
        self.ax = ax
        self.canvas = canvas
        self.theme = theme
        self._points = []  # (x_num, y, label)
        self.annot = ax.annotate(
            "", xy=(0, 0), xytext=(14, 14), textcoords="offset points",
            bbox=dict(boxstyle="round,pad=0.4", fc=theme["tooltip_bg"], ec="none"),
            fontsize=8, color=theme["text"], zorder=99)
        self.annot.set_visible(False)
        self._cid = canvas.mpl_connect("motion_notify_event", self._on_move)

    def register_points(self, xs, ys, labels=None):
        labels = labels or [None] * len(xs)
        for x, y, lbl in zip(xs, ys, labels):
            xnum = float(mdates.date2num(x)) if isinstance(x, datetime.datetime) else float(x)
            self._points.append((xnum, float(y), lbl))

    def clear(self):
        self._points.clear()
        self.annot.set_visible(False)

    def _on_move(self, event):
        if event.inaxes is not self.ax or not self._points:
            if self.annot.get_visible():
                self.annot.set_visible(False)
                self.canvas.draw_idle()
            return
        px, py = self.ax.transData.transform((event.xdata, event.ydata))
        best, best_d2 = None, float("inf")
        for x, y, lbl in self._points:
            tx, ty = self.ax.transData.transform((x, y))
            d2 = (tx - px) ** 2 + (ty - py) ** 2
            if d2 < best_d2:
                best_d2, best = d2, (x, y, lbl)
        if best and best_d2 <= 40 ** 2:
            self.annot.xy = (best[0], best[1])
            self.annot.set_text(best[2] or f"{best[1]:.2f}")
            self.annot.set_visible(True)
        elif self.annot.get_visible():
            self.annot.set_visible(False)
        self.canvas.draw_idle()


class CyberApp(ctk.CTk):
    """主界面"""

    def __init__(self):
        super().__init__()
        self.core = PowerCore()
        self.t = get_theme(self.core.theme_mode)
        ctk.set_appearance_mode(
            "System" if self.core.theme_mode == "system"
            else ("Dark" if self.t["mode"] == "dark" else "Light"))
        self.title(APP_TITLE)
        self.geometry("1000x800")
        self.minsize(900, 700)
        self.configure(fg_color=self.t["bg"])
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.tooltip = TooltipManager()
        self.tooltip.apply_theme(self.t)
        self._chart_type = self.core.chart_type
        self._chart_range_days = 0       # 0 = 全部
        self._tray_tip_shown = False

        self.tray = TrayManager(self, on_query=self._tray_query,
                                on_exit=self.quit_app)
        self.scheduler = AutoQueryScheduler(self, self.core.auto_query_interval_hours)

        self._build_topbar()
        self._build_tabs()
        self._bind_keys()
        self.refresh_all()

        if self.core.minimize_to_tray:
            self.tray.start()
        if self.core.auto_query_interval_hours > 0:
            self.scheduler.start()
        self._start_sync_poll()

    # ── 后台数据同步 ──
    def _start_sync_poll(self, interval_ms: int = 60000):
        """定时感知后台任务写入的新数据（指纹未变时开销可忽略）"""
        self._sync_interval_ms = interval_ms
        self._sync_after_id = self.after(interval_ms, self._poll_background_updates)

    def _poll_background_updates(self):
        try:
            if self.winfo_exists() and self.core.refresh_from_disk():
                self.refresh_all()
                self.lbl_status.set_status("● 已同步后台抓取的新数据", "success")
        except Exception as e:
            logger.debug("后台数据同步检查失败: %s", e)
        finally:
            try:
                self._sync_after_id = self.after(
                    self._sync_interval_ms, self._poll_background_updates)
            except Exception:
                pass

    def _stop_sync_poll(self):
        after_id = getattr(self, "_sync_after_id", None)
        if after_id:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._sync_after_id = None

    # ── 快捷键 ──
    def _bind_keys(self):
        self.bind_all("<Control-q>", lambda e: self.run_fetch())
        self.bind_all("<Control-Shift-Q>", lambda e: self.run_fetch_all())
        self.bind_all("<Control-r>", lambda e: self.refresh_all())
        self.bind_all("<Control-e>", lambda e: self.export_excel())
        self.bind_all("<Control-s>", lambda e: self.export_current())
        self.bind_all("<Control-b>", lambda e: self.toggle_chart_type())
        self.bind_all("<Control-o>", lambda e: self.open_overview())
        self.bind_all("<F5>", lambda e: self.refresh_all())

    # ── 顶部栏 ──
    def _build_topbar(self):
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=(12, 4))
        self.lbl_room = ctk.CTkLabel(
            bar, text=f"📍 监控房间: {self.core.current_room}",
            font=("Microsoft YaHei", 15, "bold"), text_color=self.t["text"])
        self.lbl_room.pack(side="left")
        self.room_select = ctk.CTkComboBox(
            bar, values=[self.core.current_room], width=110,
            command=self.on_room_selected)
        self.room_select.pack(side="left", padx=8)
        btn_add = ctk.CTkButton(bar, text="+", width=36, fg_color="#27AE60",
                                command=self.add_room_dialog)
        btn_add.pack(side="left", padx=2)
        self.tooltip.bind_tooltip(btn_add, "新增房间")
        btn_del = ctk.CTkButton(bar, text="✕", width=36, fg_color="#C0392B",
                                command=self.delete_current_room)
        btn_del.pack(side="left", padx=2)
        self.tooltip.bind_tooltip(btn_del, "删除当前房间")

        lbl_keys = ctk.CTkLabel(
            bar, text="Ctrl+Q查询 | Ctrl+Shift+Q全部 | Ctrl+E导Excel | Ctrl+B切图 | F5刷新",
            font=("Microsoft YaHei", 9), text_color=self.t["text_muted"])
        lbl_keys.pack(side="right", padx=10)

        self.btn_chart_toggle = ctk.CTkButton(
            bar, text="📊 柱状图" if self._chart_type == "line" else "📈 折线图",
            width=90, fg_color="#555", command=self.toggle_chart_type)
        self.btn_chart_toggle.pack(side="right", padx=5)
        self.tooltip.bind_tooltip(self.btn_chart_toggle, "切换图表类型 (Ctrl+B)")

        self.refresh_room_selector()

    # ── 标签页 ──
    def _build_tabs(self):
        self.tabview = ctk.CTkTabview(self, fg_color="transparent")
        self.tabview.pack(fill="both", expand=True, padx=12, pady=(0, 4))

        self.tab_overview = self.tabview.add("📊 概览")
        self.tab_consumption = self.tabview.add("📈 消耗分析")
        self.tab_prediction = self.tabview.add("🔮 预测")
        self.tab_compare = self.tabview.add("🏠 对比")

        self._build_overview_tab()
        self._build_consumption_tab()
        self._build_prediction_tab()
        self._build_compare_tab()
        self._build_bottom_bar()

    # ── 概览标签页 ──
    def _build_overview_tab(self):
        row1 = ctk.CTkFrame(self.tab_overview, fg_color="transparent")
        row1.pack(fill="x", padx=4, pady=4)

        self.card_balance = StatCard(row1, "剩余电量", icon="⚡",
                                     color="#2C3E50", width=W_CARD, height=H_CARD,
                                     unit="度 (实时余额)")
        self.card_balance.pack(side="left", padx=4)
        self.tooltip.bind_tooltip(self.card_balance, "直接从学校服务器获取的最新余额")

        self.card_cost = StatCard(row1, "电费余额", icon="💰",
                                  color="#8E44AD", width=W_CARD, height=H_CARD,
                                  unit="元 (当前估值)")
        self.card_cost.pack(side="left", padx=4)
        self.tooltip.bind_tooltip(
            self.card_cost, f"余额 × 电价(¥{self.core.price_per_kwh}/度) = 剩余金额")

        self.card_days = StatCard(row1, "可用天数", icon="📅",
                                  color="#27AE60", width=W_CARD, height=H_CARD,
                                  unit="预计可用天数")
        self.card_days.pack(side="left", padx=4)
        self.tooltip.bind_tooltip(
            self.card_days,
            "基于历史日均消耗计算的预计可用天数\n充足(>30天) | 正常(7-30天) | 紧张(3-7天) | 紧急(<3天)")

        self.card_prediction = StatCard(row1, "智能预测", icon="🔮",
                                        color="#E67E22", width=W_CARD, height=H_CARD,
                                        unit="预测剩余天数")
        self.card_prediction.pack(side="left", padx=4)

        row2 = ctk.CTkFrame(self.tab_overview, fg_color="transparent")
        row2.pack(fill="x", padx=8, pady=6)

        self.budget_label = ctk.CTkLabel(
            row2, text="💰 本月预算:", font=("Microsoft YaHei", 12, "bold"),
            text_color=self.t["text"])
        self.budget_label.pack(side="left", padx=(0, 8))
        self.budget_bar = BudgetBar(row2, width=300, height=26, theme=self.t)
        self.budget_bar.pack(side="left", padx=4)
        self.tooltip.bind_tooltip(self.budget_bar, "本月电费/预算 进度")

        self.card_recharge = CompactCard(
            row2, "累计充值", "💳", width=W_COMPACT, height=H_COMPACT, theme=self.t)
        self.card_recharge.pack(side="right", padx=4)
        self.card_wow = CompactCard(
            row2, "环比上周", "📈", width=W_COMPACT, height=H_COMPACT, theme=self.t)
        self.card_wow.pack(side="right", padx=4)
        self.card_peak = CompactCard(
            row2, "白天用电", "☀️", width=W_COMPACT, height=H_COMPACT, theme=self.t)
        self.card_peak.pack(side="right", padx=4)

        self.lbl_freshness = ctk.CTkLabel(
            self.tab_overview, text="", font=("Microsoft YaHei", 11),
            text_color=self.t["text_secondary"])
        self.lbl_freshness.pack(anchor="w", padx=20, pady=(6, 0))

        # 图表范围切换
        range_row = ctk.CTkFrame(self.tab_overview, fg_color="transparent")
        range_row.pack(fill="x", padx=16, pady=(2, 0))
        self.range_btn = ctk.CTkSegmentedButton(
            range_row, values=[name for name, _ in CHART_RANGES],
            command=self.on_range_changed)
        self.range_btn.set("全部")
        self.range_btn.pack(side="left")

        self.fig, self.ax = plt.subplots(1, 1, figsize=(6, 2.5), dpi=100)
        self.fig.patch.set_facecolor(self.t["bg"])
        self.ax.set_facecolor(self.t["bg"])
        self.canvas = FigureCanvasTkAgg(self.fig, self.tab_overview)
        self.canvas.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=4)
        self.hover_main = ChartHover(self.ax, self.canvas, self.t)

    def on_range_changed(self, value: str):
        for name, days in CHART_RANGES:
            if name == value:
                self._chart_range_days = days
                break
        if hasattr(self, "_last_result"):
            self._draw_chart(self._last_result)

    # ── 消耗分析标签页 ──
    def _build_consumption_tab(self):
        ctk.CTkLabel(self.tab_consumption, text="📊 近30天每日消耗",
                     font=("Microsoft YaHei", 14, "bold"),
                     text_color=self.t["text"]).pack(anchor="w", padx=16, pady=(12, 4))

        self.fig_consumption, self.ax_consumption = \
            plt.subplots(1, 1, figsize=(6, 2.8), dpi=100)
        self.fig_consumption.patch.set_facecolor(self.t["bg"])
        self.ax_consumption.set_facecolor(self.t["bg"])
        self.canvas_consumption = FigureCanvasTkAgg(
            self.fig_consumption, self.tab_consumption)
        self.canvas_consumption.get_tk_widget().pack(
            fill="both", expand=True, padx=12, pady=4)

        ctk.CTkLabel(self.tab_consumption, text="📋 近3月电费汇总",
                     font=("Microsoft YaHei", 14, "bold"),
                     text_color=self.t["text"]).pack(anchor="w", padx=16, pady=(8, 4))
        self.monthly_frame = ctk.CTkFrame(self.tab_consumption, fg_color="transparent")
        self.monthly_frame.pack(fill="x", padx=16, pady=4)

    # ── 预测标签页 ──
    def _build_prediction_tab(self):
        ctk.CTkLabel(self.tab_prediction, text="🔮 多引擎预测详情",
                     font=("Microsoft YaHei", 14, "bold"),
                     text_color=self.t["text"]).pack(anchor="w", padx=16, pady=(12, 4))

        self.pred_detail_frame = ctk.CTkFrame(
            self.tab_prediction, fg_color=self.t["card_bg"], corner_radius=10)
        self.pred_detail_frame.pack(fill="x", padx=16, pady=4)

        self.pred_detail_text = ctk.CTkLabel(
            self.pred_detail_frame, text="等待数据...", anchor="w", justify="left",
            font=("Microsoft YaHei", 12), text_color=self.t["text_secondary"])
        self.pred_detail_text.pack(padx=16, pady=12, fill="x")

        self.fig_pred, self.ax_pred = plt.subplots(1, 1, figsize=(6, 2.5), dpi=100)
        self.fig_pred.patch.set_facecolor(self.t["bg"])
        self.ax_pred.set_facecolor(self.t["bg"])
        self.canvas_pred = FigureCanvasTkAgg(self.fig_pred, self.tab_prediction)
        self.canvas_pred.get_tk_widget().pack(fill="both", expand=True, padx=12, pady=4)
        self.hover_pred = ChartHover(self.ax_pred, self.canvas_pred, self.t)

        self.monthly_pred_frame = ctk.CTkFrame(self.tab_prediction, fg_color="transparent")
        self.monthly_pred_frame.pack(fill="x", padx=16, pady=8)

    # ── 对比标签页 ──
    def _build_compare_tab(self):
        ctk.CTkLabel(self.tab_compare, text="🏠 多宿舍对比",
                     font=("Microsoft YaHei", 14, "bold"),
                     text_color=self.t["text"]).pack(anchor="w", padx=16, pady=(12, 4))
        self.compare_frame = ctk.CTkScrollableFrame(self.tab_compare)
        self.compare_frame.pack(fill="both", expand=True, padx=16, pady=4)

        self.fig_compare, self.ax_compare = plt.subplots(1, 1, figsize=(6, 2.2), dpi=100)
        self.fig_compare.patch.set_facecolor(self.t["bg"])
        self.ax_compare.set_facecolor(self.t["bg"])
        self.canvas_compare = FigureCanvasTkAgg(self.fig_compare, self.tab_compare)
        self.canvas_compare.get_tk_widget().pack(fill="both", padx=12, pady=4)

    # ── 底部操作栏（两行，防溢出） ──
    def _build_bottom_bar(self):
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(fill="x", padx=12, pady=(4, 8))

        r1 = ctk.CTkFrame(outer, fg_color="transparent")
        r1.pack(fill="x", pady=(0, 4))
        self.lbl_advice = ctk.CTkLabel(
            r1, text="正在分析...", anchor="w", justify="left",
            font=("Microsoft YaHei", 12), text_color=self.t["accent"])
        self.lbl_advice.pack(side="left", padx=(0, 10))
        self.lbl_status = StatusLabel(r1)
        self.lbl_status.pack(side="left", padx=4)
        btn_fetch = ctk.CTkButton(r1, text="获取最新电费", width=130, height=38,
                                  command=self.run_fetch)
        btn_fetch.pack(side="right", padx=6)
        self.tooltip.bind_tooltip(btn_fetch, "从学校服务器获取最新电费余额 (Ctrl+Q)")
        btn_fetch_all = ctk.CTkButton(r1, text="查询全部房间", width=100, height=38,
                                      fg_color="#2d6a4f", command=self.run_fetch_all)
        btn_fetch_all.pack(side="right", padx=4)
        self.tooltip.bind_tooltip(btn_fetch_all, f"依次查询全部已登记房间（Ctrl+Shift+Q）")
        btn_export_xl = ctk.CTkButton(r1, text="导出Excel", width=80, height=38,
                                      fg_color="#2f6d80", command=self.export_excel)
        btn_export_xl.pack(side="right", padx=4)
        self.tooltip.bind_tooltip(btn_export_xl, "导出带格式的 Excel 报表 (Ctrl+E)")
        btn_overview = ctk.CTkButton(r1, text="全局概览", width=80, height=38,
                                     fg_color="#3e6b52", command=self.open_overview)
        btn_overview.pack(side="right", padx=4)

        r2 = ctk.CTkFrame(outer, fg_color="transparent")
        r2.pack(fill="x")
        small_btns = [
            ("导入旧版", "#555", self.import_old_data),
            ("充值管理", "#8E44AD", self.open_recharge_dialog),
            ("生成报表", "#2f6d80", self.open_report_dialog),
            ("导出CSV", "#46607a", self.export_current),
            ("恢复备份", "#7a5d46", self.restore_backup),
            ("日志目录", self.t["card_bg"], self.open_log),
            ("设置", "#4b4b79", self.open_config),
        ]
        for text, color, cmd in small_btns:
            ctk.CTkButton(r2, text=text, width=72, height=32,
                          fg_color=color, command=cmd).pack(side="right", padx=3)

    # ── 房间管理 ──
    def refresh_room_selector(self):
        rooms = self.core.list_rooms() or [self.core.current_room]
        self.room_select.configure(values=rooms)
        if self.core.current_room not in rooms:
            self.core.current_room = rooms[0]
        self.room_select.set(self.core.current_room)
        self.lbl_room.configure(text=f"📍 监控房间: {self.core.current_room}")

    def on_room_selected(self, room_id: str):
        n = room_utils.normalize_room_id(room_id)
        if n == self.core.current_room:
            return
        if self.core.switch_room(n):
            self.lbl_room.configure(text=f"📍 监控房间: {n}")
            self.refresh_all()

    def add_room_dialog(self):
        dlg = ctk.CTkInputDialog(text="输入房间号（例如 1-101）", title="新增房间")
        val = dlg.get_input()
        if val is None:
            return
        n = room_utils.normalize_room_id(val)
        ok, msg = self.core.add_room(n)
        if ok:
            self.refresh_room_selector()
            self.on_room_selected(n)
            messagebox.showinfo("成功", msg)
        else:
            messagebox.showerror("失败", msg)

    def delete_current_room(self):
        rid = self.core.current_room
        if not messagebox.askyesno("确认删除", f"确定删除房间 {rid} 的全部记录吗？"):
            return
        ok, msg = self.core.delete_room(rid)
        if ok:
            self.refresh_room_selector()
            self.refresh_all()
            messagebox.showinfo("成功", msg)
        else:
            messagebox.showerror("失败", msg)

    def open_log(self):
        file_utils.open_directory(file_utils.get_script_directory())

    # ── 操作 ──
    def run_fetch(self):
        self.lbl_status.set_status("● 正在通讯...", "connecting")
        threading.Thread(target=self._fetch_thread, daemon=True).start()

    def run_fetch_all(self):
        """批量查询所有已登记房间"""
        self.lbl_status.set_status("● 正在查询全部房间...", "connecting")
        threading.Thread(target=self._fetch_all_thread, daemon=True).start()

    def _fetch_all_thread(self):
        ok, total, failed = self.core.fetch_all_rooms()
        self.after(0, lambda: self._on_fetch_all_done(ok, total, failed))

    def _on_fetch_all_done(self, ok: int, total: int, failed: str):
        if ok == 0:
            self.lbl_status.set_status("● 全部房间查询失败", "error")
            messagebox.showerror("通讯故障", f"{total} 个房间均查询失败\n\n{failed}")
            return
        if failed:
            self.lbl_status.set_status(f"● 已更新 {ok}/{total} 个房间（部分失败）", "warning")
        else:
            self.lbl_status.set_status(f"● 已更新全部 {ok} 个房间", "success")
        self.refresh_all()

    def _tray_query(self):
        """托盘菜单触发查询（无弹窗）"""
        try:
            self.core.fetch_online()
            self.after(0, self.refresh_all)
        except Exception as e:
            logger.warning("托盘查询异常: %s", e)

    def import_old_data(self):
        ok, msg = self.core.import_legacy()
        if ok:
            messagebox.showinfo("导入成功", msg)
            self.refresh_all()
        else:
            messagebox.showerror("导入失败", msg)

    def import_csv_dialog(self):
        path = filedialog.askopenfilename(
            title="选择 CSV 文件（列: 时间,余额）",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return
        ok, msg = self.core.import_csv(path)
        if ok:
            messagebox.showinfo("导入成功", msg)
            self.refresh_all()
        else:
            messagebox.showerror("导入失败", msg)

    def export_current(self):
        ok, msg = self.core.export_csv()
        if ok:
            messagebox.showinfo("导出成功", f"已导出:\n{msg}")
        else:
            messagebox.showerror("导出失败", msg)

    def export_excel(self):
        ok, msg = self.core.export_excel()
        if ok:
            messagebox.showinfo("导出成功", f"已导出:\n{msg}")
            file_utils.open_directory(os.path.dirname(msg))
        else:
            messagebox.showerror("导出失败", msg)

    def restore_backup(self):
        ok, msg = self.core.restore_backup()
        if ok:
            messagebox.showinfo("恢复成功", msg)
            self.refresh_all()
        else:
            messagebox.showerror("恢复失败", msg)

    def toggle_chart_type(self):
        self._chart_type = "bar" if self._chart_type == "line" else "line"
        self.btn_chart_toggle.configure(
            text="📊 柱状图" if self._chart_type == "line" else "📈 折线图")
        self.core.set_chart_type(self._chart_type)
        if hasattr(self, "_last_result"):
            self._draw_chart(self._last_result)
        else:
            self.refresh_all()

    # ── 充值管理 ──
    def open_recharge_dialog(self):
        win = ctk.CTkToplevel(self)
        win.title(f"充值管理 - {self.core.current_room}")
        win.geometry("560x620")
        t = self.t

        ctk.CTkLabel(win, text="💳 充值记录管理", font=("Microsoft YaHei", 15, "bold"),
                     text_color=t["text"]).pack(pady=(14, 6))

        # 手动新增
        add_frame = ctk.CTkFrame(win, fg_color=t["card_bg"], corner_radius=10)
        add_frame.pack(fill="x", padx=14, pady=6)
        ctk.CTkLabel(add_frame, text="➕ 手动记录充值", font=("Microsoft YaHei", 12, "bold"),
                     text_color=t["text"]).pack(anchor="w", padx=12, pady=(10, 2))
        row = ctk.CTkFrame(add_frame, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=4)
        ent_amount = ctk.CTkEntry(row, width=120, placeholder_text="金额(度)")
        ent_amount.pack(side="left", padx=4)
        ent_time = ctk.CTkEntry(row, width=180, placeholder_text="时间(留空=现在)")
        ent_time.pack(side="left", padx=4)
        ent_note = ctk.CTkEntry(row, width=150, placeholder_text="备注(可选)")
        ent_note.pack(side="left", padx=4)

        # 疑似充值（自动检测）
        ctk.CTkLabel(win, text="🔍 疑似充值（自动检测，点击确认入账）",
                     font=("Microsoft YaHei", 12, "bold"),
                     text_color=t["text"]).pack(anchor="w", padx=16, pady=(10, 2))
        sus_frame = ctk.CTkScrollableFrame(win, height=150)
        sus_frame.pack(fill="x", padx=14, pady=4)

        # 已确认
        ctk.CTkLabel(win, text="✅ 已确认充值记录",
                     font=("Microsoft YaHei", 12, "bold"),
                     text_color=t["text"]).pack(anchor="w", padx=16, pady=(8, 2))
        conf_frame = ctk.CTkScrollableFrame(win, height=150)
        conf_frame.pack(fill="x", padx=14, pady=4)

        def refresh_lists():
            for w in sus_frame.winfo_children():
                w.destroy()
            for w in conf_frame.winfo_children():
                w.destroy()
            suspected = self.core.suspected_recharges_for_room()
            if suspected:
                for s in suspected[-8:]:
                    line = ctk.CTkFrame(sus_frame, fg_color=t["row_bg"])
                    line.pack(fill="x", pady=2)
                    ctk.CTkLabel(line, text=f"{s['time']}  +{s['amount_kwh']:.1f}度",
                                 text_color=t["text"]).pack(side="left", padx=10, pady=6)
                    ctk.CTkButton(
                        line, text="确认", width=64, height=26, fg_color="#27AE60",
                        command=lambda s=s: confirm_one(s)
                    ).pack(side="right", padx=8)
            else:
                ctk.CTkLabel(sus_frame, text="暂无检测到的疑似充值",
                             text_color=t["text_muted"]).pack(pady=10)

            confirmed = self.core.list_recharges()
            if confirmed:
                for c in confirmed[::-1]:
                    line = ctk.CTkFrame(conf_frame, fg_color=t["row_bg"])
                    line.pack(fill="x", pady=2)
                    text = f"{c['time']}  +{c['amount_kwh']:.2f}度"
                    if c.get("note"):
                        text += f" ({c['note']})"
                    ctk.CTkLabel(line, text=text,
                                 text_color=t["text"]).pack(side="left", padx=10, pady=6)
                    ctk.CTkButton(
                        line, text="删除", width=64, height=26, fg_color="#C0392B",
                        command=lambda c=c: delete_one(c)
                    ).pack(side="right", padx=8)
            else:
                ctk.CTkLabel(conf_frame, text="暂无已确认的充值记录",
                             text_color=t["text_muted"]).pack(pady=10)

        def confirm_one(s):
            ok, msg = self.core.add_recharge(s["amount_kwh"], s["time"], "自动确认")
            if ok:
                self.refresh_all()
                refresh_lists()
            else:
                messagebox.showerror("失败", msg)

        def delete_one(c):
            ok, msg = self.core.delete_recharge(c["time"])
            if ok:
                self.refresh_all()
                refresh_lists()
            else:
                messagebox.showerror("失败", msg)

        def add_one():
            try:
                amount = float(ent_amount.get().strip())
            except ValueError:
                messagebox.showerror("失败", "请输入有效金额")
                return
            time_str = ent_time.get().strip() or None
            ok, msg = self.core.add_recharge(amount, time_str, ent_note.get().strip())
            if ok:
                ent_amount.delete(0, "end")
                ent_time.delete(0, "end")
                ent_note.delete(0, "end")
                self.refresh_all()
                refresh_lists()
            else:
                messagebox.showerror("失败", msg)

        ctk.CTkButton(add_frame, text="保存充值", width=120, height=30,
                      fg_color="#27AE60", command=add_one).pack(pady=(4, 10))
        refresh_lists()

    # ── 窗口 ──
    def open_overview(self):
        rows = self.core.get_room_overview()
        win = ctk.CTkToplevel(self)
        win.title("全局概览")
        win.geometry("1080x520")
        t = self.t
        hdr = ctk.CTkFrame(win, fg_color="transparent")
        hdr.pack(fill="x", padx=12, pady=(12, 8))
        for text, w in [("房间", 80), ("余额/度", 80), ("约合/元", 75),
                        ("预计天数", 85), ("人数", 55), ("本月电费", 90),
                        ("人均电费", 90), ("网页时间", 165), ("滞后", 60), ("来源", 90)]:
            ctk.CTkLabel(hdr, text=text, width=w, text_color=t["text_secondary"],
                         font=("Microsoft YaHei", 10, "bold")).pack(side="left")
        body = ctk.CTkScrollableFrame(win)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        if not rows:
            ctk.CTkLabel(body, text="暂无房间数据", text_color=t["text_muted"]).pack(
                anchor="w", padx=8, pady=8)
            return
        for r in rows:
            line = ctk.CTkFrame(body, fg_color=t["row_bg"])
            line.pack(fill="x", pady=4)
            ctk.CTkLabel(line, text=r["room"], width=80, text_color=t["text"]).pack(side="left")
            ctk.CTkLabel(line, text=f"{r['balance']:.2f}", width=80,
                         text_color=t["text"]).pack(side="left")
            ctk.CTkLabel(line, text=f"¥{r['cost_val']:.2f}", width=75,
                         text_color=t["text"]).pack(side="left")
            ctk.CTkLabel(line, text=f"{r['days_left']:.1f}", width=85,
                         text_color=r["risk_color"]).pack(side="left")
            ctk.CTkLabel(line, text=f"{r['members']}人", width=55,
                         text_color=t["text"]).pack(side="left")
            ctk.CTkLabel(line, text=f"¥{r['month_cost']:.2f}", width=90,
                         text_color=t["text"]).pack(side="left")
            ctk.CTkLabel(line, text=f"¥{r['per_person_cost']:.2f}", width=90,
                         text_color=t["accent"]).pack(side="left")
            ctk.CTkLabel(line, text=r["latest_time"], width=165,
                         text_color=t["text_secondary"]).pack(side="left")
            stale = f"{r['stale_days']}天" if r["stale_days"] >= 0 else "--"
            ctk.CTkLabel(line, text=stale, width=60,
                         text_color=t["text_secondary"]).pack(side="left")
            ctk.CTkLabel(line, text=r["time_source"], width=90,
                         text_color=t["text_secondary"]).pack(side="left")

    def open_report_dialog(self):
        win = ctk.CTkToplevel(self)
        win.title("生成报表")
        win.geometry("320x160")
        ctk.CTkLabel(win, text="选择报表周期", font=("Microsoft YaHei", 14, "bold"),
                     text_color=self.t["text"]).pack(pady=(16, 10))

        def run(period: str):
            ok, msg = self.core.generate_report(period)
            if ok:
                messagebox.showinfo("报表生成成功", f"已生成:\n{msg}")
                file_utils.open_directory(os.path.dirname(msg))
                win.destroy()
            else:
                messagebox.showerror("报表生成失败", msg)

        ctk.CTkButton(win, text="近7天周报", command=lambda: run("weekly")).pack(pady=6)
        ctk.CTkButton(win, text="近30天月报", command=lambda: run("monthly")).pack(pady=6)

    def open_config(self):
        cfg = self.core.config.copy()
        rules = cfg.get("alert_rules", {})
        lp = rules.get("low_power", {})
        hc = rules.get("high_consumption", {})
        ob = rules.get("over_budget", {})
        pred = rules.get("prediction", {})
        wh = cfg.get("notify_webhook", {}) or {}
        t = self.t
        win = ctk.CTkToplevel(self)
        win.title("设置")
        win.geometry("580x760")
        form = ctk.CTkScrollableFrame(win)
        form.pack(fill="both", expand=True, padx=12, pady=12)

        def field(label, default, width=500, show=None):
            ctk.CTkLabel(form, text=label, text_color=t["text"]).pack(anchor="w")
            ent = ctk.CTkEntry(form, width=width, show=show)
            ent.insert(0, str(default))
            ent.pack(anchor="w", pady=(0, 10))
            return ent

        ent_api = field("⚙️ API 地址", cfg.get("api_url", ""))
        ent_price = field("💡 电费单价 (元/度)",
                          cfg.get("price_per_kwh", DEFAULT_PRICE_PER_KWH), 200)
        ent_budget = field("💰 月度预算 (元)",
                           cfg.get("monthly_budget", DEFAULT_MONTHLY_BUDGET), 200)
        ent_low = field("⚠️ 低电量阈值(度)", lp.get("threshold", 20), 180)
        ent_low_msg = field("低电量提示语", lp.get("message", ""))
        ent_high = field("📈 高消耗阈值(度/天)", hc.get("threshold", 15), 180)
        ent_high_msg = field("高消耗提示语", hc.get("message", ""))
        ent_ob = field("💸 超预算提醒阈值(%)", ob.get("threshold_pct", 80), 180)
        ent_ob_msg = field("超预算提示语 ({pct} 替换为百分比)", ob.get("message", ""))

        # 预测提醒
        pred_enabled = ctk.BooleanVar(value=bool(pred.get("enabled", True)))
        ctk.CTkCheckBox(form, text="🔮 开启按预测剩余天数提醒", variable=pred_enabled,
                        text_color=t["text"]).pack(anchor="w", pady=2)
        ent_pred = field("预测提醒阈值 (剩余天数 ≤ 此值提醒)",
                         pred.get("threshold_days", 3), 200)

        # 桌面通知
        notify_var = ctk.BooleanVar(value=bool(cfg.get("notify_enabled", True)))
        ctk.CTkCheckBox(form, text="开启低电量桌面通知", variable=notify_var,
                        text_color=t["text"]).pack(anchor="w", pady=4)

        # 宿舍人数
        ctk.CTkLabel(form, text="👥 各宿舍人数（用于人均分摊）",
                     text_color=t["text"]).pack(anchor="w", pady=(4, 2))
        member_entries = {}
        rooms = self.core.list_rooms() or [self.core.current_room]
        members_cfg = cfg.get("room_members", {}) or {}
        for room in rooms:
            row = ctk.CTkFrame(form, fg_color="transparent")
            row.pack(fill="x", pady=1)
            ctk.CTkLabel(row, text=room, width=100, text_color=t["text"]).pack(side="left")
            ent = ctk.CTkEntry(row, width=80)
            ent.insert(0, str(members_cfg.get(room, 4)))
            ent.pack(side="left")
            member_entries[room] = ent

        # 主题
        ctk.CTkLabel(form, text="🎨 外观主题", text_color=t["text"]).pack(anchor="w", pady=(8, 2))
        theme_var = ctk.StringVar(value=cfg.get("theme_mode", "dark"))
        ctk.CTkSegmentedButton(form, values=["深色", "浅色", "跟随系统"],
                               variable=theme_var).pack(anchor="w", pady=4)

        # 自动查询
        ctk.CTkLabel(form, text="⏰ 后台自动查询间隔（需开启托盘常驻）",
                     text_color=t["text"]).pack(anchor="w", pady=(8, 2))
        interval_var = ctk.StringVar(value=str(cfg.get("auto_query_interval_hours", 0)))
        ctk.CTkOptionMenu(form, values=["0", "1", "2", "4", "6", "12"],
                          variable=interval_var, width=120).pack(anchor="w", pady=4)

        # 托盘
        tray_var = ctk.BooleanVar(value=bool(cfg.get("minimize_to_tray", False)))
        ctk.CTkCheckBox(form, text="关闭窗口时最小化到系统托盘（后台继续自动查询）",
                        variable=tray_var, text_color=t["text"]).pack(anchor="w", pady=4)

        # Webhook 推送
        ctk.CTkLabel(form, text="📱 手机推送（Webhook）", text_color=t["text"]).pack(
            anchor="w", pady=(8, 2))
        wh_enabled = ctk.BooleanVar(value=bool(wh.get("enabled", False)))
        ctk.CTkCheckBox(form, text="开启推送", variable=wh_enabled,
                        text_color=t["text"]).pack(anchor="w", pady=2)
        wh_type_var = ctk.StringVar(value=wh.get("type", "serverchan"))
        ctk.CTkSegmentedButton(form, values=["Server酱", "自定义URL"],
                               variable=wh_type_var).pack(anchor="w", pady=4)
        ent_wh_key = field("Server酱 SendKey 或自定义 Webhook URL",
                           wh.get("key", "") or wh.get("url", ""))
        ctk.CTkLabel(form,
                     text="提示: Server酱(https://sct.ftqq.com) 免费注册后把 SendKey 填到上方；\n"
                          "自定义 URL 将收到 POST JSON {title, message}",
                     font=("Microsoft YaHei", 9), text_color=t["text_muted"]).pack(
            anchor="w", pady=(0, 8))

        # 邮件推送
        em = cfg.get("notify_email", {}) or {}
        ctk.CTkLabel(form, text="📧 邮件推送（低电量/告急预警发到邮箱）",
                     text_color=t["text"]).pack(anchor="w", pady=(8, 2))
        em_enabled = ctk.BooleanVar(value=bool(em.get("enabled", False)))
        ctk.CTkCheckBox(form, text="开启邮件预警", variable=em_enabled,
                        text_color=t["text"]).pack(anchor="w", pady=2)
        ent_em_host = field("SMTP 服务器（QQ: smtp.qq.com / 163: smtp.163.com）",
                            em.get("smtp_host", "smtp.qq.com"), 300)
        ent_em_port = field("SMTP 端口（SSL 465 / STARTTLS 587）",
                            em.get("smtp_port", 465), 160)
        ent_em_user = field("发件邮箱账号", em.get("username", ""), 300)
        ent_em_pass = field("SMTP 授权码（不是邮箱登录密码，在邮箱设置里生成）",
                            em.get("password", ""), 300, show="*")
        ent_em_to = field("收件邮箱（多个用逗号分隔，可填自己）",
                          em.get("to_addrs", ""), 300)
        em_ssl_var = ctk.BooleanVar(value=bool(em.get("ssl", True)))
        ctk.CTkCheckBox(form, text="使用 SSL（端口 465 勾选，587 取消）",
                        variable=em_ssl_var, text_color=t["text"]).pack(anchor="w", pady=2)

        def send_test_email():
            trial = {
                "enabled": True,
                "smtp_host": ent_em_host.get().strip(),
                "smtp_port": ent_em_port.get().strip() or 465,
                "ssl": em_ssl_var.get(),
                "username": ent_em_user.get().strip(),
                "password": ent_em_pass.get().strip(),
                "to_addrs": ent_em_to.get().strip(),
            }
            ok_mail = send_email(trial, "⚡ 宿舍能源分析官 - 测试邮件",
                                 "这是一封测试邮件。\n收到即说明邮件预警配置成功，"
                                 "之后低电量/预测告急时会自动发信。")
            if ok_mail:
                messagebox.showinfo("发送成功", f"测试邮件已发送到:\n{trial['to_addrs']}")
            else:
                messagebox.showerror(
                    "发送失败",
                    "请检查: 1) SMTP 服务器与端口 2) 是否勾选 SSL\n"
                    "3) 授权码是否正确（不是登录密码）4) 收件邮箱是否填写")

        ctk.CTkButton(form, text="✉️ 发送测试邮件", width=200, height=32,
                      fg_color="#46607a", command=send_test_email).pack(
            anchor="w", pady=(4, 8))

        # 校历
        ctk.CTkLabel(form, text="📅 校历（每行: 开始日期,结束日期,名称）",
                     text_color=t["text"]).pack(anchor="w")
        txt_cal = ctk.CTkTextbox(form, width=500, height=120)
        cal_lines = [f"{x[0]},{x[1]},{x[2]}" for x in cfg.get("school_calendar", [])
                     if len(x) >= 3]
        txt_cal.insert("1.0", "\n".join(cal_lines))
        txt_cal.pack(anchor="w", pady=(0, 10))

        ctk.CTkButton(form, text="📥 导入CSV补录记录", width=200, height=32,
                      fg_color="#46607a",
                      command=self.import_csv_dialog).pack(anchor="w", pady=4)

        # 数据备份
        ctk.CTkLabel(form, text="💾 数据备份", text_color=t["text"]).pack(
            anchor="w", pady=(10, 2))
        status = self.core.backup_status()
        lbl_backup = ctk.CTkLabel(
            form, text=self._backup_text(status), justify="left",
            font=("Microsoft YaHei", 10), text_color=t["text_secondary"])
        lbl_backup.pack(anchor="w")

        def do_backup():
            ok, msg = self.core.backup_now()
            if ok:
                lbl_backup.configure(text=self._backup_text(self.core.backup_status()))
                messagebox.showinfo("备份完成", f"已备份到:\n{msg}")
            else:
                messagebox.showerror("备份失败", msg)

        ctk.CTkButton(form, text="💾 立即备份", width=200, height=32,
                      fg_color="#7a5d46", command=do_backup).pack(anchor="w", pady=4)

        def save():
            try:
                new_cal = []
                for line in txt_cal.get("1.0", "end").strip().splitlines():
                    parts = [x.strip() for x in line.split(",")]
                    if len(parts) >= 3:
                        new_cal.append([parts[0], parts[1], parts[2]])
                theme_map = {"深色": "dark", "浅色": "light", "跟随系统": "system"}
                wh_type_map = {"Server酱": "serverchan", "自定义URL": "custom"}
                cfg["api_url"] = ent_api.get().strip()
                cfg["default_room"] = self.core.current_room
                cfg["price_per_kwh"] = float(ent_price.get().strip() or DEFAULT_PRICE_PER_KWH)
                cfg["monthly_budget"] = float(ent_budget.get().strip() or DEFAULT_MONTHLY_BUDGET)
                cfg["notify_enabled"] = notify_var.get()
                cfg["alert_rules"] = {
                    "low_power": {
                        "threshold": float(ent_low.get().strip() or 20),
                        "message": ent_low_msg.get().strip() or "⚠️ 电量不足"},
                    "high_consumption": {
                        "threshold": float(ent_high.get().strip() or 15),
                        "message": ent_high_msg.get().strip() or "📈 用电量异常偏高"},
                    "over_budget": {
                        "threshold_pct": float(ent_ob.get().strip() or 80),
                        "message": ent_ob_msg.get().strip() or "💰 本月电费已使用 {pct}%"},
                    "prediction": {
                        "enabled": pred_enabled.get(),
                        "threshold_days": float(ent_pred.get().strip() or 3),
                        "message": "🔮 按当前用电速度，预计 {days} 天内用完电量"},
                }
                cfg["school_calendar"] = new_cal
                cfg["room_members"] = {room: int(ent.get().strip() or 4)
                                       for room, ent in member_entries.items()}
                cfg["theme_mode"] = theme_map.get(theme_var.get(), "dark")
                cfg["auto_query_interval_hours"] = float(interval_var.get() or 0)
                cfg["minimize_to_tray"] = tray_var.get()
                wh_type = wh_type_map.get(wh_type_var.get(), "serverchan")
                wh_cfg = {"type": wh_type, "enabled": wh_enabled.get()}
                if wh_type == "serverchan":
                    wh_cfg["key"] = ent_wh_key.get().strip()
                else:
                    wh_cfg["url"] = ent_wh_key.get().strip()
                cfg["notify_webhook"] = wh_cfg
                cfg["notify_email"] = {
                    "enabled": em_enabled.get(),
                    "smtp_host": ent_em_host.get().strip(),
                    "smtp_port": int(ent_em_port.get().strip() or 465),
                    "ssl": em_ssl_var.get(),
                    "username": ent_em_user.get().strip(),
                    "password": ent_em_pass.get().strip(),
                    "to_addrs": ent_em_to.get().strip(),
                }
                if not config_save(cfg):
                    raise ValueError("保存配置失败")
                theme_changed = (cfg["theme_mode"] != self.core.theme_mode)
                self.core.reload_config()
                win.destroy()
                if theme_changed:
                    self.rebuild()
                else:
                    self.refresh_all()
                messagebox.showinfo("成功", "配置已保存并生效")
            except Exception as e:
                messagebox.showerror("保存失败", str(e))

        ctk.CTkButton(form, text="💾 保存配置", command=save, height=40,
                      fg_color="#27AE60").pack(pady=12)

    # ── 主题重建 ──
    def rebuild(self):
        """主题切换后重建 UI（所有组件用新配色重建）"""
        chart_type, range_days = self._chart_type, self._chart_range_days
        self.t = get_theme(self.core.theme_mode)
        ctk.set_appearance_mode(
            "System" if self.core.theme_mode == "system"
            else ("Dark" if self.t["mode"] == "dark" else "Light"))
        try:
            self.tooltip.destroy_all()
        except Exception:
            pass
        for fig in ("fig", "fig_consumption", "fig_pred", "fig_compare"):
            if hasattr(self, fig):
                try:
                    plt.close(getattr(self, fig))
                except Exception:
                    pass
        for child in self.winfo_children():
            child.destroy()
        self.tooltip = TooltipManager()
        self.tooltip.apply_theme(self.t)
        self._chart_type = chart_type
        self._chart_range_days = range_days
        self.configure(fg_color=self.t["bg"])
        self._build_topbar()
        self._build_tabs()
        self._bind_keys()
        self.refresh_all()

    # ── 后台获取 ──
    def _fetch_thread(self):
        success, balance, msg = self.core.fetch_online()
        self.after(0, lambda: self._on_fetch_done(success, balance, msg))

    def _on_fetch_done(self, success: bool, balance: float, msg: str):
        if success:
            qs = self.core.last_query_info.get("status", "unknown")
            room = self.core.current_room
            status_map = {
                "balance_changed": (f"● {room} 余额已更新: {balance:.2f}", "success"),
                "time_advanced": (f"● {room} 网页时间推进: {balance:.2f}", "success"),
                "confirmed_no_change": (f"● {room} 已确认无变化: {balance:.2f}", "warning"),
            }
            text, status = status_map.get(
                qs, (f"● {room} 查询成功: {balance:.2f}", "success"))
            self.lbl_status.set_status(text, status)
            self.refresh_all()
        else:
            self.lbl_status.set_status("● 刷新失败", "error")
            messagebox.showerror(
                "通讯故障",
                f"{msg}\n\n请确认:\n1) 房间号格式正确\n2) 宿舍在接口中存在且已开通")

    # ── 刷新全部 ──
    def refresh_all(self):
        r = self.core.analyze()
        self._last_result = r
        if not r:
            self._show_empty()
            self._refresh_compare()
            self._update_tray_status(None)
            return
        self._refresh_overview(r)
        self._refresh_consumption(r)
        self._refresh_prediction(r)
        self._refresh_compare()
        self._update_tray_status(r)

    def _update_tray_status(self, r: Optional[AnalysisResult]):
        """托盘悬浮提示显示当前房间余额与可用天数"""
        if not self.tray.icon:
            return
        if r is None:
            self.tray.update_status(f"{APP_TITLE} - {self.core.current_room}: 暂无数据")
            return
        self.tray.update_status(
            f"{self.core.current_room}: {r.current:.1f}度 | 约{r.days_left:.0f}天 | "
            f"本月¥{r.monthly_cost:.0f}")

    def _show_empty(self):
        for card in [self.card_balance, self.card_cost, self.card_days, self.card_prediction]:
            card.update_value("--", sub_text="暂无数据")
        self.card_recharge.set("--", "")
        self.card_wow.set("--", "")
        self.card_peak.set("--", "")
        self.budget_bar.set_pct(0)
        self.lbl_advice.configure(text="暂无足够数据进行分析，请先获取电费信息")
        self.ax.clear()
        self.ax.set_facecolor(self.t["bg"])
        self.ax.text(0.5, 0.5, "暂无数据", ha="center", va="center",
                     transform=self.ax.transAxes, color=self.t["chart_text"], fontsize=12)
        self.canvas.draw_idle()

    # ── 图表样式 ──
    def _style_ax(self, ax, grid_alpha: float = 0.5):
        ax.set_facecolor(self.t["bg"])
        ax.grid(True, color=self.t["grid"], linestyle=":", alpha=grid_alpha)
        ax.tick_params(colors=self.t["chart_text"], labelsize=8)

    def _legend(self, ax):
        handles, labels = ax.get_legend_handles_labels()
        if handles:
            ax.legend(loc="upper right", facecolor=self.t["bg"], edgecolor="none",
                      fontsize=7, labelcolor=self.t["chart_text"])

    def _filter_points(self, dates, vals, days: int):
        """按天数过滤数据点（days<=0 返回全部）"""
        if days <= 0 or len(dates) < 2:
            return dates, vals
        cutoff = datetime.datetime.now() - datetime.timedelta(days=days)
        pts = [(d, v) for d, v in zip(dates, vals) if d and d >= cutoff]
        if len(pts) < 2:
            return dates, vals
        return [p[0] for p in pts], [p[1] for p in pts]

    # ── 共享绘图 ──
    def _draw_daily_bars(self, ax, daily: list, daily_avg: float,
                         hover: Optional[ChartHover] = None) -> bool:
        """绘制每日消耗柱状图（概览/消耗分析页共用）；无数据返回 False"""
        if not daily:
            return False
        dates = [datetime.datetime.strptime(d["date"], "%Y-%m-%d") for d in daily]
        values = [d["consumed"] for d in daily]
        colors = [self.t["chart_bar_hi"] if v > daily_avg * 1.5
                  else self.t["chart_bar"] for v in values]
        bars = ax.bar(dates, values, color=colors, width=0.7, alpha=0.9)
        ax.axhline(y=daily_avg, color="#f39c12", linestyle="--",
                   linewidth=1.2, alpha=0.8, label=f"日均 {daily_avg:.1f}度/天")
        offset = max(0.05, max(values) * 0.01)
        for bar, val in zip(bars, values):
            if val > daily_avg * 1.2:
                ax.text(bar.get_x() + bar.get_width() / 2,
                        bar.get_height() + offset,
                        f"{val:.1f}", ha="center", va="bottom", fontsize=6,
                        color=self.t["chart_text"])
        if hover is not None:
            hover.register_points(
                dates, values,
                [f"{d:%Y-%m-%d}\n{v:.1f}度" for d, v in zip(dates, values)])
        return True

    # ── 概览刷新 ──
    def _refresh_overview(self, r: AnalysisResult):
        self.card_balance.update_value(r.current)
        self.card_cost.update_value(
            r.current_cost, sub_text=f"元 (¥{r.price_per_kwh}/度)")
        days_sub = f"天 ({self._days_desc(r.days_left)})"
        if r.is_holiday_now:
            days_sub = f"天 ({self._days_desc(r.days_left)}, 假期中按{r.effective_avg_note}预估)"
        self.card_days.update_value(
            f"{r.days_left:.1f}", sub_text=days_sub, new_color=r.risk_color)

        if r.predicted_days is not None:
            eng = r.prediction_engine or "预测"
            conf = f"置信度: {r.prediction_confidence:.0%}" if r.prediction_confidence else ""
            self.card_prediction.update_value(
                f"{r.predicted_days:.1f}", sub_text=f"{eng} {conf}")
        else:
            self.card_prediction.update_value("--", sub_text="数据不足")

        self.card_recharge.set(f"{r.total_recharge:.1f}度", "历史累计充值")
        wow = r.week_over_week
        if wow.get("change_pct") is not None:
            arrow = "↑" if wow["trend"] == "up" else "↓"
            color = "#e74c3c" if wow["trend"] == "up" else "#2ecc71"
            self.card_wow.set(f"{arrow}{abs(wow['change_pct']):.1f}%",
                              f"本周{wow['this_week']:.1f} vs 上周{wow['last_week']:.1f}度",
                              color)
        else:
            self.card_wow.set("N/A", "暂无环比数据")
        po = r.peak_offpeak
        self.card_peak.set(f"{po['peak_avg']:.1f}度/天",
                           f"白天({PEAK_HOUR_START}:00-{PEAK_HOUR_END}:00) vs 夜间 {po.get('ratio', '')}")

        self.budget_bar.set_pct(r.budget_pct)
        self.budget_label.configure(
            text=f"💰 本月: ¥{r.monthly_cost:.1f} / ¥{r.monthly_budget:.0f}"
                 f"  |  人均: ¥{r.per_person_cost:.2f} ({r.room_members}人)")

        self.lbl_freshness.configure(text=r.data_freshness_text or "网页时间: --")
        self.lbl_advice.configure(text=self._advice(r))
        self._draw_chart(r)

    def _draw_chart(self, r: AnalysisResult):
        self.ax.clear()
        self._style_ax(self.ax)
        self.hover_main.clear()

        dates, vals = self._filter_points(
            r.history_dates, r.history_vals, self._chart_range_days)

        if self._chart_type == "bar" and len(dates) > 1:
            daily = r.daily_breakdown
            if self._chart_range_days > 0:
                cutoff = (datetime.datetime.now()
                          - datetime.timedelta(days=self._chart_range_days)).date()
                daily = [d for d in daily
                         if datetime.datetime.strptime(d["date"], "%Y-%m-%d").date() >= cutoff]
            if not self._draw_daily_bars(self.ax, daily, r.daily_avg,
                                         hover=self.hover_main):
                self.ax.plot(dates, vals, color=self.t["chart_line"],
                             marker="o", markersize=3, linewidth=2)
                self.hover_main.register_points(
                    dates, vals,
                    [f"{d:%Y-%m-%d}\n{v:.1f}度" for d, v in zip(dates, vals)])
        elif len(dates) > 1:
            self.ax.plot(dates, vals, color=self.t["chart_line"],
                         marker="o", markersize=3, linewidth=2)
            self.ax.fill_between(dates, vals, alpha=0.15, color=self.t["chart_fill"])
            self.hover_main.register_points(
                dates, vals,
                [f"{d:%Y-%m-%d}\n{v:.1f}度" for d, v in zip(dates, vals)])

        if r.forecast_data:
            fd, fv = zip(*r.forecast_data)
            self.ax.plot(fd, fv, color=self.t["chart_pred"], linestyle="--",
                         linewidth=2, alpha=0.7,
                         label=f"预测趋势 ({r.prediction_engine or '预测'})")
            self.hover_main.register_points(
                fd, fv, [f"{d:%Y-%m-%d}\n{v:.1f}度(预测)" for d, v in zip(fd, fv)])

        ut = time_utils.parse_flexible_time(r.last_update_time)
        ft = time_utils.parse_flexible_time(r.last_fetch_time)
        if ut:
            self.ax.axvline(float(mdates.date2num(ut)), color=self.t["axis_line"],
                            linestyle=":", linewidth=1.2, alpha=0.9, label="网页更新时间")
        if ft and (not ut or ft != ut):
            self.ax.axvline(float(mdates.date2num(ft)), color=self.t["axis_line2"],
                            linestyle=":", linewidth=1.2, alpha=0.8, label="本地查询时间")
        self._legend(self.ax)
        if r.history_dates:
            self.fig.autofmt_xdate()
        self.fig.tight_layout()
        self.canvas.draw_idle()

    # ── 消耗分析刷新 ──
    def _refresh_consumption(self, r: AnalysisResult):
        self.ax_consumption.clear()
        self._style_ax(self.ax_consumption, grid_alpha=0.4)
        if not self._draw_daily_bars(self.ax_consumption, r.daily_breakdown,
                                     r.daily_avg):
            self.ax_consumption.text(
                0.5, 0.5, "数据不足", ha="center", va="center",
                transform=self.ax_consumption.transAxes, color=self.t["chart_text"])
        else:
            self._legend(self.ax_consumption)
        self.fig_consumption.autofmt_xdate()
        self.fig_consumption.tight_layout()
        self.canvas_consumption.draw_idle()

        for w in self.monthly_frame.winfo_children():
            w.destroy()
        if r.monthly_summary:
            hdr = ctk.CTkFrame(self.monthly_frame, fg_color="transparent")
            hdr.pack(fill="x")
            for text, w in [("月份", 100), ("消耗(度)", 110), ("电费(元)", 110),
                            ("日均(度)", 100), ("预算占比", 100), ("人均(元)", 100)]:
                ctk.CTkLabel(hdr, text=text, width=w,
                             font=("Microsoft YaHei", 10, "bold"),
                             text_color=self.t["text_secondary"]).pack(side="left")
            for m in r.monthly_summary:
                line = ctk.CTkFrame(self.monthly_frame, fg_color=self.t["row_bg"])
                line.pack(fill="x", pady=2)
                ctk.CTkLabel(line, text=m["month"], width=100,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"{m['consumed_kwh']:.1f}", width=110,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"¥{m['cost']:.2f}", width=110,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"{m['avg_daily']:.2f}", width=100,
                             text_color=self.t["text"]).pack(side="left")
                pct = m["cost"] / r.monthly_budget * 100 if r.monthly_budget > 0 else 0
                color = "#e74c3c" if pct > 80 else "#f39c12" if pct > 60 else "#2ecc71"
                ctk.CTkLabel(line, text=f"{pct:.0f}%", width=100,
                             text_color=color).pack(side="left")
                ctk.CTkLabel(line, text=f"¥{m['cost'] / r.room_members:.2f}", width=100,
                             text_color=self.t["accent"]).pack(side="left")
        else:
            ctk.CTkLabel(self.monthly_frame, text="暂无月度数据",
                         text_color=self.t["text_muted"]).pack(pady=8)

    # ── 预测刷新 ──
    def _refresh_prediction(self, r: AnalysisResult):
        if r.predicted_days is not None:
            lines = [
                f"🔮 预测引擎: {r.prediction_engine or 'N/A'}",
                f"📊 预测剩余: {r.predicted_days:.1f} 天",
                f"🎯 置信度: {r.prediction_confidence:.0%}" if r.prediction_confidence else "",
                f"📝 {r.prediction_confidence_note}",
                f"📈 日均消耗: {r.daily_avg:.2f} 度/天 ({r.effective_avg_note})",
                f"🏠 在住日均: {r.occupied_avg:.2f}" if r.occupied_avg else "",
                f"🏖️ 假期日均: {r.holiday_avg:.2f}" if r.holiday_avg else "",
                f"💰 预计月消耗: ¥{r.monthly_cost:.1f} (预算 ¥{r.monthly_budget:.0f})",
                f"👥 人均本月: ¥{r.per_person_cost:.2f} ({r.room_members}人)",
                f"💡 预测14天花费: 约 {(r.daily_avg * 14 * r.price_per_kwh):.1f} 元",
            ]
            self.pred_detail_text.configure(text="\n".join(filter(None, lines)))
        else:
            self.pred_detail_text.configure(
                text="数据不足，无法进行智能预测\n需要至少10条历史记录")

        self.ax_pred.clear()
        self._style_ax(self.ax_pred, grid_alpha=0.4)
        self.hover_pred.clear()
        if len(r.history_dates) > 1:
            self.ax_pred.plot(r.history_dates, r.history_vals,
                              color=self.t["chart_line"], marker="o", markersize=2,
                              linewidth=1.5, alpha=0.6)
            self.hover_pred.register_points(
                r.history_dates, r.history_vals,
                [f"{d:%Y-%m-%d}\n{v:.1f}度" for d, v in zip(r.history_dates, r.history_vals)])
        if r.forecast_data:
            fd, fv = zip(*r.forecast_data)
            self.ax_pred.plot(fd, fv, color=self.t["chart_pred"], linestyle="--",
                              linewidth=2.5, alpha=0.9,
                              label=f"预测 ({r.prediction_engine})")
            self.ax_pred.fill_between(fd, fv, alpha=0.1, color=self.t["chart_pred"])
            self.hover_pred.register_points(
                fd, fv, [f"{d:%Y-%m-%d}\n{v:.1f}度(预测)" for d, v in zip(fd, fv)])
        self._legend(self.ax_pred)
        if r.history_dates:
            self.fig_pred.autofmt_xdate()
        self.fig_pred.tight_layout()
        self.canvas_pred.draw_idle()

        for w in self.monthly_pred_frame.winfo_children():
            w.destroy()
        if r.monthly_summary:
            for m in r.monthly_summary:
                row = ctk.CTkFrame(self.monthly_pred_frame, fg_color=self.t["card_bg"],
                                   corner_radius=8)
                row.pack(fill="x", pady=3, padx=4)
                ctk.CTkLabel(row, text=f"📅 {m['month']}",
                             font=("Microsoft YaHei", 12, "bold"),
                             text_color=self.t["text"]).pack(side="left", padx=12, pady=8)
                ctk.CTkLabel(row, text=f"消耗 {m['consumed_kwh']:.1f}度",
                             font=("Microsoft YaHei", 11),
                             text_color=self.t["text"]).pack(side="left", padx=8)
                ctk.CTkLabel(row, text=f"¥{m['cost']:.2f}",
                             font=("Microsoft YaHei", 13, "bold"),
                             text_color=self.t["accent"]).pack(side="left", padx=8)
                ctk.CTkLabel(row, text=f"日均 {m['avg_daily']:.2f}度",
                             font=("Microsoft YaHei", 10),
                             text_color=self.t["text_secondary"]).pack(side="left", padx=8)

    # ── 对比刷新 ──
    def _refresh_compare(self):
        rows = self.core.get_room_overview()
        for w in self.compare_frame.winfo_children():
            w.destroy()
        if not rows:
            ctk.CTkLabel(self.compare_frame, text="暂无房间数据",
                         text_color=self.t["text_muted"]).pack(pady=12)
        else:
            hdr = ctk.CTkFrame(self.compare_frame, fg_color="transparent")
            hdr.pack(fill="x")
            for text, w in [("房间", 90), ("余额/度", 90), ("日均", 80),
                            ("预计天数", 90), ("本月电费", 100), ("人均电费", 100)]:
                ctk.CTkLabel(hdr, text=text, width=w,
                             font=("Microsoft YaHei", 11, "bold"),
                             text_color=self.t["text_secondary"]).pack(side="left")
            for r in rows:
                line = ctk.CTkFrame(self.compare_frame, fg_color=self.t["row_bg"])
                line.pack(fill="x", pady=3)
                ctk.CTkLabel(line, text=r["room"], width=90,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"{r['balance']:.2f}", width=90,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"{r['daily_avg']:.2f}度/天", width=80,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"{r['days_left']:.1f}天", width=90,
                             text_color=r["risk_color"]).pack(side="left")
                ctk.CTkLabel(line, text=f"¥{r['month_cost']:.2f}", width=100,
                             text_color=self.t["text"]).pack(side="left")
                ctk.CTkLabel(line, text=f"¥{r['per_person_cost']:.2f} ({r['members']}人)",
                             width=100, text_color=self.t["accent"]).pack(side="left")

        # 对比柱状图: 本月电费
        self.ax_compare.clear()
        self._style_ax(self.ax_compare, grid_alpha=0.4)
        if rows:
            rooms = [r["room"] for r in rows]
            costs = [r["month_cost"] for r in rows]
            colors = [self.t["chart_bar"] if c > 0 else self.t["text_muted"]
                      for c in costs]
            bars = self.ax_compare.bar(rooms, costs, color=colors, width=0.5, alpha=0.9)
            for bar, val in zip(bars, costs):
                self.ax_compare.text(
                    bar.get_x() + bar.get_width() / 2, bar.get_height() + 1,
                    f"¥{val:.1f}", ha="center", va="bottom", fontsize=8,
                    color=self.t["chart_text"])
            self.ax_compare.set_ylabel("本月电费(元)", color=self.t["chart_text"],
                                        fontsize=8)
        else:
            self.ax_compare.text(0.5, 0.5, "暂无数据", ha="center", va="center",
                                 transform=self.ax_compare.transAxes,
                                 color=self.t["chart_text"])
        self.fig_compare.tight_layout()
        self.canvas_compare.draw_idle()

    # ── 辅助 ──
    @staticmethod
    def _days_desc(d: float) -> str:
        if d > 30:
            return "充足"
        if d > 7:
            return "正常"
        if d > 3:
            return "紧张"
        return "紧急"

    def _backup_text(self, status: dict) -> str:
        days = self.core.config.get("auto_backup_days", 30)
        if not status.get("count"):
            return f"最近备份: 从未备份（每日自动备份，保留 {days} 天）"
        return (f"最近备份: {status['latest_time']}（{status['latest_ago']}）\n"
                f"共 {status['count']} 份，每日自动备份，保留 {days} 天")

    def _advice(self, r: AnalysisResult) -> str:
        lines = [
            (f"📊 空置基线: {r.standby:.2f} 度/天 ({r.standby_note})"
             if r.standby is not None else f"📊 空置基线: {r.standby_note}"),
            f"📈 日均消耗: {r.daily_avg} 度/天 ({r.effective_avg_note})",
            f"🕘 {r.data_freshness_text}",
        ]
        if r.predicted_days is not None and r.predicted_days < 7:
            lines.append(f"⚠️ 预测仅剩 {r.predicted_days:.1f} 天，建议尽快充值")
        else:
            lines.append("✅ 电量仍在安全范围")
        # 预算提醒由可配置的 alert_rules.over_budget 负责，这里不再重复一遍
        if r.alerts:
            lines.extend(r.alerts[:3])
        return " | ".join(lines)

    # ── 窗口生命周期 ──
    def _on_close(self):
        if self.core.minimize_to_tray:
            if not self.tray.icon:
                self.tray.start()
            self.withdraw()
            if not self._tray_tip_shown:
                self._tray_tip_shown = True
                send_desktop_notification(
                    "⚡ 已最小化到托盘",
                    "软件仍在后台运行并定时查询电费\n双击托盘图标可重新打开窗口")
            return
        self.quit_app()

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def quit_app(self):
        try:
            self._stop_sync_poll()
            if self.scheduler:
                self.scheduler.stop()
            if self.tray:
                self.tray.stop()
            if self.tooltip:
                self.tooltip.destroy_all()
        except Exception:
            pass
        self.destroy()


def config_save(cfg: dict) -> bool:
    """设置面板保存入口（避免 UI 直接依赖存储模块）"""
    return config_manager.save(cfg)


def main(argv: Optional[list] = None) -> int:
    """程序入口"""
    args = list(sys.argv if argv is None else argv)
    silent = "--silent" in args
    logging.basicConfig(
        level=logging.WARNING if silent else logging.INFO,
        format="%(levelname)s: %(message)s")
    if silent:
        return _run_silent()
    try:
        app = CyberApp()
        app.core.auto_backup()          # 按配置间隔自动备份（后台任务也会备份）
        app.mainloop()
        return 0
    except Exception as e:
        import traceback
        with open("error.log", "w", encoding="utf-8") as f:
            f.write(f"启动失败:\n{type(e).__name__}: {e}\n")
            traceback.print_exc(file=f)
        input("按Enter键退出...")
        return 1


def _run_silent() -> int:
    """静默模式：不创建界面，直接抓取一轮（等价于后台任务，供计划任务调用）"""
    from .api import APIClient
    from .constants import DEFAULT_API_URL
    from .service import run_fetch_once

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    cfg = config_manager.load()
    client = APIClient(str(cfg.get("api_url") or DEFAULT_API_URL), timeout=10.0)
    summary = run_fetch_once(cfg, client)
    return 0 if summary.ok_count else 1


if __name__ == "__main__":
    sys.exit(main())
