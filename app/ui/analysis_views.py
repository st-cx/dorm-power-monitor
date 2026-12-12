"""Charts and room tables. Navigation owns lifetimes, domain modules own numbers."""

import datetime as dt

import customtkinter as ctk

from ..constants import MIN_DATA_POINTS_FOR_PREDICTION
from ..decisions import estimate_plan, reading_outdated
from .charts import ChartHover, draw_balance, draw_usage, empty, make_plot, prepare
from .dashboard import short_time
from .kit import Table, button, clear, fit_window, frame, label, panel, segment
from .shell import HOME


def plot(parent, t):
    fig, ax, canvas = make_plot(parent, 2.4, t["card_bg"])
    canvas.get_tk_widget().pack(fill="both", expand=True, padx=14, pady=(4, 12))
    return fig, ax, canvas


class Consumption:
    def __init__(self, parent, app):
        self.app = app
        t = app.t
        self.days = 30
        bottom = panel(parent, t)
        bottom.pack(fill="x", side="bottom", pady=(14, 0))
        heading = frame(bottom)
        heading.pack(fill="x", padx=18, pady=(10, 4))
        label(heading, "月度汇总", t["text"], 15, True).pack(side="left")
        button(
            heading, t, "导出 Excel", app.export_excel, style="link", width=94, height=28, size=12
        ).pack(side="right")
        app.monthly_frame = frame(bottom)
        app.monthly_frame.pack(fill="x", padx=18)
        label(
            bottom,
            "用量按区间结束月计入。日均只统计相邻且已结束的日期，人均按当前人数估算。",
            t["text_muted"],
            11,
        ).pack(anchor="w", padx=18, pady=(8, 13))
        graph = panel(parent, t)
        graph.pack(fill="both", expand=True)
        head = frame(graph)
        head.pack(fill="x", padx=18, pady=(12, 3))
        label(head, "用电量   /   度", t["text"], 15, True).pack(side="left")
        self.range_select = segment(head, t, ["7天", "30天", "90天", "全部"], "30天", self._change)
        self.range_select.pack(side="right")
        self.info = label(graph, "", t["text_muted"], 12)
        self.info.pack(anchor="w", padx=19)
        app.fig_consumption, app.ax_consumption, app.canvas_consumption = plot(graph, t)
        self.hover = ChartHover(app.ax_consumption, app.canvas_consumption, t)

    def _change(self, value):
        self.days = 0 if value == "全部" else int(value[:-1])
        self.draw(self.app._last_result)

    def draw(self, r):
        a = self.app
        prepare(a.ax_consumption, a.t, self.hover)
        cutoff = (dt.date.today() - dt.timedelta(days=self.days - 1)).isoformat() if self.days else ""
        daily = [row for row in r.daily_history if row["date"] >= cutoff] if r else []
        avg = r.daily_avg if r else None
        draw_usage(a.ax_consumption, a.t, daily, avg, self.hover)
        self.info.configure(
            text=(
                "橙色表示跨多天累计，蓝色表示相邻日用量"
                + (f"    ·    虚线为预测采用的日均 {avg:.2f} 度" if avg else "")
            )
            if daily
            else "暂无区间用量"
        )
        a.canvas_consumption.draw_idle()

    def refresh(self, r):
        a = self.app
        t = a.t
        self.draw(r)
        target = a.monthly_frame
        clear(target)
        if not r:
            return

        def row(values, header=False):
            line = frame(target, t["row_bg"] if header else "transparent", corner_radius=7)
            line.pack(fill="x", pady=1)
            for i, v in enumerate(values):
                line.grid_columnconfigure(i, weight=1, uniform="month")
                color = t["text_muted"] if header else t["accent"] if i == 3 else t["text"]
                label(line, v, color, 12, not header and i == 3).grid(
                    row=0, column=i, sticky="w", padx=5, pady=5
                )

        row(["月份", "用量 / 度", "电费估算", "人均估算", "预算占比", "日均 / 度", "日均样本"], True)
        for m in r.monthly_summary:
            seen = m["observed_days"]
            row(
                [
                    m["month"],
                    f"{m['consumed_kwh']:.2f}" if seen else "—",
                    f"¥{m['cost']:.2f}" if seen else "—",
                    f"¥{m['cost'] / r.room_members:.2f}" if seen else "—",
                    f"{m['cost'] / r.monthly_budget:.0%}" if seen and r.monthly_budget > 0 else "—",
                    f"{m['avg_daily']:.2f}" if m["avg_daily"] is not None else "—",
                    f"{m['days_in_average']} 天",
                ]
            )


class Forecast:
    """Interactive for a single room and observation, independent of booked energy."""

    def __init__(self, parent, app):
        self.app = app
        self.horizon = 14
        self.percent = 100
        t = app.t
        top = panel(parent, t)
        top.pack(fill="x", pady=(0, 14))
        bar = frame(top)
        bar.pack(fill="x", padx=18, pady=(15, 6))
        label(bar, "充值试算", t["text"], 16, True).pack(side="left")
        self.duration = segment(bar, t, ["7 天", "14 天", "30 天"], "14 天", self._duration, 166)
        self.duration.pack(side="right")
        label(bar, "计划用电", t["text_muted"], 12).pack(side="right", padx=(16, 8))
        self.factor = segment(
            bar, t, ["少用 20%", "当前用量", "多用 20%"], "当前用量", self._factor, 228
        )
        self.factor.pack(side="right")
        self.numbers = frame(top)
        self.numbers.pack(fill="x", padx=18, pady=(6, 8))
        self.values = []
        for i, text in enumerate(("预计可用", "计划总用量", "还缺电量", "缺口折合")):
            self.numbers.grid_columnconfigure(i, weight=1, uniform="values")
            label(self.numbers, text, t["text_muted"], 12).grid(row=0, column=i, sticky="w")
            value = label(
                self.numbers, "—", t["accent" if i in (0, 3) else "text"], 21, True, numeric=True
            )
            value.grid(row=1, column=i, sticky="w", pady=(2, 0))
            self.values.append(value)
        app.pred_detail_text = label(top, "", t["text_secondary"], 12)
        app.pred_detail_text.pack(anchor="w", padx=18, pady=(0, 14))
        lower = panel(parent, t)
        lower.pack(side="bottom", fill="x", pady=(14, 0))
        head = frame(lower)
        head.pack(fill="x", padx=16, pady=(11, 3))
        self.model = label(head, "", t["text"], 13, True)
        self.model.pack(side="left")
        app.model_button = button(
            head, t, "比较趋势模型", app._request_model, width=120, height=30, style="link"
        )
        app.model_button.pack(side="right")
        app.monthly_pred_frame = frame(lower)
        app.monthly_pred_frame.pack(fill="x", padx=16, pady=(0, 12))
        chart = panel(parent, t)
        chart.pack(fill="both", expand=True)
        self.legend = label(chart, "", t["text_secondary"], 13, True)
        self.legend.pack(anchor="w", padx=18, pady=(14, 0))
        app.fig_pred, app.ax_pred, app.canvas_pred = plot(chart, t)
        app.hover_pred = ChartHover(app.ax_pred, app.canvas_pred, t)

    def _duration(self, value):
        self.horizon = int(value.split()[0])
        self.draw(self.app._last_result)

    def _factor(self, value):
        self.percent = {"少用 20%": 80, "当前用量": 100, "多用 20%": 120}[value]
        self.draw(self.app._last_result)

    def draw(self, r):
        a = self.app
        plan = estimate_plan(r, self.horizon, self.percent)
        texts = ["—"] * 4
        msg = "记录不足，至少需要两天有效用电跨度。"
        if r and reading_outdated(r.last_update_time):
            msg = "读数已过期或时间异常，请先重新查询。"
        forecast = []
        if plan:
            texts = [
                f"{plan.days_left:.1f} 天",
                f"{plan.target_kwh:.2f} 度",
                f"{plan.missing_kwh:.2f} 度",
                f"¥{plan.price_gap:.2f}",
            ]
            msg = (
                f"{r.current:.2f} 度 ÷ {plan.rate:.2f} 度/天 ≈ {plan.days_left:.1f} 天"
                f"   ·   从 {short_time(r.last_update_time)} 起算，按 ¥{r.price_per_kwh:g}/度估价。"
            )
            for i in range(1, self.horizon + 1):
                forecast.append(
                    (r.history_dates[-1] + dt.timedelta(days=i), max(0, r.current - plan.rate * i))
                )
        for target, value in zip(self.values, texts, strict=True):
            target.configure(text=value)
        a.pred_detail_text.configure(text=msg)
        self.legend.configure(
            text="近 30 天读数   /   度" + (f"       虚线为未来 {self.horizon} 天试算" if plan else "")
        )
        prepare(a.ax_pred, a.t, a.hover_pred)
        if r:
            dates, values = a._filter_points(r.history_dates, r.history_vals, 30)
            draw_balance(a.ax_pred, a.t, dates, values, a.hover_pred, forecast)
        else:
            empty(a.ax_pred, a.t)
        a.canvas_pred.draw_idle()

    def refresh(self, r):
        self.draw(r)
        a = self.app
        clear(a.monthly_pred_frame)
        pending = a._model_request is not None
        ready = (
            r
            and r.daily_avg
            and len(r.history_dates) >= MIN_DATA_POINTS_FOR_PREDICTION
            and not reading_outdated(r.last_update_time)
        )
        a.model_button.configure(
            state="normal" if ready and not pending else "disabled",
            text="计算中…" if pending else "比较趋势模型",
        )
        note = "暂无用电数据"
        if r:
            note = (
                f"{r.effective_avg_note}   ·   基准日均 {r.daily_avg:.2f} 度"
                if r.daily_avg
                else "日均用量待估"
            )
            if a._model_result and a._model_result[0] is r:
                note += "    /    " + a._model_result[1][:45]
            holiday = f"假期参考 {r.standby:.2f} 度/天" if r.standby is not None else "暂无假期参考"
            bills = "     ".join(
                f"{m['month'][5:]} 月 " + (f"¥{m['cost']:.2f}" if m["observed_days"] else "—")
                for m in r.monthly_summary
            )
            label(
                a.monthly_pred_frame,
                f"月度估费    {bills}       ·       {holiday}",
                a.t["text_muted"],
                11,
            ).pack(anchor="w")
        self.model.configure(text=note, wraplength=460)


def room_rows(app, rows):
    by_id = {r["room"]: r for r in rows}
    for room in sorted(app.core.data):
        r = by_id.get(room)
        if not r:
            yield (room, "—", "—", "—", "—", "—", "暂无读数"), "text_muted"
            continue
        days = r["days_left"]
        stale = reading_outdated(r["latest_time"])
        warn = float(app.core.config.get("alert_rules", {}).get("low_power", {}).get("threshold", 20))
        style = (
            "warning"
            if stale
            else "danger"
            if r["balance"] <= warn
            else "accent"
            if room == app.core.current_room
            else ""
        )
        yield (
            (
                room,
                f"{r['balance']:.2f}",
                f"{r['daily_avg']:.2f}" if r["daily_avg"] else "—",
                "请更新" if stale else f"{days:.1f} 天" if days is not None else "—",
                f"¥{r['month_cost']:.2f}" if r["month_observed"] else "—",
                f"¥{r['per_person_cost']:.2f}" if r["month_observed"] else "—",
                short_time(r["latest_time"]),
            ),
            style,
        )


class Rooms:
    def __init__(self, parent, app):
        self.app = app
        t = app.t
        app.compare_frame = panel(parent, t)
        app.compare_frame.pack(fill="both", expand=True, pady=(0, 14))
        head = frame(app.compare_frame)
        head.pack(fill="x", padx=17, pady=(13, 3))
        label(head, "双击房间切换到概览", t["text_secondary"], 13).pack(side="left")
        button(head, t, "完整明细", app.open_overview, width=85, style="link").pack(side="right")
        button(head, t, "新增房间", app.add_room_dialog, width=95, glyph="plus").pack(
            side="right", padx=8
        )
        self.table = Table(
            app.compare_frame,
            t,
            [
                ("房间", 70),
                ("余额 / 度", 80),
                ("日均 / 度", 80),
                ("预计可用", 83),
                ("本月估费", 84),
                ("人均估费", 84),
                ("读数时间", 126),
            ],
        )
        self.table.tree.bind("<Double-1>", self._choose)
        self.table.tree.bind("<Return>", self._choose)
        chart = panel(parent, t, height=225)
        chart.pack(fill="x")
        chart.pack_propagate(False)
        label(chart, "本月预估电费   /   元", t["text"], 15, True).pack(
            anchor="w", padx=18, pady=(14, 0)
        )
        app.fig_compare, app.ax_compare, app.canvas_compare = plot(chart, t)

    def _choose(self, event):
        i = self.table.index()
        if i is not None and i < len(self.rooms):
            self.app.on_room_selected(self.rooms[i])
            self.app.tabview.set(HOME)

    def refresh(self):
        a = self.app
        rows = a.core.get_room_overview()
        data = list(room_rows(a, rows))
        self.rooms = [x[0][0] for x in data]
        self.table.show(data, "还没有房间，先添加一个宿舍")
        ax = a.ax_compare
        prepare(ax, a.t)
        valid = [r for r in rows if r["month_observed"]]
        if valid:
            costs = [r["month_cost"] for r in valid]
            bars = ax.bar(
                [r["room"] for r in valid],
                costs,
                width=0.44,
                color=[
                    a.t["accent" if r["room"] == a.core.current_room else "chart_bar"] for r in valid
                ],
            )
            ax.set_ylim(0, max(1, max(costs)) * 1.29)
            ax.bar_label(bars, fmt="%.2f", padding=4, color=a.t["text_secondary"], fontsize=8)
        else:
            empty(ax, a.t, "本月暂无可计算的用量")
        a.canvas_compare.draw_idle()


def open_overview(app):
    win = ctk.CTkToplevel(app)
    win.title("房间明细")
    win.configure(fg_color=app.t["bg"])
    fit_window(win, 1110, 490)
    win.transient(app)
    table = Table(
        panel_body := panel(win, app.t),
        app.t,
        [
            ("房间", 80),
            ("余额 / 度", 86),
            ("余额估值", 90),
            ("预计可用", 88),
            ("人数", 57),
            ("本月估费", 92),
            ("人均估费", 88),
            ("读数时间", 160),
            ("滞后", 78),
            ("来源", 94),
        ],
    )
    panel_body.pack(fill="both", expand=True, padx=14, pady=14)
    rows = []
    for r in app.core.get_room_overview():
        days = r["days_left"]
        rows.append(
            (
                (
                    r["room"],
                    f"{r['balance']:.2f}",
                    f"¥{r['cost_val']:.2f}",
                    f"{days:.1f} 天" if days is not None else "—",
                    r["members"],
                    f"¥{r['month_cost']:.2f}" if r["month_observed"] else "—",
                    f"¥{r['per_person_cost']:.2f}" if r["month_observed"] else "—",
                    r["latest_time"],
                    f"{r['stale_days']} 天" if r["stale_days"] >= 0 else "—",
                    {"api_time": "学校读数", "local_time": "本地采样"}.get(
                        r["time_source"], r["time_source"]
                    ),
                ),
                "warning" if reading_outdated(r["latest_time"]) else "",
            )
        )
    table.show(rows)
    return win
