"""Check the frozen end-to-end target and compare new tasks one by one."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from typing import Any

from scripts.decode_holdout import MODES, ROOT
from scripts.first_request_gate import ENGINE, TARGET, assess, compare_extra, load, verify
from scripts.inference_probe import looping, workload


def model_probe(folder: Path) -> dict[str, Any]:
    """All requests generate exactly 80 tokens. This never decides the workspace gate."""
    prompts = [hashlib.sha256(p.encode()).hexdigest() for p in workload(large=True)]
    times = {}
    for stem in ("large-control", "large-gpu"):
        group = load(folder, stem)
        for run in group:
            if not math.isfinite(run["seconds"]) or run["seconds"] <= 0:
                raise ValueError("invalid elapsed time")
            for digest, row in zip(prompts, run["rows"], strict=True):
                event, usage = row["timings"], row["usage"]
                if not (
                    row["prompt_sha256"] == digest
                    and len(bytes.fromhex(row["answer_sha256"])) == 32
                    and 0 < row["seconds"] <= run["seconds"] + 0.001
                    and 0 < event["predicted_ms"] <= 1000 * row["seconds"] + 1
                    and event["cache_n"] == usage["prompt_tokens_details"]["cached_tokens"] == 0
                    and event["predicted_n"] == usage["completion_tokens"] == 80
                ):
                    raise ValueError("inconsistent fixed-length probe")
        times[stem] = median(x["seconds"] for x in group)
    return dict(
        seconds=times,
        tokens_s=round(5120 / times["large-gpu"], 2),
        same_slots=round(times["large-control"] / times["large-gpu"], 4),
    )


def compare(controls: list[dict[str, Any]], candidates: list[dict[str, Any]]) -> dict[str, Any]:
    timings = []
    regressed: list[str] = []
    gained: list[str] = []
    counts = {kind: [0, 0] for kind in ("writing", "repair", "stats")}
    for mode, old, new in zip(MODES, controls, candidates, strict=True):
        verify(old, old, mode)
        verify(new, old, mode)
        timings.append(old["seconds"] / new["seconds"])
        for i, (a, b) in enumerate(zip(old["rows"], new["rows"], strict=True)):
            if a["kind"] == "repair" and "failed" not in a["report"]["original"].values():
                raise ValueError("no initial failure")
            if a["kind"] == "writing" and any(looping(r["answer"]) for r in (a, b)):
                raise ValueError("looping answer")
            totals = counts[a["kind"]]
            totals[0] += a["ok"]
            totals[1] += b["ok"]
            if a["ok"] != b["ok"]:
                (regressed if a["ok"] else gained).append(f"{mode}/{i + 1}")
    return dict(
        scores=counts,
        regressed=regressed,
        gained=gained,
        speedups=[round(x, 4) for x in timings],
        quality_passed=not regressed,
        speed_passed=min(timings) >= TARGET,
    )


def evaluate(folder: Path) -> dict[str, Any]:
    fixed = load(folder, "run")
    report = assess(fixed)
    previous = median(r["seconds"] for r in load(ENGINE, "run"))
    if previous != 3.231:
        raise ValueError("last release changed")
    extra = json.loads((folder / "validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    paired = compare(load(folder, "control"), load(folder, "candidate"))
    loops = any(
        looping(row["answer"])
        for run in [*fixed, extra]
        for row in run["rows"]
        if row["kind"] == "writing"
    )
    quality = (
        report["quality_passed"]
        and not check["regressions"]
        and not loops
        and paired["quality_passed"]
    )
    return dict(
        passed=quality and report["passed"] and paired["speed_passed"],
        quality_passed=quality,
        vs_last_release=round(previous / report["median_seconds"], 4),
        model_only=model_probe(folder),
        fixed=report,
        extra=check,
        sealed=paired,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        result = evaluate(args.folder)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as error:
        parser.error(f"invalid evidence: {error}")
    print(json.dumps(result, indent=2))
    if not result["passed"]:
        raise SystemExit(1)
