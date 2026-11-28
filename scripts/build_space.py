"""Copy the pure order-logic modules into the demo page folder, unchanged.

The demo at hf_space/ runs these files in the visitor's browser. They must be
byte-for-byte the modules of this repository, so the demo shows the real rules.
Run this after changing orders.py, triggers.py or policy.py:

    python scripts/build_space.py

tests/test_space_demo.py fails when the copies are out of date.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("orders.py", "options.py", "triggers.py", "policy.py")


def build():
    target = ROOT / "hf_space" / "py" / "trading_system"
    target.mkdir(parents=True, exist_ok=True)
    (target / "__init__.py").write_bytes(b"")
    manifest = {}
    for name in MODULES:
        data = (ROOT / "trading_system" / name).read_bytes()
        (target / name).write_bytes(data)
        manifest[name] = hashlib.sha256(data).hexdigest()
    (ROOT / "hf_space" / "py" / "SOURCE.json").write_text(
        json.dumps({"copied_from": "trading_system/", "sha256": manifest}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    for name, digest in build().items():
        print(name, digest[:16])
