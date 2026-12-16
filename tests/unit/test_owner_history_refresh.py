"""Owner-specific histories and state recovery after a restart."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from forgeflow.api.routers.runs import list_runs
from forgeflow.runtime.dispatcher import load_run_header
from forgeflow.runtime.orchestrator import reset_run_store
from forgeflow.workspace.models import WorkspaceRunRecord
from forgeflow.workspace.store import clear_workspace_store, get_workspace_store


@pytest.fixture
def workspace(force_memory_backend):
    reset_run_store()
    clear_workspace_store()
    yield get_workspace_store()
    reset_run_store()
    clear_workspace_store()


def row(index: int, status="completed", actor="alice"):
    return WorkspaceRunRecord(
        run_id=f"history-{index}",
        tenant_id="tenant",
        actor_user_id=actor,
        created_at=f"{index:05d}",
        session_id=f"s-{index}",
        status=status,
        outcome=status,
    )


async def test_newer_runs_cannot_hide_another_owner_or_cap_the_total(workspace):
    await workspace.save(row(0, actor="bob"))
    for i in range(1, 206):
        await workspace.save(row(i))
    for user, expected in (("alice", 205), ("bob", 1)):
        page = await list_runs(limit=5, tenant="tenant", user=SimpleNamespace(user_id=user))
        assert page.total == expected and len(page.items) == min(expected, 5)


async def test_transient_outage_does_not_poison_history(workspace, monkeypatch):
    await workspace.save(row(1))
    user = SimpleNamespace(user_id="alice")

    async def unavailable(*args):
        raise ConnectionError("temporary")

    with monkeypatch.context() as patch:
        patch.setattr(workspace, "recent_runs", unavailable)
        assert not (await list_runs(limit=5, tenant="tenant", user=user)).items
    assert (await list_runs(limit=5, tenant="tenant", user=user)).total == 1


async def test_worker_completion_is_visible_after_cold_read(workspace):
    await workspace.save(row(1, "running"))
    assert (await load_run_header("tenant", "history-1")).status == "running"
    await workspace.save(row(1))
    assert (await load_run_header("tenant", "history-1")).status == "completed"


async def test_reconcile_preserves_approvals_and_active_leases(workspace, monkeypatch):
    from forgeflow.runtime import run_lease

    leases = run_lease.InMemoryRunLeaseStore()
    monkeypatch.setattr(run_lease, "get_run_lease_store", lambda: leases)
    for i, status in enumerate(["awaiting_approval", "paused", "running", "running"]):
        await workspace.save(row(i, status))
    assert leases.acquire("tenant", "history-2", "worker", 60)
    assert await workspace.interrupt_stale_running() == 1
    for i, status in enumerate(["awaiting_approval", "paused", "running", "interrupted"]):
        stored = await workspace.get("tenant", f"history-{i}")
        assert stored.status == stored.outcome == status


async def test_eviction_preserves_subscribers_and_replays_from_durable_log():
    from forgeflow.runtime.event_log import InProcessEventLog
    from forgeflow.runtime.events import RunEventBus

    bus = RunEventBus(log=InProcessEventLog(), retained_runs=1)
    queue = await bus.subscribe("held")
    await bus.emit("held", "run.completed")
    await bus.emit("old", "run.completed")
    assert bus.history("held") and not bus.history("old")
    await bus.unsubscribe("held", queue)
    await bus.emit("new", "run.completed")
    assert "held" not in bus._seq
    frames = [frame async for frame in bus.stream("old")]
    assert "run.completed" in frames[0]
    assert (await bus.emit("old", "done")).seq == 2


def test_run_cache_only_evicts_persisted_terminal_records(monkeypatch):
    from forgeflow.runtime import orchestrator
    from forgeflow.runtime.dispatcher import _record_from_header

    monkeypatch.setattr(
        orchestrator, "get_settings", lambda: SimpleNamespace(storage_backend="postgres")
    )
    cache = orchestrator.MemoryRunStore(retained_runs=1)
    cache.save(_record_from_header(row(0)))
    for i, status in enumerate(("running", "awaiting_approval", "failed", "completed"), 1):
        cache.mark_persisted(cache.save(_record_from_header(row(i, status))))
    assert cache.get("history-3") is None
    assert all(cache.get(f"history-{i}") for i in (0, 1, 2, 4))


async def test_remote_delete_invalidates_warm_detail_and_empty_page(workspace):
    await workspace.save(row(1))
    assert await load_run_header("tenant", "history-1") is not None
    await workspace.soft_delete_session("tenant", "s-1", actor_user_id="alice")
    page = await list_runs(limit=5, tenant="tenant", user=SimpleNamespace(user_id="alice"))
    assert page.total == 0 and not page.items
    assert await load_run_header("tenant", "history-1") is None
