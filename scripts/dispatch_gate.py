"""Audit fresh mixed workloads and separate original and matched routing comparisons."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.decode_holdout import DISPATCH
from scripts.dispatch_inputs import ROOT
from scripts.latency_gate import Run, paired, read, trace
from scripts.stream_gate import historical, panel
from scripts.stream_inputs import ROOT as STREAM_ROOT

REFERENCE = STREAM_ROOT / "aligned"


def history(folder: Path, replay: str = "recheck") -> Run:
    return historical(folder, REFERENCE, replay=replay)


def qualify(primary: Run, matched: Run, routed: Run) -> Run:
    matched_ok = matched["quality_passed"] and routed["quality_passed"] and matched["speed_passed"]
    return dict(
        original_passed=primary["passed"],
        matched_passed=matched_ok,
        passed=primary["passed"] and matched_ok,
        quality_passed=primary["quality_passed"]
        and matched["quality_passed"]
        and routed["quality_passed"],
        speed_passed=primary["speed_passed"] and matched["speed_passed"],
    )


def evaluate(folder: Path = ROOT) -> Run:
    primary = panel(folder, DISPATCH, history(folder))
    matched = paired(folder, DISPATCH, ("matched", "candidate"))
    routed = paired(folder, DISPATCH, ("routed", "candidate"))
    for i in range(1, len(DISPATCH) + 1):
        trace(read(folder, f"routed{i}"), direct=True)
    return {
        **primary,
        **qualify(primary, matched, routed),
        "matched": matched,
        "routed": routed,
    }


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
