# -*- coding: utf-8 -*-
"""宿舍能源分析官 — 回归验证脚本（ad-hoc 验证工具，非 pytest 套件）

用法: python tests/verify.py
覆盖: 语法 / import链 / 旧功能数值回归 / 存储+充值账本 / 导出+报表+CSV导入 /
      校历+疑似充值 / 主题+通知 / 托盘组件 / GUI无头渲染+主题重建
所有写入操作走临时目录，不触碰真实数据；全部检查通过返回退出码 0。
"""
import atexit
import ast
import glob
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.path.join(PROJECT, "refactor_backup_20260812")
PY = sys.executable
RESULTS = []


# UI operations persist chart preferences. Use an isolated profile for every child.
profile = tempfile.TemporaryDirectory(prefix="power-verification-")
atexit.register(profile.cleanup)
source_db = os.path.join(PROJECT, "power_data.db")
if os.path.exists(source_db):
    from pathlib import Path
    source = sqlite3.connect(Path(source_db).as_uri() + "?mode=ro", uri=True)
    target = sqlite3.connect(os.path.join(profile.name, "power_data.db"))
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()
else:
    subprocess.run([PY, os.path.join(PROJECT, "make_demo_data.py")], check=True,
                   env=dict(os.environ, DORM_POWER_DATA_DIR=profile.name))
with open(os.path.join(profile.name, "config.json"), "w", encoding="utf-8") as stream:
    json.dump({"chart_type": "line", "notify_enabled": False, "minimize_to_tray": False,
               "auto_query_interval_hours": 0}, stream)


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if detail else ""))


def run(code, cwd=PROJECT):
    env = dict(os.environ, DORM_POWER_DATA_DIR=profile.name if cwd == PROJECT else cwd)
    return subprocess.run([PY, "-c", code], capture_output=True, text=True, cwd=cwd, env=env)


# ── 1. 语法 ──
fail = []
py_files = sorted(glob.glob(os.path.join(PROJECT, "app", "*.py"))) + [
    os.path.join(PROJECT, "main.py"), os.path.join(PROJECT, "auto_query.py")]
for f in py_files:
    try:
        ast.parse(open(f, encoding="utf-8").read())
    except SyntaxError as e:
        fail.append(f"{f}: {e}")
check(f"1. syntax ({len(py_files)} files)", not fail, "; ".join(fail))

# ── 2. import 链 ──
r = run("import sys; sys.path.insert(0, r'%s')\n"
        "from app.main import CyberApp, main, ChartHover\n"
        "from app.core import PowerCore\n"
        "from app.service import (fetch_room, fetch_rooms, run_fetch_once,\n"
        "    classify_query_status, resolve_rooms, NotifyThrottle, FetchResult)\n"
        "from app.tray import TrayManager, AutoQueryScheduler\n"
        "from app.theme import get_theme\n"
        "from app.storage import DataManager\n"
        "from app.analysis import (parse_holiday_intervals, is_holiday_date,\n"
        "    daily_avg_by_occupancy, suspected_recharges)\n"
        "from app.notify import send_webhook, send_notification, _ps_escape\n"
        "print('IMPORT-OK')" % PROJECT)
check("2. import chain", "IMPORT-OK" in r.stdout, (r.stderr or r.stdout)[:300])

# ── 3. 旧功能回归（排除校历口径变化项 daily_avg/days_left；无旧版快照时跳过） ──
dumper = (
    "import json, sys\n"
    "sys.path.insert(0, r'{base}')\n"
    "{imp}\n"
    "core = PowerCore()\n"
    "core.current_room = core.list_rooms()[0]\n"
    "r = core.analyze(use_cache=False)\n"
    "print(json.dumps(dict(\n"
    " current=r.current, standby=r.standby, total_recharge=r.total_recharge,\n"
    " monthly_cost=r.monthly_cost, budget_pct=round(r.budget_pct,4),\n"
    " current_cost=r.current_cost,\n"
    " ms=[(m['month'],m['consumed_kwh'],m['cost']) for m in r.monthly_summary],\n"
    " wow=r.week_over_week, peak=r.peak_offpeak, n_hist=len(r.history_vals),\n"
    " n_daily=len(r.daily_breakdown), anomalies=r.anomalies, alerts=r.alerts),\n"
    " ensure_ascii=False, default=str))")
if os.path.isdir(BACKUP):
    old = json.loads(run(dumper.format(base=BACKUP, imp="from main import PowerCore")).stdout.strip())
    new = json.loads(run(dumper.format(base=PROJECT, imp="from app.core import PowerCore")).stdout.strip())
    diff = {k: (old[k], new[k]) for k in old if old[k] != new[k]}
    check("3. legacy regression (excl. holiday-aware fields)", not diff,
          json.dumps(diff, ensure_ascii=False)[:300])
else:
    print("[SKIP] 3. legacy regression -- 旧版快照目录已清理，跳过对比")
    RESULTS.append(("3. legacy regression", True, "skipped"))

# ── 4. 存储 + 充值账本（临时目录） ──
tmp = tempfile.mkdtemp(prefix="hermes-verify-v12-")
code4 = (
    "import sys, json\n"
    "sys.path.insert(0, r'%s')\n"
    "from app.storage import DataManager\n"
    "dm = DataManager('power_data.json')\n"
    "dm.add_room('1-101')\n"
    "dm.add_record('1-101', 500.0, time_str='2026-08-01 10:00:00', query_status='initial_record')\n"
    "dm.add_record('1-101', 495.0, time_str='2026-08-02 10:00:00')\n"
    "ok_a, msg_a = dm.add_recharge('1-101', 100.0, '2026-08-01 12:00:00', '测试充值')\n"
    "ok_dup, _ = dm.add_recharge('1-101', 100.0, '2026-08-01 12:00:00', '重复')\n"
    "recharges = dm.list_recharges('1-101')\n"
    "dm2 = DataManager('power_data.json')\n"
    "dm2.load()\n"
    "reloaded = dm2.list_recharges('1-101')\n"
    "payload = json.load(open('power_data.json', encoding='utf-8'))\n"
    "b = dm2.create_backup()\n"
    "ok_r, _ = dm2.restore_latest_backup()\n"
    "restored = dm2.list_recharges('1-101')\n"
    "ok_d, _ = dm2.delete_recharge('1-101', '2026-08-01 12:00:00')\n"
    "left = dm2.list_recharges('1-101')\n"
    "print(json.dumps(dict(\n"
    " add=ok_a and not ok_dup, count=len(recharges),\n"
    " reloaded=len(reloaded) == 1, json_has_recharges='recharges' in payload,\n"
    " no_recharge_room='recharges' not in dm2.list_rooms(),\n"
    " backup=bool(b), restore=ok_r and len(restored) == 1,\n"
    " delete=ok_d and len(left) == 0)))" % PROJECT)
r = run(code4, cwd=tmp)
try:
    v = json.loads(r.stdout.strip().splitlines()[-1])
    check("4. storage + recharge ledger", all(v.values()), str(v))
except Exception as e:
    check("4. storage + recharge ledger", False, f"{e} | {r.stdout[-200:]} {r.stderr[-300:]}")
shutil.rmtree(tmp, ignore_errors=True)

# ── 5. 导出/报表/CSV导入 ──
code5 = (
    "import sys, os, json, tempfile, shutil, datetime\n"
    "sys.path.insert(0, r'%s')\n"
    "import app.core as core_mod\n"
    "from app.storage import DataManager\n"
    "from app.utils import FileUtils\n"
    "expdir = tempfile.mkdtemp(prefix='hermes-verify-v12-exp-')\n"
    "FileUtils.get_export_directory = staticmethod(lambda sub='': expdir)\n"
    "core = core_mod.PowerCore()\n"
    "core.current_room = core.list_rooms()[0]\n"
    "ok_csv, p_csv = core.export_csv()\n"
    "ok_xls, p_xls = core.export_excel()\n"
    "dm = DataManager(os.path.join(expdir, 'synth.json'))\n"
    "core_mod.data_manager = dm\n"
    "core2 = core_mod.PowerCore()\n"
    "dm.add_room('1-101')\n"
    "now = datetime.datetime.now()\n"
    "for i in range(8):\n"
    "    dm.add_record('1-101', 500 - 4 * i,\n"
    "                  time_str=(now - datetime.timedelta(days=7 - i)).strftime('%%Y-%%m-%%d %%H:00:00'),\n"
    "                  query_status='balance_changed')\n"
    "core2.current_room = '1-101'\n"
    "wk, p_w = core2.generate_report('weekly')\n"
    "mo, p_m = core2.generate_report('monthly')\n"
    "csv_path = os.path.join(expdir, 'import.csv')\n"
    "with open(csv_path, 'w', encoding='utf-8-sig') as f:\n"
    "    f.write('time,balance\\n')\n"
    "    f.write((now - datetime.timedelta(days=6)).strftime('%%Y-%%m-%%d 09:00:00') + ',495.0\\n')\n"
    "ok_imp, msg_imp = core2.import_csv(csv_path)\n"
    "print(json.dumps(dict(\n"
    " csv=ok_csv and os.path.getsize(p_csv) > 100,\n"
    " xlsx=ok_xls and os.path.getsize(p_xls) > 1000,\n"
    " report=wk and mo and os.path.getsize(p_w) > 500,\n"
    " csv_import=ok_imp and len(dm.get_room_data('1-101')) >= 9)))" % PROJECT)
r = run(code5, cwd=PROJECT)
try:
    v = json.loads(r.stdout.strip().splitlines()[-1])
    check("5. exports/report/csv-import", all(v.values()), str(v))
except Exception as e:
    check("5. exports/report/csv-import", False, f"{e} | {r.stdout[-200:]} {r.stderr[-300:]}")

# ── 6. 校历 + 疑似充值 + 主题 + notify ──
code6 = (
    "import sys, json, datetime\n"
    "sys.path.insert(0, r'%s')\n"
    "from app.analysis import (parse_holiday_intervals, is_holiday_date,\n"
    "    daily_avg_by_occupancy, suspected_recharges, rate_estimate,\n"
    "    calendar_day_gap)\n"
    "from app.core import PowerCore\n"
    "from app.theme import get_theme\n"
    "from app.notify import _ps_escape, send_webhook\n"
    "core = PowerCore()\n"
    "iv = parse_holiday_intervals(core.config.get('school_calendar', []))\n"
    "ok_cal = len(iv) >= 2 and is_holiday_date(datetime.date(2026, 8, 13), iv)\n"
    # 疑似充值检测：用合成数据验证行为，不依赖用户数据快照
    "demo = [{'time': '2026-09-01 12:00:00', 'balance': 50.0},\n"
    "        {'time': '2026-09-02 12:00:00', 'balance': 20.0},\n"
    "        {'time': '2026-09-02 13:00:00', 'balance': 220.0}]\n"
    "ok_sus = [round(x['amount_kwh'], 1) for x in suspected_recharges(demo)] == [200.0]\n"
    # 速率口径：整点错位的连续日记录必须被计入（回归 span gap bug）
    "dense = [{'time': '2026-09-11 22:00:03', 'balance': 100.0},\n"
    "         {'time': '2026-09-12 22:00:01', 'balance': 90.0},\n"
    "         {'time': '2026-09-13 21:59:58', 'balance': 85.0}]\n"
    "est = rate_estimate(dense, [])\n"
    "ok_gap = (calendar_day_gap(datetime.datetime(2026,9,11,22,0,3),\n"
    "                          datetime.datetime(2026,9,12,22,0,1)) == 1\n"
    "          and est['occupied_days'] == 2 and abs(est['occupied_avg'] - 7.5) < 0.01)\n"
    "records = core.data.get(core.current_room, [])\n"
    "occ, hol = daily_avg_by_occupancy(records, iv)\n"
    "th_dark = get_theme('dark'); th_light = get_theme('light'); th_sys = get_theme('system')\n"
    "ok_theme = (th_dark['bg'] != th_light['bg'] and th_dark['mode'] == 'dark'\n"
    "            and th_sys['mode'] in ('dark', 'light'))\n"
    "ok_esc = _ps_escape(\"it's a test\") == \"it''s a test\"\n"
    "ok_wh_disabled = send_webhook({'enabled': False}, 't', 'm') is False\n"
    "print(json.dumps(dict(cal=ok_cal, sus=ok_sus, span_gap=ok_gap,\n"
    " occ_avg=occ, hol_avg=hol, theme=ok_theme, esc=ok_esc, wh=ok_wh_disabled)))" % PROJECT)
r = run(code6, cwd=PROJECT)
try:
    v = json.loads(r.stdout.strip().splitlines()[-1])
    check("6. calendar/suspected/rate/theme/notify",
          all([v["cal"], v["sus"], v["span_gap"], v["occ_avg"] is not None,
               v["theme"], v["esc"], v["wh"]]), str(v))
except Exception as e:
    check("6. calendar/suspected/rate/theme/notify", False,
          f"{e} | {r.stdout[-200:]} {r.stderr[-300:]}")

# ── 7. 托盘组件 ──
code7 = (
    "import sys, json\n"
    "sys.path.insert(0, r'%s')\n"
    "from app.tray import TrayManager, AutoQueryScheduler, _make_icon_image, HAS_PYSTRAY\n"
    "img = _make_icon_image()\n"
    "sched = AutoQueryScheduler(None, 0)\n"
    "sched.start(); sched.stop()\n"
    "sched2 = AutoQueryScheduler(None, 4)\n"
    "sched2.start(); sched2.stop()\n"
    "print(json.dumps(dict(pystray=HAS_PYSTRAY, img_ok=img.size == (64, 64))))" % PROJECT)
r = run(code7, cwd=PROJECT)
try:
    v = json.loads(r.stdout.strip().splitlines()[-1])
    check("7. tray components", v["pystray"] and v["img_ok"], str(v))
except Exception as e:
    check("7. tray components", False, f"{e} | {r.stdout[-200:]} {r.stderr[-300:]}")

# ── 8. GUI 无头渲染 + 主题重建（期望值取自当前数据，不再硬编码） ──
code8 = (
    "import sys\n"
    "sys.path.insert(0, r'%s')\n"
    "from app.core import PowerCore\n"
    "ref = PowerCore()\n"
    "res = ref.analyze(use_cache=False)\n"
    "exp_bal = f'{res.current:.2f}'\n"
    "exp_cost = f'{res.current_cost:.2f}'\n"
    "exp_holiday = res.is_holiday_now\n"
    "from app.main import CyberApp\n"
    "app = CyberApp()\n"
    "app.withdraw()\n"
    "app.update_idletasks()\n"
    "ok = (app.card_balance.lbl_value.cget('text') == exp_bal\n"
    "      and app.card_cost.lbl_value.cget('text') == exp_cost\n"
    "      and app.core.current_room == app.room_select.get()\n"
    "      and (app.card_rate.lbl_value.cget('text') == (f'{res.daily_avg:.2f}' if res.daily_avg else '—'))\n"
    "      and '人均' in app.budget_label.cget('text')\n"
    "      )\n"
    "app.on_range_changed('30天')\n"
    "ok = ok and app._chart_range_days == 30\n"
    "app.on_range_changed('全部')\n"
    "app.toggle_chart_type()\n"
    "ok = ok and app._chart_type == 'bar'\n"
    "app.toggle_chart_type()\n"
    "app.core.config['theme_mode'] = 'light'\n"
    "app.rebuild()\n"
    "app.update_idletasks()\n"
    "ok = ok and app.t['mode'] == 'light'\n"
    "ok = ok and app.card_balance.lbl_value.cget('text') == exp_bal\n"
    "app.tabview.set('🏠 对比'); app._on_tab_changed()\n"
    "ok = ok and len(app.compare_frame.winfo_children()) >= 2\n"
    "app.quit_app()\n"
    "print('GUI-OK' if ok else 'GUI-FAIL')" % PROJECT)
r = run(code8, cwd=PROJECT)
check("8. GUI headless + theme rebuild", "GUI-OK" in r.stdout,
      (r.stderr or r.stdout)[-300:])

# ── 9. 新功能接线：后台同步 / 查询全部房间 / 托盘状态 / 备份可见 / 静默模式 ──
code9 = (
    "import sys, json\n"
    "sys.path.insert(0, r'%s')\n"
    "import customtkinter as ctk\n"
    "from app.main import CyberApp, _run_silent\n"
    "from app.core import PowerCore\n"
    "app = CyberApp()\n"
    "app.withdraw()\n"
    "app.update_idletasks()\n"
    "\n"
    "def find_buttons(widget, acc):\n"
    "    for child in widget.winfo_children():\n"
    "        if isinstance(child, ctk.CTkButton):\n"
    "            try:\n"
    "                acc.append(child.cget('text'))\n"
    "            except Exception:\n"
    "                pass\n"
    "        find_buttons(child, acc)\n"
    "    return acc\n"
    "\n"
    "texts = find_buttons(app, [])\n"
    "ok_all_btn = any('全部房间' in t for t in texts)\n"
    "ok_sync = hasattr(app, '_poll_background_updates') and app.core.refresh_from_disk() is False\n"
    "app._update_tray_status(None)          # 无托盘图标时不应抛异常\n"
    "app._update_tray_status(app.core.analyze())\n"
    "ok_backup_text = 'count' in app.core.backup_status()\n"
    "ok_silent_headless = callable(_run_silent)\n"
    "app._poll_background_updates()         # 手动跑一轮同步检查\n"
    "app._stop_sync_poll()\n"
    "ok_db = hasattr(app.core, 'backup_now') and hasattr(app.core, 'backup_status')\n"
    "\n"
    "# 四个对话框无头构建（含设置面板里新增的备份区块）\n"
    "ok_dialogs = True\n"
    "for opener in (app.open_config, app.open_overview,\n"
    "               app.open_recharge_dialog, app.open_report_dialog):\n"
    "    try:\n"
    "        opener()\n"
    "        app.update_idletasks()\n"
    "        tops = [w for w in app.winfo_children() if w.winfo_class() == 'Toplevel']\n"
    "        ok_dialogs = ok_dialogs and len(tops) == 1\n"
    "        for w in tops:\n"
    "            w.destroy()\n"
    "    except Exception as e:\n"
    "        print('DIALOG-ERR', opener.__name__, e)\n"
    "        ok_dialogs = False\n"
    "app.quit_app()\n"
    "print('NEW-OK' if (ok_all_btn and ok_sync and ok_backup_text\n"
    "                   and ok_silent_headless and ok_db and ok_dialogs)\n"
    "      else 'NEW-FAIL')" % PROJECT)
r = run(code9, cwd=PROJECT)
check("9. new features wiring", "NEW-OK" in r.stdout, (r.stderr or r.stdout)[-300:])

# ── 10. 单元测试套件（tests/test_*.py） ──
r = subprocess.run([PY, "-m", "unittest", "discover", "-s", "tests",
                    "-p", "test_*.py"], capture_output=True, text=True, cwd=PROJECT)
tail = (r.stderr or "") + (r.stdout or "")
check("10. unit test suite", r.returncode == 0, tail.strip().splitlines()[-1] if tail.strip() else "")

fails = [n for n, ok, _ in RESULTS if not ok]
print("\n" + "=" * 50)
print(f"TOTAL {len(RESULTS)} checks, {len(fails)} FAILED")
sys.exit(1 if fails else 0)
