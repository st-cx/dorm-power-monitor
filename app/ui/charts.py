"""High-DPI charts with a reusable hover layer. Never redraw on every mouse event."""

import datetime as dt
from bisect import bisect_left
from types import SimpleNamespace

import matplotlib as mpl
import matplotlib.dates as mdates
import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from ..constants import RECHARGE_THRESHOLD

mpl.rcParams["font.sans-serif"] = ["Microsoft YaHei UI", "Microsoft YaHei", "SimHei", "DejaVu Sans"]
mpl.rcParams["axes.unicode_minus"] = False


class EmbeddedCanvas(FigureCanvasTkAgg):
    def _update_device_pixel_ratio(self, event=None):
        super()._update_device_pixel_ratio(event)
        widget = self.get_tk_widget()
        width, height = widget.winfo_width(), widget.winfo_height()
        if width > 1 and height > 1 and self.get_width_height(physical=True) != (width, height):
            self.resize(SimpleNamespace(width=width, height=height))


def make_plot(parent, height, background):
    fig = Figure(figsize=(5, height), dpi=100, facecolor=background)
    ax = fig.add_subplot(111, facecolor=background)
    canvas = EmbeddedCanvas(fig, parent)
    widget = canvas.get_tk_widget()
    widget.configure(highlightthickness=0, bg=background, width=1, height=1)

    def position(event):
        scale = parent._get_widget_scaling()
        width = max(180, event.width / scale)
        height = max(85, event.height / scale)
        fig.subplots_adjust(
            left=45 / width, right=1 - 24 / width, top=1 - 11 / height, bottom=30 / height
        )

    widget.bind("<Configure>", position, add="+")
    return fig, ax, canvas


class ChartHover:
    """Nearest point by date. A single saved background supports fast blitting."""

    def __init__(self, ax, canvas, theme):
        self.ax, self.canvas, self.theme = ax, canvas, theme
        self.annot = ax.annotate(
            "",
            xy=(0, 0),
            xytext=(12, 10),
            textcoords="offset points",
            bbox=dict(boxstyle="round,pad=.55", fc=theme["tooltip_bg"], ec=theme.get("border", "none")),
            fontsize=8,
            linespacing=1.55,
            color=theme["text"],
            zorder=100,
            animated=True,
        )
        self.guide = None
        self.clear()
        canvas.mpl_connect("motion_notify_event", self._on_move)
        canvas.mpl_connect("figure_leave_event", self._hide)
        canvas.mpl_connect("draw_event", self._save)

    def clear(self):
        self._points = []
        self._xs = []
        self._active = None
        self._background = None
        if self.annot not in self.ax.texts:
            self.ax.add_artist(self.annot)
        self.annot.set_visible(False)
        if self.guide is not None:
            self.guide.set_visible(False)
        self.guide = None

    def register_points(self, xs, ys, labels=None):
        values = mdates.date2num(xs) if len(xs) and isinstance(xs[0], dt.date) else xs
        self._points.extend(
            zip(values, ys, labels if labels is not None else [None] * len(ys), strict=True)
        )
        self._points.sort(key=lambda pt: pt[0])
        self._xs = [pt[0] for pt in self._points]

    def _save(self, event):
        self._background = self.canvas.copy_from_bbox(self.ax.figure.bbox)
        self._active = None
        self.annot.set_visible(False)
        if self.guide is not None:
            self.guide.set_visible(False)

    def _hide(self, event=None):
        if self._active is None:
            return
        self._active = None
        self.annot.set_visible(False)
        if self.guide is not None:
            self.guide.set_visible(False)
        if self._background is not None:
            self.canvas.restore_region(self._background)
            self.canvas.blit(self.ax.figure.bbox)

    def _on_move(self, event):
        if (
            event.inaxes is not self.ax
            or event.xdata is None
            or not self._xs
            or self._background is None
        ):
            return self._hide()
        i = bisect_left(self._xs, event.xdata)
        if i == len(self._xs) or (i and event.xdata - self._xs[i - 1] < self._xs[i] - event.xdata):
            i -= 1
        if i == self._active:
            return
        x, y, text = self._points[i]
        px, py = self.ax.transData.transform((x, y))
        area = self.ax.bbox
        if abs(event.x - px) > max(45 * self.canvas.device_pixel_ratio, area.width * 0.15):
            return self._hide()
        self._active = i
        self.canvas.restore_region(self._background)
        if self.guide is None:
            from matplotlib.lines import Line2D

            self.guide = Line2D(
                [x, x],
                [0, 1],
                transform=self.ax.get_xaxis_transform(),
                animated=True,
                color=self.theme["text"],
                alpha=0.35,
                lw=0.8,
                ls="--",
            )
            self.guide.set_figure(self.ax.figure)
        self.guide.set_xdata([x, x])
        self.guide.set_visible(True)
        self.ax.draw_artist(self.guide)
        left = px > area.x0 + area.width * 0.62
        above = py < area.y0 + area.height * 0.5
        self.annot.xy = (x, y)
        self.annot.set_position((-12 if left else 12, 8 if above else -8))
        self.annot.set_ha("right" if left else "left")
        self.annot.set_va("bottom" if above else "top")
        self.annot.set_text(text or f"{y:.2f}")
        self.annot.set_visible(True)
        self.ax.draw_artist(self.annot)
        self.canvas.blit(self.ax.figure.bbox)


def prepare(ax, t, hover=None):
    ax.clear()
    if hover:
        hover.clear()
    ax.set_facecolor(t["card_bg"])
    for edge in ax.spines.values():
        edge.set_visible(False)
    ax.grid(True, axis="y", color=t["grid"], linewidth=0.65, linestyle=(0, (3, 4)), alpha=0.9)
    ax.set_axisbelow(True)
    ax.tick_params(length=0, pad=6, colors=t["chart_text"], labelsize=8)
    ax.yaxis.set_major_locator(MaxNLocator(5, min_n_ticks=3, steps=[1, 2, 2.5, 5, 10]))
    ax.yaxis.set_major_formatter(mpl.ticker.StrMethodFormatter("{x:g}"))


def empty(ax, t, message="暂无读数，查询余额后可查看走势"):
    ax.set_axis_off()
    ax.text(
        0.5,
        0.5,
        message,
        ha="center",
        va="center",
        transform=ax.transAxes,
        color=t["text_muted"],
        fontsize=10,
    )


def date_ticks(ax, dates, bars=False):
    first, last = dates[0], dates[-1]
    span = (last - first).total_seconds() / 86400
    if span < 1e-6:
        ax.set_xticks([first])
    else:
        locator = mdates.AutoDateLocator(minticks=3, maxticks=8, interval_multiples=True)
        ax.xaxis.set_major_locator(locator)
    fmt = "%H:%M" if 0 < span < 1 else "%y/%m" if span > 170 else "%m/%d"
    ax.xaxis.set_major_formatter(mdates.DateFormatter(fmt))
    pad = max(0.7 if bars else 0.01, span * 0.018) if span else 0.8
    if bars and span <= 8:
        ax.set_xticks(dates)
    ax.set_xlim(mdates.date2num(first) - pad, mdates.date2num(last) + pad)


def draw_balance(ax, t, dates, values, hover, forecast=None):
    if not dates:
        empty(ax, t, "所选时间内没有电量读数，试试更长的范围")
        return 0
    jumps = [i for i in range(1, len(values)) if values[i] - values[i - 1] > RECHARGE_THRESHOLD]
    ax.plot(
        dates,
        values,
        color=t["chart_line"],
        linewidth=1.9,
        solid_capstyle="round",
        solid_joinstyle="round",
        zorder=4,
    )
    labels = [f"{d:%m/%d  %H:%M}\n剩余  {v:.2f} 度" for d, v in zip(dates, values, strict=True)]
    for i in jumps:
        labels[i] += f"\n净增  {values[i] - values[i - 1]:.2f} 度"
    hover.register_points(dates, values, labels)
    if jumps:
        ax.scatter(
            [dates[i] for i in jumps],
            [values[i] for i in jumps],
            s=32,
            facecolors=t["chart_pred"],
            edgecolors=t["card_bg"],
            lw=1.2,
            zorder=5,
        )
    ax.scatter([dates[-1]], [values[-1]], s=106, c=t["chart_line"], alpha=0.17, zorder=5, clip_on=False)
    ax.scatter(
        [dates[-1]],
        [values[-1]],
        s=32,
        c=t["chart_line"],
        edgecolors=t["card_bg"],
        linewidths=1.1,
        zorder=6,
        clip_on=False,
    )
    if forecast:
        fd, fv = zip(*forecast, strict=True)
        ax.plot(
            [dates[-1], *fd], [values[-1], *fv], linestyle=(0, (4, 3)), color=t["chart_pred"], lw=1.9
        )
        hover.register_points(fd, fv, [f"{d:%m/%d}  预计\n剩余  {v:.2f} 度" for d, v in forecast])
    all_y = list(values) + ([v for _, v in forecast] if forecast else [])
    diff = max(1, max(all_y) - min(all_y))
    bottom = max(0, min(all_y) - diff * 0.14)
    top = max(all_y) + diff * 0.13
    if len(dates) > 1 and dates[-1] > dates[0]:
        # Clip a vertical gradient to the original readings. No interpolation of samples.
        x = mdates.date2num(dates)
        path = mpl.path.Path(
            [(x[0], bottom), *zip(x, values, strict=True), (x[-1], bottom), (x[0], bottom)]
        )
        rgba = np.ones((160, 1, 4))
        rgba[:, :, :3] = mpl.colors.to_rgb(t["chart_fill"])
        rgba[:, :, 3] = np.linspace(0.012, 0.32, len(rgba))[:, None]
        gradient = ax.imshow(
            rgba,
            extent=[x[0], x[-1], bottom, top],
            aspect="auto",
            origin="lower",
            interpolation="bicubic",
            zorder=1,
        )
        gradient.set_clip_path(path, transform=ax.transData)
    ax.set_ylim(bottom, top)
    date_ticks(ax, list(dates) + ([d for d, _ in forecast] if forecast else []))
    return len(jumps)


def draw_usage(ax, t, daily, avg, hover):
    if not daily:
        empty(ax, t, "此范围没有可计算的用量，需要不同日期的读数")
        return
    ds = [dt.datetime.fromisoformat(d["date"]) for d in daily]
    vals = [d["consumed"] for d in daily]
    colors = [t["chart_pred"] if d["span_days"] > 1 else t["chart_bar"] for d in daily]
    ax.bar(ds, vals, width=0.69, color=colors, linewidth=0, zorder=3)
    if avg:
        ax.axhline(avg, color=t["chart_line"], lw=1.2, ls=(0, (4, 3)), zorder=4)
    labels = []
    for d, row in zip(ds, daily, strict=True):
        kind = (
            f"跨 {row['span_days']} 天累计"
            if row["span_days"] > 1
            else ("截至最近读数" if d.date() == dt.date.today() else "观测用量")
        )
        labels.append(f"{d:%Y/%m/%d}\n{kind}  {row['consumed']:.2f} 度")
    hover.register_points(ds, vals, labels)
    ax.set_ylim(0, max(1, max(vals), avg or 0) * 1.15)
    date_ticks(ax, ds, True)
