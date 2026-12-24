"""Check the frozen end-to-end target and compare new tasks one by one."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from typing import Any

from scripts.concurrent_study import accepted
from scripts.decode_holdout import FOLLOWUP, MODES, MORE, ROOT, cases
from scripts.first_request_gate import ENGINE, TARGET, assess, compare_extra, load, verify
from scripts.inference_probe import looping, workload


def model_probe(folder: Path) -> dict[str, Any]:
    """All requests generate exactly 80 tokens. This never decides the workspace gate."""
    prompts = [hashlib.sha256(p.encode()).hexdigest() for p in workload(large=True)]
    times = {}
    for stem in ("large-control", "large-gpu", "large-serial"):
        group = (
            [json.loads((folder / "large-serial.json").read_bytes())]
            if stem == "large-serial"
            else load(folder, stem)
        )
        if len({json.dumps(r["rows"], sort_keys=True) for r in group}) != len(group):
            raise ValueError("repeated probe")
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
        vs_one_slot=round(times["large-serial"] / times["large-gpu"], 4),
    )


def compare(
    folder: Path,
    supplement: bool = False,
    *,
    modes: tuple[str, ...] | None = None,
    arms: tuple[str, str] = ("control", "candidate"),
) -> dict[str, Any]:
    timings: list[float | None] = []
    incomplete: list[str] = []
    regressed: list[str] = []
    gained: list[str] = []
    counts = {kind: [0, 0] for kind in ("writing", "repair", "stats")}
    prefix = "more-" if supplement else "follow-" if modes == FOLLOWUP else ""
    for index, mode in enumerate(modes or (MORE if supplement else MODES), 1):
        paths = [folder / f"{prefix}{arm}{index}.json" for arm in arms]
        if mode == "sealed1" and not any(path.exists() for path in paths):
            # The original client aborted before writing the two JSON files.
            # Keep partial counts separate. Never impute latency or task identities.
            for j, path in enumerate(paths):
                lines = (
                    path.with_name(path.stem + "-partial.txt")
                    .read_text(encoding="utf8")
                    .splitlines()
                )
                if "RuntimeError: missing or cached inference" not in lines:
                    raise ValueError("missing partial record")
                for kind in counts:
                    counts[kind][j] += sum(
                        s.startswith(kind + " ") and " True " in s for s in lines
                    )
            incomplete.append(mode)
            timings.append(None)
            continue
        old, new = (json.loads(p.read_bytes()) for p in paths)
        for run in (old, new):
            if run["mode"] != mode or run["clients"] != 8 or run["first"] is not True:
                raise ValueError("changed batch")
            for task, row in zip(cases(mode), run["rows"], strict=True):
                if tuple(row[k] for k in ("kind", "prompt", "expected", "action")) != task:
                    raise ValueError("changed task")
                passed = row["status"] == "completed" and accepted(
                    task, row["answer"], row["report"]
                )
                if row["ok"] is not passed or row["reused"] is not False:
                    raise ValueError("invalid score or reused answer")
                if (
                    passed
                    and task[0] == "repair"
                    and row["report"]["attempts"][-1]["result"]
                    != {"test": "passed", "example_test": "passed"}
                ):
                    raise ValueError("untested repair")
            if sum(row["ok"] for row in run["rows"]) != run["ok"]:
                raise ValueError("incorrect total")
        try:
            verify(old, old, mode)
            verify(new, old, mode)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            # A failed task remains in the denominator. Missing telemetry
            # disqualifies the entire pair from any performance claim.
            incomplete.append(f"{mode}: {exc}")
            timings.append(None)
        else:
            timings.append(old["seconds"] / new["seconds"])
        for i, (a, b) in enumerate(zip(old["rows"], new["rows"], strict=True)):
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
        incomplete=incomplete,
        speedups=[round(x, 4) if x is not None else None for x in timings],
        quality_passed=not regressed and not incomplete,
        speed_passed=all(x is not None and x >= TARGET for x in timings),
    )


def evaluate(folder: Path) -> dict[str, Any]:
    fixed = load(folder, "run")
    report = assess(fixed)
    previous = median(r["seconds"] for r in load(ENGINE, "run"))
    if previous != 3.231:
        raise ValueError("last release changed")
    extra = json.loads((folder / "validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    paired = compare(folder)
    additional = compare(folder, supplement=True)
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
        and additional["quality_passed"]
    )
    return dict(
        passed=quality
        and report["passed"]
        and paired["speed_passed"]
        and additional["speed_passed"],
        quality_passed=quality,
        vs_last_release=round(previous / report["median_seconds"], 4),
        model_only=model_probe(folder),
        fixed=report,
        extra=check,
        sealed=paired,
        supplement=additional,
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
