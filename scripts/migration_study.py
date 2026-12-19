"""Pinned public releases. No package installation or execution on the host."""

from __future__ import annotations

import argparse
import collections.abc
import io
import json
import random
import tarfile
import time
import urllib.request
import zipfile
from functools import partial
from pathlib import Path
from typing import Any

from forgeflow.evaluation.migration_checks import check_sources, probe_symbols
from forgeflow.evaluation.repair import digest
from forgeflow.runtime.migration import solve
from forgeflow.skills.import_migration import Failure, Library, Move
from scripts.migration_agent import MODEL, export, ollama, pin_image, propose


def package(source: dict[str, str], cache: Path) -> dict[str, bytes]:
    url = source["url"]
    name = url.split("/")[-1]
    if (
        not url.startswith("https://files.pythonhosted.org/packages/")
        or "\\" in name
        or name in (".", "..")
    ):
        raise ValueError("unexpected download")
    path = cache / name
    if not path.exists():
        with urllib.request.urlopen(url, timeout=60) as resp:
            raw = resp.read(8_000_000)
    else:
        raw = path.read_bytes()
    if digest(raw) != source["sha256"]:
        raise ValueError("release digest mismatch")
    if not path.exists():
        cache.mkdir(exist_ok=True, parents=True)
        path.write_bytes(raw)
    root = source["prefix"]
    mod = source["module"]

    def include(k: str) -> bool:
        return (k.startswith(root + mod + "/") or k == root + mod + ".py") and k.endswith(".py")

    stream = io.BytesIO(raw)
    if zipfile.is_zipfile(stream):
        with zipfile.ZipFile(stream) as z:
            files = {k[len(root) :]: z.read(k) for k in z.namelist() if include(k)}
    else:
        files = {}
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r:*") as tar:
            for item in tar:
                if item.isfile() and include(item.name):
                    fp = tar.extractfile(item)
                    if fp is not None:
                        files[item.name[len(root) :]] = fp.read()
    if not files:
        raise ValueError("release layout mismatch")
    return files


def sources(case: dict[str, Any], cache: Path) -> tuple[dict[str, bytes], dict[str, bytes]]:
    primary, *deps = [package(s, cache) for s in case["inputs"]]
    return primary, {k: v for dep in deps for k, v in dep.items()}


CODE = [
    "scripts/migration_study.py",
    "scripts/migration_agent.py",
    "forgeflow/runtime/migration.py",
    "forgeflow/evaluation/migration_checks.py",
    "forgeflow/skills/import_migration.py",
    "forgeflow/evaluation/repair.py",
]
ARMS = ("cold", "learned", "manual")


def manual(issue: Failure, names: list[str]) -> tuple[Move | None, int]:
    if issue.module != "collections":
        return None, 0
    return Move(
        "collections", "collections.abc", tuple(x for x in names if x in collections.abc.__all__)
    ), 0


def save(path: Path, row: Any) -> None:
    with path.open("xb") as f:
        f.write(json.dumps(row, sort_keys=True, indent=2).encode())


def run(plan: dict[str, Any], cache: Path, out: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def attempt(case: dict[str, Any], arm: str, lib: Library) -> dict[str, Any]:
        files, deps = sources(case, cache)
        start = time.monotonic()

        def test(tree: dict[str, bytes]) -> dict[str, str]:
            return check_sources({**deps, **tree}, case["checks"], plan["image"])

        result = solve(
            files,
            test,
            manual if arm == "manual" else propose,
            lib,
            learn=arm == "train",
            limit=plan["attempts"],
            probe=None if arm == "manual" else partial(probe_symbols, image=plan["image"]),
        )
        row = dict(
            result.report,
            case=case["id"],
            arm=arm,
            elapsed_seconds=round(time.monotonic() - start, 3),
            changed=sorted(k for k, v in files.items() if result.files[k] != v),
        )
        if arm == "manual":
            row["manual_calls"] = row["calls"]
            row["calls"] = 0
            for edit in row["attempts"]:
                edit["origin"] = "manual"
        print(case["id"], arm, row["outcome"], row["calls"], row["tokens"], flush=True)
        return row

    lib = Library()
    training = []
    for i, c in enumerate(plan["train"]):
        training.append(attempt(c, "train", lib))
        if i == 0:
            export(lib, out / "first")
    export(lib, out / "learned")
    save(out / "training.json", training)
    snapshots = {arm: (out / arm / "history.json").read_text() for arm in ("first", "learned")}

    def evaluate(case: dict[str, Any]) -> list[dict[str, Any]]:
        order = list(ARMS)
        random.Random(str(plan["seed"]) + case["id"]).shuffle(order)
        rows = []
        for arm in order:
            snapshot = Library.from_json(snapshots[arm]) if arm in snapshots else Library()
            rows.append(attempt(case, arm, snapshot))
        return rows

    with ThreadPoolExecutor(max_workers=2) as pool:
        for i, rows in enumerate(pool.map(evaluate, plan["test"])):
            save(out / f"case-{i:02}.json", rows)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("suite", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--cache", type=Path, default=Path(".pytest_cache/legacy-release"))
    p.add_argument("--image", default="forgeflow-linux-test:1214")
    p.add_argument("--run", action="store_true")
    args = p.parse_args()
    supplied = json.loads(args.suite.read_bytes())
    cases = {k: supplied[k] for k in ("train", "test", "fresh") if k in supplied}
    names = [c["inputs"][0]["name"].lower() for c in cases["train"] + cases["test"]]
    if len(set(names)) != len(names) or not cases["train"] or not cases["test"]:
        raise ValueError("overlap or empty split")
    model = next(m for m in ollama("tags")["models"] if m["name"] == MODEL)
    plan = dict(
        **cases,
        model=MODEL,
        weights=model["digest"],
        image=pin_image(args.image),
        code={k: digest(Path(k).read_bytes()) for k in CODE},
        seed=42,
        attempts=2,
        arms=list(ARMS),
        release_eligible=False,
        objective="Preserve every cold success, reduce model calls on reproduced held-out failures. Include failures. Report manual control separately.",
    )
    path = args.out / "plan.json"
    if not args.run:
        args.out.mkdir(exist_ok=False, parents=True)
        save(path, plan)
        print("plan", digest(path.read_bytes()), len(cases["train"]), len(cases["test"]))
    elif plan != json.loads(path.read_bytes()):
        raise ValueError("inputs changed")
    else:
        run(plan, args.cache, args.out)


if __name__ == "__main__":
    main()
