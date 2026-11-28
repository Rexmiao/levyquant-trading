"""Offline-only: 5-minute bars and quotes through the official CLI, with a fake process runner."""
from datetime import datetime, timedelta, timezone
import json

import pandas as pd
import pytest

from trading_system import cli
from trading_system.cli_marketdata import OfficialCliMarketSource, _QuoteReader, market_check
from trading_system.cli_paper_read import CliReadError
from trading_system.marketdata import MarketDataError


OPEN = datetime(2024, 3, 11, 13, 30, tzinfo=timezone.utc)          # a regular XNYS session, 09:30 New York
AS_OF = datetime(2024, 3, 11, 14, 5, 10, tzinfo=timezone.utc)      # seven completed bars
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"]}


def ms(moment):
    return int(moment.timestamp() * 1000)


def bar(end, price=100.0, **changes):
    return {"time_key": ms(end), "open_price": price, "high_price": price + 1, "low_price": price - 1,
            "close_price": price + .5, "volume": 1000, **changes}


class FakeCli:
    def __init__(self, bars=7):
        self.calls, self.status = [], dict(STATUS)
        self.session = [bar(OPEN + timedelta(minutes=5 * (n + 1)), 100 + n) for n in range(bars)]
        self.extra = [bar(OPEN - timedelta(hours=17, minutes=30) + timedelta(minutes=5 * n)) for n in range(1, 4)]  # previous day
        self.quotes = {}
        self.error = None

    def __call__(self, argv, timeout):
        args = tuple(argv[1:-2])
        self.calls.append(args)
        if self.error and args[0] != "auth":
            raise self.error
        if args == ("auth", "status"):
            return 0, json.dumps(self.status).encode()
        if args[0] == "kline":
            return 0, json.dumps({"kline_list": [{**row, "code": args[1]} for row in self.extra + self.session]}).encode()
        if args[0] == "quote":
            return 0, json.dumps([self.quotes[code] for code in args[1:]]).encode()
        raise AssertionError("unexpected offline CLI command")

    def market_calls(self):
        return [args for args in self.calls if args[0] != "auth"]


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


def source(exe, fake, now=AS_OF):
    return OfficialCliMarketSource(exe, runner=fake, clock=lambda: now)


def test_bars_are_converted_from_bar_end_to_bar_start_and_only_this_session_is_kept(exe, tmp_path):
    fake = FakeCli()
    frame, provenance = source(exe, fake).read_completed(["NVDA", "SPY"], AS_OF, tmp_path / "runtime")
    assert len(frame) == 14 and set(frame["symbol"]) == {"NVDA", "SPY"}
    nvda = frame[frame["symbol"] == "NVDA"]
    assert nvda["timestamp"].min() == pd.Timestamp(OPEN) and nvda["timestamp"].max() == pd.Timestamp(OPEN + timedelta(minutes=30))
    assert fake.market_calls() == [("kline", "US.NVDA", "--ktype", "6", "--autype", "0", "--num", "100"),
                                   ("kline", "US.SPY", "--ktype", "6", "--autype", "0", "--num", "100")]
    assert provenance["status"] == "READY" and provenance["source"] == "moomoo_official_cli"
    assert provenance["coverage"][0]["ignored"]["other_session"] == 3 and provenance["account_queries"] is False
    assert (tmp_path / "runtime" / "snapshots").is_dir()


def test_a_missing_bar_fails_the_whole_batch_and_nothing_is_filled_in(exe, tmp_path):
    fake = FakeCli()
    del fake.session[3]
    with pytest.raises(MarketDataError, match="STALE_OR_INCOMPLETE_QUOTE_BATCH") as caught:
        source(exe, fake).read_completed(["NVDA"], AS_OF, tmp_path / "runtime")
    assert caught.value.provenance["coverage"][0]["missing_bars"] == 1


def test_bars_that_are_not_due_yet_are_ignored_not_trusted(exe, tmp_path):
    fake = FakeCli(bars=9)                             # the provider already shows two bars beyond the expected one
    frame, provenance = source(exe, fake).read_completed(["NVDA"], AS_OF, tmp_path / "runtime")
    assert len(frame) == 7 and provenance["coverage"][0]["ignored"]["not_due_or_future"] == 2


@pytest.mark.parametrize("change,code", [({"high_price": 1}, "INVALID_COMPLETED_OHLC"), ({"open_price": 0}, "INVALID_COMPLETED_OHLCV"),
    ({"close_price": None}, "INVALID_COMPLETED_OHLCV"), ({"volume": -1}, "INVALID_COMPLETED_OHLCV"),
    ({"volume": True}, "INVALID_COMPLETED_OHLCV"), ({"time_key": "1710165900000"}, "INVALID_PROVIDER_BAR_TIME"),
    ({"time_key": ms(OPEN + timedelta(minutes=7))}, "QUOTE_INTERVAL_MISMATCH"), ({"code": "US.AMD"}, "QUOTE_SYMBOL_MISMATCH")])
def test_bad_bars_fail_closed(exe, tmp_path, change, code):
    fake = FakeCli()
    original = fake.__call__
    def altered(argv, timeout):
        status, raw = original(argv, timeout)
        if argv[1] == "kline":
            payload = json.loads(raw)
            payload["kline_list"][-1].update(change)
            raw = json.dumps(payload).encode()
        return status, raw
    with pytest.raises(MarketDataError, match=code):
        OfficialCliMarketSource(exe, runner=altered, clock=lambda: AS_OF).read_completed(["NVDA"], AS_OF, tmp_path / "runtime")


def test_duplicate_bars_and_unreadable_answers_fail_closed(exe, tmp_path):
    fake = FakeCli()
    fake.session.append(dict(fake.session[-1]))
    with pytest.raises(MarketDataError, match="DUPLICATE_COMPLETED_BAR"):
        source(exe, fake).read_completed(["NVDA"], AS_OF, tmp_path / "a")
    for raw in (b"not json", b"[]", json.dumps({"kline_list": "x"}).encode()):
        runner = lambda argv, timeout, raw=raw: (0, json.dumps(STATUS).encode()) if argv[1] == "auth" else (0, raw)
        with pytest.raises(MarketDataError, match="INVALID_QUOTE_RESPONSE"):
            OfficialCliMarketSource(exe, runner=runner, clock=lambda: AS_OF).read_completed(["NVDA"], AS_OF, tmp_path / "b")


def test_a_token_with_trade_permission_is_not_used_for_market_data_either(exe, tmp_path):
    fake = FakeCli()
    fake.status = {**STATUS, "permissions": {"quote": True, "trade": True}}
    with pytest.raises(MarketDataError, match="QUOTE_NOT_CONFIGURED"):
        source(exe, fake).read_completed(["NVDA"], AS_OF, tmp_path / "runtime")
    assert fake.market_calls() == []
    no_quote = FakeCli()
    no_quote.status = {"permissions": {"quote": False, "trade": False}, "quote_permissions": []}
    with pytest.raises(MarketDataError, match="QUOTE_NOT_CONFIGURED"):
        source(exe, no_quote).read_completed(["NVDA"], AS_OF, tmp_path / "runtime2")
    assert no_quote.market_calls() == []


def test_closed_market_or_waiting_for_the_first_bar_runs_no_command(exe, tmp_path):
    fake = FakeCli()
    saturday = datetime(2024, 3, 9, 15, 0, tzinfo=timezone.utc)
    frame, provenance = source(exe, fake, saturday).read_completed(["NVDA"], saturday, tmp_path / "runtime")
    assert len(frame) == 0 and provenance["status"] == "MARKET_CLOSED" and fake.calls == []
    early = OPEN + timedelta(minutes=2)
    frame, provenance = source(exe, fake, early).read_completed(["NVDA"], early, tmp_path / "runtime")
    assert len(frame) == 0 and provenance["status"] == "WAITING_FOR_COMPLETED_BAR" and fake.calls == []


@pytest.mark.parametrize("args", [("sim", "account", "list"), ("sim", "order", "buy", "US.NVDA", "1"), ("account", "list"),
    ("kline", "US.NVDA"), ("kline", "US.NVDA", "--ktype", "1", "--autype", "0", "--num", "100"),
    ("kline", "NVDA", "--ktype", "6", "--autype", "0", "--num", "100"), ("quote",), ("quote", "US.NVDA", "US.NVDA"),
    ("quote", "--help"), ("watchlist", "--action", "add"), ("auth", "login")])
def test_only_the_two_market_data_commands_can_be_built(exe, args):
    fake = FakeCli()
    reader = _QuoteReader(exe, runner=fake, clock=lambda: AS_OF)
    reader.verify_grant()
    with pytest.raises(CliReadError, match="CLI_COMMAND_REFUSED"):
        reader._json(*args)
    assert fake.market_calls() == []


def test_quotes_need_the_providers_own_event_time_inside_five_seconds(exe, tmp_path):
    fake = FakeCli()
    fresh = AS_OF - timedelta(seconds=2)
    fake.quotes = {"US.NVDA": {"code": "US.NVDA", "last_price": 123.45, "data_time": ms(fresh)},
                   "US.SPY": {"code": "US.SPY", "last_price": 500, "data_time": ms(fresh)}}
    quotes = source(exe, fake).read_quotes(["NVDA", "SPY"], AS_OF, tmp_path / "runtime")
    assert quotes["NVDA"]["price"] == 123.45 and quotes["NVDA"]["reference_kind"] == "last_trade_limit_reference"
    assert quotes["NVDA"]["timestamp"] == "2024-03-11T14:05:08Z" and quotes["NVDA"]["bid_price"] is None
    assert fake.market_calls() == [("quote", "US.NVDA", "US.SPY")]
    for change, code in [({"data_time": ms(AS_OF - timedelta(seconds=5))}, "STALE_OR_FUTURE_SNAPSHOT_QUOTE"),
                         ({"data_time": ms(AS_OF + timedelta(seconds=2))}, "STALE_OR_FUTURE_SNAPSHOT_QUOTE"),
                         ({"data_time": ms(OPEN - timedelta(hours=1))}, "NON_RTH_SNAPSHOT_EVENT"),
                         ({"data_time": "2024-03-11"}, "INVALID_SNAPSHOT_FIELDS_OR_EVENT_TIME"),
                         ({"last_price": 0}, "INVALID_SNAPSHOT_PRICE"), ({"last_price": "123"}, "INVALID_SNAPSHOT_PRICE"),
                         ({"code": "US.AMD"}, "SNAPSHOT_SYMBOL_MISMATCH")]:
        bad = FakeCli()
        bad.quotes = {"US.NVDA": {"code": "US.NVDA", "last_price": 123.45, "data_time": ms(fresh), **change}}
        with pytest.raises(MarketDataError, match=code):
            source(exe, bad).read_quotes(["NVDA"], AS_OF, tmp_path / ("q" + code + str(len(str(change)))))
    closed = datetime(2024, 3, 9, 15, 0, tzinfo=timezone.utc)
    idle = FakeCli()
    with pytest.raises(MarketDataError, match="MARKET_CLOSED"):
        source(exe, idle, closed).read_quotes(["NVDA"], closed, tmp_path / "closed")
    assert idle.calls == []


def test_a_trade_printed_while_the_cli_was_running_is_fresh_not_future(exe, tmp_path):
    # The runtime takes as_of first; the two CLI processes then take about a second.
    moments = iter([AS_OF, AS_OF + timedelta(seconds=1.2), AS_OF + timedelta(seconds=1.2), AS_OF + timedelta(seconds=1.3)])
    last = [AS_OF + timedelta(seconds=1.3)]
    def clock():
        try:
            last[0] = next(moments)
        except StopIteration:
            pass
        return last[0]
    fake = FakeCli()
    fake.quotes = {"US.NVDA": {"code": "US.NVDA", "last_price": 123.45, "data_time": ms(AS_OF + timedelta(seconds=1))}}
    quotes = OfficialCliMarketSource(exe, runner=fake, clock=clock).read_quotes(["NVDA"], AS_OF, tmp_path / "runtime")
    assert quotes["NVDA"]["timestamp"] == "2024-03-11T14:05:11Z"
    old = FakeCli()                                    # a quote from well before the request is still refused
    old.quotes = {"US.NVDA": {"code": "US.NVDA", "last_price": 123.45, "data_time": ms(AS_OF - timedelta(seconds=6))}}
    with pytest.raises(MarketDataError, match="STALE_OR_FUTURE_SNAPSHOT_QUOTE"):
        source(exe, old).read_quotes(["NVDA"], AS_OF, tmp_path / "old")


def test_a_bar_stamped_at_the_open_means_an_unverified_label_convention(exe, tmp_path):
    fake = FakeCli()
    fake.session = [bar(OPEN + timedelta(minutes=5 * n), 100 + n) for n in range(8)]      # labelled by bar START
    with pytest.raises(MarketDataError, match="UNVERIFIED_PROVIDER_BAR_LABEL"):
        source(exe, fake).read_completed(["NVDA"], AS_OF, tmp_path / "runtime")


def test_a_forming_bar_with_an_odd_stamp_is_ignored_and_a_short_window_is_named_as_such(exe, tmp_path):
    fake = FakeCli()
    fake.session.append(bar(AS_OF + timedelta(seconds=3)))          # the bar still forming, stamped with its last update
    frame, provenance = source(exe, fake, AS_OF + timedelta(seconds=5)).read_completed(["NVDA"], AS_OF, tmp_path / "a")
    assert len(frame) == 7 and provenance["coverage"][0]["ignored"]["not_due_or_future"] == 1
    short = FakeCli()
    short.session, short.extra = short.session[3:], []              # the answer does not reach back to the open
    with pytest.raises(MarketDataError, match="HISTORY_WINDOW_TOO_SHORT"):
        source(exe, short).read_completed(["NVDA"], AS_OF, tmp_path / "b")


def test_the_token_is_checked_once_per_batch_and_failures_have_distinct_codes(exe, tmp_path):
    import subprocess
    fake = FakeCli()
    source(exe, fake).read_completed(["NVDA", "SPY"], AS_OF, tmp_path / "runtime")
    assert [args[0] for args in fake.calls] == ["auth", "kline", "kline"]
    for error, code in [(subprocess.TimeoutExpired("moomoo", 30), "QUOTE_REQUEST_TIMEOUT"), (OSError("x"), "QUOTE_PROVIDER_REJECTED")]:
        failing = FakeCli()
        failing.error = error
        with pytest.raises(MarketDataError, match=code):
            source(exe, failing).read_completed(["NVDA"], AS_OF, tmp_path / ("e" + code))
    expired = FakeCli()
    expired.status = {**STATUS, "token": {"expires_at": int(AS_OF.timestamp()) - 60}}
    expired.error = OSError("x")
    with pytest.raises(MarketDataError, match="QUOTE_TOKEN_EXPIRED"):
        source(exe, expired).read_completed(["NVDA"], AS_OF, tmp_path / "expired")
    with pytest.raises(MarketDataError, match="QUOTE_NOT_CONFIGURED"):
        OfficialCliMarketSource(tmp_path / "missing" / "moomoo.exe", runner=FakeCli(), clock=lambda: AS_OF).read_completed(
            ["NVDA"], AS_OF, tmp_path / "missing-run")


def test_bars_from_different_sources_never_share_a_namespace(exe, tmp_path):
    from trading_system.runtime import RuntimeConfig, TradingRuntime
    config = RuntimeConfig(runtime_dir=tmp_path / "local-runtime", symbols=("NVDA",))
    from trading_system.marketdata import market_state, next_capture_at
    with TradingRuntime(config, market_state=market_state, next_capture_at=next_capture_at) as runtime:
        desktop = (runtime.pool_key, runtime.strategy_version)
        runtime.set_market_source(source(exe, FakeCli()))
        assert runtime.pool_key != desktop[0] and runtime.strategy_version != desktop[1]
        runtime.set_market_source(None)
        assert (runtime.pool_key, runtime.strategy_version) == desktop


def test_market_check_reports_coverage_and_never_touches_an_account(exe, tmp_path):
    fake = FakeCli()
    summary = market_check(exe, symbols=("NVDA",), benchmark="SPY", as_of=AS_OF, runtime_dir=tmp_path / "runtime",
                           runner=fake, clock=lambda: AS_OF)
    assert summary["status"] == "BARS_READ" and summary["rows"] == 14 and summary["enough_for_a_signal"] is True
    assert summary["first_bar_start"] == "2024-03-11T13:30:00Z" and summary["last_bar_start"] == "2024-03-11T14:00:00Z"
    assert summary["orders_submitted"] is False and all(args[0] in ("auth", "kline") for args in fake.calls)
    short = FakeCli(bars=3)
    del short.session[1]
    failed = market_check(exe, symbols=("NVDA",), benchmark="SPY", as_of=OPEN + timedelta(minutes=15, seconds=10),
                          runtime_dir=tmp_path / "runtime2", runner=short, clock=lambda: OPEN + timedelta(minutes=15, seconds=10))
    assert failed["status"] == "FAILED" and failed["code"] == "STALE_OR_INCOMPLETE_QUOTE_BATCH"


def test_market_check_command_fails_closed_without_a_cli_path(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    code = cli.main(["--runtime-dir", str(tmp_path / "runtime"), "market-check", "--as-of", "2024-03-11T14:05:10Z"])
    report = json.loads(capsys.readouterr().out)
    assert code == 1 and report["status"] == "FAILED" and report["orders_submitted"] is False
    assert cli.main(["--runtime-dir", str(tmp_path / "runtime"), "market-check", "--as-of", "2024-03-11T14:05:10"]) == 1
