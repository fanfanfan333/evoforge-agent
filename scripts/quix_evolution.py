"""Frozen external QuixBugs transfer check. No reference implementations or learning writes."""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import random
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from forgeflow.evaluation.experiments import summarize
from forgeflow.evaluation.repair import adjudicate, digest, isolated_tests, materialize
from forgeflow.experience.outcome_labels import RULES
from scripts.run_evolution_benchmark import generate

REVISION = "4257f44b0ff1181dedaedee6a447e133219fcebf"
CONTENT = "06e8cef574488bfef4a5b48c3b5e4f4535660adedbb529d3c505f43533c478c8"


def prepare(name: str, src: bytes, examples: bytes) -> tuple[dict[str, Any], bytes]:
    if not name.isidentifier():
        raise ValueError("invalid module")
    desc = "\n".join(
        n.value.value
        for n in ast.parse(src).body
        if isinstance(n, ast.Expr)
        and isinstance(n.value, ast.Constant)
        and isinstance(n.value.value, str)
    )
    case = dict(
        instance_id="quix-" + name,
        symbol=name,
        editable=[name + ".py"],
        issue="Repair the algorithm. Preserve the documented API. " + desc,
    )
    checks = [
        "import signal, json, types",
        f"from {name} import {name}",
        "def expired(*_): raise TimeoutError()",
    ]
    for i, line in enumerate(examples.splitlines()):
        if not line.strip():
            continue
        args, expected = json.loads(line)
        checks.append(f"""
def test_{i}():
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, .4)
    try:
        value = {name}(*{args!r})
        if isinstance(value, types.GeneratorType):
            value = list(value)
        assert json.loads(json.dumps(value)) == {expected!r}
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
""")
    return case, "\n".join(checks).encode()


def freeze(path: Path, data: dict[str, Any]) -> None:
    if path.exists():
        if json.loads(path.read_bytes()) != data:
            raise ValueError("frozen experiment changed")
    else:
        path.write_text(json.dumps(data, indent=2), encoding="utf8")


def snapshot(repo: Path, sources: dict[str, bytes]) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Benchmark",
        "GIT_AUTHOR_EMAIL": "fixture@localhost",
        "GIT_COMMITTER_NAME": "Benchmark",
        "GIT_COMMITTER_EMAIL": "fixture@localhost",
        "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
        "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    }

    def git(*args: str) -> str:
        return (
            subprocess.check_output(["git", "-c", "core.autocrlf=false", *args], cwd=repo, env=env)
            .decode()
            .strip()
        )

    git("init", "--quiet", "--object-format=sha1")
    for name, data in sources.items():
        (repo / name).write_bytes(data)
    git("add", "--", "*.py")
    return git("commit-tree", git("write-tree"), "-m", REVISION)


def run(args: argparse.Namespace, repo: Path) -> None:
    z = zipfile.ZipFile(io.BytesIO(args.archive.read_bytes()))
    if z.comment.decode() != REVISION or sum(i.file_size for i in z.infolist()) > 16_000_000:
        raise ValueError("wrong archive")
    parts = {
        k.split("/", 1)[1]: z.read(k)
        for k in sorted(z.namelist())
        if k.split("/", 1)[1].startswith(("json_testcases/", "python_programs/"))
    }
    if digest(b"".join(parts.values())) != CONTENT:
        raise ValueError("benchmark content changed")
    names = [Path(k).stem for k in parts if k.endswith(".json") and k.startswith("json_testcases/")]
    sources = {k + ".py": parts["python_programs/" + k + ".py"] for k in names}
    sha = snapshot(repo, sources)
    root = args.output
    root.mkdir(exist_ok=True, parents=True)
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    memory, step, route = RULES["test_failure"]
    guidance = {
        "C": [],
        "D": [memory],
        "E": [memory, step],
        "F": [memory, step, "Execution order: " + route],
    }
    ids = ["quix-" + n for n in names]
    freeze(
        root / "experiment.json",
        dict(
            ids=ids,
            sha=sha,
            revision=REVISION,
            dataset=CONTENT,
            image=image,
            variants="CDEF",
            model=args.model,
            seed=42,
            limit=1024,
            guidance=guidance,
            runner=digest(Path(__file__).read_bytes()),
            generator=digest(Path(__file__).with_name("run_evolution_benchmark.py").read_bytes()),
            purpose="development",
            release_eligible=False,
            attempts=1,
        ),
    )
    rows = []
    for i, name in enumerate(names):
        file = name + ".py"
        case, contract = prepare(name, sources[file], parts["json_testcases/" + name + ".json"])
        baseline = root / f"{i:04d}-before.json"
        inputs = (repo, sha, [file], [file])
        src = materialize(*inputs)
        if not baseline.exists():
            freeze(baseline, isolated_tests(src, contract, image))
        before = json.loads(baseline.read_bytes())
        targets = sorted(k for k, v in before.items() if v == "failed")
        order = list(guidance)
        random.Random(42 + i).shuffle(order)
        for group in order:
            out = root / f"{i:04d}-{group}"
            out.mkdir(exist_ok=True)
            receipt = out / "receipt.json"
            if not receipt.exists():
                start = time.monotonic()
                patch, usage = generate(src, case, args.model, guidance[group], limit=1024)
                after = {}
                if patch:
                    try:
                        after = isolated_tests(materialize(*inputs, patch), contract, image)
                    except (ValueError, subprocess.SubprocessError) as exc:
                        usage["error"] = type(exc).__name__
                (out / "patch.diff").write_bytes(patch)
                row = dict(
                    **usage,
                    sha=sha,
                    image=image,
                    model=args.model,
                    before=before,
                    after=after,
                    targets=targets,
                    instance_id=ids[i],
                    purpose="evaluation_only",
                    patch_hash=digest(patch),
                    contract_hash=digest(contract),
                    guidance_hash=digest(json.dumps(guidance[group]).encode()),
                    manifest_hash=digest(json.dumps(case).encode()),
                    elapsed=round(time.monotonic() - start, 3),
                    outcome=adjudicate(before, after, targets),
                )
                freeze(receipt, row)
            row = json.loads(receipt.read_bytes())
            if (
                row["patch_hash"] != digest((out / "patch.diff").read_bytes())
                or row["before"] != before
            ):
                raise ValueError("corrupted resume data")
            rows.append(dict(row, variant=group))
        (root / "results.jsonl").write_bytes("".join(json.dumps(r) + "\n" for r in rows).encode())
        print(i + 1, name, [(r["variant"], r["outcome"]) for r in rows[-4:]], flush=True)
    report = {g: summarize(ids, rows, "C", g) for g in "DEF"}
    (root / "report.json").write_bytes(json.dumps(report, indent=2).encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    with tempfile.TemporaryDirectory() as folder:
        run(parser.parse_args(), Path(folder))
