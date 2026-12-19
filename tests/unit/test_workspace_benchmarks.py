"""Offline cross-checks. Never turn machine-dependent latency into a CI threshold."""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median
from typing import Any

from scripts.workspace_latency import workloads

ROOT = Path("docs/quality/evolution/general")


def read(name: str) -> dict[str, Any]:
    return json.loads((ROOT / f"{name}.json").read_bytes())


def test_real_turn_pairs_and_times() -> None:
    seen: set[tuple[str, str]] = set()
    for name in ("latency", "recheck"):
        data = read(name)
        suites = workloads(name == "recheck")
        for stage in ("before", "teach", "after"):
            metric = data[stage]
            rows = metric["rows"]
            assert metric["count"] == len(rows)
            assert metric["median_ms"] == round(median(row["ms"] for row in rows), 2)
            assert metric["correct"] == sum(row["correct"] for row in rows)
            prompts = [
                (task, x, y)
                for task, items in suites.items()
                for x, y in (items[:3] if stage == "teach" else items[3:])
            ]
            for row, (task, x, y) in zip(rows, prompts, strict=True):
                assert row["task"] == task and row["expected"] == y
                assert row["correct"] == (row["status"] == "completed" and row["answer"] == y)
                if stage == "before":
                    assert row["examples"] == 0
                    assert (task, x) not in seen
                    seen.add((task, x))
                elif stage == "teach":
                    assert (task, x) not in seen
                else:
                    assert row["examples"] == 3 and row["state"] == "applied"
        assert data["after"]["correct"] >= data["before"]["correct"]
    for row in read("index").values():
        for path, times in row["samples_ms"].items():
            assert len(times) == row["matched"]
            assert row["median_ms"][path] == median(times)
            assert row["total_ms"][path] == round(sum(times), 3)


def test_new_workspace_scores_and_repairs() -> None:
    for row in read("routes").values():
        pairs = row["pairs"]
        assert row["scored"] == len(pairs)
        assert row["cold"] == sum(a == y for _, y, a, _ in pairs)
        assert row["learned"] == sum(b == y for _, y, _, b in pairs)
        assert row["lost"] == sum(a == y != b for _, y, a, b in pairs)
        assert row["gained"] == sum(a != y == b for _, y, a, b in pairs)
    result = read("releases")
    old = ROOT.parent / "migrations" / "checked"
    assert result["image"] == json.loads((old / "plan.json").read_bytes())["image"]
    records = {r["case"]: r for r in result["records"]}
    assert len(records) == 30
    for path in old.glob("case-*.json"):
        prior = next(r for r in json.loads(path.read_bytes()) if r["arm"] == "learned")
        current = records[prior["case"]]
        assert (current["previous"], current["source"], current["original"]) == (
            prior["outcome"],
            prior["source"],
            prior["original"],
        )
        if current["outcome"] == "already_passed":
            assert current["candidate"] == current["source"]
            continue
        end = current["attempts"][-1]
        assert current["outcome"] == end["outcome"] == "verified"
        assert end["candidate"] == current["candidate"] != current["source"]
        assert end["result"] == dict.fromkeys(("load", "use", "boundary"), "passed")


def test_bounded_edit_search_outcomes() -> None:
    data = read("edits")
    assert len(data["held"]) == 60 and len(data["training"]) == 42
    for key in ("id", "source"):
        assert {r[key] for r in data["held"]}.isdisjoint({r[key] for r in data["training"]})
    for arm in ("cold", "learned"):
        count = 0
        for case in data["held"]:
            order = case[arm]["order"]
            status = case["status"]
            assert len(order) <= data["limit"] == 6
            valid = status["original/test"] not in ("passed", "TimeoutError")
            found = next(
                (
                    n
                    for n in order
                    if valid and status[n + "/test"] == status[n + "/example_test"] == "passed"
                ),
                None,
            )
            assert case[arm]["verified"] == found
            count += bool(found)
        assert count == data["counts"][arm]["verified"]
    first, teacher, last, *_ = json.loads((ROOT / "workspace-code.json").read_bytes())
    assert first["project"] == last["project"] != teacher["project"]
    assert first["report"]["source"] == last["report"]["source"]
    assert first["status"] == "failed" and teacher["saved"]
    assert last["report"]["attempts"][-1]["origin"] == "learned-edit"
    assert last["report"]["outcome"] == "verified"
