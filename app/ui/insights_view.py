"""Side-by-side comparisons of equal length periods ending yesterday."""

import datetime as dt

from ..period_insights import generate_insights
from .kit import Table, frame, label, panel, segment


class InsightsView:
    def __init__(self, parent, app):
        self.app = app
        self.days = 7
        t = app.t
        banner = panel(parent, t)
        banner.pack(fill="x", pady=(0, 14))
        head = frame(banner)
        head.pack(fill="x", padx=19, pady=(15, 8))
        self.title = label(head, "", t["text"], 16, True)
        self.title.pack(side="left")
        self.range_select = segment(head, t, ["近7天", "近30天"], "近7天", self._range_changed, 142)
        self.range_select.pack(side="right")
        self.note = label(banner, "", t["text_secondary"], 12, wraplength=624)
        self.note.pack(anchor="w", padx=20, pady=(0, 15))
        row = frame(parent)
        row.pack(fill="x", pady=(0, 14))
        self.cards = []
        for i, title in enumerate(("本期用电", "上期用电", "本期日均")):
            row.grid_columnconfigure(i, weight=1, uniform="metrics")
            card = panel(row, t)
            card.grid(row=0, column=i, sticky="ew", padx=((0, 8), (6, 6), (8, 0))[i])
            label(card, title, t["text_secondary"], 12).pack(anchor="w", padx=16, pady=(12, 2))
            value = label(card, "", t["accent" if not i else "text"], 22, True, numeric=True)
            value.pack(anchor="w", padx=16)
            info = label(card, "", t["text_muted"], 11)
            info.pack(anchor="w", padx=16, pady=(1, 13))
            self.cards.append((value, info))
        table = panel(parent, t)
        table.pack(fill="both", expand=True)
        label(table, "同期逐日对照", t["text"], 15, True).pack(anchor="w", padx=18, pady=(13, 2))
        self.table = Table(
            table,
            t,
            [
                ("本期日期", 96),
                ("观测用量", 105),
                ("上期日期", 96),
                ("观测用量", 105),
                ("相差", 92),
                ("说明", 115),
            ],
        )

    def _range_changed(self, value):
        self.days = 30 if value == "近30天" else 7
        self.refresh()

    def refresh(self):
        core = self.app.core
        end = dt.date.today() - dt.timedelta(days=1)
        start = end - dt.timedelta(days=self.days - 1)

        def period(stop):
            return generate_insights(
                core.data.get(core.current_room, []),
                current_start=stop - dt.timedelta(days=self.days - 1),
                current_end=stop,
                school_calendar=core.config.get("school_calendar"),
                price_per_kwh=core.price_per_kwh,
            )

        report = period(end)
        p = report["period"]
        prev = period(start - dt.timedelta(days=1))["period"]
        change = p["change_pct"]
        self.title.configure(
            text=f"{start:%m/%d} 至 {end:%m/%d}    "
            + (f"较上期 {change:+.1f}%" if change is not None else "暂不可比")
        )
        note = "两个周期均有相邻日读数，可直接比较。"
        if report["insights"]:
            note = report["insights"][0]["detail"]
        self.note.configure(text=note + f"  本期相邻观测 {p['complete_days']}/{self.days} 天。")
        for i, stats in enumerate((p, prev, p)):
            avg = i == 2
            value = (
                stats["current_daily_avg"]
                if avg
                else stats["current_kwh"]
                if stats["reference_days"]
                else None
            )
            self.cards[i][0].configure(
                text=f"{value:.2f} 度" + (" / 天" if avg else "") if value is not None else "—"
            )
            sub = (
                "按相邻读数间隔折算"
                if avg
                else (f"折合约 ¥{stats['current_cost']:.2f}" if value is not None else "缺少可归属记录")
            )
            self.cards[i][1].configure(text=sub)

        def index(data):
            return {x["date"]: x["kwh"] for x in data["daily"] if x["observed_span_days"] == 1}

        a, b = index(p), index(prev)
        rows = []
        for offset in range(self.days):
            date = end - dt.timedelta(days=offset)
            old = date - dt.timedelta(days=self.days)
            x, y = a.get(str(date)), b.get(str(old))
            delta = x - y if x is not None and y is not None else None
            rows.append(
                (
                    (
                        f"{date:%m/%d}",
                        f"{x:.2f} 度" if x is not None else "—",
                        f"{old:%m/%d}",
                        f"{y:.2f} 度" if y is not None else "—",
                        f"{delta:+.2f} 度" if delta is not None else "—",
                        "相邻观测" if delta is not None else "缺相邻读数",
                    ),
                    "" if delta is not None else "text_muted",
                )
            )
        self.table.show(rows)
