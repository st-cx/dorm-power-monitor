"""Check backup integrity in a worker and expose explicit, selected-snapshot restore."""

import queue
import threading
from tkinter import messagebox

import customtkinter as ctk

from .kit import Table, button, fit_window, frame, label


class BackupManagerWindow(ctk.CTkToplevel):
    def __init__(self, parent, core, theme, on_restored):
        super().__init__(parent)
        self.core = core
        self.t = theme
        self.on_restored = on_restored
        self.items = []
        self.job = None
        self.mail = queue.SimpleQueue()
        self.title("备份与恢复")
        self.configure(fg_color=theme["bg"])
        fit_window(self, 760, 545, (590, 410))
        self.transient(parent)
        self.grab_set()
        self.bind("<Escape>", lambda event: self.destroy())
        label(self, "备份与恢复", theme["text"], 19, True).pack(anchor="w", padx=20, pady=(17, 4))
        self.status = label(self, "", theme["text_secondary"], 12)
        self.status.pack(fill="x", padx=20, pady=(0, 8))
        actions = frame(self)
        actions.pack(side="bottom", fill="x", padx=18, pady=16)
        self.create = button(actions, theme, "立即备份", self._backup, style="primary")
        self.create.pack(side="left")
        self.recheck = button(actions, theme, "重新校验", self.refresh)
        self.recheck.pack(side="left", padx=8)
        button(actions, theme, "关闭", self.destroy, width=68).pack(side="right")
        self.restore = button(actions, theme, "恢复选中备份", self._restore, style="danger", width=120)
        self.restore.pack(side="right", padx=8)
        self.table = Table(self, theme, [("快照时间", 168), ("完整性", 91), ("校验说明", 234)], pady=0)
        self.table.tree.bind("<<TreeviewSelect>>", self._selection)
        self.refresh()

    def refresh(self):
        if self.job is not None:
            return
        self.status.configure(text="正在核对数据库、镜像及文件清单…")
        for btn in (self.create, self.recheck, self.restore):
            btn.configure(state="disabled")
        mailbox = self.mail
        core = self.core

        def inspect():
            try:
                mailbox.put((core.list_backups(), None))
            except Exception as exc:
                mailbox.put(([], str(exc)))

        threading.Thread(target=inspect, daemon=True, name="snapshot-check").start()
        self.job = self.after(60, self._receive)

    def _receive(self):
        try:
            self.items, error = self.mail.get_nowait()
        except queue.Empty:
            self.job = self.after(60, self._receive)
            return
        self.job = None
        self.status.configure(
            text=f"校验失败，{error}"
            if error
            else f"共 {len(self.items)} 份备份。选择一份通过校验的快照后可恢复，恢复前会为当前数据留底。"
        )
        self.table.show(
            [
                (
                    (item["time"], "可恢复" if item["valid"] else "校验失败", item["detail"]),
                    "" if item["valid"] else "danger",
                )
                for item in self.items
            ],
            "读取失败，请尝试重新校验" if error else "暂无备份，点击「立即备份」创建第一份快照",
        )
        for btn in (self.create, self.recheck):
            btn.configure(state="normal")
        self._selection()

    def _selection(self, event=None):
        index = self.table.index()
        ok = (
            self.job is None
            and index is not None
            and index < len(self.items)
            and self.items[index]["valid"]
        )
        self.restore.configure(state="normal" if ok else "disabled")

    def _backup(self):
        try:
            ok, message = self.core.backup_now()
        except Exception as exc:
            ok, message = False, str(exc)
        if not ok:
            return messagebox.showerror("备份失败", message, parent=self)
        self.refresh()

    def _restore(self):
        i = self.table.index()
        if self.job is not None or i is None or i >= len(self.items) or not self.items[i]["valid"]:
            return
        item = self.items[i]
        if getattr(self.master, "_fetch_in_progress", False):
            messagebox.showinfo("查询中", "请等查询完成后再恢复。", parent=self)
            return
        if not messagebox.askyesno(
            "确认恢复",
            f"恢复到 {item['time']}？\n所有房间的读数、充值账本及快照中保存的设置都会恢复。\n当前数据会先另存一份。",
            parent=self,
        ):
            return
        try:
            ok, message = self.core.restore_backup(item["path"])
        except Exception as error:
            ok, message = False, str(error)
        if not ok:
            return messagebox.showerror("恢复失败", message, parent=self)
        self.core.reload_config()
        self.destroy()
        self.on_restored()
        messagebox.showinfo("恢复完成", message, parent=self.master)

    def destroy(self):
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None
        super().destroy()
