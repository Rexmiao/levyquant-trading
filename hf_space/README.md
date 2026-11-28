---
title: Lévy Quant Trading System
emoji: 🧭
colorFrom: green
colorTo: blue
sdk: static
pinned: false
license: mit
datasets: []
models: []
short_description: Order-desk demo for a local paper-trading system
---

# Lévy Quant Trading System: order desk demo

**English** · [简体中文](README.zh-CN.md)

Live at <https://trading.levyquant.ai>. A static page about the [Lévy Quant Trading System](https://github.com/Rexmiao/levyquant-trading), a local paper-trading back end for US stocks, with a demo of its order checks and stop logic.

- The demo runs the system's own Python modules for orders and stops (`orders.py`, `options.py`, `triggers.py`, `policy.py`) in the visitor's browser with Pyodide. They are copied unchanged from the repository by `scripts/build_space.py`, and the page checks their hashes when it loads.
- Prices in the demo are synthetic. Nothing is sent anywhere. No broker, no account, no market data and no server-side code are involved.
- The order engine itself is never hosted. It runs on the user's own computer.

Paper trading only. Live trading is not implemented. Not affiliated with moomoo, Futu or the VeighNa project. Not investment advice.
