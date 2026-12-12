"""Enter verified receipts. Selecting an increase only fills the editable form."""

from tkinter import messagebox, simpledialog

import customtkinter as ctk

from .kit import button, clear, fit_window, font, frame, label, panel


def open_recharge_dialog(app):
    win = ctk.CTkToplevel(app)
    room = app.core.current_room
    t = app.t
    win.title(f"充值账本 · {room}")
    fit_window(win, 665, 673, (565, 575))
    win.configure(fg_color=t["bg"])
    win.transient(app)
    win.grab_set()
    win.bind("<Escape>", lambda event: win.destroy())
    top = frame(win)
    top.pack(fill="x", padx=18, pady=(16, 9))
    label(top, "登记与核对", t["text"], 19, True).pack(side="left")
    label(top, f"{room}   ·   只记录已完成的充值", t["text_muted"], 12).pack(side="right")
    form = panel(win, t)
    form.pack(fill="x", padx=16)
    form.grid_columnconfigure((0, 1), weight=1, uniform="entry")
    form.grid_columnconfigure(2, weight=2, uniform="entry")

    def entry(row, column, placeholder, span=1):
        field = ctk.CTkEntry(
            form,
            width=95,
            height=34,
            placeholder_text=placeholder,
            font=font(12),
            fg_color=t["row_bg"],
            text_color=t["text"],
            border_color=t["border"],
            border_width=1,
            placeholder_text_color=t["text_muted"],
        )
        field.grid(
            row=row,
            column=column,
            columnspan=span,
            sticky="ew",
            pady=(3, 6),
            padx=(14, 14 if column == 2 else 0),
        )
        return field

    for i, title in enumerate(("实付金额 / 元", "到账电量 / 度", "时间")):
        label(form, title, t["text_secondary"], 12).grid(
            row=0, column=i, padx=14, pady=(12, 0), sticky="w"
        )
    amount = entry(1, 0, "如 100.00")
    energy = entry(1, 1, "以回执为准")
    stamp = entry(1, 2, "年-月-日 时:分:秒，留空为现在")
    note = entry(2, 0, "备注（可选）", 2)
    actions = frame(form)
    actions.grid(row=2, column=2, sticky="ew", padx=12, pady=(2, 6))
    tip = label(form, "请分别核对付款和到账电量。余额净增可能小于实际到账电量。", t["text_muted"], 11)
    tip.grid(row=3, column=0, columnspan=3, sticky="w", padx=15, pady=(1, 12))

    def section(title):
        label(win, title, t["text_secondary"], 13, True).pack(anchor="w", padx=20, pady=(12, 4))
        area = ctk.CTkScrollableFrame(win, fg_color=t["card_bg"], height=85, corner_radius=12)
        area.pack(fill="both", expand=True, padx=16, pady=(1, 6))
        return area

    suspected = section("待核对的余额跳升")
    confirmed = section("已登记的充值")
    frame(win, height=5).pack()

    def reset():
        for field in (amount, energy, stamp, note):
            field.delete(0, "end")
        tip.configure(
            text="请分别核对付款和到账电量。余额净增可能小于实际到账电量。", text_color=t["text_muted"]
        )

    def fill(row):
        if any(field.get() for field in (amount, energy, stamp, note)):
            if not messagebox.askyesno("切换记录", "替换表单中尚未保存的内容？", parent=win):
                return
        reset()
        stamp.insert(0, row["time"])
        tip.configure(
            text=f"本次净增 {row['amount_kwh']:.2f} 度。请按充值回执填入实付金额和实际到账电量，再保存。",
            text_color=t["warning"],
        )
        amount.focus_set()

    def commit(func, clear_form=False):
        if app.core.current_room != room:
            messagebox.showerror("房间已变更", "请关闭账本，重新选择房间后再试。", parent=win)
            return
        ok, msg = func()
        if not ok:
            messagebox.showerror("无法保存", msg, parent=win)
            return
        if clear_form:
            reset()
        app.refresh_all()
        refresh()
        app.lbl_status.set_status(msg, "success")

    def save():
        commit(
            lambda: app.core.add_recharge(
                energy.get().strip(),
                stamp.get().strip() or None,
                note.get().strip(),
                amount_yuan=amount.get().strip(),
            ),
            True,
        )

    def edit(row):
        value = simpledialog.askfloat(
            "更正付款",
            "实际付款金额（元）",
            minvalue=0.01,
            parent=win,
            initialvalue=row.get("amount_yuan"),
        )
        if value is not None:
            commit(lambda: app.core.update_recharge(row["time"], amount_yuan=value))

    def remove(row):
        if messagebox.askyesno(
            "删除充值记录", f"删除 {row['time']} 的充值登记？\n原始电量读数会保留。", parent=win
        ):
            commit(lambda: app.core.delete_recharge(row["time"]))

    def refresh():
        clear(suspected)
        clear(confirmed)
        pending = app.core.suspected_recharges_for_room()
        booked = app.core.list_recharges()
        if not pending:
            label(suspected, "没有待核对的余额跳升", t["text_muted"], 12).pack(pady=15)
        for x in reversed(pending):
            line = frame(suspected)
            line.pack(fill="x", padx=8, pady=3)
            label(line, f"{x['time']}     净增 {x['amount_kwh']:.2f} 度", t["text"], 12).pack(
                side="left"
            )
            button(
                line, t, "核对", lambda x=x: fill(x), style="link", width=73, height=28, size=12
            ).pack(side="right")
        if not booked:
            label(confirmed, "暂无充值记录", t["text_muted"], 12).pack(pady=14)
        for x in reversed(booked):
            line = frame(confirmed)
            line.pack(fill="x", padx=8, pady=3)
            amount_text = (
                f"¥{x['amount_yuan']:.2f}" if x.get("amount_yuan") is not None else "付款未记录"
            )
            label(
                line, f"{x['time']}     {x['amount_kwh']:.2f} 度     {amount_text}", t["text"], 12
            ).pack(side="left")
            button(
                line, t, "删除", lambda x=x: remove(x), style="danger", width=64, height=28, size=12
            ).pack(side="right")
            button(
                line, t, "改金额", lambda x=x: edit(x), style="link", width=72, height=28, size=12
            ).pack(side="right", padx=5)

    button(actions, t, "保存充值", save, style="primary", width=108, height=34).pack(side="right")
    button(actions, t, "清空", reset, style="quiet", width=66, height=34).pack(side="right", padx=5)
    refresh()
    return win
