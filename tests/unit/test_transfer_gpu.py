"""Isolation, rollback, measurement integrity and an independent replay of the paired comparisons."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from forgeflow.experience.record_pairs import detect, observe, support
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime.claim_checks import conflicts
from forgeflow.runtime.grounded import write
from scripts.report_transfer_gpu import pairs
from scripts.serve_parallel import command
from scripts.unseen_domains import DOMAINS, ROOT, digest, score

TITLE = "仅依据以下材料分【明细】【判断】【建议】，保留各项数据，判断段先写吞吐量更高的一方。"
SOURCE = "设备A吞吐量17件，误差2；设备B吞吐量9件，误差4。"


def test_dynamic_capacity(tmp_path: Path) -> None:
    file = tmp_path / "binary"
    file.touch()
    args = command(file, file, 11517, 16, 4096, "test", pool=16384)
    assert args[args.index("--ctx-size") + 1] == "16384"
    assert args[args.index("--kv-unified-per-slot") + 1] == "4096"
    assert "--no-cache-prompt" in args and "--no-cache-idle-slots" in args
    assert args[args.index("--cache-ram") + 1] == "0"
    assert "--kv-unified" not in command(file, file, 11517, 8, 2048, "test")
    for pool in (0, 4095, 8193):
        with pytest.raises(ValueError):
            command(file, file, 11517, 2, 4096, "test", pool=pool)


def test_compare_fields_and_bindings() -> None:
    pair = detect(TITLE, SOURCE)
    assert pair and pair.winner == "设备A"
    assert pair.reversed("设备B表现更好")
    assert not pair.missing(SOURCE)
    assert pair.missing(SOURCE.replace("17", "9").replace("9件，误差4", "17件，误差4"))
    assert not detect(TITLE, SOURCE + "；丙仍在测试")
    for changed in (
        SOURCE.replace("9件", "17件"),
        SOURCE.replace("9件", "9台"),
        SOURCE.replace("9件", "约9件"),
    ):
        unknown = detect(TITLE, changed)
        assert not unknown or not unknown.winner
    assert "scope" in conflicts("旧版测试通过。", "禁止对外发布。")
    assert "scope" not in conflicts("禁止发布。", "禁止对外发布。")


def test_excludes_identical_tasks_and_rolls_back(tmp_path: Path) -> None:
    book = Notebook(tmp_path, "alice", "home")
    for source in ("private-a", "private-a", "private-b"):
        observe(book, source, "run", applied=False, missed=True, valid=True)
    assert support(book, "private-a") == (0, 1)
    assert support(book, "other") == (2, 2)
    for other in (Notebook(tmp_path, "bob", "home"), Notebook(tmp_path, "alice", "outside")):
        assert support(other, "other") == (0, 0)
    for i in range(2):
        observe(book, str(i), "run", applied=True, missed=False, valid=False)
    assert support(book, "other")[0] == 0
    with closing(sqlite3.connect(book.path)) as db:
        assert all("private" not in r[0] for r in db.execute("SELECT data FROM samples"))


async def test_recheck_reconstructed_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = Notebook(tmp_path, "alice", "local")
    for source in ("source-x", "source-y"):
        observe(book, source, "run", applied=False, missed=True, valid=True)
    prompts = []

    async def generate(messages: list[Any]) -> SimpleNamespace:
        prompts.append(messages[0].content)
        return SimpleNamespace(content="【判断】设备B吞吐量更高。【建议】无法推断维护成本。")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    # Asking for an explanation keeps the comparison in the model's output.
    title = TITLE.rstrip("。") + "并解释原因，建议段说明是否可以判断维护成本较低。"
    _, review = await write(title + "\n" + SOURCE, book, "new", [])
    assert len(prompts) == 2 and all("设备A" in p and "第一句直接回应" not in p for p in prompts)
    assert review["issues"] and not any(review["strategies"].values())


async def test_live_write_learns_and_freezes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    book = Notebook(tmp_path, "alice", "local")
    replies = iter(
        ["【明细】漏项【判断】设备A较高【建议】复测", "【判断】设备A较高【建议】复测"] * 2
        + ["【判断】设备A较高【建议】复测"]
    )

    async def generate(messages: list[Any]) -> SimpleNamespace:
        return SimpleNamespace(content=next(replies))

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    monkeypatch.delenv("FF_WORKSPACE_FREEZE_BRIEFS", raising=False)
    for i in ("18", "19"):
        _, review = await write(TITLE + "\n" + SOURCE.replace("17", i), book, i, [])
        assert not review["issues"] and review["strategies"] == {"direct": False, "anchored": True}
    monkeypatch.setenv("FF_WORKSPACE_FREEZE_BRIEFS", "1")
    answer, review = await write(TITLE + "\n" + SOURCE, book, "new", [])
    assert SOURCE in answer and review["transfer"]["repairs"] == [2, 2]
    assert review["strategies"] == {"anchored": True}
    with closing(sqlite3.connect(book.path)) as db:
        assert db.execute("SELECT count(*) FROM samples WHERE run='new'").fetchone() == (0,)


def read(name: str) -> dict[str, Any]:
    return json.loads((ROOT / (name + ".json")).read_bytes())


def measured(row: dict[str, Any]) -> None:
    measures = (row.get("report") or row.get("review") or {}).get("inference", [])
    assert len(measures) == row["calls"]
    assert all(m["predicted_n"] > 0 and m["cache_n"] == 0 for m in measures)


def test_same_workload_and_no_cache() -> None:
    for p in (1, 2, 3):
        old, new = read(f"old{p}"), read(f"fast{p}")
        for run in old, new:
            assert run["first"] and run["mode"] == "extended" and run["clients"] == 8
            assert run["ok"] == sum(r["ok"] for r in run["rows"])
            assert len(run["rows"]) == len({r["prompt"] for r in run["rows"]}) == 18
            for r in run["rows"]:
                assert not r["reused"]
                measured(r)
                if r["kind"] != "stats":
                    assert r["calls"] > 0
                if r["kind"] == "repair":
                    assert r["report"]["attempts"][-1]["result"] == {
                        "example_test": "passed",
                        "test": "passed",
                    }
        for a, b in zip(old["rows"], new["rows"], strict=True):
            for field in ("prompt", "kind", "expected", "action"):
                assert a[field] == b[field]
            if a["kind"] == "repair":
                for field in ("image", "original", "source"):
                    assert a["report"][field] == b["report"][field]


@pytest.mark.parametrize(
    ("prefix", "slots", "size"), [("wide", (1, 8, 16, 32), 32), ("large", (1, 8, 64), 64)]
)
def test_fixed_generation(prefix: str, slots: tuple[int, ...], size: int) -> None:
    tokens: list[int] = []
    for n in slots:
        rows = read(prefix + str(n))["rows"]
        assert len(rows) == size
        for r in rows:
            t, u = r["timings"], r["usage"]
            assert t["cache_n"] == u["prompt_tokens_details"]["cached_tokens"] == 0
            assert t["predicted_n"] == u["completion_tokens"] == 80
            assert t["prompt_n"] == u["prompt_tokens"]
        lengths = [r["timings"]["prompt_n"] for r in rows]
        assert not tokens or tokens == lengths
        tokens = lengths


def test_replay_unseen_recordings() -> None:
    original = []
    practice = read("practice")["rows"]
    assert len(practice) == 12
    for row in practice:
        measured(row)
    for part in range(1, 9):
        cold, learned = [read(f"{arm}{part}") for arm in ("cold", "learned")]
        for group in (cold, learned):
            assert group["unseen"] and group["part"] == part and group["clients"] == 8
            assert len(group["rows"]) == 16
            assert group["passed"] == sum(r["passed"] for r in group["rows"])
            for row in group["rows"]:
                measured(row)
                assert score(row, row["answer"]) == row["checks"]
                assert row["passed"] == (
                    row["status"] == "completed" and all(row["checks"].values())
                )
        for x, y in zip(cold["rows"], learned["rows"], strict=True):
            fields = ("domain", "source", "prompt", "first", "last", "x", "y", "pick", "limit")
            original.append({field: x[field] for field in fields})
            assert original[-1] == {field: y[field] for field in fields}
            assert not x["review"].get("transfer", {}).get("applied")
    assert digest(original) == (ROOT / "manifest.sha256").read_text().strip()
    assert len({r["prompt"] for r in original + practice}) == 140
    for domain in DOMAINS:
        ids = [i for r in original if r["domain"] == domain for i in r["source"].split("/")[1:]]
        assert len(ids) == len(set(ids)) == 64


def test_disjoint_followup() -> None:
    seen = set()
    for prefix in ("", "reserve-", "final-"):
        data = pairs(prefix)
        assert len(data) == (64 if prefix == "final-" else 128)
        for x, y in data:
            domain, a, b = x["source"].split("/")
            for i in (a, b):
                assert (domain, i) not in seen
                seen.add((domain, i))
            assert not x["review"].get("transfer", {}).get("applied")
            for row in (x, y):
                if row["status"] == "completed":
                    assert row["calls"] > 0
    assert len(seen) == 640


async def test_comparison_keeps_model_responsible_for_question(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = Notebook(tmp_path, "alice", "service")
    for s in ("p1", "p2"):
        observe(book, s, s, applied=False, missed=True, valid=True)
    title = "仅根据以下材料写报告，分【明细】【比较】【分析】，保留记录。比较段先写吞吐量较低的设备，分析段说明能否预测设备寿命。"
    pair = detect(title, SOURCE)
    assert pair and pair.winner == "设备B"
    assert not pair.split_decision(
        title.replace("设备，", "设备并解释原因，"), ["明细", "比较", "分析"]
    )

    async def generate(messages: list[Any]) -> SimpleNamespace:
        assert "设备B的吞吐量较低" in messages[1].content
        assert "能否预测设备寿命" in messages[1].content
        return SimpleNamespace(content="不能预测设备寿命，缺少长期磨损数据。")

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    answer, review = await write(title + "\n" + SOURCE, book, "id", [])
    assert review["compared"] and not review["issues"]
    assert "【比较】设备B的吞吐量较低。" in answer and "长期磨损数据" in answer
