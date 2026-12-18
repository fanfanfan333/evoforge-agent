"""Recompute paired metrics from the frozen case list and raw verification results."""

import argparse
import json
from pathlib import Path

from forgeflow.evaluation.experiments import summarize
from forgeflow.evaluation.repair import digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    root = args.directory
    manifest = json.loads((root / "experiment.json").read_bytes())
    ids = manifest["ids"]
    receipts = []
    for line in (root / "results.jsonl").read_text(encoding="utf8").splitlines():
        row = json.loads(line)
        group = row["variant"]
        if group not in list(manifest["variants"]) or group not in list("ABCDEF"):
            raise ValueError("unknown variant")
        folder = root / f"{ids.index(row['instance_id']):04d}-{group}"
        if (
            digest((folder / "patch.diff").read_bytes()) != row["patch_hash"]
            or {**json.loads((folder / "receipt.json").read_bytes()), "variant": group} != row
        ):
            raise ValueError("receipt or patch changed")
        receipts.append(row)
    print(
        json.dumps(
            {v: summarize(ids, receipts, "C", v) for v in manifest["variants"] if v != "C"},
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
