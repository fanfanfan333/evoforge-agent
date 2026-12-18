"""Paired analysis of first edits, independent from the source of the edit rules."""

from __future__ import annotations

import argparse
import ast
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

from forgeflow.evaluation.learning_gate import select_snapshot
from forgeflow.evaluation.repair import digest
from forgeflow.experience.operator_learning import induce, suggest
from scripts.operator_study import SEED, plan_for, tasks


def verify_predictions(data, training, outputs):
    trusted = set(training["ids"])
    pairs = [(c["id"], c["broken"], c["clean"]) for c in data["train"] if c["id"] in trusted]
    if [i for i, _, _ in pairs] != training["ids"]:
        raise ValueError("unknown learning source")
    policies = [induce(pairs[:n]) for n in (0, len(pairs) // 2, len(pairs))]
    if policies != training["states"]:
        raise ValueError("policy mismatch")
    indices = {}
    for example, row in zip(data["test"], outputs, strict=True):
        proposals = [suggest(example["broken"], p) for p in policies]
        if any(not p for p in proposals):
            raise ValueError("missing proposal")
        hashes = [digest(ast.dump(ast.parse(p)).encode()) for p in proposals if p]
        if example["id"] != row["id"] or hashes != row["ast_hashes"]:
            raise ValueError("prediction mismatch")
        expected = [
            indices.setdefault((example["id"], code), len(indices))
            for code in [example["clean"], example["broken"], *proposals]
        ]
        if expected != row["indices"]:
            raise ValueError("check mapping mismatch")


def compare(base: list[bool], trial: list[bool]) -> dict[str, Any]:
    diffs = [int(b) - int(a) for a, b in zip(base, trial, strict=True)]
    n = len(diffs)
    if n == 0:
        raise ValueError("empty study")
    rng = random.Random(SEED)
    boot = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(10000))
    gain = sum(diffs) / n
    return dict(
        total=n,
        baseline=sum(base),
        candidate=sum(trial),
        delta=gain,
        wins=diffs.count(1),
        losses=diffs.count(-1),
        ci95=[boot[249], boot[9749]],
        passed=n >= 30 and gain >= 0.05 and boot[249] > 0,
    )


def report(root: Path, data_dir: Path | None = None) -> dict[str, Any]:
    def load(name):
        return json.loads((root / (name + ".json")).read_bytes())

    if (
        digest((root / "plan.json").read_bytes())
        != "a086361f16af14ba9a8d696a97b22ca13c4d03aee6704057a25aaf54e97ecba7"
    ):
        raise ValueError("not the registered experiment")
    plan, training, outputs, checks = map(load, ("plan", "training", "predictions", "checks"))
    selected = [
        c["id"]
        for j, c in enumerate(plan["cases"]["train"])
        if training["status"][j * 2 : j * 2 + 2] == ["passed", "failed"]
    ]
    if selected != training["ids"] or len(training["status"]) != len(plan["cases"]["train"]) * 2:
        raise ValueError("training receipt mismatch")
    if data_dir is not None:
        data = tasks(data_dir)
        if plan_for(data, plan["image"]) != plan:
            raise ValueError("source or task mismatch")
        verify_predictions(data, training, outputs)
    exact: list[list[bool]] = [[], [], []]
    tested: list[list[bool]] = [[], [], []]
    exposed: list[list[bool]] = [[], [], []]
    status: Counter[str] = Counter()
    details = []
    for c, p in zip(plan["cases"]["test"], outputs, strict=True):
        if (
            c["id"] != p["id"]
            or len(p["ast_hashes"]) != 3
            or len(p["indices"]) != 5
            or any(type(i) is not int or not 0 <= i < len(checks) for i in p["indices"])
        ):
            raise ValueError("invalid prediction")
        clean, broken, *results = [checks[i] for i in p["indices"]]
        status[clean + "/" + broken] += 1
        hit = [h == c["clean"] for h in p["ast_hashes"]]
        details.append(dict(id=c["id"], exact=hit, clean=clean, broken=broken, results=results))
        for j in range(3):
            exact[j].append(hit[j])
            if clean == "passed" and broken == "failed":
                tested[j].append(results[j] == "passed")
                exposed[j].append(hit[j])

    def contrasts(groups):
        return dict(
            first=compare(groups[0], groups[1]),
            second=compare(groups[0], groups[2]),
            incremental=compare(groups[1], groups[2]),
        )

    primary = contrasts(exact)
    return dict(
        retained_snapshot=select_snapshot(
            {"baseline": primary["first"]["passed"]},
            {"baseline": primary["second"]["passed"], "round1": primary["incremental"]["passed"]},
        ),
        train=len(selected),
        synthetic=True,
        release_eligible=False,
        exact=primary,
        check_status=dict(status),
        red_to_green=contrasts(tested),
        exact_on_red=contrasts(exposed),
        cases=details,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("directory", type=Path)
    p.add_argument(
        "--verify-data",
        type=Path,
        help="Rebuild policies and AST predictions from the pinned Parquet files",
    )
    args = p.parse_args()
    print(json.dumps(report(args.directory, args.verify_data), indent=2))
