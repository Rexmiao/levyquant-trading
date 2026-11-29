# 第一次盘中实跑：照着做的清单

[English](FIRST_SESSION.md)

这一页带你在一个美股交易日里，把交易链路从头到尾在**模拟账户**上走一遍。每一步都由你本人运行；每一步写明会发生什么、看到什么算通过、看到什么要停下。

走完之前，下面这些都只在离线测试里验证过：真实成交、成交进入持仓和盈亏、盯盘循环在盘中带券商运行、止损触发、当日亏损停止。这一页的目的就是把它们变成在真实模拟账户上看过的事。

## 开始之前

- 时间：美股常规交易时段内（纽约时间 9:30 到 16:00）。第 5 步以后需要行情在走。
- 登录：按[说明文件](../README.zh-CN.md)里"登录时不授予任何实盘权限"一节，用官方工具登录，两项交易权限都不勾，不选任何账户。
- 两个 PowerShell 窗口。每个新窗口都先粘贴这一段：

```powershell
cd "D:\\Dropbox\\量化反思总结\\个人量化交易系统\\trading-system"
$py = ".\.venv\Scripts\python.exe"
$cli = "$env:LOCALAPPDATA\MoomooCLI\bin\moomoo.exe"
$run = "$env:LOCALAPPDATA\TradingSystem\runtime"
$limits = "$env:LOCALAPPDATA\TradingSystem\limits.json"
$common = @('--runtime-dir', $run, '--paper-cli', $cli, '--policy', $limits, '--symbols', 'NVDA', '--benchmark', 'SPY', '--environment', 'BROKER_PAPER', '--backend', 'CLI_sim_trade')
```

## 第 0 步：写限额文件（只做一次）

没有限额文件，系统不接受票据。下面是一份保守的起步写法：每单 1 股、每单最多 1000 美元、同时最多 1 张买单、当日亏损 50 美元即停止新买入。数字由你决定，改成你自己的。

```json
{"strategy_id": "rth_momentum6", "max_quantity_per_order": 1, "max_notional_per_order": "1000",
 "max_working_orders": 1, "flatten_before_close": false, "order_quantity": 1, "max_daily_loss": "50"}
```

存成 `%LOCALAPPDATA%\TradingSystem\limits.json`。期权票据还需要里面有 `options` 部分；第一次实跑先不做期权票据，可以不写。

## 第 1 步：只读核对（不下单）

```powershell
& $py -m trading_system doctor
& $py -m trading_system --paper-cli $cli auth-status
& $py -m trading_system --paper-cli $cli paper-discover
& $py -m trading_system --runtime-dir $run --paper-cli $cli --symbols NVDA --benchmark SPY market-check
& $py -m trading_system --paper-cli $cli option-check --underlying SPY
```

- 通过：登录状态里没有交易权限、没有绑定账户；能看到模拟账户的概况（不含账号和金额）；`market-check` 读到当下的五分钟 K 线；`option-check` 给出一张期权的买卖价。
- 停下：登录状态显示有交易权限或绑定了账户。重新登录，去掉权限后再来。

## 第 2 步：股票下单通路验收（下一张不会成交的单）

```powershell
& $py -m trading_system --paper-cli $cli paper-accept
```

它在模拟账户上以 1.00 美元买 1 股，这个价格不会成交；然后读回这张单并撤掉。全部检查通过后在本机写一条验收记录，之后系统才允许建立下单通路。

- 通过：输出里每一项检查都通过，并写明记录已保存。
- 停下：任何一项没通过。把输出留着，不要重复运行，先弄清原因。

## 第 3 步：期权下单通路验收（可以放到以后）

```powershell
& $py -m trading_system --paper-cli $cli paper-accept-option
```

它以 0.05 美元买 1 张 SPY 看涨期权，所选合约的买价至少 1.00 美元，所以不会成交；然后读回并撤掉。万一成交，代价是 5 美元模拟资金和一张要在应用里手动平掉的合约。行情不新鲜或买价不够时，它什么都不发。

## 第 4 步：先只看不下单

在第一个窗口启动盯盘循环，用"只提醒"方式：

```powershell
& $py -m trading_system @common --mode ALERT_ONLY watch
```

让它跑十分钟以上。在第二个窗口看状态，或双击 `scripts\start-panel.bat` 打开面板：

```powershell
& $py -m trading_system @common status
```

- 通过：状态里盯盘循环在运行，没有结果不明的订单；每五分钟有新的 K 线被采集；没有任何订单发出。
- 然后在第一个窗口按 Ctrl+C 停掉它。

## 第 5 步：一张真正会成交的买单

在第一个窗口用"发送前确认"方式重新启动：

```powershell
& $py -m trading_system @common --mode CONFIRM_BEFORE_SEND watch
```

在第二个窗口记录一张买 1 股的限价单。代码选一只不是策略在管的、价格在限额以内的股票（下面用 AMD 举例）；限价填当前卖价或略高一点，这样会成交；`--max-notional` 填你愿意为这一单付的上限。

```powershell
& $py -m trading_system @common ticket --symbol AMD --side BUY --quantity 1 --type LIMIT --limit-price 填当前卖价 --max-notional 填上限
```

回答里有订单的完整文字和一个 `ticket_id`。读一遍文字，确认无误后：

```powershell
& $py -m trading_system @common ticket-confirm 'TICKET_ID'
& $py -m trading_system @common tickets
& $py -m trading_system @common positions
```

- 通过：票据状态从等待确认变成已发送，随后显示成交；`positions` 里出现这 1 股和它的成本；如果设置了手机通知，会收到"订单发出"和"成交"两条静音通知。
- 停下：票据状态是结果不明（`SUBMISSION_UNKNOWN`）。这时系统会停止所有新订单。不要再下单，运行 `reconcile`，并到券商应用里核对这张单。

## 第 6 步：给这 1 股挂一张跟踪止损

```powershell
& $py -m trading_system @common ticket --symbol AMD --side SELL --quantity 1 --type TRAILING_STOP --trail-type AMOUNT --trail-value 2 --max-notional 填上限
& $py -m trading_system @common ticket-confirm 'TICKET_ID'
```

止损是系统自己盯的（模拟账户不接受止损单），只在盯盘循环和行情都在运行时起作用。

- 通过：票据状态是在盯（`ARMED`），面板顶部没有"止损没有在保护"的警告。
- 它今天不一定触发。想当天看到卖出，可以把这张止损撤回（`ticket-cancel`），改记一张限价卖出，限价填当前买价。

## 第 7 步：收盘前后

- 收盘前系统会撤掉自己还在途的订单，并写每日报告。
- 收盘后看结果：

```powershell
& $py -m trading_system @common positions
Get-ChildItem "$run\reports" | Sort-Object LastWriteTime | Select-Object -Last 3
```

- 通过：报告里列出当天撤了哪些单；当日结果与你在券商应用里看到的这几笔一致。
- 然后在第一个窗口按 Ctrl+C 停掉盯盘循环。

## 走完之后

把每一步实际看到的情况告诉维护的人或写进[验证记录](VALIDATION.zh-CN.md)：哪一步通过，哪一步和这里写的不一样。只有这样，"离线测试通过"才会变成"在真实模拟账户上看过"。

全自动方式（`AUTO_EXECUTE`）和策略自己下单，等这一遍走通之后再开。
