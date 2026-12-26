import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from forgeflow.experience.notebook_io import open_notebook, serve_notebooks, write
from forgeflow.experience.strategy import rank, record
from forgeflow.runtime import recovery
from forgeflow.runtime.execution_budget import BudgetExceeded, ExecutionBudget


def test_parallel_launch_bills_all_operations_or_none(monkeypatch):
    calls = []
    budget = ExecutionBudget(tool_limit=3, model_limit=2, reserved_tool_calls=2)
    monkeypatch.setattr(budget, "_persist", lambda: calls.append(budget.snapshot()))
    with pytest.raises(BudgetExceeded):
        budget.consume_group("model", "tool", "tool")
    assert (budget.model_calls, budget.tool_calls, calls) == (0, 0, [])
    budget.reserved_tool_calls = 1
    budget.consume_group("model", "tool", "tool")
    assert (budget.model_calls, budget.tool_calls, len(calls)) == (1, 2, 1)
    budget.reserved_model_calls = 1
    with pytest.raises(BudgetExceeded):
        budget.consume_group("model")
    with pytest.raises(ValueError):
        budget.consume_group()


@pytest.mark.asyncio
async def test_commit_acknowledges_durable_versions_and_isolates_users(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FF_RECOVERY_GROUP_COMMIT", "1")
    path = tmp_path / "tasks.db"
    with recovery.RecoveryStore(path).serve():
        store = recovery.RecoveryStore(path)
        versions = await asyncio.gather(
            *(store.save_async("t", "me", "job", {"step": i}) for i in range(40))
        )
        assert versions == list(range(1, 41))
        assert await asyncio.to_thread(store.save, "t", "other", "job", {}) == 1
        assert store.save("other", "me", "job", {}) == 1
        with pytest.raises(recovery.RecoveryBlocked):
            store.get("other", "other", "job")
        with store.connect() as db:
            db.execute(
                "CREATE TRIGGER refuse BEFORE INSERT ON checkpoints WHEN NEW.run='bad' "
                "BEGIN SELECT RAISE(ABORT, 'refused'); END"
            )
        with pytest.raises(sqlite3.IntegrityError):
            await store.save_async("t", "me", "bad", {"step": 0})
        assert await store.save_async("t", "me", "job", {"step": 40}) == 41
    with pytest.raises(recovery.RecoveryBlocked, match="closed"):
        await store.save_async("t", "me", "job", {"step": 41})
    assert recovery.RecoveryStore(path).get("t", "me", "job")["state"]["step"] == 40


@pytest.mark.asyncio
async def test_cancel_waits_for_checkpoint_commit(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("FF_RECOVERY_GROUP_COMMIT", "1")
    path = tmp_path / "tasks.db"
    entered, release = threading.Event(), threading.Event()
    original = recovery._write

    def delayed(db, row):
        assert db.execute("PRAGMA synchronous").fetchone()[0] == 2
        v = original(db, row)
        entered.set()
        assert release.wait(5)
        return v

    monkeypatch.setattr(recovery, "_write", delayed)
    with recovery.RecoveryStore(path).serve():
        store = recovery.RecoveryStore(path)
        task = asyncio.create_task(store.save_async("t", "u", "r", {"step": 2}))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            with pytest.raises(recovery.RecoveryBlocked):
                store.get("t", "u", "r")
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert store.get("t", "u", "r")["version"] == 1
        assert await store.save_async("t", "u", "r", {}) == 2


def test_notebook_fresh_reads_concurrent_writers_rollback_and_eviction(tmp_path: Path):
    def submit(index):
        record(open_notebook(tmp_path, "t", "member"), "plan", str(index), str(index), {"b": True})

    with serve_notebooks():
        with pytest.raises(RuntimeError), serve_notebooks():
            pass
        book = open_notebook(tmp_path, "t", "member")
        with ThreadPoolExecutor(8) as workers:
            list(workers.map(submit, range(24)))
        assert rank(book, "plan", "x", ("a", "b")) == (["b", "a"], 24)
        with pytest.raises(RuntimeError), write(book) as db:
            assert db.execute("PRAGMA synchronous").fetchone() == (2,)
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            db.execute("DELETE FROM samples")
            raise RuntimeError("abort")
        for i in range(40):
            other = open_notebook(tmp_path, "t", str(i))
            assert rank(other, "plan", "x", ("a", "b"))[1] == 0
        assert rank(open_notebook(tmp_path, "other", "member"), "plan", "x", ("a", "b"))[1] == 0
        book.forget_runs(["0"])
    assert rank(open_notebook(tmp_path, "t", "member"), "plan", "x", ("a", "b"))[1] == 23
