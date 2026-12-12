"""Windows desktop workflows, with a temporary profile and a fake API only."""

import datetime as dt
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

import customtkinter as ctk
from matplotlib.backend_bases import MouseEvent

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))


def descendants(node):
    for child in node.winfo_children():
        yield child
        yield from descendants(child)


def pump(app, done=lambda: True, timeout=7):
    start = time.monotonic()
    while True:
        app.update()
        if done():
            return
        if time.monotonic() - start > timeout:
            raise TimeoutError("window did not reach the expected state")
        time.sleep(0.02)


def inside(root, widget):
    x = widget.winfo_rootx() - root.winfo_rootx()
    y = widget.winfo_rooty() - root.winfo_rooty()
    return (
        widget.winfo_ismapped()
        and widget.winfo_width() > 1
        and widget.winfo_height() > 1
        and x >= 0
        and y >= 0
        and x + widget.winfo_width() <= root.winfo_width() + 1
        and y + widget.winfo_height() <= root.winfo_height() + 1
    )


def probe(profile):
    os.environ["DORM_POWER_DATA_DIR"] = profile
    from app.main import CyberApp
    from app.storage import config_manager as cfg
    from app.storage import data_manager as db
    from app.ui.backup_manager import BackupManagerWindow
    from app.ui.settings_window import SettingsWindow
    from app.ui.shell import HISTORY, HOME, INSIGHTS, LEDGER, PAGES, PLAN, TOOLS

    initial = cfg.load()
    initial.update(
        default_room="1-101",
        notify_enabled=False,
        minimize_to_tray=False,
        api_url="https://example.invalid",
        auto_query_interval_hours=0,
        room_members={"1-101": 3},
    )
    cfg.save(initial)
    now = dt.datetime.now().replace(microsecond=0)
    for room in ("1-101", "1-102"):
        db.add_records_batch(
            room,
            [
                dict(time=str(now - dt.timedelta(days=i, hours=1)), balance=45 + 3 * i)
                for i in range(19, -1, -1)
            ],
        )
    db.add_room("1-103")
    db.add_recharge("1-101", 100, str(now - dt.timedelta(days=7)), amount_yuan=100)
    db.add_recharge("1-101", 20, str(now - dt.timedelta(days=5)))
    entries = [
        dict(
            time=str(now),
            room_id="1-101" if i % 2 else "1-102",
            success=bool(i % 3),
            balance=46.0,
            message="成功" if i % 3 else "模拟失败",
        )
        for i in range(500)
    ]
    (Path(profile) / "query_history.json").write_text(json.dumps(entries), "utf8")
    errors = []
    app = CyberApp()
    app.attributes("-alpha", 0.0)
    app.report_callback_exception = lambda *ex: errors.append(repr(ex))
    try:
        app.geometry("900x630")
        pump(app)
        for mode in ("dark", "light"):
            if mode != app.t["mode"]:
                app.toggle_theme()
            for key in PAGES:
                app.tabview.buttons[key].invoke()
                pump(app)
                assert app.tabview.get() == key
                assert inside(app, app.tabview.pages[key])
                for btn in (
                    *app.tabview.buttons.values(),
                    app.btn_fetch,
                    app.btn_fetch_all,
                    app.btn_settings,
                    app.room_select,
                ):
                    assert inside(app, btn), (key, btn)
                if key == HOME:
                    assert app.canvas.get_tk_widget().winfo_height() > 80
                    app.canvas.draw()
                    x, y, _ = app.hover_main._points[4]
                    px, py = app.ax.transData.transform((x, y))
                    event = MouseEvent("motion_notify_event", app.canvas, px, py)
                    app.hover_main._on_move(event)
                    assert app.hover_main.annot.get_visible()
                    app.hover_main._hide()
                    assert not app.hover_main.annot.get_visible()
                elif key == PLAN:
                    view = app.views[PLAN]
                    view._duration("30 天")
                    view._factor("多用 20%")
                    assert view.values[1].cget("text") == "108.00 度"
                elif key == HISTORY:
                    view = app.history_view
                    assert view.room_select.get() == "当前房间"
                    view._room_changed("全部房间")
                    assert len(view.table.tree.get_children()) == 500
                    view._status_changed("仅失败")
                    assert len(view.table.tree.get_children()) == 167
                elif key == INSIGHTS:
                    app.insights_view._range_changed("近30天")
                    assert len(app.insights_view.table.tree.get_children()) == 30
                elif key == LEDGER:
                    view = app.payments_view
                    with (
                        patch.object(app, "clipboard_clear"),
                        patch.object(app, "clipboard_append") as copy,
                    ):
                        view.copy_button.invoke()
                        assert (
                            "33.34" in copy.call_args.args[0]
                            and "1 笔付款金额待补" in copy.call_args.args[0]
                        )
                    assert inside(app, view.copy_button)
                elif key == TOOLS:
                    for w in descendants(app.tabview.pages[key]):
                        if isinstance(w, ctk.CTkButton):
                            assert inside(app, w), w.cget("text")
            print("PASS 8 pages", mode, "scale", app.tabview.body._get_widget_scaling(), flush=True)

        app.tabview.set(HOME)
        signal = threading.Event()

        def fake(*args):
            signal.wait(1)
            return True, 41.05, "ok", str(now)

        with patch.object(
            app.core.api_client, "fetch_power_balance_with_time", side_effect=fake
        ) as call:
            app.run_fetch()
            app.run_fetch()
            assert app.btn_fetch.cget("state") == "disabled"
            app.on_room_selected("1-102")
            signal.set()
            pump(app, lambda: not app._fetch_in_progress)
            assert call.call_count == 1
            assert app.card_balance.lbl_value.cget("text") == "45.00"
            app.on_room_selected("1-101")
            assert app.card_balance.lbl_value.cget("text") == "41.05"
        with patch.object(
            app.core.api_client,
            "fetch_power_balance_with_time",
            return_value=(False, 0, "请求超时", None),
        ):
            app.run_fetch()
            pump(app, lambda: not app._fetch_in_progress)
            assert "请求超时" in app.lbl_status.cget("text")
            assert app.card_balance.lbl_value.cget("text") == "41.05"
            app.run_fetch_all()
            pump(app, lambda: not app._fetch_in_progress)
            assert app.btn_fetch_all.cget("state") == "normal"
        print("PASS query deduplication, room changed in flight, single/batch timeout", flush=True)

        app.on_room_selected("1-103")
        for key in PAGES:
            app.tabview.set(key)
            pump(app)
            assert app._last_result is None
        assert not app.ax_pred.lines and not app.ax_consumption.patches
        assert app.payments_view.copy_button.cget("state") == "disabled"
        assert app.model_button.cget("state") == "disabled"
        app.on_room_selected("1-101")
        app.tabview.set(LEDGER)
        ledger = app.open_recharge_dialog()
        ledger.attributes("-alpha", 0)
        pump(app)
        fields = [w for w in descendants(ledger) if isinstance(w, ctk.CTkEntry)]
        for field, text in zip(fields, ("29.99", "40.78", str(now), "样本"), strict=True):
            field.insert(0, text)
        save = next(
            w
            for w in descendants(ledger)
            if isinstance(w, ctk.CTkButton) and w.cget("text") == "保存充值"
        )
        assert inside(ledger, save)
        with patch("app.ui.recharge_ledger.messagebox.showerror") as error:
            save.invoke()
            assert not error.called, error.call_args
        assert app.payments_view.split.total == 12999
        ledger.destroy()
        print("PASS empty state, form, ledger and integer-cent settlement", flush=True)

        win = BackupManagerWindow(app, app.core, app.t, app._after_restore)
        win.attributes("-alpha", 0)
        pump(app, lambda: win.job is None)
        win.create.invoke()
        pump(app, lambda: win.job is None)
        assert len(win.items) == 1 and win.items[0]["valid"]
        app.core.update_recharge(str(now), amount_yuan=10)
        win.table.tree.selection_set("0")
        pump(app)
        with (
            patch("app.ui.backup_manager.messagebox.askyesno", return_value=True),
            patch("app.ui.backup_manager.messagebox.showinfo"),
        ):
            win.restore.invoke()
            pump(app)
        assert app.payments_view.split.total == 12999
        print("PASS snapshot creation, integrity check, selected restore", flush=True)

        with patch.object(SettingsWindow, "_activate", lambda self: None):
            settings = app.open_config()
            settings.attributes("-alpha", 0)
            pump(app)
            assert settings.entries["api_url"].cget("show") == "•"
            for name in settings.forms:
                settings.tabs.set(name)
                pump(app)
                assert inside(settings, settings.save_button)
            settings._close()
        assert not errors, errors
        print("PASS preference tabs, no callback errors", flush=True)
    finally:
        app.quit_app()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="dorm-desktop-") as temp:
        with patch(
            "requests.sessions.Session.request", side_effect=AssertionError("network not permitted")
        ):
            probe(temp)
