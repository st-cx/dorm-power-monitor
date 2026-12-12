# -*- coding: utf-8 -*-
"""主窗口布局回归探针：覆盖高 DPI 下按钮消失与预算条文字遮挡。"""

import os
import sys

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT not in sys.path:
    sys.path.insert(0, PROJECT)

import app.main as main_mod  # noqa: E402


def _inside(root, widget) -> bool:
    """控件必须已映射，且完整位于根窗口客户区内。"""
    if widget is None:
        return False
    if not widget.winfo_ismapped() or widget.winfo_width() <= 1 or widget.winfo_height() <= 1:
        return False
    x = widget.winfo_rootx() - root.winfo_rootx()
    y = widget.winfo_rooty() - root.winfo_rooty()
    return (0 <= x < root.winfo_width()
            and 0 <= y < root.winfo_height()
            and x + widget.winfo_width() <= root.winfo_width()
            and y + widget.winfo_height() <= root.winfo_height())


def _overlaps(a, b) -> bool:
    ax1, ay1 = a.winfo_rootx(), a.winfo_rooty()
    ax2, ay2 = ax1 + a.winfo_width(), ay1 + a.winfo_height()
    bx1, by1 = b.winfo_rootx(), b.winfo_rooty()
    bx2, by2 = bx1 + b.winfo_width(), by1 + b.winfo_height()
    return ax1 < bx2 and ax2 > bx1 and ay1 < by2 and ay2 > by1


def main() -> int:
    # 避免探针在系统托盘留下图标；窗口透明但保持真实布局计算。
    main_mod.TrayManager.start = lambda self: None
    app = main_mod.CyberApp()
    app.attributes("-alpha", 0.0)
    app.geometry("900x700")
    app.update()

    app.card_wow.set("↑20%", "比较", "#814431")
    checks = {
        "chart_fits_native_canvas": all(abs(a - b) <= 1 for a, b in zip(
            app.canvas.get_width_height(physical=True), (app.canvas.get_tk_widget().winfo_width(),
                                                        app.canvas.get_tk_widget().winfo_height()))),
        "fetch_button_visible": _inside(app, app.btn_fetch),
        "fetch_all_button_visible": _inside(app, app.btn_fetch_all),
        "status_visible": _inside(app, app.lbl_status),
        "advice_visible": _inside(app, app.lbl_advice),
        "secondary_action_visible": _inside(app, getattr(app, "btn_settings", None)),
        "rate_card_visible": _inside(app, app.card_rate),
        "budget_text_not_cutting_bar": not _overlaps(
            app.budget_bar._bar, app.budget_bar._pct_label),
        "dynamic_card_text_contrast": (
            app.card_wow.lbl_value.cget("text_color") == "#ffffff"
            and app.card_wow.lbl_sub.cget("text_color") == "#f2f2f2"),
    }

    app.tabview.set("📈 消耗分析")
    app._on_tab_changed()
    app.update()
    checks["consumption_summary_visible"] = (
        _inside(app, app.monthly_frame)
        and any(child.winfo_ismapped() for child in app.monthly_frame.winfo_children()))

    app.tabview.set("🔮 预测")
    app._on_tab_changed()
    app.update()
    checks["prediction_summary_visible"] = (
        _inside(app, app.monthly_pred_frame)
        and any(child.winfo_ismapped() for child in app.monthly_pred_frame.winfo_children()))

    app.tabview.set("🏠 对比")
    app._on_tab_changed()
    app.update()
    checks["compare_chart_visible"] = _inside(
        app, app.canvas_compare.get_tk_widget())

    for name, ok in checks.items():
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")

    app.quit_app()
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
