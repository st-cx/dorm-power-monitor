# ⚡ 宿舍能源分析官

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey)
![License](https://img.shields.io/badge/License-MIT-green)

一个桌面端的**宿舍/租房电费监控与分析工具**：后台定时抓取电费余额，落库后自动完成趋势分析、
剩余天数预测、预算追踪与低电量预警（桌面通知 / Server酱 / **邮件**）。数据全部存在本地。

打开软件即见分析结果——因为数据是后台一直在悄悄抓的。

![主界面](docs/screenshots/screenshot-overview.png)

## ✨ 功能特性

- **后台自动抓取**：Windows 计划任务每 2 小时抓一次，登录后 1 分钟自动开始，全程无窗口、不到 1 秒
- **打开即分析**：界面启动直接读取后台攒下的数据；界面开着时每分钟感知后台写入并自动刷新
- **趋势与预测**：余额走势/每日消耗柱状图、多引擎预测（ARIMA → 线性回归 → 简单平均，自动降级）、月度电费汇总
- **智能口径**：区分"在住日均 / 假期日均 / 空置基线（待机功耗）"，自动剔除充值跳变与假期空置期对速率的干扰
- **多房间**：多宿舍对比、人均分摊，一键批量查询全部房间
- **三级预警**：桌面通知、Server酱（手机）、邮件（SMTP），低电量与"预测告急"都会推送
- **充值账本**：自动检测疑似充值，一键确认入账，累计充值与人均消耗更准确
- **数据安全**：SQLite 主存储 + JSON 可读镜像，每日自动备份（保留 30 份），一键恢复
- **导入导出**：CSV 导入补录、CSV / Excel(带图表) / HTML 周报月报导出
- **界面**：深色/浅色/跟随系统三套主题，系统托盘常驻，全局快捷键

## 🖼️ 界面预览

| 预测详情 | 消耗分析 |
| --- | --- |
| ![预测](docs/screenshots/screenshot-prediction.png) | ![消耗分析](docs/screenshots/screenshot-consumption.png) |

设置页内置各宿舍人数、校历、预警阈值与推送渠道（含**发送测试邮件**按钮）：

![设置](docs/screenshots/screenshot-settings.png)

## 🚀 快速开始

```bash
# 1. 安装依赖（Python 3.10+）
pip install -r requirements.txt

# 2. 生成演示数据（可选，无校园网也能先看效果；数据为虚构）
python make_demo_data.py

# 3. 配置
copy config.example.json config.json    # 然后按下面的「接口配置」填写

# 4. 运行
启动软件.bat        # 或 python main.py
```

### 接口配置

不同学校的电费查询接口不同。获取方式：在浏览器打开学校电费查询页 → F12 开发者工具 →
Network → 查询一次电费 → 找到返回剩余电量的 POST 请求，把 **URL** 填入 `config.json` 的
`api_url`，并按需核对表单字段（`app/api.py`）与返回字段（`resamp` 为余额字段名）。

### 后台自动抓取

双击 `一键开启自动监控.bat`（清理旧任务需以管理员身份运行一次），它会注册计划任务
`CyberPower_AutoQuery`：登录后 1 分钟触发 + 每 2 小时重复，动作是无界面的
`pythonw auto_query.py`。日志在 `auto_query.log`，可用 `--room` / `--retry-delay` 等参数控制。

> 想改抓取频率：任务计划程序 → `CyberPower_AutoQuery` → 触发器 → 重复间隔。

## 📧 邮件预警配置

设置 → 「📧 邮件推送」：填 SMTP 服务器、端口（SSL 465 / STARTTLS 587）、发件邮箱、
**授权码**、收件邮箱，点「发送测试邮件」验证后保存即可。之后低电量与预测告急会自动发信。

以 QQ 邮箱为例：网页版邮箱 → 设置 → 账号 → 开启 SMTP 服务 → 生成**授权码**（不是登录密码）→
填入授权码一栏。同一房间 12 小时内只提醒一次，不会轰炸邮箱。

## ⚙️ 配置说明（config.json）

| 键 | 说明 |
| --- | --- |
| `api_url` | 学校电费查询接口地址（首次必填） |
| `default_room` | 默认监控房间，如 `1-101`（楼栋-房间） |
| `price_per_kwh` / `monthly_budget` | 电价与月度预算（元） |
| `alert_rules` | 低电量阈值、高消耗阈值、超预算比例、预测提醒天数及提示语 |
| `notify_enabled` / `notify_webhook` / `notify_email` | 桌面通知 / Server酱 / 邮件三个推送渠道 |
| `room_members` | 各房间人数（人均分摊用） |
| `school_calendar` | 校历区间（区分在住日与假期口径） |
| `auto_backup_days` | 备份保留天数（每日一份，超过 30 份才轮换删除） |
| `theme_mode` / `minimize_to_tray` | 主题 / 关窗最小化到托盘 |

配置文件缺失或损坏时程序会使用内置默认值，仍可正常运行。

## 📊 口径说明（这个软件怎么算数）

`可用天数 = 当前余额 ÷ 日均消耗`，日均的估计规则（详见 `app/analysis.py`）：

1. **充值感知**：余额上升的时段不计入消耗
2. **优先近期**：近 30 天证据足够时用"近30天在住日均"，否则退回全历史口径
3. **优先短跨度**：观测间隔 ≤7 天的跨度才算数——跨度越长，中间越可能藏着没记录到的充值
4. **假期按天分摊**：横跨假期与在校的时段按天数比例拆分
5. **当天折算**：未走完的今天按已观测时长折算（12 小时用 9 度 → 按 18 度/天计）
6. **空置基线**（待机功耗）只取"宿舍没人"的假期时段，有人住时的低消耗日不会拿来充数

预测页与主页卡片同口径，两个数字不会打架。

## 🧮 数据与备份

- 主存储 `power_data.db`（SQLite），`power_data.json` 为可读镜像；界面与后台进程通过
  内容指纹互相感知，跨进程写入不会互相覆盖
- 每日自动备份到 `backup/`（保留最近 30 份），设置页可查看最近备份时间并手动备份
- 界面「恢复备份」可一键回滚
- `python repair_data.py` 可对历史数据做体检（识别早期日志导入产生的损坏批次，
  默认只检查，`--apply` 先备份再清理）

## 🏗️ 架构

```
main.py / auto_query.py            GUI 入口 / 后台抓取 CLI（共用同一抓取服务）
       ├── app/main.py             界面、图表、对话框、后台数据同步
       ├── app/service.py          抓取服务：查询→判定→落库→提醒→备份（唯一实现）
       ├── app/core.py             业务引擎：分析编排、房间管理、导入导出
       ├── app/analysis.py         速率估计与口径（本项目的灵魂）
       ├── app/predictor.py        多引擎预测
       ├── app/storage.py          SQLite + JSON 镜像 + 备份恢复
       ├── app/api.py              校园接口客户端
       └── app/notify.py           桌面通知 / Server酱 / 邮件
```

## 🧪 开发与测试

```bash
python -m unittest discover -s tests -v   # 单元测试（不联网、不碰真实数据）
python tests/verify.py                    # 端到端回归（语法/导入/存储/导出/GUI 无头渲染）
python make_demo_data.py                  # 生成虚构演示数据用于开发调试
```

## ❓ FAQ

- **日志里大量 `skip_duplicate` 是坏了吗？** 不是。余额没变化就不重复记录，是去重逻辑在工作。
- **不在校园网会怎样？** 查询失败只记入日志并静默重试一次，不会弹窗打扰；回校后自动恢复。
- **凌晨没有数据？** 电脑关机/休眠时段计划任务不运行，属正常；唤醒后会自动补跑。
- **换电脑怎么迁移？** 拷贝 `power_data.db`、`power_data.json` 与 `config.json` 三个文件即可。
- **如何卸载后台任务？** 任务计划程序删除 `CyberPower_AutoQuery`，或直接删除整个目录。

## 🔒 隐私

所有数据（余额历史、配置、授权码）只保存在本机；本仓库不含任何真实房间号、接口地址与数据，
`config.json` 已被 gitignore，示例配置见 `config.example.json`。

## License

[MIT](LICENSE)
