"""Replay the preregistered checks without a model, GPU, network or source datasets."""

from __future__ import annotations

import json
from collections import Counter
from statistics import median
from typing import Any

from scripts.unseen_domains import DOMAINS, ROOT, digest, score


def run(name: str) -> dict[str, Any]:
    return json.loads((ROOT / (name + ".json")).read_bytes())


def pairs(prefix: str = "") -> list[tuple[dict[str, Any], dict[str, Any]]]:
    records = []
    original = []
    for part in range(1, 5 if prefix == "final-" else 9):
        cold, learned = (run(f"{prefix}{arm}{part}") for arm in ("cold", "learned"))
        for x, y in zip(cold["rows"], learned["rows"], strict=True):
            keys = ("domain", "source", "prompt", "first", "last", "x", "y", "pick", "limit")
            if any(x[k] != y[k] for k in keys):
                raise ValueError("unpaired samples")
            original.append({k: x[k] for k in keys})
            for row in (x, y):
                checks = score(row, row["answer"])
                if checks != row["checks"] or row["passed"] != (
                    row["status"] == "completed" and all(checks.values())
                ):
                    raise ValueError("changed score")
                events = row["review"].get("inference", [])
                if len(events) != row["calls"] or any(
                    m["cache_n"] or m["predicted_n"] <= 0 for m in events
                ):
                    raise ValueError("missing or cached inference")
            records.append((x, y))
    filename = (prefix.rstrip("-") or "manifest") + ".sha256"
    if digest(original) != (ROOT / filename).read_text().strip():
        raise ValueError("changed sample or order")
    return records


def main() -> None:
    for prefix in ("old", "fast"):
        tests = [run(prefix + str(n)) for n in (1, 2, 3)]
        rows = [x for d in tests for x in d["rows"]]
        print(
            prefix,
            "seconds",
            median(d["seconds"] for d in tests),
            "p95_ms",
            median(d["p95_ms"] for d in tests),
            "passed",
            sum(r["ok"] for r in rows),
            "calls",
            sum(r["calls"] for r in rows),
        )
    for label, slots in (("wide", (1, 8, 16, 32)), ("large", (1, 8, 64))):
        print(label, {n: run(f"{label}{n}")["seconds"] for n in slots})
    for prefix in ("", "reserve-", "final-"):
        print(prefix or "first")
        summarize(prefix)


def summarize(prefix: str) -> None:
    rows = pairs(prefix)
    domains = (*DOMAINS, "wind", "election") if prefix else DOMAINS
    if prefix == "final-":
        domains = ("gapminder", "tips", "carshare", "iris")
    for domain in (*domains, "all"):
        group = [(x, y) for x, y in rows if domain in (x["domain"], "all")]
        print(
            domain,
            len(group),
            "passed",
            sum(x["passed"] for x, _ in group),
            sum(y["passed"] for _, y in group),
            "wins",
            sum(not x["passed"] and y["passed"] for x, y in group),
            "losses",
            sum(x["passed"] and not y["passed"] for x, y in group),
        )
    for arm, group in zip(("cold", "learned"), zip(*rows, strict=True), strict=True):
        print(
            arm,
            "states",
            dict(Counter(r["status"] for r in group)),
            "failed checks",
            dict(Counter(k for r in group for k, v in r["checks"].items() if not v)),
            "calls",
            sum(r["calls"] for r in group),
            "prior repairs",
            sum(bool(r["review"].get("transfer", {}).get("repairs", [0])[0]) for r in group),
            "computed comparisons",
            sum(bool(r["review"].get("compared")) for r in group),
        )


if __name__ == "__main__":
    main()
