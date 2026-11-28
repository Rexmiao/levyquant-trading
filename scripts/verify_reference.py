"""Verify the frozen extraction baseline without importing reference code."""
from argparse import ArgumentParser
import hashlib
import json
from pathlib import Path
import subprocess


def verify(reference_root):
    manifest = json.loads((Path(__file__).resolve().parents[1] /
                           "docs/REFERENCE_BASELINE.json").read_text(encoding="utf-8"))
    reference = Path(reference_root).resolve(strict=True)
    mismatches = []
    for item in manifest["files"]:
        path = reference / item["source"]
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != item["reference_sha256"]:
            mismatches.append(item["source"])
    # Read-only Git, scoped to the explicit reference; do not alter global trust
    # or the index when desktop and sandbox use different Windows identities.
    git = ["git", "--no-optional-locks", "-c", f"safe.directory={reference}", "-C", str(reference)]
    status = subprocess.check_output([*git, "status", "--porcelain",
                                      "--untracked-files=no"], text=True)
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    return {"status": "UNCHANGED" if not mismatches and status == manifest["git_status_before"]
            and head == manifest["reference_commit"] else "CHANGED",
            "reference_files_checked": len(manifest["files"]), "hash_mismatches": mismatches,
            "tracked_status_unchanged": status == manifest["git_status_before"],
            "head_unchanged": head == manifest["reference_commit"]}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("reference_root", help="Explicit Alpha Trading Lab path, read only")
    report = verify(parser.parse_args().reference_root)
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["status"] == "UNCHANGED" else 1)

