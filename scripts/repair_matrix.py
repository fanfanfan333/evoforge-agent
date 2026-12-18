"""One-call A-F comparison on frozen, local development tasks. No learning writes."""

from __future__ import annotations

import argparse
import asyncio
import json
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
from scripts.quix_evolution import CONTENT, REVISION, freeze, prepare, snapshot
from scripts.repair_reference import BASE, run_agent
from scripts.run_evolution_benchmark import generate


def tasks(archive: Path, tmp: Path, django: Path):
    with zipfile.ZipFile(archive) as z:
        if z.comment.decode() != REVISION or sum(i.file_size for i in z.infolist()) > 16_000_000:
            raise ValueError("archive mismatch")
        parts = {
            k.split("/", 1)[1]: z.read(k)
            for k in sorted(z.namelist())
            if k.split("/", 1)[1].startswith(("json_testcases/", "python_programs/"))
        }
    if digest(b"".join(parts.values())) != CONTENT:
        raise ValueError("dataset mismatch")
    files = {
        Path(k).stem + ".py": parts["python_programs/" + Path(k).stem + ".py"]
        for k in parts
        if k.startswith("json_testcases/") and k.endswith(".json")
    }
    sha = snapshot(tmp, files)
    for file, source in files.items():
        name = Path(file).stem
        case, tests = prepare(name, source, parts[f"json_testcases/{name}.json"])
        case.update(sha=sha, files=[file], repository="jkoppel/QuixBugs")
        yield tmp, case, tests
    for repo, path in [
        (Path.cwd(), Path("examples/evolution/verdict.json")),
        (django, Path("examples/evolution/django/slug.json")),
    ]:
        case = json.loads(path.read_bytes())
        case.setdefault("repository", "fanfanfan333/forgeflow")
        yield repo, case, path.with_name(case["contract"]).read_bytes()


def fingerprint(case: dict[str, Any]) -> str:
    return digest(json.dumps(case, sort_keys=True).encode())


async def run(args: argparse.Namespace, tmp: Path):
    root = args.output
    root.mkdir(parents=True, exist_ok=True)
    image = subprocess.check_output(
        ["docker", "image", "inspect", args.image, "--format", "{{.Id}}"], text=True
    ).strip()
    suite = list(tasks(args.archive, tmp, args.django))
    ids = [c["instance_id"] for _, c, _ in suite]
    memory, step, route = RULES["test_failure"]
    guidance = {
        "C": [],
        "D": [memory],
        "E": [memory, step],
        "F": [memory, step, "Execution order: " + route],
    }
    freeze(
        root / "experiment.json",
        dict(
            ids=ids,
            image=image,
            model=args.model,
            variants="ABCDEF",
            purpose="development",
            release_eligible=False,
            seed=42,
            limit=1024,
            context=8192,
            calls=1,
            reference=BASE,
            guidance=guidance,
            contracts=[digest(t) for _, _, t in suite],
            manifests=[fingerprint(c) for _, c, _ in suite],
            dataset=CONTENT,
            scripts={
                p: digest(Path("scripts", p + ".py").read_bytes())
                for p in (
                    "repair_matrix",
                    "repair_reference",
                    "quix_evolution",
                    "run_evolution_benchmark",
                )
            },
        ),
    )
    rows = []
    pool = asyncio.Semaphore(2)

    async def one(i, repo, case, contract):
        async with pool:
            srcargs = (repo, case["sha"], case["files"], case["editable"])
            src = await asyncio.to_thread(materialize, *srcargs)
            baseline = root / f"{i:04d}-before.json"
            if not baseline.exists():
                freeze(baseline, await asyncio.to_thread(isolated_tests, src, contract, image))
            before = json.loads(baseline.read_bytes())
            targets = sorted(k for k, v in before.items() if v == "failed")
            order = list("ABCDEF")
            random.Random(42 + i).shuffle(order)
            for g in order:
                folder = root / f"{i:04d}-{g}"
                folder.mkdir(exist_ok=True)
                path = folder / "receipt.json"
                if not path.exists():
                    start = time.monotonic()
                    usage: dict[str, Any] = {}
                    patch = b""
                    after = {}
                    try:
                        if g in "AB":
                            patch, calls, status = await run_agent(
                                case, src, args.model, g, image, folder, single=True
                            )
                            if len(calls) > 1:
                                raise RuntimeError("call cap exceeded")
                            usage.update(
                                runner_error=status,
                                calls=len(calls),
                                input_tokens=calls[0]["input"] if calls else None,
                                output_tokens=calls[0]["output"] if calls else None,
                            )
                        else:
                            patch, usage = await asyncio.to_thread(
                                generate, src, case, args.model, guidance[g], 42, 1024
                            )
                            usage["calls"] = 1
                        if patch:
                            changed = await asyncio.to_thread(materialize, *srcargs, patch)
                            after = await asyncio.to_thread(
                                isolated_tests, changed, contract, image
                            )
                    except (ValueError, subprocess.SubprocessError, OSError, SyntaxError) as exc:
                        usage["error"] = type(exc).__name__
                    usage.update(seed=42, limit=1024)
                    row = dict(
                        **usage,
                        sha=case["sha"],
                        image=image,
                        model=args.model,
                        instance_id=ids[i],
                        purpose="evaluation_only",
                        before=before,
                        after=after,
                        targets=targets,
                        patch_hash=digest(patch),
                        manifest_hash=fingerprint(case),
                        contract_hash=digest(contract),
                        elapsed=round(time.monotonic() - start, 3),
                        outcome=adjudicate(before, after, targets) if patch else "unmeasured",
                    )
                    (folder / "patch.diff").write_bytes(patch)
                    freeze(path, row)
                row = json.loads(path.read_bytes())
                if (
                    row["manifest_hash"] != fingerprint(case)
                    or row["contract_hash"] != digest(contract)
                    or row["patch_hash"] != digest((folder / "patch.diff").read_bytes())
                    or row["before"] != before
                ):
                    raise ValueError("stale evidence")
                rows.append(dict(row, variant=g))
                print(
                    len(rows),
                    ids[i],
                    g,
                    row["outcome"],
                    row.get("error", row.get("runner_error", "")),
                    row["elapsed"],
                    flush=True,
                )

    await asyncio.gather(*(one(i, *t) for i, t in enumerate(suite)))
    rows.sort(key=lambda r: (r["instance_id"], r["variant"]))
    (root / "results.jsonl").write_bytes("".join(json.dumps(r) + "\n" for r in rows).encode())
    freeze(root / "report.json", {v: summarize(ids, rows, "C", v) for v in "ABDEF"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--django", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--image", default="forgeflow-codeplane:1.49.6")
    parser.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(run(parser.parse_args(), Path(tmp)))
