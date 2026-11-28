"""Offline-only: volatility history through the official CLI (fake runner) and the research arithmetic."""
from datetime import date, datetime, timedelta, timezone
import json
import math

import pytest

from trading_system import cli
from trading_system import volatility_research as research
from trading_system.cli_paper_read import CliReadError
from trading_system.volatility_data import (OfficialCliVolatilitySource, _VolatilityReader, from_csv, load_history, to_csv, vol_compare,
                                            vol_history)
from trading_system.volatility_research import VolatilityError

NOW = datetime(2026, 11, 28, 15, 0, tzinfo=timezone.utc)
STATUS = {"permissions": {"quote": True, "trade": False}, "quote_permissions": ["quote:read", "quote:write"]}


def refused(code, function, *args, **kwargs):
    with pytest.raises(VolatilityError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code


def business_days(count, last=date(2026, 11, 27)):
    days, day = [], last
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    return days[::-1]


def series(count=600, *, daily=0.01, iv=20.0):
    """Prices that alternate up and down by exactly ``daily`` (log), so realised volatility is known in closed form."""
    rows, price = [], 100.0
    for index, day in enumerate(business_days(count)):
        price *= math.exp(daily if index % 2 else -daily)
        rows.append({"date": day, "price": price, "iv": iv, "hv": 0.0})
    return rows


def expected_volatility(daily, window):
    # Returns alternate +d and -d: for an even window the mean is zero and the sample variance is d^2 * n / (n - 1).
    return math.sqrt(daily * daily * window / (window - 1) * 252) * 100


# ---- arithmetic ----------------------------------------------------------------------------------------

def test_realised_volatility_matches_a_case_worked_out_by_hand():
    assert research.realized_volatility([0.01, -0.01]) == pytest.approx(math.sqrt(0.0002 * 252) * 100)      # mean 0, variance 2e-4
    assert research.realized_volatility([0.02, 0.02, 0.02]) == 0
    refused("WINDOW_TOO_SHORT", research.realized_volatility, [0.01])
    rows = series(60, daily=0.01)
    trailing, forward = research.trailing_realized(rows, 20), research.forward_realized(rows, 20)
    assert trailing[:20] == [None] * 20 and forward[-20:] == [None] * 20                                    # never filled in
    assert trailing[25] == pytest.approx(expected_volatility(0.01, 20)) and forward[5] == pytest.approx(expected_volatility(0.01, 20))


def test_forward_volatility_uses_only_the_days_after_the_date():
    rows = series(80, daily=0.001)
    for index in range(40, 80):                                                # the second half is ten times as volatile
        rows[index]["price"] = rows[index - 1]["price"] * math.exp(0.01 if index % 2 else -0.01)
    forward, trailing = research.forward_realized(rows, 10), research.trailing_realized(rows, 10)
    assert forward[45] == pytest.approx(expected_volatility(0.01, 10)) and trailing[35] == pytest.approx(expected_volatility(0.001, 10))
    assert forward[20] < 5 < forward[45]                                        # day 20 looks forward into the calm part only


def test_the_premium_summary_reports_implied_minus_what_then_happened():
    rows = series(300, daily=0.01, iv=20.0)                                     # realised is about 15.9 at every date
    summary = research.premium_summary(rows, 21)
    realised = summary["realized_forward"]["mean"]
    assert summary["days"] == 300 - 21 and summary["independent_windows"] == (300 - 21) // 21
    assert realised == pytest.approx(15.87, abs=0.6) and summary["premium"]["mean"] == pytest.approx(20.0 - realised)
    assert summary["share_iv_above_realized"] == 1.0 and summary["first_date"] == rows[0]["date"]
    cheap = research.premium_summary(series(300, daily=0.01, iv=10.0), 21)
    assert cheap["share_iv_above_realized"] == 0.0 and cheap["premium"]["mean"] < 0
    assert set(summary["by_implied_level"]) == {"low_iv", "middle_iv", "high_iv"}


def test_the_vendors_historical_volatility_is_measured_not_assumed():
    rows = series(200, daily=0.01)
    ours = research.trailing_realized(rows, 30)
    for row, value in zip(rows, ours):
        row["hv"] = value if value is not None else 0.0                        # the "vendor" used a 30-day window
    ranking = research.calibrate_trailing_window(rows)
    assert ranking[0]["window"] == 30 and ranking[0]["mean_abs_difference"] < 1e-9
    refused("NOT_ENOUGH_HISTORY", research.calibrate_trailing_window, series(15))


def test_a_forecast_is_compared_with_implied_volatility_on_the_same_dates():
    rows = series(300, daily=0.01, iv=20.0)                                     # realised about 15.9
    days = [row["date"] for row in rows]
    good = research.compare_forecast(rows, {day: 16.0 for day in days}, 21)
    assert good["forecast"]["mae"] < 1 < good["implied"]["mae"] and good["share_forecast_closer_than_implied"] == 1.0
    assert good["share_direction_right"] == 1.0                                 # it said "options are dear" and they were
    bad = research.compare_forecast(rows, {day: 30.0 for day in days}, 21)
    assert bad["forecast"]["mae"] > bad["implied"]["mae"] and bad["share_direction_right"] == 0.0
    assert "must not have used later data" in good["warning"] and good["days"] == 300 - 21
    refused("NOT_ENOUGH_OVERLAP", research.compare_forecast, rows, {date(1999, 1, 4): 16.0}, 21)
    refused("EMPTY_FORECASTS", research.compare_forecast, rows, {}, 21)
    refused("INVALID_FORECAST", research.compare_forecast, rows, {days[0]: -1.0}, 21)
    refused("INVALID_FORECAST", research.compare_forecast, rows, {"2026-01-05": 16.0}, 21)


def test_series_that_are_not_clean_daily_history_are_refused():
    rows = series(30)
    refused("SERIES_NOT_IN_DATE_ORDER", research.check_series, rows[::-1])
    refused("SERIES_NOT_IN_DATE_ORDER", research.check_series, [rows[0], rows[0]])
    refused("INVALID_SERIES_ROW", research.check_series, [{**rows[0], "price": 0}])
    refused("INVALID_SERIES_ROW", research.check_series, [{**rows[0], "date": "2026-11-27"}])
    refused("EMPTY_SERIES", research.check_series, [])
    refused("INVALID_WINDOW", research.forward_realized, rows, 1)
    refused("NOT_ENOUGH_HISTORY", research.premium_summary, series(22), 21)


# ---- reading through the CLI ---------------------------------------------------------------------------

class FakeCli:
    def __init__(self, count=700):
        self.calls, self.status = [], dict(STATUS)
        self.rows = [{"time": row["date"].isoformat(), "iv": row["iv"], "hv": 12.5, "underlying_price": repr(round(row["price"], 6)),
                      "timestamp": 1} for row in series(count)]

    def __call__(self, argv, timeout):
        args = tuple(argv[1:-2])
        self.calls.append(args)
        if args == ("auth", "status"):
            return 0, json.dumps(self.status).encode()
        if args[0] == "option-underlying-his-volatility":
            rows = self.rows if len(args) == 4 else [row for row in self.rows if row["time"] <= args[5]]
            return 0, json.dumps({"volatilities": rows[::-1][:260]}).encode()          # newest first, one page
        raise AssertionError("unexpected offline CLI command")

    def data_calls(self):
        return [args for args in self.calls if args[0] != "auth"]


@pytest.fixture
def exe(tmp_path):
    path = tmp_path / "moomoo.exe"
    path.write_bytes(b"offline placeholder, never executed")
    return path


def source(exe, fake):
    return OfficialCliVolatilitySource(exe, runner=fake, clock=lambda: NOW)


def test_only_the_volatility_history_command_can_be_built(exe):
    reader = _VolatilityReader(exe, runner=FakeCli(), clock=lambda: NOW)
    assert reader._permitted(("option-underlying-his-volatility", "US.SPY", "--count", "260"))
    assert reader._permitted(("option-underlying-his-volatility", "US.SPY", "--count", "260", "--end-time", "2025-11-14"))
    for args in [("option-underlying-his-volatility", "US.SPY", "--count", "9999"), ("option-underlying-his-volatility", "US.SPY"),
                 ("option-underlying-his-volatility", "US.SPY", "--count", "260", "--end-time", "yesterday"),
                 ("option-underlying-his-volatility", "HK.00700", "--count", "260"), ("sim", "order", "buy", "US.SPY", "1"),
                 ("sim", "account", "list"), ("option", "chain", "US.SPY"), ("quote", "US.SPY")]:
        assert not reader._permitted(args), args
        with pytest.raises(CliReadError):
            reader._json(*args)


def test_pages_are_stitched_by_date_oldest_first(exe):
    fake = FakeCli(700)
    history = source(exe, fake).read_history("SPY", years=3)
    rows = history["rows"]
    assert len(rows) == 700 and history["pages"] == 3 and [row["date"] for row in rows] == sorted(row["date"] for row in rows)
    calls = fake.data_calls()
    assert calls[0] == ("option-underlying-his-volatility", "US.SPY", "--count", "260")
    assert calls[1][4] == "--end-time" and calls[1][5] == rows[-260]["date"].isoformat()      # the oldest date of the first page
    assert len(source(exe, FakeCli(100)).read_history("SPY", years=5)["rows"]) == 100          # stops when nothing older comes back
    assert len(source(exe, FakeCli(700)).read_history("SPY", years=1)["rows"]) == 260


@pytest.mark.parametrize("change,code", [({"iv": -1}, "INVALID_VOLATILITY_ROW"), ({"iv": "23.1"}, "INVALID_VOLATILITY_ROW"),
    ({"hv": float("nan")}, "INVALID_VOLATILITY_ROW"), ({"underlying_price": 728.32}, "INVALID_VOLATILITY_ROW"),
    ({"underlying_price": "0"}, "INVALID_VOLATILITY_ROW"), ({"time": "27/11/2026"}, "INVALID_VOLATILITY_ROW"),
    ({"time": "2026-13-45"}, "INVALID_VOLATILITY_ROW"), ({"iv": True}, "INVALID_VOLATILITY_ROW"), ({"iv": 10 ** 400}, "INVALID_VOLATILITY_ROW")])
def test_a_malformed_row_fails_the_read(exe, change, code):
    fake = FakeCli(50)
    fake.rows[10] = {**fake.rows[10], **change}
    refused(code, source(exe, fake).read_history, "SPY")


def test_requests_and_sign_ins_that_are_not_acceptable_read_nothing(exe):
    fake = FakeCli(50)
    reader = source(exe, fake)
    for underlying, years, code in (("spy", 3, "INVALID_UNDERLYING"), ("SPX", 3, "INDEX_OPTIONS_NOT_SUPPORTED"), ("SPY", 0, "INVALID_HISTORY_LENGTH"),
                                    ("SPY", 13, "INVALID_HISTORY_LENGTH"), ("SPY", 3.0, "INVALID_HISTORY_LENGTH")):
        refused(code, reader.read_history, underlying, years=years)
    assert fake.data_calls() == []
    for status in ({**STATUS, "permissions": {"quote": True, "trade": True}}, {"permissions": {"quote": False, "trade": False}, "quote_permissions": []}):
        fake = FakeCli(50)
        fake.status = status
        reader = source(exe, fake)
        refused("QUOTE_NOT_CONFIGURED", reader.read_history, "SPY")
        refused("QUOTE_NOT_CONFIGURED", reader.read_history, "SPY")           # and a failed check is not forgotten
        assert fake.data_calls() == []


def test_two_pages_that_disagree_about_a_date_fail_the_read(exe):
    class Shifting(FakeCli):
        def __call__(self, argv, timeout):
            code, body = super().__call__(argv, timeout)
            args = tuple(argv[1:-2])
            if len(args) == 6:                                                # the second page reports another value for the shared date
                payload = json.loads(body)
                payload["volatilities"][0]["iv"] += 5
                body = json.dumps(payload).encode()
            return code, body
    refused("PAGES_DISAGREE_ABOUT_A_DATE", source(exe, Shifting(700)).read_history, "SPY")


# ---- saving, loading, the commands ----------------------------------------------------------------------

def test_the_file_round_trips_exactly_and_other_files_are_refused(tmp_path):
    rows = series(40)
    assert from_csv(to_csv(rows)) == rows
    for bad in (b"", b"date,price\n2026-11-27,1\n", b"date,iv,hv,price\nnot-a-date,1,1,1\n", b"date,iv,hv,price\n2026-11-27,1,1\n", b"\xff\xfe"):
        refused("INVALID_VOLATILITY_FILE", from_csv, bad)
    refused("NO_SAVED_HISTORY", load_history, tmp_path, "SPY")
    refused("INVALID_UNDERLYING", load_history, tmp_path, "../SPY")


def test_vol_history_saves_under_the_runtime_folder_and_describes_the_series(exe, tmp_path):
    fake = FakeCli(700)
    result = vol_history(exe, underlying="SPY", years=3, runtime_dir=tmp_path / "runtime", runner=fake, clock=lambda: NOW)
    assert result["status"] == "VOLATILITY_HISTORY_SAVED" and result["rows"] == 700 and result["pages"] == 3
    assert result["orders_submitted"] is False and result["account_queries"] is False and all(args[0] != "sim" for args in fake.calls)
    saved = tmp_path / "runtime" / "volatility" / "SPY.csv"
    assert saved.is_file() and str(saved) == result["saved_to"] and len(load_history(tmp_path / "runtime", "SPY")) == 700
    manifest = json.loads((tmp_path / "runtime" / "volatility" / "SPY.json").read_text(encoding="utf-8"))
    assert manifest["sha256"] == result["sha256"] and "not documented" in manifest["columns"]["iv"]
    assert result["implied_minus_realized"]["share_iv_above_realized"] == 1.0 and "Not a trading rule" in result["note"]
    failed = vol_history(exe, underlying="SPX", years=3, runtime_dir=tmp_path / "runtime", runner=FakeCli(), clock=lambda: NOW)
    assert failed["status"] == "FAILED" and failed["code"] == "INDEX_OPTIONS_NOT_SUPPORTED"


def test_vol_compare_reads_a_forecast_file_and_compares_it(exe, tmp_path):
    runtime = tmp_path / "runtime"
    vol_history(exe, underlying="SPY", years=3, runtime_dir=runtime, runner=FakeCli(700), clock=lambda: NOW)
    rows = load_history(runtime, "SPY")
    forecast = tmp_path / "forecast.csv"
    forecast.write_text("date,forecast\n" + "\n".join(f"{row['date'].isoformat()},16.0" for row in rows) + "\n", encoding="utf-8")
    result = vol_compare(underlying="SPY", runtime_dir=runtime, forecast_csv=forecast)
    assert result["status"] == "FORECAST_COMPARED" and result["forecast_rows"] == 700
    assert result["comparison"]["forecast"]["mae"] < result["comparison"]["implied"]["mae"]
    for text, code in (("day,value\n2026-11-27,16\n", "INVALID_FORECAST_FILE"), ("date,forecast\nsoon,16\n", "INVALID_FORECAST_FILE"),
                       ("date,forecast\n2026-11-27,16\n2026-11-27,17\n", "DUPLICATE_FORECAST_DATE"), ("date,forecast\n1999-01-04,16\n", "NOT_ENOUGH_OVERLAP")):
        forecast.write_text(text, encoding="utf-8")
        assert vol_compare(underlying="SPY", runtime_dir=runtime, forecast_csv=forecast)["code"] == code
    assert vol_compare(underlying="SPY", runtime_dir=runtime, forecast_csv=tmp_path / "missing.csv")["code"] == "FORECAST_FILE_UNREADABLE"
    assert vol_compare(underlying="QQQ", runtime_dir=runtime, forecast_csv=forecast)["code"] == "NO_SAVED_HISTORY"


def test_the_commands_need_a_runtime_folder_and_the_official_cli(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("TRADING_PAPER_CLI", raising=False)
    monkeypatch.delenv("TRADING_RUNTIME_DIR", raising=False)
    assert cli.main(["vol-history", "--underlying", "SPY"]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "FAILED"
    assert cli.main(["--runtime-dir", str(tmp_path / "runtime"), "vol-compare", "--underlying", "SPY", "--forecast", str(tmp_path / "x.csv")]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "NO_SAVED_HISTORY"
