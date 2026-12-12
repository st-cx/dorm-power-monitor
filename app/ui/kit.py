"""Shared widgets. Sizes use CTk logical pixels, including at high DPI."""

import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

from .art import icon


def font(size=13, bold=False, numeric=False):
    return ("Segoe UI" if numeric else "Microsoft YaHei UI", size, "bold" if bold else "normal")


def label(parent, text="", color=None, size=13, bold=False, *, numeric=False, **options):
    return ctk.CTkLabel(
        parent,
        text=text,
        font=font(size, bold, numeric),
        text_color=color or ("#132B37", "#F2F7FB"),
        **{"height": size + 7, "anchor": "w", "justify": "left", **options},
    )


def frame(parent, color="transparent", **kw):
    return ctk.CTkFrame(parent, fg_color=color, **{"corner_radius": 0, "width": 1, "height": 1, **kw})


def panel(parent, t, **kw):
    return frame(parent, t["card_bg"], corner_radius=15, border_width=1, border_color=t["border"], **kw)


def focus_button(btn, color):
    """CTk buttons are otherwise mouse-only. Bind the outer focusable frame."""
    tk.Frame.configure(btn, takefocus=True)
    old = btn.cget("border_color")

    def activate(event):
        btn.invoke()
        return "break"

    for key in ("<space>", "<Return>"):
        tk.Frame.bind(btn, key, activate)
    tk.Frame.bind(btn, "<FocusIn>", lambda e: btn.configure(border_color=color))
    tk.Frame.bind(
        btn,
        "<FocusOut>",
        lambda e: btn.configure(
            border_color=old if btn.cget("fg_color") == "transparent" else btn.cget("fg_color")
        ),
    )
    return btn


def button(
    parent, t, text, command, *, style="secondary", glyph=None, width=100, height=34, size=13, **kw
):
    bg, text_color, hover = {
        "primary": (t["accent"], t["on_accent"], t["hover"]),
        "quiet": ("transparent", t["text_secondary"], t["row_bg"]),
        "link": ("transparent", t["accent"], t["active"]),
        "danger": (t["row_bg"], t["danger"], t["surface"]),
        "secondary": (t["row_bg"], t["text"], t["surface"]),
    }[style]
    btn = ctk.CTkButton(
        parent,
        text=text,
        width=width,
        height=height,
        command=command,
        font=font(size, style == "primary"),
        corner_radius=9,
        image=icon(glyph, text_color, 16) if glyph else None,
        fg_color=bg,
        hover_color=hover,
        text_color=text_color,
        text_color_disabled=t["text_muted"],
        border_width=1,
        border_color=bg
        if bg != "transparent"
        else parent.cget("fg_color")
        if parent.cget("fg_color") != "transparent"
        else t["card_bg"],
        **kw,
    )
    return focus_button(btn, t["blue"])


def segment(parent, t, values, current, command, width=194):
    widget = ctk.CTkSegmentedButton(
        parent,
        values=values,
        command=command,
        width=width,
        height=31,
        corner_radius=9,
        font=font(12),
        fg_color=t["row_bg"],
        border_width=3,
        unselected_color=t["row_bg"],
        unselected_hover_color=t["surface"],
        selected_color=t["active"],
        selected_hover_color=t["active"],
        text_color=t["text"],
    )
    widget.set(current)
    return widget


def select(parent, t, values, command, width=115):
    widget = ctk.CTkComboBox(
        parent,
        values=values,
        command=command,
        height=35,
        width=width,
        corner_radius=9,
        font=font(13, True),
        fg_color=t["card_bg"],
        text_color=t["text"],
        state="readonly",
        dropdown_fg_color=t["card_bg"],
        dropdown_text_color=t["text"],
        border_color=t["border"],
        border_width=1,
        button_color=t["surface"],
        button_hover_color=t["active"],
        dropdown_hover_color=t["surface"],
    )
    widget.set(values[0])
    return widget


def clear(parent):
    for child in parent.winfo_children():
        child.destroy()


class Table:
    """One native control for all rows, keyboard selection and scrolling."""

    def __init__(self, parent, t, columns, **pack):
        self.t = t
        self.wrap = frame(parent, t["card_bg"])
        self.wrap.pack(**dict(dict(fill="both", expand=True, padx=16, pady=(8, 14)), **pack))
        self.wrap.grid_columnconfigure(0, weight=1)
        self.wrap.grid_rowconfigure(0, weight=1)
        style = ttk.Style(parent)
        if style.theme_use() != "clam":
            style.theme_use("clam")
        name = "Dorm" + str(id(self)) + ".Treeview"
        self.scale = self.wrap._get_widget_scaling()

        def px(n):
            return round(n * self.scale)

        style.layout(name, [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure(
            name,
            fieldbackground=t["card_bg"],
            background=t["card_bg"],
            foreground=t["text"],
            borderwidth=0,
            relief="flat",
            rowheight=px(39),
            font=("Microsoft YaHei UI", -px(12)),
        )
        style.configure(
            name + ".Heading",
            font=("Microsoft YaHei UI", -px(12), "bold"),
            background=t["row_bg"],
            foreground=t["text_secondary"],
            borderwidth=0,
            relief="flat",
            padding=(px(7), px(8)),
        )
        style.map(name + ".Heading", background=[("active", t["surface"])])
        style.map(name, background=[("selected", t["active"])], foreground=[("selected", t["accent"])])
        keys = [str(i) for i in range(len(columns))]
        self.tree = ttk.Treeview(
            self.wrap,
            columns=keys,
            show="headings",
            selectmode="browse",
            height=2,
            style=name,
            takefocus=True,
        )
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.columns = columns
        for key, (title, width) in zip(keys, columns, strict=True):
            self.tree.heading(key, text=title, anchor="w")
            self.tree.column(key, anchor="w", minwidth=px(width), width=px(width), stretch=True)
        for orient, row, col in (("vertical", 0, 1), ("horizontal", 1, 0)):
            axis = "y" if orient == "vertical" else "x"
            bar = ctk.CTkScrollbar(
                self.wrap,
                orientation=orient,
                button_color=t["surface"],
                button_hover_color=t["text_muted"],
                command=getattr(self.tree, axis + "view"),
            )
            bar.grid(row=row, column=col, sticky="ns" if row == 0 else "ew")

            def update(a, b, s=bar):
                if float(a) <= 0 and float(b) >= 1:
                    s.grid_remove()
                else:
                    s.grid()
                s.set(a, b)

            self.tree.configure(**{axis + "scrollcommand": update})
        for tag in ("accent", "danger", "warning", "text_muted"):
            self.tree.tag_configure(tag, foreground=t[tag])
        self.empty = label(self.wrap, "", t["text_muted"], 13, anchor="center")
        self._data = None

    def show(self, rows, empty="暂无记录"):
        data = list(rows)
        if data != self._data:
            self._data = data
            old = self.tree.get_children()
            if old:
                self.tree.delete(*old)
            for i, (values, tag) in enumerate(data):
                self.tree.insert(
                    "",
                    "end",
                    iid=str(i),
                    values=[" " + str(x) for x in values],
                    tags=(tag,) if tag else (),
                )
            self.tree.yview_moveto(0)
        if data:
            self.empty.place_forget()
        else:
            self.empty.configure(text=empty)
            self.empty.place(relx=0.5, rely=0.58, anchor="center")

    def index(self):
        sel = self.tree.selection()
        return int(sel[0]) if sel else None


def fit_window(win, width, height, minimum=(540, 400)):
    """Avoid placing action buttons below the taskbar on high-scale displays."""
    scale = win._get_window_scaling()
    w = max(minimum[0], min(width, int(win.winfo_screenwidth() / scale) - 40))
    h = max(minimum[1], min(height, int(win.winfo_screenheight() / scale) - 92))
    win.geometry(f"{w}x{h}")
    win.minsize(*minimum)
