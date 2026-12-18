"""Owner-scoped paired repair experiments. Suite files are controlled by the operator."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from forgeflow.database import get_pool, tenant_connection
from forgeflow.evaluation.paired import compare
from forgeflow.evaluation.repair import digest

ROOT = Path(__file__).resolve().parents[2]


def suite_spec(suite: str) -> tuple[list[Path], str]:
    if not re.fullmatch("[A-Za-z0-9_-]{1,48}", suite):
        raise ValueError("unknown suite")
    if suite == "example":
        paths = [ROOT / "examples/evolution/verdict.json"]
    else:
        configured = os.getenv("FF_REPAIR_SUITES")
        if not configured:
            raise ValueError("suite not configured")
        paths = sorted((Path(configured) / suite).glob("*.json"))
    if not 1 <= len(paths) <= 300:
        raise ValueError("missing or oversized suite")
    fingerprints = []
    ids: set[str] = set()
    for path in paths:
        case = json.loads(path.read_bytes())
        if case["instance_id"] in ids:
            raise ValueError("duplicate issue")
        ids.add(case["instance_id"])
        fingerprints.append(
            (
                digest(path.read_bytes()),
                digest(path.with_name(case["contract"]).read_bytes()),
                digest(path.with_name(case["visible"]).read_bytes()) if "visible" in case else None,
            )
        )
    return paths, digest(json.dumps(["repair-v8", fingerprints]).encode())


async def submit(tenant: str, owner: str, version: str, suite: str) -> str:
    import asyncio

    from forgeflow.evaluation.release import configuration

    plan=configuration(tenant,suite)
    if plan and (plan["owner"]!=owner or plan["version"]!=version):
        raise ValueError("reserved experiment")

    _, spec = await asyncio.to_thread(suite_spec, suite)
    key = digest(json.dumps([tenant, owner, version, suite, spec]).encode())
    async with tenant_connection(await get_pool(), tenant) as c:
        exists = await c.fetchval(
            """SELECT true FROM repair_versions WHERE tenant_id=$1
            AND owner_id=$2 AND version=$3 AND state='draft' FOR UPDATE""",
            tenant,
            owner,
            version,
        )
        if not exists:
            raise LookupError("unknown draft")
        await c.execute(
            """INSERT INTO repair_experiments(tenant_id,owner_id,id,version,suite,spec_hash)
            VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING""",
            tenant,
            owner,
            key,
            version,
            suite,
            spec,
        )
    return key


async def schedule_drafts(tenant: str, suite: str) -> int:
    """Opt-in automation; the operator chooses a development suite, never the model."""
    async with tenant_connection(await get_pool(), tenant) as c:
        pending = await c.fetch(
            """SELECT owner_id,version FROM repair_versions v
              WHERE v.tenant_id=$1 AND v.state='draft' AND NOT EXISTS (
                SELECT 1 FROM repair_experiments j WHERE j.tenant_id=$1 AND j.owner_id=v.owner_id
                  AND j.version=v.version AND j.suite=$2)
              ORDER BY created LIMIT 10""",
            tenant,
            suite,
        )
    count = 0
    for row in pending:
        try:
            await submit(tenant, row["owner_id"], row["version"], suite)
            count += 1
        except LookupError:
            continue
    return count


async def claim(tenant: str) -> dict[str, Any] | None:
    async with tenant_connection(await get_pool(), tenant) as c:
        await c.execute(
            """UPDATE repair_experiments SET state='failed',finished=now(),
            report='{"error":"lease_exhausted"}'::jsonb WHERE tenant_id=$1 AND
            state='running' AND lease_until<now() AND fence>=3""",
            tenant,
        )
        row = await c.fetchrow(
            """SELECT j.*, v.draft FROM repair_experiments j
            JOIN repair_versions v USING(tenant_id,owner_id,version)
            WHERE j.tenant_id=$1 AND v.state='draft' AND
            (j.state='queued' OR (j.state='running' AND j.lease_until < now()))
            ORDER BY j.created FOR UPDATE OF j SKIP LOCKED LIMIT 1""",
            tenant,
        )
        if not row:
            return None
        fence = await c.fetchval(
            """UPDATE repair_experiments SET state='running',
            lease_until=now()+interval '12 minutes',fence=fence+1 WHERE
            tenant_id=$1 AND owner_id=$2 AND id=$3 RETURNING fence""",
            tenant,
            row["owner_id"],
            row["id"],
        )
        return {**dict(row), "fence": fence}


async def renew(job: dict[str, Any]) -> bool:
    async with tenant_connection(await get_pool(), job["tenant_id"]) as c:
        return bool(
            await c.fetchval(
                """UPDATE repair_experiments j SET lease_until=now()+interval '12 minutes'
            FROM repair_versions v WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3 AND j.fence=$4
            AND j.state='running' AND j.lease_until>now() AND v.tenant_id=j.tenant_id
            AND v.owner_id=j.owner_id AND v.version=j.version AND v.state='draft' RETURNING true""",
                job["tenant_id"],
                job["owner_id"],
                job["id"],
                job["fence"],
            )
        )


async def complete(job: dict[str, Any], report: dict[str, Any], *, failed: bool = False) -> bool:
    async with tenant_connection(await get_pool(), job["tenant_id"]) as c:
        return bool(
            await c.fetchval(
                """UPDATE repair_experiments j SET state=$5,report=$6,
            finished=now(),lease_until=NULL FROM repair_versions v
            WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3 AND j.fence=$4
            AND j.state='running' AND j.lease_until>now() AND v.tenant_id=j.tenant_id
            AND v.owner_id=j.owner_id AND v.version=j.version AND v.state='draft' RETURNING true""",
                job["tenant_id"],
                job["owner_id"],
                job["id"],
                job["fence"],
                "failed" if failed else "done",
                report,
            )
        )


async def retry_failed(tenant: str, owner: str, key: str) -> bool:
    """Retry infrastructure failures only. A completed comparison is immutable."""
    async with tenant_connection(await get_pool(), tenant) as c:
        return bool(
            await c.fetchval(
                """UPDATE repair_experiments j SET state='queued',finished=NULL,report=NULL
                FROM repair_versions v WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3
                AND j.state='failed' AND j.fence<3 AND v.tenant_id=j.tenant_id
                AND v.owner_id=j.owner_id AND v.version=j.version AND v.state='draft'
                RETURNING true""",
                tenant,
                owner,
                key,
            )
        )


async def lookup(tenant: str, owner: str, key: str) -> dict[str, Any] | None:
    async with tenant_connection(await get_pool(), tenant) as c:
        row = await c.fetchrow(
            """SELECT j.id,j.version,j.suite,j.state,j.report,j.spec_hash,j.fence,
            (SELECT l.stage FROM repair_lanes l WHERE l.tenant_id=j.tenant_id
              AND l.owner_id=j.owner_id AND l.trial=j.id) AS stage,
            (j.state='failed' AND j.fence<3) AS retryable FROM
            repair_experiments j JOIN repair_versions v USING(tenant_id,owner_id,version)
            WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3 AND v.state!='revoked'""",
            tenant,
            owner,
            key,
        )
        return dict(row) if row else None


def load_patch(root: Path, job: dict[str, Any], case: str) -> str:
    report = job.get("report") or {}
    if job["state"] != "done" or report.get("purpose") != "development":
        raise ValueError("not a development patch")
    entry = report["patches"][case]
    path = (
        root / job["id"] / str(job["fence"]) / f"{entry['index']:04d}-F" / "patch.diff"
    ).resolve()
    if not path.is_relative_to(root.resolve()) or path.stat().st_size > 512000:
        raise ValueError("invalid patch")
    data = path.read_bytes()
    if digest(data) != entry["hash"]:
        raise ValueError("changed patch")
    return data.decode()


def summarize(
    ids: list[str], receipts: list[dict[str, Any]], baseline: str = "C", candidate: str = "F"
) -> dict[str, Any]:
    """Recalculate outcomes from test receipts, not caller-supplied scores."""
    from forgeflow.evaluation.repair import adjudicate

    outcomes: dict[str, dict[str, str]] = {baseline: {}, candidate: {}}
    totals = {}
    identities: dict[str, list[Any]] = {}
    for row in receipts:
        group = row["variant"]
        if group not in outcomes:
            continue
        case = row["instance_id"]
        if case in outcomes[group]:
            raise ValueError("duplicate prediction")
        identity = [
            row[k]
            for k in (
                "sha",
                "manifest_hash",
                "image",
                "model",
                "contract_hash",
                "targets",
                "seed",
                "limit",
                "before",
            )
        ]
        identity.append(row.get("public_before"))
        if identities.setdefault(case, identity) != identity:
            raise ValueError("incompatible paired inputs")
        result = adjudicate(row["before"], row["after"], row["targets"])
        if row["patch_hash"] == digest(b""):
            result = "unmeasured"
        outcomes[group][case] = result
    for group, values in outcomes.items():
        selected = [r for r in receipts if r["variant"] == group]
        tokens = [r.get(k) for r in selected for k in ("input_tokens", "output_tokens")]
        count = sum(v == "verified" for v in values.values())
        measured = len(selected) == len(ids) and all(type(t) is int and t >= 0 for t in tokens)
        total_tokens = sum(int(t) for t in tokens if t is not None) if measured else None
        durations = sorted(r["elapsed"] for r in selected)
        totals[group] = dict(
            successes=count,
            tokens=total_tokens,
            tokens_per_success=total_tokens / count if count and total_tokens is not None else None,
            p95_seconds=durations[(95 * len(durations) - 1) // 100] if durations else None,
        )
    return {
        **compare(ids, outcomes[baseline], outcomes[candidate]),
        "groups": totals,
        "cases": outcomes,
    }
