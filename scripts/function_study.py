"""Pair proposals on public examples in Docker. Reveal full checks only for scoring."""

from __future__ import annotations

import argparse
import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from forgeflow.evaluation.migration_checks import check_sources
from forgeflow.evaluation.repair import digest
from forgeflow.experience.edit_search import candidates
from forgeflow.experience.strategy import rank, record
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.function_repair import local_model, propose
from scripts.adaptive_study import split
from scripts.edit_study import TIMEBOX
from scripts.migration_agent import MODEL, pin_image
from scripts.repair_continual import SHA

OPTIONS = ("minimal", "rewrite")


def measure(row: dict[str, Any], image: str) -> dict[str, Any]:
    src = (row["prompt"] + row["buggy_solution"] + "\n").encode()
    files = {"subject.py": src}

    def check(variants: dict[str, bytes], suite: str) -> dict[str, str]:
        return check_sources(
            {k + ".py": v for k, v in variants.items()},
            {
                k: TIMEBOX + f"from {k} import *\n" + row["test_setup"] + "\n" + row[suite]
                for k in variants
            },
            image,
        )

    case = dict(id=row["task_id"], source=digest(src))
    fail = check({"original": src}, "example_test")["original"]
    variants = {"original": src}
    costs = {}
    if fail and not fail.startswith("TimeoutError"):
        for name in OPTIONS:
            tree, cost = propose(files, {"public": fail}, name, local_model)
            costs[name] = cost
            if tree:
                variants[name] = tree["subject.py"]
        for i, edit in enumerate(candidates(files, {})):
            variants["edit" + str(i)] = edit.data
    public = check(variants, "example_test")
    valid = [k for k in variants if k != "original" and not public[k]]
    # No score from the full suite is passed to generation, memory or selection.
    hidden = check({k: variants[k] for k in ["original", *valid]}, "test")
    return dict(
        **case,
        tokens=costs,
        hashes={k: digest(v) for k, v in variants.items()},
        public=valid,
        original=fail.split(":")[0],
        full={k: (v.split(":")[0] or "passed") for k, v in hidden.items()},
    )


def main() -> None:
    import pyarrow.parquet as pq

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image", default="forgeflow-linux-test:1214")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    data = Path(".pytest_cache/humanevalpack.parquet")
    if digest(data.read_bytes()) != SHA:
        raise ValueError("wrong dataset")
    rows = pq.read_table(
        data,
        columns=[
            "task_id",
            "entry_point",
            "prompt",
            "buggy_solution",
            "example_test",
            "test_setup",
            "test",
        ],
    ).to_pylist()
    image = pin_image(args.image)
    results = []
    with tempfile.TemporaryDirectory() as temp, ThreadPoolExecutor(2) as pool:
        book = Notebook(Path(temp), "study", "offline")
        for item in pool.map(lambda i: measure(rows[i], image), split(rows)):
            order, n = rank(book, "function", item["source"], OPTIONS)
            public = item["public"]
            edits = [k for k in public if k.startswith("edit")]

            def choose(names: list[str], case: dict[str, Any] = item) -> dict[str, Any]:
                selected = next((name for name in names if name in case["public"]), None)
                return dict(
                    selected=selected,
                    ok=bool(
                        selected
                        and case["full"]["original"] not in ("passed", "TimeoutError")
                        and case["full"][selected] == "passed"
                    ),
                )

            item.update(
                history=n,
                order=order,
                old=choose(edits),
                fixed=choose([*OPTIONS, *edits]),
                adaptive=choose(order + edits),
            )
            trials = {}
            for name in order:
                if name in item["tokens"]:
                    trials[name] = name in public
                    if trials[name]:
                        break
            record(book, "function", item["source"], item["id"], trials)
            results.append(item)
            totals = {k: sum(r[k]["ok"] for r in results) for k in ("old", "fixed", "adaptive")}
            print(len(results), item["id"], totals, flush=True)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_bytes(
                (
                    json.dumps(
                        dict(image=image, model=MODEL, sha=SHA, totals=totals, rows=results),
                        indent=2,
                    )
                    + "\n"
                ).encode()
            )


if __name__ == "__main__":
    main()
