"""One-shot transfer on synthetic Python defects derived from disjoint MBPP splits."""

from __future__ import annotations

import argparse
import ast
import json
import random
import subprocess
import uuid
from pathlib import Path

from forgeflow.evaluation.repair import digest
from forgeflow.experience.operator_learning import GROUPS, induce, sites, suggest
from scripts.quix_evolution import freeze

DATA = {
    "train": "d95f8ad6d2fff08fe4826122d6e3e31f75716825d0c5c340d297aca5e9e0de0e",
    "test": "e9e9efa2c0d59ef5e55537a9d126b8f875d5ac010a8d75628d76824884e15850",
}
SEED = 20261218
ROOT = Path(__file__).resolve().parents[1]


def prepare(rows, seen: set[str]):
    output = []
    for row in rows:
        tests = row["test_list"]
        if len(tests) < 3 or row["test_imports"]:
            continue
        try:
            tree = ast.parse(row["code"])
        except SyntaxError:
            continue
        functions = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
        if len(functions) != 1:
            continue
        choices = list(sites(functions[0]))
        if not choices:
            continue
        clean = ast.unparse(tree)
        key = str(row["task_id"])
        fingerprint = digest(ast.dump(tree).encode())
        if fingerprint in seen:
            continue
        # The fault injector never consults learned preferences or chooses by test results.
        rng = random.Random(f"{SEED}/{key}")
        where = rng.choice(choices)
        family = next(g for g in GROUPS if where.op in g)
        where.set_op(rng.choice([k for k in family if k != where.op]))
        broken = ast.unparse(tree)
        if ast.dump(ast.parse(broken)) != ast.dump(tree):
            continue
        seen.add(fingerprint)
        output.append(
            dict(id=key, fingerprint=fingerprint, clean=clean, broken=broken, tests=tests)
        )
    return output


def tasks(data: Path):
    import pyarrow.parquet as pq

    seen: set[str] = set()
    out = {}
    for part, sha in DATA.items():
        path = data / ("mbpp-" + part + ".parquet")
        if digest(path.read_bytes()) != sha:
            raise ValueError("unexpected input file")
        out[part] = prepare(pq.read_table(path).to_pylist(), seen)
    ids = [c["id"] for split in out.values() for c in split]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate example")
    return out


DRIVER = r"""
import json,sys,subprocess
results=[]
for source,checks in json.load(sys.stdin):
    try:
        p=subprocess.run([sys.executable,"-I","-B","-c",source+"\n"+"\n".join(checks)],
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1.5)
        results.append("passed" if p.returncode==0 else "failed" if p.returncode==1 else "unknown")
    except subprocess.TimeoutExpired:
        results.append("timeout")
print(json.dumps(results))
"""


def sandbox(jobs, image):
    name = "ff-operator-" + uuid.uuid4().hex
    command = [
        "docker",
        "run",
        "--name",
        name,
        "--rm",
        "-i",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=512m",
        "--cpus=1",
        "--pids-limit=32",
        "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=32m,mode=1777",
        "-w",
        "/tmp",
        "--entrypoint=python",
        image,
        "-I",
        "-B",
        "-c",
        DRIVER,
    ]
    try:
        return json.loads(
            subprocess.check_output(command, input=json.dumps(jobs).encode(), timeout=300)
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        raise


def plan_for(dataset, image):
    return dict(
        seed=SEED,
        dataset=DATA,
        image=image,
        synthetic=True,
        release_eligible=False,
        objective="round2 vs no history, exact AST recovery, all eligible test tasks",
        threshold=dict(gain=0.05, lower_bound=0, resamples=10000),
        files={
            p: digest((ROOT / p).read_bytes())
            for p in ["forgeflow/experience/operator_learning.py", "scripts/operator_study.py"]
        },
        cases={
            part: [
                dict(
                    id=c["id"],
                    clean=c["fingerprint"],
                    broken=digest(c["broken"].encode()),
                    tests=digest(json.dumps(c["tests"]).encode()),
                )
                for c in cases
            ]
            for part, cases in dataset.items()
        },
    )


def run(dataset, image, root):
    training = dataset["train"]
    statuses = sandbox([(c[k], c["tests"]) for c in training for k in ("clean", "broken")], image)
    if len(statuses) != 2 * len(training):
        raise ValueError("incomplete validation")
    pairs = [
        (c["id"], c["broken"], c["clean"])
        for j, c in enumerate(training)
        if statuses[2 * j : 2 * j + 2] == ["passed", "failed"]
    ]
    states = [induce(pairs[:n]) for n in (0, len(pairs) // 2, len(pairs))]
    freeze(root / "training.json", dict(status=statuses, ids=[p[0] for p in pairs], states=states))
    jobs = []
    addresses = {}
    predictions = []
    for case in dataset["test"]:

        def index(code, case=case):
            key = (case["id"], code)
            if key not in addresses:
                addresses[key] = len(jobs)
                jobs.append((code, case["tests"]))
            return addresses[key]

        proposals = [suggest(case["broken"], state) for state in states]
        if not all(proposals):
            raise ValueError("no eligible edit")
        predictions.append(
            dict(
                id=case["id"],
                ast_hashes=[digest(ast.dump(ast.parse(p)).encode()) for p in proposals],
                indices=[index(c) for c in [case["clean"], case["broken"], *proposals]],
            )
        )
    freeze(root / "predictions.json", predictions)
    outcomes = sandbox(jobs, image)
    if len(outcomes) != len(jobs):
        raise ValueError("incomplete checks")
    freeze(root / "checks.json", outcomes)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--image", default="forgeflow-linux-test:1214")
    p.add_argument("--run", action="store_true")
    args = p.parse_args()
    dataset = tasks(args.data)
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "plan.json"
    plan = plan_for(dataset, image)
    if not args.run:
        freeze(path, plan)
        print(digest(path.read_bytes()), {k: len(v) for k, v in dataset.items()})
    elif json.loads(path.read_bytes()) != plan:
        raise ValueError("changed plan")
    else:
        run(dataset, image, args.output)


if __name__ == "__main__":
    main()
