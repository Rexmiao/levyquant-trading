# 实现与缺口审计

[English](GAP_ANALYSIS.md) · **简体中文**

本表写于 2026-11-27，是当时的审计记录；2026-11-28 之后的变化在各行内注明，并汇总在表后的"2026-11-28 更新"一节。

Alpha Trading Lab 是作者另一个独立的研究项目。本项目只读参考它的提交 `06136b1f3c09ed7adceb70744b9777a37a55ac38`，不导入它的代码，也不把该工程的历史运行结果作为本项目验收。来源及逐文件哈希见 [REFERENCE_BASELINE.json](REFERENCE_BASELINE.json)。

| 检查项 | 参考实现／发现的问题 | 独立项目处理 |
| --- | --- | --- |
| 独立性 | 执行模块依赖研究包内的五分钟校验；沿用 ALPHA 配置和默认行情密钥路径。 | 固定提取执行模块与纯内存校验；本地 `trading_system.replay`，独立 `.venv` 和 `TRADING_*` 配置，不回退读取其他项目凭据。 |
| 模拟认证 | 工厂可能凭 `authorization_confirmed` 进入 READY，同时没有服务端 paper-only 证明。 | REST 后端加源码硬门槛（`SERVER_PAPER_ONLY_SCOPE_VERIFIED=False`），在配置、密钥和网络前拒绝；REST 后端当前仍为 `NOT_CONFIGURED`，没有配置项可以绕过。REST 的官方授权契约及实际权限仍待核验。2026-11-28 起，下单改走官方命令行后端，门槛是本机验收记录，见表后更新。 |
| 只读账户发现 | 发现耦合在执行工厂内，依赖行情提供方；只读核心不含今日订单，且沿用参考项目的客户端名称。 | 新增 `auth_contract`：证据清单加工厂门槛的双门槛只读入口，不依赖行情或账本；只读核心增加今日订单 GET 并保留期限字段；客户端名称改为本项目。回调、令牌存储与登录 CLI 仍未实现。 |
| 信号协议 | 内部组合 payload 缺少可独立交换的版本化逐股票消息。 | 增加不可变消息、确定性 decision_id、时效和数据／模型指纹；运行器保存并在执行前重新校验。 |
| 风控 | 已有现金、权益、持仓归属、限价、RTH、UNKNOWN 与报价检查。 | 保留并增加协议校验；新单报价严格小于 5 秒、信号在 120 秒内（2026-11-28 由 60 秒改为 120 秒）。最多一股、每次采集一单、1000 美元，不接管手工仓；2026-11-28 起可用 `--policy` 限额文件设定其他上限，不提供该文件时仍是一股、1000 美元。 |
| 撤单 | 适配器已有取消方法，运行器与 CLI 无明确操作入口。 | 增加 `cancel client_id`，核对持久身份和经济内容，经同一 MainEngine 路由；共用适配器锁。ACK、终态及成交分别处理。 |
| REST DAY | 下单接口无 `time_in_force` 参数，查询期限字段未保留。 | 默认写入门槛关闭；保留返回期限。未知或 GTC 不删除成交，并持久阻止新单；实际 DAY 默认仍待券商证据。 |
| 成交与恢复 | 已有累计数量／金额增量、UNKNOWN 与 SQLite 后 OMS 投射。 | 保留账本；修复仍需修订对账却报告 RECONCILED 的情况。增加撤单、重启与重复成交演示。 |
| VeighNa 日志 | 引擎导入可先创建文件日志句柄，影响 Windows 临时目录清理。 | 在导入引擎前关闭框架文件和控制台日志，审计仍由运行器保存。 |
| 模型／调仓 | 首策略仅为六根历史动量规则；正权重映射 0／1 股。 | 不称为 DL 预测或完整权重调仓；日频全量 M1、模型部署、持久 SHADOW、隔夜退出策略仍未完成。 |
| 远端 | 原研究仓库和研究 Space 不属于独立执行项目。 | 2026-11-27 时仅建立新本地 Git。现在源码已以 MIT 许可证公开在独立的 GitHub 仓库 `levyquant-trading`；Private HF Space 仍是后续计划。 |

## 2026-11-28 更新

- 下单通道：官方命令行后端的下单路径已接入命令行（`cli.py` 通过 `build_cli_paper_adapter` 构造适配器）和网关。
- 下单门槛：不再是源码常量，而是一份本机验收记录。命令 `paper-accept` 在全部检查通过、并确认测试单已撤销后写入该记录，Windows 下为 `%LOCALAPPDATA%\TradingSystem\paper-acceptance.json`。刚克隆的仓库默认关闭，每个使用者都要对自己的模拟账户运行一次 `paper-accept`。
- 作者本机：`paper-accept` 于 2026-11-28 通过一次（15 项检查），那时还没有验收记录这一机制；改为记录文件之后尚未重跑。
- 策略限额（`--policy` 文件）、订单票据以及合成止损／移动止损（`trading_system/desk.py`）已实现并接入运行时，目前只做过离线验证。
- 当前离线测试：1287 项通过。
- 发布：源码、测试和文档公开；冻结的参考规格原文不随仓库发布，来源记录 [REFERENCE_BASELINE.json](REFERENCE_BASELINE.json) 随仓库发布。

真实验收的前置顺序是：官方零实盘授权契约及实际 grant → US paper 身份 → 只读账户对账 → 新鲜行情与 DAY/RTH／退出政策 → 一股模拟委托、撤单终态和累计成交 → 重启／断线恢复。代码测试不能消除前置条件。

可复现检查：

```powershell
& '.\.venv\Scripts\python.exe' -m trading_system doctor
& '.\.venv\Scripts\python.exe' -m trading_system.demo
& '.\.venv\Scripts\python.exe' -m pytest -q
python scripts/verify_reference.py '<Alpha Trading Lab 的绝对路径>'
```

最后一条命令需要本机另有 Alpha Trading Lab 的 checkout；它只读比对哈希，没有该项目时可以跳过，不影响离线测试。

各轮结果见 [VALIDATION.md](VALIDATION.zh-CN.md)。凭据、账户、活动 SQLite 与完整券商响应不得放入上述文档。

