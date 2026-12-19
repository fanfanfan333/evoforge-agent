"""Same database, prompts and code. Compare rebuilding the feature index with versioned reuse."""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

from forgeflow.experience.reader_cache import indexed_reader
from forgeflow.experience.workspace_examples import Notebook
from scripts.workspace_study import dataset, measure


def bench(cache: Path, root: Path, kind: str) -> dict[str, Any]:
    stats = measure(cache, root, Notebook(root, "study", "owner"), kind)
    test = dataset(cache, kind, "test")[0]
    times: dict[str, list[float]] = {"rebuild": [], "reuse": []}
    correct = 0
    for i, (_, body, target) in enumerate(test[:60]):
        predictions = []
        for mode in ["reuse", "rebuild"] if i % 2 else ["rebuild", "reuse"]:
            start = time.perf_counter_ns()
            book = Notebook(root, "study", "owner")
            reader = book.reader(kind) if mode == "rebuild" else indexed_reader(book, kind)
            predictions.append(reader.predict(body))
            times[mode].append(round((time.perf_counter_ns() - start) / 1e6, 4))
        if predictions[0] != predictions[1]:
            raise RuntimeError("Index changed an answer")
        correct += predictions[0] == target
    return dict(
        examples=stats["learned_examples"][-1],
        matched=len(times["reuse"]),
        correct=correct,
        median_ms={k: statistics.median(values) for k, values in times.items()},
        total_ms={k: round(sum(values), 3) for k, values in times.items()},
        samples_ms=times,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path(".pytest_cache/experience"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        report = {kind: bench(args.cache, Path(tmp), kind) for kind in ("ticket", "receipt")}
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.write_bytes((json.dumps(report, indent=2) + "\n").encode())
    for kind, stats in report.items():
        print(kind, stats["matched"], stats["median_ms"], stats["total_ms"])


if __name__ == "__main__":
    main()
