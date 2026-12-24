"""Rescore the uncached workspace pipeline, including incomplete batches."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median
from typing import Any

from scripts.decode_gate import compare
from scripts.decode_holdout import FOLLOWUP, PIPELINE
from scripts.first_request_gate import ENGINE, assess, compare_extra, load
from scripts.inference_probe import looping
from scripts.pipeline_inputs import ROOT


def profile(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Client intervals partition wall time. Server and model intervals overlap them."""
    rows = [row for run in runs for row in run["rows"]]
    events = []
    checks = []
    missing = 0
    for row in rows:
        phases = row["phases_ms"]
        elapsed = sum(phases[k] for k in ("submit", "events", "read"))
        if not row["ms"] - 1 <= elapsed <= row["ms"] + 0.02:
            raise ValueError("inconsistent client duration")
        if any(v is None for v in phases.values()):
            if row["ok"] or not row.get("error"):
                raise ValueError("missing phase measurement")
            missing += 1
        if any(not 0 <= v <= row["ms"] + 1 for v in phases.values() if v is not None):
            raise ValueError("invalid phase measurement")
        trace = row["report"] or row["review"] or {}
        events.extend(trace.get("inference", []))
        if row["kind"] == "repair":
            waits = trace["checks_ms"]
            if not waits or not all(math.isfinite(x) and x >= 0 for x in waits):
                raise ValueError("invalid test wait")
            if sum(waits) > phases["execute"] + 1:
                raise ValueError("inconsistent test wait")
            checks.append(sum(waits))
    return dict(
        wall_seconds=[r["seconds"] for r in runs],
        incomplete_phases=missing,
        median_ms={
            key: round(
                median(r["phases_ms"][key] for r in rows if r["phases_ms"][key] is not None), 2
            )
            for key in ("submit", "events", "read", "queue", "execute")
        },
        repair_wait_median_ms=round(median(checks), 2),
        measured_calls=len(events),
        nonzero_cache=sum(e["cache_n"] != 0 for e in events),
        generation_median_ms=round(median(e["predicted_ms"] for e in events), 2),
        generation_over_limit=sum(e["predicted_ms"] > 437.5 for e in events),
    )


def evaluate(folder: Path = ROOT) -> dict[str, Any]:
    fixed = load(folder, "run")
    report = assess(fixed)
    extra = json.loads((folder / "validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    paired = compare(folder, modes=PIPELINE)
    followup = compare(folder, modes=FOLLOWUP)
    profiles = {
        arm: profile(load(folder, arm))
        for arm in ("control", "candidate", "follow-control", "follow-candidate", "run")
    }
    profiles["validation"] = profile([extra])
    quality = (
        report["quality_passed"]
        and not check["regressions"]
        and paired["quality_passed"]
        and followup["quality_passed"]
        and all(not p["incomplete_phases"] and not p["nonzero_cache"] for p in profiles.values())
        and not any(
            looping(row["answer"])
            for run in [*fixed, extra]
            for row in run["rows"]
            if row["kind"] == "writing"
        )
    )
    return dict(
        passed=quality and report["passed"] and paired["speed_passed"] and followup["speed_passed"],
        quality_passed=quality,
        fixed=report,
        extra=check,
        paired=paired,
        followup=followup,
        phases=profiles,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        result = evaluate(args.folder)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as error:
        parser.error(f"invalid evidence: {error}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
