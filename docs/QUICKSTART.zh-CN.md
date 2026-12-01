# 快速上手

[English](QUICKSTART.md)

这一页只讲日常怎么用。每一步为什么这样设计，见[规格](../SPEC.zh-CN.md)；各平台代码是什么，见[代码对照表](EXTERNAL_MARKETS.zh-CN.md)。

本系统只连模拟账户，不支持实盘。

## 一、双击一次，全部启动

在项目文件夹的 `scripts` 目录里，双击 `start-all.bat`。下面四个部分里哪个还没在运行，它就启动哪个，各自一个窗口；已经在运行的不动。面板会在一个独立窗口里打开。想在桌面上放一个叫“Levy Quant”的快捷方式，双击一次 `desktop-shortcut.bat`。

每个部分也有自己的文件：

| 双击 | 作用 | 什么时候开 |
| --- | --- | --- |
| `start-collector.bat` | 每五分钟读一次其他市场的行情，到阈值时提醒，并听你在 Telegram 上发的指令 | 想收提醒时一直开着，周末也开 |
| `start-panel.bat` | 在浏览器里打开面板 | 想看或想改设置时 |
| `start-watch.bat` | 在模拟账户上启动盯盘循环：发出你确认过的票据，盯着你的止损。你确认之前什么都不会发。在一台电脑上第一次运行时，它会先问要不要做下单通路验收（在模拟账户上以 1 美元买 1 股，随即撤掉） | 常规交易时段里，想让订单发出、止损有人盯时 |
| `start-quotes.bat` | 大约每五秒把所关注代码的报价记到本机的一个文件里，留着以后研究。只读行情 | 想把当天的行情记下来时 |

关掉窗口就是停止。电脑休眠时它们也会暂停。

## 二、面板上能做什么

| 区域 | 能看 | 能改 |
| --- | --- | --- |
| 顶部 | 运行方式、是否暂停、盯盘是否在运行 | 暂停、恢复 |
| 票据 | 你记录的订单及其状态 | 记录、确认、撤回（股票和期权）。撤回会再问一遍 |
| 持仓与盈亏 | 系统自己的持仓、今日和累计盈亏 | 给持仓设止损，按止损价或按最多亏多少；跨日有效，或只在今天 |
| 研究想法 | 别处做的研究留下的记录 | 记录一条、搁置、标为已采纳、填进票据表单 |
| 价格提醒 | 你设的提醒，以及有没有人在盯 | 设置或删除；手机确认的开关 |
| 其他市场 | 各组较上个美股收盘的涨跌，各平台分别的读数 | 提醒阈值、提醒时段、开关、分组、要读哪些代码 |
| 每日报告 | 收盘前撤了哪些单、当日结果，以及当日复盘 | — |
| 报价记录 | 记录程序是否在运行、今天每个代码记了多少行、文件在哪里 | — |

## 三、手机上（Telegram）

给你的机器人发下面这些话，几秒内会收到回复。采集窗口必须开着。

| 发送 | 效果 |
| --- | --- |
| `状态` | 提醒设置和各组现在的读数 |
| `阈值 NVDA 1.5` | 把英伟达的提醒阈值改成 1.5% |
| `提醒 关` / `提醒 开` | 关闭或开启提醒 |
| `时段 休市` / `时段 周末` | 美股休市时都提醒，或只在周末和假期 |
| `持仓` | 系统的持仓和盈亏（账本，加上读一次行情得到的常规时段最新价） |
| `票据` · `想法` · `系统` | 最近的票据、待定的研究想法、盯盘是否在运行 |
| `价格` · `价格 NVDA 高于 200` | 你的价格提醒；设一个 |
| `止损` · `夜盘` | 今天没有止损的持仓；夜盘最近读到的价格 |
| `复盘` | 今天账本里记下了什么，哪些事需要看 |
| `成交质量` | 今天成交的订单和它前后的价格比 |
| `止损 MU 673` · `止损 MU 亏 10000` | 给系统持有的 MU 记一张卖出止损：按这个价格，或让这些股票从成本算起最多亏这么多美元 |
| 点那条回答下面的按钮，或只回四位数字 | 确认：这之后止损才开始盯盘 |
| `确认` | 只有在电脑上打开过才有效：用一次性确认码同意一笔在等的订单 |
| `亏损上限 15000` · `跳空 5` | 修改当日亏损上限，或止损触发时的跳空规则；各自点按钮或回四位数字后生效 |
| `帮助` | 这张表 |

手机上可以查看、改提醒，以及给系统已经持有的股票设止损。还可以改当日亏损上限和跳空规则。不能买入、撤回订单、暂停交易，也不能改每单可以买多少。这样设的止损跨交易日有效，直到触发或你在电脑上撤回。它只在常规交易时段、盯盘循环运行时盯着：开盘价低于它时会在开盘时触发，跳空很大时它的卖单可能不成交。确认其他订单默认关闭，要先在电脑上运行 `phone-confirm on`。

## 四、会收到哪些提醒

- **会响的**：订单结果不明、当日亏损到线、止损没有在保护、正在盯盘的止损被撤回、夜盘价格跌破上一个交易日的止损价、盯盘停止了（包括被强行关掉或电脑死机，采集程序会在几分钟内发现）、周末某个组的涨跌超过你设的阈值。
- **静音的**：开盘前一小时内的简报、订单发出、成交、每日结果。

想让采集程序在登录 Windows 时自动启动，双击一次 `scripts\autostart-on.bat`；`autostart-off.bat` 取消。

手机静音时不会出声，只有横幅。

## 五、命令行（可选）

面板能做的事命令行也能做。先在 PowerShell 里设两个简称：

```powershell
$py = "D:\Dropbox\量化反思总结\个人量化交易系统\trading-system\.venv\Scripts\python.exe"
$run = "$env:LOCALAPPDATA\TradingSystem\runtime"
```

| 想做什么 | 命令 |
| --- | --- |
| 看提醒设置和最新读数 | `& $py -m trading_system --runtime-dir $run ext-alerts` |
| 改阈值 | `& $py -m trading_system --runtime-dir $run ext-alerts --set NVDA=1.5` |
| 读一个数 | `& $py -m trading_system ext-quote --source hyperliquid --id xyz:NVDA` |
| 多读一个代码 | `& $py -m trading_system --runtime-dir $run ext-watch --add xyz:AAPL` |
| 看持仓和盈亏 | `& $py -m trading_system --runtime-dir $run positions` |
| 记一条研究想法 | `& $py -m trading_system --runtime-dir $run idea --symbol NVDA --direction LONG --thesis "……" --source manual --valid-until 2026-12-15` |
| 列出想法，或读入一个想法文件 | `& $py -m trading_system --runtime-dir $run ideas` · `... idea-import C:\path\to\ideas.json` |
| 看或改限额 | `& $py -m trading_system limits` · `... limits --set max_quantity_per_order=2` |
| 打开或关闭保证金（不打开就是关着的） | `& $py -m trading_system limits --set use_margin=on` |
| 给持仓设止损 | `& $py -m trading_system ... protect --symbol MU --max-loss 10000`（或 `--stop-price 673`），然后 `ticket-confirm <id>` |
| 某一天的成交质量 | `& $py -m trading_system --runtime-dir $run tca` · `... tca --date 2026-11-30` |
| 某一天的复盘 | `& $py -m trading_system --runtime-dir $run review` · `... review --date 2026-11-30` |
| 给手机发测试消息 | `& $py -m trading_system notify-test` |
| 看哪些部分在运行 | `& $py -m trading_system --runtime-dir $run start-all --status` |
| 看今天记了什么 | `& $py -m trading_system --runtime-dir $run quote-record --status` |

## 六、开始模拟交易之前

这三步只做一次，都要你本人在美股盘中运行，后两步各下一张不会成交的模拟单：

1. 只读核对：`auth status`、`market-check`、`option-check --underlying SPY`。
2. 股票验收：`paper-accept`。
3. 期权验收：`paper-accept-option`。

[第一次盘中实跑](FIRST_SESSION.zh-CN.md)一页带你一步一步做完这些，并走到第一笔真实成交。

另外要写一份限额文件，规定每单多少股、每单多少钱、每日最多亏多少。期权要在里面加 `options` 部分。没有限额文件时系统只按每单 1 股运行，也不能用票据。写法见[说明文件](../README.zh-CN.md)。

## 七、常见情况

| 现象 | 原因 |
| --- | --- |
| 手机没收到提醒 | 涨跌没到阈值是最常见的原因。面板"其他市场"里能看到现在离阈值多远 |
| Telegram 发了话没回复 | 采集窗口没开；或消息不是从你自己的私聊发的 |
| 面板打不开 | `start-panel.bat` 的窗口被关了 |
| 提示“已经有一个采集程序在运行”“已经有一个面板在运行”或 `WATCH_ALREADY_RUNNING` | 已经开着一个了，可能在别的窗口或终端标签里。用那一个，或先把它关掉 |
| 采集窗口开着，Telegram 却没有回复 | 同时开了两个采集程序，互相取走了对方的消息。全部关掉，只开一个 |
| 读数旁边写着"已过时" | 采集窗口没开，面板显示的是上一次存下来的读数 |
| 某家平台标着"太久，不参与合成" | 那家最后一笔成交超过五分钟，系统没有用它 |

## 八、文件在哪里

都在你自己的电脑上，不在代码仓库里，也不在同步盘里：

| 文件 | 位置 |
| --- | --- |
| 手机通知的设置（含机器人密钥，不要外传） | `%LOCALAPPDATA%\TradingSystem\notify.json` |
| 提醒阈值和分组 | `%LOCALAPPDATA%\TradingSystem\runtime\external\alerts.json` |
| 读哪些代码 | `%LOCALAPPDATA%\TradingSystem\runtime\external\watchlist.json` |
| 每五分钟的读数 | `%LOCALAPPDATA%\TradingSystem\runtime\external\snapshots\` |
| 每日报告和结果 | `%LOCALAPPDATA%\TradingSystem\runtime\reports\` |
| 记录下来的报价，每天一个文件 | `%LOCALAPPDATA%\TradingSystem\runtime\quotes\` |

这些文件都不需要手工编辑，面板和命令行都能改。
