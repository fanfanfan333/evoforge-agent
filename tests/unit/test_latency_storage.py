import asyncio
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from forgeflow.experience.notebook_io import open_notebook, serve_notebooks, write
from forgeflow.experience.strategy import rank, record
from forgeflow.runtime import recovery
from forgeflow.runtime.execution_budget import BudgetExceeded, ExecutionBudget, current_budget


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


def test_group_budget_never_revives_or_overwrites_a_different_owner(tmp_path, monkeypatch):
    monkeypatch.setenv("FF_RECOVERY_GROUP_COMMIT", "1")
    store = recovery.RecoveryStore(tmp_path / "budget.db")
    with store.serve():
        store.save("t", "me", "task", {"messages": ["new"]})
        budget = ExecutionBudget()
        active = current_budget.set(budget)
        token = recovery.current_recovery.set((store, "t", "me", "task"))
        try:
            budget.consume_group("model", "tool")
            updated = store.get("t", "me", "task")
            assert updated["version"] == 2
            assert updated["state"]["messages"] == ["new"]
            assert updated["state"]["budget"]["model_calls"] == 1
            store.save("t", "me", "task", {}, status="complete")
            with pytest.raises(recovery.RecoveryBlocked):
                recovery.persist_budget()
            assert store.get("t", "me", "task")["status"] == "complete"
            recovery.current_recovery.set((store, "t", "other", "task"))
            with pytest.raises(recovery.RecoveryBlocked):
                recovery.persist_budget()
        finally:
            current_budget.reset(active)
            recovery.current_recovery.reset(token)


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


def test_stale_budget_does_not_abort_an_unrelated_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "journal.db"
    store = recovery.RecoveryStore(path)
    # Stop the writer before the first dequeue so both writes share a transaction.
    start = threading.Event()
    actual = recovery._Committer._run

    def together(self, path):
        assert start.wait(5)
        actual(self, path)

    monkeypatch.setattr(recovery._Committer, "_run", together)
    writer = recovery._Committer(path)
    try:
        stale = writer.submit(recovery._BudgetWrite("t", "gone", "job", {}))
        valid = writer.submit(store._row("t", "member", "job", {"step": 2}, "active"))
        start.set()
        with pytest.raises(recovery.RecoveryBlocked):
            stale.result(5)
        assert valid.result(5) == 1
        assert store.get("t", "member", "job")["state"]["step"] == 2
    finally:
        start.set()
        writer.close()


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


def test_pending_observations_share_commit_failure_and_recover(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from contextlib import contextmanager

    from forgeflow.experience import notebook_io

    book = open_notebook(tmp_path, "t", "member")
    entered, waiting = threading.Event(), threading.Event()

    class Receipt(Future):
        def result(self, timeout=None):
            waiting.set()
            return super().result(timeout=5)

    @contextmanager
    def barrier(notebook):
        with write(notebook) as db:
            entered.set()
            assert waiting.wait(5)
            yield db

    with write(book) as db:
        db.execute(
            "CREATE TRIGGER stop BEFORE INSERT ON samples WHEN NEW.run='bad' "
            "BEGIN SELECT RAISE(ABORT, 'cancelled'); END"
        )
    with monkeypatch.context() as m, ThreadPoolExecutor(2) as workers:
        m.setattr(notebook_io, "Future", Receipt)
        m.setattr(notebook_io, "write", barrier)
        first = workers.submit(record, book, "test", "a", "good", {"a": True})
        assert entered.wait(5)
        second = workers.submit(record, book, "test", "b", "bad", {"b": True})
        for job in (first, second):
            with pytest.raises(sqlite3.IntegrityError):
                job.result(timeout=6)
    assert rank(book, "test", "c", ("a", "b"))[1] == 0
    record(book, "test", "a", "new", {"a": True})
    assert rank(book, "test", "c", ("a", "b"))[1] == 1
