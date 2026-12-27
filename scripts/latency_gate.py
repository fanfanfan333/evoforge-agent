"""Validate every first-use arm, including rejected requests and old regressions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from scripts.decode_gate import compare
from scripts.decode_holdout import BLOCK, GUIDED, LATENCY
from scripts.first_request_gate import ENGINE, assess, compare_extra, load, verify
from scripts.inference_probe import looping
from scripts.latency_inputs import ROOT
from scripts.long_gate import probe, workspace

PREVIOUS = ROOT.parent / "block-decoding"
MODEL = "qwen3:4b-instruct-2507-q4_K_M"
IMAGE = "sha256:1285061c48e86d9fcd9b4c63e07e5fbd398884fd84658f96c96112a28086d4ea"
Run = dict[str, Any]


def read(folder: Path, stem: str) -> Run:
    return json.loads((folder / (stem + ".json")).read_bytes())


def trace(run: Run, *, direct: bool) -> None:
    for row in run["rows"]:
        report = row["report"]
        if row["kind"] == "repair":
            if (report["model"], report["image"]) != (MODEL, IMAGE):
                raise ValueError("changed model or check image")
            if report["calls"] != row["calls"] or "failed" not in report["original"].values():
                raise ValueError("missing original failure or model calls")
            if row["ok"]:
                last = report["attempts"][-1]
                if (
                    report["candidate"] == report["source"]
                    or report["candidate"] != last.get("candidate")
                    or last["outcome"] != "verified"
                    or last.get("result") != {"test": "passed", "example_test": "passed"}
                ):
                    raise ValueError("candidate did not pass both checks")
        if row["kind"] == "writing" and looping(row["answer"]):
            raise ValueError("looping answer")
        events = (report or row["review"] or {}).get("inference", [])
        if row["calls"] != len(events) and not (row.get("error") and not row["ok"]):
            raise ValueError("missing model calls")
        for event in events:
            if event["cache_n"] != 0 or (direct and event.get("draft_n", 0)):
                raise ValueError("unexpected cache or draft")
            if "options" in event:
                count, label = event["options"], event["selection"]
                if (
                    type(count) is not int
                    or not 2 <= count <= 8
                    or event["predicted_n"] != 1
                    or not isinstance(label, str)
                    or len(label) != 1
                    or label not in "ABCDEFGH"[:count]
                ):
                    raise ValueError("invalid model label")


def profile(runs: list[Run]) -> Run:
    events = [
        event
        for run in runs
        for row in run["rows"]
        for event in (row["report"] or row["review"] or {}).get("inference", [])
    ]
    return dict(
        **workspace(runs),
        label_calls=sum("options" in event for event in events),
        prompt_tokens=sum(event["prompt_n"] for event in events),
        generated_tokens=sum(event["predicted_n"] for event in events),
    )


def paired(folder: Path, modes: tuple[str, ...], arms: tuple[str, str]) -> Run:
    result = compare(folder, modes=modes, arms=arms)
    groups = [[read(folder, f"{arm}{i + 1}") for i in range(len(modes))] for arm in arms]
    counts: dict[str, list[int]] = {}
    for index, group in enumerate(groups):
        for run in group:
            trace(run, direct=index == 1)
            for row in run["rows"]:
                label = (
                    row["action"] or row["prompt"].split("-")[0]
                    if row["kind"] != "stats"
                    else "stats"
                )
                counts.setdefault(label, [0, 0, 0])[index] += row["ok"]
                counts[label][2] += int(index == 0)
    metrics = [profile(group) for group in groups]
    if any(m["nonzero_cache"] or m["incomplete_phases"] for m in metrics):
        result["quality_passed"] = result["speed_passed"] = False
        result["speedups"] = [None] * len(modes)
    # Equal-length batches. An aggregate is descriptive only and can never
    # override a single missing measurement, slower batch or lost success.
    combined = None
    if None not in result["speedups"]:
        combined = round(metrics[0]["seconds"] / metrics[1]["seconds"], 4)
    return dict(
        **result,
        by_task=counts,
        combined_speedup=combined,
        control=metrics[0],
        candidate=metrics[1],
    )


def historical(folder: Path) -> Run:
    extra = read(folder, "validation")
    summary = compare_extra(read(ENGINE, "control"), extra)
    pairs = [(read(PREVIOUS, "guided-validation"), extra, "extra")]
    pairs.extend(
        (read(PREVIOUS, f"replay{i}"), read(folder, f"old{i}"), mode)
        for i, mode in enumerate(BLOCK, 1)
    )
    pairs.append((read(PREVIOUS, "guided-candidate1"), read(folder, "old-guided1"), GUIDED[0]))
    losses: list[str] = []
    scores: dict[str, list[int]] = {}
    for reference, current, mode in pairs:
        verify(reference, reference, mode)
        verify(current, reference, mode)
        trace(current, direct=True)
        scores[mode] = [reference["ok"], current["ok"]]
        losses.extend(
            f"{mode}/{i}"
            for i, (a, b) in enumerate(zip(reference["rows"], current["rows"], strict=True), 1)
            if a["ok"] and not b["ok"]
        )
    return dict(
        scores=scores,
        losses=losses,
        extra=summary,
        passed=not losses and not summary["regressions"],
    )


def decoder_pair(folder: Path, before: str, after: str) -> Run:
    old, new = (probe(load(folder, "probe-" + arm)) for arm in (before, after))
    if not old["proposed"] or new["proposed"]:
        raise ValueError("decoder mismatch")
    return dict(
        control=old,
        candidate=new,
        speedup=round(old["median_seconds"] / new["median_seconds"], 4),
    )


def evaluate(folder: Path = ROOT) -> Run:
    fixed, previous = load(folder, "run"), load(folder, "prior")
    current, prior = assess(fixed), assess(previous)
    for runs, direct in ((fixed, True), (previous, False)):
        for run in runs:
            trace(run, direct=direct)
        if workspace(runs)["incomplete_phases"]:
            raise ValueError("missing fixed phases")
    history = historical(folder)
    first = paired(folder, LATENCY[:4], ("control", "candidate"))
    retest = paired(folder, LATENCY[:4], ("common", "tuned"))
    confirm = paired(folder, LATENCY[4:], ("confirm-control", "confirm-candidate"))
    matched = paired(folder, LATENCY[4:], ("confirm-common", "confirm-candidate"))
    quality = (
        current["quality_passed"]
        and prior["quality_passed"]
        and history["passed"]
        and retest["quality_passed"]
        and matched["quality_passed"]
        and not first["regressed"]
        and not confirm["regressed"]
    )
    speed = current["passed"] and all(
        group["speed_passed"] for group in (first, retest, confirm, matched)
    )
    return dict(
        passed=quality and speed,
        matched_quality_passed=quality,
        speed_passed=speed,
        fixed=current,
        prior=prior,
        fixed_measurements=profile(fixed),
        prior_measurements=profile(previous),
        vs_prior=round(prior["median_seconds"] / current["median_seconds"], 4),
        historical=history,
        initial=first,
        retest=retest,
        confirm=confirm,
        matched=matched,
        decode=decoder_pair(folder, "prior", "selected"),
        four_threads=decoder_pair(folder, "control", "candidate"),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        evidence = evaluate(args.folder)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
        parser.error(f"invalid evidence: {exc}")
    print(json.dumps(evidence, indent=2, ensure_ascii=False))
    if not evidence["passed"]:
        raise SystemExit(1)
