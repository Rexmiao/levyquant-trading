# Lévy Quant Trading System

[English](README.md) · **简体中文**

**[在浏览器里试试下单台演示](https://trading.levyquant.ai/)**：运行的是系统自己的订单校验和止损判定代码，价格为合成数据，不连接券商。

**[快速上手](docs/QUICKSTART.zh-CN.md)**：日常怎么用，一页讲完，双击一个文件即可。

一个运行在你自己电脑上的美股交易后台，连接 moomoo 的**模拟**账户。它采集五分钟 K 线、生成信号、执行风控限额、下单，并把每一张订单与券商逐一对账。

这个项目是为了让人能照着做：代码、规格和验证记录全部公开，你可以用自己的模拟账户搭出同样的系统。你的账户、账本、行情和凭据始终留在你自己的电脑上。

> **状态：早期，仅限模拟盘。** 实盘（真钱）交易没有实现。到目前为止，在真实模拟账户上验收过的下单行为只有一项：在休市日下一张限价单、读回、撤销。成交、卖出、止损和完整的一个交易日都只做过离线测试。见[已验证的范围](#已验证的范围)。

本项目与 moomoo、富途、VeighNa 项目没有关联，也未获其认可；这些名称归各自所有者所有。这是用于学习和研究的软件，按现状提供。本项目的任何内容都不构成投资建议。

## 它能做什么

- **三种运行方式**，底下是同一个策略引擎：
  - `ALERT_ONLY`（只提醒）：只记录"本来会怎么做"，什么都不发。
  - `CONFIRM_BEFORE_SEND`（半自动）：显示确切的订单内容，等你确认。策略订单须在该五分钟 K 线结束后 120 秒内确认，用 `confirm` 加上 `status` 显示的提案编号。票据当天任何时候都可以用 `ticket-confirm` 确认，确认后盯盘循环有 120 秒把它发出。
  - `AUTO_EXECUTE`（全自动）：自行发出。
- **订单票据**，用于你自己决定的订单：限价、止损、止损限价、跟踪止损、跟踪止损限价。
- **限额由你给出，没有默认值**：每单股数、每张买单的美元上限、同时在途的订单数，都来自你写的一个文件。策略订单另受两项内置限制：单个持仓不超过账户净值的 20%，下单后现金不低于净值的 20%。
- **先记账后下单**：盯盘循环发出的每张订单都先写入本机账本，再调用券商。（`paper-accept` 的那一张测试订单例外，它不写入账本。）不会重复发送。结果未知的订单会阻止后续发送，直到对账查明。
- **只管自己的仓位**：它最多卖出自己买入的股数，不是它创建的订单一律不碰。同一只股票无法区分是谁买的，所以程序在交易的股票，请不要再手工买卖。
- **收盘前**：盯盘循环带着模拟盘后端运行时，会在收盘前最后 5 分钟撤掉自己未成交的订单，并写一份当日报告。那段时间盯盘循环没在运行的话，什么都不会撤，也不会有报告：请自己到客户端里查看，因为程序不能指望订单在券商那里自动过期。

### 需要知道的限制

- 模拟账户原生只支持限价单和市价单。止损和跟踪止损是**合成订单**：由本程序盯着报价，条件满足时再发一张限价单。它们不挂在券商那里，所以程序或行情没在运行时不提供任何保护。出现这种情况时，程序会在票据上写明。
- 它不快。信号来自已走完的五分钟 K 线，止损约每 5 秒检查一次，下一张单需要几秒。适合分钟级及更慢的策略。
- 目前系统同一时间只能有一张订单在途。
- 限价票据可以带一个当天的时间（纽约时间，常规时段内），在那之前不发出：你现在确认，它先等着，到点由盯盘循环发出，照常过所有检查。到点时盯盘循环没有运行的话，不会事后补发。
- 卖出止损可以同时带一个目标价，也可以等一张买入票据成交后才开始：一张票据盯两个价位，哪个先到算哪个，只卖一次。买入和它的退出一起记录时，先确认退出：退出没有确认或撤回之前，买入不能确认，所以不会出现买入已成交、退出还在等确认的情况。任一价位到了以后，这张票据就完成了它唯一的一次卖出，不再盯任何价位；这次卖出如果没有成交，这些股票就没有止损。和这里所有的止损一样，它由本程序盯着，不挂在券商那里，当天收盘后失效。
- 尚未提供：市价票据、盘前盘后票据、挂在券商的括号单与 OCO、收盘前平仓、期权、卖空。
- 内置一个策略：五分钟当日动量规则。

## 整体结构

```
你的电脑                                          moomoo
┌───────────────────────────────────────────┐   ┌─────────────────┐
│ 盯盘循环（watch）                          │   │                 │
│  K 线 → 信号 → 风控检查 → 下单             │──▶│    模拟账户      │
│  票据、止损、对账、每日报告                 │◀──│                 │
│                                           │   └─────────────────┘
│ 账本（SQLite）、行情快照、报告              │      经由 moomoo 官方
│ 放在任何云同步文件夹之外                    │      命令行工具
└───────────────────────────────────────────┘
```

订单经过 [VeighNa](https://www.vnpy.com/) 的订单管理和 moomoo 官方命令行工具。本程序只用一组固定的、列入白名单的命令调用该工具，其他命令一律拒绝启动。

## 安装

要求：Windows、Python 3.12、一个开通了美股模拟交易的 moomoo 账户，并已安装 moomoo 官方命令行工具。示例为 PowerShell。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -c requirements.lock -e '.[veighna,test]'

# 账本、行情和报告放在这里。请使用本机上没有被 Dropbox、OneDrive
# 之类同步的文件夹：被同步的 SQLite 文件会损坏。
$env:TRADING_RUNTIME_DIR = Join-Path $env:LOCALAPPDATA 'TradingSystem\runtime'

& $py -m pytest          # 离线测试；不联网，不连券商
& $py -m trading_system doctor
```

### 登录时不授予任何实盘权限

由你本人用官方工具登录：`& "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe" auth login`（工具在 PATH 里时可直接写 `moomoo auth login`）。在授权页上：

- **取消两项交易权限的勾选**，并且
- **不选择任何账户**。

只保留行情权限。之后用 `auth status` 核对：没有交易权限，没有绑定账户。这样的登录仍然可以读取模拟账户、下模拟单和撤单。这是 2026 年 11 月用官方工具 v0.6.0 实测到的行为，是观察结果，不是 moomoo 的承诺，以后可能变化。

本程序在读取任何数据之前、以及每次下单和撤单之前，都会运行该工具自带的状态命令；登录信息里一旦带有交易权限或绑定了账户就停止。这是工具在本机的报告，不是向服务器核实。本程序从不替你登录，也从不读取令牌。

### 核对连接（只读）

```powershell
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"

# 模拟账户的摘要：不含账户号，不含金额，不下任何单
& $py -m trading_system --paper-cli $cli paper-discover

# 某一时刻的真实五分钟 K 线；不写账本、不读账户、不下单
# （读到的 K 线会保存在运行目录的 snapshots\ 下）
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR --paper-cli $cli --symbols NVDA --benchmark SPY market-check
```

### 查看真实的期权数据（只读）

```powershell
# 一个标的的期权链，以及最接近现价的那张看涨期权的买卖报价。
# 只读行情：不写账本、不读账户、不下单、不写文件。
& $py -m trading_system --paper-cli $cli option-check --underlying SPY
```

回复里会说明这份报价能不能用于下单（必须在盘中、不超过 5 秒、买卖两边都有），不能的话原因是什么。本系统目前还不能交易期权，见[期权设计方案](docs/OPTIONS_DESIGN.zh-CN.md)。

### 波动率历史：期权定价里的波动率与之后实际发生的（只读）

```powershell
# 一个标的每日的隐含波动率与历史波动率，每页约一年。
# 只读行情：不读账户、不下单。保存到 <运行目录>\volatility\SPY.csv
& $py -m trading_system --paper-cli $cli --runtime-dir $env:TRADING_RUNTIME_DIR vol-history --underlying SPY --years 3

# 离线：你自己的预测，是否比市场价格更接近之后实际实现的波动率？
# 文件两列：date,forecast（百分数、年化，预测之后 21 个交易日）。
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR vol-compare --underlying SPY --forecast my_forecast.csv
```

第一条命令给出隐含波动率高于之后 21 个交易日实际波动率的频率和幅度。第二条在相同日期上把一份预测与隐含波动率作比较。两者都是用相互重叠的窗口对过去的描述，不含成本，都不是交易规则。预测只有在每个数值都只用了当天及之前的数据时才算数。

### 美股休市时仍在交易的市场读数（只读）

读取六家公开服务，不需要账号和密钥：Hyperliquid、OKX 和 Kraken Futures 上的股票与指数永续合约、币安只读行情地址上的股票代币、Polymarket 和 Kalshi 上的事件市场。不安装任何东西，也无法在那里下单。同一只股票在每家平台的代码都不一样，[各代码分别是什么](docs/EXTERNAL_MARKETS.zh-CN.md)单独成文，根据各平台的合约列表整理。

```powershell
# 读一个数：纳指 100 永续、一个股票代币
& $py -m trading_system ext-quote --source hyperliquid --id xyz:XYZ100
& $py -m trading_system ext-quote --source binance --id NVDABUSDT

# 查找品种：一个词；Kalshi 用系列代号或其中一个事件
& $py -m trading_system ext-find --source polymarket --query fed
& $py -m trading_system ext-find --source kalshi --query KXFED-26DEC

# 保存 K 线；每五分钟记录一次关注列表，直到手动停止
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR ext-history --source hyperliquid --id xyz:NVDA --interval 1h
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR ext-snapshot --every 300
```

记录哪些品种写在运行目录下的 `external\watchlist.json` 里，由你自己编辑。美股休市期间，每次快照还会为每一组平台算出一个合成读数（各平台较上个美股收盘涨跌幅的中位数，剔除最后成交超过五分钟或与其他平台不一致的那一家），超过你在 `external\alerts.json` 里设的阈值时发出提醒。起始阈值（纳指 100 组 1.2%，标普 500 组 1.0%，英伟达 2.3%）和提醒生效的时段（只在周末和假期）来自研究项目对 29 个周末的研究，你可以自己改。提醒会写入 `external\alerts\`，如果设置了通知，还会让手机响铃。这些文件都不需要手工编辑。本机面板有一个横跨整页的"其他市场"区域：分组表里每个阈值都是可以直接改的输入框，有新增分组的表单，还有一张各平台的表，每行可以停止读取，下面可以再加一个代码。命令行也能做同样的事：`ext-alerts --set NVDA=1.5 --when whenever_closed`、`ext-alerts --add-group TSLA --kind stock --threshold 3 --members xyz:TSLA TSLA-USDT-SWAP PF_TSLAXUSD TSLABUSDT`、`ext-alerts --remove-group TSLA`、`ext-watch --add xyz:AAPL`、`ext-watch --remove xyz:AAPL`。不带参数时，`ext-alerts` 和 `ext-watch` 只显示当前设置。它是提醒，不是信号。这些是其他市场的读数，不是股票本身的价格：周末时永续合约或代币的价格可能偏离它所指的股票。它们目前不进入任何信号或订单。

### 手机通知（可选）

盯盘循环可以通过你自己的 Telegram 机器人告诉你：有事需要你处理时（订单结果不明、当日亏损到线、止损没有在保护、循环停止）响铃提醒，有事发生时（订单发出、成交、当日结果）静音送达。你还可以在手机上用几句固定的话查看当前读数、修改提醒设置（见下）；下单和交易方面的任何事都不能从手机上做。

1. 在 Telegram 里找到 `@BotFather`，发送 `/newbot` 并按提示操作。它会给你一串机器人密钥，请自己保管。
2. 建立文件 `%LOCALAPPDATA%\TradingSystem\notify.json`，内容为 `{"telegram": {"bot_token": "<密钥>", "chat_id": "0"}}`。
3. 在 Telegram 里给你的新机器人随便发一条消息，然后运行 `notify-chats`，把显示的 `chat_id` 填进文件。
4. 运行 `notify-test`，你的手机应该会响。

```powershell
& $py -m trading_system notify-chats
& $py -m trading_system notify-test
```

`ext-snapshot --every` 运行时，它在两次快照之间也会听你的机器人。只执行来自你自己私聊的消息，而且只有这些：

| 发送 | 效果 |
| --- | --- |
| `状态` 或 `status` | 提醒设置，以及每个组最新的读数 |
| `阈值 NVDA 1.5` 或 `set NVDA 1.5` | 把这个组的提醒阈值改成 1.5% |
| `提醒 开` / `提醒 关`，或 `alerts on` / `alerts off` | 开关提醒；读数无论如何都会记录 |
| `时段 周末` / `时段 休市`，或 `when weekend` / `when closed` | 提醒在什么时候生效 |
| `持仓` 或 `positions` | 本系统的持仓和盈亏，来自账本（不含实时报价） |
| `票据` 或 `tickets` | 最近的票据和状态 |
| `想法` 或 `ideas` | 待定的研究想法 |
| `系统` 或 `system` | 运行方式、盯盘是否在运行、结果不明的订单数 |
| `价格` 或 `prices` | 你设的价格提醒 |
| `止损` 或 `stops` | 本系统持有、但今天没有止损在盯的股票 |
| `夜盘` 或 `overnight` | 夜盘（纽约时间 20:00 到 04:00）最近读到的价格 |
| `复盘` 或 `review` | 今天账本里记下了什么，哪些事需要看 |
| `成交质量` 或 `tca` | 今天成交的订单，和发单时的价格、之后的价格、成交量加权均价比（模拟成交，由模拟器决定） |
| `亏损上限 15000` 或 `loss limit 15000` | 修改当日亏损上限（`关` / `off` 表示不设）；点回答下面的按钮或回四位数字后生效 |
| `跳空 5` 或 `gap 5` | 跳空时，触发的卖出止损在止损价下方 5% 以内仍然按当时价格卖出；跌得更多就不卖、手机响铃（`关` / `off` 表示不设） |
| `止损 MU 673` 或 `stop MU 673` | 给系统持有的 MU 按这个价格记一张卖出止损；回答里给一个四位码 |
| `止损 MU 亏 10000` 或 `stop MU loss 10000` | 同上，但止损价由系统算出，使这些股票从成本算起最多亏这么多美元 |
| 点那条回答下面的按钮，或只回四位确认码（`4821`；`确认止损 4821` 也行） | 确认：这之后止损才开始盯盘。之后它跨交易日有效，直到触发或你在电脑上撤回；只在常规交易时段盯 |
| `价格 NVDA 高于 200` 或 `price NVDA above 200` | 那只股票到了或越过那个价位时响（白天：盯盘循环运行时才盯；夜盘：由采集程序用 moomoo 夜盘价盯着） |
| `确认` 或 `confirm` | 先在电脑上运行过 `phone-confirm on` 才有效：列出等你同意的订单，各带一个一次性确认码；`确认 4821` 是同意那一笔 |
| `帮助` 或 `help` | 这张表 |

别人发来的消息、群里的消息、超过两分钟的消息，都直接丢弃、不作回答。记录、确认或撤销订单，切换方式，暂停和恢复，都不能从 Telegram 做，这是有意的：这样即使别人拿到你的 Telegram 账号，也只能改提醒什么时候响。

这个文件只留在你的电脑上，不在仓库里，两条命令都不会打印密钥。消息里不含账户号和订单号。已经崩溃的进程没法通知你：只有循环正常停止时才会发出"已停止"的消息。

### 亲自验收执行路径

这一步会在你的模拟账户上**下一张真实的订单**：买入 1 股、限价 1.00 美元，这个价格不可能成交；随后读回并撤销。请亲手运行一次。在它于你的电脑上、对你的模拟账户通过之前，下单入口保持关闭：所有检查通过且测试订单确认撤销后，它会写下一份小的本机记录，此后 `--backend CLI_sim_trade` 才会创建适配器。没有任何参数或设置能打开它。这份记录放在你本机的用户目录里，在仓库之外。里面存的是账户号的哈希值，不是账户号本身，但仍请把它当作私密文件，不要分享。

```powershell
& $py -m trading_system --paper-cli $cli paper-accept
```

期权订单有它自己的验收，在上面那一步通过之后运行，并且只能在盘中运行。它会在你的模拟账户上**下一张真实的订单**：以 0.05 美元买入 1 张 SPY 看涨期权，所选合约的买价不低于 1.00 美元，所以不可能成交；随后读回并撤销。万一成交，代价是 5 美元模拟资金，以及要在客户端里手工平掉的一张合约。休市、报价超过 5 秒或买价低于 1.00 美元时什么都不发。通过后写下第二份本机记录。目前还没有任何命令能下期权单，所以这份记录现在只是为下一步做准备。

```powershell
& $py -m trading_system --paper-cli $cli paper-accept-option
```

在这之后，并且限额文件里有 `options` 部分时，期权票据的记录和确认方式与其他票据相同。只支持限价单：买入开仓，或卖出平仓程序自己买入的合约。`--quantity` 是张数，`--limit-price` 是每股权利金。

```powershell
& $py -m trading_system @common ticket --instrument OPTION --open-close OPEN --symbol SPY261218C730000 --side BUY --quantity 1 --type LIMIT --limit-price 2.50 --max-notional 300
```

这条通路只对着假券商测试过。还没有任何经票据下的期权订单到达过模拟账户。

## 使用

### 1. 写下你的限额

订单票据没有默认限额。把你自己的数值写进一个 JSON 文件，放在仓库之外：

```json
{"strategy_id": "rth_momentum6", "max_quantity_per_order": 1, "max_notional_per_order": "1000",
 "max_working_orders": 1, "flatten_before_close": false, "order_quantity": 1}
```

之后不必手工改这个文件：`limits` 显示它，`limits --set max_quantity_per_order=2 max_daily_loss=75` 修改它（先检查，被拒的修改不会动文件），面板上“修改限额”能做同样的事。已经在运行的盯盘循环要重启后才用新限额。

保证金默认关闭。买入按现金检查（`max(0, balance - hold)`），从不按购买力。`limits --set use_margin=on`（或面板上的开关）会改变票据里股票买入的检查：改为按券商给这个模拟账户的多头购买力检查，这个数字读不到时不会用现金顶替，其他限额照常生效。这时亏损可能超过你的现金。期权和策略自己的订单无论开关都只用现金。`use_margin=off` 关回去。

`order_quantity` 是策略每次交易的股数。`flatten_before_close` 目前只能是 `false`。不提供限额文件时，程序按每单 1 股、1000 美元上限运行，并且不接受票据。

### 2. 启动盯盘循环

先用 `ALERT_ONLY`。它采集 K 线、记录信号，不发任何订单。（按下面的参数，启动时会读取一次模拟账户列表以选定账户。）

```powershell
$common = @('--runtime-dir', $env:TRADING_RUNTIME_DIR, '--paper-cli', $cli, '--policy', 'C:\path\to\limits.json',
            '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')

& $py -m trading_system @common --mode ALERT_ONLY watch
```

`watch` 在前台运行，直到你停止它。它不安装任何服务或计划任务。准备好下单时，用 `--mode CONFIRM_BEFORE_SEND` 重新启动。

### 3. 在第二个终端里给它下指令

这些命令只写本机账本。**把已确认的票据发到模拟账户的，是那个正在运行的盯盘循环。**

票据要求盯盘循环已用 `CONFIRM_BEFORE_SEND` 重新启动。模式还是 `ALERT_ONLY` 时记录的票据会被标为 `ALERT_ONLY_NOT_ACTIVE`，以后也无法确认，切换模式后需要重新创建。

```powershell
# 新开的终端里没有上面那些变量。先进入仓库目录，重新设置：
$py = '.\.venv\Scripts\python.exe'
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"
$env:TRADING_RUNTIME_DIR = Join-Path $env:LOCALAPPDATA 'TradingSystem\runtime'
$common = @('--runtime-dir', $env:TRADING_RUNTIME_DIR, '--paper-cli', $cli, '--policy', 'C:\path\to\limits.json',
            '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')

# 记录一张限价买单。CONFIRM_BEFORE_SEND 模式下，确认之前什么都不发。
# （AUTO_EXECUTE 模式下票据会立即被确认，由盯盘循环发出。）
& $py -m trading_system @common ticket --symbol AMD --side BUY --quantity 1 --type LIMIT --limit-price 100.00 --max-notional 150

# 回复里有确切的订单文字和一个 ticket_id。用这个编号确认：
& $py -m trading_system @common ticket-confirm 'TICKET_ID'

# 跟踪止损：从你确认之后见到的最高价回落 2 美元时卖出 1 股。
# 它同样要用 ticket-confirm 确认后才开始盯盘，并且只卖本系统自己买入的股票。
& $py -m trading_system @common ticket --symbol AMD --side SELL --quantity 1 --type TRAILING_STOP --trail-type AMOUNT --trail-value 2 --max-notional 500

& $py -m trading_system @common tickets            # 列出票据及其状态
& $py -m trading_system @common ticket-cancel 'TICKET_ID'
& $py -m trading_system @common status
& $py -m trading_system @common pause              # 停止新订单；不撤任何单。暂停期间已生效的止损不会触发
& $py -m trading_system @common resume
```

票据只在创建当天有效。策略管理的股票代码（`--symbols`）不接受买入票据；这类股票的卖出票据可以，用它来给策略买入的股票加止损。

### 本机面板

同样这些只写账本的操作，也可以在浏览器里做，和命令行并存：

```powershell
& $py -m trading_system @common ui
```

它会打开 `http://127.0.0.1:8766/`，显示运行方式、盯盘循环是否在运行、票据、策略提案、在途订单、生效中的限额、每日报告和最近的事件。可以记录、确认、撤回票据，把策略提案交给盯盘循环，也可以暂停和恢复。任何"未在保护"或"不会被发出"的情况都会作为警告显示在最上面。

面板是下达现有命令的第二种方式，不是第二条下单通道。它从不持有券商连接；不管启动时带了什么参数，它都不会改变运行方式、环境或账户；已确认的票据仍然由正在运行的盯盘循环发出。它只监听本机（`127.0.0.1`），拒绝指向其他主机名的请求，并且只接受它自己提供的页面发出的命令。按 Ctrl+C 停止。

### 研究想法

在别处做的研究（研究工具、别的项目、你自己的阅读）可以在这里留一条记录，集中存放并带日期。想法永远不是订单：想据此行动，就记录一张票据，它照常经过所有检查。

```powershell
& $py -m trading_system @common idea --symbol NVDA --direction LONG --thesis "需求仍然超过供给。" --source manual --valid-until 2026-12-15
& $py -m trading_system @common ideas
& $py -m trading_system @common idea-import C:\path\to\ideas.json
& $py -m trading_system @common idea-dismiss <想法编号>
```

面板的"研究想法"一栏能做同样的事。研究工具要写的文件格式见 [IDEAS.zh-CN.md](docs/IDEAS.zh-CN.md)。

### 输出在哪里

- 每条命令把结果以 JSON 打印出来。
- 运行目录里有 `journal.sqlite3`（账本：信号、订单、成交、票据、审计）、`snapshots\`（行情）和 `reports\close-日期.txt`（每日报告）。
- 程序发出的订单也会出现在 moomoo 客户端的模拟账户里。

### 不连券商先试一试

```powershell
& $py -m trading_system.demo                               # 对着假券商走完整个流程
& $py -m trading_system --runtime-dir $env:TRADING_RUNTIME_DIR shadow-replay --source synthetic   # 独立的回放，标记为合成数据
```

## 已验证的范围

三类证据分开记录。细节和日期见[验证记录](docs/VALIDATION.zh-CN.md)。

| | 内容 |
| --- | --- |
| **在真实模拟账户上验收过** | 账户的只读对账。一张 1 股限价买单被受理、读回并撤销。读取了过去一个交易日的真实五分钟 K 线。 |
| **只做过离线测试**（假券商、假报价） | 成交与卖出、订单票据、止损与跟踪止损、限额文件、收盘前任务、重启与恢复。共 1571 项测试。 |
| **哪里都还没有验证** | 交易时段内的行为：正在形成的 K 线如何标注、报价是否新到足以据此行动、任何方式下完整运行一天。 |

离线测试通过，不代表真实服务的行为相同。在你自己的模拟账户上验收之前，请把每一项"只做过离线测试"都当作未经证实。

## 哪些东西留在你的电脑上

不要提交或上传：运行目录、账本、行情数据、你的限额文件、真实配置文件、凭据或令牌。`.gitignore` 排除了常见的位置，但最好一开始就把它们放在仓库之外。公开的只有代码、测试和文档。

## 文档

- [规格](SPEC.zh-CN.md)：已实现和未实现的范围，以及代码遵守的规则。
- [第一次盘中实跑](docs/FIRST_SESSION.zh-CN.md)：在一个交易日里把整条链路在模拟账户上走一遍的清单。
- [路线图](docs/ROADMAP.zh-CN.md)：目标、原生与合成订单类型、分步计划。
- [验证记录](docs/VALIDATION.zh-CN.md)：每一次测试运行和每一次对真实服务的核对。
- [认证笔记](docs/AUTH_RESEARCH.zh-CN.md) 与 [moomoo 接口笔记](docs/MOOMOO_REST_API.zh-CN.md)：工作笔记，不是契约；以 moomoo 官方文档为准。
- [期权设计方案](docs/OPTIONS_DESIGN.zh-CN.md)：期权（多头与空头）如何加入系统、在真实服务上实测到了什么、还有什么不知道。目前只实现了第一步的纯逻辑。
- [研究想法](docs/IDEAS.zh-CN.md)：研究工具要写的格式，以及想法为什么不可能自己变成订单。
- [信号协议](specs/signal.schema.json)：信号消息的字段和单位。

## 相关项目

- [Lévy Quant 总站](https://levyquant.ai/)：所有项目的入口，其中有[投研](https://levyquant.ai/#invest)一栏。
- [研究台](https://research.levyquant.ai/)与[财报与行业研究](https://github.com/Rexmiao/equity-research)：只供阅读的研究笔记，不向本系统提供信号，也不下单。
- [Alpha Trading Lab](https://github.com/Rexmiao/alpha-trading-lab)：量化研究，见其[研究目录](https://github.com/Rexmiao/alpha-trading-lab/blob/main/docs/research/README.md)。
- [Lévy Quant 日报](https://daily.levyquant.ai/)：中英双语晨报。

## 许可证

[MIT](LICENSE)。执行核心的一部分取自同一作者的 Alpha Trading Lab 项目，来源提交和文件哈希记录在 [docs/REFERENCE_BASELINE.json](docs/REFERENCE_BASELINE.json)。第三方软件包沿用各自的许可证。
