"""Transactional repair outbox and immutable revision history."""

from __future__ import annotations

import hashlib
import os
from typing import Any

from forgeflow.database import get_pool, tenant_connection
from forgeflow.experience.outcome_labels import RULES, propose
from forgeflow.skills.evolution_loop import (
    EVOLVE_COOLDOWN_HOURS,
    EVOLVE_WINDOW_DAYS,
    MAX_EVOLVE_GENERATIONS,
)


def enabled() -> bool:
    return os.getenv("FF_REPAIR_LEARNING") == "1"


async def enqueue(conn: Any, tenant: str, owner: str, run: str, signal: dict[str, Any]) -> None:
    if (
        not tenant
        or not owner
        or owner == "anonymous"
        or not run
        or signal.get("label") not in RULES
    ):
        raise ValueError("invalid repair event")
    await conn.execute(
        """INSERT INTO repair_signals(tenant_id,owner_id,run_id,label,base)
        VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING""",
        tenant,
        owner,
        run,
        signal["label"],
        signal.get("base", "initial"),
    )


async def process_signal(tenant: str) -> bool:
    """One bounded SQL transaction. A dead worker releases the row without a lease delay."""
    async with tenant_connection(await get_pool(), tenant) as c:
        item = await c.fetchrow(
            """SELECT * FROM repair_signals WHERE tenant_id=$1
            AND NOT processed AND NOT revoked ORDER BY created,run_id
            FOR UPDATE SKIP LOCKED LIMIT 1""",
            tenant,
        )
        if item is None:
            return False
        owner, label, base = item["owner_id"], item["label"], item["base"]
        await c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", repr((tenant, owner, label))
        )
        await c.execute(
            """UPDATE repair_signals SET processed=true WHERE
            tenant_id=$1 AND owner_id=$2 AND run_id=$3""",
            tenant,
            owner,
            item["run_id"],
        )
        stats = await c.fetchrow(
            """SELECT count(*) AS n,
            max(created)>now()-make_interval(hours=>$4) AS cooling
            FROM repair_versions WHERE tenant_id=$1 AND owner_id=$2 AND label=$3""",
            tenant,
            owner,
            label,
            EVOLVE_COOLDOWN_HOURS,
        )
        if label == "no_tests" or stats["cooling"] or stats["n"] >= MAX_EVOLVE_GENERATIONS:
            return True
        rows = await c.fetch(
            """SELECT run_id FROM repair_signals WHERE tenant_id=$1
            AND owner_id=$2 AND label=$3 AND base=$4 AND NOT revoked AND processed
            AND created >= now()-make_interval(days=>$5) ORDER BY created DESC LIMIT 50""",
            tenant,
            owner,
            label,
            base,
            EVOLVE_WINDOW_DAYS,
        )
        draft = propose([(r["run_id"], {"label": label}) for r in rows])
        if draft:
            draft["base"] = base
            draft["version"] = hashlib.sha256((draft["version"] + base).encode()).hexdigest()
            await c.execute(
                """INSERT INTO repair_versions(tenant_id,owner_id,version,label,draft)
                VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING""",
                tenant,
                owner,
                draft["version"],
                label,
                draft,
            )
        return True


async def list_versions(tenant: str, owner: str, run: str | None = None) -> list[dict[str, Any]]:
    async with tenant_connection(await get_pool(), tenant) as c:
        rows = await c.fetch(
            """SELECT draft,state,(SELECT j.id FROM repair_experiments j
               WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.version=v.version
               ORDER BY j.created DESC LIMIT 1) AS latest_job
            FROM repair_versions v WHERE tenant_id=$1
            AND owner_id=$2 AND state!='revoked' AND
            ($3::text IS NULL OR (draft->'sources') ? $3) ORDER BY created DESC LIMIT 50""",
            tenant,
            owner,
            run,
        )
        return [{**r["draft"], "status": r["state"], "latest_job": r["latest_job"]} for r in rows]


async def revoke(tenant: str, owner: str, run: str) -> None:
    async with tenant_connection(await get_pool(), tenant) as c:
        row = await c.fetchrow(
            """SELECT label FROM repair_signals WHERE
            tenant_id=$1 AND owner_id=$2 AND run_id=$3 FOR UPDATE""",
            tenant,
            owner,
            run,
        )
        if not row:
            return
        await c.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1,0))",
            repr((tenant, owner, row["label"])),
        )
        await c.execute(
            """UPDATE repair_signals SET revoked=true WHERE
            tenant_id=$1 AND owner_id=$2 AND run_id=$3""",
            tenant,
            owner,
            run,
        )
        await c.execute(
            """WITH RECURSIVE affected(version) AS (
              SELECT version FROM repair_versions WHERE tenant_id=$1 AND owner_id=$2
                AND (draft->'sources') ? $3
              UNION
              SELECT v.version FROM repair_versions v JOIN affected a ON v.draft->>'base'=a.version
                WHERE v.tenant_id=$1 AND v.owner_id=$2
            ) UPDATE repair_versions SET state='revoked' WHERE tenant_id=$1 AND owner_id=$2
               AND version IN (SELECT version FROM affected)""",
            tenant,
            owner,
            run,
        )
        from forgeflow.rollout.repair import rollback

        affected = await c.fetch(
            """SELECT l.* FROM repair_lanes l JOIN repair_versions v
            ON (l.tenant_id,l.owner_id,l.candidate)=(v.tenant_id,v.owner_id,v.version)
            WHERE l.tenant_id=$1 AND l.owner_id=$2 AND l.stage>0 AND v.state='revoked'
            FOR UPDATE OF l""",
            tenant,
            owner,
        )
        for lane in affected:
            await rollback(c, lane, owner, "source revoked")
