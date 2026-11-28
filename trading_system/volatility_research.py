"""Volatility research arithmetic: implied volatility against what then happened. Pure logic.

Input is a daily series for one underlying, oldest first, each day with a
closing price and the implied volatility quoted that day (percent, annualised).
Nothing here reads a file, a clock or a broker, and nothing here is a trading
rule: these are descriptive statistics of the past.

The central quantity is the volatility that was REALISED over the days after
each date. Implied volatility is the market's price for that future
volatility, and a forecast is somebody's estimate of it. Comparing the three on
the same dates says whether the forecast knew something the market price did
not. That is a necessary condition for an edge, not a sufficient one: trading
costs, the bid-ask spread and the path of prices inside the window are not in
these numbers.

Conventions, stated because results depend on them:
- Returns are daily log returns of the closing price.
- Realised volatility over ``window`` trading days is the sample standard
  deviation of those returns (n - 1 in the denominator), times sqrt(252),
  times 100.
- "Forward" for date t uses the returns of the ``window`` trading days AFTER t.
  Dates too close to the end of the series have no forward value and are left
  out; they are never filled in.
"""
from __future__ import annotations

from datetime import date
import math

TRADING_DAYS_PER_YEAR = 252


class VolatilityError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _fail(code):
    raise VolatilityError(code) from None


def _number(value, code, *, positive=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (value <= 0 if positive else value < 0):
        _fail(code)
    return float(value)


def check_series(rows):
    """Rows must be dicts with ``date`` (a date), ``price`` and ``iv``; strictly increasing dates."""
    if not isinstance(rows, (list, tuple)) or not rows:
        _fail("EMPTY_SERIES")
    previous = None
    for row in rows:
        if not isinstance(row, dict) or type(row.get("date")) is not date:
            _fail("INVALID_SERIES_ROW")
        _number(row.get("price"), "INVALID_SERIES_ROW")
        _number(row.get("iv"), "INVALID_SERIES_ROW", positive=False)
        if previous is not None and row["date"] <= previous:
            _fail("SERIES_NOT_IN_DATE_ORDER")
        previous = row["date"]
    return rows


def log_returns(prices):
    return [math.log(later / earlier) for earlier, later in zip(prices, prices[1:])]


def realized_volatility(returns):
    """Annualised volatility in percent from daily log returns. Needs at least two returns."""
    if len(returns) < 2:
        _fail("WINDOW_TOO_SHORT")
    mean = sum(returns) / len(returns)
    variance = sum((value - mean) ** 2 for value in returns) / (len(returns) - 1)
    return math.sqrt(variance * TRADING_DAYS_PER_YEAR) * 100


def _window(window):
    if type(window) is not int or not 2 <= window <= 252:
        _fail("INVALID_WINDOW")
    return window


def trailing_realized(rows, window):
    """For each date, volatility realised over the ``window`` returns ending that day; None where history is short."""
    check_series(rows)
    returns = log_returns([row["price"] for row in rows])
    window = _window(window)
    result = [None] * len(rows)
    for index in range(window, len(rows)):
        result[index] = realized_volatility(returns[index - window:index])
    return result


def forward_realized(rows, window):
    """For each date, volatility realised over the ``window`` returns AFTER that day; None near the end."""
    check_series(rows)
    returns = log_returns([row["price"] for row in rows])
    window = _window(window)
    result = [None] * len(rows)
    for index in range(len(rows) - window):
        result[index] = realized_volatility(returns[index:index + window])
    return result


def calibrate_trailing_window(rows, candidates=(10, 15, 20, 21, 22, 30, 60)):
    """Which trailing window reproduces the vendor's own ``hv`` column best.

    The vendor does not say how its historical volatility is computed. This
    measures it instead of assuming: for each candidate window the mean
    absolute difference to the vendor's value, over the dates where both exist.
    """
    check_series(rows)
    found = []
    for window in candidates:
        ours = trailing_realized(rows, window)
        pairs = [(value, row["hv"]) for value, row in zip(ours, rows)
                 if value is not None and isinstance(row.get("hv"), (int, float)) and not isinstance(row.get("hv"), bool)]
        if len(pairs) >= 20:
            found.append({"window": window, "days": len(pairs),
                          "mean_abs_difference": sum(abs(a - b) for a, b in pairs) / len(pairs)})
    if not found:
        _fail("NOT_ENOUGH_HISTORY")
    return sorted(found, key=lambda item: item["mean_abs_difference"])


def _describe(values):
    ordered = sorted(values)
    count = len(ordered)
    middle = ordered[count // 2] if count % 2 else (ordered[count // 2 - 1] + ordered[count // 2]) / 2
    return {"count": count, "mean": sum(ordered) / count, "median": middle, "min": ordered[0], "max": ordered[-1]}


def premium_summary(rows, window=21):
    """Implied volatility minus the volatility realised over the next ``window`` trading days.

    A positive number means options were priced for more movement than then
    happened. The dates overlap heavily (each forward window shares all but one
    day with the next), so ``count`` overstates how much independent evidence
    there is; ``independent_windows`` is the honest count.
    """
    forward = forward_realized(rows, window)
    pairs = [(row["date"], row["iv"], value) for row, value in zip(rows, forward) if value is not None and row["iv"] > 0]
    if len(pairs) < 2:
        _fail("NOT_ENOUGH_HISTORY")
    premiums = [iv - realised for _, iv, realised in pairs]
    ordered = sorted(pairs, key=lambda item: item[1])
    third = len(ordered) // 3
    buckets = {}
    if third >= 2:
        for name, part in (("low_iv", ordered[:third]), ("middle_iv", ordered[third:len(ordered) - third]), ("high_iv", ordered[len(ordered) - third:])):
            values = [iv - realised for _, iv, realised in part]
            buckets[name] = {"days": len(part), "iv_range": [part[0][1], part[-1][1]], "mean_premium": sum(values) / len(values),
                             "share_iv_above_realized": sum(value > 0 for value in values) / len(values)}
    return {"window": window, "first_date": pairs[0][0], "last_date": pairs[-1][0], "days": len(pairs),
            "independent_windows": len(pairs) // window,
            "implied": _describe([iv for _, iv, _ in pairs]), "realized_forward": _describe([realised for _, _, realised in pairs]),
            "premium": _describe(premiums), "share_iv_above_realized": sum(value > 0 for value in premiums) / len(premiums),
            "by_implied_level": buckets}


def compare_forecast(rows, forecasts, window=21):
    """Is a forecast closer than implied volatility to what was then realised?

    ``forecasts`` maps a date to a forecast of volatility over the next
    ``window`` trading days, in percent, annualised, made with information up
    to that date only. That last condition cannot be checked here and decides
    everything: a forecast that used later data will look brilliant.

    Returned for the dates where a forecast, an implied volatility and a
    forward realised value all exist: the errors of both, and how often the
    side the forecast took against the market price turned out right.
    """
    if not isinstance(forecasts, dict) or not forecasts:
        _fail("EMPTY_FORECASTS")
    for when, value in forecasts.items():
        if type(when) is not date:
            _fail("INVALID_FORECAST")
        _number(value, "INVALID_FORECAST")
    forward = forward_realized(rows, window)
    rows_used = [(row["date"], row["iv"], forecasts[row["date"]], realised) for row, realised in zip(rows, forward)
                 if realised is not None and row["iv"] > 0 and row["date"] in forecasts]
    if len(rows_used) < 2:
        _fail("NOT_ENOUGH_OVERLAP")
    error = lambda pick: [pick(item) - item[3] for item in rows_used]
    mae = lambda errors: sum(abs(value) for value in errors) / len(errors)
    rmse = lambda errors: math.sqrt(sum(value * value for value in errors) / len(errors))
    implied_errors, forecast_errors = error(lambda item: item[1]), error(lambda item: item[2])
    # When the forecast is below the market price it says "options are dear"; it was right if realised came in below implied.
    disagreements = [(forecast < implied, realised < implied) for _, implied, forecast, realised in rows_used if forecast != implied]
    right = sum(said == happened for said, happened in disagreements)
    closer = sum(abs(f) < abs(i) for f, i in zip(forecast_errors, implied_errors))
    return {"window": window, "first_date": rows_used[0][0], "last_date": rows_used[-1][0], "days": len(rows_used),
            "independent_windows": len(rows_used) // window,
            "implied": {"mean_error": sum(implied_errors) / len(implied_errors), "mae": mae(implied_errors), "rmse": rmse(implied_errors)},
            "forecast": {"mean_error": sum(forecast_errors) / len(forecast_errors), "mae": mae(forecast_errors), "rmse": rmse(forecast_errors)},
            "share_forecast_closer_than_implied": closer / len(rows_used),
            "share_direction_right": right / len(disagreements) if disagreements else None,
            "warning": "Overlapping windows; costs and spreads are not included; the forecast must not have used later data."}
