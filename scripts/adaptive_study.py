"""Freeze before scoring. One generation per distinct action and task, shared by equal routes."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import subprocess
import urllib.request
import zipfile
from pathlib import Path

from forgeflow.evaluation.repair import digest
from forgeflow.experience.adaptive_repair import ROUTES, features, route_for, train_policy
from scripts.adaptive_experiment import MODEL, check, rows, run_one, score
from scripts.quix_evolution import freeze
from scripts.repair_continual import HELD, SHA, TRAIN, split_case

HISTORY = TRAIN + HELD
# Conservative family exclusions against prior QuixBugs, HumanEval and duplicate variants.
EXCLUDE = {
    1,
    6,
    10,
    13,
    20,
    24,
    25,
    31,
    32,
    39,
    44,
    46,
    48,
    55,
    56,
    59,
    61,
    63,
    64,
    71,
    75,
    79,
    82,
    85,
    90,
    94,
    96,
    107,
    114,
    116,
    118,
    119,
    120,
    132,
    142,
    144,
    150,
    160,
    161,
}
ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/quality/evolution/continual/receipts.zip"


def split(data):
    seen = {data[i]["entry_point"] for i in HISTORY}
    pool = []
    for i, r in enumerate(data):
        if r["task_id"] != f"Python/{i}":
            raise ValueError("unexpected order")
        if i not in EXCLUDE and r["entry_point"] not in seen:
            pool.append(i)
            seen.add(r["entry_point"])
    return random.Random(20261218).sample(pool, 60)


def confirm(actual, expected):
    if actual != expected:
        raise ValueError("frozen study changed")


def usage(row):
    pair = [row["usage"].get(k) for k in ("input_tokens", "output_tokens")]
    return sum(pair) if all(type(n) is int and n > 0 for n in pair) else None


def history(data, output, image):
    if (
        digest(ARCHIVE.read_bytes())
        != "9968fbcf67429c7c4b23374be2edf9f39a9e8abae1bdfdb1f697c2224eec5fcd"
    ):
        raise ValueError("untrusted archive")
    training = []
    with zipfile.ZipFile(ARCHIVE) as z:
        prev = json.loads(z.read("plan.json"))
        confirm([prev["model"], prev["image"], prev["dataset"]], [MODEL, image, SHA])
        for i in HISTORY:
            old = ("train/" if i in TRAIN else "held/") + str(i) + "/"
            src, _, contract = split_case(data[i])
            folder = output / "train" / str(i)
            folder.mkdir(exist_ok=True, parents=True)
            before = json.loads(z.read(old + "before.json"))
            results = {}
            for k in ROUTES:
                entry = (
                    run_one(data[i], k, image, folder)
                    if k == "compact"
                    else json.loads(z.read(old + k + ".json"))
                )
                confirm([entry["sha"], entry["contract"]], [digest(src), digest(contract)])
                results[k] = [score(before, entry["after"]), usage(entry)]
            training.append(
                dict(
                    id=data[i]["task_id"],
                    purpose="training",
                    features=features(src.decode()),
                    results=results,
                )
            )
    return training


def plan_for(data, training, image, model_hash):
    chosen = split(data)
    ids = [data[i]["task_id"] for i in chosen]
    states = [train_policy(training[:n], set(ids)) for n in [0, len(TRAIN), len(HISTORY)]]
    assignments = []
    for i in chosen:
        src, _, _ = split_case(data[i])
        x = features(src.decode())
        assignments.append([route_for(s, x) for s in states])
    scripts = [
        "scripts/adaptive_experiment.py",
        "scripts/adaptive_study.py",
        "scripts/repair_continual.py",
        "forgeflow/experience/adaptive_repair.py",
        "scripts/run_evolution_benchmark.py",
        "forgeflow/evaluation/repair.py",
    ]
    return dict(
        ids=ids,
        indices=chosen,
        features=[features(split_case(data[i])[0].decode()) for i in chosen],
        routes=assignments,
        states=states,
        dataset=SHA,
        seed=42,
        calls=1,
        limit=1024,
        context=8192,
        model=MODEL,
        model_hash=model_hash,
        image=image,
        excluded=sorted(EXCLUDE),
        release_eligible=False,
        hashes={p: digest((ROOT / p).read_bytes()) for p in scripts},
        primary=dict(
            comparison="round2 vs baseline",
            minimum_quality_ci=-0.02,
            minimum_token_saving=0.15,
            paired_bootstrap=10000,
            seed=20261218,
            require_full_measurement=True,
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--image", default="forgeflow-linux-test:1214")
    args = parser.parse_args()
    data = rows(args.dataset)
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()

    def model_hash():
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=10) as response:
            return next(m["digest"] for m in json.load(response)["models"] if m["name"] == MODEL)

    root = args.output
    training = history(data, root, image)
    freeze(root / "training.json", training)
    plan = plan_for(data, training, image, model_hash())
    file = root / "plan.json"
    if not args.run:
        freeze(file, plan)
        print(digest(file.read_bytes()))
        return
    confirm(json.loads(file.read_bytes()), plan)

    def measure(i):
        folder = root / "evaluation" / str(i)
        folder.mkdir(exist_ok=True, parents=True)
        src, _, contract = split_case(data[i])
        baseline = folder / "before.json"
        if not baseline.exists():
            freeze(baseline, check(src, contract, image))
        order = list(ROUTES)
        random.Random(42 + i).shuffle(order)
        for route in order:
            run_one(data[i], route, image, folder)
        print("completed", i, flush=True)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(measure, plan["indices"]))
    confirm(plan_for(data, training, image, model_hash()), plan)
    freeze(
        root / "complete.json",
        dict(plan_hash=digest(file.read_bytes()), count=len(plan["indices"])),
    )


if __name__ == "__main__":
    main()
