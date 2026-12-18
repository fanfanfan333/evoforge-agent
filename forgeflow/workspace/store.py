"""``WorkspaceStore`` — the persisted session / parent-run facts (INC32 ADR-02).

Two implementations share one tenant-first signature (house rule: ``tenant_id``
is the first positional argument of every read so row-level isolation can never
be forgotten — see ``forgeflow.repositories.base``):

  * :class:`MemoryWorkspaceStore` — in-process dicts, stdlib only (the offline
    profile; a restart drops it exactly like it drops ``MemoryRunStore``).
  * :class:`PgWorkspaceStore` — asyncpg-backed, talks to the ``workspace_runs``
    table created by migration ``016``.

Both implement :class:`WorkspaceStore`. ``save`` is an upsert keyed by
``run_id`` so the pre-registered ``running`` header is overwritten by the
terminal header for the same run without creating a second row.

Importing this module opens no connection.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from forgeflow.config import get_settings
from forgeflow.database import tenant_connection
from forgeflow.repositories.base import TenantScopedRepository
from forgeflow.workspace.models import WorkspaceRunRecord

logger = logging.getLogger(__name__)

__all__ = [
    "WorkspaceStore",
    "MemoryWorkspaceStore",
    "PgWorkspaceStore",
    "get_workspace_store",
    "reset_workspace_store",
    "clear_workspace_store",
    "INTERRUPTED_STATUS",
    "TERMINAL_STATUSES",
]

#: Run statuses that mean the run is already done (a restart reconciliation must
#: never rewrite one of these into ``interrupted``).
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "failed", "aborted", "interrupted", "rejected"}
)
#: The status a still-``running`` row gets when the process restarts (honest:
#: the in-process task that owned it is gone; the run did not complete).
INTERRUPTED_STATUS = "interrupted"


def _now_iso() -> str:
    """Timezone-aware ISO-8601 UTC timestamp — the one clock for soft deletes."""
    return datetime.now(UTC).isoformat()


@runtime_checkable
class WorkspaceStore(Protocol):
    """Persistence for the INC32 run header + relationship + artifacts facts."""

    async def save(self, record: WorkspaceRunRecord) -> WorkspaceRunRecord:
        """Insert or replace a run header (by ``run_id``). Returns it back."""
        ...

    async def get(self, tenant_id: str | None, run_id: str) -> WorkspaceRunRecord | None:
        """Fetch one run header, tenant-scoped. ``None`` when not found."""
        ...

    async def list_sessions(self, tenant_id: str | None, limit: int = 20, *, actor_user_id: str | None = None) -> list[dict[str, Any]]:
        """Group the tenant's runs into sessions (newest activity first)."""
        ...

    async def count_sessions(self, tenant_id: str | None, *, actor_user_id: str | None = None) -> int:
        """Total session count for the tenant, with the same filters as ``list_sessions``.

        ``list_sessions`` slices to ``limit``, so ``len(page)`` is never a
        valid total (the ``/runs`` list fixed the same bug by counting
        separately). Callers that report ``total`` must use this.
        """
        ...

    async def list_session_runs(
        self, tenant_id: str | None, session_id: str
    ) -> list[WorkspaceRunRecord]:
        """The runs of one session, oldest first (the conversation order)."""
        ...

    async def claim(self, record: WorkspaceRunRecord) -> bool: ...

    async def recent_runs(
        self, tenant_id: str | None, actor_user_id: str, limit: int
    ) -> tuple[list[WorkspaceRunRecord], int]:
        """Return one owner's most recent runs and their unsliced count."""
        ...

    async def list_recent_for_tenant(
        self, tenant_id: str | None, limit: int = 200
    ) -> list[WorkspaceRunRecord]:
        """The tenant's persisted run headers, newest activity first.

        INC40 — this is the **read-side, tenant-scoped** hydration source
        (INC33 / ADR-02「跨重启可查」). It replaces the old global ``list_recent``
        whose ``ORDER BY created_at DESC LIMIT 200`` (no tenant filter) let other
        tenants' newer rows push a tenant's own history out of the window — a
        non-deterministic defect that went red purely as the shared DB grew.
        """
        ...

    async def mark_interrupted(self, tenant_id: str | None, run_id: str) -> None:
        """Mark a still-``running`` run ``interrupted`` (no-op otherwise)."""
        ...

    async def interrupt_stale_running(self) -> int:
        """Interrupt abandoned running rows without changing approvals or live leases."""
        ...

    async def soft_delete_session(
        self, tenant_id: str | None, session_id: str, *, actor_user_id: str | None = None
    ) -> int:
        """Soft-delete a session's runs; return how many rows were marked.

        INC42 / Q4=A + Q5=B — deleting history means **soft delete**: every run
        of the session gets ``deleted_at = now`` (the rows are **kept**, so the
        audit chain survives). Every read path then filters ``deleted_at IS
        NULL``. ``tenant_id`` is a mandatory predicate so a cross-tenant call
        can never touch another tenant's session. Returns the number of rows
        actually marked (``0`` ⇒ the session is unknown / already deleted, which
        the route turns into a 404).
        """
        ...


def _session_groups(records: list[WorkspaceRunRecord], limit: int) -> list[dict[str, Any]]:
    """Group run headers into session summaries (shared by both backends).

    A session's ``title`` is its **earliest** run's title (the session began
    there); ``created_at`` is that earliest run's timestamp; ``run_count`` is how
    many runs the session holds; ``latest_status`` is the newest run's status.
    Sessions are ordered by their **latest** activity (newest first) so the
    conversation list reflects recency.
    """
    by_session: dict[str, list[WorkspaceRunRecord]] = {}
    for rec in records:
        sid = rec.session_id or rec.run_id
        by_session.setdefault(sid, []).append(rec)
    groups: list[dict[str, Any]] = []
    for sid, runs in by_session.items():
        ordered = sorted(runs, key=lambda r: (r.created_at or "", r.run_id))
        earliest = ordered[0]
        latest = ordered[-1]
        groups.append(
            {
                "session_id": sid,
                "title": earliest.title or earliest.intent[:60],
                "created_at": earliest.created_at,
                "run_count": len(ordered),
                "latest_status": latest.status,
                "_latest_at": latest.created_at,
            }
        )
    groups.sort(key=lambda g: (g["_latest_at"] or "", g["session_id"]), reverse=True)
    for group in groups:
        group.pop("_latest_at", None)
    return groups[: max(limit, 0)]


# --------------------------------------------------------------------------- #
# Memory (offline profile)                                                     #
# --------------------------------------------------------------------------- #
#: Module-level singleton so every factory call shares one store (mirrors
#: ``repositories/memory/resource_repo.py``).
_STORE: dict[str, dict[str, WorkspaceRunRecord]] = {}
_LOCK = asyncio.Lock()


def clear_workspace_store() -> None:
    """Reset all in-memory workspace state. Test helper only."""
    _STORE.clear()


def _clone(record: WorkspaceRunRecord) -> WorkspaceRunRecord:
    """Deep copy so the store never aliases a caller-owned instance."""
    return copy.deepcopy(record)


class MemoryWorkspaceStore(TenantScopedRepository):
    """Dict-backed ``WorkspaceStore`` (identical surface to the PG impl)."""

    async def save(self, record: WorkspaceRunRecord) -> WorkspaceRunRecord:
        key = self.scope_key(record.tenant_id)
        async with _LOCK:
            rows = _STORE.setdefault(key, {})
            existing = rows.get(record.run_id)
            copied = _clone(record)
            if existing:
                copied.request_digest = existing.request_digest
            rows[record.run_id] = copied
        return record

    async def claim(self, record: WorkspaceRunRecord) -> bool:
        key = self.scope_key(record.tenant_id)
        async with _LOCK:
            rows = _STORE.setdefault(key, {})
            if record.run_id in rows:
                return False
            rows[record.run_id] = _clone(record)
            return True

    async def get(self, tenant_id: str | None, run_id: str) -> WorkspaceRunRecord | None:
        stored = _STORE.get(self.scope_key(tenant_id), {}).get(run_id)
        # INC42 — a soft-deleted row is invisible to every read path.
        if stored is None or stored.deleted_at is not None:
            return None
        return _clone(stored)

    async def list_sessions(
        self, tenant_id: str | None, limit: int = 20, *, actor_user_id: str | None = None
    ) -> list[dict[str, Any]]:
        rows = [
            r
            for r in _STORE.get(self.scope_key(tenant_id), {}).values()
            if r.deleted_at is None
        ]
        if actor_user_id is not None:
            disallowed = {r.session_id for r in rows if r.actor_user_id != actor_user_id}
            rows = [r for r in rows if r.session_id not in disallowed]
        return _session_groups([_clone(r) for r in rows], limit)

    async def count_sessions(self, tenant_id: str | None, *, actor_user_id: str | None = None) -> int:
        rows = [
            r
            for r in _STORE.get(self.scope_key(tenant_id), {}).values()
            if r.deleted_at is None
        ]
        if actor_user_id is not None:
            disallowed = {r.session_id for r in rows if r.actor_user_id != actor_user_id}
            rows = [r for r in rows if r.session_id not in disallowed]
        # Group without slicing: groups <= rows, so limit=len(rows) truncates nothing.
        return len(_session_groups([_clone(r) for r in rows], len(rows)))

    async def list_session_runs(
        self, tenant_id: str | None, session_id: str
    ) -> list[WorkspaceRunRecord]:
        rows = [
            r
            for r in _STORE.get(self.scope_key(tenant_id), {}).values()
            if r.session_id == session_id and r.deleted_at is None
        ]
        rows.sort(key=lambda r: r.created_at or "")
        return [_clone(r) for r in rows]

    async def recent_runs(
        self, tenant_id: str | None, actor_user_id: str, limit: int
    ) -> tuple[list[WorkspaceRunRecord], int]:
        rows = [
            r for r in _STORE.get(self.scope_key(tenant_id), {}).values()
            if r.deleted_at is None and r.actor_user_id == actor_user_id
        ]
        rows.sort(key=lambda r: (r.created_at, r.run_id), reverse=True)
        return [_clone(r) for r in rows[:limit]], len(rows)

    async def list_recent_for_tenant(
        self, tenant_id: str | None, limit: int = 200
    ) -> list[WorkspaceRunRecord]:
        rows = [
            _clone(r)
            for r in _STORE.get(self.scope_key(tenant_id), {}).values()
            if r.deleted_at is None
        ]
        rows.sort(key=lambda r: r.created_at or "", reverse=True)
        return rows[: max(limit, 0)]

    async def mark_interrupted(self, tenant_id: str | None, run_id: str) -> None:
        key = self.scope_key(tenant_id)
        async with _LOCK:
            record = _STORE.get(key, {}).get(run_id)
            if record is not None and record.status == "running":
                record.status = INTERRUPTED_STATUS
                record.updated_at = WorkspaceRunRecord(
                    run_id=record.run_id, tenant_id=record.tenant_id, session_id=record.session_id
                ).updated_at

    async def interrupt_stale_running(self) -> int:
        from forgeflow.runtime.run_lease import InMemoryRunLeaseStore, get_run_lease_store

        count = 0
        leases = get_run_lease_store()
        async with _LOCK:
            for tenant, bucket in _STORE.items():
                for record in bucket.values():
                    if record.status == "running" and record.deleted_at is None:
                        if isinstance(leases, InMemoryRunLeaseStore):
                            lease = leases.peek(tenant, record.run_id)
                            if lease and leases.validate(tenant, record.run_id, lease.owner, lease.fencing_token):
                                continue
                        record.status = record.outcome = INTERRUPTED_STATUS
                        record.updated_at = _now_iso()
                        count += 1
        return count

    async def soft_delete_session(self, tenant_id: str | None, session_id: str, *, actor_user_id: str | None = None) -> int:
        """Mark every live run of ``session_id`` deleted (INC42 / Q5=B)."""
        now = _now_iso()
        marked = 0
        async with _LOCK:
            for record in _STORE.get(self.scope_key(tenant_id), {}).values():
                if (record.session_id == session_id and record.deleted_at is None
                        and (actor_user_id is None or record.actor_user_id == actor_user_id)):
                    record.deleted_at = now
                    record.updated_at = now
                    marked += 1
        return marked


# --------------------------------------------------------------------------- #
# PostgreSQL (asyncpg, lazy pool)                                              #
# --------------------------------------------------------------------------- #
def _as_dict(value: Any) -> dict[str, Any]:
    """Decode a JSONB column that may arrive as ``dict`` or JSON text."""
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[dict[str, Any]]:
    """Decode a JSONB array column (``dict`` items only; malformed dropped)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    if isinstance(value, list):
        return [dict(item) for item in value if isinstance(item, dict)]
    return []


class PgWorkspaceStore(TenantScopedRepository):
    """asyncpg-backed ``WorkspaceStore`` (talks to table ``workspace_runs``)."""

    def __init__(self, default_tenant: str = "default", pool: Any | None = None) -> None:
        super().__init__(default_tenant)
        self._pool = pool

    async def _get_pool(self) -> Any:
        if self._pool is not None:
            return self._pool
        from forgeflow.database import get_pool

        return await get_pool()

    @staticmethod
    def _to_record(row: Any) -> WorkspaceRunRecord:
        d = dict(row)
        return WorkspaceRunRecord(
            run_id=str(d.get("run_id") or ""),
            tenant_id=(str(d["tenant_id"]) if d.get("tenant_id") else None),
            session_id=str(d.get("session_id") or ""),
            parent_run_id=str(d.get("parent_run_id") or ""),
            actor_user_id=str(d.get("actor_user_id") or ""),
            actor_role=str(d.get("actor_role") or ""),
            intent=str(d.get("intent") or ""),
            title=str(d.get("title") or ""),
            workflow_type=str(d.get("workflow_type") or "generic"),
            request_digest=d.get("request_digest"),
            status=str(d.get("status") or "running"),
            outcome=str(d.get("outcome") or ""),
            declared_inputs=_as_dict(d.get("declared_inputs")),
            artifacts=_as_list(d.get("artifacts")),
            # INC42 — the persisted executor provenance + soft-delete marker.
            runtime_mode=str(d.get("runtime_mode") or ""),
            llm=_as_dict(d.get("llm")),
            # BIZ-14 — the bounded detail projection (migration 051).
            detail=_as_dict(d.get("detail")),
            deleted_at=(d.get("deleted_at") or None),
            created_at=str(d.get("created_at") or ""),
            completed_at=(d.get("completed_at") or None),
            updated_at=str(d.get("updated_at") or ""),
        )

    async def save(self, record: WorkspaceRunRecord) -> WorkspaceRunRecord:
        pool = await self._get_pool()
        async with tenant_connection(pool, record.tenant_id) as conn:
            await conn.execute(
                """
                INSERT INTO workspace_runs
                  (run_id, tenant_id, session_id, parent_run_id, actor_user_id,
                   actor_role, intent, title, workflow_type, status, outcome,
                   declared_inputs, artifacts, runtime_mode, llm,
                   created_at, completed_at, updated_at, detail)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13::jsonb,$14,$15::jsonb,$16,$17,$18,$19::jsonb)
                ON CONFLICT (run_id) DO UPDATE SET
                  tenant_id=EXCLUDED.tenant_id, session_id=EXCLUDED.session_id,
                  parent_run_id=EXCLUDED.parent_run_id,
                  actor_user_id=EXCLUDED.actor_user_id, actor_role=EXCLUDED.actor_role,
                  intent=EXCLUDED.intent, title=EXCLUDED.title,
                  workflow_type=EXCLUDED.workflow_type, status=EXCLUDED.status,
                  outcome=EXCLUDED.outcome, declared_inputs=EXCLUDED.declared_inputs,
                  artifacts=EXCLUDED.artifacts, runtime_mode=EXCLUDED.runtime_mode,
                  llm=EXCLUDED.llm, completed_at=EXCLUDED.completed_at,
                  updated_at=EXCLUDED.updated_at,
                  -- BIZ-14 — detail is the run body; an empty projection is
                  -- never written over a real one by a later header-only save.
                  detail=CASE WHEN EXCLUDED.detail = '{}'::jsonb
                              THEN workspace_runs.detail ELSE EXCLUDED.detail END
                """,
                record.run_id,
                self.scope_key(record.tenant_id),
                record.session_id,
                record.parent_run_id or None,
                record.actor_user_id,
                record.actor_role,
                record.intent,
                record.title,
                record.workflow_type,
                record.status,
                record.outcome,
                # NOTE (unchanged, out of INC42 scope): ``declared_inputs`` /
                # ``artifacts`` are ``json.dumps``-ed into a ``jsonb`` column, so
                # the DB stores a **double-encoded string**; the read side
                # tolerates it via ``_as_dict`` / ``_as_list``. ``llm`` follows
                # the same convention on purpose (consistency).
                json.dumps(record.declared_inputs, ensure_ascii=False),
                json.dumps(record.artifacts, ensure_ascii=False),
                record.runtime_mode,
                json.dumps(record.llm, ensure_ascii=False),
                record.created_at,
                record.completed_at,
                record.updated_at,
                json.dumps(record.detail, ensure_ascii=False),
            )
            signal = record.llm.get("repair_signal")
            if (signal and (record.status == "failed" and signal.get("label") != "verified"
                            or record.status == "completed" and signal.get("label") == "verified")
                    and not record.llm.get("evaluation_only")
                    and record.actor_user_id and record.actor_user_id != "anonymous"):
                from forgeflow.experience.repair_store import enabled, enqueue

                if enabled():
                    # A savepoint keeps an unavailable learner from rolling back the run.
                    try:
                        async with conn.transaction():
                            await enqueue(conn, self.scope_key(record.tenant_id), record.actor_user_id,
                                          record.parent_run_id or record.run_id, signal)
                    except Exception:
                        import logging

                        logging.getLogger(__name__).warning("Repair outbox unavailable", exc_info=True)
        return record

    async def claim(self, record: WorkspaceRunRecord) -> bool:
        pool = await self._get_pool()
        async with tenant_connection(pool, record.tenant_id) as conn:
            inserted = await conn.fetchval(
                """INSERT INTO workspace_runs
                   (run_id, tenant_id, session_id, parent_run_id, actor_user_id,
                    actor_role, intent, title, workflow_type, status, created_at, updated_at, request_digest)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
                   ON CONFLICT (run_id) DO NOTHING RETURNING run_id""",
                record.run_id, self.scope_key(record.tenant_id), record.session_id,
                record.parent_run_id or None, record.actor_user_id, record.actor_role,
                record.intent, record.title, record.workflow_type, record.status,
                record.created_at, record.updated_at,
                record.request_digest,
            )
        return inserted is not None

    async def get(self, tenant_id: str | None, run_id: str) -> WorkspaceRunRecord | None:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM workspace_runs "
                "WHERE run_id=$1 AND tenant_id IS NOT DISTINCT FROM $2 "
                "AND deleted_at IS NULL",
                run_id,
                self.scope_key(tenant_id),
            )
        return self._to_record(row) if row else None

    async def list_sessions(
        self, tenant_id: str | None, limit: int = 20, *, actor_user_id: str | None = None
    ) -> list[dict[str, Any]]:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            rows = await conn.fetch(
                """
                WITH visible AS (
                    SELECT COALESCE(NULLIF(session_id,''),run_id) AS sid, run_id,
                           created_at, title, intent, status, actor_user_id
                    FROM workspace_runs WHERE tenant_id=$1 AND deleted_at IS NULL
                ), page AS (
                    SELECT sid, count(*) AS run_count, max(created_at) AS last_at
                    FROM visible GROUP BY sid
                    HAVING $2::text IS NULL OR bool_and(actor_user_id IS NOT DISTINCT FROM $2)
                    ORDER BY last_at DESC, sid DESC LIMIT $3
                )
                SELECT p.sid AS session_id, p.run_count, min(v.created_at) AS created_at,
                       (array_agg(COALESCE(NULLIF(v.title,''),left(v.intent,60))
                           ORDER BY v.created_at, v.run_id))[1] AS title,
                       (array_agg(v.status ORDER BY v.created_at DESC, v.run_id DESC))[1] AS latest_status
                FROM page p JOIN visible v USING (sid)
                GROUP BY p.sid, p.run_count, p.last_at ORDER BY p.last_at DESC, p.sid DESC
                """,
                self.scope_key(tenant_id), actor_user_id, max(0, limit),
            )
        return [dict(row) for row in rows]

    async def count_sessions(self, tenant_id: str | None, *, actor_user_id: str | None = None) -> int:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            return int(await conn.fetchval(
                """SELECT count(*) FROM (
                    SELECT COALESCE(NULLIF(session_id,''),run_id)
                    FROM workspace_runs WHERE tenant_id=$1 AND deleted_at IS NULL
                    GROUP BY 1
                    HAVING $2::text IS NULL OR bool_and(actor_user_id IS NOT DISTINCT FROM $2)
                ) visible""",
                self.scope_key(tenant_id), actor_user_id,
            ))

    async def list_session_runs(
        self, tenant_id: str | None, session_id: str
    ) -> list[WorkspaceRunRecord]:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT * FROM workspace_runs "
                "WHERE tenant_id IS NOT DISTINCT FROM $1 AND session_id=$2 "
                "AND deleted_at IS NULL "
                "ORDER BY created_at ASC",
                self.scope_key(tenant_id),
                session_id,
            )
        return [self._to_record(r) for r in rows]

    async def recent_runs(
        self, tenant_id: str | None, actor_user_id: str, limit: int
    ) -> tuple[list[WorkspaceRunRecord], int]:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT w.*, count(*) OVER () AS owner_total FROM workspace_runs w "
                "WHERE tenant_id=$1 AND actor_user_id=$2 AND deleted_at IS NULL "
                "ORDER BY created_at DESC, run_id DESC LIMIT $3",
                self.scope_key(tenant_id), actor_user_id, limit,
            )
        return [self._to_record(row) for row in rows], int(rows[0]["owner_total"]) if rows else 0

    async def list_recent_for_tenant(
        self, tenant_id: str | None, limit: int = 200
    ) -> list[WorkspaceRunRecord]:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            rows = await conn.fetch(
                "SELECT * FROM workspace_runs "
                "WHERE tenant_id IS NOT DISTINCT FROM $1 AND deleted_at IS NULL "
                "ORDER BY created_at DESC LIMIT $2",
                self.scope_key(tenant_id),
                max(limit, 0),
            )
        return [self._to_record(r) for r in rows]

    async def mark_interrupted(self, tenant_id: str | None, run_id: str) -> None:
        pool = await self._get_pool()
        async with tenant_connection(pool, tenant_id) as conn:
            await conn.execute(
                "UPDATE workspace_runs SET status=$3, updated_at=$4 "
                "WHERE run_id=$1 AND tenant_id IS NOT DISTINCT FROM $2 "
                "AND status='running'",
                run_id,
                self.scope_key(tenant_id),
                INTERRUPTED_STATUS,
                WorkspaceRunRecord(
                    run_id=run_id, tenant_id=tenant_id, session_id=""
                ).updated_at,
            )

    async def interrupt_stale_running(self) -> int:
        pool = await self._get_pool()
        async with pool.acquire() as conn:
            tenants = await conn.fetch("SELECT tenant_id FROM tenant_registry")
        import asyncio

        async def interrupt(tenant: Any) -> int:
            async with tenant_connection(pool, tenant["tenant_id"]) as conn:
                rows = await conn.fetch(
                    "UPDATE workspace_runs w SET status=$1, outcome=$1, updated_at=$2 "
                    "WHERE w.status='running' AND w.tenant_id=$3 AND w.deleted_at IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM run_leases l WHERE l.tenant_id=w.tenant_id "
                    "AND l.run_id=w.run_id AND NOT l.released AND l.expires_at > now()) "
                    "RETURNING w.run_id",
                    INTERRUPTED_STATUS,
                    WorkspaceRunRecord(run_id="_", tenant_id=tenant["tenant_id"], session_id="").updated_at,
                    tenant["tenant_id"],
                )
                return len(rows)

        count = 0
        for offset in range(0, len(tenants), 16):
            count += sum(await asyncio.gather(*(interrupt(tenant) for tenant in tenants[offset:offset + 16])))
        return count

    async def soft_delete_session(self, tenant_id: str | None, session_id: str, *, actor_user_id: str | None = None) -> int:
        """Soft-delete every live run of ``session_id`` (INC42 / Q5=B).

        The ``tenant_id`` predicate is **mandatory** (house rule: a cross-tenant
        call must never touch another tenant's session — the INC40 P0 lesson).
        ``RETURNING run_id`` so the count is computed client-side (PostgreSQL
        forbids ``count(*)`` in ``RETURNING``).
        """
        pool = await self._get_pool()
        now = _now_iso()
        async with tenant_connection(pool, tenant_id) as conn:
            rows = await conn.fetch(
                "UPDATE workspace_runs SET deleted_at=$3, updated_at=$3 "
                "WHERE tenant_id IS NOT DISTINCT FROM $1 AND session_id=$2 "
                "AND deleted_at IS NULL AND ($4::text IS NULL OR actor_user_id=$4) RETURNING run_id",
                self.scope_key(tenant_id),
                session_id,
                now,
                actor_user_id,
            )
        return len(rows)


# --------------------------------------------------------------------------- #
# Factory                                                                      #
# --------------------------------------------------------------------------- #
_CACHE: dict[str, WorkspaceStore] = {}


def get_workspace_store() -> WorkspaceStore:
    """Return the ``WorkspaceStore`` for the configured storage backend.

    Cached per backend so the in-memory dict is shared across callers (a fresh
    instance per call would lose every write). Defaults to the memory backend
    for anything that is not explicitly ``postgres``.
    """
    backend = str(get_settings().storage_backend or "memory").lower()
    store = _CACHE.get(backend)
    if store is None:
        default_tenant = get_settings().default_tenant_id
        if backend == "postgres":
            store = PgWorkspaceStore(default_tenant=default_tenant)
        else:
            store = MemoryWorkspaceStore(default_tenant=default_tenant)
        _CACHE[backend] = store
    return store


def reset_workspace_store() -> None:
    """Drop the cached store(s) and any in-memory state. Test helper only."""
    _CACHE.clear()
    clear_workspace_store()
