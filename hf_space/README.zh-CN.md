# Lévy Quant 交易系统：下单台演示

[English](README.md) · **简体中文**

公开地址：<https://trading.levyquant.ai>。这是介绍 [Lévy Quant 交易系统](https://github.com/Rexmiao/levyquant-trading) 的静态页面。该系统是一个运行在本机的美股模拟交易后台；页面上有一个演示，展示它的订单校验和止损判定。

- 演示用 Pyodide 在访客的浏览器里运行系统自己的订单与止损模块（`orders.py`、`options.py`、`triggers.py`、`policy.py`）。它们由 `scripts/build_space.py` 从仓库原样复制而来，页面加载时会核对哈希。
- 演示里的价格是合成的。不向任何地方发送任何东西。不涉及券商、账户、行情，也没有服务器端代码。
- “一键面板”一节是一段循环 GIF：作者另一个单独程序的面板，在本机把 MU 2026-12-09 的真实 1 分钟行情回放进去录下来的。页面上只有这张图片，不带行情数据，也不带那个程序的代码。
- 下单引擎本身从不托管在网上。它运行在使用者自己的电脑上。

仅限模拟盘，实盘交易没有实现。本项目与 moomoo、富途、VeighNa 项目没有关联。不构成投资建议。
