"""Actions with explicit scope and a separate destructive control."""

from .art import icon
from .kit import button, frame, label, panel


class ToolsView:
    def __init__(self, parent, app):
        self.app = app
        t = app.t
        data = panel(parent, t)
        data.pack(fill="both", expand=True)
        head = frame(data)
        head.pack(fill="x", padx=19, pady=(17, 5))
        label(head, "本机数据", t["text"], 16, True).pack(side="left")
        self.count = label(head, "", t["text_muted"], 12)
        self.count.pack(side="right")
        for title, desc, glyph, actions in (
            (
                "导出记录",
                "只导出当前房间的电量历史。",
                "chart",
                [("导出 CSV", app.export_current), ("导出 Excel", app.export_excel)],
            ),
            (
                "生成报表",
                "包含最近读数、用量和估费的离线网页。",
                "book",
                [
                    ("近 7 天", lambda: app.export_period("weekly")),
                    ("近 30 天", lambda: app.export_period("monthly")),
                ],
            ),
            (
                "导入记录",
                "将时间和电量补录到当前房间，跳过重复行。",
                "plus",
                [("导入 CSV", app.import_csv_dialog), ("旧版日志", app.import_old_data)],
            ),
            (
                "备份与恢复",
                "备份所有房间的读数与充值记录，恢复前自动留底。",
                "tools",
                [("立即备份", self.backup), ("查看与恢复", app.restore_backup)],
            ),
            ("程序目录", "查看自动采集日志和本地文件。", "log", [("打开目录", app.open_log)]),
        ):
            row = frame(data)
            row.pack(fill="x", expand=True, padx=19, pady=4)
            label(
                row,
                "",
                t["accent"],
                image=icon(glyph, t["accent"], 20),
                width=36,
                height=36,
                anchor="center",
                corner_radius=10,
                fg_color=t["active"],
            ).pack(side="left", padx=(0, 13))
            for name, func in reversed(actions):
                button(row, t, name, func, width=102, height=33, size=12).pack(side="right", padx=(7, 0))
            copy = frame(row)
            copy.pack(side="left")
            label(copy, title, t["text"], 14, True).pack(anchor="w")
            label(copy, desc, t["text_muted"], 11, wraplength=312).pack(anchor="w", pady=(3, 0))
        foot = frame(data)
        foot.pack(fill="x", padx=19, pady=(8, 15))
        button(
            foot, t, "删除当前房间…", app.delete_current_room, style="danger", width=116, size=12
        ).pack(side="right")
        label(
            foot,
            "快捷键     Ctrl+Q 查询     Ctrl+E 导出 Excel     Alt+1 至 8 切换页面",
            t["text_muted"],
            11,
        ).pack(side="left")

    def refresh(self):
        c = self.app.core
        self.count.configure(
            text=f"{len(c.data)} 个房间    ·    当前房间 {len(c.data.get(c.current_room, []))} 条读数"
        )

    def backup(self):
        from tkinter import messagebox

        try:
            ok, path = self.app.core.backup_now()
        except Exception as exc:
            ok, path = False, str(exc)
        if ok:
            self.app.lbl_status.set_status("已创建可校验备份", "success")
        else:
            messagebox.showerror("备份失败", path, parent=self.app)
