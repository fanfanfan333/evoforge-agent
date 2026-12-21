"""Fail closed unless the fixed uncached workspace batch reaches 10x with no quality loss."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median
from typing import Any

from scripts.concurrent_study import ROOT, accepted, cases

ARCHIVE = ROOT / "first-request"
ENGINE = ROOT / "engine"
BASE = ROOT / "transfer-gpu"
ROUNDS = 3
TARGET = 10


def load(folder: Path, stem: str) -> list[dict[str, Any]]:
    return [json.loads((folder / f"{stem}{i}.json").read_bytes()) for i in range(1, ROUNDS + 1)]


def verify(run: dict[str, Any], reference: dict[str, Any], mode: str = "extended") -> None:
    jobs = cases(mode)
    rows = run["rows"]
    if not (
        run["first"] is True
        and run["mode"] == mode
        and run["clients"] == 8
        and len(rows) == len(jobs) == run["total"] == 18
        and math.isfinite(run["seconds"])
        and run["seconds"] > 0
    ):
        raise ValueError("invalid first-request workload or duration")
    if run["p95_ms"] != max(row["ms"] for row in rows):
        raise ValueError("inconsistent P95 for 18 requests")
    history: dict[str, list[int]] = {"writing": [], "repair": []}
    for case, row, original in zip(jobs, rows, reference["rows"], strict=True):
        if tuple(row[k] for k in ("kind", "prompt", "expected", "action")) != case:
            raise ValueError("changed or repeated input")
        if row["reused"] is not False or not 0 < row["ms"] <= run["seconds"] * 1000 + 1:
            raise ValueError("reused result or inconsistent timing")
        report = row["report"]
        passed = row["status"] == "completed" and accepted(case, row["answer"], report)
        if row["ok"] is not passed:
            raise ValueError("score does not match recorded result")
        trace = report or row["review"] or {}
        if case[0] in history:
            history[case[0]].append(trace["prior_tasks"])
        measurements = trace.get("inference", [])
        if row["calls"] != len(measurements) or (case[0] != "stats" and not measurements):
            raise ValueError("missing inference")
        for event in measurements:
            draft, kept = event.get("draft_n", 0), event.get("draft_n_accepted", 0)
            if ("draft_n" in event) != ("draft_n_accepted" in event) or not (
                type(kept) is int
                and type(draft) is int
                and 0 <= kept <= draft
                and kept <= event["predicted_n"]
            ):
                raise ValueError("invalid speculative decoding counts")
            if event["cache_n"] != 0 or not (
                event["prompt_n"] > 0
                and event["predicted_n"] > 0
                and 0 < event["prompt_ms"] <= row["ms"] + 1
                and 0 < event["predicted_ms"] <= row["ms"] + 1
            ):
                raise ValueError("cached or incomplete model evaluation")
        if case[0] == "repair":
            for key in ("source", "original", "image", "model"):
                if report[key] != original["report"][key]:
                    raise ValueError(f"changed repair {key}")
            result = report["attempts"][-1].get("result")
            if passed != (result == {"test": "passed", "example_test": "passed"}):
                raise ValueError("unverified code change")
    # Concurrent arrivals may be scheduled out of order.
    for counts in history.values():
        if any(not 0 <= n <= i for i, n in enumerate(sorted(counts))):
            raise ValueError("history predates this batch")
    if run["ok"] != sum(row["ok"] for row in rows):
        raise ValueError("inconsistent success count")


def compare_extra(control: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    from forgeflow.runtime.grounded import missing_evidence

    for run in (control, candidate):
        verify(run, control, "extra")
    if control["ok"] != 17:
        raise ValueError("changed extra control")
    regressions = [
        old["prompt"].splitlines()[0]
        for old, new in zip(control["rows"], candidate["rows"], strict=True)
        if old["ok"]
        and (
            not new["ok"]
            or (
                new["kind"] == "writing"
                and missing_evidence(new["prompt"].partition("\n")[2], new["answer"])
            )
        )
    ]
    return dict(control=control["ok"], candidate=candidate["ok"], regressions=regressions)


def assess(candidate: list[dict[str, Any]]) -> dict[str, Any]:
    baseline = load(BASE, "fast")
    previous = load(ARCHIVE, "run")
    for group in (baseline, previous, candidate):
        if len({json.dumps(run["rows"], sort_keys=True) for run in group}) != ROUNDS:
            raise ValueError("expected three distinct measurements")
        for run, reference in zip(group, baseline, strict=True):
            verify(run, reference)
    seconds = median(run["seconds"] for run in baseline)
    if seconds != 4.375 or sum(run["ok"] for run in baseline) != 50:
        raise ValueError("the published baseline changed")
    limit = seconds / TARGET
    elapsed = median(run["seconds"] for run in candidate)
    required = sum(run["ok"] for run in baseline)
    successes = sum(run["ok"] for run in candidate)

    def quality(group: list[dict[str, Any]]) -> dict[str, int]:
        return {
            kind: sum(row["ok"] for run in group for row in run["rows"] if row["kind"] == kind)
            for kind in ("writing", "repair", "stats")
        }

    scores, minimum = quality(candidate), quality(previous)
    prior = median(run["seconds"] for run in previous)
    if prior != 3.791 or sum(minimum.values()) != 54:
        raise ValueError("the previous release changed")
    stable = all(run["seconds"] <= limit for run in candidate)
    quality_ok = all(scores[k] >= minimum[k] for k in minimum)
    return dict(
        passed=stable and quality_ok,
        all_rounds_within_target=stable,
        quality_passed=quality_ok,
        scores=scores,
        previous_scores=minimum,
        previous_seconds=prior,
        vs_previous=round(prior / elapsed, 4),
        target=TARGET,
        baseline_seconds=seconds,
        limit_seconds=limit,
        median_seconds=elapsed,
        speedup=round(seconds / elapsed, 4),
        rounds_seconds=[r["seconds"] for r in candidate],
        accepted=successes,
        baseline_accepted=required,
        calls=sum(row["calls"] for run in candidate for row in run["rows"]),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--folder",
        type=Path,
        default=ENGINE,
        help="Directory containing run1.json through run3.json and validation.json",
    )
    args = parser.parse_args()
    try:
        report = assess(load(args.folder, "run"))
        extra = compare_extra(
            json.loads((ENGINE / "control.json").read_bytes()),
            json.loads((args.folder / "validation.json").read_bytes()),
        )
        report["extra"] = extra
        if extra["regressions"]:
            report["passed"] = report["quality_passed"] = False
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as error:
        parser.error(f"invalid evidence: {error}")
    print(json.dumps(report, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
