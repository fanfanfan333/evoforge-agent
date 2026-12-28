"""Audit new first requests and retain successes from both previous repair variants."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.decode_holdout import CHECKPOINT, DISPATCH, GENERATION
from scripts.dispatch_gate import ROOT as PREVIOUS
from scripts.dispatch_gate import history
from scripts.dispatch_inputs import CHECKPOINT_MANIFEST, NEXT_MANIFEST
from scripts.first_request_gate import verify
from scripts.latency_gate import Run, profile, read, trace
from scripts.stream_gate import measured, panel

ROOT = NEXT_MANIFEST.parent


def compare_known(
    mode: str, current: Run, references: tuple[Run, ...], *, early: Run | None = None
) -> list[str]:
    """A previously passing task counts once, even when both controls passed."""
    if not references:
        raise ValueError("missing reference")
    for run in (*references, current):
        verify(run, references[0], mode)
    measured([*references, current])
    if early is not None:
        # Only the original control used speculative decoding. It still must
        # have complete measurements and no prompt or answer reuse.
        verify(early, references[0], mode)
        trace(early, direct=False)
        metrics = profile([early])
        if metrics["nonzero_cache"] or metrics["incomplete_phases"]:
            raise ValueError("unmeasured or cached control")
        references = (*references, early)
    return [
        f"{mode}/{i + 1}"
        for i, row in enumerate(current["rows"])
        if not row["ok"] and any(p["rows"][i]["ok"] for p in references)
    ]


def evaluate(folder: Path | None = None, *, checkpoint: bool = False) -> Run:
    folder = folder or (CHECKPOINT_MANIFEST.parent if checkpoint else ROOT)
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
    if checkpoint:
        for i, mode in enumerate(GENERATION, 1):
            controls = (read(ROOT, f"candidate{i}"), read(ROOT, f"previous{i}"))
            early = read(ROOT, f"common{i}")
            current = read(folder, f"regression{i}")
            retained["losses"].extend(compare_known(mode, current, controls, early=early))
            required = sum(
                any(row["ok"] for row in group)
                for group in zip(*(r["rows"] for r in (*controls, early)), strict=True)
            )
            retained["scores"][mode] = [required, current["ok"]]
    retained["passed"] = retained["passed"] and not retained["losses"]
    return panel(folder, CHECKPOINT if checkpoint else GENERATION, retained)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path)
    parser.add_argument(
        "--checkpoint", action="store_true", help="audit the 414-task replay and next panel"
    )
    args = parser.parse_args()
    try:
        result = evaluate(args.folder, checkpoint=args.checkpoint)
    except (ValueError, OSError, KeyError, IndexError, TypeError, AttributeError) as exc:
        parser.error(f"invalid evidence: {exc}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["passed"]:
        raise SystemExit(1)
