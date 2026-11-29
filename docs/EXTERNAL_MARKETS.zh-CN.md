# 外部市场：各平台的代码分别是什么

[English](EXTERNAL_MARKETS.md)

同一只美股或同一个指数，在不同平台上的代码不同、单位不同、品种类型也不同。本页是这些代码的对照表。它根据各平台自己的合约列表和行情接口整理，读取于 2026-11-29，而不是根据名字：看起来对的代码可能完全是别的东西（见下面关于 `SPX` 的提醒）。

系统只能请求本表里的代码。新增代码之前，必须先核对它的价格和合约记录。

## 每个代码是怎么核对的

| 平台 | 用到的合约列表接口 | 官方文档 |
| --- | --- | --- |
| Hyperliquid | `POST /info`，类型 `perpDexs` 和 `metaAndAssetCtxs` | <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals> |
| OKX | `GET /api/v5/public/instruments?instType=SWAP` | <https://www.okx.com/docs-v5/en/> |
| Kraken Futures | `GET /derivatives/api/v3/tickers` | <https://docs.kraken.com/api/docs/futures-api/trading/get-tickers> |
| 币安（只读行情地址） | `GET /api/v3/exchangeInfo` | <https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only> |

## 英伟达（NVDA）

| 平台 | 代码 | 类型 | 计价 | 2026-11-29 价格 | 成交量字段及单位 | 平台给出的时间 |
| --- | --- | --- | --- | --- | --- | --- |
| Hyperliquid，`xyz` 场 | `xyz:NVDA` | 永续合约 | 美元／股 | 147.97 | `dayNtlVlm`：美元。`openInterest`：股 | 无 |
| Hyperliquid，`io` 场 | `io:NVDA` | 永续合约 | 美元／股 | 148.13 | 同上 | 无 |
| OKX | `NVDA-USDT-SWAP` | 永续合约，正向，USDT 结算 | USDT／股 | 148.11 | `volCcy24h`：股（一张合约一股，`ctVal` 为 1）。美元金额按"股数 × 最新价"近似 | 行情生成的时间，不是最后成交时间 |
| Kraken Futures | `PF_NVDAXUSD` | 永续合约，标的是 `NVDAx:USD`（代币化股票） | 美元／股 | 147.98 | `volumeQuote`：美元 | 最后成交时间 |
| 币安 | `NVDABUSDT` | 现货代币，不是永续合约 | USDT／枚 | 约 148.1 | `quoteVolume`：USDT | 最后成交时间 |

## 纳指 100 与 QQQ

| 平台 | 代码 | 类型 | 计价 | 2026-11-29 价格 | 跟踪什么 |
| --- | --- | --- | --- | --- | --- |
| Hyperliquid，`xyz` 场 | `xyz:XYZ100` | 永续合约 | 指数点位 | 26,642 | 一个大小与纳指 100 相当的指数。平台自己对它跟踪什么的说明还没有读过："纳指 100"应视为假定 |
| OKX | `QQQ-USDT-SWAP` | 永续合约，正向，USDT | USDT／QQQ 份额 | 648.37 | QQQ 基金的份额价格 |
| Kraken Futures | `PF_QQQXUSD` | 永续合约，标的是代币化股票 | 美元／份额 | 648.30 | QQQ 基金的份额价格 |
| 币安 | `QQQBUSDT` | 现货代币 | USDT／枚 | 约 648 | QQQ 基金的份额价格 |

指数点位和基金份额价格是两种刻度：26,642 和 648 描述的是同一个市场。它们只能用涨跌百分比来比较，合成读数就是这么做的。

## 标普 500 与 SPY

| 平台 | 代码 | 类型 | 计价 | 2026-11-29 价格 | 跟踪什么 |
| --- | --- | --- | --- | --- | --- |
| Hyperliquid，`xyz` 场 | `xyz:SP500` | 永续合约 | 指数点位 | 7,286.7 | 标普 500 点位（按大小判断；平台的说明没有读过） |
| OKX | `US500-USDT-SWAP` | 永续合约，正向，USDT | 指数点位 | 7,296.5 | 标普 500 点位。2026 年 9 月上市，成交很少：一天约 4.5 万美元 |
| OKX | `SPY-USDT-SWAP` | 永续合约，正向，USDT | USDT／SPY 份额 | 729.30 | SPY 基金的份额价格 |
| Kraken Futures | `PF_SPYXUSD` | 永续合约，标的是代币化股票 | 美元／份额 | 728.90 | SPY 基金的份额价格 |
| 币安 | `SPYBUSDT` | 现货代币 | USDT／枚 | 约 729 | SPY 基金的份额价格 |

**OKX 上的 `SPX-USDT-SWAP` 不是标普 500。** 它的价格约 0.27 美元，是一个同名的加密货币。它最初是按名字加进来的，后来从价格上发现不对并已移除；现在无法请求它。

## 其他个股

| 股票 | Hyperliquid `xyz` | OKX | Kraken Futures | 币安代币 |
| --- | --- | --- | --- | --- |
| 美光（MU） | `xyz:MU`（645.13） | `MU-USDT-SWAP`（645.61） | `PF_MUUSD`（644.84） | 无 |
| 闪迪（SNDK） | `xyz:SNDK`（85.36） | `SNDK-USDT-SWAP`（85.43） | `PF_SNDKUSD` | 无 |
| 特斯拉、苹果、微软、亚马逊、谷歌、Meta、Coinbase、MicroStrategy | `xyz:<代码>` | `<代码>-USDT-SWAP` | `PF_<代码>XUSD`（没有微软） | `<代码>BUSDT` |

Kraken 上的股票代码在 `USD` 之前带一个 `X`（表示代币化股票），但 `PF_MUUSD` 和 `PF_SNDKUSD` 不带。

## 各家成交量差多少

周六当天各平台自己报告的过去 24 小时成交额，单位美元：

| | Hyperliquid `xyz` | OKX | Kraken Futures | 币安代币 |
| --- | --- | --- | --- | --- |
| 英伟达 | 约 3900 万 | 约 7800 万 | 约 110 万 | 约 530 万 |
| 纳指 100 / QQQ | 约 8700 万 | 约 1100 万 | 约 12 万 | 约 68 万 |
| 标普 500 / SPY | 约 5500 万 | 约 220 万（SPY），5 万（US500） | 约 11 万 | 约 19 万 |
| 美光 | 约 590 万 | 约 2600 万 | 约 6 万 | 无 |
| 闪迪 | 约 1400 万 | 约 9600 万 | 未读取 | 无 |

各平台相差十倍到几百倍。成交少的平台，最后一笔成交可能是几小时之前：读取时 Kraken 的亚马逊永续上一次成交已是八小时前。所以合成读数会剔除最后成交超过五分钟的平台。

## 本机保存的历史

小时线，位于 `<运行目录>/external/history/<平台>/`，每个文件旁有一个 `.json` 说明成交量一列的单位。

| 平台 | 起始 | 说明 |
| --- | --- | --- |
| OKX 个股永续 | 2026-03-04 | 每次向前翻一百根 |
| OKX `US500-USDT-SWAP` | 2026-09-10 | 它的上市日期 |
| Kraken `PF_QQQXUSD`、`PF_SPYXUSD` | 2025-12-22 | |
| Kraken `PF_NVDAXUSD` | 2026-02-18 | |
| Hyperliquid `xyz` | 2026-05-04 | 该服务每个周期只给最近 5,000 根：这不是上市日期 |
| Hyperliquid `io:NVDA` | 2026-10-27 | |
| 币安代币 | 2026-06-11 至 2026-07-07 | 它们的上市日期 |

## 从这里读不到，或尚未确认的

- **币安永续合约**（资金费率、未平仓量）：合约地址拒绝来自美国的请求（HTTP 451）。Binance.US 没有任何股票类产品。
- **Bybit**：拒绝来自这里的请求（HTTP 403）。
- **Coinbase**：它是否有股票或指数永续，还没有从它的文档里确认。目前不从它读取任何东西。
- **芝商所的指数期货**与以上都不是一回事，本系统不读取。
- Hyperliquid 的每个指数合约跟踪什么，是从点位大小推断的，不是读自平台自己的说明。
