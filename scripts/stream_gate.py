"""Check three cold runs, historical outputs and two controls on the same new tasks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.decode_holdout import BLOCK, GUIDED, LATENCY, STREAM
from scripts.first_request_gate import ENGINE, assess, compare_extra, load, verify
from scripts.latency_gate import Run, paired, profile, read, trace
from scripts.stream_inputs import ROOT

PREVIOUS = ROOT.parent / "latency"


def measured(runs: list[Run]) -> Run:
    for run in runs:
        trace(run, direct=True)
    result = profile(runs)
    if result["nonzero_cache"] or result["incomplete_phases"]:
        raise ValueError("missing phases or cached measurement")
    return result


def historical(folder: Path) -> Run:
    names = [
        "validation",
        "old1",
        "old2",
        "old3",
        "old-guided1",
        "tuned1",
        "tuned2",
        "tuned3",
        "tuned4",
        "confirm-candidate1",
        "confirm-candidate2",
    ]
    scores: dict[str, list[int]] = {}
    losses: list[str] = []
    extra = compare_extra(read(ENGINE, "control"), read(folder, "validation"))
    for name, mode in zip(names, ("extra", *BLOCK, *GUIDED, *LATENCY), strict=True):
        old, new = read(PREVIOUS, name), read(folder, name)
        verify(old, old, mode)
        verify(new, old, mode)
        measured([old, new])
        scores[mode] = [old["ok"], new["ok"]]
        losses.extend(
            f"{mode}/{i}"
            for i, (a, b) in enumerate(zip(old["rows"], new["rows"], strict=True), 1)
            if a["ok"] and not b["ok"]
        )
    return dict(
        scores=scores, losses=losses, extra=extra, passed=not losses and not extra["regressions"]
    )


def accepted_panel(current: Run, prior: Run, common: Run, previous: Run, history: Run) -> Run:
    quality = history["passed"] and all(
        group["quality_passed"] for group in (current, prior, common, previous)
    )
    speed = current["passed"] and common["speed_passed"]
    return dict(passed=quality and speed, quality_passed=quality, speed_passed=speed)


def evaluate(folder: Path = ROOT) -> Run:
    fixed, previous_fixed = load(folder, "run"), load(folder, "prior")
    current, prior = assess(fixed), assess(previous_fixed)
    history = historical(folder)
    common = paired(folder, STREAM, ("common", "candidate"))
    previous = paired(folder, STREAM, ("previous", "candidate"))
    for i in range(1, len(STREAM) + 1):
        trace(read(folder, f"previous{i}"), direct=True)
    return dict(
        **accepted_panel(current, prior, common, previous, history),
        fixed=current,
        prior=prior,
        fixed_measurements=measured(fixed),
        prior_measurements=measured(previous_fixed),
        vs_prior=round(prior["median_seconds"] / current["median_seconds"], 4),
        historical=history,
        common=common,
        previous=previous,
    )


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
