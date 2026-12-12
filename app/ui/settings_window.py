"""设置窗口：分组表单、异步诊断与安全的数据操作。"""

import copy
import logging
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk

from .. import service
from ..api import APIClient
from ..notify import send_email_result, send_webhook_result
from ..settings_schema import (
    INTERVAL_OPTIONS,
    THEME_OPTIONS,
    WEBHOOK_OPTIONS,
    SettingsValidationError,
    build_config,
    build_notification_test_config,
    form_values,
)
from ..theme import get_theme
from .kit import button, fit_window, font

logger = logging.getLogger(__name__)


def query_connection(api_url, room_id, *, store=None, fetcher=None):
    """使用当前未保存的接口配置试查一次；沿用既有查询与落库服务。"""
    client = APIClient(str(api_url or "").strip(), timeout=10.0)
    fetcher = fetcher or service.fetch_room
    return fetcher(client, room_id, store=store)


class SettingsWindow(ctk.CTkToplevel):
    """不修改主窗口，只通过回调提交完整配置。"""

    def __init__(
        self,
        master,
        core,
        *,
        on_save=None,
        on_refresh=None,
        save_config=None,
        email_sender=send_email_result,
        webhook_sender=send_webhook_result,
        query_runner=None,
        directory_opener=None,
        theme=None,
        on_restored=None,
    ):
        super().__init__(master)
        self.core = core
        self.on_save = on_save
        self.on_refresh = on_refresh
        self.on_restored = on_restored or on_refresh
        self.save_config = save_config
        self.email_sender = email_sender
        self.webhook_sender = webhook_sender
        self.query_runner = query_runner or query_connection
        self.directory_opener = directory_opener
        self.t = theme or get_theme(getattr(core, "theme_mode", "dark"))
        self._original_config = copy.deepcopy(getattr(core, "config", {}) or {})
        self._closed = False
        self._busy = set()
        self._results = queue.Queue()
        self._poll_id = None
        self._activate_id = None
        self._action_buttons = {}
        self.vars = {}
        self.entries = {}
        self.title("偏好设置 · 宿舍用电")
        fit_window(self, 760, 748, (650, 570))
        self.configure(fg_color=self.t["bg"])
        self.transient(master)
        self.protocol("WM_DELETE_WINDOW", self._close)

        rooms = list(core.list_rooms()) or [core.current_room]
        initial = form_values(self._original_config, rooms, core.current_room)
        for key, value in initial.items():
            if key != "members":
                variable = (
                    tk.BooleanVar(self, value=value)
                    if isinstance(value, bool)
                    else tk.StringVar(self, value=value)
                )
                self.vars[key] = variable

        self._build_header()
        self._build_footer()
        self._build_tabs(rooms, initial["members"])
        self._refresh_backup_label()
        self._activate_id = self.after(80, self._activate)
        self._poll_id = self.after(40, self._drain_results)

    def _activate(self):
        if self._closed:
            return
        try:
            self.lift()
            self.focus_set()
            self.grab_set()
        except tk.TclError:
            pass

    def _build_header(self):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(fill="x", padx=22, pady=(18, 8))
        ctk.CTkLabel(
            frame, text="偏好设置", font=("Microsoft YaHei", 21, "bold"), text_color=self.t["text"]
        ).pack(anchor="w")
        ctk.CTkLabel(
            frame,
            text="配置只保存在本机 · 测试通知仅在你点击后发送",
            font=font(13),
            text_color=self.t["text_secondary"],
        ).pack(anchor="w", pady=(3, 0))

    def _build_footer(self):
        footer = ctk.CTkFrame(self, fg_color=self.t["card_bg"], corner_radius=0, height=66)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        self.save_button = button(
            footer, self.t, "保存并应用", self._save, style="primary", width=130, height=36
        )
        self.save_button.pack(side="right", padx=(6, 20), pady=15)
        button(footer, self.t, "取消", self._close, width=76, height=36).pack(
            side="right", padx=6, pady=15
        )
        self.status_label = ctk.CTkLabel(
            footer,
            text="修改后点击保存生效",
            anchor="w",
            font=font(12),
            text_color=self.t["text_secondary"],
        )
        self.status_label.pack(side="left", padx=20)

    def _build_tabs(self, rooms, members):
        self.tabs = ctk.CTkTabview(
            self,
            fg_color=self.t["card_bg"],
            segmented_button_fg_color=self.t["row_bg"],
            segmented_button_selected_color=self.t["active"],
            text_color=self.t["text"],
            segmented_button_selected_hover_color=self.t["active"],
            segmented_button_unselected_color=self.t["row_bg"],
            segmented_button_unselected_hover_color=self.t["surface"],
        )
        self.tabs._segmented_button.configure(
            font=font(14, True), height=33, dynamic_resizing=False, width=345
        )
        self.tabs.pack(fill="both", expand=True, padx=18, pady=(4, 10))
        self.forms = {}
        for name in ("基础", "提醒", "通知", "数据"):
            tab = self.tabs.add(name)
            form = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            form.pack(fill="both", expand=True, padx=4, pady=4)
            self.forms[name] = form
        self._build_general(members)
        self._build_alerts()
        self._build_notifications()
        self._build_data()

    def _section(self, form, title, description=""):
        ctk.CTkLabel(
            form, text=title, font=("Microsoft YaHei", 14, "bold"), text_color=self.t["text"]
        ).pack(anchor="w", padx=8, pady=(12, 2))
        if description:
            ctk.CTkLabel(
                form,
                text=description,
                justify="left",
                wraplength=570,
                font=font(12),
                text_color=self.t["text_secondary"],
            ).pack(anchor="w", padx=8, pady=(0, 7))

    def _row(self, form, label):
        row = ctk.CTkFrame(form, fg_color="transparent")
        row.pack(fill="x", padx=8, pady=5)
        ctk.CTkLabel(
            row, text=label, width=200, anchor="w", font=font(13), text_color=self.t["text"]
        ).pack(side="left", padx=(0, 10))
        return row

    def _entry(self, form, key, label, *, secret=False, width=320):
        row = self._row(form, label)
        entry = ctk.CTkEntry(
            row,
            textvariable=self.vars[key],
            width=width,
            fg_color=self.t["row_bg"],
            text_color=self.t["text"],
            border_color=self.t["border"],
            border_width=1,
            height=33,
            font=font(13),
            show="•" if secret else "",
        )
        entry.pack(side="left", fill="x", expand=True)
        self.entries[key] = entry
        if secret:
            button = ctk.CTkButton(
                row,
                text="显示",
                width=48,
                height=28,
                fg_color=self.t["surface"],
                text_color=self.t["text"],
                hover_color=self.t["active"],
            )
            button.pack(side="left", padx=(6, 0))
            button.configure(command=lambda e=entry, b=button: self._toggle_secret(e, b))
        return entry

    def _switch(self, form, key, label):
        row = self._row(form, label)
        switch = ctk.CTkSwitch(
            row,
            text="开启",
            variable=self.vars[key],
            progress_color=self.t["accent"],
            button_color=self.t["text_secondary"],
            onvalue=True,
            offvalue=False,
        )
        switch.pack(side="left")
        switch.configure(
            command=lambda s=switch: s.configure(text="开启" if self.vars[key].get() else "关闭")
        )
        switch.configure(text="开启" if self.vars[key].get() else "关闭")

    def _menu(self, form, key, label, options):
        row = self._row(form, label)
        ctk.CTkOptionMenu(
            row,
            variable=self.vars[key],
            values=list(options),
            width=220,
            fg_color=self.t["row_bg"],
            text_color=self.t["text"],
            button_color=self.t["surface"],
            button_hover_color=self.t["active"],
        ).pack(side="left", anchor="w")

    def _action(self, form, key, text, command):
        action = button(form, self.t, text, command, width=185, height=33)
        action.pack(anchor="w", padx=(218, 0), pady=(6, 10))
        self._action_buttons[key] = action
        return action

    def _build_general(self, members):
        form = self.forms["基础"]
        self._section(form, "电费与房间", "电价仅用于估算。更改人数后，分摊页按新人数重新计算。")
        self._entry(form, "api_url", "电费接口地址", secret=True)
        self._entry(form, "price_per_kwh", "电费单价（元/度）")
        self._entry(form, "monthly_budget", "月度预算（元）")
        for room, count in members.items():
            key = f"member::{room}"
            self.vars[key] = tk.StringVar(self, value=count)
            self._entry(form, key, f"{room} 居住人数")
        self._section(form, "外观与自动查询", "软件内定时查询只在运行期间生效，独立的计划任务不受影响。")
        self._menu(form, "theme", "外观主题", THEME_OPTIONS)
        self._menu(form, "interval", "软件内查询间隔", INTERVAL_OPTIONS)
        self._switch(form, "minimize_to_tray", "关闭窗口时最小化到托盘")
        self._section(form, "校历", "每行：开始日期,结束日期,名称。用于区分在住与假期用电口径。")
        self.calendar_text = ctk.CTkTextbox(form, height=115, wrap="none")
        self.calendar_text.pack(fill="x", padx=8, pady=(0, 14))
        self.calendar_text.insert("1.0", self.vars["calendar"].get())

    def _build_alerts(self):
        form = self.forms["提醒"]
        self._section(form, "提醒阈值", "当本地记录满足条件时提醒；查询失败不会当成余额为零。")
        self._switch(form, "desktop_enabled", "用电提醒总开关")
        self._entry(form, "low_threshold", "低电量阈值（度）")
        self._entry(form, "low_message", "低电量提示语")
        self._entry(form, "high_threshold", "高消耗阈值（度/天）")
        self._entry(form, "high_message", "高消耗提示语")
        self._entry(form, "budget_threshold", "预算提醒比例（%）")
        self._entry(form, "budget_message", "预算提示语（{pct}）")
        self._switch(form, "prediction_enabled", "按预测剩余天数提醒")
        self._entry(form, "prediction_days", "预测提醒阈值（天）")
        self._entry(form, "prediction_message", "预测提示语（{days}）")

    def _build_notifications(self):
        form = self.forms["通知"]
        self._section(form, "手机推送", "Server酱填写 SendKey；自定义 Webhook 将收到 JSON 标题与内容。")
        self._switch(form, "webhook_enabled", "启用手机推送")
        self._menu(form, "webhook_type", "推送方式", WEBHOOK_OPTIONS)
        self._entry(form, "webhook_secret", "SendKey / Webhook 地址", secret=True)
        self._action(form, "webhook_test", "发送手机推送测试", self._test_webhook)
        self._section(
            form, "邮件提醒", "授权码不是邮箱登录密码；SSL 通常使用 465，STARTTLS 通常使用 587。"
        )
        self._switch(form, "email_enabled", "启用邮件提醒")
        self._entry(form, "smtp_host", "SMTP 服务器")
        self._entry(form, "smtp_port", "SMTP 端口")
        self._switch(form, "smtp_ssl", "使用 SSL（取消后按现有服务使用 STARTTLS）")
        self._entry(form, "smtp_username", "发件邮箱账号")
        self._entry(form, "smtp_password", "SMTP 授权码", secret=True)
        self._entry(form, "smtp_to", "收件邮箱（多个用逗号分隔）")
        self._action(form, "email_test", "发送测试邮件", self._test_email)

    def _build_data(self):
        form = self.forms["数据"]
        self._section(form, "自动备份", "保留天数是轮换条件之一；现有存储服务至少保留最近 30 份。")
        self._entry(form, "auto_backup_days", "备份保留天数")
        self.backup_label = ctk.CTkLabel(
            form, text="", justify="left", wraplength=570, text_color=self.t["text_secondary"]
        )
        self.backup_label.pack(anchor="w", padx=8, pady=5)
        self._action(form, "backup", "立即备份", self._backup)
        self._action(form, "restore", "查看备份与恢复…", self._restore)
        self._section(
            form, "导入与导出", f"CSV 补录到当前房间：{self.core.current_room}。导出不会上传数据。"
        )
        self._action(form, "import", "选择 CSV 补录…", self._import_csv)
        self._action(form, "export", "导出当前房间 CSV", self._export_csv)
        self._section(form, "连接诊断", "点击后查询一次当前房间；正常查询会按既有规则保存记录。")
        self._action(form, "query_test", "测试电费接口连接", self._test_connection)
        self._action(form, "open_directory", "打开程序数据目录", self._open_directory)
        self.diagnostics_label = ctk.CTkLabel(
            form,
            text="尚未运行连接诊断",
            justify="left",
            wraplength=560,
            font=font(12),
            text_color=self.t["text_secondary"],
        )
        self.diagnostics_label.pack(anchor="w", padx=8, pady=(0, 18))

    @staticmethod
    def _toggle_secret(entry, button):
        hidden = bool(entry.cget("show"))
        entry.configure(show="" if hidden else "•")
        button.configure(text="隐藏" if hidden else "显示")

    def _values(self):
        values = {
            key: variable.get()
            for key, variable in self.vars.items()
            if not key.startswith("member::") and key != "calendar"
        }
        values["calendar"] = self.calendar_text.get("1.0", "end")
        values["members"] = {
            key[8:]: variable.get() for key, variable in self.vars.items() if key.startswith("member::")
        }
        return values

    def _show_error(self, title, error):
        if not self._closed:
            messagebox.showerror(title, str(error), parent=self)

    def _status(self, text, error=False):
        if not self._closed:
            self.status_label.configure(
                text=text, text_color="#d65b5b" if error else self.t["text_secondary"]
            )

    def _save(self):
        try:
            config = build_config(self._original_config, self._values())
            config["default_room"] = self.core.current_room
            save = self.save_config
            if save is None:
                if self.on_save is not None:
                    save = self.on_save
                else:
                    from ..storage import config_manager

                    save = config_manager.save
            if not save(config):
                raise SettingsValidationError("配置写入失败，请检查程序目录是否可写")
            if self.on_save is None:
                self.core.config = config
                self.core.reload_config()
            if self.on_refresh:
                self.on_refresh()
            self._close()
            messagebox.showinfo("设置已保存", "配置已保存并生效。", parent=self.master)
        except (SettingsValidationError, ValueError, TypeError) as exc:
            self._show_error("无法保存设置", exc)
        except Exception as exc:
            logger.exception("保存设置失败")
            self._show_error("无法保存设置", f"保存时发生错误：{exc}")

    def _begin_async(self, key, label, worker):
        if key in self._busy:
            return
        self._busy.add(key)
        self._action_buttons[key].configure(state="disabled", text="正在测试…")
        self._status(label)
        threading.Thread(target=worker, daemon=True, name=f"settings-{key}").start()

    def _finish_async(self, key, text, callback=None):
        if self._closed:
            return
        self._busy.discard(key)
        button = self._action_buttons.get(key)
        if button and button.winfo_exists():
            original = {
                "webhook_test": "发送手机推送测试",
                "email_test": "发送测试邮件",
                "query_test": "测试电费接口连接",
            }[key]
            button.configure(state="normal", text=original)
        self._status(text)
        if callback:
            callback()

    def _after(self, callback):
        """工作线程只入队，不跨线程调用 Tk；界面线程统一执行回调。"""
        self._results.put(callback)

    def _drain_results(self):
        self._poll_id = None
        if self._closed:
            return
        while True:
            try:
                callback = self._results.get_nowait()
            except queue.Empty:
                break
            callback()
        if not self._closed:
            self._poll_id = self.after(40, self._drain_results)

    def _test_webhook(self):
        try:
            config = build_notification_test_config(self._values(), "webhook")
        except SettingsValidationError as exc:
            self._show_error("无法测试手机推送", exc)
            return

        def worker():
            try:
                result = self.webhook_sender(
                    config, "⚡ 宿舍能源分析官 · 测试", "手机推送配置测试成功。"
                )
                ok, reason = self._delivery_outcome(result)
            except Exception as exc:
                logger.warning("手机推送测试异常: %s", exc)
                ok, reason = False, "推送服务发生异常，请检查配置或稍后重试"
            self._after(
                lambda: self._finish_async(
                    "webhook_test",
                    "手机推送测试成功" if ok else "手机推送测试失败",
                    lambda: self._notify_result(ok, "手机推送", reason),
                )
            )

        self._begin_async("webhook_test", "正在发送手机推送测试…", worker)

    def _test_email(self):
        try:
            config = build_notification_test_config(self._values(), "email")
        except SettingsValidationError as exc:
            self._show_error("无法测试邮件", exc)
            return

        def worker():
            try:
                result = self.email_sender(
                    config,
                    "⚡ 宿舍能源分析官 · 测试邮件",
                    "这是一封测试邮件。收到即说明邮件提醒配置成功。",
                )
                ok, reason = self._delivery_outcome(result)
            except Exception as exc:
                logger.warning("邮件测试异常: %s", exc)
                ok, reason = False, "邮件服务发生异常，请检查配置或稍后重试"
            self._after(
                lambda: self._finish_async(
                    "email_test",
                    "测试邮件发送成功" if ok else "测试邮件发送失败",
                    lambda: self._notify_result(ok, "测试邮件", reason),
                )
            )

        self._begin_async("email_test", "正在发送测试邮件…", worker)

    @staticmethod
    def _delivery_outcome(result):
        """兼容原有布尔型注入服务和新的 (成功, 原因) 结果接口。"""
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], bool):
            return result[0], str(result[1])
        return bool(result), "请检查通知配置、网络和服务返回状态"

    def _notify_result(self, ok, name, hint):
        if ok:
            messagebox.showinfo(f"{name}成功", f"{name}已发送，请检查是否收到。", parent=self)
        else:
            messagebox.showerror(f"{name}失败", hint, parent=self)

    def _test_connection(self):
        api_url = self.vars["api_url"].get().strip()
        if not api_url:
            self._show_error("无法测试连接", "请先填写电费接口地址。")
            return
        room = self.core.current_room

        def worker():
            try:
                result = self.query_runner(api_url, room)
                text = (
                    f"{room} · 查询成功 · 余额 {result.balance:.2f} 度\n"
                    f"状态：{result.query_status} · 写入：{result.write_action}"
                    if result.success
                    else f"{room} · 查询失败\n{result.message}"
                )
            except Exception as exc:
                text = f"{room} · 查询失败\n{exc}"
            self._after(
                lambda: self._finish_async(
                    "query_test", "连接诊断已完成", lambda: self._connection_done(text)
                )
            )

        self._begin_async("query_test", "正在查询当前房间…", worker)

    def _connection_done(self, text):
        self.diagnostics_label.configure(text=text)
        if self.on_refresh:
            self.on_refresh()

    def _refresh_backup_label(self):
        status = self.core.backup_status()
        if status.get("count"):
            text = (
                f"最近备份：{status['latest_time']}（{status['latest_ago']}）\n共 {status['count']} 份"
            )
        else:
            text = "尚未创建自动备份"
        self.backup_label.configure(text=text)

    def _backup(self):
        ok, message = self.core.backup_now()
        self._refresh_backup_label()
        if ok:
            messagebox.showinfo("备份完成", f"已备份到：\n{message}", parent=self)
        else:
            self._show_error("备份失败", message)

    def _restore(self):
        from .backup_manager import BackupManagerWindow

        self._close()
        BackupManagerWindow(self.master, self.core, self.t, self.on_restored or (lambda: None))

    def _import_csv(self):
        path = filedialog.askopenfilename(
            parent=self,
            title=f"补录到 {self.core.current_room}（时间,余额）",
            filetypes=[("CSV 文件", "*.csv"), ("所有文件", "*.*")],
        )
        if not path:
            return
        ok, message = self.core.import_csv(path)
        if ok:
            if self.on_refresh:
                self.on_refresh()
            messagebox.showinfo("导入完成", message, parent=self)
        else:
            self._show_error("导入失败", message)

    def _export_csv(self):
        ok, message = self.core.export_csv()
        if ok:
            messagebox.showinfo("导出完成", f"已导出到：\n{message}", parent=self)
        else:
            self._show_error("导出失败", message)

    def _open_directory(self):
        from ..utils import file_utils

        opener = self.directory_opener or file_utils.open_directory
        opener(file_utils.get_script_directory())

    def _close(self):
        if self._closed:
            return
        self._closed = True
        for after_id in (self._activate_id, self._poll_id):
            if after_id:
                try:
                    self.after_cancel(after_id)
                except tk.TclError:
                    pass
        self._activate_id = None
        self._poll_id = None
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


def open_settings_window(master, core, **kwargs):
    """供主窗口懒加载，避免界面组件反向依赖主窗口。"""
    return SettingsWindow(master, core, **kwargs)
