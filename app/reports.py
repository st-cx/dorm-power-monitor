"""Self-contained, printable reports using exactly the observed consumption intervals."""

import datetime as dt
from html import escape
from pathlib import Path

from .constants import RECHARGE_THRESHOLD
from .period_insights import generate_insights
from .timeutils import time_utils
from .utils import file_utils


def generate_report(room, records, price, budget, period):
    now = dt.datetime.now()
    days = 7 if period == "weekly" else 30
    start = now.date() - dt.timedelta(days=days - 1)
    points = sorted(
        (t, float(r["balance"]))
        for r in records
        if (t := time_utils.parse_flexible_time(r.get("time"))) and start <= t.date() <= now.date()
    )
    if len(points) < 2:
        return False, "该周期内数据不足"
    times, values = zip(*points, strict=True)

    def stats(since):
        return generate_insights(
            records, today=now.date(), current_start=since, current_end=now.date(), price_per_kwh=price
        )["period"]

    totals = stats(start)
    if not totals["reference_days"]:
        return False, "该周期缺少可归属的用电跨度"
    # Use the dashboard's end-month convention for the separate monthly budget.
    from .analysis import CostCalculator

    month = CostCalculator.monthly_summary(records, price, 1)[0]
    month_note = "本月还没有可计算的用量"
    if month["observed_days"]:
        month_note = f"本月预估电费 ¥{month['cost']:.2f}"
        if budget > 0:
            month_note += f"　占 ¥{budget:g} 预算的 {month['cost'] / budget:.1%}"
    avg = totals["current_daily_avg"]
    daily = f"{avg:.2f} 度 / 天" if avg is not None else "相邻观测不足"
    content = []
    for item in reversed(totals["daily"]):
        gap = item["observed_span_days"]
        note = f"跨 {gap} 天累计" if gap > 1 else "相邻日读数"
        if item["partial"]:
            note += "，今天仍在累计"
        usage = f"{item['kwh']:.2f} 度"
        estimate = f"¥{item['kwh'] * price:.2f}"
        if not item["within_period"]:
            note = "跨越统计起点，未计入"
            usage = estimate = "—"
        content.append(
            f"<tr><td>{item['date']}</td><td>{usage}</td><td>{estimate}</td>"
            f"<td>{item['balance_end']:.2f} 度</td><td>{note}</td></tr>"
        )
    name = "近 7 天用电周报" if days == 7 else "近 30 天用电月报"
    html = _TEMPLATE.format(
        title=name,
        room=escape(str(room)),
        price=price,
        now=now,
        start=start,
        cost=totals["current_cost"],
        kwh=totals["current_kwh"],
        daily=daily,
        coverage=totals["complete_days"],
        days=days,
        first=values[0],
        last=values[-1],
        month=month_note,
        chart=_render_report_chart(times, values, name),
        rows="".join(content),
    )
    try:
        path = (
            Path(file_utils.get_export_directory()) / f"report_{room}_{period}_{now:%Y%m%d_%H%M%S}.html"
        )
        path.write_text(html, encoding="utf-8")
        return True, str(path)
    except OSError as exc:
        return False, f"保存报表失败，{exc}"


def _render_report_chart(times, balances, title):
    """Offline vector drawing, sized to print without any web or GUI dependency."""
    lo, hi = min(balances), max(balances)
    span = max(1.0, (times[-1] - times[0]).total_seconds())
    points = [
        (44 + (time - times[0]).total_seconds() / span * 680, 169 - (value - lo) / max(hi - lo, 1) * 143)
        for time, value in zip(times, balances, strict=True)
    ]
    path = " ".join(f"{x:.2f},{y:.2f}" for x, y in points)
    guides = []
    for i in range(4):
        y = 169 - i * 143 / 3
        guides.append(
            f'<path d="M44 {y:.2f} H724" stroke="#dae5e9" stroke-dasharray="4 4"/>'
            f'<text x="36" y="{y + 4:.2f}" text-anchor="end">{lo + max(hi - lo, 1) * i / 3:.0f}</text>'
        )
    markers = []
    for i, (x, y) in enumerate(points):
        color = "#cc761c" if i and balances[i] - balances[i - 1] > RECHARGE_THRESHOLD else "#00816b"
        radius = 3.7 if color == "#cc761c" or i == len(points) - 1 else 1.6
        markers.append(
            f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{color}">'
            f"<title>{times[i]:%m/%d %H:%M}　{balances[i]:.2f} 度</title></circle>"
        )
    return f"""<svg role="img" aria-label="{escape(title)}电量走势" viewBox="0 0 756 205">
    <defs><linearGradient id="tint" x2="0" y2="1"><stop stop-color="#62d8b4" stop-opacity=".45"/>
    <stop offset="1" stop-color="#62d8b4" stop-opacity=".03"/></linearGradient></defs>
    <g fill="#547180" font-size="12">{"".join(guides)}
    <text x="44" y="196">{times[0]:%m/%d %H:%M}</text>
    <text x="724" y="196" text-anchor="end">{times[-1]:%m/%d %H:%M}</text></g>
    <polygon points="44,169 {path} 724,169" fill="url(#tint)"/>
    <polyline points="{path}" stroke="#00816b" stroke-width="2.3" stroke-linejoin="round" fill="none"/>
    {"".join(markers)}</svg>"""


_TEMPLATE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} · {room}</title>
<style>
*{{box-sizing:border-box}}body{{margin:auto;max-width:940px;padding:4vw 3vw;color:#19333f;
font:14px/1.65 "Microsoft YaHei UI",sans-serif;background:#f2f6f8}}
header,section{{background:white;padding:22px 26px;margin-bottom:16px;border:1px solid #dce5eb;border-radius:16px}}
h1,h2,p{{margin:0 0 7px}}h1{{font-size:27px}}h2{{font-size:16px}}
small,p{{color:#536c7a}}strong{{display:block;color:#00715d;font-size:clamp(17px,2.5vw,23px)}}
.summary{{display:flex;gap:32px;flex-wrap:wrap;margin-top:22px}}svg{{display:block;width:100%}}
div.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:13px;white-space:nowrap}}
td,th{{text-align:left;padding:10px;border-bottom:1px solid #e1e9ec}}th{{background:#edf5f6}}
@media print{{body{{background:white;padding:0}}header,svg,tr{{break-inside:avoid}}div.scroll{{overflow:visible}}}}
</style></head><body>
<header><p>宿舍用电　 /　 {room}</p><h1>{title}</h1>
<p>{start:%Y-%m-%d} 至 {now:%Y-%m-%d}　 ·　 ¥{price:g} / 度</p>
<div class="summary"><div>可归属用量与估费<strong>{kwh:.2f} 度 (¥{cost:.2f})</strong></div>
<div>相邻读数折算日均<strong>{daily}</strong></div><div>最近读数<strong>{last:.2f} 度</strong></div></div></header>
<section><h2>剩余电量走势</h2><p>区间首笔 {first:.2f} 度，橙点标记余额跳升。</p>{chart}</section>
<section><h2>{month}</h2><p>统计期 {days} 天，包含 {coverage} 个已结束且有相邻读数的观测日。今日为部分观测。</p>
<div class="scroll"><table><thead><tr><th>结束日期</th><th>观测用量</th><th>估算费用</th><th>期末余额</th>
<th>记录说明</th></tr></thead><tbody>{rows}</tbody></table></div></section>
<small>生成于 {now:%Y-%m-%d %H:%M}。费用按当前电价估算，实际付款请查充值账本。跨月用量按结束月计入预算。</small>
</body></html>"""
