"""Recalculate the frozen study from test and token receipts, without any model access."""

from __future__ import annotations

import argparse
import json
import random
import statistics
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from forgeflow.evaluation.learning_gate import select_snapshot
from forgeflow.evaluation.repair import digest
from forgeflow.experience.adaptive_repair import MEASURED, ROUTES, route_for, train_policy
from scripts.adaptive_experiment import SHA, score
from scripts.adaptive_study import ARCHIVE, HISTORY, TRAIN, confirm, usage

Pair = tuple[str, int | None]


def compare_cost(base: list[Pair], trial: list[Pair]) -> dict[str, Any]:
    n = len(base)
    if not n or n != len(trial):
        raise ValueError("require paired tasks")
    known = all(type(t) is int and t > 0 for _, t in base + trial)
    nb = sum(a == "verified" for a, _ in base)
    nt = sum(b == "verified" for b, _ in trial)
    all_tokens = sum(t or 0 for _, t in trial) if known else None
    per = all_tokens / nt if all_tokens and nt else None
    saving = 1 - per * nb / sum(t or 0 for _, t in base) if per and nb else None
    complete = all(status in MEASURED for status, _ in base + trial)
    qci = sci = None
    if known and n >= 30:
        rng = random.Random(20261218)
        values = [
            (int(a == "verified"), int(b == "verified"), x or 0, y or 0)
            for (a, x), (b, y) in zip(base, trial, strict=True)
        ]
        changes = []
        savings = []
        for _ in range(10000):
            left, right, xs, ys = map(sum, zip(*rng.choices(values, k=n), strict=True))
            changes.append((right - left) / n)
            if left and right:
                savings.append(1 - (ys * left) / (xs * right))
        changes.sort()
        savings.sort()
        qci = [changes[249], changes[9749]]
        if len(savings) == len(changes):
            sci = [savings[249], savings[9749]]
    return dict(
        total=n,
        solved=nt,
        verified_delta=(nt - nb) / n,
        quality_ci95=qci if complete else None,
        tokens=all_tokens,
        tokens_per_success=per,
        saving=saving,
        saving_ci95=sci if complete else None,
        observed_saving_ci95=sci,
        passes_cost_test=bool(
            complete and qci and sci and qci[0] >= -0.02 and saving is not None and saving >= 0.15
        ),
    )


def report(root: Path) -> dict[str, Any]:
    def read(name):
        return json.loads((root / (name + ".json")).read_bytes())

    plan = read("plan")
    ids = plan["ids"]
    confirm(plan["dataset"], SHA)
    confirm(
        plan["primary"],
        dict(
            comparison="round2 vs baseline",
            minimum_quality_ci=-0.02,
            minimum_token_saving=0.15,
            paired_bootstrap=10000,
            seed=20261218,
            require_full_measurement=True,
        ),
    )
    confirm(ids, [f"Python/{i}" for i in plan["indices"]])
    confirm(
        read("complete"), dict(plan_hash=digest((root / "plan.json").read_bytes()), count=len(ids))
    )
    if len(set(ids)) != 60 or len(ids) != 60:
        raise ValueError("incomplete population")
    training = read("training")
    confirm([r["id"] for r in training], [f"Python/{i}" for i in HISTORY])
    with zipfile.ZipFile(ARCHIVE) as z:
        for i, observation in zip(HISTORY, training, strict=True):
            prefix = ("train/" if i in TRAIN else "held/") + str(i) + "/"
            before = json.loads(z.read(prefix + "before.json"))
            for k in ROUTES:
                raw = (
                    read(f"train/{i}/compact")
                    if k == "compact"
                    else json.loads(z.read(prefix + k + ".json"))
                )
                confirm(observation["results"][k], [score(before, raw["after"]), usage(raw)])
    states = [train_policy(training[:n], set(ids)) for n in (0, len(TRAIN), len(training))]
    confirm(plan["states"], states)
    confirm(plan["routes"], [[route_for(state, x) for state in states] for x in plan["features"]])
    selected: dict[str, list[str]] = {k: [k] * len(ids) for k in ROUTES}
    for j in (1, 2):
        selected[f"round{j}"] = [choices[j] for choices in plan["routes"]]
    samples = []
    for i in plan["indices"]:
        prefix = f"evaluation/{i}/"
        before = read(prefix + "before")
        evidence = {}
        identity = None
        for k in ROUTES:
            r = read(prefix + k)
            confirm([r["usage"]["seed"], r["usage"]["limit"]], [42, 1024])
            if identity is not None:
                confirm([r["sha"], r["contract"]], identity)
            else:
                identity = [r["sha"], r["contract"]]
            evidence[k] = dict(
                status=score(before, r["after"]),
                tokens=usage(r),
                input_tokens=r["usage"].get("input_tokens"),
                output_tokens=r["usage"].get("output_tokens"),
                seconds=r["seconds"],
            )
        samples.append(evidence)
    arms = {
        name: [case[k] for case, k in zip(samples, order, strict=True)]
        for name, order in selected.items()
    }

    def pairs(name):
        return [(s["status"], s["tokens"]) for s in arms[name]]

    def comparison(a, b):
        base, trial = pairs(a), pairs(b)
        wins, losses, missing, regressions = [], [], [], []
        for key, (left, _), (right, _) in zip(ids, base, trial, strict=True):
            if left not in MEASURED or right not in MEASURED:
                missing.append(key)
            elif right == "verified" != left:
                wins.append(key)
            elif left == "verified" != right:
                losses.append(key)
            if right == "regression":
                regressions.append(key)
        return dict(
            **compare_cost(base, trial),
            wins=wins,
            losses=losses,
            missing=missing,
            regressions=regressions,
        )

    groups = {}
    for name, arm in arms.items():
        times = sorted(r["seconds"] for r in arm)
        groups[name] = dict(
            **comparison("baseline", name),
            choices=dict(Counter(selected[name])),
            input_tokens=sum(r["input_tokens"] for r in arm)
            if all(r["input_tokens"] for r in arm)
            else None,
            output_tokens=sum(r["output_tokens"] for r in arm)
            if all(r["output_tokens"] for r in arm)
            else None,
            median_seconds=statistics.median(times),
            p95_seconds=times[(95 * len(times) - 1) // 100],
        )
    training_tokens = {k: sum(row["results"][k][1] for row in training) for k in ROUTES}
    incremental = comparison("round1", "round2")

    def acceptable(result):
        return result["passes_cost_test"] and not result["regressions"]

    return dict(
        retained_snapshot=select_snapshot(
            {"baseline": acceptable(groups["round1"])},
            {"baseline": acceptable(groups["round2"]), "round1": acceptable(incremental)},
        ),
        groups=groups,
        training_tokens=training_tokens,
        actual_evaluation_tokens=sum(groups[k]["tokens"] for k in ROUTES)
        if all(groups[k]["tokens"] for k in ROUTES)
        else None,
        tasks=dict(zip(ids, samples, strict=True)),
        vs_round1=incremental,
        vs_compact=comparison("compact", "round2"),
        vs_previous=comparison("reproduce_first", "round2"),
        release_eligible=False,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    print(json.dumps(report(parser.parse_args().directory), indent=2))
