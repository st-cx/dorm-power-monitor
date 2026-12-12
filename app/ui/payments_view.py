"""Receipt-based room settlement. Copying never sends a notification."""

import tkinter as tk
from datetime import date

from ..decisions import as_yuan, for_month, split_payments
from .kit import Table, button, frame, label, panel, select


class PaymentsView:
    def __init__(self, parent, app):
        self.app = app
        self.period = "全部"
        self.room = None
        self.split = None
        t = app.t
        top = panel(parent, t)
        top.pack(fill="x", pady=(0, 14))
        head = frame(top)
        head.pack(fill="x", padx=18, pady=(16, 5))
        label(head, "实付分摊", t["text"], 16, True).pack(side="left")
        button(
            head, t, "登记与核对", app.open_recharge_dialog, style="primary", glyph="plus", width=126
        ).pack(side="right")
        self.period_box = select(head, t, ["全部"], self._choose, 132)
        self.period_box.pack(side="right", padx=10)
        label(head, "账期", t["text_secondary"], 12).pack(side="right")
        values = frame(top)
        values.pack(fill="x", padx=18, pady=(6, 8))
        values.grid_columnconfigure(0, weight=3, uniform="summary")
        values.grid_columnconfigure(1, weight=6, uniform="summary")
        label(values, "已录付款", t["text_muted"], 12).grid(row=0, column=0, sticky="w")
        self.members = label(values, "", t["text_muted"], 12)
        self.members.grid(row=0, column=1, sticky="w")
        self.total = label(values, "", t["text"], 25, True, numeric=True)
        self.total.grid(row=1, column=0, sticky="w")
        self.amount = label(values, "", t["accent"], 20, True)
        self.amount.grid(row=1, column=1, sticky="w")
        row = frame(top)
        row.pack(fill="x", padx=18, pady=(3, 12))
        self.copy_button = button(
            row, t, "复制分摊明细", self.copy, style="link", width=136, glyph="copy"
        )
        self.copy_button.pack(side="right")
        self.help = label(row, "", t["text_secondary"], 12, wraplength=450)
        self.help.pack(side="left")
        book = panel(parent, t)
        book.pack(fill="both", expand=True)
        self.title = label(book, "", t["text"], 15, True)
        self.title.pack(anchor="w", padx=18, pady=(16, 5))
        self.note = label(book, "", t["text_muted"], 12, wraplength=600)
        self.note.pack(side="bottom", fill="x", padx=19, pady=(0, 16))
        self.table = Table(
            book,
            t,
            [("日期时间", 159), ("电量 / 度", 105), ("实付金额", 95), ("状态", 102), ("备注", 136)],
        )
        self.table.tree.bind("<<TreeviewSelect>>", self._detail)

    def _choose(self, value):
        self.period = value
        self.refresh()

    def refresh(self):
        core = self.app.core
        receipts = core.list_recharges()
        suspected = core.suspected_recharges_for_room()
        options = [
            "全部",
            *sorted(
                {f"{date.today():%Y-%m}", *(x["time"][:7] for x in receipts + suspected)}, reverse=True
            ),
        ]
        if self.room != core.current_room or self.period not in options:
            self.period = "全部"
        self.room = core.current_room
        self.period_box.configure(values=options)
        self.period_box.set(self.period)
        selected = for_month(receipts, self.period)
        pending = for_month(suspected, self.period)
        members = core.room_members()
        self.members.configure(text=f"按当前 {members} 人分摊")
        try:
            self.split = summary = split_payments(selected, members)
        except ValueError as error:
            self.split = summary = None
            self.amount.configure(text=str(error))
        if summary:
            self.amount.configure(text=summary.breakdown)
        known = bool(summary and summary.paid_count)
        self.total.configure(text=as_yuan(summary.total) if known else "—")
        self.copy_button.configure(state="normal" if known else "disabled")
        missing = summary.unpriced if summary else len(selected)
        self.help.configure(
            text=f"只分摊已录金额。{missing} 笔金额待补，{len(pending)} 次余额跳升待核对。"
        )
        self.title.configure(text=f"充值明细    {len(selected)} 笔已登记")
        self.data = sorted(
            [(x, True) for x in selected] + [(x, False) for x in pending],
            key=lambda pair: pair[0]["time"],
            reverse=True,
        )
        rows = []
        for x, booked in self.data:
            paid = x.get("amount_yuan")
            rows.append(
                (
                    (
                        x["time"],
                        f"{x['amount_kwh']:.2f}" if booked else f"净增 {x['amount_kwh']:.2f}",
                        f"¥{paid:.2f}" if paid is not None else "—",
                        "已计入" if paid is not None else "待补金额" if booked else "待核对",
                        x.get("note", "")[:26],
                    ),
                    "" if paid is not None else "warning",
                )
            )
        self.table.show(rows, "当前账期暂无记录，可点击右上角登记充值")
        self._detail()

    def _detail(self, event=None):
        index = self.table.index()
        text = "余额跳升只表示两次查询间的净增。核对付款和到账电量后再登记。"
        if index is not None and index < len(self.data):
            row, booked = self.data[index]
            if booked:
                text = row.get("note") or "本笔没有备注"
        self.note.configure(text=text[:170])

    def copy(self):
        if self.room != self.app.core.current_room or not self.split or not self.split.paid_count:
            return
        period = "全部账期 · " if self.period == "全部" else self.period + " "
        body = self.split.text(self.room, period)
        try:
            self.app.clipboard_clear()
            self.app.clipboard_append(body)
            self.app.lbl_status.set_status("已复制分摊明细", "success")
        except tk.TclError:
            self.app.lbl_status.set_status("剪贴板忙，请重试", "warning")
