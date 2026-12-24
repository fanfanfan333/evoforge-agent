"""Check long reports against the precommitted inputs and the uncached workspace gate."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from statistics import median
from typing import Any

from scripts.decode_gate import compare
from scripts.decode_holdout import CONFIRM, LONG
from scripts.first_request_gate import ENGINE, assess, compare_extra, load
from scripts.inference_probe import long_prompts, looping
from scripts.pipeline_gate import profile
from scripts.pipeline_inputs import LONG_INPUTS

ROOT = LONG_INPUTS.parent


def probe(runs: list[dict[str, Any]]) -> dict[str, Any]:
    prompts = [hashlib.sha256(p.encode()).hexdigest() for p in long_prompts()]
    if len(set(prompts)) != 8 or len({json.dumps(r["rows"], sort_keys=True) for r in runs}) != 3:
        raise ValueError("expected three distinct measurements of eight inputs")
    proposed = accepted = 0
    for run in runs:
        if not math.isfinite(run["seconds"]) or run["seconds"] <= 0:
            raise ValueError("invalid probe time")
        for digest, row in zip(prompts, run["rows"], strict=True):
            usage, event = row["usage"], row["timings"]
            drafts, kept = event.get("draft_n", 0), event.get("draft_n_accepted", 0)
            if not (
                row["prompt_sha256"] == digest
                and len(bytes.fromhex(row["answer_sha256"])) == 32
                and 0 < row["seconds"] <= run["seconds"] + 0.001
                and 0 < event["predicted_ms"] <= row["seconds"] * 1000 + 1
                and event["cache_n"] == usage["prompt_tokens_details"]["cached_tokens"] == 0
                and event["predicted_n"] == usage["completion_tokens"] == 256
                and event["prompt_n"] == usage["prompt_tokens"] > 0
                and 0 <= kept <= min(drafts, 256)
            ):
                raise ValueError("invalid fixed-length generation evidence")
            proposed += drafts
            accepted += kept
    seconds = median(run["seconds"] for run in runs)
    return dict(
        seconds=[run["seconds"] for run in runs],
        median_seconds=seconds,
        tokens_per_second=round(2048 / seconds, 2),
        proposed=proposed,
        accepted=accepted,
    )


def workspace(runs: list[dict[str, Any]]) -> dict[str, Any]:
    details = profile(runs)
    reports = [row for run in runs for row in run["rows"] if row["kind"] == "writing"]
    events = [e for row in reports for e in (row.get("review") or {}).get("inference", [])]
    return dict(
        **details,
        seconds=round(sum(r["seconds"] for r in runs), 3),
        successes=sum(r["ok"] for r in runs),
        report_median_ms=round(median(r["ms"] for r in reports), 2),
        report_tokens=sum(e["predicted_n"] for e in events),
        report_calls=len(events),
    )


def evaluate(folder: Path = ROOT) -> dict[str, Any]:
    runs = load(folder, "run")
    fixed = assess(runs)
    extra = json.loads((folder / "validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    paired = compare(folder, modes=LONG)
    confirm = compare(folder, modes=CONFIRM, arms=("confirm-control", "confirm-candidate"))
    replay = compare(folder, modes=LONG, arms=("candidate", "replay"))
    retained = compare(folder, modes=CONFIRM, arms=("confirm-control", "confirm-retained"))
    arms = {name: workspace(load(folder, name)) for name in ("control", "candidate")}
    arms["replay"] = workspace(load(folder, "replay"))
    for name in ("confirm-control", "confirm-candidate", "confirm-retained"):
        arms[name] = workspace([json.loads((folder / f"{name}1.json").read_bytes())])
    arms["fixed"] = workspace(runs)
    old, new = (probe(load(folder, "probe-" + name)) for name in ("control", "candidate"))
    quality = (
        fixed["quality_passed"]
        and not check["regressions"]
        and paired["quality_passed"]
        and retained["quality_passed"]
        and replay["quality_passed"]
        and confirm["quality_passed"]
        and all(not arm["incomplete_phases"] and not arm["nonzero_cache"] for arm in arms.values())
        and not any(
            looping(r["answer"])
            for run in [*runs, extra]
            for r in run["rows"]
            if r["kind"] == "writing"
        )
    )
    return dict(
        passed=quality and fixed["passed"] and paired["speed_passed"] and confirm["speed_passed"],
        quality_passed=quality,
        fixed=fixed,
        extra=check,
        paired=paired,
        confirm=confirm,
        replay_quality={k: v for k, v in replay.items() if not k.startswith("speed")},
        retained_retest={k: v for k, v in retained.items() if not k.startswith("speed")},
        workspace=arms,
        complete_batch_ratio=None
        if paired["incomplete"]
        else round(arms["control"]["seconds"] / arms["candidate"]["seconds"], 4),
        model_only=dict(
            control=old,
            candidate=new,
            ratio=round(old["median_seconds"] / new["median_seconds"], 4),
        ),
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
