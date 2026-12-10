"use strict";
/* The demo runs the trading system's own Python modules in this browser tab (Pyodide).
   Prices are synthetic. Network requests: the page's own files, web fonts, and the Python runtime from a CDN.
   Nothing the visitor types is sent anywhere. */

const PYODIDE = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/";
const REPO = "https://github.com/Rexmiao/levyquant-trading";
const MODULES = ["orders.py", "options.py", "triggers.py", "policy.py"];

const ZH = {
  "skip": "跳到演示",
  "nav.demo": "演示", "nav.how": "工作方式", "nav.new": "现在能做什么", "nav.verified": "已验证的范围", "nav.run": "自己运行",
  "hero.eyebrow": "仅限模拟盘 · 开源 · 运行在你自己的电脑上",
  "hero.title": "一个可以读、可以跑、可以核对的交易后台。",
  "hero.lead": "Lévy Quant 交易系统运行在你自己的电脑上，连接 moomoo 模拟账户。它采集五分钟 K 线、生成信号、执行你自己设定的限额、下单，并把每一张订单与券商逐一对账。",
  "hero.status.label": "状态。",
  "hero.status": "仅限模拟盘，实盘交易没有实现。2026-11-30，本系统在真实模拟账户上跑完了第一个常规交易时段：一笔买入，在选定的时间发出并成交，收盘前任务也运行了。卖出、止损触发、带着持仓重启，在真实账户上都还没见过，只做过离线测试（假券商）。",
  "hero.try": "试试下单台", "hero.source": "GitHub 源码",
  "demo.eyebrow": "演示 · 合成价格 · 不连券商",
  "demo.title": "写一张订单，看系统究竟会怎么处理它。",
  "demo.lead": "这里在你的浏览器里运行系统自己的订单校验和止损判定代码。价格是为演示编的。你输入的内容只留在这个标签页里：不涉及任何订单、账户或券商。运行这些代码的 Python 运行环境会在你看到这一节时从公共 CDN 下载（约 10 MB）。",
  "engine.idle": "看到演示这一节时才会加载订单逻辑。",
  "engine.loading": "正在加载订单逻辑（约 10 MB，只需一次）…",
  "engine.ready": "订单逻辑已加载：与本页构建时记录的哈希一致",
  "engine.mismatch": "演示文件与构建时记录的哈希不一致，演示已关闭。",
  "engine.retry": "重试",
  "engine.ready.unverified": "订单逻辑已加载",
  "engine.failed": "订单逻辑没能加载，下面的演示不可用。页面其余内容不受影响。",
  "ticket.title": "1 · 你的票据",
  "preset.limit": "限价买入", "preset.stop": "止损", "preset.trail": "跟踪止损", "preset.refused": "会被拒绝的一张",
  "f.side": "方向", "f.quantity": "股数", "f.symbol": "代码", "f.type": "订单类型",
  "type.LIMIT": "限价", "type.STOP": "止损", "type.STOP_LIMIT": "止损限价", "type.TRAILING_STOP": "跟踪止损",
  "type.TRAILING_STOP_LIMIT": "跟踪止损限价", "type.MARKET": "市价",
  "f.limit": "限价（美元）", "f.stop": "止损价（美元）", "f.trailtype": "跟踪方式", "f.trailvalue": "跟踪距离",
  "trail.AMOUNT": "金额（美元）", "trail.PERCENT": "百分比", "f.offset": "限价偏移（美元）", "f.cap": "最多花多少（美元）",
  "limits.title": "你的限额：改一改，看看哪些会被拒绝（真实系统对这些没有默认值）",
  "limits.qty": "每单最多股数", "limits.usd": "每张买单最多美元", "limits.working": "同时在途的买单数", "limits.already": "已经在途的买单数",
  "verdict.title": "2 · 下单台的答复",
  "verdict.wait": "订单逻辑加载完成后，答复会显示在这里。",
  "verdict.ok": "接受。", "verdict.ok.text": "这是程序生成的确切文字，你确认的就是它（原文为英文）：",
  "verdict.no": "拒绝。", "verdict.code": "代码返回的原因：",
  "verdict.native": "原生", "verdict.synthetic": "合成",
  "verdict.native.note": "模拟账户直接接受这类订单。确认之后，正在运行的盯盘循环会先把它写入本机账本，再发给券商。",
  "verdict.synthetic.note": "模拟账户不接受这类订单。程序自己盯着报价，条件满足时再发一张限价单。程序或行情没在运行、系统被暂停、或不在常规交易时段时，它不提供任何保护；它只在当日有效。",
  "verdict.gap": "演示里少一项检查：策略自己在交易的代码，真实下单台会拒绝它的买入票据。",
  "verdict.generic": "订单校验拒绝了这张票据。",
  "verdict.mode": "只提醒方式下，这张票据只会被记录。半自动方式下要等你确认。全自动方式下提交即确认。",
  "verdict.id": "订单内容的指纹",
  "walk.title": "4 · 看止损怎么工作",
  "mirror.title": "3 · 同一张票据在终端里", "mirror.lead": "在你自己的电脑上，不用填表单，输入的就是这一行。它随上面的票据实时变化，下面是这条命令打印出来的内容。",
  "mirror.run": "在下面的终端里运行它", "mirror.wait": "订单逻辑加载完成后，这里显示命令的输出。",
  "mirror.note": "运行之前不会记录任何东西。命令行比表单多知道两件事：这个标签页里已经记录的票据，以及策略管理的代码（默认是 NVDA）不接受买入票据。市价单目前还不是这条命令的选项。",
  "walk.lead": "止损并不挂在券商那里。程序大约每 5 秒看一次报价，然后做决定。选一种行情：",
  "sc.rally": "先涨后回落", "sc.slide": "缓慢下跌", "sc.gap": "跳空越过止损", "sc.stale": "报价中断",
  "walk.start": "起始价格", "walk.replay": "重放", "walk.log": "每一步的决定",
  "log.t": "时间", "log.quote": "报价", "log.level": "止损位", "log.decision": "决定",
  "legend.price": "报价（合成）", "legend.level": "止损位", "legend.child": "子单限价",
  "chart.caption": "合成价格，每 5 秒一个报价。空心点表示程序不能使用的报价。",
  "out.fired": "已触发。", "out.fired.at": "第 {t} 秒，报价 {price} 已到达或越过止损位 {stop}。",
  "out.child": "程序会发出这张子单（如果是卖出，前提是这些股票是它自己买入的）：",
  "out.marketable": "这个限价在当前报价下可以成交。",
  "out.gap": "报价已经越过了保护限价 {limit}，这张子单多半不会成交。程序会如实报告，不会自动追价。这就是保护限价的代价：它限定了成交价，但可能不成交。",
  "out.childerror": "已触发，但子单建不出来（{code}）。真实系统会把票据记为已触发、未发出，并写明仓位没有受到保护。",
  "out.never": "这段行情里止损位没有被触及，什么都没发。",
  "out.unprotected": "有 {s} 秒没有可用报价，这段时间里无论价格怎么走，止损都无法触发。真实系统在连续 60 秒没有可用报价后，会把这张票据标为“未在保护”。",
  "out.error": "这张票据无法判定（{code}）。真实系统会结束它，并写明它没有在保护。",
  "out.buyside": "这是买入方向的触发单，所以行情被镜像成了上涨的版本。",
  "act.HOLD": "盯盘中：报价可用，未到止损位", "act.HOLD_STALE": "没有可用报价（缺失或已过 5 秒）：不触发，止损位不移动",
  "act.HOLD_FUTURE": "报价时间超前于本机时钟：不触发", "act.FIRE": "到达止损位：触发，且只触发一次",
  "act.FIRE_CHILD_REJECTED": "已触发，但子单建不出来", "act.unprotected": "未在保护",
  "aria.sections": "章节", "aria.examples": "示例", "aria.scenarios": "行情情景", "aria.theme": "切换深色与浅色",
  "title": "Lévy Quant 交易系统 · 下单台演示",
  "how.eyebrow": "工作方式", "how.title": "代码遵守的六条规则",
  "how.1.t": "三种运行方式", "how.1.b": "只提醒：只记录本来会怎么做。半自动：显示确切的订单，等你确认。全自动：自行发出。底下的策略引擎是同一个。",
  "how.2.t": "限额由你给出", "how.2.b": "每单股数、每张买单的美元上限、同时在途的订单数，来自你写的一个文件。没有这个文件，订单票据会被拒绝。",
  "how.3.t": "先记账后下单", "how.3.b": "盯盘循环发出的每张订单都先写入本机账本，再调用券商。不会重复发送；结果未知的订单会阻止后续发送，直到对账查明。",
  "how.4.t": "只管自己的仓位", "how.4.b": "它最多卖出自己买入的股数，不是它创建的订单一律不碰。同一只股票不分彼此，所以程序在交易的股票不要再手工买卖。",
  "how.5.t": "止损是合成的", "how.5.b": "模拟账户只接受限价单和市价单。止损和跟踪止损由本程序盯着，所以程序或行情没在运行、系统被暂停、或不在常规交易时段时不提供任何保护，并且只在当日有效。它会在票据上写明。",
  "how.6.t": "不碰实盘", "how.6.b": "你用券商自己的工具登录，取消交易权限、不选任何账户。登录信息里一旦带有其中任何一项，程序就停止。",
  "new.eyebrow": "第一个模拟交易日之后新增的", "new.title": "系统现在能做什么",
  "new.lead": "这些都在你自己的电脑上运行，不在这个页面上：上面的演示只包含订单检查和止损逻辑。其中哪些在真实模拟账户上见过，见下面的表。",
  "new.1.t": "到点才发出的订单", "new.1.b": "限价票据可以带一个常规时段内的时间。你现在确认，盯盘循环到点才发出，只发一次，届时照常做每一项检查。错过的时间不补发。",
  "new.2.t": "买入和退出一起记", "new.2.b": "买入票据可以连同止损一起记，想要的话再加目标价。买入全部成交后退出才开始盯；哪个价位先到，就只发那一张卖单。",
  "new.3.t": "止损不会被一次点击撤掉", "new.3.b": "撤回一张正在保护持仓的止损要再问一遍，稳妥的回答排在前面。撤回之后，手机会收到一条：这些股票现在没有止损。",
  "new.4.t": "夜盘：只提醒，不交易", "new.4.b": "纽约时间 20:00 到次日 04:00，采集程序读取夜盘价格。价格提醒到价、或价格跌破上一个交易日的止损价时，手机会响。它不发任何订单：模拟账户在夜盘不接受订单。",
  "new.5.t": "保证金是一个开关，默认关", "new.5.b": "买入按现金检查。只有你在限额里打开保证金，票据里的股票买入才改为按券商给出的购买力检查；其他限额照旧，亏损可能超过你的现金。",
  "new.6.t": "当日复盘", "new.6.b": "一条命令、手机上的一个词、或面板上的一栏，说出账本当天记下了什么、哪些事需要看：被撤回的止损、当日亏损到线、中断的策略采集。",
  "new.7.t": "每隔几秒记录一次报价", "new.7.b": "一个独立的程序大约每五秒把所关注代码的报价写进本机文件，留着以后研究。它不是逐笔数据，只留在你的电脑上，也没有任何通向订单的路径。",
  "new.8.t": "一个启动文件，一个盯盘循环", "new.8.b": "双击一次，哪个部分没在运行就启动哪个：采集、盯盘、报价记录、面板。同一个文件夹的第二个盯盘循环会被拒绝，正在运行的那个不受影响。",
  "nav.panel": "一键面板",
  "oc.eyebrow": "一键面板 · 在你自己电脑上的单独程序",
  "oc.title": "突破就买，买到后按你定的规则卖。",
  "oc.lead": "一个小窗口，一次盯一只股票。框①定什么时候买：马上买，或者成交价一涨过你设的价位就买。框②定拿到股票以后怎么出：一条止损，加一个按盈亏比算出的止盈。最下面一个按钮把整套计划挂上去。",
  "oc.note.label": "它是什么。",
  "oc.note": "一个单独的程序，不属于这个仓库，代码不公开。它按作者拿到的一个早先的交易工具的规则来写，可以连模拟账户，也可以连真实账户。它有每笔买入的上限，当天亏到设定的数就不再买。",
  "oc.alt": "一键面板的窗口：2026年12月9日 MU 突破后在 731.38 买入，3分钟破低止损盯着，1:1 止盈在 739.58 卖出。",
  "oc.caption": "这是面板自己的窗口和规则，录制时把 MU 在 2026年12月9日的真实 1 分钟行情回放进去。10:42 价格涨过 731.01，以 731.38 买入 6 股；之后由 3 分钟破低止损和 1:1 止盈（739.39）一起盯着，11:06 止盈先到，以 739.58 卖出。回放里订单按当时的价格成交，不经过券商；账户那一栏换成了日期，不显示账户。",
  "oc.r1.t": "固定止损，或只往上挪的止损",
  "oc.r1.b": "“跌破价格”是你自己填的止损，永远不动。“3分破低”“5分破低”把止损放在这类 K 线最近一个确认的波段低点减半个 ATR(14)，每走出一个更高的低点就往上挪，只升不降。拿到股票以后，也还可以把止损改成一个固定价。",
  "oc.r2.t": "止盈在买入成交时定下",
  "oc.r2.b": "止盈价 = 买入价 + 盈亏比 ×（买入价 − 当时的止损位）。成交价和止损位一有就算一次，之后止损往上挪，止盈也不跟着变。",
  "oc.r3.t": "只卖一次，哪个先到算哪个",
  "oc.r3.b": "止损和止盈盯的是同一批股票，先到的那个一次全卖，只卖一次。它只卖自己买的股数；已经有规则在运行时，突破买入不能再叠加。",
  "ver.eyebrow": "证据分开记录","ver.title": "哪些验证过，哪些没有",
  "ver.real.t": "在真实模拟账户上验收过", "ver.real.b": "账户的只读对账。一张 1 股限价买单被受理、读回并撤销。2026-11-30 盯盘循环运行了一个完整的常规时段：一张买入票据在选定的时间发出并全部成交，报价时效规则在真实报价下通过，当日亏损停止、收盘前任务、当日复盘、报价记录程序都运行过，并从行情方读到了夜盘价格。",
  "ver.off.t": "只做过离线测试", "ver.off.b": "卖出、止损或目标价触发、买入连同退出、跟踪止损、保证金开关、夜盘提醒到价、期权订单、重启与恢复。用的是假券商和假报价。",
  "ver.none.t": "哪里都还没有验证", "ver.none.b": "真实账户上的卖出、带着持仓重启、交易时段内的全自动方式，以及连续多个交易日。",
  "ver.note": "离线测试通过，不代表真实服务的行为相同。本页的演示同样是离线逻辑：它展示的是规则，不是交易记录。目前没有任何业绩可以报告。",
  "run.eyebrow": "自己运行", "run.title": "下单引擎从不托管在网上。它运行在你的账户所在的地方：你自己的电脑。",
  "run.lead": "代码、测试和文档以 MIT 许可证公开。你的账户、账本、行情和凭据留在你自己的电脑上。",
  "run.setup": "安装指南", "run.validation": "验证记录", "run.hub": "Lévy Quant 主页",
  "term.title": "命令行，就在浏览器里",
  "term.lead": "在你自己的电脑上，这个系统是在终端里操作的。这里是同样的票据命令，回复也一样：校验用的是系统自己的代码。不同之处在于：票据只存在这个浏览器标签页里，没有券商、没有账户，也没有盯盘循环在运行，所以什么都不会发出。回复里的时间来自固定的演示时钟，从 2026-01-05 纽约时间 10:00（UTC 15:00）开始，不是今天的日期。",
  "term.refused": "被拒绝", "term.run": "运行",
  "term.note": "使用的限额就是上面演示里“你的限额”那几项。需要你自己的电脑和模拟账户的命令，比如 watch、paper-accept、option-check，这里会说明，但不能在浏览器里运行。",
  "aria.commands": "示例命令", "aria.screen": "终端输出", "aria.command": "命令",
  "term.help": "可用的命令：\n  ticket --symbol AMD --side BUY --quantity 100 --type LIMIT --limit-price 99.50 --max-notional 12000\n      记录一张票据。此时什么都不发。\n  tickets                    列出票据\n  ticket-confirm <ticket_id>  确认一张票据\n  ticket-cancel <ticket_id>   撤回一张还没发出的票据\n  status                     查看状态\n  clear                      清屏\n订单类型：LIMIT、STOP、STOP_LIMIT、TRAILING_STOP、TRAILING_STOP_LIMIT。\n止损类用 --stop-price，跟踪止损用 --trail-type AMOUNT|PERCENT 和 --trail-value。\n按上方向键可以调出之前的命令。",
  "term.local": "{command} 是真实的命令，但它需要你自己的电脑、券商的官方工具和你的模拟账户，不能在浏览器里运行。安装方法见下面的安装指南。",
  "term.unknown": "没有 {command} 这条命令。输入 help 查看可用的命令。",
  "term.loading": "正在加载订单逻辑（约 10 MB，只需一次），加载完会自动运行这条命令…",
  "term.fill.confirm": "填入：确认这张票据", "term.fill.withdraw": "填入：撤回这张票据",
  "foot.1": "本项目与 moomoo、富途、VeighNa 项目没有关联，也未获其认可；这些名称归各自所有者所有。",
  "foot.2": "用于学习和研究的软件，按现状提供。本页的任何内容都不构成投资建议。",
  "prov": "演示加载的是本页构建时从仓库复制的这几个文件（可能落后于主分支）：",
  "prov.unverified": "演示加载了订单模块的副本；这次没能核对它们与仓库是否一致。",
};
const EN_EXTRA = {
  "engine.ready": "Order logic loaded: the copies match the hashes recorded when this page was built",
  "engine.mismatch": "The demo files do not match the hashes recorded when this page was built, so the demo is switched off.",
  "engine.retry": "Try again", "engine.loading": "Loading the order logic (about 10 MB, once)…",
  "engine.ready.unverified": "Order logic loaded",
  "engine.failed": "The order logic could not be loaded, so the demo below is unavailable. The rest of the page is unaffected.",
  "verdict.ok": "Accepted.", "verdict.ok.text": "This is the exact text the program generates. It is what you would confirm:",
  "verdict.no": "Refused.", "verdict.code": "Reason returned by the code:",
  "verdict.native": "NATIVE", "verdict.synthetic": "SYNTHETIC",
  "verdict.native.note": "The paper account takes this order type directly. Once you confirm, the running watch loop writes it to the local ledger first, then sends it to the broker.",
  "verdict.synthetic.note": "The paper account does not take this order type. The program watches quotes itself and sends a limit order when the trigger fires. It protects nothing while the program or its quotes are not running, while the system is paused, or outside regular trading hours, and it ends with the trading day.",
  "verdict.gap": "One check is missing from this demo: the real desk also refuses a buy ticket for a symbol its own strategy trades.",
  "verdict.generic": "The order checks refused this ticket.",
  "verdict.mode": "In alert-only mode this ticket is only recorded. In confirm-before-send mode it waits for you. In fully automatic mode it is confirmed at once.",
  "verdict.id": "fingerprint of the order's contents",
  "legend.price": "Quote (synthetic)", "legend.level": "Stop level", "legend.child": "Child order limit",
  "chart.caption": "Synthetic prices, one quote every 5 seconds. Hollow points are quotes the program cannot use.",
  "out.fired": "Fired.", "out.fired.at": "At {t} s the quote {price} was at or past the stop level {stop}.",
  "out.child": "The program would send this child order (a sell only if it had itself bought the shares):",
  "out.marketable": "At the current quote this limit can fill.",
  "out.gap": "The quote is already beyond the protected limit {limit}, so this child order will probably not fill. The program reports that and does not chase the price. That is the cost of a protected limit: it bounds the price, and it may not fill.",
  "out.childerror": "Fired, but no child order could be built ({code}). The real system records the ticket as fired with nothing sent, and says the position is not protected.",
  "out.never": "The stop level was not reached on this path. Nothing was sent.",
  "out.unprotected": "For {s} seconds there was no usable quote. During that time the stop could not fire, whatever the price did. After 60 seconds without one, the real system marks the ticket as NOT protecting.",
  "out.error": "This ticket cannot be evaluated ({code}). The real system ends it and says it is not protecting.",
  "out.buyside": "This is a buy-side trigger, so the path is mirrored into a rising one.",
  "act.HOLD": "Watching: quote usable, level not reached", "act.HOLD_STALE": "No usable quote (missing or 5+ seconds old): does not fire, level does not move",
  "act.HOLD_FUTURE": "Quote stamped ahead of the local clock: does not fire", "act.FIRE": "Level reached: fires, once only",
  "act.FIRE_CHILD_REJECTED": "Fired, but no child order could be built", "act.unprotected": "NOT protecting",
  "term.help": "Commands:\n  ticket --symbol AMD --side BUY --quantity 100 --type LIMIT --limit-price 99.50 --max-notional 12000\n      Record a ticket. Nothing is sent.\n  tickets                    List tickets\n  ticket-confirm <ticket_id>  Confirm a ticket\n  ticket-cancel <ticket_id>   Withdraw a ticket that has not been sent\n  status                     Show the state\n  clear                      Clear the screen\nOrder types: LIMIT, STOP, STOP_LIMIT, TRAILING_STOP, TRAILING_STOP_LIMIT.\nStops take --stop-price; trailing stops take --trail-type AMOUNT|PERCENT and --trail-value.\nThe up arrow recalls earlier commands.",
  "term.local": "{command} is a real command, but it needs your own computer, the broker's official tool and your paper account, so it cannot run in a browser. See the set-up guide below.",
  "term.unknown": "There is no command {command}. Type help for the commands.",
  "mirror.wait": "The command's output appears here once the order logic has loaded.",
  "term.loading": "Loading the order logic (about 10 MB, once). This command runs as soon as it is there…",
  "term.fill.confirm": "Fill in: confirm this ticket", "term.fill.withdraw": "Fill in: withdraw this ticket",
  "prov": "The demo loaded copies of these repository files, taken when this page was built (they may lag behind the main branch):",
  "prov.unverified": "The demo loaded its copies of the order modules; this time they could not be checked against the repository.",
};
const CODES = {
  QUANTITY_EXCEEDS_POLICY: ["More shares than your per-order limit allows.", "股数超过了你设定的每单上限。"],
  NOTIONAL_CAP_EXCEEDS_POLICY: ["The ticket's own cost cap is above your per-order USD limit.", "票据自己的花费上限高于你设定的每单美元上限。"],
  NOTIONAL_EXCEEDS_CAP: ["At this price the order would cost more than the cap written on the ticket.", "按这个价格，订单的花费会超过票据上写的上限。"],
  TOO_MANY_WORKING_ORDERS: ["You already have as many working buy orders as your limit allows.", "在途的买单数量已经达到你设定的上限。"],
  MARKET_ORDERS_NOT_AVAILABLE_YET: ["Market-order tickets are not available yet: the execution path sends limit orders only.", "市价票据尚未开放：执行路径目前只发限价单。"],
  MISSING_FIELD_FOR_ORDER_TYPE: ["A field this order type needs is empty.", "这种订单类型需要的某个字段是空的。"],
  FIELD_NOT_ALLOWED_FOR_ORDER_TYPE: ["A field was given that this order type does not use.", "填了这种订单类型不使用的字段。"],
  INVALID_QUANTITY: ["Shares must be a whole number from 1 to 10,000.", "股数必须是 1 到 10000 之间的整数。"],
  INVALID_LIMIT_OFFSET: ["The limit offset is not a valid amount on the tick grid.", "限价偏移不是最小报价单位上的有效金额。"],
  INVALID_SIDE: ["The side must be BUY or SELL.", "方向必须是 BUY 或 SELL。"],
  INVALID_WORKING_ORDER_COUNT: ["Buy orders already working must be a whole number of 0 or more.", "已经在途的买单数必须是不小于 0 的整数。"],
  INVALID_LIMIT_PRICE: ["The limit price is not a valid price on the tick grid.", "限价不是最小报价单位上的有效价格。"],
  INVALID_STOP_PRICE: ["The stop price is not a valid price on the tick grid.", "止损价不是最小报价单位上的有效价格。"],
  INVALID_TRAIL_VALUE: ["The trail distance is not valid.", "跟踪距离无效。"],
  INVALID_MAX_NOTIONAL: ["The cost cap is not a valid amount (above 0, at most 1,000,000).", "花费上限不是有效金额（大于 0，不超过 1000000）。"],
  INVALID_SYMBOL: ["The symbol is not a plain US ticker.", "代码不是普通的美股代码。"],
  LIMIT_ON_WRONG_SIDE_OF_STOP: ["For a stop-limit, the limit must be on the far side of the stop.", "止损限价单的限价必须在止损价的外侧。"],
  INVALID_TICKET_FIELDS: ["The ticket could not be read.", "这张票据无法读取。"],
  INVALID_POLICY_QUANTITY: ["Most shares per order must be a whole number from 1 to 10,000.", "每单最多股数必须是 1 到 10000 之间的整数。"],
  INVALID_POLICY_NOTIONAL: ["The per-order USD limit is not a valid amount.", "每单美元上限不是有效金额。"],
  INVALID_POLICY_WORKING_ORDERS: ["Working buy orders at once must be a whole number from 1 to 100.", "同时在途的买单数必须是 1 到 100 之间的整数。"],
};
// Generous starting limits so a visitor can try realistic sizes; the checks are the same at any size.
const BASE = { symbol: "DEMO", max_quantity_per_order: 2000, max_notional_per_order: "200000", max_working_orders: 1, working_buy_orders: 0 };
const PRESETS = {
  limit: { ...BASE, side: "BUY", quantity: 500, order_type: "LIMIT", limit_price: "99.50", max_notional: "50000" },
  stop: { ...BASE, side: "SELL", quantity: 500, order_type: "STOP", stop_price: "97.00", max_notional: "50000" },
  trail: { ...BASE, side: "SELL", quantity: 500, order_type: "TRAILING_STOP", trail_type: "AMOUNT", trail_value: "2", max_notional: "50000" },
  refused: { ...BASE, side: "BUY", quantity: 2500, order_type: "LIMIT", limit_price: "50.00", max_notional: "150000" },
};
const usable = (multipliers) => multipliers.map((m) => ({ m, age: 0 }));
const SCENARIOS = {
  rally: usable([1, 1.004, 1.009, 1.015, 1.022, 1.03, 1.037, 1.045, 1.052, 1.058, 1.06, 1.057, 1.052, 1.046, 1.041, 1.036, 1.03, 1.024, 1.018, 1.012, 1.006, 1, 0.994, 0.988, 0.98, 0.972, 0.965, 0.958]),
  slide: usable([1, 0.998, 0.995, 0.993, 0.99, 0.987, 0.984, 0.981, 0.978, 0.975, 0.972, 0.968, 0.964, 0.96, 0.955, 0.95, 0.945, 0.94]),
  gap: usable([1, 1.002, 1.001, 1.003, 1.002, 1.001, 0.93, 0.928, 0.925]),
  stale: usable([1, 1.003, 1.002]).concat(
    [0.995, 0.99, 0.985, 0.98, 0.975, 0.97, 0.965, 0.96, 0.955, 0.95, 0.945, 0.94, 0.935, 0.93].map((m) => ({ m, age: 30 })),
    usable([0.93, 0.928])),
};

let language = "en";
let engine = null;
let verified = "unknown";       // "match" | "mismatch" | "unknown"
let pending = null;
let begun = false;
let scenario = "rally";
let lastTicketOk = false;
let timer = null;
const english = {};
const $ = (selector) => document.querySelector(selector);
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function t(key, values) {
  let text = (language === "zh" ? ZH[key] : (EN_EXTRA[key] ?? english[key])) ?? EN_EXTRA[key] ?? english[key] ?? key;
  for (const [name, value] of Object.entries(values || {})) text = text.replace("{" + name + "}", value);
  return text;
}
function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  for (const child of children) node.append(child);          // text is appended as text, never as HTML
  return node;
}
function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function applyLanguage() {
  document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
  for (const node of document.querySelectorAll("[data-i18n]")) {
    const key = node.dataset.i18n;
    if (!(key in english)) english[key] = node.textContent;
    node.textContent = t(key);
  }
  for (const node of document.querySelectorAll("[data-i18n-label]")) {
    const key = node.dataset.i18nLabel;
    if (!(key in english)) english[key] = node.getAttribute("aria-label");
    node.setAttribute("aria-label", t(key));
  }
  if (!("title" in english)) english.title = document.title;
  document.title = t("title");
  $("#language").setAttribute("aria-checked", language === "zh" ? "true" : "false");
  $("#language").setAttribute("aria-label", language === "zh" ? "语言：中文。切换到英文" : "Language: English. Switch to Chinese");      // the label is in the other language
  setEngineStatus($("#engine-status").dataset.state);
  for (const node of document.querySelectorAll("[data-i18n-alt]")) {
    const key = node.dataset.i18nAlt;
    if (!(key in english)) english[key] = node.getAttribute("alt");
    node.setAttribute("alt", t(key));
  }
  // The one-click panel recording: one GIF (and one still, for reduced motion) per language.
  const media = "media/oneclick-" + (language === "zh" ? "zh" : "en");
  if ($("#oc-gif") && !$("#oc-gif").src.endsWith(media + ".gif")) $("#oc-gif").src = media + ".gif";
  if ($("#oc-still")) $("#oc-still").srcset = media + ".png";
  refresh(false);          // new language: redraw, do not replay
}
function setEngineStatus(state) {
  $("#engine-status").dataset.state = state;
  const key = state === "ready" ? (verified === "match" ? "engine.ready" : "engine.ready.unverified")
    : state === "failed" && verified === "mismatch" ? "engine.mismatch" : "engine." + state;
  $("#engine-text").textContent = t(key);
  const provenance = $("#provenance");
  provenance.replaceChildren();
  if (state === "failed") {
    const retry = el("button", { type: "button", class: "ghost" }, t("engine.retry"));
    retry.addEventListener("click", () => { begun = false; begin(); });
    $("#verdict-body").replaceChildren(el("p", { class: "muted" }, t(key)), verified === "mismatch" ? "" : retry);
    $("#walk").hidden = true;
    return;
  }
  if (state !== "ready") return;
  if (verified !== "match") { provenance.textContent = t("prov.unverified"); return; }
  provenance.append(t("prov") + " ");
  MODULES.forEach((name, index) => {
    provenance.append(el("a", { href: `${REPO}/blob/main/trading_system/${name}`, target: "_blank", rel: "noopener noreferrer" }, name),
      index < MODULES.length - 1 ? ", " : ".");
  });
}

function formValues() {
  const data = Object.fromEntries(new FormData($("#ticket")).entries());
  const type = data.order_type;
  const uses = (name) => {
    const label = $(`#ticket [name="${name}"]`).closest("label");
    return !label.dataset.for || label.dataset.for.split(" ").includes(type);
  };
  const quantity = Number(data.quantity);
  const ticket = { symbol: data.symbol.trim().toUpperCase(), side: data.side, quantity: Number.isFinite(quantity) ? quantity : 0,
                   order_type: type, max_notional: data.max_notional.trim() };
  for (const name of ["limit_price", "stop_price", "trail_type", "trail_value", "limit_offset"]) {
    if (uses(name) && data[name].trim() !== "") ticket[name] = data[name].trim();
  }
  const limits = { max_quantity_per_order: Number(data.max_quantity_per_order), max_notional_per_order: data.max_notional_per_order.trim(),
                   max_working_orders: Number(data.max_working_orders) };
  return { ticket, limits, working_buy_orders: Number(data.working_buy_orders) };
}
function showFieldsFor(type) {
  for (const label of document.querySelectorAll("#ticket label[data-for]")) {
    label.hidden = !label.dataset.for.split(" ").includes(type);
  }
}
function call(name, payload) {
  return JSON.parse(engine[name](JSON.stringify(payload)));
}

function refresh(animate = true) {
  if (animate instanceof Event) animate = true;
  showFieldsFor($('#ticket [name="order_type"]').value);
  if (typeof showMirror === "function") showMirror();      // terminal.js: the same ticket as a command line
  if (!engine) return;
  const { ticket, limits, working_buy_orders } = formValues();
  const body = $("#verdict-body");
  let answer;
  try { answer = call("check", { ticket, limits, working_buy_orders }); } catch (error) { answer = { ok: false, code: "INVALID_TICKET_FIELDS" }; }
  body.replaceChildren();
  lastTicketOk = answer.ok;
  if (!answer.ok) {
    const meaning = CODES[answer.code];
    body.append(el("div", { class: "verdict-no" }, el("strong", null, t("verdict.no")), " ",
      meaning ? meaning[language === "zh" ? 1 : 0] : t("verdict.generic")),
      el("p", { class: "muted" }, t("verdict.code") + " ", el("code", null, answer.code)));
    $("#walk").hidden = true;
    stopPlayback();
    return;
  }
  const synthetic = answer.routing === "SYNTHETIC";
  body.append(
    el("div", { class: "verdict-ok" }, el("strong", null, t("verdict.ok")), " ", t("verdict.ok.text"),
      el("div", { class: "ordertext" }, answer.text)),
    el("p", null, el("span", { class: "tag " + (synthetic ? "synthetic" : "native") }, t(synthetic ? "verdict.synthetic" : "verdict.native")),
      " ", t(synthetic ? "verdict.synthetic.note" : "verdict.native.note")),
    el("ul", null, el("li", null, t("verdict.mode")), el("li", null, t("verdict.gap")),
      el("li", null, t("verdict.id") + ": ", el("code", null, answer.spec_id))));
  $("#walk").hidden = !answer.trigger;
  if (answer.trigger) runScenario(animate); else stopPlayback();
}

function buildPath(side) {
  const start = Math.min(5000, Math.max(5, Number($("#start-price").value) || 100));
  return SCENARIOS[scenario].map(({ m, age }) => ({ price: (start * (side === "BUY" ? 2 - m : m)).toFixed(2), age }));
}
function stopPlayback() { if (timer) { clearInterval(timer); timer = null; } }
function runScenario(animate) {
  stopPlayback();
  if (!engine || !lastTicketOk) return;
  const { ticket, limits, working_buy_orders } = formValues();
  let result;
  try { result = call("simulate", { ticket, limits, working_buy_orders, path: buildPath(ticket.side) }); } catch (error) { result = { ok: false, code: "INVALID_TICKET_FIELDS" }; }
  if (!result.ok) { $("#outcome").replaceChildren(el("div", { class: "verdict-no" }, t("out.error", { code: result.code }))); return; }
  const rows = result.rows;
  if (!animate || reduceMotion || rows.length < 2) { draw(result, rows.length, ticket); return; }
  let shown = 1;
  draw(result, shown, ticket);
  timer = setInterval(() => {
    shown += 1;
    draw(result, shown, ticket);
    if (shown >= rows.length) stopPlayback();
  }, 220);
}

function draw(result, count, ticket) {
  const rows = result.rows.slice(0, count);
  const done = count >= result.rows.length;
  const chart = $("#chart");
  chart.replaceChildren();
  // On a narrow screen a narrower drawing keeps the labels readable.
  const W = chart.clientWidth && chart.clientWidth < 520 ? 420 : 720, H = 300, left = 52, right = 16, top = 16, bottom = 34;
  chart.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const all = result.rows;
  const values = [];
  for (const row of all) {
    if (row.price !== null) values.push(Number(row.price));
    if (row.stop !== null) values.push(Number(row.stop));
    if (row.child_limit) values.push(Number(row.child_limit));
  }
  if (!values.length) values.push(0, 1);
  let low = Math.min(...values), high = Math.max(...values);
  const pad = (high - low || 1) * 0.12;
  low -= pad; high += pad;
  const steps = Math.max(all.length - 1, 1);
  const x = (index) => left + (W - left - right) * index / steps;
  const y = (value) => top + (H - top - bottom) * (1 - (value - low) / (high - low));
  for (let i = 0; i <= 4; i += 1) {
    const value = low + (high - low) * i / 4;
    chart.append(svg("line", { class: "gridline", x1: left, x2: W - right, y1: y(value), y2: y(value) }),
      svg("text", { class: "axis", x: left - 8, y: y(value) + 4, "text-anchor": "end" }, value.toFixed(2)));
  }
  for (let i = 0; i < all.length; i += Math.max(1, Math.ceil(all.length / (W < 500 ? 4 : 7)))) {
    chart.append(svg("text", { class: "axis", x: x(i), y: H - 12, "text-anchor": "middle" }, all[i].t + " s"));
  }
  const levels = rows.map((row, index) => (row.stop === null ? null : [x(index), y(Number(row.stop))])).filter(Boolean);
  if (levels.length) {
    let path = `M${levels[0][0]},${levels[0][1]}`;
    for (let i = 1; i < levels.length; i += 1) path += ` H${levels[i][0]} V${levels[i][1]}`;      // a level changes in steps
    chart.append(svg("path", { class: "level", d: path }));
  }
  const points = rows.map((row, index) => (row.price === null ? null : [x(index), y(Number(row.price)), row])).filter(Boolean);
  if (points.length > 1) chart.append(svg("polyline", { class: "price", points: points.map((p) => p[0] + "," + p[1]).join(" ") }));
  for (const [px, py, row] of points) {
    const staleQuote = row.action === "HOLD_STALE" || row.action === "HOLD_FUTURE";
    chart.append(svg("circle", { class: "tick" + (staleQuote ? " stale" : ""), cx: px, cy: py, r: staleQuote ? 3.5 : 2.5 }));
  }
  const last = rows[rows.length - 1];
  if (done && result.fired) {
    const index = rows.length - 1;
    if (last.child_limit) {
      const ly = y(Number(last.child_limit));
      chart.append(svg("line", { class: "childline", x1: Math.max(left, x(index) - 90), x2: Math.min(W - right, x(index) + 60), y1: ly, y2: ly }));
    }
    chart.append(svg("circle", { class: "fire", cx: x(index), cy: y(Number(last.price)), r: 6 }));
  }
  $("#chart-caption").replaceChildren(t("chart.caption"),
    el("span", { class: "legend" }, el("span", null, el("i"), t("legend.price")), el("span", null, el("i", { class: "l2" }), t("legend.level")),
      el("span", null, el("i", { class: "l3" }), t("legend.child"))));

  const body = $("#log tbody");
  body.replaceChildren();
  for (const row of rows) {
    const staleQuote = row.action === "HOLD_STALE" || row.action === "HOLD_FUTURE";
    const fired = row.action.startsWith("FIRE");
    const decision = t("act." + row.action) + (row.unprotected ? " · " + t("act.unprotected") : "");
    body.append(el("tr", fired ? { class: "fire" } : staleQuote ? { class: "stale" } : null,
      el("td", null, row.t + " s"), el("td", null, row.price === null ? "—" : row.price + (row.age ? ` (${row.age} s)` : "")),
      el("td", null, row.stop === null ? "—" : row.stop), el("td", null, decision)));
  }

  const outcome = $("#outcome");
  outcome.replaceChildren();
  if (!done) return;
  const notes = [];
  if (ticket.side === "BUY") notes.push(el("p", { class: "muted" }, t("out.buyside")));
  if (result.error) {
    notes.push(el("div", { class: "verdict-no" }, t("out.error", { code: result.error })));
  } else if (result.fired) {
    const block = el("div", { class: "verdict-ok" }, el("strong", null, t("out.fired")), " ",
      t("out.fired.at", { price: last.fired_price, stop: last.stop, t: String(last.t) }));
    if (last.child) {
      block.append(el("p", null, t("out.child")), el("div", { class: "ordertext" }, last.child),
        el("p", null, last.child_marketable ? t("out.marketable") : t("out.gap", { limit: last.child_limit })));
    } else {
      block.append(el("p", null, t("out.childerror", { code: last.child_error || "" })));
    }
    notes.push(block);
  } else {
    notes.push(el("div", { class: "verdict-ok" }, t("out.never")));
  }
  const worst = rows.reduce((longest, row, index) => {
    let run = 0;
    for (let i = index; i >= 0 && (rows[i].action === "HOLD_STALE" || rows[i].action === "HOLD_FUTURE"); i -= 1) run += 1;
    return Math.max(longest, run);
  }, 0) * result.step_seconds;
  if (rows.some((row) => row.unprotected)) notes.unshift(el("div", { class: "verdict-no" }, t("out.unprotected", { s: String(worst) })));
  outcome.append(...notes);
}

async function digest(data) {
  const bytes = await crypto.subtle.digest("SHA-256", data);
  return [...new Uint8Array(bytes)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}
async function loadFiles() {
  if (!window.loadPyodide) {
    await new Promise((resolve, reject) => {
      const script = el("script", { src: PYODIDE + "pyodide.js", crossorigin: "anonymous" });
      script.onload = resolve;
      script.onerror = () => { script.remove(); reject(new Error("runtime")); };
      document.head.append(script);
    });
  }
  const pyodide = await window.loadPyodide({ indexURL: PYODIDE });
  const read = async (path) => {
    const response = await fetch(path, { cache: "no-cache" });
    if (!response.ok) throw new Error(path);
    return new Uint8Array(await response.arrayBuffer());       // exact bytes, so the hash check means something
  };
  pyodide.FS.mkdirTree("/demo/trading_system");
  pyodide.FS.writeFile("/demo/trading_system/__init__.py", "");
  const files = {};
  for (const name of MODULES) files[name] = await read("py/trading_system/" + name);
  const glue = await read("py/demo_engine.py");
  try {
    // Compare the copies with the hashes recorded when they were taken from the repository.
    const recorded = JSON.parse(new TextDecoder().decode(await read("py/SOURCE.json"))).sha256;
    const matches = await Promise.all(MODULES.map(async (name) => (await digest(files[name])) === recorded[name]));
    verified = matches.every(Boolean) ? "match" : "mismatch";
  } catch (error) { verified = "unknown"; }
  if (verified === "mismatch") throw new Error("mismatch");      // changed files are never run
  for (const name of MODULES) pyodide.FS.writeFile("/demo/trading_system/" + name, files[name]);
  pyodide.FS.writeFile("/demo/demo_engine.py", glue);
  pyodide.runPython("import sys\nsys.path.insert(0, '/demo')\nimport demo_engine");
  return pyodide.pyimport("demo_engine");
}
async function loadEngine() {
  setEngineStatus("loading");
  try {
    // A stalled download must not leave the page saying "loading" for ever.
    engine = await Promise.race([loadFiles(), new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), 60000))]);
    setEngineStatus("ready");
    refresh();
    if (window.onEngineReady) window.onEngineReady();
  } catch (error) {
    engine = null;
    setEngineStatus("failed");
  }
}
function begin() {
  if (begun) return;
  begun = true;
  loadEngine();
}

function start() {
  // Every new visit opens in English. Chinese lasts for this tab only: session storage, never permanent storage.
  try { localStorage.removeItem("levyquant.uiLanguage"); } catch (error) { /* nothing to clear */ }
  try {
    const saved = sessionStorage.getItem("levyquant.uiLanguage");
    if (saved === "zh" || saved === "en") language = saved;
  } catch (error) { /* storage unavailable: English */ }
  const asked = new URLSearchParams(location.search).get("lang");       // a direct link may ask for a language
  if (asked === "zh" || asked === "en") language = asked;
  try {
    const theme = localStorage.getItem("levyquant.uiTheme");
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  } catch (error) { /* storage unavailable: dark */ }
  for (const node of document.querySelectorAll("[data-i18n]")) english[node.dataset.i18n] = node.textContent;
  $("#language").addEventListener("click", () => {
    language = language === "zh" ? "en" : "zh";
    try { sessionStorage.setItem("levyquant.uiLanguage", language); } catch (error) { /* not saved */ }
    applyLanguage();
  });
  $("#theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("levyquant.uiTheme", next); } catch (error) { /* not saved */ }
  });
  $("#ticket").addEventListener("input", () => {
    // Wait for a pause in typing: each answer is read out by screen readers and restarts the chart.
    showFieldsFor($('#ticket [name="order_type"]').value);
    clearTimeout(pending);
    pending = setTimeout(() => refresh(true), 350);
  });
  $("#ticket").addEventListener("focusin", begin, { once: true });
  $("#ticket").addEventListener("submit", (event) => event.preventDefault());
  for (const button of document.querySelectorAll("[data-preset]")) {
    button.addEventListener("click", () => {
      for (const [name, value] of Object.entries(PRESETS[button.dataset.preset])) $(`#ticket [name="${name}"]`).value = value;
      clearTimeout(pending);
      begin();
      refresh();
    });
  }
  for (const button of document.querySelectorAll("[data-scenario]")) {
    button.addEventListener("click", () => {
      scenario = button.dataset.scenario;
      for (const other of document.querySelectorAll("[data-scenario]")) other.setAttribute("aria-pressed", String(other === button));
      runScenario(true);
    });
  }
  $("#start-price").addEventListener("change", () => runScenario(true));
  $("#replay").addEventListener("click", () => runScenario(true));
  applyLanguage();
  // The runtime is about 10 MB: fetch it only once the visitor reaches the demo.
  for (const link of document.querySelectorAll('a[href="#demo"]')) link.addEventListener("click", begin);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries, observer) => {
      if (entries.some((entry) => entry.isIntersecting)) { observer.disconnect(); begin(); }
    }, { rootMargin: "200px" }).observe($("#demo"));
  } else {
    begin();
  }
}
start();
