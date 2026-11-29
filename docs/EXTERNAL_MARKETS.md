# External markets: which code means what, on which venue

[中文](EXTERNAL_MARKETS.zh-CN.md)

The same US stock or index is listed on several venues under different codes, in different units and as different kinds of instrument. This page is the reference for those codes. It is built from each venue's own instrument list and ticker, read on 2026-11-29, not from the names: a code that merely looks right can be something else entirely (see the warning about `SPX` below).

Only codes in this table can be requested by the system. A new code is added only after its price and its instrument record have been checked.

## How each code was checked

| Venue | Instrument list used | Official documentation |
| --- | --- | --- |
| Hyperliquid | `POST /info` with `perpDexs` and `metaAndAssetCtxs` | <https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals> |
| OKX | `GET /api/v5/public/instruments?instType=SWAP` | <https://www.okx.com/docs-v5/en/> |
| Kraken Futures | `GET /derivatives/api/v3/tickers` | <https://docs.kraken.com/api/docs/futures-api/trading/get-tickers> |
| Binance (market-data-only host) | `GET /api/v3/exchangeInfo` | <https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only> |

## Nvidia (NVDA)

| Venue | Code | Kind | Quoted in | Price on 2026-11-29 | Volume field and its unit | Time given by the venue |
| --- | --- | --- | --- | --- | --- | --- |
| Hyperliquid, venue `xyz` | `xyz:NVDA` | perpetual | USD per share | 147.97 | `dayNtlVlm`: US dollars. `openInterest`: shares | none |
| Hyperliquid, venue `io` | `io:NVDA` | perpetual | USD per share | 148.13 | as above | none |
| OKX | `NVDA-USDT-SWAP` | perpetual, linear, settled in USDT | USDT per share | 148.11 | `volCcy24h`: shares (one contract is one share, `ctVal` 1). Dollars are shares times the last price, an approximation | when the ticker was produced, not the last trade |
| Kraken Futures | `PF_NVDAXUSD` | perpetual on the pair `NVDAx:USD` (a tokenised share) | USD per share | 147.98 | `volumeQuote`: US dollars | time of the last trade |
| Binance | `NVDABUSDT` | spot token, not a perpetual | USDT per token | about 148.1 | `quoteVolume`: USDT | time of the last trade |

## Nasdaq-100 and QQQ

| Venue | Code | Kind | Quoted in | Price on 2026-11-29 | What it follows |
| --- | --- | --- | --- | --- | --- |
| Hyperliquid, venue `xyz` | `xyz:XYZ100` | perpetual | index points | 26,642 | An index of about the size of the Nasdaq-100. The venue's own statement of what it tracks has not been read: treat "Nasdaq-100" as an assumption |
| OKX | `QQQ-USDT-SWAP` | perpetual, linear, USDT | USDT per QQQ share | 648.37 | the QQQ fund's share price |
| Kraken Futures | `PF_QQQXUSD` | perpetual on a tokenised share | USD per share | 648.30 | the QQQ fund's share price |
| Binance | `QQQBUSDT` | spot token | USDT per token | about 648 | the QQQ fund's share price |

Index points and a fund's share price are different scales: 26,642 and 648 describe the same market. They can only be compared as percentage moves, which is what the composite reading does.

## S&P 500 and SPY

| Venue | Code | Kind | Quoted in | Price on 2026-11-29 | What it follows |
| --- | --- | --- | --- | --- | --- |
| Hyperliquid, venue `xyz` | `xyz:SP500` | perpetual | index points | 7,286.7 | the S&P 500 level (by its size; the venue's statement has not been read) |
| OKX | `US500-USDT-SWAP` | perpetual, linear, USDT | index points | 7,296.5 | the S&P 500 level. Listed in September 2026 and thinly traded: about 45,000 USD a day |
| OKX | `SPY-USDT-SWAP` | perpetual, linear, USDT | USDT per SPY share | 729.30 | the SPY fund's share price |
| Kraken Futures | `PF_SPYXUSD` | perpetual on a tokenised share | USD per share | 728.90 | the SPY fund's share price |
| Binance | `SPYBUSDT` | spot token | USDT per token | about 729 | the SPY fund's share price |

**`SPX-USDT-SWAP` on OKX is not the S&P 500.** It trades at about 0.27 USD and is a crypto token that shares the ticker. It was added by name at first, found out by its price, and removed; it cannot be requested.

## Other stocks

| Stock | Hyperliquid `xyz` | OKX | Kraken Futures | Binance token |
| --- | --- | --- | --- | --- |
| Micron (MU) | `xyz:MU` (645.13) | `MU-USDT-SWAP` (645.61) | `PF_MUUSD` (644.84) | none |
| SanDisk (SNDK) | `xyz:SNDK` (85.36) | `SNDK-USDT-SWAP` (85.43) | `PF_SNDKUSD` | none |
| Tesla, Apple, Microsoft, Amazon, Alphabet, Meta, Coinbase, MicroStrategy | `xyz:<TICKER>` | `<TICKER>-USDT-SWAP` | `PF_<TICKER>XUSD` (no Microsoft) | `<TICKER>BUSDT` |

On Kraken the stock codes end in `X` before `USD` (a tokenised share) except `PF_MUUSD` and `PF_SNDKUSD`, which do not.

## How much trades where

Volume over the previous 24 hours on a Saturday, in US dollars, as each venue reported it:

| | Hyperliquid `xyz` | OKX | Kraken Futures | Binance token |
| --- | --- | --- | --- | --- |
| Nvidia | about 39 million | about 78 million | about 1.1 million | about 5.3 million |
| Nasdaq-100 / QQQ | about 87 million | about 11 million | about 0.12 million | about 0.68 million |
| S&P 500 / SPY | about 55 million | about 2.2 million (SPY), 0.05 million (US500) | about 0.11 million | about 0.19 million |
| Micron | about 5.9 million | about 26 million | about 0.06 million | none |
| SanDisk | about 14 million | about 96 million | not read | none |

Venues differ by a factor of ten to several hundred. On the thin ones the last trade can be hours old: on Kraken the Amazon perpetual had last traded eight hours before it was read. That is why the composite reading leaves out a venue whose last trade is older than five minutes.

## History saved on this computer

Hourly candles, under `<runtime>/external/history/<venue>/`, each with a `.json` note stating the unit of its volume column.

| Venue | From | Note |
| --- | --- | --- |
| OKX stock perpetuals | 2026-03-04 | pages backwards a hundred candles at a time |
| OKX `US500-USDT-SWAP` | 2026-09-10 | its listing date |
| Kraken `PF_QQQXUSD`, `PF_SPYXUSD` | 2025-12-22 | |
| Kraken `PF_NVDAXUSD` | 2026-02-18 | |
| Hyperliquid `xyz` | 2026-05-04 | the service gives only the latest 5,000 candles of an interval: this is not the listing date |
| Hyperliquid `io:NVDA` | 2026-10-27 | |
| Binance tokens | 2026-06-11 to 2026-07-07 | their listing dates |

## Not available from here, or not established

- **Binance perpetuals** (funding rate, open interest): the futures host refuses requests from the United States (HTTP 451). Binance.US lists no stock product at all.
- **Bybit**: refuses requests from here (HTTP 403).
- **Coinbase**: whether it lists stock or index perpetuals has not been established from its documentation. Nothing is read from it.
- **Index futures on CME** are a different thing from all of the above and are not read by this system.
- What each Hyperliquid index contract tracks has been inferred from its level, not read from the venue's own description.
