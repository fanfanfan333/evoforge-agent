"""Paired, bounded repair search using archived HumanEvalPack splits. Run only in Docker."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from forgeflow.evaluation.migration_checks import check_sources
from forgeflow.evaluation.repair import digest
from forgeflow.experience.edit_search import History, candidates
from scripts.adaptive_study import HISTORY, split
from scripts.migration_agent import pin_image
from scripts.repair_continual import SHA

LIMIT = 6
TIMEBOX = """import signal
def stop(*args):
    raise TimeoutError('test timeout')
signal.signal(signal.SIGALRM,stop)
signal.setitimer(signal.ITIMER_REAL,1.0)
"""


def measure(row: dict[str, Any], image: str, history: History) -> dict[str, Any]:
    src = (row["prompt"] + row["buggy_solution"] + "\n").encode()
    options = candidates({"subject.py": src}, {}, LIMIT)
    ranked = candidates({"subject.py": src}, history, LIMIT)
    files = {"original.py": src}
    actions = {}
    for edit in options + ranked:
        name = "p" + digest(edit.data)[:16]
        files[name + ".py"] = edit.data
        actions[name] = edit.action
    checks = {
        f"{key[:-3]}/{suite}": TIMEBOX
        + "from "
        + key[:-3]
        + " import *\n"
        + row["test_setup"]
        + "\n"
        + row[suite]
        for key in files
        for suite in ("test", "example_test")
    }
    observed = check_sources(files, checks, image)
    status = {k: ("passed" if not v else v.split(":")[0][:48]) for k, v in observed.items()}

    def arm(order: list[str]) -> dict[str, Any]:
        usable = status["original/test"] not in ("passed", "TimeoutError")
        selected = (
            next((name for name in order if status[name + "/example_test"] == "passed"), None)
            if usable and status["original/example_test"] not in ("passed", "TimeoutError")
            else None
        )
        checked = (
            next(
                (
                    name
                    for name in order
                    if status[name + "/test"] == "passed"
                    and status[name + "/example_test"] == "passed"
                ),
                None,
            )
            if usable
            else None
        )
        return dict(
            order=order,
            verified=checked,
            examples_only=bool(selected and status[selected + "/test"] == "passed"),
        )

    return dict(
        id=row["task_id"],
        source=digest(src),
        actions=actions,
        status=status,
        cold=arm(["p" + digest(x.data)[:16] for x in options]),
        learned=arm(["p" + digest(x.data)[:16] for x in ranked]),
    )


def main() -> None:
    import pyarrow.parquet as pq

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(".pytest_cache/humanevalpack.parquet"))
    parser.add_argument("--image", default="forgeflow-linux-test:1214")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if digest(args.data.read_bytes()) != SHA:
        raise ValueError("Unexpected dataset revision")
    data = pq.read_table(
        args.data,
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
    history: History = {}
    with ThreadPoolExecutor(3) as pool:

        def run(index: int) -> dict[str, Any]:
            return measure(data[index], image, history)

        training = list(pool.map(run, HISTORY))
        for row in training:
            if found := row["cold"]["verified"]:
                history[row["source"]] = row["actions"][found]
        print("verified training edits", len(history), flush=True)
        held = list(pool.map(run, split(data)))
    assert {r["source"] for r in held}.isdisjoint({r["source"] for r in training})
    counts = {
        arm: {
            metric: sum(bool(r[arm][metric]) for r in held)
            for metric in ("verified", "examples_only")
        }
        for arm in ("cold", "learned")
    }
    results = dict(
        dataset=SHA, image=image, limit=LIMIT, counts=counts, training=training, held=held
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes((json.dumps(results, indent=2) + "\n").encode())
    print(counts)


if __name__ == "__main__":
    main()
