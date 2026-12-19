"""Offline audit of training, immutable skill snapshots and paired package checks."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import adjudicate, digest
from forgeflow.runtime.migration import fingerprint
from forgeflow.skills.import_migration import Failure, Library, Move, rewrite
from scripts.migration_study import sources

Row = dict[str, Any]


def audit(row: Row, case: Row, arm: str, lib: Library, cache: Path | None) -> None:
    if (
        row["case"] != case["id"]
        or row["arm"] != arm
        or row["revision_before"] != digest(lib.to_json().encode())
    ):
        raise ValueError("case or policy mismatch")
    before = row["original"]
    targets = [k for k in before if before[k] == "failed"]
    if before.keys() != case["checks"].keys() or not set(before.values()) <= {"passed", "failed"}:
        raise ValueError("incomplete original checks")
    original = sources(case, cache)[0] if cache is not None else None
    if original is not None and fingerprint(original) != row["source"]:
        raise ValueError("wrong input")
    state = original
    moves = []
    steps = row["attempts"]
    if (
        len(steps) > 2
        or row["calls"] < 0
        or row["tokens"] < 0
        or bool(row["calls"]) != bool(row["tokens"])
    ):
        raise ValueError("invalid usage")
    if row["calls"] != sum(at["origin"] == "model" for at in steps):
        raise ValueError("inconsistent model usage")
    for a in steps:
        origin = a["origin"]
        issue = Failure(a["module"], a["missing"])
        if (
            origin not in {"model", "skill", "transfer", "manual"}
            or (origin == "manual") != (arm == "manual")
            or (origin == "transfer" and lib.infer_target(issue) != a["target"])
            or (origin == "skill" and lib.active(issue.module).get(issue.name) != a["target"])
        ):
            raise ValueError("invalid proposal origin")
        verdict = adjudicate(before, a["result"], targets)
        if verdict != a["outcome"] or verdict == "unmeasured":
            raise ValueError("invalid verification verdict")
        move = Move(a["module"], a["target"], tuple(a["names"]))
        if a["missing"] not in move.names:
            raise ValueError("missing trigger")
        if state is not None:
            state = rewrite(state, move)
            if fingerprint(state) != a["candidate"]:
                raise ValueError("patch mismatch")
        moves.append(move)
    outcome = steps[-1]["outcome"] if steps else ("unsupported" if targets else "already_passed")
    if outcome != row["outcome"] or (outcome == "verified") != bool(row["changed"]):
        raise ValueError("inconsistent verdict")
    if (
        original
        and state
        and outcome == "verified"
        and row["changed"] != sorted(k for k in original if original[k] != state[k])
    ):
        raise ValueError("changed files mismatch")
    if arm == "train" and outcome == "verified":
        for move in moves:
            lib.record(row["source"], move, "verified")
    if row["revision_after"] != digest(lib.to_json().encode()):
        raise ValueError("policy drift")


def metrics(rows: list[Row], arms: list[str]) -> dict[str, Row]:
    failed = [r for r in rows if "failed" in r["original"].values()]
    cold = {r["case"] for r in failed if r["arm"] == "cold" and r["outcome"] == "verified"}
    results = {}
    cost = sum(r["calls"] for r in failed if r["arm"] == "cold")
    for arm in arms:
        group = [r for r in failed if r["arm"] == arm]
        successes = {r["case"] for r in group if r["outcome"] == "verified"}
        calls = sum(r["calls"] for r in group)
        results[arm] = dict(
            total=len(group),
            verified=len(successes),
            calls=calls,
            tokens=sum(r["tokens"] for r in group),
            seconds=round(sum(r["elapsed_seconds"] for r in group), 3),
            no_model_successes=sum(r["calls"] == 0 and r["outcome"] == "verified" for r in group),
            attempts=sum(len(r["attempts"]) for r in group),
            probes=sum(r.get("probes", 0) for r in group),
            new=sorted(successes - cold),
            lost=sorted(cold - successes),
            unresolved=sorted(r["case"] for r in group if r["outcome"] != "verified"),
            accepted=arm in ("first", "learned") and not (cold - successes) and calls < cost,
        )
    return results


def report(root: Path, cache: Path | None = None) -> Row:
    def read(file: str) -> Any:
        return json.loads((root / file).read_bytes())

    plan = read("plan.json")
    training = read("training.json")
    lib = Library()
    revisions = {"cold": Library(), "manual": Library()}
    names = set()
    seen = set()
    for i, (case, row) in enumerate(zip(plan["train"], training, strict=True)):
        if row["source"] in seen or case["inputs"][0]["name"].lower() in names:
            raise ValueError("duplicate training source")
        audit(row, case, "train", lib, cache)
        seen.add(row["source"])
        names.add(case["inputs"][0]["name"].lower())
        if i == 0:
            revisions["first"] = Library.from_json(lib.to_json())
    revisions["learned"] = lib
    for key in ("first", "learned"):
        if (root / key / "history.json").read_bytes() != revisions[key].to_json().encode() or (
            root / key / "SKILL.md"
        ).read_bytes() != revisions[key].markdown().encode():
            raise ValueError("training snapshot mismatch")
    arms = plan["arms"]
    if set(arms) not in (
        {"cold", "learned", "manual"},
        {"cold", "first", "learned", "manual"},
    ) or len(set(arms)) != len(arms):
        raise ValueError("invalid comparison groups")
    if not set(plan.get("fresh", [])).issubset({c["id"] for c in plan["test"]}):
        raise ValueError("unknown fresh cases")
    rows = []
    controls = []
    for i, case in enumerate(plan["test"]):
        batch = read(f"case-{i:02}.json")
        name = case["inputs"][0]["name"].lower()
        if (
            sorted(r["arm"] for r in batch) != sorted(arms)
            or name in names
            or batch[0]["source"] in seen
            or any(
                r["original"] != batch[0]["original"] or r["source"] != batch[0]["source"]
                for r in batch
            )
        ):
            raise ValueError("incomplete pairs or overlap")
        seen.add(batch[0]["source"])
        names.add(name)
        for r in batch:
            audit(r, case, r["arm"], revisions[r["arm"]], cache)
        if "failed" not in batch[0]["original"].values():
            controls.append(case["id"])
        rows.extend(batch)
    result = dict(
        plan_sha256=digest((root / "plan.json").read_bytes()),
        training={k: sum(r[k] for r in training) for k in ("tokens", "calls")},
        controls=controls,
        all=metrics(rows, arms),
        release_eligible=False,
    )
    if "fresh" in plan:
        for key, value in [("fresh", True), ("previous", False)]:
            result[key] = metrics([r for r in rows if (r["case"] in plan["fresh"]) == value], arms)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--verify-sources",
        type=Path,
        help="Download pinned releases into this cache and rebuild edits",
    )
    args = parser.parse_args()
    print(json.dumps(report(args.directory, args.verify_sources), indent=2))
