from __future__ import annotations

import ast
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from forgeflow.experience.strategy import rank, record
from forgeflow.experience.workspace_examples import Notebook
from forgeflow.runtime import workspace_reuse
from forgeflow.runtime.function_repair import propose
from forgeflow.runtime.grounded import calculate, contract, quoted_evidence, violations
from forgeflow.runtime.verified_repairs import recover
from forgeflow.runtime.workspace_learning import version
from forgeflow.skills.import_migration import Library
from forgeflow.workspace.detail import sanitize_detail


def test_decimal_contract_is_exact_and_conservative() -> None:
    assert calculate("求下列数列的总和，只输出数字。\n-3.25 3.28") == "0.03"
    assert calculate("计算以下数据的中位数，只输出数字。\n5 1 8 6") == "5.5"
    assert calculate("计算以下数据的平均值，只输出数字。\n1 1 2") is None
    assert calculate("计算以下数据的总和，只输出数字。\n1 2 3 发送给同事") is None
    assert calculate("求以下数字的最大值，只输出数字。\n20元 30元") is None
    assert (
        calculate("求以下数字的和，只输出数字。\n1.00000000000000000001 -1")
        == "0.00000000000000000001"
    )
    assert calculate("求以下数字的和，只输出数字。\n1.000000000000000000001 -1") is None
    assert calculate("求以下数字的和，只输出数字。\n2 [REDACTED:credit_card]") is None


def test_open_contract_uses_arbitrary_headings_and_sources() -> None:
    text = (
        "仅依据以下材料给出【要点】【事实】【行动】，解释差值。\n上午到访 32 人，下午到访 39 人。"
    )
    quote = quoted_evidence(text)
    assert quote and "增加7人" in quote[1]
    answer = "【要点】客流增加【事实】" + quote[1] + "【行动】调整排班"
    assert not violations(text, answer)
    assert violations(text, answer + "翻了3倍")
    assert violations(text, answer.replace("【行动】", ""))
    assert not contract(text.replace("给出", "发送"))
    assert not contract(text.replace("【要点】", "【事实】"))


def test_personal_strategy_learns_from_distinct_runs_and_forgets(tmp_path: Path) -> None:
    options = ("first", "next")
    book = Notebook(tmp_path, "tenant", "me")
    with ThreadPoolExecutor(4) as pool:
        list(
            pool.map(
                lambda i: record(book, "brief", str(i), str(i), {"first": False, "next": True}),
                range(8),
            )
        )
    assert rank(book, "brief", "other", options) == (["next", "first"], 8)
    assert rank(book, "brief", "7", options)[1] == 7
    assert rank(Notebook(tmp_path, "other", "me"), "brief", "other", options)[1] == 0
    assert rank(book, "function", "other", options)[1] == 0
    book.forget_runs([str(i) for i in range(8)])
    assert rank(book, "brief", "other", options) == (["first", "next"], 0)


def test_model_body_changes_only_one_function_without_test_access() -> None:
    files = {
        "x.py": b"def f(x):\n    'contract'\n    return x\n\ndef g(y):\n    return y\n",
        "tests/test_f.py": b"def test_f(): assert PRIVATE_EXPECTATION",
    }

    def ask(prompt: str) -> tuple[str, int]:
        assert "PRIVATE_EXPECTATION" not in prompt
        return "def f(x):\n    return x.strip()", 10

    tree, cost = propose(files, {"check": "AssertionError: PRIVATE_EXPECTATION"}, "minimal", ask)
    assert tree and cost == 10
    assert ast.get_docstring(ast.parse(tree["x.py"]).body[0]) == "contract"  # type: ignore[arg-type]
    assert tree["x.py"].endswith(b"def g(y):\n    return y\n")
    for bad in (
        "def f(z): return z",
        "def f(x): return x\ng()",
        "def f(x): import os",
        "def f(x): return open(x)",
    ):

        def refuse(prompt: str, value: str = bad) -> tuple[str, int]:
            return value, 10

        assert propose(files, {"x": "AssertionError"}, "minimal", refuse) == (None, 10)


def test_parallel_edits_only_used_after_verified_model_attempts() -> None:
    files = {"x.py": b"def f(x): return x.sort(reverse=True)\n"}
    events = []

    def check(tree: dict[str, bytes]) -> dict[str, str]:
        events.append("check")
        return {"behavior": "" if b"sorted(x)" in tree["x.py"] else "AssertionError"}

    def suggest(prompt: str) -> tuple[str, int]:
        events.append("generate")
        return "def f(x): return x", 20

    def prefetch(trees: list[dict[str, bytes]]) -> None:
        events.append("ahead")
        assert all(tree != files for tree in trees)
        assert b"sorted(x, reverse=True)" in trees[0]["x.py"]

    def unused(*args: object):
        raise AssertionError

    result, _ = recover(
        files, check, unused, Library().to_json(), unused, suggest=suggest, prefetch=prefetch
    )
    assert events == ["check", "generate", "check", "ahead", "generate", "check", "check"]
    assert b"sorted(x)" in result.files["x.py"]


@pytest.mark.parametrize(("limit", "ahead"), [(4, 0), (64, 2)])
def test_parallel_checks_respect_budget_and_do_not_repeat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, limit: int, ahead: int
) -> None:
    from forgeflow.runtime.execution_budget import ExecutionBudget, current_budget
    from forgeflow.runtime.workspace_learning import migrate

    for key in (
        "LOCAL_BATCHING",
        "WORKSPACE_PIPELINE",
        "WORKSPACE_TIMINGS",
        "WORKSPACE_FUNCTION_REPAIR",
    ):
        monkeypatch.setenv("FF_" + key, "1")
    calls = []

    def check(tree: dict[str, bytes], checks: dict[str, str], image: str) -> dict[str, str]:
        calls.append(tree["x.py"])
        return {"test": "" if b"sorted(x)" in tree["x.py"] else "AssertionError"}

    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.can_overlap", lambda image: True)
    monkeypatch.setattr("forgeflow.evaluation.workspace_checks.check_sources", check)
    monkeypatch.setattr(
        "forgeflow.runtime.local_inference.complete",
        lambda prompt, inference: ("def f(x): return x", 20),
    )
    files = {"x.py": b"def f(x): return x.sort(reverse=True)\n"}
    budget = ExecutionBudget(tool_limit=limit)
    token = current_budget.set(budget)
    try:
        _, report, _ = migrate(
            tmp_path,
            Library().to_json(),
            "run",
            Notebook(tmp_path, "a", "b"),
            (files, {}, {"test": "contract"}, "image"),
        )
    finally:
        current_budget.reset(token)
    assert report["outcome"] == "verified"
    assert report["checks_ahead"] == ahead
    assert len(set(calls)) == len(calls) == budget.tool_calls == 4
    assert budget.model_calls == 2


def test_failed_patch_cannot_poison_success() -> None:
    files = {"x.py": b"def f(x): return x\n"}

    def verify(tree: dict[str, bytes]) -> dict[str, str]:
        return {
            "behavior": "AssertionError" if files == tree else "",
            "existing": "" if files == tree else "ValueError",
        }

    def unused(*args: object):
        raise AssertionError

    history = Library().to_json()
    result, updated = recover(
        files,
        verify,
        unused,
        history,
        unused,
        suggest=lambda prompt: ("def f(x): return x.strip()", 20),
    )
    assert result.files == files and updated == history
    assert result.report["attempts"][0]["outcome"] == "regression"
    assert not any(result.report["strategies"].values())


@pytest.mark.asyncio
async def test_replay_requires_live_owner_and_current_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = SimpleNamespace(tenant_id="t", user_id="a", role="admin")
    snapshot = version(({"x.py": b"x"}, {}, {"test": "assert 1"}, "sha"))
    assert snapshot != version(({"x.py": b"x"}, {}, {"test": "assert 0"}, "sha"))
    assert snapshot != version(({"x.py": b"x"}, {}, {"test": "assert 1"}, "other"))
    token = workspace_reuse.identity(ctx, "brief", "topic", snapshot)
    monkeypatch.setenv("FF_WORKSPACE_REUSE_SECONDS", "120")
    row = SimpleNamespace(
        run_id="r",
        status="completed",
        outcome="success",
        tenant_id="t",
        actor_user_id="a",
        actor_role="admin",
        deleted_at=None,
        llm={
            "workspace_learning": {"kind": "brief", "review": {"issues": []}},
            "final_answer": {"text": "ok"},
        },
    )
    store = SimpleNamespace(get=AsyncMock(return_value=row))
    monkeypatch.setattr(workspace_reuse, "get_workspace_store", lambda: store)
    workspace_reuse.remember(token, "r", "ok")
    assert await workspace_reuse.previous(token, ctx, "brief")
    row.llm["final_answer"]["text"] = "truncated"
    assert await workspace_reuse.previous(token, ctx, "brief") is None
    row.llm["final_answer"]["text"] = "ok"
    row.actor_user_id = "b"
    assert await workspace_reuse.previous(token, ctx, "brief") is None
    row.actor_user_id = "a"
    row.deleted_at = "now"
    assert await workspace_reuse.previous(token, ctx, "brief") is None
    row.deleted_at = None
    row.status = "failed"
    assert await workspace_reuse.previous(token, ctx, "brief") is None


def test_field_cache_respects_secret_rotation(monkeypatch: pytest.MonkeyPatch) -> None:
    config = SimpleNamespace(app_secret="abcdefghijk")
    monkeypatch.setattr("forgeflow.config.get_settings", lambda: config)
    assert sanitize_detail(config.app_secret) == "***"
    config.app_secret = "changed-credential"
    assert sanitize_detail(config.app_secret) == "***"


def test_journal_isolation_rollback_and_shutdown(tmp_path: Path) -> None:
    import sqlite3

    from forgeflow.runtime.recovery import RecoveryStore

    store = RecoveryStore(tmp_path / "runtime.db")
    with store.serve():
        with store.connect() as first:
            assert first.execute("PRAGMA synchronous").fetchone() == (2,)
            assert first.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        with RecoveryStore(store.path).connect() as second:
            assert second is first
        with RecoveryStore(tmp_path / "other.db").connect() as other:
            assert other is not first
        store.save("t", "me", "r", {"phase": "started"})
        with pytest.raises(RuntimeError), store.connect() as conn:
            conn.execute("DELETE FROM checkpoints")
            raise RuntimeError("rollback")
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(store.get, "t", "me", "r").result()["state"]["phase"] == "started"
    with pytest.raises(sqlite3.ProgrammingError):
        first.execute("SELECT 1")
    assert store.get("t", "me", "r")["state"]["phase"] == "started"


@pytest.mark.asyncio
async def test_review_learns_to_reorder_and_does_not_copy_prior_answers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from forgeflow.runtime.grounded import write

    book = Notebook(tmp_path, "t", "me")
    answers = iter(
        [
            "【问题】多出98条【办法】重查",
            "【问题】读数错误【办法】重查",
            "【问题】纸张用完【办法】补充",
        ]
    )

    async def generate(messages: object) -> SimpleNamespace:
        return SimpleNamespace(
            content=next(answers), usage_metadata={"input_tokens": 22, "output_tokens": 11}
        )

    monkeypatch.setattr(
        "forgeflow.models.provider.get_model", lambda: SimpleNamespace(ainvoke=generate)
    )
    prompt = "仅根据下方材料写【问题】【办法】\n"
    usage: list[dict] = []
    _, initial = await write(prompt + "读数不对需重查", book, "a", usage)
    answer, learned = await write(prompt + "打印纸用完了", book, "b", usage)
    assert initial["strategies"] == {"direct": False, "evidence": True}
    assert learned["strategies"] == {"evidence": True}
    assert learned["prior_tasks"] == 1 and "纸张" in answer and "读数" not in answer
    assert len(usage) == 3


def test_recorded_workloads_are_paired_and_rescore() -> None:
    from scripts.concurrent_audit import summary

    scores = summary()
    for name, row in scores.items():
        if name != "release-repeat":
            assert row["reused"] == 0
    assert scores["release-upgrade"]["passed"] > scores["release-control"]["passed"]
    assert scores["repair-check"]["passed"] > scores["repair-control"]["passed"]


def test_public_selection_evidence() -> None:
    data = json.loads(Path("docs/quality/evolution/concurrent/functions.json").read_bytes())
    assert len({r["id"] for r in data["rows"]}) == 60
    for arm, total in data["totals"].items():
        assert total == sum(r[arm]["ok"] for r in data["rows"])
        for row in data["rows"]:
            if row[arm]["ok"]:
                chosen = row[arm]["selected"]
                assert chosen in row["public"] and row["full"][chosen] == "passed"
                assert row["full"]["original"] not in {"passed", "TimeoutError"}
