"""Current room overview. All amounts on this page are explicitly labeled."""

import datetime as dt

import customtkinter as ctk

from ..decisions import reading_outdated, reading_status
from ..timeutils import TimeUtils
from ..ui_components import BudgetBar, CompactCard, StatCard
from .art import campus, icon
from .charts import ChartHover, draw_balance, draw_usage, empty, make_plot, prepare
from .kit import button, frame, label, panel, segment
from .shell import INSIGHTS, LEDGER, USAGE

CHART_RANGES = [("7天", 7), ("30天", 30), ("90天", 90), ("全部", 0)]


def short_time(value):
    stamp = TimeUtils.parse_flexible_time(value)
    if not stamp:
        return "未记录"
    if stamp.date() == dt.date.today():
        return stamp.strftime("今天 %H:%M")
    return stamp.strftime("%m/%d %H:%M" if stamp.year == dt.date.today().year else "%y/%m/%d %H:%M")


class Dashboard:
    def __init__(self, parent, app):
        self.app = app
        self.t = t = app.t
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(1, weight=1)
        top = frame(parent, height=188)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 14))
        top.grid_propagate(False)
        top.grid_rowconfigure(0, weight=1)
        top.grid_columnconfigure(0, weight=58, uniform="tile")
        top.grid_columnconfigure(1, weight=42, uniform="tile")
        hero = frame(top, t["hero"], corner_radius=16)
        hero.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        art = label(hero, "", image=ctk.CTkImage(campus(), size=(180, 86)), width=180, height=86)
        art.place(relx=1, x=-10, y=14, anchor="ne")
        self.art = art
        label(hero, "剩余电量", t["hero_muted"], 14, True).place(x=21, y=18)
        self.condition = label(
            hero,
            "",
            t["hero_pop"],
            11,
            True,
            anchor="center",
            height=22,
            corner_radius=7,
            fg_color="#20534A",
            padx=9,
        )
        self.condition.place(x=94, y=18)
        app.card_balance = StatCard(hero, t, "度", 42)
        app.card_balance.place(x=19, y=42)
        frame(hero, "#2C5751", height=1).place(x=20, y=107, relwidth=0.90)
        self.stats = []
        for fraction, name, unit in (
            (0, "预计可用", "天"),
            (0.33, "日均用电", "度"),
            (0.65, "余额折合", "元"),
        ):
            label(hero, name, t["hero_muted"], 12).place(relx=fraction, x=21, y=119)
            value = StatCard(hero, t, unit, 22, t["hero_pop"] if not fraction else t["hero_text"])
            value.place(relx=fraction, x=20, y=138)
            self.stats.append(value)
        app.card_days, app.card_rate, app.card_cost = self.stats
        app.tooltip.bind_tooltip(app.card_cost, "最近一次读数乘以当前电价，仅作估值")
        app.tooltip.bind_tooltip(app.card_days, "从最近一次读数算起。用量、校历变化会影响估算结果。")
        self.budget = panel(top, t)
        self.budget.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.budget.grid_propagate(False)
        self.budget.grid_columnconfigure(0, weight=1)
        first = frame(self.budget)
        first.grid(row=0, column=0, padx=19, pady=(16, 0), sticky="ew")
        label(first, "本月预估电费", t["text_secondary"], 14, True).pack(side="left")
        self.price = label(first, "", t["text_muted"], 11)
        self.price.pack(side="right")
        amount = frame(self.budget)
        amount.grid(row=1, column=0, padx=18, pady=(5, 2), sticky="ew")
        self.spent = label(amount, "—", t["text"], 30, True, numeric=True)
        self.spent.pack(side="left")
        self.limit = label(amount, "", t["text_muted"], 12)
        self.limit.pack(side="left", padx=(9, 0), anchor="s", pady=(0, 4))
        app.budget_bar = BudgetBar(self.budget, t)
        app.budget_bar.grid(row=2, column=0, padx=20, pady=(4, 0), sticky="ew")
        self.budget_note = label(self.budget, "", t["text_secondary"], 12)
        self.budget_note.grid(row=3, column=0, padx=20, pady=(6, 0), sticky="w")
        app.budget_label = label(self.budget, "", t["text_secondary"], 12)
        app.budget_label.grid(row=4, column=0, padx=20, pady=(8, 0), sticky="w")

        chart = panel(parent, t)
        chart.grid(row=1, column=0, sticky="nsew")
        header = frame(chart)
        header.pack(fill="x", padx=18, pady=(12, 2))
        self.heading = label(header, "电量走势", t["text"], 16, True)
        self.heading.pack(side="left")
        self.count = label(header, "", t["text_muted"], 11)
        self.count.pack(side="left", padx=(11, 0), pady=(4, 0))
        app.range_btn = segment(
            header,
            t,
            [s for s, _ in CHART_RANGES],
            next(s for s, n in CHART_RANGES if n == app._chart_range_days),
            app.on_range_changed,
            209,
        )
        app.range_btn.pack(side="right")
        app.btn_chart_toggle = button(
            header,
            t,
            "看用量",
            app.toggle_chart_type,
            glyph="chart",
            width=101,
            height=31,
            style="quiet",
            size=12,
        )
        app.btn_chart_toggle.pack(side="right", padx=(0, 10))
        app.tooltip.bind_tooltip(app.btn_chart_toggle, "切换剩余电量和区间用量  Ctrl+B")
        axis_note = frame(chart)
        axis_note.pack(side="bottom", fill="x", padx=19, pady=(2, 11))
        app.lbl_freshness = label(axis_note, "", t["text_muted"], 11)
        app.lbl_freshness.pack(side="left")
        self.legend = label(axis_note, "", t["text_secondary"], 11)
        self.legend.pack(side="right")
        app.fig, app.ax, app.canvas = make_plot(chart, 2.3, t["card_bg"])
        app.canvas.get_tk_widget().pack(fill="both", expand=True, padx=14, pady=(3, 0))
        app.hover_main = ChartHover(app.ax, app.canvas, t)

        bottom = frame(parent)
        bottom.grid(row=2, column=0, sticky="ew", pady=(14, 0))
        for i, (title, glyph, tone, key, attr) in enumerate(
            (
                ("  本月用电", "bolt", "blue", USAGE, "card_monthly_usage"),
                ("  周用电变化", "compare", "accent", INSIGHTS, "card_wow"),
                ("  累计实付", "wallet", "warning", LEDGER, "card_recharge"),
            )
        ):
            card = CompactCard(bottom, t, title, glyph, tone)
            setattr(app, attr, card)
            bottom.grid_columnconfigure(i, weight=1, uniform="summary")
            card.grid(row=0, column=i, sticky="ew", padx=((0, 9), (5, 5), (9, 0))[i])
            go = label(card, "", t["text_muted"], 12, image=icon("arrow", t["text_muted"], 15), width=16)
            go.place(relx=1, x=-15, y=10, anchor="ne")
            for w in (card, card.lbl_title, card.lbl_value, card.lbl_sub, go):
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda e, key=key: app.tabview.set(key), add="+")
        self._drawn = None

    def observation(self, r):
        app = self.app
        when = app.core.last_successful_query(app.core.current_room) or (r.last_fetch_time if r else "")
        source = (
            {"api_time": "学校读数", "local_time": "本地采样"}.get(r.time_source, "读数")
            if r
            else "读数"
        )
        stamp = short_time(r.last_update_time) if r else "暂无"
        app.lbl_freshness.configure(text=f"{source}  {stamp}     ·     最近查询成功  {short_time(when)}")
        status, _, tone = reading_status(r, app.core.config.get("alert_rules", {}))
        fg, bg = {"danger": ("#FFD6D0", "#743F39"), "warning": ("#FFE1AE", "#654B2E")}.get(
            tone, (self.t["hero_pop"], "#20534A")
        )
        self.condition.configure(text=status, text_color=fg, fg_color=bg)
        reliable = r and r.days_left is not None and not reading_outdated(r.last_update_time)
        app.card_days.update_value(f"{r.days_left:.1f}" if reliable else "—")

    def refresh(self, r):
        app = self.app
        self.observation(r)
        app.card_balance.update_value(f"{r.current:.2f}" if r else "—")
        app.card_rate.update_value(f"{r.daily_avg:.2f}" if r and r.daily_avg else "—")
        app.card_cost.update_value(f"{r.current_cost:.2f}" if r else "—")
        price, budget = app.core.price_per_kwh, app.core.monthly_budget
        observed = r and r.monthly_summary[0]["observed_days"]
        self.price.configure(text=f"¥{price:g} / 度")
        self.spent.configure(text=f"¥{r.monthly_cost:.2f}" if observed else "—")
        self.limit.configure(text=f"/ 预算 ¥{budget:g}" if budget > 0 else "未设预算")
        limit = app.core.config.get("alert_rules", {}).get("over_budget", {}).get("threshold_pct", 80)
        app.budget_bar.set_pct(r.budget_pct if observed and budget > 0 else None, float(limit))
        self.budget_note.configure(text="本月暂无可计算用量", text_color=self.t["text_muted"])
        app.budget_label.configure(text="人均估费待观测")
        if observed:
            left = budget - r.monthly_cost
            self.budget_note.configure(
                text=(
                    ("预算剩余" if left >= 0 else "超出预算") + f"   ¥{abs(left):.2f}"
                    if budget > 0
                    else "可在偏好设置中填写预算"
                ),
                text_color=self.t["danger" if left < 0 and budget > 0 else "text_secondary"],
            )
            app.budget_label.configure(
                text=f"人均估费   ¥{r.per_person_cost:.2f}     ·     {r.room_members} 人均摊"
            )
        app.card_monthly_usage.set(
            f"{r.monthly_summary[0]['consumed_kwh']:.2f} 度" if observed else "—",
            f"已记录 {observed} 个用电区间" if observed else "等待本月读数",
        )
        wow = r.week_over_week if r else {}
        if wow.get("change_pct") is not None:
            app.card_wow.set(
                f"{wow['change_pct']:+.1f}%",
                f"近 7 天 {wow['this_week']:.1f} 度 · 前周 {wow['last_week']:.1f} 度",
            )
        else:
            app.card_wow.set("—", "暂缺可比的两周用量")
        receipts = app.core.list_recharges()
        paid = [item["amount_yuan"] for item in receipts if item.get("amount_yuan") is not None]
        unknown = len(receipts) - len(paid)
        app.card_recharge.set(
            f"¥{sum(paid):.2f}" if paid else "—",
            f"已录 {len(paid)} 笔" + (f" · {unknown} 笔金额待补" if unknown else " · 查看分摊"),
        )
        self.draw(r)

    def draw(self, r):
        app = self.app
        days = app._chart_range_days
        line = app._chart_type == "line"
        sig = (id(r), days, line, dt.date.today())
        if sig == self._drawn and r is getattr(self, "_source", None):
            return
        self._source = r
        ax = app.ax
        prepare(ax, self.t, app.hover_main)
        self.heading.configure(text="剩余电量" if line else "观测用量")
        app.btn_chart_toggle.configure(
            text="看用量" if line else "看余额",
            image=icon("chart" if line else "trend", self.t["text_secondary"], 16),
        )
        count = 0
        note = ""
        if r is None:
            empty(ax, self.t)
        elif line:
            dates, vals = app._filter_points(r.history_dates, r.history_vals, days)
            count = len(dates)
            jumps = draw_balance(ax, self.t, dates, vals, app.hover_main)
            note = f"●  {jumps} 次余额跳升" if jumps else "悬停查看读数"
        else:
            cutoff = (dt.date.today() - dt.timedelta(days=days - 1)).isoformat() if days else ""
            data = [row for row in r.daily_history if row["date"] >= cutoff]
            count = len(data)
            draw_usage(ax, self.t, data, r.daily_avg, app.hover_main)
            note = (
                "橙色为跨日累计"
                if any(x["span_days"] > 1 for x in data)
                else f"虚线为日均 {r.daily_avg:.2f} 度"
                if r.daily_avg and data
                else ""
            )
        self.count.configure(text=f"度   ·   {count} 条" + ("读数" if line else "记录"))
        self.legend.configure(
            text=note,
            text_color=self.t["chart_pred"]
            if "跳升" in note or "橙色" in note
            else self.t["text_muted"],
        )
        app.canvas.draw_idle()
        self._drawn = sig
