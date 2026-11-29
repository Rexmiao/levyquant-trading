# Research ideas

[中文](IDEAS.zh-CN.md)

An idea is a note that research leaves with the trading system: this symbol, this view, for this reason, according to this source, good until this date. This page is the format, for whoever writes a tool that produces such notes.

## What an idea is not

It is not an order and cannot become one by itself. The system shows it, lets you set it aside or mark it as taken up, and lets it expire. If you want to act on it, you record a ticket yourself, and the ticket passes every check and limit as any other does.

This matters most for ideas that come from a language model. Its answer can be wrong, and the same question can get a different answer the next time. So its output stays two steps away from an order: your own decision, and the system's limits.

## The fields

| Field | Required | Form |
| --- | --- | --- |
| `symbol` | yes | A US stock or ETF symbol in capitals, such as `NVDA` or `BRK.B` |
| `direction` | yes | `LONG` (buy or hold), `EXIT` (get out), `WATCH` (keep an eye on it). There is no short view: the system is long only |
| `thesis` | yes | The reason, at most 600 characters. Stored as plain text and only ever shown |
| `source` | yes | Where it comes from: lower-case letters, digits, `-` and `_`, 2 to 40 characters, starting with a letter. For example `tradingagents`, `alpha-lab`, `manual` |
| `valid_until` | yes | `YYYY-MM-DD`, from today to 90 days ahead. The idea expires the day after |
| `reference` | no | The report or file it is based on, at most 240 characters |
| `entry`, `stop`, `target` | no | Prices as text, such as `"99.50"`: where the source would buy, where it calls the idea wrong, what it expects. For `LONG` they must rise in that order. Shown with the idea; the entry is offered to the ticket form as a limit you can change |
| `confidence` | no | `LOW`, `MEDIUM` or `HIGH`, as the source states it. The system does nothing with it but show it |

Any other field makes the idea refused. A quantity or an order type has no place in an idea. The three price levels are the source's view, not an order: nothing is sent at them.

## A file for `idea-import`

A JSON list of 1 to 50 ideas, in UTF-8, at most 200,000 bytes:

```json
[
  {
    "symbol": "NVDA",
    "direction": "LONG",
    "thesis": "Data-centre demand is still ahead of supply; the analysts disagreed on valuation.",
    "source": "tradingagents",
    "valid_until": "2026-12-15",
    "reference": "reports/NVDA_2026-11-28.md",
    "entry": "182.00",
    "stop": "171.00",
    "target": "205.00",
    "confidence": "MEDIUM"
  }
]
```

```powershell
python -m trading_system --runtime-dir "$env:LOCALAPPDATA\TradingSystem\runtime" idea-import C:\path\to\ideas.json
```

Each idea is checked on its own. The answer says how many were recorded, how many were already there, and which were refused and why (by position in the list, counting from 0). The same idea from the same source on the same day is recorded once, so importing a file twice does no harm.

## For the author of a research tool

- Write the file; do not call the trading system's code. The file is the whole interface.
- Give every idea an end date that matches how long its reasons can be expected to hold. A view formed on today's news is not a view for three months.
- Put the reasoning in the report and point to it with `reference`; `thesis` is the one or two sentences a person reads first.
- The system does not verify the content. It checks the form, and it shows where the idea came from.
