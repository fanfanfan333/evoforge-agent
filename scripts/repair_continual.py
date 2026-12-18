"""Frozen two-batch policy learning on an isolated HumanEvalPack subset."""

from __future__ import annotations

import argparse
import ast
import json
import random
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Any

from forgeflow.evaluation.paired import compare
from forgeflow.evaluation.repair import adjudicate, digest, isolated_tests
from forgeflow.experience.repair_policy import learn, procedures
from scripts.quix_evolution import freeze
from scripts.run_evolution_benchmark import generate

SHA = "ed5f15d789156e21222bfcd556c425a39042355c84ae1e8b058abd6a3d7f8075"
TRAIN = [0, 3, 4, 5, 7, 8, 9, 11, 12, 14, 15, 17]
HELD = [
    51,
    52,
    54,
    57,
    60,
    62,
    65,
    66,
    67,
    68,
    72,
    74,
    76,
    77,
    78,
    80,
    81,
    83,
    86,
    87,
    91,
    92,
    95,
    97,
    99,
    100,
    103,
    109,
    115,
    124,
]


def split_case(row: dict[str, Any]):
    name = row["entry_point"]
    src = (row["prompt"] + row["buggy_solution"] + "\n").encode()
    case = dict(
        symbol=name, editable=["subject.py"], issue="Fix the implementation. " + row["instruction"]
    )
    checks = row["test_setup"] + "\n" + row["test"]
    tests = "from subject import *\n\ndef test_full():\n" + textwrap.indent(checks, "    ") + "\n"
    # Retain individual passing assertions when check consists only of pure examples.
    for f in ast.parse(checks).body:
        if (
            isinstance(f, ast.FunctionDef)
            and f.name == "check"
            and all(isinstance(n, ast.Assert) for n in f.body)
        ):
            for i, n in enumerate(f.body):
                tests += f"def test_item_{i}():\n    {f.args.args[0].arg}=subject_fn\n    {ast.unparse(n)}\n"
    return src, case, (f"from subject import {name} as subject_fn\n" + tests).encode()


def evaluate(row, root, model, image, choices):
    src, case, contract = split_case(row)
    root.mkdir(exist_ok=True, parents=True)

    def check(data):
        return isolated_tests({"subject.py": data}, contract, image, timeout=15)

    path = root / "before.json"
    if not path.exists():
        try:
            before = check(src)
        except subprocess.TimeoutExpired:
            freeze(
                root / "baseline-error.json",
                dict(error="TimeoutExpired", timeout=15, phase="unmodified", result="unmeasured"),
            )
            before = {}
        freeze(path, before)
    before = json.loads(path.read_bytes())
    targets = sorted(k for k, v in before.items() if v == "failed")
    results = {}
    order = list(choices)
    random.Random(row["task_id"]).shuffle(order)
    for name in order:
        receipt = root / (name + ".json")
        patchfile = root / (name + ".diff")
        if not receipt.exists():
            start = time.monotonic()
            patch = b""
            after = {}
            usage = {}
            try:
                patch, usage = generate(
                    {"subject.py": src}, case, model, procedures()[name], limit=1024
                )
                if patch:
                    with tempfile.TemporaryDirectory() as d:
                        file = Path(d) / "subject.py"
                        file.write_bytes(src)
                        subprocess.run(
                            ["git", "apply", "--whitespace=nowarn", "-"],
                            cwd=d,
                            input=patch,
                            check=True,
                        )
                        after = check(file.read_bytes())
            except (ValueError, SyntaxError, subprocess.SubprocessError, OSError) as exc:
                usage["error"] = type(exc).__name__
            patchfile.write_bytes(patch)
            freeze(
                receipt,
                dict(
                    usage=usage,
                    after=after,
                    sha=digest(src),
                    contract=digest(contract),
                    patch_hash=digest(patch),
                    seconds=round(time.monotonic() - start, 3),
                ),
            )
        r = json.loads(receipt.read_bytes())
        if (
            r["sha"] != digest(src)
            or r["contract"] != digest(contract)
            or r["patch_hash"] != digest(patchfile.read_bytes())
        ):
            raise ValueError("changed receipt")
        outcome = (
            adjudicate(before, r["after"], targets) if patchfile.stat().st_size else "unmeasured"
        )
        results[name] = outcome if outcome != "not_reproduced" else "unmeasured"
    print(row["task_id"], results, flush=True)
    return results


def replay(archive: Path) -> dict[str, Any]:
    """Recompute decisions without loading test code, models, Docker or generated patches."""
    import zipfile

    with zipfile.ZipFile(archive) as z:

        def read(name: str):
            return json.loads(z.read(name + ".json"))

        plan = read("plan")
        ids = plan["ids"]
        if (
            plan["dataset"] != SHA
            or plan["train"] != TRAIN
            or plan["holdout"] != HELD
            or ids != [f"Python/{i}" for i in HELD]
            or plan["procedures"] != procedures()
        ):
            raise ValueError("unexpected split")

        def score(folder: str, route: str):
            before = read(folder + "/before")
            receipt = read(folder + "/" + route)
            targets = sorted(k for k, v in before.items() if v == "failed")
            if not before or receipt["patch_hash"] == digest(b""):
                return "unmeasured"
            return adjudicate(before, receipt["after"], targets)

        history = []
        states = [learn([], set(ids))]
        for i in TRAIN:
            outcomes = {route: score(f"train/{i}", route) for route in procedures()}
            history.append(dict(id=f"Python/{i}", purpose="training", outcomes=outcomes))
            if len(history) % 6 == 0:
                states.append(learn(history, set(ids)))
        if read("snapshots") != dict(states=states, observations=history):
            raise ValueError("training evidence differs")

        def held(route: str):
            return {f"Python/{i}": score(f"held/{i}", route) for i in HELD}

        observed = [held(s["route"]) for s in states]
        report = dict(
            outcomes=observed,
            comparisons=[compare(ids, observed[0], o) for o in observed[1:]],
            fixed=compare(ids, observed[0], held("reproduce_first")),
            retention=compare(ids, observed[1], observed[2]),
            release_eligible=False,
        )
        if report != read("report"):
            raise ValueError("held-out evidence differs")
        return report


def main():
    import pyarrow.parquet as pq

    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    p.add_argument("--image", default="forgeflow-linux-test:1214")
    args = p.parse_args()
    if digest(args.data.read_bytes()) != SHA:
        raise ValueError("unexpected dataset")
    rows = pq.read_table(
        args.data,
        columns=[
            "entry_point",
            "task_id",
            "prompt",
            "buggy_solution",
            "instruction",
            "test_setup",
            "test",
        ],
    ).to_pylist()
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    root = args.output
    root.mkdir(exist_ok=True, parents=True)
    ids = [rows[i]["task_id"] for i in HELD]
    if len({rows[i]["entry_point"] for i in TRAIN + HELD}) != len(TRAIN + HELD):
        raise ValueError("overlap")
    freeze(
        root / "plan.json",
        dict(
            dataset=SHA,
            train=TRAIN,
            holdout=HELD,
            ids=ids,
            batches=[6, 6],
            model=args.model,
            image=image,
            limit=1024,
            seed=42,
            procedures=procedures(),
            release_eligible=False,
            hashes={
                str(p): digest(Path(p).read_bytes())
                for p in (
                    "scripts/repair_continual.py",
                    "forgeflow/experience/repair_policy.py",
                    "scripts/run_evolution_benchmark.py",
                )
            },
        ),
    )
    history = []
    states = [learn([], set(ids))]
    for i in TRAIN:
        results = evaluate(rows[i], root / "train" / str(i), args.model, image, procedures())
        history.append(dict(id=rows[i]["task_id"], purpose="training", outcomes=results))
        if len(history) % 6 == 0:
            states.append(learn(history, set(ids)))
    freeze(root / "snapshots.json", dict(states=states, observations=history))
    routes = list(dict.fromkeys([s["route"] for s in states] + ["reproduce_first"]))
    measures = {
        rows[i]["task_id"]: evaluate(rows[i], root / "held" / str(i), args.model, image, routes)
        for i in HELD
    }
    outcomes = [{k: v[s["route"]] for k, v in measures.items()} for s in states]
    freeze(
        root / "report.json",
        dict(
            outcomes=outcomes,
            fixed=compare(ids, outcomes[0], {k: v["reproduce_first"] for k, v in measures.items()}),
            comparisons=[compare(ids, outcomes[0], o) for o in outcomes[1:]],
            retention=compare(ids, outcomes[1], outcomes[2]),
            release_eligible=False,
        ),
    )


if __name__ == "__main__":
    main()
