"""Audit new first requests and retain successes from both previous repair variants."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.decode_holdout import DISPATCH, GENERATION
from scripts.dispatch_gate import ROOT as PREVIOUS
from scripts.dispatch_gate import history
from scripts.dispatch_inputs import NEXT_MANIFEST
from scripts.first_request_gate import verify
from scripts.latency_gate import Run, read
from scripts.stream_gate import measured, panel

ROOT = NEXT_MANIFEST.parent


def compare_known(mode: str, current: Run, references: tuple[Run, ...]) -> list[str]:
    """A previously passing task counts once, even when both controls passed."""
    if not references:
        raise ValueError("missing reference")
    for run in (*references, current):
        verify(run, references[0], mode)
    measured([*references, current])
    return [
        f"{mode}/{i + 1}"
        for i, row in enumerate(current["rows"])
        if not row["ok"] and any(p["rows"][i]["ok"] for p in references)
    ]


def evaluate(folder: Path = ROOT) -> Run:
    retained = history(folder)
    for i, mode in enumerate(DISPATCH, 1):
        prior = tuple(read(PREVIOUS, f"{p}{i}") for p in ("candidate", "routed"))
        current = read(folder, f"retained{i}")
        retained["losses"].extend(compare_known(mode, current, prior))
        required = sum(
            any(rows["ok"] for rows in pair)
            for pair in zip(prior[0]["rows"], prior[1]["rows"], strict=True)
        )
        retained["scores"][mode] = [required, current["ok"]]
    retained["passed"] = retained["passed"] and not retained["losses"]
    return panel(folder, GENERATION, retained)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        result = evaluate(args.folder)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
        parser.error(f"invalid evidence: {exc}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)
