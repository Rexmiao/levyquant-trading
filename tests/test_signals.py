"""Independent, offline checks of the signal wire boundary."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from trading_system.signals import Signal, SignalError, build_signal_contracts


END = datetime(2024, 3, 11, 14, 5, tzinfo=timezone.utc)


def signal(**changes):
    values = dict(strategy_id="rth_momentum6", strategy_version="rth_momentum6_v1:abcdef",
        symbol="NVDA", bar_end=END, available_at=END, decision_at=END+timedelta(seconds=10),
        expires_at=END+timedelta(seconds=60), data_sha256="a"*64, score=.02, target_quantity=1)
    return Signal(**(values | changes))


def test_wire_roundtrip_is_immutable_and_has_explicit_units_and_model_state():
    item = signal()
    payload = json.loads(json.dumps(item.to_dict(), allow_nan=False))
    assert Signal.from_dict(payload) == item
    assert payload["model_state"] == "NOT_CONFIGURED" and payload["model_sha256"] is None
    assert payload["target_unit"] == "shares" and payload["currency"] == "USD"
    assert payload["score_unit"] == "within_session_historical_return_not_forecast"
    with pytest.raises(FrozenInstanceError):
        item.score = .5
    payload["score"] = .3
    with pytest.raises(SignalError, match="identity"):
        Signal.from_dict(payload)


def test_retry_observation_time_keeps_id_but_data_version_and_target_change_it():
    original = signal()
    assert signal(decision_at=END+timedelta(seconds=20)).decision_id == original.decision_id
    for changes in ({"data_sha256":"b"*64}, {"strategy_version":"rth_momentum6_v2"},
                    {"target_quantity":0}, {"score":.03}, {"symbol":"SPY"}):
        assert signal(**changes).decision_id != original.decision_id


@pytest.mark.parametrize("changes", [
    {"score":float("nan")}, {"score":float("inf")}, {"score":True},
    {"target_quantity":True}, {"target_quantity":1.0}, {"target_quantity":-1}, {"target_quantity":2},
    {"symbol":"US.NVDA"}, {"symbol":"nvda"}, {"symbol":"../NVDA"},
    {"data_sha256":"not-a-hash"}, {"model_sha256":"A"*64},
    {"strategy_id":"https://broker.example/token"}, {"strategy_version":"x"*161},
    {"bar_end":END.replace(tzinfo=None)}, {"bar_end":END+timedelta(seconds=1)},
    {"available_at":END-timedelta(seconds=1)},
    {"decision_at":END-timedelta(seconds=1)},
    {"available_at":END+timedelta(seconds=61)},
    {"expires_at":END}, {"expires_at":END+timedelta(seconds=121)},
    {"decision_at":END.astimezone(timezone(timedelta(hours=-4)))},
])
def test_invalid_or_future_information_is_rejected(changes):
    with pytest.raises(SignalError):
        signal(**changes)


def test_delayed_observation_is_recordable_but_expiry_or_future_decision_cannot_execute():
    item = signal()
    assert item.validate_for_execution(END+timedelta(seconds=10)) is item
    assert item.validate_for_execution(END+timedelta(seconds=59)) is item
    for at in (END+timedelta(seconds=9), END+timedelta(seconds=60), END+timedelta(days=1)):
        with pytest.raises(SignalError, match="future-dated or expired"):
            item.validate_for_execution(at)
    # The window is 120 seconds: a signal built with the full window can be
    # confirmed at 119 seconds and not at 120.
    full = signal(expires_at=END+timedelta(seconds=120))
    assert full.validate_for_execution(END+timedelta(seconds=119)) is full
    with pytest.raises(SignalError, match="future-dated or expired"):
        full.validate_for_execution(END+timedelta(seconds=120))
    late = signal(decision_at=END+timedelta(seconds=90))
    with pytest.raises(SignalError):
        late.validate_for_execution(END+timedelta(seconds=90))


@pytest.mark.parametrize("field,value", [("schema_version",True), ("schema_version",2),
    ("timeframe","1m"), ("target_unit","USD"), ("currency","HKD"),
    ("score_unit","forecast"), ("model_state","TRAINED")])
def test_wire_wrong_version_units_or_model_state_fail(field, value):
    payload = signal().to_dict()
    payload[field] = value
    with pytest.raises(SignalError):
        Signal.from_dict(payload)


def test_unknown_fields_cannot_smuggle_credentials_or_broker_identity():
    for key in ("account_id", "token", "private_key", "broker_order_id"):
        with pytest.raises(SignalError, match="fields"):
            Signal.from_dict(signal().to_dict() | {key:"not-permitted"})


def test_portfolio_helper_emits_explicit_sorted_targets_and_preserves_data_lineage():
    kwargs = dict(scores={"NVDA":.02,"AMD":-.01}, target_weights={"NVDA":.2,"AMD":0},
        data_sha256="a"*64, strategy_version="rth_momentum6_v1", bar_end=END,
        decision_at=END+timedelta(seconds=10))
    messages = build_signal_contracts(**kwargs)
    assert [(value["symbol"],value["target_quantity"]) for value in messages] == [("AMD",0),("NVDA",1)]
    assert all(Signal.from_dict(value).validate_for_execution(END+timedelta(seconds=10)) for value in messages)
    assert all(value["data_sha256"] == "a"*64 for value in messages)
    assert build_signal_contracts(**(kwargs | {"scores":{"NVDA":None},"target_weights":None})) == []
    for changes in ({"target_weights":{"NVDA":.2}}, {"target_weights":{"NVDA":-1,"AMD":0}},
                    {"target_weights":{"NVDA":1.2,"AMD":0}}, {"target_weights":None},
                    {"scores":{"NVDA":None,"AMD":None}}):
        with pytest.raises(SignalError):
            build_signal_contracts(**(kwargs | changes))


def test_schema_tracks_the_wire_fields():
    schema = json.loads((Path(__file__).parents[1]/"specs"/"signal.schema.json").read_text(encoding="utf-8"))
    assert set(schema["required"]) == set(schema["properties"]) == set(signal().to_dict())
    assert schema["additionalProperties"] is False
