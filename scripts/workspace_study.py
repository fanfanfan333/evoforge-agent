"""Frozen, paired workspace evaluation. Only normalized decisions and hashes are exported."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from forgeflow.experience.ticket_categories import CATEGORIES
from forgeflow.experience.workspace_examples import Notebook, Reader, amount, key

BANK = "1846984189f2bc0ac51c6fc3a600fa9e1714e0c6"
CORD = "7f0115a4b758a71d6473b8d085751692da2fef98"
SHARDS = [
    "train-00000-of-00004-b4aaeceff1d90ecb",
    "train-00001-of-00004-7dbbe248962764c5",
    "train-00002-of-00004-688fe1305a55e5cc",
    "train-00003-of-00004-2d0cd200555ed7fd",
    "test-00000-of-00001-9c204eb3f4e11791",
    "validation-00000-of-00001-cc3c5779fe22e8ca",
]
Case = tuple[int, str, str]


def fetch(path: Path, source: str) -> None:
    if path.exists():
        return
    temp = path.with_suffix(".part")
    with (
        urllib.request.urlopen(
            "https://huggingface.co/datasets/" + source, timeout=180
        ) as response,
        temp.open("wb") as stream,
    ):
        shutil.copyfileobj(response, stream)
    temp.replace(path)


def dataset(root: Path, kind: str, split: str) -> tuple[list[Case], int]:
    import pyarrow.parquet as pq

    if kind == "ticket":
        file = root / (split + ".parquet")
        fetch(file, f"PolyAI/banking77/resolve/{BANK}/data/{split}-00000-of-00001.parquet")
        schema = json.loads(pq.read_schema(file).metadata[b"huggingface"])
        if tuple(schema["info"]["features"]["label"]["names"]) != tuple(CATEGORIES):
            raise ValueError("Unexpected label schema")
        items = pq.read_table(file).to_pylist()
        return [(i, row["text"], CATEGORIES[row["label"]]) for i, row in enumerate(items)], len(
            items
        )
    lines: list[str] = []
    for shard in SHARDS:
        if shard.startswith(split):
            file = root / (shard + ".parquet")
            column = file.with_suffix(".parquet.json")
            if not column.exists():
                fetch(file, f"naver-clova-ix/cord-v2/resolve/{CORD}/data/{file.name}")
                column.write_bytes(
                    json.dumps(
                        pq.read_table(file, columns=["ground_truth"])["ground_truth"].to_pylist()
                    ).encode()
                )
            lines.extend(json.loads(column.read_bytes()))
    cases = []
    for i, encoded in enumerate(lines):
        record = json.loads(encoded)
        total = record["gt_parse"].get("total", {})
        price = total.get("total_price") if isinstance(total, dict) else None
        if not isinstance(price, str):
            continue
        try:
            label = amount(price)
        except ValueError:
            continue
        body = "\n".join(
            " ".join(w["text"] for w in line["words"]) for line in record["valid_line"]
        )
        cases.append((i, body, label))
    return cases, len(lines)


def fingerprint(text: str) -> str:
    return key(" ".join(text.lower().split()))


def measure(root: Path, out: Path, book: Notebook, kind: str) -> dict[str, Any]:
    test, total = dataset(root, kind, "test")
    train, size = dataset(root, kind, "train")
    held = {fingerprint(text) for _, text, _ in test}
    validation: list[Case] = []
    if kind == "receipt":
        validation, validation_total = dataset(root, kind, "validation")
        validation = [case for case in validation if fingerprint(case[1]) not in held]
        held.update(fingerprint(text) for _, text, _ in validation)
    seen: set[str] = set()
    examples = []
    counts: Counter[str] = Counter()
    for index, text, label in train:
        fp = fingerprint(text)
        if fp in held or fp in seen:
            continue
        seen.add(fp)
        if kind == "ticket" and counts[label] >= 32:
            validation.append((index, text, label))
            continue
        counts[label] += 1
        examples.append((index, text, label))
    if kind == "ticket":
        validation_total = len(validation)
    assert not {fingerprint(text) for _, text, _ in examples}.intersection(
        held | {fingerprint(text) for _, text, _ in validation}
    )
    stages = [book.reader(kind)]
    trained = []
    rejected = []
    for i, (index, text, label) in enumerate(examples, 1):
        try:
            book.feedback(kind, text, str(index), label)
            trained.append((index, fingerprint(text), label))
        except ValueError:
            rejected.append(index)
        if i in (len(examples) // 4, len(examples)):
            stages.append(book.reader(kind))
    return dict(
        train_rows=size,
        train_eligible=len(train),
        rejected=rejected,
        feedback_sha256=key(json.dumps(trained)),
        learned_examples=[reader.count for reader in stages],
        test=score(out, kind, test, total, stages),
        recheck=score(out, kind + "_recheck", validation, validation_total, stages),
    )


def score(
    out: Path, kind: str, test: list[Case], total: int, stages: list[Reader]
) -> dict[str, Any]:
    decisions = [
        (index, fingerprint(text), expected, *(reader.predict(text) for reader in stages))
        for index, text, expected in test
    ]
    with (out / (kind + ".csv")).open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["test_index", "input_sha256", "expected", "cold", "quarter", "learned"])
        writer.writerows(decisions)
    return dict(
        test_rows=total,
        scored=len(test),
        distinct_inputs=len({row[1] for row in decisions}),
        train_test_overlap=0,
        correct=[sum(row[i] == row[2] for row in decisions) for i in (3, 4, 5)],
        gained=sum(a != y == b for _, _, y, a, _, b in decisions),
        lost=sum(a == y != b for _, _, y, a, _, b in decisions),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path(".pytest_cache/experience"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = dict(Banking77=BANK, CORD=CORD)
    with tempfile.TemporaryDirectory() as tmp:
        book = Notebook(Path(tmp), "isolated", "study")
        for kind in ("ticket", "receipt"):
            report[kind] = measure(args.cache, args.out, book, kind)
            print(kind, report[kind], flush=True)
    report["sha256"] = {
        p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for p in (
            Path(__file__),
            Path("forgeflow/experience/workspace_examples.py"),
            Path("forgeflow/experience/ticket_categories.py"),
            args.out / "ticket.csv",
            args.out / "receipt.csv",
            args.out / "ticket_recheck.csv",
            args.out / "receipt_recheck.csv",
        )
    }
    (args.out / "report.json").write_bytes((json.dumps(report, indent=2) + "\n").encode())


if __name__ == "__main__":
    main()
