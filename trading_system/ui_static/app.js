"use strict";
/* Local panel. It talks only to the server that served it, on this computer, and carries that server's token.
   Text from the ledger is always inserted as text, never as markup. */

const TOKEN = document.querySelector('meta[name="panel-token"]').content;
const REFRESH_MS = 5000;

const ZH = {
  "aria.sections": "章节", "aria.theme": "切换深色与浅色", "title": "Lévy Quant 交易系统 · 本机面板",
  "nav.tickets": "票据", "nav.new": "新票据", "nav.working": "在途订单", "nav.report": "每日报告",
  "banner": "只在这台电脑上可用的本机面板。它只写本机账本；订单由正在运行的盯盘循环发出，从不由这个页面发出。仅限模拟账户。",
  "tickets.title": "票据", "tickets.empty": "还没有票据。",
  "proposals.title": "策略提案", "proposals.empty": "策略还没有提出过任何订单。",
  "working.title": "本系统的在途订单", "working.empty": "本系统目前没有订单挂在券商处。",
  "col.order": "订单", "col.status": "状态", "col.action": "操作", "col.time": "时间", "col.reason": "原因", "col.source": "来源",
  "new.title": "新票据", "new.record": "记录这张票据",
  "new.note": "记录不会发出任何东西。票据随后出现在左侧列表里，等待你确认。",
  "new.note.auto": "现在是全自动方式：记录即确认。点“是”之后，盯盘循环会发出这张订单，或开始盯这张止损。",
  "new.note.alert": "现在是只提醒方式：票据只会被记录，不能确认，也不会发出。",
  "ask.auto": "现在是全自动方式，记录这张票据就等于确认它：盯盘循环会把它发到模拟账户，或开始盯这张止损。确定吗？",
  "ans.recorded.auto": "已记录并已确认（全自动方式）。这是程序生成的确切文字（原文为英文）：",
  "f.side": "方向", "f.quantity": "股数", "f.symbol": "代码", "f.type": "订单类型",
  "f.instrument": "品种", "inst.EQUITY": "股票", "inst.OPTION": "期权（限价单：买入开仓，或卖出平仓）", "f.contracts": "张数", "f.contract": "合约代码",
  "f.premium": "限价（每股权利金，美元）",
  "new.option": "期权票据需要限额文件里有 options 部分。买入是开仓，卖出是平掉本系统自己买入的合约。合约代码示例：SPY261218C730000。",
  "type.LIMIT": "限价", "type.STOP": "止损", "type.STOP_LIMIT": "止损限价", "type.TRAILING_STOP": "跟踪止损", "type.TRAILING_STOP_LIMIT": "跟踪止损限价",
  "f.notbefore": "不早于几点发出（纽约时间，如 09:45），可不填",
  "f.target": "目标价（美元），可不填", "f.exitstop": "成交后：止损价（美元），可不填", "f.exittarget": "成交后：目标价（美元），可不填",
  "new.exit": "这里填了止损价，就会多记录一张票据：它在止损价或目标价卖出这些股票，哪个先到算哪个，并且要等这张买单全部成交后才开始盯盘。它需要你另外确认一次。只有盯盘循环在运行时才有效，当天收盘后失效。",
  "ans.exit": "同时记录了成交后的卖出票据：",
  "f.limit": "限价（美元）", "f.stop": "止损价（美元）", "f.trailtype": "跟踪方式", "f.trailvalue": "跟踪距离",
  "trail.AMOUNT": "金额（美元）", "trail.PERCENT": "百分比", "f.offset": "限价偏移（美元）", "f.cap": "最多花多少（美元）",
  "limits.title": "生效中的限额", "limits.none": "这个面板启动时没有带限额文件，所以不能记录票据。用 --policy 指定你的限额文件后重新启动面板。",
  "limits.max_quantity_per_order": "每单最多股数", "limits.max_notional_per_order": "每张买单最多美元",
  "limits.max_working_orders": "同时在途的买单数", "limits.order_quantity": "策略每次交易股数", "limits.stop_child": "止损触发后发出",
  "limits.strategy_id": "策略", "limits.symbols": "策略管理的代码", "limits.max_daily_loss": "当日亏损上限（美元）", "limits.max_daily_loss_edit": "当日亏损到这个数就停止新买入（美元；留空为不设）",
  "limits.change": "修改限额", "limits.save": "保存限额", "limits.saved": "已保存。",
  "limits.stop_gap_percent": "跳空下限（%）", "limits.stop_gap_edit": "止损触发时已经跳空：比止损价低多少百分比以内照样卖（留空：只按止损价挂单）",
  "limits.use_margin": "保证金", "limits.use_margin_edit": "股票买入是否使用保证金", "limits.margin.off": "关：只用现金", "limits.margin.on": "开：最多用到券商给出的购买力",
  "limits.margin.shown.off": "关（只用现金）", "limits.margin.shown.on": "开（按券商给出的购买力）",
  "limits.margin.note": "保证金默认关闭，要你自己打开。打开后，票据里的股票买入不再按现金检查，而是按券商给这个模拟账户的多头购买力检查；上面的限额照常生效，亏损可能超过你的现金。期权和策略自己的订单无论开关都只用现金。",
  "limits.restart": "保存到你的限额文件，这个面板立刻按新数字执行。已经在运行的盯盘循环要重启后才会用新限额。",
  "a.lossstop": "今日亏损达到上限（当日结果 {r} 美元，上限 {l} 美元）：今天不再开新仓。卖出、平仓、撤单和止损照常；系统没有自动平仓。",
  "qr.title": "报价记录", "qr.note": "每五秒读一次 SPY、QQQ、系统持有的股票、策略的代码和有价格提醒的代码的报价，存在这台电脑上，留着以后研究。只读行情。双击 scripts\\start-quotes.bat 启动；关掉它的窗口就停止。",
  "qr.on": "正在记录", "qr.off": "没有在记录", "qr.lines": "今天已记录", "qr.none": "今天还没有记录", "qr.age": "最新一行在 {n} 秒前",
  "nav.ext": "其他市场", "ext.title": "其他市场的读数", "ext.none": "还没有保存的读数。运行 ext-snapshot --every 300 开始记录。",
  "ext.note": "这些是其他市场的读数，不是股票本身的价格；周末时可能偏离。只显示已保存的记录，面板自己不联网读取。它们不进入任何信号或订单。",
  "alerts.test": "发一条测试消息到我的手机", "alerts.testsent": "已发出，请看手机。", "alerts.testfailed": "没有发出：",
  "alerts.nonotice": "还没有设置手机通知，提醒只会写进文件。",
  "nav.ideas": "想法", "idea.title": "研究想法", "idea.note": "别处做的研究留下的记录。想法永远不是订单：想据此行动，就记录一张票据，它照常经过所有检查。",
  "idea.symbol": "代码", "idea.direction": "看法", "idea.thesis": "理由", "idea.source": "来源", "idea.until": "有效期到", "idea.state": "状态",
  "idea.none": "还没有记录任何想法。", "idea.add": "记录一条想法", "idea.addbutton": "记录这条想法", "idea.reference": "依据的报告或文件（可不填）",
  "idea.site": "打开研究站", "idea.sitenote": "在新标签页打开。面板不从那里读取任何东西：在那里看到的内容只是备注，除非你自己记录一张票据。", "idea.lookup": "查研究",
  "idea.entry": "入场价（可不填）", "idea.stop": "止损价（可不填）", "idea.target": "目标价（可不填）",
  "idea.l.entry": "入场", "idea.l.stop": "止损", "idea.l.target": "目标", "idea.ticket": "票据：",
  "nav.pa": "价格提醒", "pa.title": "价格提醒", "pa.note": "某只股票到了或越过某个价位时让手机响。只是提醒，不是订单。只有盯盘循环运行并有行情时才会盯这个价位。夜盘（纽约时间 20:00 到 04:00）由采集窗口用 moomoo 夜盘价盯着。",
  "pa.on.live": "夜盘进行中，最近确认的价格：", "pa.on.last": "上一场夜盘最后确认的价格：", "pa.on.none": "还没有确认过的夜盘价格", "pa.on.error": "这一轮没有读到夜盘行情",
  "pa.when": "什么时候响", "pa.memo": "备注", "pa.none": "没有价格提醒。", "pa.ABOVE": "到或高于", "pa.BELOW": "到或低于", "pa.price": "价格（美元）", "pa.add": "设置提醒",
  "pa.s.watching": "在盯", "pa.s.waiting": "已保存；盯盘循环没有运行，暂时没人盯", "pa.s.reached": "已到，当时",
  "pc.title": "在手机上说“同意”", "pc.enable": "允许在手机上确认",
  "pc.note": "默认关闭，由你打开。打开后，给机器人发“确认”会列出等你确认的订单，每个带一个四位确认码，五分钟内有效、只能用一次；发这个确认码就是同意那一笔。手机上不能发起任何新的东西，限额照样生效。打开期间，拿到你 Telegram 账号的人可以对已经在等的订单说同意。",
  "idea.LONG": "看多", "idea.EXIT": "退出", "idea.WATCH": "关注", "idea.use": "用它开一张票据", "idea.taken": "已采纳", "idea.dismiss": "搁置",
  "idea.s.NEW": "待定", "idea.s.TAKEN": "已采纳", "idea.s.DISMISSED": "已搁置", "idea.s.EXPIRED": "已过期", "idea.saved": "已保存。",
  "alerts.title": "提醒设置", "alerts.when": "提醒生效时段", "alerts.weekend": "只在周末和假期", "alerts.always": "美股休市时都提醒",
  "alerts.enabled": "开启提醒", "alerts.save": "保存提醒设置", "alerts.saved": "已保存，下一次读数时生效。", "alerts.failed": "没有保存：",
  "alerts.note": "下一次读数时生效。这些是关于其他市场的提醒，不会下任何订单。起始值来自对 29 个周末的研究，你可以自己改。",
  "alerts.threshold": "阈值 %", "alerts.now": "现在", "alerts.nodata": "还没有读数", "alerts.would": "按这个阈值会提醒", "alerts.error": "提醒设置读不出来：",
  "ext.composite": "较上个美股收盘，{n} 家平台的中位数，剔除 {x} 家", "ext.inconsistent": "各平台不一致",
  "grp.title": "分组：把几家平台当成一个读数", "grp.name": "组", "grp.move": "较上个美股收盘", "grp.venues": "平台", "grp.threshold": "提醒阈值 ± %",
  "grp.state": "按这个阈值", "grp.used": "用 {n} 家，剔除 {x} 家", "grp.listed": "个成员", "grp.outside": "现在不在提醒时段", "grp.quiet": "不会提醒",
  "grp.stock": "个股", "grp.index": "指数", "grp.add": "新增一个组", "grp.newname": "名称", "grp.kind": "类型", "grp.members": "各平台的代码，用空格分开",
  "grp.addbutton": "新增这个组",
  "ven.title": "各平台分别的读数", "ven.code": "代码", "ven.venue": "平台", "ven.price": "价格", "ven.volume": "24 小时成交（美元）", "ven.funding": "资金费率",
  "ven.trade": "最后成交", "ven.read": "读取于", "ven.thin": "太久，不参与合成", "ven.notyet": "还没有读数，下一次快照时读取",
  "ven.addsource": "平台", "ven.auto": "由代码判断", "ven.addcode": "再多读一个代码", "ven.addbutton": "加入",
  "ext.failed": "读取失败", "ext.old": "已过时", "ext.ago": "前", "ext.funding": "资金费率", "ext.volume": "24 小时成交",
  "nav.book": "持仓", "book.title": "持仓与盈亏", "book.none": "本系统当前没有持仓。", "book.error": "成交记录不自洽，无法算出持仓，需要人工核对：",
  "book.realized": "累计已实现盈亏", "book.today": "今日已实现", "book.fills": "成交笔数", "book.shares": "股", "book.contracts": "张（期权）",
  "book.cost": "成本", "book.average": "均价", "book.note": "只包含本系统自己的成交，不含费用，也不含手工建立的持仓。现价与浮动盈亏见每日结果。",
  "book.expired": "已过到期日，结果未记录，请在 App 中核对：", "book.result": "最近一份每日结果",
  "protect.title": "给持仓设止损", "protect.symbol": "股票", "protect.basis": "按什么设", "protect.by.price": "每股止损价（美元）", "protect.by.loss": "这些股票最多亏多少（美元）",
  "protect.value": "数额", "protect.record": "记下这张止损",
  "protect.note": "给系统持有、今天还没有止损的那只股票的全部股数记一张卖出止损。亏损额从成本均价算起，换算成止损价。它是一张票据：要在“票据”里确认之后才开始盯。跨日有效的止损仍然只在常规交易时段、盯盘循环运行时盯着；开盘价低于它时会在开盘时触发。触发后的成交价可能比止损价差，也可能不成交。",
  "protect.lasts": "有效期", "protect.lasts.kept": "一直有效，直到触发或你撤回", "protect.lasts.today": "只在今天",
  "protect.done": "已记下，还没有生效。到上面的“票据”里确认它：", "protect.loss": "触发时大约亏损（美元）：", "protect.gain": "触发时大约盈利（美元）：",
  "protect.refused": "没有记：",
  "protect.r.TODAYS_SESSION_IS_OVER": "今天已经收盘了。止损只在记下它的那个交易日有效，请在下一个交易日开盘前再记。", "protect.r.NOTHING_HELD_OF_THIS_SYMBOL": "本系统没有持有这只股票。", "protect.r.EVERY_SHARE_ALREADY_HAS_A_STOP_TICKET": "这只股票的每一股今天都已经有止损票据了。想换价位，先撤回那一张。", "protect.r.LARGEST_LOSS_EXCEEDS_THE_COST": "这个亏损额比这些股票的成本还大。", "protect.r.INVALID_LARGEST_LOSS": "亏损额请写成美元数，例如 10000。", "protect.r.INVALID_STOP_PRICE": "止损价请写成价格，例如 673.14。", "protect.r.QUANTITY_EXCEEDS_POLICY": "持有的股数超过了限额里的每单最多股数，请用票据表单分开记。",
  "report.title": "每日报告", "report.none": "还没有每日报告。盯盘循环在收盘前运行时才会写出一份。",
  "report.provisional": "（尚未最终确定）",
  "review.title": "当日复盘", "review.note": "今天账本里记下了什么，哪些事需要看。只读。手机上发“复盘”、电脑上运行 review 命令，看到的是同一段话。",
  "review.none": "现在读不出复盘。",
  "fills.title": "成交质量", "fills.note": "今天每一笔成交的订单，和发单时的价格、之后的价格、成交量加权均价比。只读，来自账本和报价记录。模拟账户的成交价由模拟器决定：没有排队、没有冲击成本，也不含费用。",
  "events.title": "最近的事件",
  "foot.1": "这个面板运行在你自己的电脑上，也只能从这台电脑访问。在启动它的终端里按 Ctrl+C 停止。",
  "foot.2": "用于学习和研究的软件，按现状提供。本页的任何内容都不构成投资建议。",
  "s.mode": "运行方式", "s.env": "环境", "s.state": "状态", "s.watch": "盯盘循环", "s.gate": "下单入口", "s.unknown": "结果未知的订单",
  "v.running": "运行中", "v.notrunning": "没有运行", "v.paused": "已暂停", "v.active": "正常", "v.open": "已验收", "v.closed": "未验收",
  "mode.ALERT_ONLY": "只提醒", "mode.CONFIRM_BEFORE_SEND": "确认后发送", "mode.AUTO_EXECUTE": "全自动",
  "b.pause": "暂停", "b.resume": "恢复", "b.confirm": "确认", "b.withdraw": "撤回", "b.yes": "是，确认这张订单", "b.no": "不", "b.yes.withdraw": "是，撤回",
  "b.queue": "确认（交给盯盘循环）",
  "ask.confirm": "确认后，盯盘循环会把这张订单发到模拟账户，或开始盯这张止损。确定吗？",
  "ask.withdraw": "撤回这张票据？撤回后不能恢复，要再记一张新的。",
  "ask.withdraw.stop": "这张止损正在保护你的持仓。撤回后这些股票就没有止损了，而且不能恢复。确定撤回吗？",
  "ask.proposal": "确认后，这条提案会交给盯盘循环发出。确定吗？",
  "a.nowatch": "盯盘循环没有运行：已确认的订单不会发出，已布防的止损没有在保护。",
  "a.unknown": "有 {n} 张订单的结果未知，在对账查明之前不会再发出任何订单。",
  "a.paused": "系统已暂停：不会发出新订单，已布防的止损也不会触发。",
  "a.gate": "这台电脑还没有做过验收（paper-accept），下单入口是关闭的。",
  "a.ticket": "票据需要注意：",
  "a.offline": "面板连不上本机服务，显示的内容可能已经过时。它是不是在终端里被停掉了？",
  "ans.recorded": "已记录。这是程序生成的确切文字（原文为英文）：", "ans.rejected": "被拒绝：", "ans.done": "完成：", "ans.failed": "没有成功：",
};
const EN = {
  "title": "Lévy Quant Trading System · local panel",
  "limits.none": "This panel was started without a limits file, so it cannot record tickets. Restart it with --policy pointing at your limits file.",
  "limits.max_quantity_per_order": "Most shares per order", "limits.max_notional_per_order": "Most USD per buy order",
  "limits.max_working_orders": "Working buy orders at once", "limits.order_quantity": "Shares the strategy trades", "limits.stop_child": "A fired stop sends",
  "limits.strategy_id": "Strategy", "limits.symbols": "Symbols the strategy manages", "limits.saved": "Saved.", "limits.max_daily_loss": "Daily loss stop (USD)",
  "limits.stop_gap_percent": "Gap floor (%)", "limits.use_margin": "Margin", "limits.margin.shown.off": "Off (cash only)", "limits.margin.shown.on": "On (the broker's buying power)",
  "a.lossstop": "Daily loss limit reached (today {r} USD, limit {l} USD): nothing new is opened today. Sells, closes, cancels and stops go on; nothing was flattened.",
  "qr.on": "Recording", "qr.off": "Not recording", "qr.lines": "Recorded today", "qr.none": "Nothing recorded today", "qr.age": "newest line {n} seconds ago",
  "nav.ext": "Other markets", "ext.title": "Readings from other markets", "ext.none": "No saved readings yet. Run ext-snapshot --every 300 to start recording.",
  "ext.note": "Readings of other markets, not prices of the stocks themselves; at the weekend they can trade away. Only saved records are shown: the panel itself fetches nothing. They feed no signal and no order.",
  "pa.on.live": "Overnight session is on. Latest confirmed prices:", "pa.on.last": "Last overnight session, latest confirmed prices:", "pa.on.none": "no confirmed overnight price yet", "pa.on.error": "the overnight quotes were not read this round",
  "pa.s.watching": "being watched", "pa.s.waiting": "saved; no watch loop is running, so nobody is watching it", "pa.s.reached": "reached at",
  "idea.lookup": "research", "idea.l.entry": "entry", "idea.l.stop": "stop", "idea.l.target": "target", "idea.ticket": "ticket:",
  "idea.LONG": "Long", "idea.EXIT": "Exit", "idea.WATCH": "Watch", "idea.use": "Use for a ticket", "idea.taken": "Taken up", "idea.dismiss": "Set aside",
  "idea.s.NEW": "open", "idea.s.TAKEN": "taken up", "idea.s.DISMISSED": "set aside", "idea.s.EXPIRED": "expired", "idea.saved": "Saved.",
  "alerts.testsent": "Sent. Look at your phone.", "alerts.testfailed": "Not sent: ",
  "alerts.nonotice": "Phone notices are not set up yet: alerts are only written to a file.",
  "alerts.saved": "Saved. It takes effect at the next snapshot.", "alerts.failed": "Not saved: ",
  "alerts.threshold": "threshold %", "alerts.now": "now", "alerts.nodata": "no reading yet", "alerts.would": "would alert at this threshold",
  "alerts.error": "The alert settings cannot be read: ",
  "ext.composite": "since the last US close, median of {n} venues, {x} left out", "ext.inconsistent": "venues disagree",
  "grp.used": "{n} used, {x} left out", "grp.listed": "members", "grp.outside": "outside the alert hours now", "grp.quiet": "no alert",
  "ven.thin": "too old, not used in a group", "ven.notyet": "no reading yet; read at the next snapshot",
  "ext.failed": "read failed", "ext.old": "stale", "ext.ago": "ago", "ext.funding": "funding", "ext.volume": "24h volume",
  "nav.book": "Positions", "book.title": "Positions and result", "book.none": "This system holds nothing right now.",
  "book.error": "The recorded fills do not add up, so no book can be shown. This needs a person to look: ",
  "book.realized": "Realised in total", "book.today": "Realised today", "book.fills": "Fills", "book.shares": "shares", "book.contracts": "contracts (option)",
  "book.cost": "cost", "book.average": "average", "book.note": "Only this system's own fills, without fees, and without positions opened by hand. Current prices and unrealised profit are in the daily result.",
  "book.expired": "Past expiry, outcome not recorded, check the app: ", "book.result": "Latest daily result",
  "protect.done": "Recorded, not active yet. Confirm it under Tickets above: ", "protect.loss": "Loss at the stop, about (USD): ", "protect.gain": "Gain at the stop, about (USD): ",
  "protect.refused": "Not recorded: ",
  "protect.r.TODAYS_SESSION_IS_OVER": "Today's session is over. A stop lasts for the trading day it is recorded on: record it on the next trading day, before the open.", "protect.r.NOTHING_HELD_OF_THIS_SYMBOL": "The system holds none of this stock.", "protect.r.EVERY_SHARE_ALREADY_HAS_A_STOP_TICKET": "Every share of it already has a stop ticket today. Withdraw that one first if you want another level.", "protect.r.LARGEST_LOSS_EXCEEDS_THE_COST": "That loss is larger than what these shares cost.", "protect.r.INVALID_LARGEST_LOSS": "Write the loss as an amount in USD, such as 10000.", "protect.r.INVALID_STOP_PRICE": "Write the stop price as a price, such as 673.14.", "protect.r.QUANTITY_EXCEEDS_POLICY": "More shares are held than your limits allow in one order. Record it in parts with the ticket form.",
  "report.none": "No daily report yet. One is written when the watch loop runs before the close.", "report.provisional": "(not final yet)",
  "review.none": "The review cannot be read right now.",
  "s.mode": "Mode", "s.env": "Environment", "s.state": "State", "s.watch": "Watch loop", "s.gate": "Order gate", "s.unknown": "Unknown outcomes",
  "v.running": "running", "v.notrunning": "NOT running", "v.paused": "PAUSED", "v.active": "active", "v.open": "accepted", "v.closed": "not accepted",
  "mode.ALERT_ONLY": "Alert only", "mode.CONFIRM_BEFORE_SEND": "Confirm before send", "mode.AUTO_EXECUTE": "Fully automatic",
  "b.pause": "Pause", "b.resume": "Resume", "b.confirm": "Confirm", "b.withdraw": "Withdraw", "b.yes": "Yes, confirm this order", "b.no": "No", "b.yes.withdraw": "Yes, withdraw it",
  "b.queue": "Confirm (hand to the watch loop)",
  "ask.confirm": "Once confirmed, the watch loop sends this order to the paper account, or starts watching this stop. Confirm?",
  "ask.withdraw": "Withdraw this ticket? It cannot be brought back: you would record a new one.",
  "ask.withdraw.stop": "This stop is protecting your shares. Once withdrawn they have no stop, and it cannot be brought back. Withdraw it?",
  "ask.proposal": "Once confirmed, this proposal is handed to the watch loop to send. Confirm?",
  "a.nowatch": "The watch loop is NOT running: confirmed orders are not sent and armed stops are NOT protecting.",
  "a.unknown": "{n} order(s) have an unknown outcome. Nothing more is sent until they are reconciled.",
  "a.paused": "The system is paused: no new order is sent and armed stops do not fire.",
  "a.gate": "No acceptance (paper-accept) has been recorded on this computer, so the order gate is closed.",
  "a.ticket": "A ticket needs attention:",
  "a.offline": "The panel cannot reach its local server, so what is shown may be out of date. Was it stopped in the terminal?",
  "ans.recorded": "Recorded. This is the exact text the program generated:",
  "ans.exit": "The sell ticket that waits for the fill was recorded too:",
  "ans.recorded.auto": "Recorded and confirmed (fully automatic mode). This is the exact text the program generated:",
  "f.quantity": "Shares", "f.symbol": "Symbol", "f.limit": "Limit price (USD)",
  "f.contracts": "Contracts", "f.contract": "Contract","f.premium": "Limit (premium per share, USD)",
  "new.note.auto": "The mode is fully automatic: recording is confirming. After \"Yes\", the watch loop sends the order or starts watching the stop.",
  "new.note.alert": "The mode is alert only: a ticket is only recorded. It cannot be confirmed and is never sent.",
  "ask.auto": "The mode is fully automatic, so recording this ticket confirms it at once: the watch loop sends it to the paper account, or starts watching this stop. Confirm?", "ans.rejected": "Refused:", "ans.done": "Done:", "ans.failed": "It did not work:",
};

let language = "en";
let state = null;
let offline = false;
let asking = null;                      // the id of the row showing "are you sure"
let withdrawing = null;                 // the id of the row showing "withdraw this?"
let busy = false;                       // a command is on its way: a second click must not send it twice
let pendingTicket = null;               // in fully automatic mode, a ticket waiting for "yes" before it is recorded
const english = {};
const $ = (selector) => document.querySelector(selector);

function t(key, values) {
  let text = (language === "zh" ? ZH[key] : (EN[key] ?? english[key])) ?? EN[key] ?? english[key] ?? key;
  for (const [name, value] of Object.entries(values || {})) text = text.replace("{" + name + "}", value);
  return text;
}
function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  for (const child of children) node.append(child);
  return node;
}
function button(label, className, onClick) {
  const node = el("button", { type: "button", class: className || "" }, label);
  node.addEventListener("click", onClick);
  return node;
}
function clock(stamp) {
  const date = new Date(stamp);
  return Number.isNaN(date.getTime()) ? String(stamp) : date.toLocaleString(language === "zh" ? "zh-CN" : "en-US", { hour12: false });
}

async function api(path, body) {
  const options = { headers: { "X-Panel-Token": TOKEN }, cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  return response.json();
}
async function refresh() {
  try {
    const next = await api("/api/state");
    if (next && next.status !== "REJECTED" && next.status !== "FAILED") state = next;
    offline = !next || next.status === "REJECTED" || next.status === "FAILED";
  } catch (error) {
    offline = true;
  }
  render();
}
async function command(action, body) {
  if (busy) return;
  busy = true;
  try { await send(action, body); } finally { busy = false; }
}
async function send(action, body) {
  const answer = $("#answer");
  let result;
  try { result = await api("/api/act/" + action, body || {}); } catch (error) { result = { status: "FAILED", reason: String(error) }; }
  asking = null;
  withdrawing = null;
  pendingTicket = null;
  const refused = result.status === "REJECTED" || result.status === "FAILED" || result.confirmation || result.cancellation
    || result.status === "CONFIRMATION_REJECTED";
  const detail = result.confirmation || result.cancellation || result.reason || result.status || "";
  if (action === "ticket" && !refused && ideaForTicket && result.ticket_id && body && body.ticket && body.ticket.symbol === ideaForTicket.symbol) {
    // You recorded this ticket from an idea: note the ticket on the idea. This writes the note only.
    try { await api("/api/act/idea-take", { id: ideaForTicket.id, ticket: result.ticket_id }); } catch (error) { /* the ticket stands; the note can be added later */ }
  }
  if (action === "ticket") ideaForTicket = null;
  if (action === "ticket" && !refused) {
    const automatic = result.status === "PENDING_SEND" || result.status === "ARMED";
    answer.replaceChildren(el("div", { class: "verdict-ok" }, el("strong", null, t(automatic ? "ans.recorded.auto" : "ans.recorded")),
      el("div", { class: "ordertext" }, result.order || ""),
      result.exit_order ? el("p", null, t("ans.exit")) : "", result.exit_order ? el("div", { class: "ordertext" }, result.exit_order) : "",
      result.warning ? el("p", null, result.warning) : ""));
    $("#ticket").reset();
    showFields();
  } else {
    answer.replaceChildren(el("div", { class: refused ? "verdict-no" : "verdict-ok" }, el("strong", null, t(refused ? (action === "ticket" ? "ans.rejected" : "ans.failed") : "ans.done")), " ",
      el("span", { class: "mono" }, String(detail)), result.warning ? el("p", null, result.warning) : ""));
  }
  await refresh();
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
  document.title = t("title");
  $("#language").setAttribute("aria-checked", language === "zh" ? "true" : "false");
  $("#language").setAttribute("aria-label", language === "zh" ? "语言：中文。切换到英文" : "Language: English. Switch to Chinese");
  render();
}
function showFields() {
  const option = $('#ticket [name="instrument_type"]').value === "OPTION";
  const kind = $('#ticket [name="order_type"]');
  if (option) kind.value = "LIMIT";                       // an option ticket is a limit order: there are no option stops yet
  kind.disabled = option;
  const type = kind.value;
  const side = $('#ticket [name="side"]').value;
  for (const label of document.querySelectorAll("#ticket label[data-for]")) {
    label.hidden = !label.dataset.for.split(" ").includes(type) || (label.dataset.side !== undefined && (option || label.dataset.side !== side));
  }
  $("#exit-note").hidden = option || side !== "BUY" || type !== "LIMIT";
  $("#quantity-label").textContent = t(option ? "f.contracts" : "f.quantity");
  $("#symbol-label").textContent = t(option ? "f.contract" : "f.symbol");
  $("#limit-label").textContent = t(option ? "f.premium" : "f.limit");
  $("#option-note").hidden = !option;
}

function stat(key, value, tone, extra) {
  return el("div", { class: "stat" }, el("div", { class: "k" }, t(key)), el("div", { class: "v" + (tone ? " " + tone : "") }, value), extra || "");
}
const WITHDRAWABLE = ["AWAITING_CONFIRMATION", "PENDING_SEND", "ARMED", "WAITING_FOR_FILL", "SCHEDULED"];
function needsAttention(ticket) {
  const text = (ticket.reason || "") + " " + (ticket.warning || "");
  return /NOT protect|NO WATCH LOOP|unknown outcome|SUBMISSION_UNKNOWN/i.test(text) || ticket.status === "SUBMISSION_UNKNOWN"
    || ticket.status === "TRIGGERED_NOTHING_SENT" || ticket.status === "TRIGGER_INVALID";
}
function fill(body, empty, rows) {
  $(body).replaceChildren(...rows);
  $(empty).hidden = rows.length > 0;
  $(body).closest("table").hidden = rows.length === 0;
}

function render() {
  // A pending "are you sure" belongs to one row; when that row is gone or no longer confirmable, so is the question.
  if (asking && state && !state.tickets.some((ticket) => ticket.ticket_id === asking && ticket.status === "AWAITING_CONFIRMATION")
      && !state.proposals.some((proposal) => proposal.id === asking)) asking = null;
  if (withdrawing && state && !state.tickets.some((ticket) => ticket.ticket_id === withdrawing && WITHDRAWABLE.includes(ticket.status))) withdrawing = null;
  if (state) $("#new-note").textContent = t(state.mode === "AUTO_EXECUTE" ? "new.note.auto" : state.mode === "ALERT_ONLY" ? "new.note.alert" : "new.note");
  if (!state) {
    $("#alerts").replaceChildren(offline ? el("div", { class: "alert" }, t("a.offline")) : "");
    return;
  }
  $("#strip").replaceChildren(
    stat("s.mode", t("mode." + state.mode)),
    stat("s.env", state.environment),
    stat("s.state", t(state.paused ? "v.paused" : "v.active"), state.paused ? "warn" : "good",
      el("p", { class: "rowactions" }, button(t(state.paused ? "b.resume" : "b.pause"), "", () => command(state.paused ? "resume" : "pause")))),
    stat("s.watch", t(state.watch_loop_running ? "v.running" : "v.notrunning"), state.watch_loop_running ? "good" : "bad"),
    stat("s.gate", t(state.acceptance_recorded ? "v.open" : "v.closed"), state.acceptance_recorded ? "good" : "warn"),
    stat("s.unknown", String(state.unknown_outcomes), state.unknown_outcomes ? "bad" : "good"));

  const alerts = [];
  if (offline) alerts.push(el("div", { class: "alert" }, t("a.offline")));
  if (!state.watch_loop_running) alerts.push(el("div", { class: "alert" }, t("a.nowatch")));
  if (state.unknown_outcomes) alerts.push(el("div", { class: "alert" }, t("a.unknown", { n: String(state.unknown_outcomes) })));
  if (state.paused) alerts.push(el("div", { class: "alert info" }, t("a.paused")));
  if (state.entry_block) alerts.push(el("div", { class: "alert" }, t("a.lossstop", { r: String(state.entry_block.result), l: String(state.entry_block.limit) })));
  if (!state.acceptance_recorded) alerts.push(el("div", { class: "alert info" }, t("a.gate")));
  for (const ticket of state.tickets.filter((item) => needsAttention(item) && ["ARMED", "PENDING_SEND", "TRIGGERED", "SUBMISSION_UNKNOWN", "TRIGGERED_NOTHING_SENT", "TRIGGER_INVALID", "WAITING_FOR_FILL", "NOT_ARMED", "SCHEDULED"].includes(item.status))) {
    alerts.push(el("div", { class: "alert" }, el("strong", null, t("a.ticket")), " ", el("span", { class: "mono" }, ticket.order), el("br"), ticket.warning || ticket.reason));
  }
  $("#alerts").replaceChildren(...alerts);

  fill("#ticket-rows", "#ticket-empty", state.tickets.map((ticket) => {
    const actions = el("div", { class: "rowactions" });
    if (asking === ticket.ticket_id) {
      actions.append(el("span", null, t("ask.confirm")), button(t("b.yes"), "go", () => command("ticket-confirm", { id: ticket.ticket_id })),
        button(t("b.no"), "", () => { asking = null; render(); }));
    } else if (withdrawing === ticket.ticket_id) {
      // Nothing is withdrawn by one click: the row asks, and the safe answer comes first.
      const guards = ["ARMED", "WAITING_FOR_FILL"].includes(ticket.status);
      actions.append(el("span", null, t(guards ? "ask.withdraw.stop" : "ask.withdraw")), button(t("b.no"), "", () => { withdrawing = null; render(); }),
        button(t("b.yes.withdraw"), "danger", () => command("ticket-cancel", { id: ticket.ticket_id, sure: true })));
    } else {
      if (ticket.status === "AWAITING_CONFIRMATION") actions.append(button(t("b.confirm"), "go", () => { asking = ticket.ticket_id; render(); }));
      if (WITHDRAWABLE.includes(ticket.status)) {
        actions.append(button(t("b.withdraw"), "danger", () => { withdrawing = ticket.ticket_id; asking = null; render(); }));
      }
    }
    return el("tr", needsAttention(ticket) ? { class: "attention" } : null,
      el("td", null, el("div", { class: "mono" }, ticket.order), el("div", { class: "fine" }, clock(ticket.created_at))),
      el("td", null, el("strong", null, ticket.status), el("div", { class: "fine" }, ticket.warning || ticket.reason || "")), el("td", null, actions));
  }));

  fill("#proposal-rows", "#proposal-empty", state.proposals.map((proposal) => {
    const actions = el("div", { class: "rowactions" });
    if (proposal.status === "AWAITING_CONFIRMATION" || proposal.status === "PENDING_CONFIRMATION") {
      if (asking === proposal.id) {
        actions.append(el("span", null, t("ask.proposal")), button(t("b.yes"), "go", () => command("confirm", { id: proposal.id })),
          button(t("b.no"), "", () => { asking = null; render(); }));
      } else {
        actions.append(button(t("b.queue"), "go", () => { asking = proposal.id; render(); }));
      }
    }
    return el("tr", null, el("td", { class: "mono" }, clock(proposal.created_at)), el("td", null, el("strong", null, proposal.status)),
      el("td", { class: "fine" }, proposal.reason || ""), el("td", null, actions));
  }));

  fill("#working-rows", "#working-empty", state.working_orders.map((order) => el("tr", _unknown(order.status) ? { class: "attention" } : null,
    el("td", { class: "mono" }, `${order.side} ${order.quantity} ${order.symbol} @ ${order.price}`), el("td", null, el("strong", null, order.status)),
    el("td", { class: "fine" }, order.origin))));

  const limits = $("#limits-body");
  if (!state.limits) {
    limits.replaceChildren(el("p", { class: "empty" }, t("limits.none")));
  } else {
    const rows = ["strategy_id", "max_quantity_per_order", "max_notional_per_order", "max_working_orders", "order_quantity", "max_daily_loss", "stop_gap_percent", "stop_child"]
      .map((name) => el("tr", null, el("th", { scope: "row" }, t("limits." + name)), el("td", { class: "mono" }, String(state.limits[name] ?? "—"))));
    rows.push(el("tr", null, el("th", { scope: "row" }, t("limits.use_margin")), el("td", null, t(state.limits.use_margin ? "limits.margin.shown.on" : "limits.margin.shown.off"))));
    rows.push(el("tr", null, el("th", { scope: "row" }, t("limits.symbols")), el("td", { class: "mono" }, state.symbols.join(", "))));
    limits.replaceChildren(el("table", null, el("tbody", null, ...rows)));
  }
  $("#ticket button[type=submit]").disabled = !state.limits;
  // The form to change them, when this panel was started with a limits file. It is filled once, then left to the person.
  const edit = $("#limits-edit");
  edit.hidden = !(state.limits && state.limits_editable);
  if (!edit.hidden && !limitsDirty) {
    for (const name of LIMIT_FIELDS) $("#limits-form").elements[name].value = state.limits[name] ?? "";
    $("#limits-form").elements.use_margin.value = state.limits.use_margin ? "on" : "off";
  }

  const book = $("#book-body"), held = state.book || {};
  if (held.error) {
    book.replaceChildren(el("p", { class: "empty" }, t("book.error") + held.error));
  } else {
    const parts = [el("table", null, el("tbody", null,
      el("tr", null, el("th", { scope: "row" }, t("book.today")), el("td", { class: "mono" }, (held.today || {}).realized_usd + " USD")),
      el("tr", null, el("th", { scope: "row" }, t("book.realized")), el("td", { class: "mono" }, held.realized_usd + " USD")),
      el("tr", null, el("th", { scope: "row" }, t("book.fills")), el("td", { class: "mono" }, String(held.fills)))))];
    if (!(held.positions || []).length) {
      parts.push(el("p", { class: "empty" }, t("book.none")));
    } else {
      parts.push(el("table", null, el("tbody", null, ...held.positions.map((item) => el("tr", null,
        el("th", { scope: "row", class: "mono nowrap" }, item.symbol),
        el("td", { class: "mono nowrap" }, item.quantity + " " + t(item.instrument === "OPTION" ? "book.contracts" : "book.shares")),
        el("td", { class: "mono" }, t("book.cost") + " " + item.cost_usd + " USD · " + t("book.average") + " " + item.average_cost))))));
    }
    for (const item of held.expired_options || []) {
      parts.push(el("p", { class: "empty" }, t("book.expired") + item.symbol + " × " + item.contracts + " (" + item.paid_usd + " USD)"));
    }
    parts.push(el("p", { class: "fine" }, t("book.note")));
    if (state.daily_result && state.daily_result.text) {
      parts.push(el("p", { class: "fine" }, t("book.result") + " " + state.daily_result.date), el("pre", { class: "report" }, state.daily_result.text));
    }
    book.replaceChildren(...parts);
  }
  // The stop form lists the stocks held. It is filled when the list changes and otherwise left to the person.
  const stocks = (held.positions || []).filter((item) => item.instrument !== "OPTION").map((item) => item.symbol);
  const guard = $("#protect-form");
  guard.hidden = !stocks.length || !state.limits;
  if (guard.dataset.stocks !== stocks.join(",")) {
    guard.dataset.stocks = stocks.join(",");
    guard.elements.symbol.replaceChildren(...stocks.map((symbol) => el("option", { value: symbol }, symbol)));
  }

  renderIdeas(state.ideas || []);
  renderPriceAlerts(state);
  renderExternal(state);


  const report = $("#report-body");
  if (!state.report || !state.report.text) {
    report.replaceChildren(el("p", { class: "empty" }, t("report.none")));
  } else {
    report.replaceChildren(el("p", { class: "fine" }, state.report.date + (state.report.final ? "" : " " + t("report.provisional"))),
      el("pre", { class: "report" }, state.report.text));
  }
  $("#review-body").textContent = state.review && state.review.text ? state.review.text : t("review.none");
  $("#fills-body").textContent = state.fills && state.fills.text ? state.fills.text : t("review.none");
  $("#event-rows").replaceChildren(...state.events.slice(0, 25).map((event) =>
    el("tr", null, el("td", { class: "mono" }, clock(event.at)), el("td", { class: "mono" }, event.kind))));
}
const RESEARCH_SITE = "https://research.levyquant.ai/";
function renderPriceAlerts(state) {
  const alerts = state.price_alerts || [];
  $("#pa-empty").hidden = alerts.length > 0;
  $("#pa-rows").replaceChildren(...alerts.map((alert) => {
    const active = alert.status === "ACTIVE";
    const stateText = active ? t(state.watch_loop_running ? "pa.s.watching" : "pa.s.waiting") : t("pa.s.reached") + " " + (alert.seen_price || "");
    return el("tr", active ? null : { class: "done" }, el("th", { scope: "row", class: "mono nowrap" }, alert.symbol),
      el("td", { class: "mono nowrap" }, t("pa." + alert.side) + " " + alert.price), el("td", null, stateText), el("td", null, alert.note || ""),
      el("td", null, active ? button("×", "ghost", () => ideaAction("price-alert-remove", { id: alert.alert_id }, null, "#pa-answer")) : ""));
  }));
  const night = state.overnight, line = $("#pa-overnight");
  line.hidden = !night || !night.session_start;
  if (!line.hidden) {
    const seen = (night.readings || []).filter((row) => row.confirmed).map((row) =>
      row.symbol + " " + row.price + (typeof row.change_percent === "number" ? " (" + (row.change_percent >= 0 ? "+" : "") + row.change_percent.toFixed(2) + "%)" : ""));
    line.textContent = t(night.in_session ? "pa.on.live" : "pa.on.last") + " " + (seen.length ? seen.join(", ") : t("pa.on.none"))
      + (night.last_error ? " · " + t("pa.on.error") : "");
  }
  $("#pc-enabled").checked = Boolean(state.phone_confirm);
}
function addPriceAlert(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target).entries());
  const body = { symbol: data.symbol.trim().toUpperCase(), side: data.side, price: data.price.trim() };
  if (data.note.trim()) body.note = data.note.trim();
  ideaAction("price-alert-add", body, () => event.target.reset(), "#pa-answer");
}
async function recordStop(event) {
  event.preventDefault();
  if (busy) return;
  busy = true;
  const form = $("#protect-form"), body = { symbol: form.elements.symbol.value };
  body[form.elements.basis.value] = form.elements.value.value.trim();
  if (form.elements.lasts.value === "today") body.today_only = true;
  let result;
  try { result = await api("/api/act/protect", body); } catch (error) { result = { status: "FAILED", reason: String(error) }; } finally { busy = false; }
  const answer = $("#protect-answer");
  if (result.status === "REJECTED" || result.status === "FAILED" || !result.protects) {
    answer.replaceChildren(el("div", { class: "verdict-no" }, el("strong", null, t("protect.refused")), " ",
      ("protect.r." + result.reason) in EN ? el("span", null, t("protect.r." + result.reason)) : el("span", { class: "mono" }, String(result.reason || result.status))));
  } else {
    const loss = String(result.protects.loss_at_stop_usd);
    answer.replaceChildren(el("div", { class: "verdict-ok" }, el("strong", null, t("protect.done")), el("div", { class: "ordertext" }, result.order || ""),
      el("p", null, loss.startsWith("-") ? t("protect.gain") + loss.slice(1) : t("protect.loss") + loss)));
    form.elements.value.value = "";
  }
  await refresh();
}
const LIMIT_FIELDS = ["max_quantity_per_order", "max_notional_per_order", "max_working_orders", "order_quantity", "max_daily_loss", "stop_gap_percent"];
let limitsDirty = false;
async function saveLimits(event) {
  event.preventDefault();
  if (busy) return;
  const form = event.target.elements;
  const limits = { max_notional_per_order: form.max_notional_per_order.value.trim(), max_daily_loss: form.max_daily_loss.value.trim(), stop_gap_percent: form.stop_gap_percent.value.trim() };
  for (const name of ["max_quantity_per_order", "max_working_orders", "order_quantity"]) limits[name] = Number(form[name].value);
  limits.use_margin = form.use_margin.value === "on";
  busy = true;
  let result;
  try { result = await api("/api/act/limits-change", { limits }); } catch (error) { result = { status: "FAILED", reason: String(error) }; } finally { busy = false; }
  const saved = result.status === "LIMITS_SAVED";
  $("#limits-answer").textContent = saved ? t("limits.saved") : t("alerts.failed") + (result.reason || result.status);
  if (saved) limitsDirty = false;
  await refresh();
}
let ideaForTicket = null;
function renderIdeas(ideas) {
  $("#idea-empty").hidden = ideas.length > 0;
  $("#idea-rows").replaceChildren(...ideas.map((idea) => {
    const open = idea.status === "NEW";
    const actions = !open ? "" : el("div", { class: "rowactions" },
      idea.direction === "WATCH" ? "" : button(t("idea.use"), "", () => useIdea(idea)),
      button(t("idea.taken"), "", () => ideaAction("idea-take", { id: idea.idea_id })),
      button(t("idea.dismiss"), "ghost", () => ideaAction("idea-dismiss", { id: idea.idea_id })));
    // A link out to the research site's search for this symbol. Reading only: nothing comes back into the panel.
    const research = el("a", { href: RESEARCH_SITE + "?q=" + encodeURIComponent(idea.symbol), target: "_blank", rel: "noopener noreferrer",
                               class: "fine", title: t("idea.lookup") }, t("idea.lookup"));
    const levels = [["entry", "idea.l.entry"], ["stop", "idea.l.stop"], ["target", "idea.l.target"]].filter(([name]) => idea[name])
      .map(([name, key]) => t(key) + " " + idea[name]).join(" · ");
    // What became of the ticket the person recorded for this idea: its state and the fills of its order.
    const followed = !idea.ticket_id ? "" : t("idea.ticket") + " " + (idea.ticket_status || "?")
      + (idea.fills && idea.fills.length ? " · " + idea.fills.map((fill) => fill.side + " " + fill.quantity + " @ " + fill.price).join(", ") : "");
    return el("tr", open ? null : { class: "done" }, el("th", { scope: "row", class: "mono nowrap" }, idea.symbol, el("div", null, research)),
      el("td", { class: "nowrap" }, t("idea." + idea.direction) + (idea.confidence ? " · " + idea.confidence : "")),
      el("td", null, idea.thesis, levels ? el("div", { class: "mono fine" }, levels) : "", idea.reference ? el("div", { class: "fine" }, idea.reference) : "",
        followed ? el("div", { class: "fine" }, followed) : ""),
      el("td", { class: "mono nowrap" }, idea.source), el("td", { class: "mono nowrap" }, idea.valid_until),
      el("td", { class: "nowrap" }, t("idea.s." + idea.status)), el("td", null, actions));
  }));
}
// Puts the idea's symbol and side into the ticket form. Nothing is recorded: the person still fills in and records the ticket.
function useIdea(idea) {
  const form = $("#ticket");
  form.elements.instrument_type.value = "EQUITY";
  form.elements.symbol.value = idea.symbol;
  form.elements.side.value = idea.direction === "EXIT" ? "SELL" : "BUY";
  if (idea.entry && idea.direction === "LONG") {          // the source's entry price becomes the limit you can still change
    form.elements.order_type.value = "LIMIT";
    form.elements.limit_price.value = idea.entry;
  }
  ideaForTicket = { id: idea.idea_id, symbol: idea.symbol };   // noted on the idea once you record a ticket for this symbol
  showFields();
  $("#new").scrollIntoView();
  form.elements.quantity.focus();
}
async function ideaAction(action, body, done, where = "#idea-answer") {
  if (busy) return;
  busy = true;
  let result;
  try { result = await api("/api/act/" + action, body); } catch (error) { result = { status: "FAILED", reason: String(error) }; } finally { busy = false; }
  const refused = result.status === "REJECTED" || result.status === "FAILED" || result.change;
  $(where).textContent = refused ? t("alerts.failed") + (result.reason || result.change || result.status) : t("idea.saved");
  if (!refused && done) done();
  await refresh();
}
function addIdea(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target).entries());
  const idea = { symbol: data.symbol.trim().toUpperCase(), direction: data.direction, thesis: data.thesis.trim(), source: data.source.trim().toLowerCase(),
                 valid_until: data.valid_until };
  for (const name of ["entry", "stop", "target"]) if (data[name].trim()) idea[name] = data[name].trim();
  if (data.reference.trim()) idea.reference = data.reference.trim();
  ideaAction("idea-add", { idea }, () => event.target.reset());
}
let alertDirty = false;                 // the person is editing the alert table: a refresh must not overwrite what they typed
function age(seconds) {
  return seconds < 90 ? seconds + " s" : seconds < 5400 ? Math.round(seconds / 60) + " min" : Math.round(seconds / 3600) + " h";
}
function renderQuoteRecord(state) {
  const record = state.quote_record;
  if (!record) { $("#qr-state").textContent = t("qr.off"); $("#qr-file").textContent = ""; return; }
  const lines = Object.entries(record.lines_today || {}).map(([symbol, count]) => symbol + " " + count);
  $("#qr-state").textContent = t(record.running ? "qr.on" : "qr.off") + " · " + (lines.length ? t("qr.lines") + ": " + lines.join(", ") : t("qr.none"))
    + (record.running && typeof record.newest_line_age_seconds === "number" ? " · " + t("qr.age", { n: record.newest_line_age_seconds }) : "");
  $("#qr-file").textContent = record.file || "";
}
function renderExternal(state) {
  renderQuoteRecord(state);
  const readings = state.external || [], settings = state.alert_settings || {};
  const byId = Object.fromEntries(readings.map((item) => [item.source + "|" + item.id, item]));
  const watching = settings.watching || readings.filter((item) => item.source !== "composite").map((item) => ({ source: item.source, id: item.id }));
  $("#venue-empty").hidden = watching.length > 0;
  $("#venue-rows").replaceChildren(...watching.map((entry) => {
    const item = byId[entry.source + "|" + entry.id];
    const remove = el("td", null, button("×", "ghost", () => externalAction("watch-remove", { source: entry.source, id: entry.id })));
    if (!item) return el("tr", null, el("th", { scope: "row", class: "mono nowrap" }, entry.id), el("td", null, entry.source), el("td", { colspan: "5", class: "fine" }, t("ven.notyet")), remove);
    if (item.failed) return el("tr", null, el("th", { scope: "row", class: "mono nowrap" }, entry.id), el("td", null, entry.source), el("td", { colspan: "5" }, t("ext.failed") + ": " + item.failed), remove);
    const traded = item.last_trade_age_seconds;
    // A venue whose last trade is more than five minutes old is not used in a group: say so where the eye is.
    const tradeCell = traded === undefined || traded === null ? "—" : age(traded) + " " + t("ext.ago") + (traded > 300 ? " · " + t("ven.thin") : "");
    return el("tr", null, el("th", { scope: "row", class: "mono nowrap" }, entry.id), el("td", null, entry.source),
      el("td", { class: "mono nowrap" }, item.question ? String(item.price ?? "—") + " · " + item.question : String(item.price ?? "—")),
      el("td", { class: "mono nowrap" }, item.volume_24h_usd === undefined ? "—" : Math.round(Number(item.volume_24h_usd)).toLocaleString()),
      el("td", { class: "mono nowrap" }, item.funding_rate === undefined ? "—" : (Number(item.funding_rate) * 100).toFixed(4) + "%"),
      el("td", { class: "nowrap" }, tradeCell),
      el("td", { class: "nowrap" }, age(item.age_seconds) + " " + t("ext.ago") + (item.age_seconds > 900 ? " · " + t("ext.old") : "")), remove);
  }));

  $("#notify-test").disabled = !state.notices_configured;
  if (!state.notices_configured && !$("#alert-answer").textContent) $("#alert-answer").textContent = t("alerts.nonotice");
  const form = $("#alert-form"), problem = $("#alert-error");
  problem.hidden = !settings.error;
  if (settings.error) problem.textContent = t("alerts.error") + settings.error;
  form.hidden = !settings.groups;
  if (!settings.groups || alertDirty || form.contains(document.activeElement)) return;
  $("#alert-groups").replaceChildren(...settings.groups.map((group) => {
    const reading = byId["composite|" + group.group] || {}, move = group.latest_move_percent;
    const moved = move === null || move === undefined ? t("alerts.nodata")
      : (move > 0 ? "+" : "") + Number(move).toFixed(2) + "%" + (group.latest_age_seconds === null || group.latest_age_seconds === undefined ? "" : " · " + age(group.latest_age_seconds) + " " + t("ext.ago"));
    const venues = reading.venues_used === undefined ? group.members.length + " " + t("grp.listed")
      : t("grp.used", { n: String(reading.venues_used), x: String(reading.venues_excluded) }) + (reading.inconsistent ? " · " + t("ext.inconsistent") : "");
    const verdict = move === null || move === undefined ? "—" : !group.alerts_apply_now ? t("grp.outside")
      : group.would_alert_at_this_level ? t("alerts.would") : t("grp.quiet");
    return el("tr", null, el("th", { scope: "row", class: "mono nowrap" }, group.group, el("br"), el("span", { class: "fine" }, t("grp." + group.kind))),
      el("td", { class: "mono nowrap" }, moved), el("td", { title: group.members.join(" ") }, venues),
      el("td", null, el("input", { type: "number", min: "0.05", max: "50", step: "0.05", value: String(group.threshold_percent), "data-group": group.group,
                                   "aria-label": group.group + " " + t("alerts.threshold") })),
      el("td", null, verdict), el("td", null, button("×", "ghost", () => externalAction("alert-group-remove", { name: group.group }))));
  }));
  $("#alert-when").value = settings.when;
  $("#alert-enabled").checked = settings.enabled;
}
async function externalAction(action, body, done) {
  if (busy) return;
  busy = true;
  let result;
  try { result = await api("/api/act/" + action, body); } catch (error) { result = { status: "FAILED", reason: String(error) }; } finally { busy = false; }
  const saved = result.status === "EXTERNAL_SETTINGS_SAVED" || result.status === "ALERT_SETTINGS_SAVED";
  $(action === "alert-settings" ? "#alert-answer" : "#external-answer").textContent = saved ? t("alerts.saved") : t("alerts.failed") + (result.reason || result.status);
  if (saved) { alertDirty = false; if (done) done(); }
  await refresh();
}
function saveAlertSettings(event) {
  event.preventDefault();
  const thresholds = {};
  for (const input of document.querySelectorAll("#alert-groups input")) thresholds[input.dataset.group] = Number(input.value);
  if (document.activeElement) document.activeElement.blur();          // so that the saved values are shown again
  externalAction("alert-settings", { thresholds, when: $("#alert-when").value, enabled: $("#alert-enabled").checked });
}
function addGroup(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target).entries());
  externalAction("alert-group-add", { name: data.name.trim().toUpperCase(), kind: data.kind, move_percent: Number(data.move_percent),
                                      members: data.members.split(/[\s,]+/).filter(Boolean) }, () => event.target.reset());
}
function addWatched(event) {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target).entries());
  const body = { id: data.id.trim() };
  if (data.source) body.source = data.source;
  externalAction("watch-add", body, () => event.target.reset());
}
function _unknown(status) {
  return ["SUBMITTING", "SUBMISSION_UNKNOWN", "PERSISTENCE_FAILED"].includes(status);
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
  $("#language").addEventListener("click", () => {
    language = language === "zh" ? "en" : "zh";
    try { sessionStorage.setItem("levyquant.uiLanguage", language); } catch (error) { /* not saved */ }
    applyLanguage();
    showFields();                                         // the labels that depend on the instrument are set again
  });
  $("#theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("levyquant.uiTheme", next); } catch (error) { /* not saved */ }
  });
  $('#ticket [name="order_type"]').addEventListener("input", showFields);
  $('#ticket [name="instrument_type"]').addEventListener("input", showFields);
  $('#ticket [name="side"]').addEventListener("input", showFields);
  $("#alert-form").addEventListener("submit", saveAlertSettings);
  $("#alert-form").addEventListener("input", () => { alertDirty = true; $("#alert-answer").textContent = ""; });
  $("#idea-form").addEventListener("submit", addIdea);
  $("#pa-form").addEventListener("submit", addPriceAlert);
  $("#pc-enabled").addEventListener("change", (event) => ideaAction("phone-confirm", { enabled: event.target.checked }, null, "#pa-answer"));
  $("#limits-form").addEventListener("submit", saveLimits);
  $("#protect-form").addEventListener("submit", recordStop);
  $("#limits-form").addEventListener("input", () => { limitsDirty = true; $("#limits-answer").textContent = ""; });
  $("#group-form").addEventListener("submit", addGroup);
  $("#notify-test").addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    let result;
    try { result = await api("/api/act/notify-test", {}); } catch (error) { result = { status: "FAILED", reason: String(error) }; } finally { busy = false; }
    $("#alert-answer").textContent = result.status === "NOTIFY_TEST_SENT" ? t("alerts.testsent") : t("alerts.testfailed") + (result.reason || result.status);
  });
  $("#watch-form").addEventListener("submit", addWatched);
$("#ticket").addEventListener("submit", (event) => {
    event.preventDefault();
    const data = Object.fromEntries(new FormData($("#ticket")).entries());
    const option = data.instrument_type === "OPTION";
    const type = option ? "LIMIT" : data.order_type;       // a disabled select is not in the form data
    const ticket = { symbol: data.symbol.trim().toUpperCase(), side: data.side, quantity: Number(data.quantity), order_type: type,
                     max_notional: data.max_notional.trim() };
    // The system knows two option actions: a buy opens, a sell closes what it bought.
    if (option) Object.assign(ticket, { instrument_type: "OPTION", open_close: data.side === "BUY" ? "OPEN" : "CLOSE" });
    for (const name of ["limit_price", "stop_price", "trail_type", "trail_value", "limit_offset", "target_price", "not_before"]) {
      const label = $(`#ticket [name="${name}"]`).closest("label");
      if (!label.hidden && data[name].trim() !== "") ticket[name] = data[name].trim();
    }
    const request = { ticket };
    if (!option && data.side === "BUY" && type === "LIMIT" && (data.exit_stop.trim() !== "" || data.exit_target.trim() !== "")) {
      // A target without a stop is sent as it is, so the program refuses it with its own reason.
      request.exit = { stop_price: data.exit_stop.trim() };
      if (data.exit_target.trim() !== "") request.exit.target_price = data.exit_target.trim();
    }
    if (state && state.mode === "AUTO_EXECUTE") {
      // In fully automatic mode recording IS confirming: ask first, exactly as for the Confirm button.
      pendingTicket = request;
      $("#answer").replaceChildren(el("div", { class: "verdict-no" }, el("p", null, t("ask.auto")),
        el("div", { class: "rowactions" }, button(t("b.yes"), "go", () => command("ticket", pendingTicket)),
          button(t("b.no"), "", () => { pendingTicket = null; $("#answer").replaceChildren(); }))));
      return;
    }
    command("ticket", request);
  });
  showFields();
  applyLanguage();
  refresh();
  setInterval(refresh, REFRESH_MS);       // also while a question is open: what the page shows must never go stale
}
start();
