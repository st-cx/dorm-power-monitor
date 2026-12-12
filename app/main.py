"""Desktop controller. Headless collection continues to use app.service."""

import datetime
import logging
import os
import queue
import sys
import threading
from tkinter import filedialog, messagebox

import customtkinter as ctk

from .constants import APP_TITLE
from .core import PowerCore
from .decisions import reading_outdated, reading_status
from .models import AnalysisResult
from .notify import send_desktop_notification
from .service import run_silent as _run_silent
from .storage import config_manager
from .theme import get_theme
from .tray import AutoQueryScheduler, TrayManager
from .ui.charts import ChartHover
from .ui.dashboard import CHART_RANGES, Dashboard
from .ui.kit import button, fit_window, label
from .ui.shell import (
    COMPARE,
    HISTORY,
    HOME,
    INSIGHTS,
    LEDGER,
    PAGES,
    PLAN,
    TOOLS,
    USAGE,
    Navigation,
)
from .ui_components import TooltipManager
from .utils import file_utils, room_utils

__all__ = ["CyberApp", "main", "ChartHover", "CHART_RANGES"]

logger = logging.getLogger(__name__)


class CyberApp(ctk.CTk):
    """Own the active room, navigation state, background jobs and modal actions."""

    def __init__(self):
        super().__init__()
        self.core = PowerCore()
        self.title(APP_TITLE)
        fit_window(self, 1120, 775, (900, 630))
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._chart_type = self.core.chart_type
        self._chart_range_days = 30
        self._tray_tip_shown = False
        self._fetch_in_progress = False
        self._closing = False
        self._model_request = None
        self._model_result = None
        self._ui_queue = queue.SimpleQueue()
        self._worker_threads = set()
        self._workers_lock = threading.Lock()

        self.tray = TrayManager(self, on_query=self._tray_query, on_exit=self.quit_app)
        self.scheduler = AutoQueryScheduler(self, self.core.auto_query_interval_hours)

        self._last_result = None
        self._render_date = datetime.date.today()
        self._bind_keys()
        self._set_icon()
        self._build_window(HOME)
        self._apply_background_settings()
        self._update_tray_status(self._last_result)
        self._start_sync_poll()
        self.after(90, self._drain_ui_queue)

    def _set_icon(self):
        from PIL import ImageTk

        from .ui.art import vector

        self._app_icon = ImageTk.PhotoImage(vector("brand", "#64E8BE", 32), master=self)
        self.iconphoto(True, self._app_icon)
        self.after(300, lambda: self.iconphoto(True, self._app_icon))

    def _build_window(self, selected):
        self.t = get_theme(self.core.theme_mode)
        ctk.set_appearance_mode(self.t["mode"])
        self.configure(fg_color=self.t["bg"])
        self.tooltip = TooltipManager()
        self.tooltip.apply_theme(self.t)
        self.tabview = Navigation(self)
        self.views = {}
        self._create_page(HOME)
        self.tabview.pages[HOME].pack(fill="both", expand=True)
        self.tabview.set(selected)

    @property
    def insights_view(self):
        if INSIGHTS not in self.views:
            self._create_page(INSIGHTS)
        return self.views[INSIGHTS]

    @property
    def history_view(self):
        if HISTORY not in self.views:
            self._create_page(HISTORY)
        return self.views[HISTORY]

    def _create_page(self, key):
        parent = self.tabview.page(key)
        if key == HOME:
            self.tab_overview = parent
            view = self.dashboard = Dashboard(parent, self)
        elif key == INSIGHTS:
            from .ui.insights_view import InsightsView

            view = InsightsView(parent, self)
        elif key == HISTORY:
            from .ui.query_history_view import QueryHistoryView

            view = QueryHistoryView(parent, self)
        elif key == LEDGER:
            from .ui.payments_view import PaymentsView

            view = self.payments_view = PaymentsView(parent, self)
        elif key == TOOLS:
            from .ui.tools_view import ToolsView

            view = ToolsView(parent, self)
        else:
            from .ui.analysis_views import Consumption, Forecast, Rooms

            view = {USAGE: Consumption, PLAN: Forecast, COMPARE: Rooms}[key](parent, self)
        self.views[key] = view

    def rebuild(self):
        selected = self.tabview.get()
        previous = self.views[selected]
        self.tooltip.destroy_all()
        for widget in self.winfo_children():
            widget.destroy()
        self._build_window(selected)
        current = self.views[selected]
        if selected in (USAGE, INSIGHTS):
            current.days = previous.days
            value = (
                f"近{current.days}天"
                if selected == INSIGHTS
                else f"{current.days}天"
                if current.days
                else "全部"
            )
            current.range_select.set(value)
        elif selected == PLAN:
            current.horizon = previous.horizon
            current.percent = previous.percent
            current.duration.set(f"{current.horizon} 天")
            current.factor.set({80: "少用 20%", 100: "当前用量", 120: "多用 20%"}[current.percent])
        elif selected == LEDGER:
            current.period = previous.period
        elif selected == HISTORY:
            current.room_filter = previous.room_filter
            current.status_filter = previous.status_filter
            current.room_select.set(current.room_filter)
            current.status_select.set(current.status_filter)
        if selected in (USAGE, INSIGHTS, PLAN, LEDGER, HISTORY):
            self.refresh_all()

    def toggle_theme(self):
        mode = "light" if self.t["mode"] == "dark" else "dark"
        if config_manager.set("theme_mode", mode):
            self.core.config["theme_mode"] = mode
            self.rebuild()
        else:
            self.lbl_status.set_status("主题保存失败，请检查写入权限", "error")

    def _bind_keys(self):
        commands = {
            "<Control-q>": self.run_fetch,
            "<Control-Shift-Q>": self.run_fetch_all,
            "<Control-r>": self.refresh_all,
            "<Control-e>": self.export_excel,
            "<Control-s>": self.export_current,
            "<Control-b>": self.toggle_chart_type,
            "<Control-o>": self.open_overview,
            "<Control-comma>": self.open_config,
            "<F5>": self.refresh_all,
        }
        for key, command in commands.items():
            self.bind(key, lambda e, func=command: func())
        for i, page in enumerate(PAGES, 1):
            self.bind(f"<Alt-Key-{i}>", lambda e, k=page: self.tabview.set(k))

    def _on_tab_changed(self):
        if not self._closing:
            self.refresh_all()

    def refresh_all(self):
        if self._closing:
            return
        self._last_result = r = self.core.analyze()
        if tuple(self.room_select.cget("values")) != tuple(
            sorted(self.core.data) or [self.core.current_room]
        ):
            self.refresh_room_selector()
            self._last_result = r = self.core.analyze()
        self._render_date = datetime.date.today()
        self.tabview.date()
        self._show_advice(r)
        key = self.tabview.get()
        if not r:
            # On room switch discard chart contents even for previously visited hidden pages.
            for name in (HOME, USAGE, PLAN):
                if name in self.views and name != key:
                    self.views[name].refresh(None)
        if key in (HISTORY, INSIGHTS, TOOLS, LEDGER, COMPARE):
            self.views[key].refresh()
        else:
            self.views[key].refresh(r)
        self._update_tray_status(r)

    def _show_advice(self, r):
        _, message, tone = reading_status(r, self.core.config.get("alert_rules", {}))
        if self.tabview.get() == LEDGER:
            message = "仅按有付款凭据的金额计算。修改分摊人数请打开偏好设置。"
            tone = "text_muted"
        elif self.tabview.get() == HISTORY:
            message = "读数没有变化时仍会留下成功查询记录。"
            tone = "text_muted"
        elif self.tabview.get() == TOOLS:
            message = "备份包含个人配置，请妥善保存。"
            tone = "text_muted"
        elif self.tabview.get() == COMPARE:
            message = "各房间按各自的读数时间和日均用电估算。"
            tone = "text_muted"
        self.lbl_advice.configure(
            text=message, text_color=self.t[tone if tone in ("warning", "danger") else "text_muted"]
        )

    def _start_sync_poll(self, interval_ms=60000):
        self._sync_interval_ms = interval_ms
        self._sync_after_id = self.after(interval_ms, self._poll_background_updates)

    def _poll_background_updates(self):
        if self._closing:
            return
        self._stop_sync_poll()
        try:
            if (
                self.core.theme_mode == "system"
                and get_theme("system")["mode"] != self.t["mode"]
                and not self.grab_current()
            ):
                self.rebuild()
            elif self.core.refresh_from_disk():
                self.refresh_room_selector()
                self.refresh_all()
                self.lbl_status.set_status("已同步后台记录", "success")
            elif self._render_date != datetime.date.today() or self.tabview.get() == PLAN:
                self.refresh_all()
            else:
                self._show_advice(self._last_result)
                if self.tabview.get() == HOME:
                    self.dashboard.observation(self._last_result)
                elif self.tabview.get() == HISTORY:
                    self.history_view.refresh()
        except Exception:
            logger.exception("同步后台记录失败")
            self.lbl_status.set_status("同步失败，请按 F5 重试", "error")
        finally:
            if not self._closing:
                self._start_sync_poll(self._sync_interval_ms)

    def _stop_sync_poll(self):
        after_id = getattr(self, "_sync_after_id", None)
        if after_id:
            try:
                self.after_cancel(after_id)
            except Exception:
                pass
            self._sync_after_id = None

    def _post_to_ui(self, callback):
        """工作线程只通过这里回到界面线程；退出后不再访问已销毁控件。"""
        if not self._closing:
            self._ui_queue.put(callback)

    def _drain_ui_queue(self):
        while not self._closing:
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                logger.exception("刷新界面失败")
        if not self._closing:
            self.after(100, self._drain_ui_queue)

    def _start_worker(self, target):
        if self._closing:
            return
        worker = None

        def run():
            try:
                target()
            finally:
                with self._workers_lock:
                    self._worker_threads.discard(worker)

        worker = threading.Thread(target=run, daemon=True)
        with self._workers_lock:
            self._worker_threads.add(worker)
        worker.start()

    def _filter_points(self, dates, vals, days: int):
        """按天数过滤数据点（days<=0 返回全部）"""
        if days <= 0:
            return dates, vals
        cutoff = datetime.datetime.combine(
            datetime.date.today() - datetime.timedelta(days=days - 1), datetime.time.min
        )
        pts = [(d, v) for d, v in zip(dates, vals, strict=True) if d and d >= cutoff]
        return [p[0] for p in pts], [p[1] for p in pts]

    def on_range_changed(self, value):
        self._chart_range_days = dict(CHART_RANGES).get(value, self._chart_range_days)
        if getattr(self, "_last_result", None) is not None:
            self.dashboard.draw(self._last_result)

    def toggle_chart_type(self):
        self._chart_type = "bar" if self._chart_type == "line" else "line"
        self.core.set_chart_type(self._chart_type)
        if self.tabview.get() != HOME:
            self.tabview.set(HOME)
        else:
            self.dashboard.draw(self._last_result)

    def refresh_room_selector(self):
        rooms = self.core.list_rooms() or [self.core.current_room]
        self.room_select.configure(values=rooms)
        if self.core.current_room not in rooms:
            self.core.switch_room(rooms[0])
        self.room_select.set(self.core.current_room)

    def on_room_selected(self, room_id: str):
        n = room_utils.normalize_room_id(room_id)
        if n == self.core.current_room:
            self.refresh_all()
            return
        if self.core.switch_room(n):
            self.room_select.set(n)
            self.refresh_all()
        else:
            self.room_select.set(self.core.current_room)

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
        if self._fetch_in_progress:
            self.lbl_status.set_status("请等查询结束后再删除", "warning")
            return
        try:
            safe, info = self.core.backup_now()
            if safe:
                safe, info = self.core.verify_backup(info)
        except Exception as error:
            safe, info = False, str(error)
        if not safe:
            messagebox.showerror("无法建立备份", info, parent=self)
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
    def _begin_fetch(self, status_text: str) -> bool:
        """防止按钮/快捷键连按产生多条并发网络请求。"""
        if self._closing:
            return False
        if self._fetch_in_progress:
            self.lbl_status.set_status("● 查询正在进行，请稍候", "warning")
            return False
        self._fetch_in_progress = True
        self.btn_fetch.configure(state="disabled")
        self.btn_fetch_all.configure(state="disabled")
        self.btn_fetch.configure(text="查询中…")
        self.lbl_status.set_status(status_text, "connecting")
        return True

    def _finish_fetch(self):
        self._fetch_in_progress = False
        if self._closing:
            return
        self.btn_fetch.configure(state="normal", text="查询余额")
        self.btn_fetch_all.configure(state="normal")

    def run_fetch(self):
        if not self._begin_fetch("● 正在查询学校余额…"):
            return
        room = self.core.current_room
        self._start_worker(lambda: self._fetch_thread(room))

    def run_fetch_all(self):
        """批量查询所有已登记房间"""
        if not self._begin_fetch("● 正在查询全部房间..."):
            return
        self._start_worker(self._fetch_all_thread)

    def _fetch_all_thread(self):
        try:
            ok, total, failed = self.core.fetch_all_rooms()
        except Exception as exc:
            logger.exception("批量查询异常")
            ok, total, failed = 0, 0, f"查询异常: {exc}"
        self._post_to_ui(lambda: self._on_fetch_all_done(ok, total, failed))

    def _on_fetch_all_done(self, ok: int, total: int, failed: str):
        self._finish_fetch()
        if ok == 0:
            self.lbl_status.set_status("● 全部房间查询失败", "error")
            if self.tabview.get() == HISTORY:
                self.history_view.refresh()
            return
        if failed:
            self.lbl_status.set_status(f"● 已更新 {ok}/{total} 个房间（部分失败）", "warning")
        else:
            self.lbl_status.set_status(f"● 已更新全部 {ok} 个房间", "success")
        self.refresh_all()

    def _tray_query(self):
        """托盘菜单触发查询（无弹窗）"""

        def start():
            if self._begin_fetch("● 托盘查询中..."):
                room = self.core.current_room
                self._start_worker(lambda: self._fetch_thread(room))

        self._post_to_ui(start)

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
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
        )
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
        from .ui.backup_manager import BackupManagerWindow

        BackupManagerWindow(self, self.core, self.t, self._after_restore)

    def _after_restore(self):
        self._apply_background_settings()
        self._chart_type = self.core.chart_type
        self.rebuild()

    def _apply_background_settings(self):
        self._configure_scheduler()
        if self.core.minimize_to_tray:
            self.tray.start()
        else:
            self.tray.stop()

    def open_recharge_dialog(self):
        from .ui.recharge_ledger import open_recharge_dialog

        return open_recharge_dialog(self)

    def open_overview(self):
        from .ui.analysis_views import open_overview

        return open_overview(self)

    def open_report_dialog(self):
        win = ctk.CTkToplevel(self)
        win.title("导出用电报表")
        win.configure(fg_color=self.t["bg"])
        win.geometry("388x178")
        win.transient(self)
        win.grab_set()
        label(win, "导出用电报表", self.t["text"], 18, True).pack(anchor="w", padx=22, pady=(20, 2))
        label(
            win,
            f"{self.core.current_room}   ·   HTML 文件含电量曲线和预估电费",
            self.t["text_secondary"],
            12,
        ).pack(anchor="w", padx=22)

        def run(period):
            win.destroy()
            self.export_period(period)

        button(win, self.t, "近 7 天周报", lambda: run("weekly"), width=148, style="primary").pack(
            side="left", padx=(22, 10)
        )
        button(win, self.t, "近 30 天月报", lambda: run("monthly"), width=148).pack(side="left")

    def export_period(self, period):
        try:
            ok, msg = self.core.generate_report(period)
        except Exception as exc:
            ok, msg = False, str(exc)
        if ok:
            messagebox.showinfo("报表已保存", msg, parent=self)
            file_utils.open_directory(os.path.dirname(msg))
        else:
            messagebox.showerror("报表生成失败", msg, parent=self)

    def open_config(self):
        from .ui.settings_window import SettingsWindow

        return SettingsWindow(
            self,
            self.core,
            on_save=self._save_settings,
            on_refresh=self.refresh_all,
            on_restored=self._after_restore,
            theme=self.t,
        )

    def _save_settings(self, config):
        previous_theme = self.core.theme_mode
        if not config_manager.save(config):
            return False
        self.core.reload_config()
        self._apply_background_settings()
        if self.core.theme_mode != previous_theme:
            self.after_idle(self.rebuild)
        return True

    def _fetch_thread(self, room):
        try:
            success, balance, msg = self.core.fetch_online(room)
        except Exception as exc:
            logger.exception("查询异常")
            success, balance, msg = False, 0.0, f"查询异常: {exc}"
        self._post_to_ui(lambda: self._on_fetch_done(room, success, balance, msg))

    def _on_fetch_done(self, room, success: bool, balance: float, msg: str):
        self._finish_fetch()
        if success:
            qs = self.core.last_query_info.get("status", "unknown")
            status_map = {
                "balance_changed": (f"● {room} 余额已更新: {balance:.2f}", "success"),
                "time_advanced": (f"● {room} 网页时间推进: {balance:.2f}", "success"),
                "confirmed_no_change": (f"● {room} 已确认无变化: {balance:.2f}", "warning"),
            }
            text, status = status_map.get(qs, (f"● {room} 查询成功: {balance:.2f}", "success"))
            if "镜像" in msg:
                text, status = f"{room} 已写入数据库，镜像待更新", "warning"
            self.lbl_status.set_status(text, status)
            self.refresh_all()
        else:
            self.lbl_status.set_status(f"{room}  ·  {msg[:22]}，详见查询记录", "error")
            if self.tabview.get() == HISTORY:
                self.history_view.refresh()

    def _update_tray_status(self, r: AnalysisResult | None):
        """托盘悬浮提示显示当前房间余额与可用天数"""
        if not self.tray.icon:
            return
        if r is None:
            self.tray.update_status(f"{APP_TITLE} - {self.core.current_room}: 暂无数据")
            return
        days = f"读数时约{r.days_left:.0f}天" if r.days_left is not None else "天数待估"
        if reading_outdated(r.last_update_time):
            days = "旧读数，请重新查询"
        cost = f"本月约¥{r.monthly_cost:.0f}" if r.monthly_summary[0]["observed_days"] else "本月待观测"
        self.tray.update_status(f"{self.core.current_room}  {r.current:.1f} 度 | {days} | {cost}")

    def _request_model(self):
        result = self._last_result
        if self._model_request is not None or not result or not result.daily_avg:
            return
        records = list(self.core.data.get(self.core.current_room, []))
        self._model_request = result
        self.views[PLAN].refresh(result)

        def calculate():
            try:
                from .predictor import PowerPredictor

                model = PowerPredictor().predict_days_left(records, result.current, result.price_per_kwh)
                days = model["days_left"]
                detail = (
                    f"对照模型 {model['engine']}  ·  {days:.1f} 天"
                    if days is not None
                    else "对照模型的近期观测不足"
                )
            except Exception as exc:
                detail = f"模型计算失败  ·  {exc}"
            self._post_to_ui(lambda: finish(detail))

        def finish(detail):
            self._model_request = None
            self._model_result = (result, detail)
            if self.tabview.get() == PLAN:
                self.views[PLAN].refresh(self._last_result)

        self._start_worker(calculate)

    def _configure_scheduler(self):
        self.scheduler.stop()
        self.scheduler = AutoQueryScheduler(self, self.core.auto_query_interval_hours)
        self.scheduler.start()

    # ── 窗口生命周期 ──
    def _on_close(self):
        if self.core.minimize_to_tray:
            if not self.tray.icon:
                self.tray.start()
            if not self.tray.icon:
                self.iconify()
                return
            self.withdraw()
            if not self._tray_tip_shown:
                self._tray_tip_shown = True
                if self.core.notify_enabled:
                    self._start_worker(
                        lambda: send_desktop_notification(
                            "宿舍用电已最小化", "双击托盘图标可重新打开窗口"
                        )
                    )
            return
        self.quit_app()

    def show_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def quit_app(self):
        if self._closing:
            return
        self._closing = True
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
        with self._workers_lock:
            workers = list(self._worker_threads)
        deadline = datetime.datetime.now() + datetime.timedelta(seconds=2)
        for worker in workers:
            remaining = (deadline - datetime.datetime.now()).total_seconds()
            if remaining > 0:
                worker.join(remaining)
        # 根窗口关闭时，第三方控件仍可能留有 DPI/外观定时回调。
        # 销毁解释器前取消所有任务，避免回调访问已经销毁的控件。
        for after_id in self.tk.call("after", "info"):
            try:
                # Widget.destroy() owns its registered Tcl command. Cancel only the timer here.
                self.tk.call("after", "cancel", after_id)
            except Exception:
                pass
        self.destroy()


def main(argv: list | None = None) -> int:
    """程序入口"""
    args = list(sys.argv if argv is None else argv)
    silent = "--silent" in args
    logging.basicConfig(
        level=logging.WARNING if silent else logging.INFO, format="%(levelname)s: %(message)s"
    )
    if silent:
        return _run_silent()
    try:
        app = CyberApp()
        app.after(800, lambda: app._start_worker(app.core.auto_backup))
        app.mainloop()
        return 0
    except Exception as e:
        import traceback

        with open(
            os.path.join(file_utils.get_script_directory(), "error.log"), "w", encoding="utf-8"
        ) as f:
            f.write(f"启动失败:\n{type(e).__name__}: {e}\n")
            traceback.print_exc(file=f)
        logger.exception("启动失败，详情请查看 error.log")
        return 1


if __name__ == "__main__":
    sys.exit(main())
