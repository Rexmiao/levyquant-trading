# 期权：设计方案

[English](OPTIONS_DESIGN.md) · **简体中文**

> **状态（2026-11-28）：这是一份设计方案，不是对已运行代码的描述。**
>
> - 目前已实现的只有第 1 个增量，全部是纯逻辑：不调用券商，不读时钟，不读价格。包括 [`trading_system/options.py`](../trading_system/options.py) 里的期权合约模型、`orders.py` 中 `OrderSpec` 的品种与开平字段，以及 `policy.py` 中使用者的期权限额（`OptionPolicy`）。代码与本设计不一致的地方（例如卖出平仓要核对持有的合约张数，买入平仓在空头出现之前一律拒绝），以代码和 [SPEC.zh-CN.md](../SPEC.zh-CN.md) 为准。
> - 没有任何期权订单能到达券商：适配器、交易台、运行器和命令都不接受期权订单。没有在任何账户上下过期权单。
> - 本文的全部内容只针对模拟账户。实盘交易未实现。
> - 下文所有“将”“新增”“变为”都是计划。已实现的范围以 [SPEC.zh-CN.md](../SPEC.zh-CN.md) 和[验证记录](VALIDATION.zh-CN.md)为准。更大范围的计划见 [ROADMAP.zh-CN.md](ROADMAP.zh-CN.md)。

本文说明如何把美股股票和 ETF 期权加入 Lévy Quant 模拟交易系统。它把此前的三份设计合并成一份。合并后的设计来自一次只读审查：没有改动任何文件，没有使用网络，也没有为此运行 moomoo CLI。

券商接口的背景见 [MOOMOO_REST_API.zh-CN.md](MOOMOO_REST_API.zh-CN.md) 和 [AUTH_RESEARCH.zh-CN.md](AUTH_RESEARCH.zh-CN.md)。

### 设计写成之后新测到的事实（2026-11-28）

下面几项在本设计定稿时还是"未测"，现已只读测得（官方 CLI，未下单）：

- **持仓与订单列表不分市场**：对模拟账户分别按股票市场和期权市场查询，返回同样的行。期权持仓行与股票行字段相同，数量为正，代码不带 `US.` 前缀。对应 M6：读一次即可，区分只能靠代码的形状和本系统自己的账本。空头持仓如何显示仍未测（M11）。
- **每日波动率历史可得**：`option-underlying-his-volatility` 给出每日的隐含波动率、历史波动率和标的价格，每次最多 260 个交易日，可按日期向前翻页，已翻到两年前。这使"自己的波动率预测与市场隐含波动率比较"这类研究有了历史数据。
- **隐含波动率偏斜与分位数可得**：`option-iv-smile` 和 `option-underlying-overview`。对应 M19 的一部分；希腊字母（Delta 等）仍未测。
- 已实现的 `option_strategies.py` 提前完成了第 8 个增量里的纯逻辑部分（结构校验、最大亏损计算、发单顺序），并比原设计多了跨式、蝶式、铁鹰等结构；多腿的执行本身仍未做。

## 1 在真实服务上测到了什么

下面的事实都是 2026-11-28 用官方 CLI 读到的。每次读取都是只读。没有下单、改单或撤单。当天是星期六，市场休市。厂商行为是在 CLI v0.6.0 上观察到的，不是承诺。

| 问题 | 结果 | 读取方式 |
| --- | --- | --- |
| 模拟下单命令认识期权市场吗？ | 认识。模拟下单命令接受市场取值 `US_OPTION`。期权订单是否真的会被受理，没有测过（M7）。 | 官方 CLI，只读，未下单。记录在 [VALIDATION.zh-CN.md](VALIDATION.zh-CN.md)。 |
| 期权合约代码长什么样？ | `US.SPY261130C475000` = `US.<underlying><YYMMDD><C\|P><strike x 1000>`。行权价部分不补零。 | `moomoo option chain US.SPY` 返回的第一行。 |
| 期权链的一行带哪些字段？ | `code`、`expiration_cycle`、`lot_size`、`name`、`option_standard_type`、`option_type`、`stock_owner`、`strike_price`、`strike_time`。第一行里：`lot_size` 100，`option_standard_type` `STANDARD`，`option_type` `CALL`，`stock_owner` `US.SPY`，`strike_price` 475，`strike_time` `2026-11-30`。 | 同一次期权链读取。第一行作为测试样本保存在 `tests/test_options.py`。 |
| 一张合约对应多少股？ | 100。期权链每一行带 `lot_size` 100，快照带 `option_contract_multiplier`。权利金报价 2.50 时，每张合约花费 250 美元。 | 期权链读取和快照读取。 |
| 一条期权链有多大？ | SPY 30 天有 4394 行。这可能接近 2 MiB 的输出上限（`MAX_OUTPUT_BYTES`，`cli_paper_read.py:30`）。 | 期权链读取。 |
| 期权快照带买价和卖价吗？ | 带。在 `snapshot_list[0]` 里看到的字段：`bid_price`、`ask_price`、`bid_vol`、`ask_vol`、`last_price`、`update_time`（Unix 毫秒）、`option_contract_multiplier`、`option_strike_price`、`option_type`、`option_open_interest`。 | `moomoo snapshot <option code>`，只看字段形状，在休市时看到。 |
| 报价或快照返回希腊值或隐含波动率吗？ | 不返回。 | 同一次快照读取。 |
| 数据里有按 0.01 报价的标的名单吗？ | 测到的数据里没有这样的名单。 | 期权链和快照读取。 |
| 下单接口有开仓/平仓标志吗？ | 没有。在线路上，期权订单只有 BUY 或 SELL。 | 模拟下单命令的形状（`sim order buy` / `sim order sell`）。 |
| 模拟接口有组合（多腿）订单吗？ | 没有。 | 模拟下单接口的命令集合。 |
| `sim order max-qty` 对期权合约返回什么？ | 它报告的卖空数量大于零。返回里带 `max_cash_buy_qty_round_lot`、一个融资买入字段、`max_sell_qty_round_lot`、`max_sell_short_qty` 和 `max_buy_back_qty`。模拟账户会报告保证金额度。期权的单位和确切形状尚未固定（M5）。 | 对一张期权合约执行 `sim order max-qty`，只读。 |

## 2 还没有测过什么

本设计不依赖下面任何一项的答案，也绝不悄悄推断其中任何一项。每一项都写明了用什么检查来测。“有人监督”指由账户持有人来运行；助手绝不运行。

| 编号 | 类型 | 不知道什么，以及用什么检查来测 |
| --- | --- | --- |
| M1 | 只读，`option-check` | 期权链命令接受的确切 argv：`moomoo option chain US.SPY --start <d> --end <d> --filter-standard --format json`，尤其是 `--filter-standard` 是否带取值。这决定白名单的形状。 |
| M2 | 只读，在常规交易时段 | 在没有成交、只有买卖价变动时，`update_time` 是否变化。检查：对一张流动性好和一张流动性差的期权合约，每 2 秒取一次快照，持续 2 分钟。这决定 5 秒规则对期权是否有可能通过。 |
| M3 | 只读，在交易时段 | 期权报价是实时还是延时。检查：把 SPY 期权快照的 `update_time` 与本机时钟比较。固定落后几分钟就说明是延时报价。 |
| M4 | 只读 | `moomoo snapshot <code1> <code2>` 是否两行都返回、顺序如何，以及一次调用连同授权检查要多久。 |
| M5 | 只读，已绑定的模拟账户 | `sim order max-qty <code> --market US_OPTION --type limit --price <p>` 的形状；是否接受 `--account`；单位是否是合约张数。检查：把 `max_cash_buy_qty_round_lot` 与 现金 / (p x 100) 比较。 |
| M6 | 只读，已绑定的模拟账户 | 需要读一次还是两次，以及期权代码是否带 `US.` 前缀。检查：比较 `sim position --market US` 与 `--market US_OPTION`，以及 `sim order list --market US` 与 `--market US_OPTION`；只看字段种类。 |
| M7 | 有人监督，增量 4（`paper-accept-option`） | 期权限价单到底会不会被受理。检查：以 0.05 BUY 1 张合约，读回，撤单。记录订单编号的种类、备注是否原样回显、side / order_type / status 代码、time_in_force 和 session 的种类、`US_OPTION` 是否接受 `--session RTH`，以及订单列表和撤单需要哪个 `--market` 取值。 |
| M8 | 有人监督 | 休市时期权订单是否会被受理。检查：在常规时段之外把同一张验收订单尝试一次。被拒绝就是要记录的答案。 |
| M9 | 有人监督，不可成交并已撤销的订单 | 模拟账户强制执行的价位网格。检查：在一个非 0.01 报价的标的上，分别以 0.03 和 3.07 下远离市价的限价买单；在 SPY 上，以 0.01 以及 3.00 以上 0.01 步长的价格下单。记录受理/拒绝的种类。这也能看出远离市价的价格是否会被价格带拒绝，以及拒绝是否以非零退出码返回（现在的代码会把它归为结果未知）。 |
| M10 | 有人监督，增量 5 | 成交回报。检查：以卖价买入 1 张便宜的合约，再以买价卖出。记录 `cum_qty` 和 `avg_fill_price` 的单位（按股还是按张）、期权多头持仓行（market、`qty`、`qty_avbl`、`pstn_type`）、余额 / 冻结 / `total_asset` 的变化，以及任何费用。 |
| M11 | 有人监督，增量 7 | 期权空头如何表示。检查：一张不可成交的卖出开仓单挂出后，记录 side 代码（2 还是 3）。一笔备兑看涨成交后，记录持仓行是 `qty` 为负还是有 `pstn_type`/side 字段、`qty_avbl` 显示什么，以及冻结如何变化。 |
| M12 | 有人监督的观察，增量 6 | 模拟账户里的到期与行权。检查：持有一张便宜的多头合约直到到期，虚值一次、实值一次。在收盘时、第二天以及下一次开盘前记录持仓、资金和订单列表。 |
| M13 | 无法强制触发 | 模拟账户里空头被提前指派。向厂商询问；在此期间依靠漂移检测，并按有可能发生来处理。 |
| M14 | 只读 | 期权空头占用的保证金或现金冻结。检查：在空头挂单之前、之后以及成交之后执行 `sim account funds`；以及持有仓位时的 max-qty 字段（+1 之后的 `max_sell_qty_round_lot`，-1 之后的 `max_buy_back_qty`）。 |
| M15 | 持有已知仓位时的只读资金读取 | `total_asset` 如何给期权多头和空头估值，与 中间价 x 100 相比。测出之前，对持有期权的账户，“权益”标注为未经验证。 |
| M16 | 只读，第二天早上的列表，两个订单列表 | 未成交的期权订单是否会留过当天。无论如何系统都会在收盘前撤单。除非账户持有人自己选择，否则不会有意把订单留过夜。 |
| M17 | 美东时间 09:25、09:31、15:59 和 16:05 的只读快照 | 在常规时段之外以及开盘后第一分钟、收盘前最后一分钟是否有买卖价，以及买价为零时返回的是 0 还是 null。 |
| M18 | 只读，`option-check` | 7 天窗口与 30 天窗口的期权链响应字节数和耗时，对照 2 MiB 上限；以及带和不带 `--filter-standard` 时 `option_standard_type` / `lot_size` 的不同取值。 |
| M19 | 只读，每个调用一次 | `option-data`、`option-iv-smile`、`option-strategy-analysis` 和 `option-zero-dte-contract` 的形状。在为希腊值或隐含波动率把其中任何一个加入白名单之前都需要。 |
| M20 | 不需要 | 美国指数期权（SPX、VIX）、期权市价单、盘前盘后时段、16:00-16:15 的 ETF 期权交易和 0DTE，本设计都不需要，继续拒绝。只有账户持有人以后提出要求时才去测。 |

## 3 决定

**形态。** 本设计给现有的订单模型、账本载荷、适配器状态机和网关加上一个品种维度。它不另建第二套引擎。每一条现行规则都保持不变：

- 意图先写入账本，然后才有任何券商调用；
- 任何订单都不会发送两次；
- 一次结果未知的提交会阻断所有发送，股票和期权都一样；
- 备注是归属的证明；
- 限额由使用者书写，没有默认值；
- 有三种模式；
- 每一道闸门都由账户持有人运行的一次有人监督的验收来打开；
- 只构造白名单内的 argv；
- LIVE 未实现。

**现有代码里最危险的一行。** `policy.py:127-128`（`if spec.side == "SELL": return spec`），连同 `orders.py:153` 和 `veighna_bridge.py:658`。这三处都把 SELL 当成“只平仓、永不受限”。在增量 1 里，在任何期权路径存在之前，它们改为按持仓效果判断，并配有测试。

三份原始设计在下面这些点上有分歧。每个决定都附上理由。

1. **合约模型放在 `trading_system/options.py`；`OptionPolicy` 放在 `policy.py` 里面。** 这与合并设计不同。合并设计把合约解析放进 `orders.py`，因为 `tests/test_space_demo.py:33` 把公开演示的清单固定为恰好 {`orders.py`, `triggers.py`, `policy.py`}，新增导入会破坏镜像副本。此后合约模型被写成了一个单独的文件 `options.py`，它只从 `orders.py` 导入 `OrderError`。等 `orders.py` 开始使用它时，把 `options.py` 加入演示的复制模块及其哈希清单（`scripts/build_space.py`、`tests/test_space_demo.py`、`hf_space/app.js`）。
2. **开仓/平仓是一个由使用者明确写出的字段（`open_close`），随后再与带符号的自有账本核对。** 它不是悄悄推导出来的，因为人必须用文字确认“SELL TO OPEN”，而券商没有任何标志能发现错误。
3. **适配器状态保持 schema 1，使用可选键；不升到 2。** `veighna_bridge.py:809` 和 `paper_gateway.py:193` 都硬性拒绝 1 以外的任何 schema，而缺少这些键本来就表示 EQUITY。
4. **`intents` 表不加列。** `runtime.py:619` 和 `desk.py:468` 按位置插入。
5. **价位网格：代码里一套保守网格（3.00 以下 0.05，3.00 起 0.10），加上使用者书写的 0.01 报价名单。** “只用观察到的买卖价”被否决，因为需要能挂在盘口之外的限价单（验收订单、被动入场）。
6. **第一张真实的期权订单是以限价 0.05 BUY 1 张合约，不是 0.01。** 0.05 在所有美股期权价位网格上都有效，所以因价位被拒不会与“期权订单不被受理”混淆。万一成交，最坏情况是 5 美元模拟资金。
7. **到期：先做报警、阻断和操作员声明。** 在账户持有人明确接受对“绝不自动清仓”的例外之前，不建自动的到期前平仓。原始设计中有两份默认有它；那是对一条现行规则的改动，只有账户持有人能做。后果：在这个问题得到回答之前，空头开仓继续拒绝。
8. **空头只做有限风险的**：备兑看涨、现金担保卖沽，以及先买多头腿的垂直价差。它们在代码里和限额文件里都默认拒绝。裸卖或风险无上限的空头在这个版本里无法表达。
9. **始终保持同一时间只有一张在途订单。** 正是它让逐腿顺序下单是安全的。放宽它是要问账户持有人的问题，不是默认做法。
10. **期权策略使用单独的 schema 文件和模块。** Signal v1（0/1 股）不动。
11. **报价新鲜度仍是“按行情提供方自己的时间不超过 5 秒”，以快照的 `update_time` 判断。** 如果测量显示该字段只在成交时变动，冷清合约上的期权就被阻断。规则不放松。

**路线。** (1) 纯期权模型和期权限额；(2) 只读的期权链和报价读取器；(3) 期权账户读取和写入形状，离线；(4) `paper-accept-option`，由账户持有人运行：第一张真实的模拟期权订单；(5) 期权多头票据和一次有人监督的成交；(6) 到期和被指派的检测；(7) 有限风险的空头开仓；(8) 顺序多腿；(9) 由标的触发的期权止损；(10) 期权策略决策。每一步里的每一张真实订单都由账户持有人运行。细节见第 12 节。

## 4 数据模型

### 4.1 合约身份

**已建成的部分**（唯一已实现的部分）：[`trading_system/options.py`](../trading_system/options.py)，类 `OptionContract`，带 `parse`、`code`、`from_chain_row`、`premium_value`、`intrinsic_value`、`days_to_expiry` 和 `describe`。它只从 `orders.py` 导入 `OrderError`。

- 字段：`underlying`、`expiry`（日期）、`right`（`CALL` 或 `PUT`）、`strike`（`Decimal`）、`multiplier` = 100。
- `OptionContract.parse(code)` 读取券商的代码，包括 `US.` 前缀：标的 + YYMMDD + `C`|`P` + 行权价 x 1000，不补零。`code` 是它的逆运算。不是真实日期的 YYMMDD 会被拒绝。
- 代码根只含字母，1 到 6 个字符。
- `from_chain_row(row)` 把期权链的一行与它自己的代码交叉核对：`stock_owner`、`strike_price`、`strike_time` 和 `option_type` 必须与解析结果一致，`lot_size` 必须是 100，`option_standard_type` 必须是 `STANDARD`。自相矛盾的行会被拒绝。
- 合约乘数不是 100 的会被拒绝（`NON_STANDARD_CONTRACT`）。

**计划在它之上增加的部分**（来自合并设计）：

- 一份写死的指数和现金结算代码根拒绝名单，不论限额文件怎么写都生效：SPX、SPXW、XSP、VIX、VIXW、NDX、NDXP、RUT、RUTW、DJX、OEX、XEO。
- 解析出来的代码只是候选。只有当一次通过校验的期权链读取（增量 2）存下了一行相同代码、且其 `stock_owner`、`strike_price`、`strike_time` 和 `option_type` 与解析结果一致、`lot_size == 100`、`option_standard_type == 'STANDARD'` 时，它才可交易。解析器是从一个实测例子推出来的，所以以期权链的行为准。

**已建成的文件与合并设计之间的差别。** 合并设计在 `orders.py` 里命名了纯函数：`parse_option_symbol(text)` 和它的精确逆运算 `option_symbol(contract)`，针对不带 `US.` 前缀的代码的模式 `_OPTION_SYMBOL = ([A-Z]{1,6})([0-9]{6})([CP])([1-9][0-9]{2,7})\Z`，`right` 取 `'C'|'P'`，以及往返不是逐字节一致或日期不真实时的错误码 `INVALID_OPTION_SYMBOL`。已建成的文件使用针对带 `US.` 前缀的代码的 `OptionContract.parse` 和 `OptionContract.code`，`right` 取 `CALL`/`PUT`，行权价部分为 `[1-9][0-9]{0,9}`，错误码为 `INVALID_OPTION_CODE`。指数代码根拒绝名单还不在 `options.py` 里。后面各节凡是用到合并设计里的名字，指的都是这些函数。名字的统一，以及存储的代码形式（带不带 `US.`），留给第一个用到它们的增量。

### 4.2 订单

`OrderSpec` 增加两个带默认值的字段。现有的每一处构造调用、已存的票据和测试都不受影响。

- `instrument_type: str = "EQUITY"`，其中 `INSTRUMENT_TYPES = ("EQUITY", "OPTION")`。
- `open_close: str | None = None`。OPTION 必填（`OPEN` 或 `CLOSE`）；EQUITY 必须是 `None`。
- 派生量：`multiplier`（1 或 100）、`contract`（`OptionContract` 或 `None`）、`position_effect`（`open_close` 有值就用它，否则用原来的 BUY/SELL 推导）。
- 四种期权动作：BUY+OPEN（多头开仓）、SELL+CLOSE（多头平仓）、SELL+OPEN（空头开仓）、BUY+CLOSE（空头回补）。在线路上每一种都只是 BUY 或 SELL。开仓/平仓只存在于本地，也只在本地强制执行。
- 数量指合约张数，1 到 `MAX_CONTRACTS` = 100。现金影响 = 价格 x 数量 x 100。
- `max_notional` 名字不变。对 OPTION，它表示这张订单最多可以增加的已付权利金（BUY+OPEN）或有限风险金额（SELL+OPEN）。
- 当两个新字段取股票默认值时，`economics()` 和 `spec_id()` 略去它们，所以现有的 spec id 不变。对 OPTION 则包含它们，所以买入开仓和买入平仓是不同的订单。
- 新的静态错误码：`INVALID_INSTRUMENT_TYPE`、`INVALID_OPTION_SYMBOL`、`OPEN_CLOSE_REQUIRED`、`OPEN_CLOSE_NOT_ALLOWED`、`OPTION_ORDER_TYPE_NOT_AVAILABLE`、`OPTION_SESSION_RTH_ONLY`、`OPTION_PRICE_OFF_TICK`、`OPTION_TRIGGERS_NOT_AVAILABLE_YET`、`INDEX_OPTIONS_NOT_SUPPORTED`。

### 4.3 期权限额

`OptionPolicy` 是 `policy.py` 里的一个冻结 dataclass；它的字段见第 6 节。`StrategyPolicy` 增加 `options: OptionPolicy | None = None`。当它是 `None` 时 `to_dict()` 略去它，所以每一份现有限额文件的 `policy_id` 都不变。

### 4.4 账本（SQLite）

`intents` 不加列（`runtime.py:619` 和 `desk.py:468` 按位置插入）。品种信息放在 JSON 载荷里。

- 期权的 `intents.payload`：`{symbol:"SPY261130C475000", side, quantity, price, quote_at, broker_namespace, origin, ticket_id, instrument:"OPTION", effect, multiplier:100, underlying, expiry, right, strike, market:"US_OPTION", bid, ask, own_position_before, account_position_before, combo_id?, leg_index?}`。没有 `instrument` 就表示 EQUITY，所以不需要迁移。
- 适配器状态（`broker_states.payload`，schema 保持 1）：`intents[id].payload` 增加 `{instrument, effect, multiplier, market}`；`orders[id]` 增加 `instrument`、`effect`、`market`、`side_raw`；`executions[]` 增加 `instrument`、`multiplier`、`effect`。全部是可选的。

新表，每张都由拥有它的模块用 `CREATE TABLE IF NOT EXISTS` 创建（与 `desk.py:57` 相同的做法）：

| 表 | 列 | 含义 |
| --- | --- | --- |
| `option_contracts` | `symbol` PK、`underlying`、`expiry`、`right`、`strike`、`multiplier`、`standard_type`、`first_seen_at`、`chain_sha256` | 来自通过校验的期权链读取的不可变事实。之后出现不一致的行会阻断该合约。 |
| `option_events` | `id` PK、`at`、`account`、`symbol`、`kind`、`quantity`、`status`、`payload` | `kind` 是 `EXPIRED_WORTHLESS`、`EXERCISED`、`ASSIGNED`、`POSITION_DRIFT` 之一。`status` 是 `SUSPECTED` 或 `OPERATOR_CONFIRMED`。只追加。只有 `OPERATOR_CONFIRMED` 的行才调整归属。 |
| `collateral` | `id` PK、`account`、`short_symbol`、`kind` [`CASH`\|`SHARES`\|`LONG_OPTION`]、`amount_usd`、`cover_symbol`、`cover_quantity`、`intent_id`、`created_at`、`released_at` | 与空头开仓意图在同一个事务里写入（增量 7）。 |
| `combos` | `id` PK、`created_at`、`updated_at`、`spec`、`spec_sha256`、`status`、`reason`、`confirmed_at`、`context` | 增量 8。 |
| `combo_legs` | `combo_id`、`leg_index`、`client_id` UNIQUE、`spec`、`status`、PRIMARY KEY(`combo_id`, `leg_index`) | 增量 8。 |

### 4.5 归属（“它自己的持仓”）

- `owned(symbol)` = 本系统自己的成交的带符号合计（BUY +，SELL -）加上 `OPERATOR_CONFIRMED` 的 `option_events`。它是整数。只有期权合约才可能为负。
- 对一张期权合约，只有当账户里该确切代码的数量等于这个数时，这个数才有效。任何差异（一笔手工交易、一次未记录的到期或被指派）都会让该合约变成 `FOREIGN_MIXED`：这张合约上不发任何订单，给出一段直白的状态文字，由操作员处理。这是有意比股票更严。券商没有开仓/平仓标志，任何差异都会让一笔 BUY 或 SELL 的效果变得不明确。
- 手工持有的期权绝不触碰，绝不算作担保物，也绝不平掉。
- 因行权或被指派而到来的股票，在操作员确认该事件之前不算自有。

## 5 订单流程

顺序与现在完全一样，其中没有任何一处放松：

1. 票据或决策；
2. 检查；
3. 意图行以 `SUBMITTING` 提交到账本，审计记录为 `INTENT_COMMITTED_BEFORE_RPC`；
4. 适配器通过 `persist_state` 保存它自己的意图；
5. 重新检查时间、暂停、模式和报价时效；
6. 一个 CLI 进程，不经 shell，不重试；
7. 得到回执；或 `SUBMISSION_UNKNOWN`（进程已启动但结果不清楚：这会阻断所有发送，股票和期权都一样，直到按备注对账完成）；或 `NOT_SENT`（可以证明进程从未启动）。

### 5.1 白名单新增

每个变量都做模式检查。任何参数都不得以连字符开头。

行情数据（增量 2，只用行情权限的令牌）：

```text
("option","chain",<US.underlying>,"--start",<YYYY-MM-DD>,"--end",<YYYY-MM-DD>,"--filter-standard")
("snapshot",<US.option code>)
("quote",<US.underlying>)                      existing
```

期权链形状的确切写法以一次记录下来的真实调用为准（M1）。在 M4 之前，快照每次调用只带一个代码。

账户读取（增量 3，只用执行读取器；`paper-discover` 的五条命令不变）：

```text
("sim","position","--account",<id>,"--market","US_OPTION")
("sim","order","list","--account",<id>,"--market","US_OPTION")
("sim","order","max-qty",<US.option code>,"--account",<id>,"--market","US_OPTION","--type","limit","--price",<p>)
```

max-qty 是否接受 `--account` 是 M5。

写入（增量 3 离线，增量 4 真实）：

```text
17 args: ("sim","order","buy"|"sell",<US.option code>,<contracts 1..999>,"--account",<bound id>,"--market","US_OPTION","--type","limit","--price",<p, at most 2 decimals>,"--session","RTH","--text",<client_id>)
 8 args: ("sim","order","cancel",<order id>,"--account",<bound id>,"--market","US_OPTION")
```

按设计无法构造的：`sim order place`、`sim order modify`、`--type market`、`--session EXTENDED`、`sim order history`、任何分析类命令、任何其他市场取值。如果测量显示期权订单必须用 `--market US` 来列出或撤销，就把固定形状改成测到的样子。它绝不会变成自由参数。

### 5.2 适配器（`cli_paper_exec.py`）

**第 0 步，行为不变。** `FutuPaperAdapter._commit_and_send(client_id, payload, place_kwargs)` 就是现在 `veighna_bridge.py` 的第 673-701 行。`submit_limit` 调用它。在它之上再建任何东西之前，现有的每一个适配器测试都必须原样通过。

**新入口。** `CliPaperAdapter.submit_option_limit(*, client_id, symbol, side, effect, quantity, price, bid, ask, quote_at, as_of)`。

一切能事先知道的都在保存意图之前检查，失败时抛出 `NotSentError`：

- 期权已启用，并且该账户的期权验收记录存在；
- `expiry_managed_by_system` 为 True；
- `client_id` 符合它的模式；
- 合约能解析，并且在 `option_contracts` 里；
- 价格在期权价位网格上，并且能精确写出；
- 报价是新鲜的；
- 相同 `client_id` 但载荷不同的，拒绝；
- 没有其他自有订单在途（`veighna_bridge.py:660` 处的现有规则）；
- 没有结果未知的意图；
- 授权检查通过。

然后，令 p = `owned(symbol)`，并要求账户里该合约的数量等于 p（否则 `FOREIGN_MIXED`）：

| 动作 | 条件 |
| --- | --- |
| BUY + OPEN | p >= 0。真实现金（`max(0, balance - hold)`，绝不用购买力）>= 价格 x 100 x 数量 + 费用预留。 |
| SELL + CLOSE | p > 0 且 数量 <= p。 |
| SELL + OPEN | p <= 0。空头闸门记录存在。存在一条覆盖该数量的担保记录（增量 7；在此之前：`NotSentError` “not available yet”）。 |
| BUY + CLOSE | p < 0 且 数量 <= -p。现金足够（增量 7）。 |

一张订单绝不穿过零。写明的效果必须与 p 一致。不一致就是拒绝，不是悄悄改作别的解释。

**任何 OPEN 之前的参考性券商交叉核对**（只读的 max-qty 读取）。券商给出的该方向的数字必须覆盖下单数量：BUY+OPEN 用 `max_cash_buy_qty_round_lot`（绝不用融资字段），SELL+OPEN 用 `max_sell_short_qty`。数字再大也不授予任何权限。本地的拒绝绝不会被推翻。这项检查只有在 M5 固定了形状和单位之后才启用。

**备注。** 备注（`--text`）仍然是客户端编号，也是一行记录成为本系统自有的唯一途径。外来的期权订单和持仓只计数、不去动，与外来的股票行完全一样。

**对账。** 它读取资金、股票持仓、期权持仓、US 订单列表以及（如果 M6 显示需要）`US_OPTION` 订单列表。

- 期权意图的 `not_found_still_unknown` 要求期权列表读取成功。第二次读取失败会让适配器保持不可信。
- 如果一张订单同时出现在两个列表里，只有每个字段都相同时才去重；否则阻断。
- 自有的行按代码、归一化后的方向、数量、价格和类型与意图核对。不一致就是现在的“经济要素冲突”阻断。

**撤单。** 状态机不变（尝试次数，之后两次看到后 `RETRY_ALLOWED`，最多五次）。市场取自订单记录。

**存续期。** 不变。收盘作业撤销这个命名空间里每一个在途的意图，不论品种。

**重建。** `runtime.reconcile`（第 762 行）在重建丢失的适配器意图时复制期权的键。

### 5.3 网关（`paper_gateway.py`）

路线相同：runtime -> MainEngine -> BaseGateway -> 同一个适配器。期权请求是 `OrderRequest(symbol=contract symbol, exchange=SMART, direction LONG|SHORT for BUY|SELL, type LIMIT, offset OPEN|CLOSE, volume=contracts <= max_contracts, reference=client_id)`，extra 恰好为 `{quote_at, as_of, limit_price, instrument:"OPTION", bid, ask}`。`Offset.NONE` 保持股票路线。投影（第 250 行）在同一次改动里变为区分品种。

### 5.4 交易台（`desk.py`）

期权票据复用整个票据生命周期：`AWAITING_CONFIRMATION` -> `PENDING_SEND` -> `SENT`，确认后的时限，模式与账户绑定，当日有效，撤回的竞争规则，以及“这张订单已经有意图，绝不发送两次”。只支持 LIMIT。

### 5.5 模式

不变。

- `ALERT_ONLY` 只记录。
- `CONFIRM_BEFORE_SEND` 需要对代码生成的文字执行 `ticket-confirm`。文字写明标的、到期、行权价、方向（看涨或看跌）、合约张数、x100、BUY TO OPEN / SELL TO CLOSE / SELL TO OPEN / BUY TO CLOSE、限价、以美元计的权利金以及最坏情况。
- `AUTO_EXECUTE` 在没有人参与的情况下运行相同的检查。在 `AUTO_EXECUTE` 下空头开仓还另外需要一个明确的限额文件字段。

### 5.6 闸门

没有任何开关、环境变量或设置能打开其中任何一道。

- (a) 现有的股票验收记录。
- (b) `%LOCALAPPDATA%\TradingSystem\paper-acceptance-option.json`，只由 `paper-accept-option` 写入，由账户持有人运行，针对这个账户指纹。
- (c) 一份带期权部分的限额文件。
- (d) 对 SELL+OPEN，第三份记录，只由有人监督的空头验收写入，并且只在一次成交、一次卖出平仓和空头行的形状都各自被观察到之后。

## 6 风险规则

### 6.1 限额文件

`OptionPolicy` 没有任何默认值。每个字段都必须由使用者书写；否则限额无法建立，期权处于关闭状态。任何改动都会改变 `policy_id`。

| 字段 | 含义 |
| --- | --- |
| `allowed_underlyings` | 明确的名单。指数代码根无论如何都被代码拒绝。 |
| `penny_increment_underlyings` | 使用者声明可以按 0.01 步长报价的子集（只在 M9 之后设置）。其余一律用 3.00 以下 0.05、3.00 起 0.10。 |
| `max_contracts_per_order` | 最多为代码上限 100。 |
| `max_open_contracts` | 未平仓合约张数的限额。 |
| `max_working_orders` | 与股票共用：每张 OPEN 订单占一个名额。 |
| `max_premium_per_order` | 美元 = 价格 x 100 x 张数。 |
| `max_total_premium_at_risk` | 处于风险中的权利金总额。 |
| `min_days_to_expiry`、`max_days_to_expiry` | 开仓的到期天数窗口。 |
| `no_open_within_days_of_expiry` | 在到期行为测出之前必须 >= 1：到期日当天不开任何仓。 |
| `max_spread_fraction` | (卖价 - 买价) / 中间价。 |
| `min_bid` | 开仓的最低买价。 |
| `fee_reserve_per_contract` | 使用者自己给的数字，不是券商的费用报价。 |
| `short_modes` | 从 `CASH_SECURED_PUT`、`COVERED_CALL`、`VERTICAL_SPREAD` 中取的列表。必须由使用者书写。`[]` 表示不允许卖出开仓。 |
| `max_short_contracts` | 允许为 0。 |
| `max_defined_risk_per_position`、`max_total_defined_risk` | 有限风险的限额。 |
| `allowed_structures` | 多腿种类的列表。必须由使用者书写。`[]` 表示不允许多腿。 |
| `auto_short_open` | bool，只在 `AUTO_EXECUTE` 下读取。 |

有意不设任何字段来允许：裸卖看涨、没有全额现金担保也没有多头看跌保护的卖出看跌、卖出跨式或宽跨式，或净空头的比率价差。即使写了 `short_modes`，在增量 7 及其有人监督的闸门之前，SELL+OPEN 在代码里仍然拒绝。

### 6.2 写入意图之前适用的规则

交易台分支和适配器必须都通过。

1. **按效果设限。** 每一张 OPEN 都受限，不论方向。`policy.py:127` 不再对 SELL 提前返回。
2. **期权多头（BUY+OPEN）。** 最坏情况 = 限价 x 100 x 数量 + 费用预留。它必须 <= `max_premium_per_order` 且 <= 票据自己的 `max_notional`。之后处于风险中的权利金总额必须 <= `max_total_premium_at_risk`。真实美元现金必须足够。之后的现金必须 >= `cash_floor` x 权益（现有的现金下限规则，含义不变）。20% 的单一标的上限（`max_weight`）不适用于期权权利金；由权利金限额代替它。如实说明：“权益”是券商的 `total_asset`，模拟账户在其中如何给期权估值没有测过。
3. **平仓订单（SELL+CLOSE、BUY+CLOSE）** 绝不因数量或金额被拒，只因归属被拒。这就是现有规则“保护性离场永不设上限”。BUY+CLOSE 仍然需要真实现金。
4. **卖出开仓** 只允许以本地可证明的有限风险形式进行，并与意图在同一个事务里记入 `collateral`：
   - `CASH_SECURED_PUT`：从真实现金里预留 行权价 x 100 x 数量，在现金下限之外另算。收到的权利金不计入预留。已预留的现金对之后的每一项检查都不可见。
   - `COVERED_CALL`：本系统自己持有、已对账且未被预留的标的股票 >= 100 x 数量。这些股票随即被锁定：不能对它们卖出股票，也不能设股票止损（`COVERING_A_SHORT_CALL`）。手工持有的股票绝不算数。对动量策略管理的代码，以 `SHARES_MANAGED_BY_THE_STRATEGY` 拒绝，直到账户持有人另作决定。
   - `VERTICAL_SPREAD`：本系统持有一张已成交、已对账的多头合约，标的、方向（看涨或看跌）和到期相同，数量至少相同。最大亏损 = 行权价宽度 x 100 x 数量，在空头腿成交之前按贷方 = 0 计算。它必须 <= `max_defined_risk_per_position`。
   - 券商的 max-qty 答复只是第二道参考性检查。
5. **报价规则。** 买价和卖价都存在且为正；卖价 >= 买价；价差在 `max_spread_fraction` 之内；开仓时买价 >= `min_bid`；按行情提供方自己的时间，快照时间不超过 5 秒，沿用现有的 1 秒时钟偏差容许量。BUY 限价必须 <= 卖价向上取一个最小价位。SELL 限价必须 >= 买价向下取一个最小价位。K 线收盘价或最新成交价绝不作为参考。每个期权报价的合理性区间：标的自己的报价必须新鲜，并且期权中间价对看涨必须落在 [max(0, S-K) - 容差, S] 之内，对看跌必须落在 [max(0, K-S) - 容差, K] 之内。落在区间之外就是坏数据，什么也不发。
6. **形式。** 只用限价；只在 XNYS 常规时段（对交易到 16:15 的 ETF 期权也一样）；在价位网格上。价格绝不自动调整。
7. **到期防护。** 在 `no_open_within_days_of_expiry` 之内或在最小/最大窗口之外不允许 OPEN。
8. **归属。** 账户在该合约（以及任何用作担保物的东西）上的数量必须等于本系统持有的数量；否则 `FOREIGN_MIXED`，不下单。
9. **品种过滤。** 白名单上的股票或 ETF 标的；`STANDARD`；合约乘数 100；出现在当天一次通过校验的期权链读取里；不是指数代码根。
10. **不变的全局规则。** 本系统同一时间只有一张在途订单。结果未知的提交阻断一切。暂停只阻止新订单。不自动清仓任何东西。敞口合计在每次发送时从账本重新计算，绝不缓存。

### 6.3 只做提示

这些内容写在确认文字、状态和每日报告里。系统无法强制执行它们。

- 平仓订单可能在到期前无法成交。
- 美式期权空头可能在任何一天被提前指派（没有分红日历）。
- 钉住风险（pin risk）和盘后行权。
- 只建了一半的多腿。
- 模拟账户所模拟的保证金、强平、行权或结算，不论是什么样，都可能与真实账户不同。
- 不使用希腊值或隐含波动率，所以风险按结构取最坏情况。

## 7 到期、行权和被指派

模拟账户里关于到期、行权或被指派的任何行为都没有测过。本设计不依赖任何答案，也绝不悄悄推断。

1. **回避。** 到期日当天或临近到期不开任何仓（`no_open_within_days_of_expiry` >= 1）。合约到期日来自期权链的行（`strike_time`），并且必须等于代码里的 YYMMDD；否则该合约不可交易。
2. **报警，不行动。** 持有的合约进入防护窗口后，状态、票据和每日收盘报告都会用直白的话说明：“<contract> expires in N trading days and is still held: close it with a ticket, or accept exercise/expiry”。系统不会自己平掉它。“绝不自动清仓任何东西”保持不变，`runtime.py:129-131` 继续拒绝 `flatten_before_close`。自动的到期前平仓（先买回空头，再卖出多头，用可立即成交的限价并做有上限的改价）是一个已命名的未来选项。它需要账户持有人对该规则给出明确的例外，不在下面任何一个增量里。在账户持有人回答之前，SELL+OPEN 继续拒绝，因为带过到期的空头，正是账户持有人不在时报警无法处理的情形。
3. **检测。** 每次对账都按每张合约和每只标的股票，把账户的数量与本系统持有的数量比较。系统自有的空头在每一轮监控里都检查，不只在到期时（提前指派）。
   - 期权行在其到期日之后消失或减少，而股票不变 -> 候选 `EXPIRED_WORTHLESS`。
   - 期权行消失或减少，而标的股票按相应方向变化了 +/-100 x n -> 候选 `EXERCISED`（多头）或 `ASSIGNED`（空头）。
   - 其他任何情况 -> `POSITION_DRIFT`。

   每一种情况下，都先写入一条状态为 `SUSPECTED` 的 `option_events` 行，并阻断该标的上新的期权订单。其他标的和股票平仓不受阻断。分类是 `option_lifecycle.py` 里的纯代码。
4. **处理** 是操作员在查看 App 之后做出的声明，仿照现有的 `resolve-missing`：`resolve-option-event <event_id> --as expired|exercised|assigned`。它不向券商发送任何东西，前后都有审计。它把事件置为 `OPERATOR_CONFIRMED`，调整 `owned(contract)` 并释放担保记录。对 `EXERCISED`/`ASSIGNED`，它记录一笔合成的股票成交（来源 `option_exercise_or_assignment`，价格为行权价），这样交付进来的股票成为系统自有，或者交付出去的股票不再算自有。如果股票变化不能精确对上（账户持有人还手工交易了这只股票），就只能确认期权这一腿，股票保持外来。由此产生的负的股票持仓绝不接管也绝不交易：它会阻断并报警。自动分类未实现。只有在一次有人监督的观察显示模拟账户的行为没有歧义之后，才可以逐种情况加入。
5. **零买价。** 临近到期、买价为零的期权多头卖不出去。它被记录为“left to expire, worth nothing at last quote”。不构造 0.00 的订单。
6. **空头（从增量 7 起）。** 空头存在期间，担保物（现金、股票或多头腿）不得释放或卖出。空头腿被指派的垂直价差不再是垂直价差：该组合进入 `NEEDS_OPERATOR`，并直白说明现在持有什么。
7. **非到期日的日终。** 不变的收盘作业撤销自有的未成交订单（股票和期权），让票据过期，并写报告。期权持仓持有过夜。报告增加一节，列出未平仓的期权持仓，带到期剩余天数、多/空和担保物。
8. **指数期权**（现金结算、欧式）不在范围之内，由代码根名单拒绝。

## 8 多腿订单

**默认拒绝。** 除非 `OptionPolicy.allowed_structures` 写明了该结构，否则任何多腿都无法记录，而且在增量 8 之前这条代码路径并不存在。

模拟接口没有组合订单。因此一个结构就是建在普通单腿限价意图之上的一个小状态机。只有一条不变量：任何时刻账户都不得持有由本系统造成的无担保空头。

**模型。** 一个新的纯模块 `trading_system/combos.py`（它导入 `orders`）：`ComboSpec(combo_id, structure, action OPEN|CLOSE, legs[{contract or stock, side, open_close, ratio}], quantity, net_limit, max_loss, on_leg_miss)`。

- v1 的结构：`VERTICAL_DEBIT`、`VERTICAL_CREDIT`、`STRADDLE_LONG`、`STRANGLE_LONG`、`IRON_CONDOR`（两个贷方垂直价差）、`COVERED_CALL`、`PROTECTIVE_PUT`、`COLLAR`。
- 构造时即拒绝：任何不是 1 的比率；同一方向（看涨或看跌）上空头多于作担保的多头；混合标的；日历价差和对角价差（跨到期的担保）；卖出跨式或宽跨式。

**各腿的顺序** 由代码固定，绝不由使用者决定。

- OPEN：每一条多头（保护性）腿在先。空头腿只有在为它作担保的多头腿在一次可信的对账里为 `FILLED_ALL` 之后才发送，并且担保记录与空头腿的意图在同一个事务里写入。
- CLOSE：每一条空头腿先买回。只有确认空头为零（账本和账户）之后才卖出多头。绝不为了“脱身”而卖掉担保物。
- `IRON_CONDOR` = 先看跌垂直价差，再看涨垂直价差，各自按上述顺序。

**每一条腿** 都是一个普通意图。`client_id = 'L' + sha256(combo_id:leg_index:phase:attempt)[:40]`，所以重启绝不会为某条腿产生第二张订单。来源是 `PLAN`。载荷带 `combo_id` 和 `leg_index`。它先记账，使用相同的对账和相同的收盘撤单。现有的单一在途订单规则迫使各腿串行。

**不追价的定价。** 第 1 腿的发送价格不差于盘口最优价。它以 p1 成交后，第 2 腿的限价由 `net_limit` 和 p1 推出，按对系统不利的方向取整到最小价位。如果在组合的时限或收盘窗口之前市场没有给出这个价格，第 2 腿不改价。该组合变为 `INCOMPLETE_HOLDING`，附带的文字大意是：现在只持有多头腿；最大亏损是已付的权利金；价差没有完成。补完或拆除是一张新的、单独确认的票据。决定：v1 里没有自动的 UNWIND，因为以可立即成交的限价卖掉已成交的腿，属于现行规则禁止的一类自动清仓。它被列为要问账户持有人的问题。只建了一半的组合第二天不会继续。

**部分成交。** 第 k+1 腿的数量按第 k 腿的已成交数量确定，在第 k 腿撤销或完成之后。空头绝不会多于作担保的多头。

**任何一腿结果未知** -> 组合 `SUBMISSION_UNKNOWN`，全局阻断，在对账完成之前不再发后面的腿。

**确认。** 整个组合确认一次（`combo-confirm <id>`）。文字是确定性的，只由字段生成。它像票据一样绑定到 `spec_sha256` 以及模式/环境/账户，并且只在同一个交易日有效。文字按顺序写明每一条腿、最差的净价、最大亏损（空头成交之前按全宽计），并用文字说明该结构不是原子的，可能以只建了一半告终。每一条腿在自己发送时仍然要通过每一项发送前检查。

**状态。** `AWAITING_CONFIRMATION` -> `WORKING_LEG_n` -> `COMPLETE`。旁路出口：`ABORTED_NOTHING_FILLED`、`INCOMPLETE_HOLDING`、`SUBMISSION_UNKNOWN`、`NEEDS_OPERATOR`、`EXPIRED`、`SUPERSEDED`。

**如实说明的局限。** 没有原子成交，也没有保证的净价。一个四条腿的铁鹰需要四轮成交，可能最后只是一个垂直价差。那个结果是有限风险的，会被报告出来，不会被隐藏。

## 9 行情数据

### 9.1 读取器（增量 2）

`cli_marketdata.py` 里的一个新类 `_OptionQuoteReader`，有它自己的白名单（第 5.1 节），令牌规则与现在相同：只要行情权限。任何交易或账户范围都在进程启动之前被拒绝。

**`read_option_chain(underlying, start, end, runtime_dir)`** 返回通过校验的行。

- 实测的行字段：`code`、`expiration_cycle`、`lot_size`、`name`、`option_standard_type`、`option_type`、`stock_owner`、`strike_price`、`strike_time`。
- 每一行都必须满足：代码能用 `parse_option_symbol` 解析（已建成的是 `OptionContract.parse` / `from_chain_row`），并与 `strike_price`、`strike_time`、`option_type` 和 `stock_owner` 一致；`lot_size == 100`；`option_standard_type == 'STANDARD'`。
- 有一行不一致，整次读取就失败。没有不完整的期权链。
- 结果存为一个带 sha256 的不可变快照文件，与现在的 K 线一样。被接受的行插入 `option_contracts`。
- 始终请求一个窄的到期窗口。SPY 30 天 4394 行可能接近 `MAX_OUTPUT_BYTES` = 2 MiB（`cli_paper_read.py:30`）。应当缩小窗口，而不是提高上限。

**`read_option_quotes(codes, as_of, runtime_dir)`** 按每个代码返回 `{bid, ask, bid_size, ask_size, last, timestamp (update_time), multiplier, strike, right, observed_at, provenance}`。

- 实测的 `snapshot_list[0]` 字段：`bid_price`、`ask_price`、`bid_vol`、`ask_vol`、`last_price`、`update_time`（Unix 毫秒）、`option_contract_multiplier`、`option_strike_price`、`option_type`、`option_open_interest`。
- 每次读取的交叉核对：`option_contract_multiplier == 100`；行权价和类型等于解析出的代码。
- 拒绝的情形，每种有它自己的静态代码：买价/卖价缺失或非正；卖价 < 买价；`update_time` 在常规时段之外；到达时的时效在 [-1 秒, 5 秒) 之外；标的报价不新鲜；中间价在合理性区间之外。
- 在 M4 之前每次调用一个代码。

`runtime.option_quote_provider(codes, as_of)` 是交易台使用的可调用对象。股票的 `quote_provider` 和 `marketdata._symbols` 不动。

**`option-check`** 是一条新的只读命令，类似 `market-check`：`option-check --underlying SPY --start <date> --end <date> [--contract <code>]`。它打印计数、找到的到期日、通过校验的行、`option_standard_type` / `lot_size` 的不同取值、响应字节数，以及针对一张合约的快照字段种类和报价时效。它不访问账户，不下单，不写账本意图。它也是用来记录未测形状的工具。

### 9.2 如实说明的局限

- **新鲜度。** 股票规则判断的是最新成交时间；大多数期权合约很少成交。本设计判断快照的 `update_time`。该字段是在买卖价变动时变动，还是只在成交时变动，没有测过（形状是在星期六看到的）。如果它只在成交时变动，冷清合约上的订单就直接被阻断；规则不放松。任何替代办法（新鲜的标的报价，加上按到达时间 5 秒以内的一次买卖价读取）都要由账户持有人决定。
- **这个登录下期权报价是实时还是延时**：没有测过。延时行情会表现为持续的过期，并阻断订单。
- **报价或快照里没有希腊值或隐含波动率。** 合约只按到期窗口和行权价距标的的距离来选。`option-data`、`option-iv-smile`、`option-strategy-analysis` 和 `option-zero-dte-contract` 在形状被记录之前都不进白名单。Delta 规则会被拒绝，不做近似。
- **价位网格。** 模拟账户强制执行的网格没有测过，测到的数据里也没有 0.01 报价计划的名单。所以才采用代码里的保守网格加使用者书写的 0.01 报价名单。
- **不采集期权 K 线。** 五分钟 K 线流程仍然只有股票。没有历史期权链，所以本系统里没有期权回测。
- **吞吐。** 每一次报价都是一个单独的 CLI 进程加一次授权检查。每条腿的快照、两个市场的列表和 max-qty 都会拉长每一轮。预计临近收盘时 `NOT_SENT` 结果会更多，这是设计使然。

## 10 策略

共有三层，按这个顺序建。策略逻辑绝不直接与券商通信。

**A. 单腿票据（增量 5 和 7）。** 买入看涨和买入看跌（BUY+OPEN、SELL+CLOSE）。空头闸门打开之后的备兑看涨和现金担保卖沽（SELL+OPEN、BUY+CLOSE）。示例：

```text
ticket --instrument OPTION --symbol SPY261130C475000 --side BUY --open-close OPEN --quantity 1 --type LIMIT --limit-price 2.35 --max-notional 300
```

**B. 结构（增量 8，`combos.py`）。** 借方和贷方垂直价差、买入跨式和宽跨式、铁鹰、保护性看跌、领口，以及作为股票+期权配对的备兑看涨。每一种都有代码算出的最大亏损和固定的各腿顺序。命令：`combo`、`combo-confirm`、`combo-cancel`、`combos`。不提供：裸卖看涨或看跌、卖出跨式或宽跨式、比率价差和反向比率价差、日历价差和对角价差、任何指数期权上的东西、0DTE。

**C. 规则策略（增量 10）。** 与 Signal v1 分开：`specs/option_signal.schema.json`（`'urn:trading-system:option-signal:1'`）和 `option_signals.OptionDecision`。

- 字段：`strategy_id`、`strategy_version`、`decision_id`（稳定内容的哈希）、`underlying`、`bar_end`、`available_at`、`decision_at`、`expires_at`、`data_sha256`、`chain_sha256`、`structure`、`action` `OPEN|CLOSE|NONE`、以选择规则表示的各腿、受限额约束的单位数，以及一个声称的 `max_loss_usd`。执行器重新计算最大亏损；不一致就拒绝。时间规则与 Signal v1 相同。
- 各腿的选择规则：方向（看涨或看跌）；到期规则“第一个 >= N 天的到期日”；行权价规则“最接近 现价 x (1 +/- k) 的行权价”或“虚值 n 档”。
- 约定：一个纯函数 `decide(context) -> OptionDecision | None`。上下文是已完成的标的 K 线、通过校验的期权链、当前的期权报价、本系统自己的期权持仓，以及 `OptionPolicy`。
- 一个纯选择器根据已存的期权链快照把规则解析成合约，平局时用确定性的规则决定。结果冻结进组合或票据，在发送时只重新校验，绝不重新选择。
- 运行时把决策变成来源为 `SIGNAL` 的组合或单张票据，在同样的三种模式下通过同一条路径发送。发送时重新检查风险。决策是目标，绝不是授权。在旧 `policy_id` 下做出的决策绝不在新的之下发送。
- 策略注册表只在这里取代写死的 `STRATEGY_ID` 检查（`runtime.py:127`）。`rth_momentum6` 保持它的 id、版本哈希和行为。
- 候选策略，只作为这个约定的例子列出，不是业绩声明：由现有 `rth_momentum6` 得分驱动的“动量买入看涨”或借方垂直价差；备兑看涨叠加；在使用者设定的折价处入场的现金担保卖沽；保护性看跌。选哪一个作为第一个策略由账户持有人决定。

**D. 期权止损（增量 9）。** 触发来源是标的的最新价（“如果 SPY 成交价低于 580 就平掉这张看涨”），复用已经验证过的股票触发路径。子单是在触发时由期权的买卖价构造的期权 LIMIT，绝不是市价单。以期权自身买卖价为触发来源，只有在 M2 支持一条新鲜度规则之后才启用。

**E. 不建的。** 裸卖或风险无上限的空头、0DTE、指数期权、Delta 对冲、任何需要希腊值的东西、期权回测、LIVE。Alpha Lab 的期权研究（GEX、max pain）在那个项目自己的规则里标为 `execution_eligible=false`，没有接到这个执行器上。

## 11 现有代码里只针对股票的假设

这次审查完整读了 `orders.py`、`policy.py` 和 `cli_paper_exec.py`，以及 `veighna_bridge.py`、`paper_gateway.py`、`desk.py`、`runtime.py`、`cli_marketdata.py`、`cli_paper_read.py`、`signals.py`、`triggers.py`、`cli.py`、`specs/signal.schema.json` 和 `tests/test_space_demo.py` 中被引用的范围。行号是 2026-11-28 的代码的行号。`trading_system/` 下的文件不写文件夹名。

标 † 的行已按决定 1（合约模型放在 `options.py`）调整；这与合并设计不同。

| 文件 | 行 | 它假设了什么 | 改动 |
| --- | --- | --- | --- |
| `orders.py` | 13 | 模块约定文字：“Long only: BUY opens, SELL closes. Whole shares. DAY only”。 | 改写：股票不变；期权带明确的 `open_close`，数量指合约张数。 |
| `orders.py` | 31 | `MAX_QUANTITY = 10_000` 和 `MAX_NOTIONAL = 1,000,000`（第 32 行）是按股数量级定的上限；10,000 张合约相当于 1,000,000 股的敞口。 | 增加 `MAX_CONTRACTS = 100`，作为 OPTION 订单规格单独的代码硬上限，与限额文件无关。 |
| `orders.py` † | 39 | `_SYMBOL = [A-Z][A-Z0-9]{0,9}(?:[.-][A-Z0-9]{1,2})?`：可选后缀之前最多 10 个字符，所以期权代码（>= 11 个字符，没有点）只是因为长度才被拒绝。同一个正则被复制到 `policy.py:32`、`veighna_bridge.py:32`、`signals.py:29`、`cli_paper_exec.py:62`、`cli_marketdata.py:43`、`cli_paper_read.py:32`。 | 各处都保留它作为 EQUITY 模式。期权模式按 `instrument_type` 选用。合并设计曾把 `_OPTION_SYMBOL = ([A-Z]{1,6})([0-9]{6})([CP])([1-9][0-9]{2,7})` 加进 `orders.py`；该模式现在放在 `options.py`（`OptionContract.parse`）。测试两种模式绝不可能同时匹配。 |
| `orders.py` | 65 | `tick_size()`：美股规则（1 美元及以上 0.01，否则 0.0001）；`parse_price`（第 78 行）对每个价格都用它。 | 股票保留。增加 `option_tick_size(price, penny)`：penny -> 0.01；否则 3.00 以下 0.05、3.00 起 0.10。`parse_price` 接收最小价位函数。 |
| `orders.py` | 111 | `quantity` 是 1..`MAX_QUANTITY` 的整数，没有单位（按惯例是股）。 | 对 OPTION：合约张数，1..`MAX_CONTRACTS`；只读属性 `multiplier`（1 或 100）。 |
| `orders.py` | 153 | 只对 BUY 设上限：`if self.side == "BUY": ... known * self.quantity > cap`（第 149-156 行，注释“A SELL only closes a position, so it is never capped”）；没有合约乘数。 | 对每一张 OPEN（任一方向）用 价格 x 数量 x 合约乘数 设上限；只有 CLOSE 不设上限。对 SELL+OPEN，被设上限的数字是在 `OptionPolicy` 里检查的有限风险金额。 |
| `orders.py` | 157 | RTH 内允许 MARKET；STOP/TRAILING_STOP 隐含一张 MARKET 子单（第 157-162 行）。 | 对 OPTION：在最初几个增量里 `order_type` 必须是 LIMIT、时段必须是 RTH（`OPTION_ORDER_TYPE_NOT_AVAILABLE`、`OPTION_SESSION_RTH_ONLY`）。 |
| `orders.py` | 165 | `position_effect` 属性由 BUY 推出 OPEN、由 SELL 推出 CLOSE。 | 新字段 `open_close: str \| None = None`。有值时属性返回它，否则用原来的推导。OPTION 必填，EQUITY 禁用。 |
| `orders.py` | 177 | `economics()`/`spec_id()`（第 177-193 行）遍历 dataclass 的每个字段，所以任何新字段都会改变每一个现有的 spec_id。 | 当 `instrument_type` 和 `open_close` 取股票默认值时跳过它们；用基准测试确认现有股票 spec_id 逐字节一致。 |
| `orders.py` | 195 | `check_notional()`：worst * quantity，只对 BUY（第 202-205 行）。 | worst * quantity * multiplier；当 `position_effect` 为 OPEN 且方向为 BUY 时适用；SELL+OPEN 由 `OptionPolicy` 检查。 |
| `orders.py` | 207 | `describe()`：方向、不带单位的数量、代码；没有单位，没有合约条款，没有开仓/平仓。 | 对 OPTION 追加标的、到期、行权价、方向（看涨或看跌）、“x100”、“TO OPEN”/“TO CLOSE”和最坏情况美元金额。股票文字保持逐字节一致。 |
| `triggers.py` | 59 | `_on_tick` 按股票最小价位对触发价位取整；`evaluate()`（第 100 行）取订单自身代码的一个最新成交价，`MAX_QUOTE_AGE_SECONDS = 5`（第 26 行）。 | 在增量 9 之前不变；期权票据以 `OPTION_TRIGGERS_NOT_AVAILABLE_YET` 拒绝触发类型。 |
| `triggers.py` | 81 | `child_order()` 只复制 symbol/side/quantity/max_notional（第 86 行），并为 STOP/TRAILING_STOP 构造 MARKET 子单（第 89 行）。 | 在增量 9：复制 `instrument_type`，强制 `open_close=CLOSE`（止损绝不开仓），期权子单一律是 LIMIT。 |
| `policy.py` | 32 | `_REPORT_SYMBOL` 只接受股票代码（在第 196 行使用）；报告文字写死了 '股'（第 209 行）。 | 两种模式都接受；该行增加一个可选的单位（默认 '股'，'张合约'）和一个可读的合约名称。 |
| `policy.py` | 55 | `order_quantity` = “How many shares the strategy holds when it is in”；`max_quantity_per_order` / `max_notional_per_order` 是按股的限额。 | 股票不变。期权限额放在单独的 `OptionPolicy` 块里。 |
| `policy.py` | 81 | `allow_short=True` 抛出 `SHORT_SELLING_NOT_IMPLEMENTED`（第 81-83 行）。 | 原样保留：它是股票卖空的开关。期权空头开仓只由 `OptionPolicy.short_modes` 管。 |
| `policy.py` | 127 | `check_order()`：`if spec.side == "SELL": return spec` - 每一笔 SELL 都跳过临近收盘、数量、名义金额和在途订单的限额（第 129-138 行）。 | 最危险的一行。按 `spec.position_effect` 分支：CLOSE 提前返回，OPEN（任一方向）受限。股票行为完全相同，因为股票的 SELL 永远是 CLOSE。在增量 1 落地，带它自己的测试。 |
| `policy.py` | 163 | `stop_child_order()` 按股票最小价位取整，并在触发价位周围用一个 bps 区间。 | 在增量 9 之前不变；之后期权子单使用期权最小价位和一个绝对值区间（0.30 权利金的若干 bps 还不到一个最小价位）。 |
| `veighna_bridge.py` | 55 | `_symbol()`：“Only uppercase US stock/ETF ticker symbols are accepted”（正则在第 32 行）；由运行时、网关和适配器共用。 | 保留。增加只在期权路径上使用的 `_instrument_symbol(value, instrument)`。 |
| `veighna_bridge.py` | 608 | 结果未知意图的匹配要求行的 code == 'US.'+payload['symbol']，以及方向、数量、价格；`process_order_snapshot` 在第 725 行重复了代码检查。 | 如果期权行的 code 是 'US.'+合约代码，就原样可用；期权订单行是否带这个确切的代码要靠测量。期权意图只能绑定到实测存放期权订单的那个列表里的行。 |
| `veighna_bridge.py` | 643 | `submit_limit`：股票代码、整数数量、价格 >= 0.01；“short selling is not supported”（645）；载荷恰好是 {symbol, side, quantity, price}（646）。 | 股票路径不变。把第 673-701 行（保存意图、RPC、结果未知的处理、绑定订单）提取成 `_commit_and_send(client_id, payload, place_kwargs)`，行为不变；期权入口复用它。 |
| `veighna_bridge.py` | 658 | 预算检查 `side == "BUY" and quantity*price > max_order_notional`：只对 BUY，没有合约乘数；现金检查 quantity*price 在 665。 | 股票路径不变；期权路径使用 quantity*price*100，并适用于每一张 OPEN。 |
| `veighna_bridge.py` | 660 | 任何未到终态的自有订单都会阻断新的提交（单一在途订单）。 | 保留。顺序多腿就建在它之上。 |
| `veighna_bridge.py` | 668 | SELL 要求恰好有一行 'US.'+symbol 的持仓且 `can_sell_qty` >= 数量（“no short sale is permitted”，第 668-672 行）。 | 股票路径不变。期权路径：按方向+效果分四种情况（第 5.2 节）。 |
| `veighna_bridge.py` | 737 | 名义金额 = quantity*average，没有合约乘数；推导出的成交行只带 symbol/side/quantity/price（747-751）。 | 把品种、合约乘数和效果从订单记录复制到期权成交上；每单位价格保持回报的原样；现金影响 = 数量 x 价格 x 合约乘数（`avg_fill_price` 的单位没有测过）。 |
| `veighna_bridge.py` | 809 | `restore_state` 拒绝任何 schema != 1 的状态（导出在 803）；`paper_gateway.py:193` 也一样。 | 保持 schema 1；期权新增的全部是可选键。不做状态迁移。 |
| `cli_paper_exec.py` | 62 | `_CODE` 只允许 US.<stock ticker>；`_QUANTITY` 最大 99,999（63）；`_PRICE` 最多 4 位小数（64）。 | 增加 `_OPTION_CODE = US\.[A-Z]{1,6}[0-9]{6}[CP][1-9][0-9]{2,7}`、`_CONTRACTS = [1-9][0-9]{0,2}`、`_OPTION_PRICE = [0-9]{1,5}(\.[0-9]{1,2})?`。 |
| `cli_paper_exec.py` | 86 | 一份验收记录（`paper-acceptance.json`，schema 1，在 120-124 检查）打开整个工厂；`ACCEPTANCE_SYMBOLS` 和验收订单是一笔 1 股、1.00 美元的股票买单（143、771）。 | 不变。期权需要一个单独的文件 `paper-acceptance-option.json`，只由 `paper-accept-option` 写入；空头开仓需要第三份记录。股票记录绝不启用期权。 |
| `cli_paper_exec.py` | 164 | `wire_price()` 用股票价格规则校验（`rest_paper._price`，最小 0.0001），所以对 1 美元以下的期权，不足一美分的步长会通过。 | 期权路径在保存任何意图之前用 `option_tick_size` 和 `_OPTION_PRICE` 校验。 |
| `cli_paper_exec.py` | 184 | `_ExecReader._permitted`：写入形状固定为尾部（'--account', id, '--market', 'US'），buy/sell 为 17 个参数，cancel 为 8 个，代码由 `_CODE` 匹配。 | 恰好再增加两个形状，带 '--market','US_OPTION' 和 `_OPTION_CODE`/`_CONTRACTS`/`_OPTION_PRICE`。modify、place、--type market、EXTENDED、history 仍然无法构造。 |
| `cli_paper_exec.py` | 263 | `position_list_query` 只读 '--market US'，并丢弃每一个不是普通股票多头的行（qty >= 0，pstn_type 属于 (None, 0)，股票代码），计入 `ignored_positions`（第 268-282 行）。 | 不变。增加一个单独的 `option_position_list_query()`；本系统交易过的合约如果出现无法解析的行，会阻断，而不是被忽略。 |
| `cli_paper_exec.py` | 300 | `order_row`：代码必须通过股票的 `_symbol()`；side 整数必须是 1 或 2；order_type 为 1 或 3（第 300-305 行）。 | 代码按品种模式判断。卖出开仓 / 买入平仓的 side 代码没有测过（`paper_oauth_read.py:53` 知道 3=SELL_SHORT、4=BUY_TO_COVER）：测出之前，自有行上未知的 side 像现在一样继续阻断；保留 `side_raw`。 |
| `cli_paper_exec.py` | 328 | `order_list_query` 只读 'sim order list --market US'。 | 启用期权时也读 '--market US_OPTION'，除非测量显示 US 列表已经包含期权订单；只有在每一个相关列表都读取成功之后才可以宣布“未找到”。 |
| `cli_paper_exec.py` | 363 | `place_order` 构造 'sim order buy\|sell <code> <qty> ... --market US --type limit --price p --session RTH --text remark'。 | 市场按品种选择（US 或 US_OPTION）；其他都不变。 |
| `cli_paper_exec.py` | 379 | 撤单一律带 '--market US' 发送。 | 使用订单记录上记下的市场。期权撤单需要哪个取值没有测过；只把测到的那个加入白名单。 |
| `cli_paper_exec.py` | 439 | `owned_quantity()`：自有成交的合计，BUY +、SELL -，按代码，假定 >= 0；类的文档字符串（410）“Whole shares, long only”。 | 公式不变，加上 `option_events` 的调整；对期权合约，结果可以为负（系统自有的空头）。 |
| `cli_paper_exec.py` | 461 | 超过 `owned_quantity` 的 SELL 被拒绝（“manual positions are never sold”）。 | 股票不变。期权：SELL+CLOSE <= owned；BUY+CLOSE <= -owned；任何期权订单都要求账户在该合约上的数量 == owned。 |
| `cli_paper_exec.py` | 567 | 当行的 trd_side/qty/order_type/price 与意图不同时，`process_order_snapshot` 判为冲突（567-573）。 | 保留；比较归一化后的 BUY/SELL，这样一旦那个代码被测出，SELL_SHORT 行就能匹配 SELL 意图。 |
| `cli_paper_read.py` | 63 | `_allowed()`：五条读取命令；持仓和订单列表只带 ('--market','US')（第 69 行）。`MAX_OUTPUT_BYTES` = 2 MiB（第 30 行）。 | `paper-discover` 不变。执行读取器自己的 `_permitted` 另外允许带 US_OPTION 的同样两种读取，以及确切的 max-qty 读取形状。 |
| `cli_paper_read.py` | 33 | `_OPTION = (?:US\.)?[A-Z][A-Z0-9.]{0,63}` 是一个宽松的占位模式。 | 把用到它的地方换成严格的期权模式；发现命令的输出增加期权行、空头行和无法解析行的计数。 |
| `cli_marketdata.py` | 43 | `_CODE` 只有股票；`_QuoteReader._permitted`（52-59）只允许 'auth status'、5 分钟 K 线和股票代码的报价。 | 新的 `_OptionQuoteReader`，带它自己的白名单：针对已校验代码的确切 'option chain' 和 'snapshot' 形状。 |
| `cli_marketdata.py` | 265 | 报价 = 最新成交：`data_time` 必须在 RTH 之内且不超过 5 秒（269、276）；buy_price = sell_price = last，bid/ask 为 None（281-282）。 | 股票路径不变。新的 `read_option_quotes()` 返回买价、卖价、数量和快照的 `update_time`；买入的参考是卖价，卖出的参考是买价，绝不用最新价。 |
| `paper_gateway.py` | 44 | `max_shares` 1..10,000，“whole number of shares”；>1 只在 CLI 后端（47-53）。 | 增加 `max_contracts=0`（0 = 期权关闭；>0 只用于 `CLI_sim_trade`，并且只在期权验收记录存在时）。 |
| `paper_gateway.py` | 136 | `send_order` 只接受 SMART + LIMIT + `Offset.NONE` + volume <= max_shares，extra 键恰好为 {quote_at, as_of, limit_price}，然后用 `_symbol` 调 `adapter.submit_limit`（136-151）；`submit_limit`（201-212）最低价格 0.01。 | 第二种被接受的形状：`Offset.OPEN` 或 `CLOSE`，extra 键恰好为 {quote_at, as_of, limit_price, instrument, bid, ask}，volume <= max_contracts，路由到 `adapter.submit_option_limit`。`Offset.NONE` 保持现在的路线；混合的形状被拒绝。 |
| `paper_gateway.py` | 250 | `_projection_plan` 用股票的 `_symbol()` 归一化每一个持久化的意图，否则抛出异常，这会置 `projection_failed` 并阻断所有订单。 | 按 `payload.get('instrument','EQUITY')` 选择代码检查并带上效果；必须与适配器写入路径在同一次改动里交付，否则第一个期权意图就会冻结系统。 |
| `desk.py` | 45 | `_SPEC_FIELDS`：票据字段里没有品种或开仓/平仓。 | 增加 `instrument_type` 和 `open_close`（可选；缺失 = 股票，所以已存的票据仍能加载）。 |
| `desk.py` | 110 | 票据数量按股数对照 `max_quantity_per_order` 检查；对策略管理的代码 BUY 被拒绝，SELL 一律允许（113-116）。 | 期权票据使用 `OptionPolicy.max_contracts_per_order`；受管理代码的规则按效果 OPEN 判断。 |
| `desk.py` | 225 | `_working_buys` 只把 side == BUY 算作新敞口（227-229，在 426 再次使用）。 | 按持仓效果 OPEN 计数，这样卖出开仓会占一个在途订单名额。 |
| `desk.py` | 297 | `_quote()`：从 `rt.quote_provider` 取一个股票代码的最新成交价。 | 对期权订单规格调用 `rt.option_quote_provider`；BUY 的参考是卖价，SELL 的参考是买价。 |
| `desk.py` | 446 | SELL 限于 `adapter.owned_quantity(symbol)`（446-450）；BUY 现金检查 limit * quantity（452-455）；限价低于 0.01 被拒绝（430）。 | 按效果做归属检查；现金和担保检查带合约乘数；BUY+CLOSE 也需要现金。 |
| `desk.py` | 458 | 意图的经济要素：只有 symbol、side、quantity、price、quote_at、namespace、origin、ticket_id；按位置的 `INSERT INTO intents` 在 468。 | 对期权，在 JSON 载荷里增加 instrument、effect、multiplier、underlying、expiry、right、strike、market、bid、ask。不加新列。 |
| `runtime.py` | 80 | `max_weight` 0.2、`cash_floor` 0.2、`max_order_notional` <= 1000 都按股票组合的数字校验（80-82、111-113）；代码是 1..12 个股票代码（104-107）。 | 股票策略不变。期权绝不使用 `max_weight`；现金下限在扣除已付权利金和已预留担保之后原样沿用。 |
| `runtime.py` | 127 | 限额文件必须针对 `STRATEGY_ID` 'rth_momentum6'（第 33 行）；`flatten_before_close` 被拒绝（129-131）；`order_quantity` 是股数。 | 在增量 10 之前不变，增量 10 用注册表取代 id 检查；除非账户持有人批准到期例外，否则对清仓的拒绝保持不变。 |
| `runtime.py` | 524 | 信号检查：`target_quantity` 必须等于 `int(target_weight > 0)`。 | 不变；期权决策绝不经过 `_dispatch`。 |
| `runtime.py` | 542 | 归属 = 按配置的每个代码，从成交算出的净买入股数（542-550）；持仓查找 'US.'+symbol，以及“only known whole-share long positions bought by this system”且 owned == held（563-571）。 | 股票不变。同一条“账户持仓必须等于本系统持有的数量”规则按每张期权合约、带符号地适用。在增量 7，`_dispatch` 还必须尊重作为备兑看涨担保而预留的股票。 |
| `runtime.py` | 586 | delta*price 对照 `max_order_notional`，只对 BUY；费用预留 max(1 美元, 1%)（591）；20% 权益上限 target*price > max_weight*equity 以及现金下限（594-595）。 | 不变。期权的对应规则放在 `OptionPolicy` 和交易台的期权分支里。 |
| `runtime.py` | 762 | `reconcile()` 把丢失的适配器意图载荷重建为恰好 {symbol, side, quantity, price}（762-765）。 | 当 `economics.get('instrument') == 'OPTION'` 时复制期权的键；否则一次结果未知的期权提交永远无法匹配它的券商行，会永久阻断。 |
| `runtime.py` | 864 | 收盘报告的行写死了 `STRATEGY_ID` 和股票的代码/数量。 | 该行带上单位和可读的合约名称；策略 id 来自意图载荷的来源。 |
| `signals.py` | 105 | `target_quantity` 必须是 0 或 1；`target_unit` 'shares'（115、135、143）；代码是美股股票（87）；权重非负、不加杠杆（172-173）。 | 不变。新模块 `option_signals.py`，带它自己的 schema 文件。 |
| `specs/signal.schema.json` | 26 | `target_quantity` 枚举 [0,1]，`target_unit` 常量 'shares'（27），股票代码模式（14）。 | 不变；在它旁边增加 `specs/option_signal.schema.json`。 |
| `cli.py` | 43 | 票据参数是 --symbol/--side/--quantity/--type（43-46）；网关用限额文件里的 `max_shares` 构造（196）。 | 增加 `--instrument EQUITY\|OPTION`（默认 EQUITY）和 `--open-close`；新命令 `option-check`、`paper-accept-option`、`resolve-option-event`，以及之后的组合命令；传入 `max_contracts`。 |
| `tests/test_space_demo.py` † | 33 | 公开演示的清单恰好是 {`orders.py`, `triggers.py`, `policy.py`}；这些文件被镜像到公开演示里。 | 合并设计说 `orders.py` 和 `policy.py` 不得导入新模块。已改：当 `orders.py` 开始导入 `options.py` 时，把 `options.py` 加入 `scripts/build_space.py`、`tests/test_space_demo.py` 和 `hf_space/app.js` 里的复制模块和哈希清单。编辑后重新生成本地副本；重新发布 Space 是账户持有人的另一个决定。 |

## 12 增量

每个增量分两部分验收：离线测试，以及（如果有的话）在真实模拟账户上有人监督的一步。每一张真实订单都由账户持有人运行，绝不由助手运行。

在每个增量里，所涉及部分的现有测试都必须原样通过。三份原始设计里引用的测试名称没有经过这次审查核实，必须由实现者检查。

标 † 的单元格已按决定 1 调整；这与合并设计不同。文件清单按合并设计给出的原样引用；自 2026-11-28 起每一份公开文档都有两种语言的版本（见 [VALIDATION.zh-CN.md](VALIDATION.zh-CN.md)），所以规格和验证记录的更新对两种语言都适用。

| 增量 | 范围 | 离线测试 | 用来验收它的、在真实模拟账户上有人监督的一步 |
| --- | --- | --- | --- |
| **1. 纯期权模型和使用者的期权限额（不调用券商）** | † 合约模型：`options.py` 里带 parse 和 code 的 `OptionContract`（已写），加上指数代码根的拒绝。`orders.py`：`option_tick_size`，带校验的 `OrderSpec.instrument_type` 和 `open_close`，`MAX_CONTRACTS`，计入合约乘数的上限和 `check_notional`，OPTION 只允许 LIMIT+RTH，`economics()` 略去股票默认值，`describe()` 里的期权文字。`policy.py`：`check_order` 按 `position_effect` 而不是方向分支（第 127 行）；没有默认值的 `OptionPolicy` dataclass（`short_modes` 和 `allowed_structures` 必须书写，`[]` = 拒绝）；`StrategyPolicy.options` 可选，为 None 时从 `to_dict` 略去；`OptionPolicy.check_order` 在这个增量里拒绝每一笔 SELL+OPEN 和每一种结构；报告行带单位。运行时、交易台、适配器和 CLI 都不改：没有任何东西能到达券商。**文件：** † `trading_system/options.py`、`trading_system/orders.py`、`trading_system/policy.py`；新增 `tests/test_option_orders.py`、`tests/test_option_policy.py`；本地演示副本由项目的构建脚本重新生成，一旦 `orders.py` 导入 `options.py`，就把它加入复制模块和哈希清单（`scripts/build_space.py`、`tests/test_space_demo.py`、`hf_space/app.js`）（发布仍是账户持有人的另一个决定）；`SPEC.zh-CN.md` 新增一节 '期权（模型已写，未接入券商）'。 | 订单、限额、交易台、触发器和 Space 演示的现有测试必须原样通过（† 演示清单测试除外，`options.py` 加入复制模块时它会改变）。新增：实测代码 `SPY261130C475000` <-> (SPY, 2026-11-30, C, 475) 的往返；不补零的行权价（0.5 -> 500，475 -> 475000，1234.5 -> 1234500）；无效日期、7 个字母的代码根、代码根里有数字、行权价有前导零以及指数代码根都被拒绝；生成的样本显示股票模式和期权模式绝不同时匹配；没有 `open_close` 的 OPTION 规格被拒绝，带 `open_close` 的 EQUITY 规格被拒绝；改动之前算出的股票规格 spec_id 基准值不变；BUY+OPEN 的上限使用 x100；SELL+OPEN 受 `check_order` 限制而 SELL+CLOSE 不受；股票 SELL 行为完全相同；不含期权的限额文件 `policy_id` 不变；缺任何字段的 `OptionPolicy` 无法建立；不在网格上的价格被拒绝（非 0.01 报价标的的 2.37，保守网格上的 3.05），而 0.01 报价标的的 2.37 被接受；MARKET 或 EXTENDED 的期权规格被拒绝。 | 无。纯代码。 |
| **2. 只读的期权链和报价读取器** | `cli_marketdata.py`：`_OptionQuoteReader` 白名单（期权链、快照、标的报价），带全部交叉核对的 `read_option_chain` 和 `read_option_quotes`，`option_contracts` 表，带 sha256 的期权链快照文件。`cli.py`：只读命令 `option-check`。runtime：只接上 `option_quote_provider`。没有账户命令，没有写入形状。**文件：** `trading_system/cli_marketdata.py`、`trading_system/cli.py`、`trading_system/runtime.py`（只有 provider 属性和 `option_contracts` 表）；新增 `tests/test_cli_option_marketdata.py`；`docs/VALIDATION.zh-CN.md`；`SPEC.zh-CN.md`。 | 现有的行情数据、CLI 读取和接线测试不变。新增，用喂入实测 JSON 形状的假执行器：代码与 `strike_price` / `strike_time` / `option_type` / `stock_owner` 不一致的期权链行让整次读取失败；`lot_size` != 100 或非 STANDARD 被拒绝；快照缺买价、卖价 < 买价、合约乘数 != 100、行权价不符、`update_time` 过期、在未来或在时段之外，各自以它自己的代码被拒绝；标的过期则拒绝期权报价；中间价在合理性区间之外被拒绝；白名单之外的每一种 argv（K 线上用期权代码、多余的标志、前导连字符、不带 `--filter-standard` 的期权链、快照带两个代码）都在进程启动之前判为 `CLI_COMMAND_REFUSED`；带交易范围的令牌什么也读不到；过大的输出被拒绝；`option-check` 的输出不含账户标识。 | 不下单。账户持有人在休市时运行一次 `option-check`，在常规时段再运行一次。它记录字段种类并回答 M1-M4 和 M18。除了后续增量的假设之外，没有任何东西以它为闸门。 |
| **3. 期权账户读取和期权写入形状，仅离线** | `veighna_bridge.py`：提取 `_commit_and_send`，行为不变（最先做，单独做）。`cli_paper_exec.py`：执行读取器里的 US_OPTION 持仓 / 订单列表 / max-qty 读取，`option_position_list_query`，识别期权的 `order_row`，合并的订单列表，两个 US_OPTION 写入形状，只支持 BUY+OPEN 和 SELL+CLOSE 的 `submit_option_limit`（SELL+OPEN 和 BUY+CLOSE 抛出 `NotSentError` “not available yet”），区分市场的撤单，带符号的 `owned_quantity`，期权验收记录的辅助函数。`paper_gateway.py`：`max_contracts`，`Offset.OPEN/CLOSE` 路线，区分品种的投影。`runtime.py` 第 762 行：重建结果未知的意图时带上期权的键。除非期权验收记录存在，否则工厂保持期权关闭，所以这里的任何东西都还到不了券商。**文件：** `trading_system/veighna_bridge.py`、`trading_system/cli_paper_exec.py`、`trading_system/cli_paper_read.py`（发现计数、严格的期权模式）、`trading_system/paper_gateway.py`、`trading_system/runtime.py`（只有对账时的载荷重建）；新增 `tests/test_cli_option_exec.py`、`tests/test_option_gateway.py`。 | 在纯提取之后、加入任何期权代码之前，现有的每一个适配器、REST、网关、撤单和运行时测试都原样通过。新增，用假执行器：期权买入、卖出和撤单的确切 argv，以及显示无法构造其他任何 argv 的模糊测试（market 类型、其他时段、多余的标志、股票代码配 US_OPTION、期权代码配 US）；意图在进程启动之前已持久化（执行器断言已保存的状态）；超时 / 非零退出 / 无法读取的答复 -> `SUBMISSION_UNKNOWN`，之后每一张股票和期权订单都被拒绝；从未启动 -> `NOT_SENT`；同一个 client_id 绝不启动第二个进程；结果未知的期权意图只绑定到备注、代码、数量和价格都匹配的唯一一行，并且在期权列表读取失败时不会被宣布为“未找到”；外来的期权订单和手工持有的期权持仓只计数、不触碰；交易过的合约出现无法解析的行会阻断；超过 owned 的 SELL+CLOSE 被拒绝；账户持有该合约而系统没有时 BUY+OPEN 被拒绝（`FOREIGN_MIXED`）；SELL+OPEN 在产生任何意图之前被拒绝；即使有股票记录，没有期权验收记录时期权也被拒绝；网关拒绝带股票 extra 的 `Offset.OPEN` 和带期权 extra 的 `Offset.NONE`；期权意图的 OMS 投影能往返；由当前版本创建的账本和适配器状态仍能打开。 | 不下单。账户持有人运行一次扩展后的只读 `paper-discover`，回答 M5 和 M6（期权行列在哪里、代码前缀、max-qty 的形状和单位）。写入形状只对着假进程演练。 |
| **4. 有人监督的期权验收：第一张真实的模拟期权订单** | 新命令 `paper-accept-option --underlying SPY\|QQQ`，由账户持有人运行。它读取 7-45 天之后的期权链，挑选最接近平值的看涨，读取它的快照并要求买价 >= 1.00（这样 0.05 的限价买单不可能立即成交），由 max-qty 推断数量 1 就是一张合约，然后下一张订单：BUY 1 张合约，限价 0.05，RTH，备注 = 客户端编号；读回；撤单；等待最终状态。万一成交的最坏情况：5 美元模拟资金。输出：只有是/否检查和字段种类，包括订单列表和撤单需要哪个市场取值，以及原始的 side/type/session/duration 种类。任何失败时：一次清理性撤单和一条需手工处理的警告，与 `paper-accept` 相同。只有每一项检查都通过并且订单确认已撤销时才写入 `paper-acceptance-option.json`。**文件：** `trading_system/cli_paper_exec.py`（`supervised_option_acceptance`、期权记录）、`trading_system/cli.py`、`tests/test_cli_option_exec.py`、`docs/VALIDATION.zh-CN.md`、`SPEC.zh-CN.md`。 | 股票验收已有的每一个分支的假执行器版本：通过 -> 为该账户指纹写入记录；任何一项检查失败 -> 不写记录；买价 < 1.00 -> 什么也不发；记录文件夹不可写 -> 什么也不发；发送后被中断 -> 尝试清理性撤单并给出警告；意外成交 -> 警告且不写记录；别的账户的记录打不开闸门；只有股票记录不会启用期权。现有的验收测试不变。 | 这是里程碑。由账户持有人运行（绝不由助手），在常规时段；休市时被拒绝本身就是一次要记录的测量（M8）。覆盖：期权限价买单被受理，列出一次且备注回显，数量 1 = 一张合约，已撤销。不覆盖：成交、卖出、持仓行、空头、到期。 |
| **5. 期权多头票据端到端** | `desk.py` 的期权分支（新字段、期权报价、带合约乘数的现金检查、按效果的归属、只支持 LIMIT），按效果统计在途订单，`OptionPolicy` 的执行，到期防护及其在状态和每日报告里的文字，覆盖期权意图的收盘撤单和报告（'张合约'），`ticket --instrument OPTION --open-close`。只有 BUY+OPEN 和 SELL+CLOSE。**文件：** `trading_system/desk.py`、`trading_system/runtime.py`、`trading_system/cli.py`、`trading_system/policy.py`（报告）；新增 `tests/test_option_desk.py`；在运行时集成测试里追加新用例。 | 现有的交易台、运行时和集成测试不变。新增：限额文件没有期权部分时期权票据被拒绝；`ALERT_ONLY` 的票据永远不可确认；确认文字包含合约条款、“TO OPEN”/“TO CLOSE”和最坏情况美元金额；权利金超过 `max_premium_per_order`、价差过宽、快照过期、到期在防护期内、标的不在白名单、`FOREIGN_MIXED`，各自以它自己的理由被拒绝且没有意图行；在调用假 CLI 之前意图行已存在；卖出平仓限于系统自有的合约；本系统有股票订单在途时期权票据等待；结果未知显示为“may be at the broker”并且也阻断股票订单；由累计数量推出成交，现金和敞口带 x100；收盘作业撤销在途的期权订单并报告；模式或账户变更会让已确认的期权票据作废。 | 有人监督的成交，由账户持有人在 `CONFIRM_BEFORE_SEND` 下通过正常的票据路径运行：以卖价为限价买入 1 张便宜、流动性好的合约（权利金低于账户持有人的上限），然后以买价卖出平仓。记录 M10：`cum_qty` 和 `avg_fill_price` 的单位、期权多头持仓行、现金/冻结/`total_asset` 的变化、任何费用。账户持有人还为价位测量 M9 下不可成交并撤销的订单。 |
| **6. 到期、行权和被指派的检测** | `option_events` 表，对观察到的差异做纯分类，对账里的漂移检测（期权行对比 owned，标的股票对比 owned），按标的阻断，`resolve-option-event`，行权/被指派的合成股票成交，状态和每日报告里的报警文字。不自动平仓。**文件：** 新增 `trading_system/option_lifecycle.py`；`trading_system/cli_paper_exec.py`、`trading_system/runtime.py`、`trading_system/cli.py`；新增 `tests/test_option_lifecycle.py`。 | 期权行消失而股票不变 -> `SUSPECTED` `EXPIRED_WORTHLESS`，该标的上新的期权订单被阻断，其他标的不受影响；行消失且多出 +100 股 -> `SUSPECTED` `EXERCISED`；没有操作员声明就什么也不入账；处理会调整自有数量，前后都有审计，不启动任何进程；不能精确对上的股票变化无法被接管；负的股票绝不接管；已处理的合约再次出现时再次阻断；没有任何期权事件的手工股票变化仍然不算自有。 | 仅有人监督的观察（M12）：账户持有人有意在模拟账户里持有一张便宜的多头合约直到到期，虚值一次，负担得起的话实值也一次，并记录第二天早上持仓、资金和订单列表显示什么。在此之前分类保持手工。 |
| **7. 卖出开仓：备兑看涨和现金担保卖沽** | 前提：账户持有人已经回答了到期问题。`collateral` 表；`submit_option_limit` 和交易台里的 SELL+OPEN 和 BUY+CLOSE；`CASH_SECURED_PUT` 和 `COVERED_CALL` 的证明；在交易台的股票票据和 `runtime._dispatch` 里强制执行担保物锁定；参考性的 max-qty 读取；空头闸门记录；空头行完全按测到的样子处理。**文件：** `trading_system/cli_paper_exec.py`、`trading_system/desk.py`、`trading_system/runtime.py`（`_dispatch` 读取担保）、`trading_system/policy.py`、`trading_system/cli.py`（`paper-accept-option-short`）；新增 `tests/test_option_short.py`。 | SELL+OPEN 在下列情况被拒绝：`short_modes` 为 `[]`；没有空头闸门记录；预留之后的现金低于下限（测试数据里有购买力，但被忽略）；系统没有持有 100 x 数量的未预留股票；股票是手工持有的；账户持有人手工持有该合约的多头；券商的 `max_sell_short_qty` 为 0。裸卖看涨和无担保的卖出看跌在任何限额文件下都被拒绝。担保记录和意图在一个事务里提交；已预留的现金对之后的买入不可见；已预留的股票不能被股票票据、股票止损或股票策略卖出；担保物不能使用两次；BUY+CLOSE 限于系统自己的空头；只有在空头归零并对账之后才释放担保；没有订单穿过零；现有的 `allow_short` 股票测试仍然原样通过。 | `paper-accept-option-short`，由账户持有人运行：在持有 100 股系统自有股票的情况下，以数倍于卖价的限价 SELL 1 张看涨（不可能成交）；读回（记录 side 代码）；撤单。然后是一笔有人监督并成交的备兑看涨和一笔现金担保卖沽，各自通过票据买回，以记录 M11 和 M14。每一步都是由账户持有人运行的单独一步；空头闸门记录只有在它们全部完成之后才写入。 |
| **8. 顺序多腿组合** | `combos.py`（`ComboSpec`、结构校验、最大亏损的计算、各腿排序），`combos` 和 `combo_legs` 表，盯盘循环里紧挨 `desk.run` 的组合执行器，`VERTICAL_SPREAD` 的担保证明，命令 `combo` / `combo-confirm` / `combo-cancel` / `combos`。除非结构在 `OptionPolicy.allowed_structures` 里，否则拒绝。**文件：** 新增 `trading_system/combos.py`；`trading_system/runtime.py`（盯盘循环的步骤）、`trading_system/policy.py`、`trading_system/cli.py`；新增 `tests/test_combos.py`。 | 按脚本运行的假券商：不在 `allowed_structures` 里的结构被拒绝；在多头腿于一次可信对账里为 `FILLED_ALL` 之前绝不发送空头腿；平仓时先买回空头，空头 > 0 时绝不卖出担保物；各腿的客户端编号是确定性的，在两腿之间杀掉/重启绝不会重发某一腿；第 1 腿到时限仍未成交 -> 撤销，`ABORTED_NOTHING_FILLED`；第 2 腿未成交 -> `INCOMPLETE_HOLDING`，带直白的警告，不改价，第二天什么也不发；第 1 腿部分成交决定第 2 腿的数量；某一腿结果未知会阻断一切；比率价差、裸卖空头、日历价差和混合标的在构造时被拒绝；每种结构的最大亏损计算；确认绑定到规格哈希以及模式/账户；任何一步模拟出的账户都不持有无担保的空头。 | 一次有人监督的、流动性好的 ETF 上的 1 手借方垂直价差，由账户持有人开仓和平仓；记录两腿成交之间的真实间隔，以及实际净价与 `net_limit` 的对比。贷方垂直价差只在增量 7 的闸门之后。 |
| **9. 由标的触发的期权止损** | 期权票据的触发来源 UNDERLYING；在触发时由期权买卖价构造的期权 LIMIT 子单，`open_close=CLOSE`；期权报价过宽或只有单边时的等待状态；已布防期权票据的数量上限。期权报价触发来源在 M2 支持之前保持关闭。**文件：** `trading_system/triggers.py`、`trading_system/desk.py`、`trading_system/policy.py`；新增 `tests/test_option_triggers.py`。 | 现有的触发器和交易台测试不变。新增：绝不因期权的最新价或中间价触发；子单一律是 LIMIT、一律是 CLOSE；触发时期权报价过宽或只有单边，子单被扣住，60 秒后标记“NOT protecting”；触发状态在发送之前已持久化；最多一张子单；BUY+CLOSE 子单需要现金，现金不足时被拒绝，而不是动用购买力。 | 账户持有人在常规时段运行 `watch`，在一张 1 手的期权多头上布防一个由标的触发、设得贴近市价的止损；观察触发、子单和成交。 |
| **10. 三种模式下的期权策略决策** | `option_signals.py` 和 `specs/option_signal.schema.json`；纯选择器；取代写死的 `STRATEGY_ID` 检查的策略注册表；在 K 线之后读取期权链和期权报价的采集步骤；决策 -> 来源为 `SIGNAL` 的组合/票据。**文件：** 新增 `trading_system/option_signals.py`、新增 `specs/option_signal.schema.json`；`trading_system/runtime.py`；新增 `tests/test_option_signals.py`。 | 现有的信号测试不变，v1 消息逐字节通过校验；`rth_momentum6` 的 strategy_version 哈希不变；决策 id 与观察时间无关；已过期或在未来的决策绝不派发；根据已存的期权链快照做的选择是确定性的，包括平局、缺失的行权价、盘口过宽和零买价；Delta 规则被拒绝；执行器重新计算最大亏损并拒绝不一致；`ALERT_ONLY` 不写意图；`AUTO_EXECUTE` 在发送时重新运行每一项风险检查；在旧 `policy_id` 下做出的决策绝不在新的之下发送。 | 在 `CONFIRM_BEFORE_SEND` 下的若干个完整的有人监督的交易时段，账户持有人把选中的合约、确认文字和成交与 App 对照。期权的 `AUTO_EXECUTE` 是账户持有人之后单独做出的明确决定。 |

## 13 要问账户持有人的问题

这些问题都还没有得到回答。

1. **交付顺序。** 先做期权多头（买入开仓、卖出平仓），然后是到期处理，然后是有限风险的空头，然后是价差，然后是止损和规则策略。第一张真实的模拟期权订单在四个增量之后到来。这可以接受吗？
2. **期权空头。** 本设计绝不允许裸卖看涨或没有担保的卖出看跌，即使在模拟账户上也一样。“只做有限风险”（备兑看涨、现金担保卖沽、先买多头腿的价差）是账户持有人想要的吗？还是为了研究需要在模拟账户上裸卖？
3. **临近到期的持仓。** 现在的规则是系统绝不自己平仓。对期权，账户持有人想要 (a) 只报警，由账户持有人自己平仓，还是 (b) 一个新的、明确的限额设置，在到期前买回空头并卖出多头？(b) 是对一条现行规则的例外，在这个问题得到回答之前，本设计保持卖出开仓关闭。
4. **手工处理事件。** 到期或疑似被指派之后，账户持有人要查看 App 并运行 `resolve-option-event`，至少在模拟账户的行为测出之前如此。这可以接受吗？包括账户持有人不在时系统在该标的上一直处于阻断状态。
5. **非原子的价差。** 在这个接口上多腿订单只能一腿一腿地发，所以价差不是原子的，可能以只建了一半告终（只有多头腿，亏损以它的权利金为限）。这可以接受吗？包括第二腿绝不改价、第一腿绝不自动卖回的规则。
6. **报价新鲜度。** 5 秒规则保持不变。如果测量显示期权快照时间只在成交时变化，大多数合约会被阻断。那时账户持有人是否接受为期权另写一条明确的规则（例如新鲜的标的报价，加上按到达时间 5 秒以内的一次买卖价读取）？
7. **先做哪些标的？** 提议：只做 SPY 和 QQQ，直到价位、成交和到期的测量完成。指数期权（SPX、VIX）被拒绝。
8. **期权限额没有默认值。** 账户持有人需要书写：允许的标的、每单张数、每单权利金、处于风险中的权利金总额、未平仓合约张数、以天计的到期窗口、可接受的最宽买卖价差、最低买价、每张合约的费用预留，以及空头和多腿的列表（空列表表示保持关闭）。
9. **现金担保卖沽** 要用真实现金预留 行权价 x 100（一张行权价 475 的 SPY 看跌要预留 47,500 美元模拟现金），并且绝不使用购买力，尽管模拟账户会报告保证金额度。这在模拟阶段可以接受吗？
10. **备兑看涨** 需要本系统自己持有的 100 股，并把它们锁定，直到看涨被买回或到期。动量策略在同一个账户里以很少的股数交易。备兑看涨是否应当使用股票策略不管理的代码（提议）？
11. **手工持有的期权持仓。** 如果账户持有人在某张合约上手工建了期权持仓，系统会完全拒绝交易同一张合约。这可以接受吗？
12. **同一时间只有一张在途订单** 保持不变，所以挂着的期权订单会耽搁股票订单，反过来也一样。最初几个版本接受这一点，还是更早地优先做并行的在途订单（对账更复杂）？
13. **策略里的合约选择。** 用固定规则（到期天数和行权价距离），还是按 Delta 选择？Delta 需要希腊值，而报价和快照不返回；它要等一条实测过的分析类命令。
14. **第一个策略。** 平台能用之后，先做哪个基于规则的期权策略：动量买入看涨或借方价差、备兑看涨叠加、现金担保卖沽入场，还是保护性看跌？
15. **公开演示。** 公开演示页带有 `orders.py` 和 `policy.py` 的副本（按决定 1，一旦 `orders.py` 导入 `options.py`，也包括它）。它们改动之后，是用识别期权的文件重新发布公开 Space，还是在期权验收之前保持原样？
16. **第一张验收订单。** 第一张期权验收订单（以 0.05 美元 BUY 1 张合约，不可成交，最坏情况 5 美元模拟资金）必须由账户持有人在常规时段运行。这可以接受吗？

## 14 风险

1. **线路上没有开仓/平仓标志。** 系统本意是“开一个空头”的 SELL，如果账户里有多头，就会把多头平掉。缓解办法是：除非账户在该合约上的数量等于本系统持有的数量，否则拒绝任何期权订单。但那是先读后写；两者之间在同一张合约上的一笔手工交易仍然可能撞上。
2. **现在的 SELL 不受限。** `policy.py:127-128` 让每一笔 SELL 跳过所有限额，`orders.py:153` 和 `veighna_bridge.py:658` 只对 BUY 设上限。如果在它们改为按效果判断之前有任何期权路径可以到达，一笔卖出开仓就会不受限。这项改动在增量 1 落地，带它自己的测试。
3. **单位错误。** 数量单位错误（张与股）或漏掉合约乘数，就是 100 倍的错误。缓解办法是只读的 max-qty 推断、1 张不可成交的验收订单、`MAX_CONTRACTS` 和基准测试。在 M10 之前 `avg_fill_price` 的单位未经证实。
4. **提取。** 把 `FutuPaperAdapter.submit_limit` 提取成共用的 `_commit_and_send`，动到的是系统里对安全最关键的几行，而且它们由 REST 和旧版后端共用。它必须是一次纯提取，在任何期权代码使用它之前由原样不变的现有测试验证。
5. **投影冻结。** VeighNa 投影遇到任何无法校验的意图就抛出异常，然后阻断所有订单（`projection_failed`）。期权投影必须与适配器写入路径在同一次改动里交付。
6. **拒绝被归为结果未知。** 一张被拒绝的期权订单（价位不对、价格带、休市），如果在进程启动之后以非零退出码返回，按现在的规则会被归为 `SUBMISSION_UNKNOWN`。这会把股票交易也冻结，直到对账完成。保守的价位网格和 0.05 的验收价格能减少这种情况；M9 会测量它。
7. **新鲜度可能阻断大多数合约。** 如果快照时间只跟随成交，5 秒报价规则可能让大多数期权合约无法交易。本设计选择阻断而不是放松，所以实际结果可能是“期权只在流动性非常好的合约上可用”，直到账户持有人另作决定。
8. **没有订单的事件。** 到期、行权和被指派会在没有本系统任何订单的情况下改变持仓。它们靠阻断加操作员声明来处理。错误的声明会破坏归属账本，而账户持有人不在时系统在该标的上一直处于阻断状态。持有到到期的期权多头不会被自动平掉。
9. **逐腿下单不是原子的。** 两腿之间账户持有单独一张期权多头，第二腿可能永远不成交。亏损以权利金为限，但想要的结构和净价没有保证。
10. **单一在途订单带来的缓慢。** 单一在途订单规则让多腿很慢。挂着的期权订单会耽搁股票订单，反过来也一样，包括一张已触发的股票止损子单排在一条期权腿后面等待。
11. **停机期间没有保护。** 在盯盘循环或行情中断期间、隔夜或跳空时，期权持仓没有任何保护。期权止损要到增量 9 才有，而且是合成的。隔夜持有的期权空头受它的担保规则约束，但并不能避免亏损。
12. **无法预测的被指派。** 提前指派和盘后行权 / 钉住风险无法预测：没有分红日历，也没有希腊值。
13. **担保物被手工卖出。** 备兑看涨下被锁定的股票仍然可以在 App 里手工卖出。那会留下一个不是本系统造成的裸卖看涨，而系统要到下一次对账才会发现。
14. **现金担保的记账。** 它依赖 balance - hold，而后者对期权空头包含什么没有测过。系统自己的担保记录是保障，收到的权利金绝不能算作可用现金。
15. **由一个例子得来的解析器。** 合约代码解析器是从一个实测例子推出来的。经过调整的、非标准的或迷你合约可能解析出错误的条款。缓解办法是要求每一张交易的合约都与一条通过校验的期权链行相符，以及使用 `--filter-standard`，而后者是否完整本身也没有测过（M18）。
16. **更长的周期。** 两次订单列表读取拉宽了对账只完成一半的时间窗口。每一轮更多的 CLI 进程（两个市场、每条腿一次快照、max-qty）拉长每个周期。预计临近收盘时 `NOT_SENT` 结果会更多。
17. **厂商变更。** 厂商行为是在 CLI v0.6.0 上用只有行情权限的登录观察到的，不是承诺。CLI 更新可能改变形状或 side 代码。那时严格的解析器和白名单会拒绝，这会让交易停下来，包括离场，并且期权闸门必须重新验收。
18. **模拟成交不是真实成交。** 针对真实的宽价差所做的模拟撮合、保证金、到期和被指派，可能不真实或者根本没有。在这里得到的任何认识都不是关于真实账户的结论。LIVE 仍未实现。
19. **过期的公开演示。** `orders.py` 和 `policy.py` 被镜像到公开演示里（按决定 1，`options.py` 也将如此）。编辑它们会让本地副本过期，直到重新生成；已发布的 Space 会与仓库不同，直到账户持有人重新发布。
20. **三份验收记录。** 三份单独的验收记录（股票、期权多头、期权空头）是防止误用的联锁，不是安全边界。它们增加操作员的负担，也带来复制文件的诱惑。
21. **这次审查的核实范围有限。** `SPEC.zh-CN.md` 没有完整读过。`rest_paper.py` 和 `marketdata.py` 没有打开。除了 `tests/test_space_demo.py` 的一行之外，没有读过任何测试的函数体。三份原始设计里引用的测试名称和数量未经核实，这里有意不重复。写这次审查时，英文文档正由另一项任务重写，所以它把 SPEC 的更新指向中文规格，待与那项工作统一。
22. **范围。** 十个增量。“一套完整的期权系统”至少依赖七个只有账户持有人才能运行的有人监督的步骤，其中几个只能在交易时段或跨一个到期日进行。没有希腊值、历史期权链或组合订单，得到的是一个在模拟账户上执行有限风险期权结构的谨慎的执行平台。它不是带回测和波动率策略的完整期权量化体系。
