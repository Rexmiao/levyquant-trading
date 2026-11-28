# moomoo OpenAPI REST 参考笔记

[English](MOOMOO_REST_API.md) · **简体中文**

本中文文件只包含要点；逐字段的完整参考在英文文件 [MOOMOO_REST_API.md](MOOMOO_REST_API.md) 中。

## 本项目要点

- **九个模拟端点**，全部位于 `/api/v1.0/sim-trade/` 之下：accounts、cash-info、positions、orders（当日）、history-orders、max-buy-sell、place、modify、cancel。业务响应始终是 HTTP 200；只有 `ret_code == 0` 才算成功。
- **账户与市场的配对。** `acc_id` 是账户列表中的字符串 `account_id`。`market` 是该账户的 `market_id`（美股保证金模拟账户为 100），除 cash-info 外所有端点都必须传。
- **两套市场编号。** 账户的 `market_id`（100 = 美股保证金）不是订单或持仓里的 `market` 字段（2 = 美股股票，3 = 美股期权）。不要混用。
- **订单有效期。** 下单接口没有 `time_in_force` 入参。只有 `openapi.yaml` 写明新订单默认为 0（当日有效）；HTML 页面没有说明。响应中该字段可以为 null，null 不能当作当日有效来读。
- **交易时段。** 常规时段订单要显式发送 `order_trade_time_type=1`；省略时的默认值文档没有说明。
- **没有幂等机制，也没有客户端订单 ID。** `text`（最多 100 字节）是唯一的关联标记。超时之后，先读取当日订单，再决定是否重试。
- **改单和撤单的响应只回显 `order_id`。** 要通过读取当日订单来确认结果。文档只写明状态 2（已提交）的订单可以撤销。
- **模拟订单没有成交端点，也没有文档记载的推送。** 成交由 `cum_qty`、`avg_fill_price` 和 `status` 推导；订单状态靠轮询。
- **数字是十进制字符串；时间是字符串形式的 Unix 微秒。** 金额用 Decimal 解析。
- **模拟交易的登录方式。** 用官方 CLI 登录，取消勾选两项交易权限，不选择任何账户，只保留行情权限。用这种登录方式，模拟读取、限价单和撤单都可以正常使用（2026-11 用 CLI v0.6.0 观察到；这是一次观察结果，不是厂商承诺，今后可能变化）。步骤见 [AUTH_RESEARCH.md](AUTH_RESEARCH.zh-CN.md) 开头。
- **文档与实际服务的对照。** 文档中的持仓行有 `pstn_type`，标的 `market` 为 2 或 3。官方 CLI 显示的美股模拟账户没有 `pstn_type`，`market` 为 100。采信任何一方之前，先与原始响应对照。
- **限流。** 模拟交易类别每个 IP 每分钟 100 次请求。

## 英文版各节内容

以下按英文文件中的顺序列出各一级、二级标题及其内容。

- **`# moomoo OpenAPI REST reference notes`**（一级标题）：全文标题及说明。笔记于 2026-11-27 根据公开的官方文档整理，未登录、未调用任何 API；它是笔记而不是契约，使用某个字段前应重新核对官方页面。本项目的模拟专用客户端只调用 `/api/v1.0/sim-trade/*`。
- **`## Key points for this project`**：本项目要点，即上文已完整翻译的部分。
- **`## LIVE TRADING AND ACCOUNTS ...`**：实盘交易与账户接口（REST 及交易 WebSocket 推送）。研究它只是为了让模拟专用客户端知道哪些路径绝不能调用；同时说明实盘与模拟路由在 `openapi.yaml` 中使用相同的权限范围（scope），只能靠客户端的路径白名单来隔离。
- **`## OVERVIEW AND PLATFORM RULES ...`**：平台概览与通用规则，来源为官方概览页面、更新日志、`llms.txt` 和 `openapi.yaml`。
- **`## SIMULATED TRADING ...`**：模拟交易接口（`/api/v1.0/sim-trade/*`），即本项目实际使用的端点；标题中还注明了阅读这些页面时所用方法的局限。
- **`## MARKET DATA ...`**：行情接口，包括 REST 行情端点和行情 WebSocket。

上面四个大写标题的章节各自都包含同样的五个小节：

- `### Endpoints`：逐个端点的用途、权限范围（scope）、参数、响应、注意事项和来源链接。
- `### Rules`：该部分的规则与约定。
- `### Enums`：枚举值列表。
- `### Gaps and contradictions in the docs`：官方文档中的空缺与不一致之处。
- `### Pages not read`：未阅读的页面。
