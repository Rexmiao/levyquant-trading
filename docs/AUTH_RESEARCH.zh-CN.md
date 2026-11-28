# moomoo 模拟认证核验

[English](AUTH_RESEARCH.md) · **简体中文**

首轮核验日期：2026-11-27（America/New_York）。首轮范围为匿名公开官方文档和 Alpha Trading Lab 源码只读检查，针对的是 REST／OAuth 路线；首轮没有登录、注册客户端、创建 AppKey、读取凭据、查询券商账户或提交订单。后面按日期分节的内容记录了之后通过官方 CLI 完成的真实登录、只读查询和一张模拟订单的试探，各节以自己的日期和说明为准。

## 推荐做法：不授予任何实盘权限地使用模拟盘

使用 moomoo 模拟账户的人可以直接照此操作，本项目的整条模拟通路都建立在它上面：

1. 由本人用 moomoo 官方命令行工具登录（`moomoo auth login`）。
2. 在授权页上**取消"交易查询"和"交易执行"两项权限**，只保留行情权限。
3. **不选择任何账户。**
4. 提交后用 `moomoo auth status` 核对：交易权限为否，没有绑定账户。

这样得到的登录没有任何读取或操作实盘账户的能力，而模拟账户的读取、限价下单和撤单都可以使用（2026-11 用官方 CLI v0.6.0 实测；这是实测到的行为，没有官方书面承诺，以后可能变化）。本项目在每条命令之前核对登录状态，一旦发现带有交易权限或绑定了账户就停止。

## 结论（2026-11-27 首轮，REST／OAuth 路线）

本节只针对首轮核验和本项目自己的 REST／OAuth 路线。官方 CLI 路线之后的实测结果见上面的"推荐做法"和下面按日期分节的记录。

**REST／OAuth 路线的认证仍为 NOT_CONFIGURED。** 已能确认新 REST 提供美国模拟业务，但公开资料尚未证明使用者可在零实盘账户授权下完成该路线所需的认证。不能以程序只请求 `/sim-trade`、账户名称含 paper、AppKey 名称或本地 `authorization_confirmed=true` 代替券商服务端授权证明。

原项目记录的授权表单没有列出模拟账户、桌面 Host 只返回 REAL 元信息，是 2026-11-26 的历史观察；首轮没有进入登录会话复验。不能据此断言所有使用者都不存在独立模拟认证，也不能拿实盘账户填补模拟账户。

## 首轮公开依据

下表"仍不能推出"一列指首轮只凭公开文档不能推出的结论；其中有些之后由实测补充，见后面各节。

| 项目 | 已核实 | 仍不能推出 |
| --- | --- | --- |
| [REST 模拟账户列表](https://open.moomoo.com/zh-cn/api/sim-trade/account-list) | 账户来自当前登录用户；`account_id` 为字符串。US 正股、ETF、期权使用 `market_id=100`，个人训练账户 `account_type=1`，当前 `broker_id=0`。 | 授权表单的实盘 ID、旧 SDK 整数 ID 与此业务 ID 可以互换；无需交易权限即可调用。 |
| [REST 认证](https://open.moomoo.com/zh-cn/api/overview/getting-started) | OAuth 实际 token 响应中的 `scope` 表示已授权限；查询使用 `trade:read`，交易写入使用 `trade:write`。公开示例还含 `accid:*` 或具体账户 scope。 | 注册 metadata 等于实际授权；不选实盘账户也能取得可用最小 scope；通用交易 scope 是 paper-only。 |
| [更新日志](https://open.moomoo.com/zh-cn/changelog) | 2026-10-27 将模拟交易纳入交易读写权限；2026-11-09 对齐市场、字段和枚举。 | 行情凭据能够访问模拟交易；11 月参数对齐解决了独立认证绑定。 |
| [MCP 认证](https://open.moomoo.com/zh-cn/mcp-docs/authentication) | OAuth 2.1；列出行情读写、交易读写四个通用 scope。 | MCP 存在单独 sim scope，或其 issuer 能直接套入固定 REST issuer 的实验客户端。 |
| [旧 API 交易 QA](https://openapi.moomoo.com/moomoo-api-doc/en/qa/trade.html) | Q1：paper 无需交易解锁，无逐笔成交查询/推送及费用查询；Q16：旧美股模拟服务逐步停用，建议新 API。 | 安装 OpenD、更换 SDK 品牌或端口 TCP 连通即可取得使用者的 US paper 账户。 |
| [REST 下单](https://open.moomoo.com/zh-cn/api/sim-trade/input-order) | 下单非幂等；支持 1=限价，`order_trade_time_type=1` 表示仅盘中。参数表没有 `time_in_force`。 | 本地 DAY 意图构成已发送的 DAY wire 保证；超时可直接重试 POST。 |
| [REST 今日订单](https://open.moomoo.com/zh-cn/api/sim-trade/order-list) | `cum_qty`、`avg_fill_price` 和状态构成累计回报；`time_in_force` 可空，0=当日，1=GTC。 | 受理 ID 等于成交；撤单 ACK 等于撤单终态；缺期限字段可当 DAY。 |

首轮使用的网页工具不能读取官方 `openapi.yaml`，本机匿名下载也因网络沙箱拒绝；没有把旧 schema 审计当成首轮重新下载成功。上表依据已实际读取的 HTML 官方页面及原项目明确标注的历史证据。

## 2026-11-27 接手复核

重新读取了入门／认证、模拟账户列表、今日订单和更新日志四个公开页面（未登录）。`/api/overview/authorization` 与 `/api/faq` 返回 404。新增或确认的事实：

- 授权端点 `GET https://webapi.moomoo.com/oauth2/authorize/confirm` 的参数表只有 `client_id`、`code_challenge`、`code_challenge_method`、`redirect_uri`、`response_type`、`state`。`scope` 不在已公开的授权参数表里，权限由登录者在授权页勾选。本项目在授权 URL 和注册体中附带 `scope=trade:read` 仍属未验证的实验。
- 注册与 token 示例含 `accid:*` 或 `accid:123456`，页面没有解释其含义。本项目继续拒绝任何含 `accid` 的实际 grant，因为它可能覆盖实盘账户。
- 页面没有说明授权时如何选择账户、模拟账户能否被选择，也没有说明 AppKey 是否绑定账户。
- 模拟账户列表 `GET /api/v1.0/sim-trade/accounts` 无 `trd_env` 字段，页面未写所需 scope；模拟身份只能由 `market_id`／`account_type`／`broker_id` 判断。
- 今日订单 `GET /api/v1.0/sim-trade/{acc_id}/orders?market=100`，`time_in_force` 为 int 或 null（0＝当日，1＝GTC），`order_trade_time_type` 1＝仅盘中。错误也返回 HTTP 200 加非零 `ret_code`。
- access token 2 小时，refresh token 默认 14 天且刷新不轮换；授权码 5 分钟、一次性。
- 更新日志最新为 2026-11-18，没有关于独立模拟授权或 paper-only scope 的条目。

结论不变：五项证据（见 `trading_system/auth_contract.py` 与 `auth-status`）官方均未给出，REST／OAuth 路线的认证与 DAY 门槛保持关闭。

当时的代码增量（历史记录）：只读核心增加今日订单 GET；新增证据清单、双门槛只读发现入口和 `auth-status` 命令。这些只有离线测试，没有向券商发送任何请求。

## 2026-11-27 接入路线对比

四个只读调研者分别查了公开文档、`openapi.yaml`、官方 GitHub 仓库和社区。做这张对比表时没有登录、安装、注册或运行任何东西。内容经摘要式抓取读取，逐字措辞需人工在浏览器复核。表中"是否可行"一列是当时的判断；官方 CLI 一行已按之后的实测补充。

| 路线 | 做法 | 零实盘授权是否可行 | 实盘暴露 |
| --- | --- | --- | --- |
| 新 REST＋OAuth／AppKey | 本项目只读核心直接对接 `/api/v1.0/sim-trade/*`。 | 未知。 | 授权须用真实 moomoo 身份登录。若授权含实盘账户，同一 token 可读该账户；含 `trade:write` 时可对其下单。 |
| 官方 `moomoo` CLI 与 Skill | `moomoo auth login` 后用 `moomoo sim ...`，调用同一套 `/sim-trade` 接口。做表时尚未安装；之后安装了 v0.6.0 并实测，见下文两节。 | 做表时未知，与上一行共用同一授权页。之后实测可行：取消两项交易权限、不选账户登录后，模拟读取、限价下单和撤单都成功（2026-11，CLI v0.6.0；实测观察，不是官方承诺，可能变化）。 | 同上；同一程序含实盘命令。每次 API 调用连同令牌上报 `ai-report.moomoo.com`，不可关闭。 |
| 官方 MCP | `https://mcp.moomoo.com/mcp`，授权、令牌、注册端点都是 `webapi.moomoo.com` 的同一组。 | 未知，同一授权页。 | 同上；实盘与模拟工具并列。 |
| 旧 OpenD＋SDK | 独立 OpenD 登录后用 `TrdEnv.SIMULATE`；本项目已有 `FutuPaperAdapter`。 | 不是零暴露，但模拟下单无需交易解锁。 | OpenD 登录即整个 moomoo 身份；`get_acc_list` 同时返回实盘行；不输入交易密码时实盘下单被拒，实盘查询很可能仍可用（文档未明说）。 |

新确认的事实：

- `openapi.yaml` 给每个模拟接口标了权限：只读 GET 为 `trade:read`，下单、改单、撤单为 `trade:write`。没有独立的模拟 scope。
- `openapi.yaml` 把 `accid:*` 描述为访问所有已授权账户 ID；实盘账户列表 `GET /api/v1.0/accounts/authorized_trd_accs` 按 OAuth scope 过滤。
- 模拟与实盘是两套路径和两套账户 ID。只构造 `/sim-trade/` 请求是本地防护，不是服务端权限边界。
- 官方 CLI 的 `auth logout` 只删本地令牌；服务端失效要在控制台操作。CLI 文档没有缩小 scope 或限定账户的参数。`sim` 命令没有 `time_in_force` 参数，省略 `--account` 时默认取第一个模拟账户。
- OpenD 更新日志：2026-03-26（10.2.6208）起可用 `TrdEnv.SIMULATE` 对美股保证金模拟账户下单；10.3.6308 起无券商账户也能登录。交易 QA Q16 说旧接口将逐步下线美股模拟，没有日期。原项目的"只返回 REAL"结果来自桌面 App 的 Host（11111／22222 端口），不是独立 OpenD。
- 一个非官方仓库称模拟只读可用只读授权完成。未经核实，不作依据。

做这张表时，仍然只有账户持有人本人在真实授权页上才能看到的事实：授权页是否列出模拟账户；交易权限能否在不选任何实盘账户时授予；实际 token 的 `scope` 是否带 `accid`。

### 账户持有人在授权页上的观察（2026-11-27，未提交）

账户持有人本人登录后查看了 OAuth 授权页（"Moomoo Web API 请求访问您的 Moomoo 账号"），没有点确认：

- "授权账户"下拉里没有模拟账户。这与 11 月 26 日的历史观察一致。
- 行情查询、自选列表、交易查询、交易执行四项权限默认全部勾选，"全选"也是勾上的。
- 非商业许可协议和美国券商免责声明的复选框默认勾选。

尚未观察：取消交易权限后能否不选账户提交；只勾交易查询、不选账户时页面是否拒绝；各权限展开后的说明文字；发起这次授权的客户端是谁。账户尾号等标识不记入本文件。

### 真实服务零暴露试探（2026-11-27，官方 CLI，只读）

经账户持有人同意后安装了官方 `moomoo` CLI v0.6.0（安装脚本先经阅读，发布包签名与 SHA-256 校验通过）。登录和授权页操作由账户持有人本人完成；账户号、金额和令牌没有记入本文件。**这是通过官方 CLI 取得的真实服务结果，不是本项目代码的验收。**

- CLI 发起的授权 URL 实际带有 `scope=quote:read quote:write trade:read trade:write accid:*`。CLI 默认请求最宽权限；实际授予由登录者在授权页勾选决定。
- 登录时取消了交易查询和交易执行，没有选择任何账户。`auth status` 显示：行情权限为是，交易权限为否，实际 scope 为 `quote:read`、`quote:write`，没有账户。
- 用这次登录得到的令牌，`sim account list` 成功。返回的模拟账户按市场区分：美股保证金模拟账户为 `market_id=100`、`account_type=1`，港股模拟账户为 `market_id=1`，美国期货模拟账户为 `market_id=11`。`account_id` 为纯数字字符串。CLI 输出里没有 `broker_id` 字段。
- 对美股个人模拟账户，资金、持仓、今日订单三个只读查询也都成功。

需要跟进的观察：

- 这样登录后，模拟只读接口可用（2026-11，CLI v0.6.0；实测观察，不是官方承诺，可能变化）。模拟下单见下一节。
- 持仓行的字段为 `buy_avg_price`、`cost_price`、`cur_price`、`market`（值为 100）、`mv`、`profit`、`profit_ratio`、`pstn_id`、`qty`、`qty_avbl`、`stock_name`、`symbol`、`today_turnover`。行里没有 `pstn_type`，`market` 的值是 100。当时本项目只读核心已有的两种持仓解析都不匹配这个结构；之后 `trading_system/cli_paper_read.py` 已按这个结构解析（CLI 是否改写了字段尚待对照原始响应确认）。
- 今日订单带有 `time_in_force` 和 `order_trade_time_type`，观察到的值是 `time_in_force=1`（GTC）、`order_trade_time_type=2`（含盘前盘后）、`market=2`、`status=4`。这些是账户里已有的订单，不是本系统提交的，不能证明 REST 下单的默认期限，但说明该字段对美股模拟账户有值。
- 模拟账户里可能已有手工或 App 操作留下的持仓和当日订单。按规格本系统不接管这些持仓。

随后本项目自己的 `paper-discover`（`trading_system/cli_paper_read.py`）对真实服务运行通过，结果见 [验证记录](VALIDATION.zh-CN.md)。新增一条观察：今日订单里有一行 `time_in_force` 为空，印证了文档"部分情况下为 null"的说法，也说明空值不能当作当日有效。

### 模拟下单权限试探（2026-11-28，官方 CLI，一张订单）

经账户持有人同意后，用同一次登录的令牌（只有行情权限、未绑定账户）做了一次性试探。脚本先经两个独立检查者审阅，只允许 `auth status` 和 `sim` 命令，并带防重复标记。**这是官方 CLI 的一次性试探，不是本系统适配器的下单验收，订单没有进入本系统账本。**

- 下单：美股模拟账户，买入 1 股，限价 1 美元（远低于市价，不可能成交），`--session RTH`，备注为试探标记。CLI 返回成功和订单号。
- 读回：今日订单多出一行，`status=2`（已提交），`side=1`，`order_type=1`，`qty=1`，`cum_qty=0`，`order_trade_time_type=1`（仅盘中），备注字段原样返回。当天是周六，订单仍被接受为已提交。
- 撤单：返回成功；随后读回 `status=5`（已撤销），累计成交仍为 0。

结论与新问题：

- 取消两项交易权限、不选账户登录后，模拟下单和撤单都成功。这次试探的整条模拟链路没有用到任何实盘授权（2026-11，CLI v0.6.0；实测观察，不是官方承诺，可能变化）。
- 该订单的 `time_in_force` 在下单后和撤单后都是 null，所以无法从回报证明它是当日有效；`openapi.yaml` 写的默认值是 0（当日），回报里没有给出这个值。按规格，缺少期限的回报不能当作 DAY，生产 DAY 门槛继续关闭。
- 备注 `text` 能在今日订单中原样读回，可以作为本系统 client_id 的关联标记。

要核实实际有效期，除了问官方，还可以做一次经验验证：在交易日盘中下一张不可能成交的仅盘中限价单，不撤，次日开盘前查看它是被系统撤销还是仍然有效。这需由账户持有人本人决定。

对五项证据的影响（2026-11-28 当时的记录）：零实盘路径和服务端边界在只读层面已有实测支持（令牌根本没有交易权限和账户）；但这是实测而非官方书面契约，且当时本系统自己的写入路径未验证，所以 `auth_contract` 中五项状态和两道门槛都保持不变。

之后的状态：五项证据和 REST 路线的两道门槛至今仍未改变。官方 CLI 后端的下单路径已另行接入命令行和网关，它不走 REST 工厂，而由本机验收记录把关：`paper-accept` 命令在全部检查通过且测试订单确认已撤销后写入记录文件（Windows 上为 `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`）。新克隆的仓库默认关闭，每个使用者要在自己的模拟账户上运行一次 `paper-accept`。结果见 [验证记录](VALIDATION.zh-CN.md)。

可选的下一步（针对 REST／OAuth 路线），都需由账户持有人本人登录并决定，本项目没有执行其中任何一项：

1. 只看不批：打开授权页（或控制台 AppKey 表单），记下列出的权限和账户选项，然后取消。
2. 问官方：向 moomoo 客服确认。
3. 条件性后备：若必须绑定实盘账户，先明确账户、只读或读写，再决定是否接受。这会让 token 在技术上可读该实盘账户。

## 原实现的缺口

1. `build_rest_paper_adapter` 在布尔确认和账户发现通过后能变为 READY，同时其 `auth_policy.upstream_paper_only_scope_verified` 仍为 false。独立系统必须先通过可追溯的授权门槛，再接只读发现；本地白名单仅是附加程序限制。
2. `paper_oauth_read` 已有 PKCE、state、TTL、单次交换及 token scope 拒绝，但未激活，也未接浏览器/回调服务/私密 token 生命周期。它只支持 REST issuer，不是 MCP 实现；官方是否接受其最小 scope 请求仍未实测。
3. 执行工厂依赖 quote provider，导致认证发现和行情就绪耦合。优先保留独立只读认证路径，认证发现不应依赖实时报价或启动运行账本。
4. REST 发送前没有来自官方的 DAY 默认证明；原 `order_row` 还会丢弃返回的 `time_in_force` 和 `order_trade_time_type`，需要在独立系统保留并校验真实回报。查询返回 null 时不能靠本地常量弥补。首次真实模拟提交前单列验收。
5. 原源码的签名、网关及假响应测试只证明程序行为；未知提交跨日恢复、真实账户权限、实时行情及券商成交仍需独立验收。

## 继续顺序

本节针对 REST／OAuth 路线。独立系统现已在 `trading_system/rest_transport.py` 的工厂设置默认关闭的 `SERVER_PAPER_ONLY_SCOPE_VERIFIED=False` 硬门槛。工厂在读取配置、密钥、token 或请求网络前返回 NOT_CONFIGURED；CLI、配置布尔值、环境变量和本地路径白名单均不能解除。离线测试仅在明确的未来契约 fixture 中临时替换该常量，直接注入假 broker 的适配器测试继续可运行。这不改变实际认证未验收状态。

1. 取得官方对零实盘授权的正式操作路径或书面说明。先核对只读 `trade:read` 是否可不关联实盘账户；若只能关联实盘，明确关联授予哪些真实读写权限，保持未配置。
2. 仅在获认可的模拟认证下执行显式只读账户发现。实际 token 必须明确只含 `trade:read`（最多加 `quote:read`），拒绝写权限及任何账户 scope；这仍需官方证明身份绑定不授予实盘权限，不能只检查 token 字符串。
3. 从返回中精确绑定 US 个人 paper，隔离 namespace，再核验资金、持仓和今日订单。REAL 元信息在输出/落盘前丢弃，不读取其资产、持仓或订单。
4. 认证验收后才分别处理新鲜报价、DAY/RTH、隔夜退出政策和单张单股限价额度；随后真实 paper 下单、撤单、累计成交和重启对账。

仍有需要官方答复的问题没有解决，包括 `accid` scope 的含义、模拟接口所需的 scope，以及不带 `time_in_force` 时的默认期限；对应 `trading_system/auth_contract.py` 中仍缺官方证据的五项。
