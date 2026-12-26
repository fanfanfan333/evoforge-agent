"""Score the two decoder paths on matched first-use requests and a fixed token count."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from scripts.block_inputs import ROOT
from scripts.decode_gate import compare
from scripts.decode_holdout import BLOCK, GUIDED
from scripts.first_request_gate import ENGINE, assess, compare_extra, load
from scripts.inference_probe import looping
from scripts.long_gate import probe, workspace


def decode_counts(runs: list[dict[str, Any]], *, direct: bool) -> dict[str, int]:
    events = [
        event
        for run in runs
        for row in run["rows"]
        for event in (row["report"] or row["review"] or {}).get("inference", [])
    ]
    drafts = sum(e.get("draft_n", 0) for e in events)
    if direct and drafts:
        raise ValueError("unexpected speculative work on the direct path")
    if not direct and not drafts:
        raise ValueError("missing baseline draft evidence")
    return dict(
        generated=sum(e["predicted_n"] for e in events),
        proposed=drafts,
        accepted=sum(e.get("draft_n_accepted", 0) for e in events),
    )


def guided_evidence(folder: Path) -> dict[str, Any]:
    pair = ("guided-control", "guided-candidate")
    fresh = compare(folder, modes=GUIDED, arms=pair)
    replay = compare(folder, modes=BLOCK, arms=("control", "replay"))
    fixed_runs = load(folder, "guided-run")
    fixed = assess(fixed_runs)
    extra = json.loads((folder / "guided-validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    groups = {name: [json.loads((folder / f"{name}1.json").read_bytes())] for name in pair}
    groups["replay"] = load(folder, "replay")
    for name, group in groups.items():
        for run in group:
            for row in run["rows"]:
                events = (row["review"] or {}).get("inference", [])
                expected = name != pair[0] and row["kind"] == "writing"
                if [i for i, e in enumerate(events) if e.get("guided")] != (
                    [0] if expected else []
                ):
                    raise ValueError("missing or unexpected guided attempt")
    groups["fixed"] = fixed_runs
    metrics = {name: workspace(group) for name, group in groups.items()}
    quality = (
        fixed["quality_passed"]
        and fresh["quality_passed"]
        and replay["quality_passed"]
        and not check["regressions"]
        and all(not a["incomplete_phases"] and not a["nonzero_cache"] for a in metrics.values())
        and not any(
            looping(r["answer"])
            for run in [*fixed_runs, extra]
            for r in run["rows"]
            if r["kind"] == "writing"
        )
    )
    return dict(
        passed=quality and fixed["passed"] and fresh["speed_passed"],
        quality_passed=quality,
        paired=fresh,
        replay_quality={k: v for k, v in replay.items() if not k.startswith("speed")},
        fixed=fixed,
        extra=check,
        workspace=metrics,
    )


def evaluate(folder: Path = ROOT) -> dict[str, Any]:
    groups = {name: load(folder, name) for name in ("control", "candidate", "prior", "run")}
    fixed = assess(groups["run"])
    prior = assess(groups["prior"])
    extra = json.loads((folder / "validation.json").read_bytes())
    check = compare_extra(json.loads((ENGINE / "control.json").read_bytes()), extra)
    paired = compare(folder, modes=BLOCK)
    arms = {
        name: {
            **workspace(group),
            **decode_counts(group, direct=name in ("candidate", "run")),
        }
        for name, group in groups.items()
    }
    old, new = (probe(load(folder, "probe-" + name)) for name in ("control", "candidate"))
    if not old["proposed"] or new["proposed"]:
        raise ValueError("probe does not match the selected decoders")
    quality = (
        fixed["quality_passed"]
        and prior["quality_passed"]
        and not check["regressions"]
        and paired["quality_passed"]
        and all(not a["incomplete_phases"] and not a["nonzero_cache"] for a in arms.values())
        and not any(
            looping(r["answer"])
            for run in [*groups["prior"], *groups["run"], extra]
            for r in run["rows"]
            if r["kind"] == "writing"
        )
    )
    guided = guided_evidence(folder)
    direct_passed = quality and fixed["passed"] and paired["speed_passed"]
    return dict(
        passed=direct_passed or guided["passed"],
        direct_passed=direct_passed,
        direct_quality_passed=quality,
        guided=guided,
        fixed=fixed,
        prior_seconds=prior["median_seconds"],
        vs_prior=round(prior["median_seconds"] / fixed["median_seconds"], 4),
        extra=check,
        paired=paired,
        workspace=arms,
        fresh_ratio=None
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
