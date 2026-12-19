"""Local repair loop. The evaluator owns the tests and only returns failure signatures."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from forgeflow.evaluation.repair import adjudicate, digest
from forgeflow.skills.import_migration import Failure, Library, Move, rewrite, symbols

Files = dict[str, bytes]
Check = Callable[[Files], dict[str, str]]
Propose = Callable[[Failure, list[str]], tuple[Move | None, int]]
Probe = Callable[[str, str, list[str]], tuple[str, ...]]


@dataclass
class Result:
    files: Files
    report: dict[str, Any]


def fingerprint(files: Files) -> str:
    return digest(json.dumps({k: digest(v) for k, v in files.items()}, sort_keys=True).encode())


def solve(
    files: Files,
    check: Check,
    model: Propose,
    library: Library,
    *,
    learn: bool,
    limit: int = 2,
    probe: Probe | None = None,
) -> Result:
    source = fingerprint(files)
    failures = check(files)

    def statuses(errors: dict[str, str]) -> dict[str, str]:
        return {k: "failed" if v else "passed" for k, v in errors.items()}

    before = statuses(failures)
    targets = [k for k, v in failures.items() if v]
    report: dict[str, Any] = dict(
        source=source,
        original=before,
        calls=0,
        probes=0,
        tokens=0,
        attempts=[],
        outcome="unsupported" if targets else "already_passed",
    )
    report["revision_before"] = digest(library.to_json().encode())
    current = files
    moves: list[Move] = []
    retry = False
    for _ in range(limit):
        issue = next((i for s in failures.values() if (i := Failure.parse(s))), None)
        if not issue:
            break
        available = symbols(current, issue.module)
        if issue.name not in available:
            break
        eligible = not retry
        move = None if retry else library.recall(issue, available)
        retry = False
        origin = "skill"
        if probe and eligible and (target := library.infer_target(issue)):
            origin = "transfer"
            move = Move(issue.module, target, (issue.name,))
        if not move:
            origin = "model"
            move, cost = model(issue, available)
            report["calls"] += 1
            report["tokens"] += cost
        if probe and move and move.module == issue.module and len(available) <= 128:
            report["probes"] += 1
            supported = probe(issue.module, move.target, available)
            move = Move(issue.module, move.target, supported) if supported else None
            if not move and origin != "model":
                retry = True
                report["outcome"] = "unsupported_target"
                continue
        if (
            not move
            or move.module != issue.module
            or issue.name not in move.names
            or not set(move.names) <= set(available)
        ):
            report["outcome"] = "invalid_plan"
            break
        patched = rewrite(current, move)
        if patched == current:
            report["outcome"] = "no_edit"
            break
        observed = check(patched)
        verdict = adjudicate(before, statuses(observed), targets)
        report["attempts"].append(
            dict(
                origin=origin,
                missing=issue.name,
                module=move.module,
                target=move.target,
                names=list(move.names),
                result=statuses(observed),
                candidate=fingerprint(patched),
                outcome=verdict,
            )
        )
        report["outcome"] = verdict
        if origin in ("skill", "transfer") and (
            verdict == "regression" or (verdict == "failed" and observed == failures)
        ):
            if learn and not moves:
                library.record(source, move, "retired")
            retry = True
            continue
        moves.append(move)
        if verdict == "verified":
            if learn:
                for edit in moves:
                    library.record(source, edit, "verified")
            report["revision_after"] = digest(library.to_json().encode())
            return Result(patched, report)
        if verdict != "failed" or observed == failures:
            break
        current, failures = patched, observed
    report["revision_after"] = digest(library.to_json().encode())
    return Result(files, report)
