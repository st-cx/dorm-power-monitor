# Dorm Power Monitor

[简体中文](./README.md) | **English**

**How long will your electricity last? How much should you top up? What does each roommate owe?** This Windows app keeps campus meter readings and payment receipts in a local ledger. It estimates days remaining from recent usage, warns you when the balance is low, and splits actual payments to the cent.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)
![License](https://img.shields.io/badge/License-MIT-green)

[Download source ZIP](https://github.com/st-cx/dorm-power-monitor/archive/refs/heads/main.zip) · [Try the offline demo](#offline-demo) · [Connect to your campus service](#connect-to-your-campus-service) · [Schedule checks](#scheduled-checks-and-alerts) · [Split a payment](#split-payments-by-receipt)

> The demo works off campus. Live readings require a compatible university endpoint and may require the campus network. The app checks balances, estimates costs, and tracks payments. It never pays the utility or collects money from roommates.

![Electricity balance and usage history for a fictional room](docs/screenshots/screenshot-overview.png)

## Offline demo

Use Windows and Python 3.10 or later. Open Command Prompt (cmd) at the root of a separate copy of the project and run these commands.

```bat
python -m pip install -r requirements.txt
python make_demo_data.py
python main.py
```

The demo script creates fictional rooms and readings in the current directory. By default, it stops if either `power_data.db` or `power_data.json` exists. **For real readings, use a clean copy of the project** and skip the demo script.

For everyday use, double-click `启动软件.bat` in the project root. The launcher checks for missing dependencies and installs them as needed. Version 13.0 for Windows keeps existing standalone ledgers separate.

## Connect to your campus service

1. Open your university’s electricity balance page in a browser. Press F12, open **Network**, and check your own room once. Find the POST request that returns the remaining electricity and note its URL.
2. Create your personal configuration in the clean project copy. Run the command below in cmd **only on first setup if `config.json` is absent**. Otherwise, edit your existing configuration.

   ```bat
   copy /-Y config.example.json config.json
   ```

3. Set `api_url` to the URL and `default_room` to your building and room, such as `1-101`. Check the electricity rate, room occupancy, and budget.
4. Double-click `启动软件.bat`, select a room in the upper right, and press `Ctrl+Q`. Compare the reading timestamp with the time the query succeeded. If it fails, select the row in **Query history (查询记录)** for details.

The [example configuration](config.example.json) leaves `api_url` blank. The [API client](app/api.py) posts form fields `userTypeID`, `building`, and `room` and reads the remaining kWh from `data.resamp` in the JSON response. If your university uses a different format, adapt the client and [field constants](app/constants.py). The app can start with built-in defaults if the configuration is missing or damaged. Live queries still need a valid endpoint.

## Estimate usage and top-ups

| Top-up calculator | Usage analysis |
| --- | --- |
| ![Estimate a top-up from target days and daily usage](docs/screenshots/screenshot-prediction.png) | ![Daily readings and totals across multiple days](docs/screenshots/screenshot-consumption.png) |

Suppose you have **20 kWh** left, use **6 kWh a day**, and pay **¥0.58 per kWh**. At the latest reading, you have about **3.3 days** left. For seven days, you need another `7 × 6 − 20 = 22` kWh, or **¥12.76**.

Choose 7, 14, or 30 days and adjust expected daily usage. The shortfall bottoms out at zero. The app uses the current rate and rounds the cost up to the nearest cent. It pauses estimates if the reading is over 72 hours old, the timestamp is invalid, or a daily average is unavailable. Estimates never enter the ledger. Optional trend models run in a background thread for comparison.

- **Overview (用电概览)** marks net increases in orange. Separate timestamps for the reading and the successful query help you spot stale data.
- **Usage analysis (用电分析)** shows observations on consecutive days in blue and totals across multiple days in orange. Monthly estimates use the current rate.
- **Period comparison (周期对比)** compares two equal periods ending yesterday by default. It indicates coverage when adjacent readings are missing and omits percentage changes without comparable data or when the previous value is zero.
- **Room comparison (房间对比)** lets you double-click a room to open its overview. Select **Full details (完整明细)** for the source, update time, and occupancy.

<details>
<summary>How does the app calculate average usage?</summary>

`Days remaining = kWh left ÷ average daily kWh`. The overview, room comparison, and manual query alerts use the same [calculation rules](app/analysis.py).

1. Exclude upward jumps due to top-ups and keep usage observed on either side. A top-up and consumption between two readings cannot be separated precisely.
2. Look for comparable readings over the last 7 days, then 30 days, then all available history. A valid span of at least two days is required. The estimate stays pending if no rate is available.
3. For occupied days, use intervals of seven days or less to reduce distortion from missed top-ups.
4. Split intervals that cross holidays in proportion to the number of days. The academic calendar only approximates occupancy. Staying over a holiday or leaving early affects the estimate.
5. Scale partial days by the observed time. For example, 9 kWh in 12 hours works out to 18 kWh per day.

</details>

## Split payments by receipt

**A jump in the balance tells you only the net increase.** You may have used electricity between readings. Base the split on the amount you actually paid.

1. Open **Split payments (充值分摊) → Record and verify (登记与核对)**. Select **Verify (核对)** to copy the timestamp of a jump. Enter the payment in yuan and the credited kWh separately from the receipt.
2. For older records marked **Payment missing (付款未记录)**, choose **Edit amount (改金额)**. The app excludes unknown amounts from totals and splits. It never infers past payments from today’s rate.
3. Choose a billing period, check the **current number of occupants**, and select **Copy breakdown (复制分摊明细)**. Check historical occupancy yourself if it changed. The app copies the breakdown to the local clipboard and does not track transfers from roommates.

For a ¥100 payment split three ways, the app divides 10,000 cents and distributes the remainder. **One person pays ¥33.34 and two pay ¥33.33 each**, adding up to exactly ¥100.

![Splitting a payment using fictional receipt data](docs/screenshots/screenshot-payments.png)

## Scheduled checks and alerts

**Background queries.** Double-click `一键开启自动监控.bat` to register the Windows scheduled task `CyberPower_AutoQuery`. Removing older tasks may require running it once as administrator. It runs one minute after sign-in and separately every two hours, using `pythonw auto_query.py` without a console window. The desktop app checks for background changes every minute while open.

- Change the repeat interval in **Task Scheduler → CyberPower_AutoQuery → Triggers**. The in-app interval is independent. Delete the scheduled task to stop scheduled queries and keep the ledger.
- See `auto_query.log` for background logs. Command-line options include `--room` and `--retry-delay`.
- **Email alerts.** In **Preferences (偏好设置) → Notifications (通知) → Email alerts (邮件提醒)**, enter the SMTP server, port (SSL 465 or STARTTLS 587), sender, authorization code, and recipients. Select **Send test email (发送测试邮件)**, verify delivery, and save. Alerts cover low balances and forecasts of imminent depletion. Background low-balance alerts have a 12-hour cooldown per room.
- For QQ Mail, enable SMTP under **Preferences → Account** in webmail and generate an authorization code. Keep your mailbox login password out of the configuration.

## Data, backups, and migration

**When sharing code, exclude `config.json`, the entire `backup/` directory, databases, JSON mirrors, logs, and query history.** Backups may include university endpoints, email authorization codes, and recipient addresses. Balance history, configuration, diagnostics, and backups stay on your computer. Queries contact the configured campus endpoint. Enabled notifications contact their respective services.

The primary store is `power_data.db` (SQLite). The readable mirror is `power_data.json`. The desktop app and background process detect changes through content fingerprints to avoid overwriting each other’s updates.

- **Data tools (数据工具)** exports CSV, Excel, and offline weekly and monthly reports. Verify the selected room before importing.
- Daily backups go to `backup/`. The app retains at least the latest 30 snapshots. Preferences shows the last backup time and lets you back up manually.
- Choose a snapshot under **Data tools → View and restore (查看与恢复)**. The app validates it and saves the current data first. **Restoring affects every room and the settings in the snapshot.** Legacy JSON snapshots are supported.
- To migrate, make a manual backup, verify it, and store the full snapshot set securely. Start the app on the new PC, place those files in its backup directory, then select **View and restore**.
- Run `python repair_data.py` to detect damaged batches from older log imports. It inspects by default. Adding `--apply` makes a backup before cleanup.

## FAQ

**Why did a query fail or leave a gap overnight?** Filter the latest 500 queries by current room, all rooms, or failures. Existing readings survive network errors. The background task retries after a delay if the whole batch fails because of connectivity. Scheduled tasks cannot run while the computer is off or asleep. Missed runs resume when it becomes available.

**Why does the log show so many `skip_duplicate` entries?** When the balance stays the same, the app skips the duplicate reading.

**Does All (全部) show the complete history?** The line chart shows every balance reading. The bars show every day with calculable usage. The 7-, 30-, and 90-day filters use calendar ranges and show an empty view when no data is available.

<details>
<summary>Keyboard shortcuts, themes, and settings</summary>

Toggle the light or dark theme in the lower left. Choose **Preferences → General (基础)** to follow the system theme.

| Shortcut | Action |
| --- | --- |
| `Alt+1` through `Alt+8` | Switch sidebar pages |
| `Ctrl+Q` / `Ctrl+Shift+Q` | Query the current room / all rooms |
| `Ctrl+B` / `Ctrl+O` | Switch the overview chart / open room details |
| `Ctrl+E` / `Ctrl+S` | Export Excel / CSV |
| `Ctrl+,` / `F5` | Open settings / refresh local data |

| `config.json` key | Purpose |
| --- | --- |
| `api_url` / `default_room` | Campus API endpoint / default building and room |
| `price_per_kwh` / `monthly_budget` | Rate in yuan per kWh / monthly budget in yuan |
| `alert_rules` | Low balance, high usage, budget percentage, forecast lead time, and alert messages |
| `notify_enabled` / `notify_webhook` / `notify_email` | Desktop notifications / ServerChan / email |
| `room_members` / `school_calendar` | Occupants per room / holidays and occupied days |
| `auto_backup_days` | Retention in days, with the most recent 30 snapshots protected from rotation |
| `theme_mode` / `minimize_to_tray` | Theme / minimize to the system tray on close |

</details>

## Development and tests

`main.py` and `auto_query.py` share `app/service.py` for queries, validation, storage, notifications, and backups.

| Modules under `app/` | Responsibility |
| --- | --- |
| `main.py`, `ui/` | Main window, queue, background sync, eight pages, charts, and dialogs |
| `api.py`, `notify.py` | Campus client, desktop notifications, ServerChan, and email |
| `core.py`, `imports.py` | Rooms, analysis, imports, exports, and CSV row validation |
| `analysis.py`, `period_insights.py`, `reports.py` | End-of-day observations, rates, monthly totals, Excel, period comparisons, and weekly and monthly HTML reports |
| `decisions.py`, `predictor.py` | Reading freshness, top-up estimates, exact splits in cents, and forecasting models |
| `storage.py`, `snapshots.py` | SQLite, JSON mirrors, consistency checks, backups, and restores |

```powershell
python -m unittest discover -s tests -v  # Offline unit tests with isolated data
python tests/verify.py                   # Syntax, imports, storage, exports, and headless UI
python tests/backtest_rates.py           # Read-only comparison of windows and models on local history
python tests/desktop_probe.py            # Isolated rooms, mock network, both themes, and snapshot restore
```

## License

[MIT](LICENSE)
