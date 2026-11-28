"""Persisted signals carry the protocol actually used by the executor."""
import json
from pathlib import Path
import runpy

from trading_system.signals import Signal


def test_capture_persists_valid_contracts_and_warmup_has_no_targets(tmp_path):
    helpers = runpy.run_path(str(Path(__file__).with_name("test_execution_runtime.py")))
    with helpers["build"](tmp_path) as runtime:
        runtime.capture_once()
        payload = json.loads(runtime.db.execute("SELECT payload FROM signals").fetchone()[0])
        signal = Signal.from_dict(payload["contracts"][0])
        assert signal.symbol == "NVDA" and signal.target_quantity == 1
        assert signal.data_sha256 == payload["data_sha256"]
        assert signal.model_sha256 is None
        assert runtime.status()["counts"]["intents"] == 0


def test_tampered_proposal_contract_cannot_create_an_order_intent(tmp_path):
    helpers = runpy.run_path(str(Path(__file__).with_name("test_execution_runtime.py")))
    adapter = helpers["Adapter"]()
    with helpers["build"](tmp_path, mode="CONFIRM_BEFORE_SEND", environment="BROKER_PAPER",
            adapter=adapter, quote_provider=helpers["quotes"]) as runtime:
        proposal_id = runtime.capture_once()["proposal_id"]
        payload = json.loads(runtime.db.execute("SELECT payload FROM proposals").fetchone()[0])
        payload["contracts"][0]["target_quantity"] = 0  # decision_id no longer matches
        runtime.db.execute("UPDATE proposals SET payload=? WHERE id=?", (json.dumps(payload), proposal_id))
        assert runtime.confirm(proposal_id)["proposal_status"] == "RISK_BLOCKED"
        assert not adapter.calls and runtime.status()["counts"]["intents"] == 0

