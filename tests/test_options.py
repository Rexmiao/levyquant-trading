"""Offline-only: option contracts and the broker's contract codes. Pure logic."""
from datetime import date
from decimal import Decimal

import pytest

from trading_system.options import OptionContract
from trading_system.orders import OrderError

# The first row the real service returned for `moomoo option chain US.SPY` on 2026-11-28.
REAL_ROW = {"code": "US.SPY261130C475000", "expiration_cycle": "WEEK", "index_option_type": "N/A", "lot_size": 100,
            "name": "SPY 261130 475.00C", "option_standard_type": "STANDARD", "option_type": "CALL", "sc_name": "SPY 261130 475.00C",
            "stock_id": 505902623, "stock_owner": "US.SPY", "stock_type": "DRVT", "strike_price": 475, "strike_time": "2026-11-30",
            "tc_name": "SPY 261130 475.00C"}
SPY_CALL = OptionContract("SPY", date(2026, 11, 30), "CALL", Decimal("475"))


def refused(code, function, *args, **kwargs):
    with pytest.raises(OrderError) as caught:
        function(*args, **kwargs)
    assert caught.value.code == code


def test_the_real_chain_row_gives_the_contract_and_the_same_code_back():
    contract = OptionContract.from_chain_row(REAL_ROW)
    assert contract == SPY_CALL and contract.code == "US.SPY261130C475000" and contract.multiplier == 100
    assert contract.describe() == "SPY 2026-11-30 475 CALL (100 shares per contract)"


@pytest.mark.parametrize("code,expected", [
    ("US.SPY261130C475000", ("SPY", date(2026, 11, 30), "CALL", "475")),
    ("US.NVDA270115P137500", ("NVDA", date(2027, 1, 15), "PUT", "137.5")),
    ("US.F261218C500", ("F", date(2026, 12, 18), "CALL", "0.5")),               # strikes below one dollar: no zero padding
    ("US.GOOGL261218P2500000", ("GOOGL", date(2026, 12, 18), "PUT", "2500"))])
def test_codes_parse_and_format_back_exactly(code, expected):
    contract = OptionContract.parse(code)
    assert (contract.underlying, contract.expiry, contract.right, str(contract.strike.normalize()
            if contract.strike != contract.strike.to_integral() else contract.strike.to_integral())) == expected
    assert contract.code == code and OptionContract.parse(contract.code) == contract


@pytest.mark.parametrize("code", ["SPY261130C475000", "US.SPY261130X475000", "US.SPY261330C475000", "US.SPY260230C475000",
                                  "US.SPY261130C0475000", "US.SPY261130C", "US.spy261130C475000", "US.SPY261130C475000 ",
                                  "US.SPY2261130C475000", "US.TOOLONGX261130C475000", "US.SPY", None, 475000, "HK.00700261130C475000"])
def test_anything_that_is_not_exactly_a_us_option_code_is_refused(code):
    refused("INVALID_OPTION_CODE", OptionContract.parse, code)


@pytest.mark.parametrize("change,code", [({"underlying": "spy"}, "INVALID_UNDERLYING"), ({"underlying": "US.SPY"}, "INVALID_UNDERLYING"),
    ({"expiry": "2026-11-30"}, "INVALID_EXPIRY"), ({"right": "C"}, "INVALID_OPTION_RIGHT"), ({"strike": 0}, "INVALID_STRIKE"),
    ({"strike": Decimal("475.0005")}, "INVALID_STRIKE"), ({"strike": 475.5}, "INVALID_STRIKE"), ({"strike": "abc"}, "INVALID_STRIKE"),
    ({"strike": True}, "INVALID_STRIKE"), ({"strike": Decimal("NaN")}, "INVALID_STRIKE"),
    ({"multiplier": 10}, "NON_STANDARD_CONTRACT"), ({"multiplier": 100.0}, "NON_STANDARD_CONTRACT")])
def test_a_contract_that_is_not_fully_and_exactly_specified_cannot_be_built(change, code):
    fields = {"underlying": "SPY", "expiry": date(2026, 11, 30), "right": "CALL", "strike": Decimal("475"), **change}
    refused(code, OptionContract, **fields)


def test_strikes_given_as_text_or_whole_numbers_are_exact():
    assert OptionContract("SPY", date(2026, 11, 30), "PUT", "137.5").code == "US.SPY261130P137500"
    assert OptionContract("SPY", date(2026, 11, 30), "PUT", 137).strike == Decimal("137")


@pytest.mark.parametrize("change,code", [({"strike_price": 480}, "CHAIN_ROW_DISAGREES_WITH_ITS_CODE"),
    ({"option_type": "PUT"}, "CHAIN_ROW_DISAGREES_WITH_ITS_CODE"), ({"strike_time": "2026-12-01"}, "CHAIN_ROW_DISAGREES_WITH_ITS_CODE"),
    ({"stock_owner": "US.QQQ"}, "CHAIN_ROW_DISAGREES_WITH_ITS_CODE"), ({"lot_size": 10}, "NON_STANDARD_CONTRACT"),
    ({"option_standard_type": "NON_STANDARD"}, "NON_STANDARD_CONTRACT"), ({"strike_time": "soon"}, "INVALID_CHAIN_ROW"),
    ({"code": "US.SPY"}, "INVALID_OPTION_CODE")])
def test_a_chain_row_that_disagrees_with_its_own_code_or_is_not_standard_is_refused(change, code):
    refused(code, OptionContract.from_chain_row, {**REAL_ROW, **change})


def test_a_chain_row_with_a_missing_field_or_of_the_wrong_kind_is_refused():
    for missing in ("stock_owner", "strike_time", "option_type", "strike_price", "lot_size"):
        refused("INVALID_CHAIN_ROW", OptionContract.from_chain_row, {k: v for k, v in REAL_ROW.items() if k != missing})
    refused("INVALID_CHAIN_ROW", OptionContract.from_chain_row, ["US.SPY261130C475000"])


def test_a_fractional_strike_from_the_chain_is_read_exactly():
    row = {**REAL_ROW, "code": "US.SPY261130C475500", "strike_price": 475.5, "name": "SPY 261130 475.50C"}
    assert OptionContract.from_chain_row(row).strike == Decimal("475.5")


def test_one_contract_is_one_hundred_shares_in_every_amount():
    assert SPY_CALL.premium_value(Decimal("2.50"), 1) == Decimal("250.00")
    assert SPY_CALL.premium_value(Decimal("2.50"), 3) == Decimal("750.00")
    assert SPY_CALL.premium_value(Decimal("0"), 2) == 0
    for premium, contracts, code in ((Decimal("-1"), 1, "INVALID_PREMIUM"), (2.5, 1, "INVALID_PREMIUM"),
                                     (Decimal("2.5"), 0, "INVALID_CONTRACT_COUNT"), (Decimal("2.5"), 1.0, "INVALID_CONTRACT_COUNT")):
        refused(code, SPY_CALL.premium_value, premium, contracts)


def test_intrinsic_value_is_never_negative_and_depends_on_the_right():
    put = OptionContract("SPY", date(2026, 11, 30), "PUT", Decimal("475"))
    assert SPY_CALL.intrinsic_value(Decimal("480")) == Decimal("5") and SPY_CALL.intrinsic_value(Decimal("470")) == 0
    assert put.intrinsic_value(Decimal("470")) == Decimal("5") and put.intrinsic_value(Decimal("480")) == 0
    refused("INVALID_REFERENCE_PRICE", SPY_CALL.intrinsic_value, Decimal("0"))


def test_days_to_expiry_counts_the_expiry_day_as_still_alive():
    assert SPY_CALL.days_to_expiry(date(2026, 11, 28)) == 2 and not SPY_CALL.is_expired(date(2026, 11, 30))
    assert SPY_CALL.days_to_expiry(date(2026, 11, 30)) == 0 and SPY_CALL.is_expired(date(2026, 12, 1))
    refused("INVALID_DATE", SPY_CALL.days_to_expiry, "2026-11-28")


# ---- found by independent review -----------------------------------------------------------------------

@pytest.mark.parametrize("change", [{"index_option_type": "NORMAL"}, {"stock_type": "STOCK"},
    {"code": "US.SPX261218C5000000", "stock_owner": "US.SPX", "strike_price": 5000, "strike_time": "2026-12-18"},
    {"code": "US.XND261218C200000", "stock_owner": "US.XND", "strike_price": 200, "strike_time": "2026-12-18"}])
def test_index_option_rows_are_refused_by_what_the_service_says_and_by_name(change):
    refused("INDEX_OPTIONS_NOT_SUPPORTED", OptionContract.from_chain_row, {**REAL_ROW, **change})


def test_nothing_is_assumed_about_a_missing_field_and_the_row_format_is_exact():
    for missing in ("option_standard_type", "index_option_type", "stock_type"):
        refused("INVALID_CHAIN_ROW", OptionContract.from_chain_row, {k: v for k, v in REAL_ROW.items() if k != missing})
    for change in ({"stock_owner": "SPY"}, {"stock_owner": "HK.SPY"}, {"strike_time": "20261130"}, {"strike_time": date(2026, 11, 30)},
                   {"lot_size": "100"}):
        with pytest.raises(OrderError):
            OptionContract.from_chain_row({**REAL_ROW, **change})


@pytest.mark.parametrize("text", ["4_75", " 475 ", "475 ", "1e2", "\uff14\uff17\uff15", "+475", "475.", ".5", "475.0005", ""])
def test_a_strike_must_be_plain_digits(text):
    refused("INVALID_STRIKE", OptionContract, "SPY", date(2026, 11, 30), "CALL", text)


def test_the_code_does_not_depend_on_the_decimal_context_in_force():
    import decimal
    contract = OptionContract("SPY", date(2026, 11, 30), "CALL", "1234.567")
    with decimal.localcontext() as context:
        context.prec = 6
        assert contract.code == "US.SPY261130C1234567"
        assert OptionContract.parse("US.SPY261130C1234567") == contract
        assert OptionContract("SPY", date(2026, 11, 30), "CALL", Decimal("0.5")).code == "US.SPY261130C500"
