"""Owner/project-scoped progressive delivery backed by PostgreSQL leases and run pins."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from forgeflow.database import get_pool, tenant_connection
from forgeflow.evaluation.release import check_draft, check_evidence, configuration
from forgeflow.evaluation.repair import digest
from forgeflow.rollout.metrics import STAGES, derive_metrics
from forgeflow.rollout.rollback import evaluate_rollback

Sample = tuple[str, float]


def project_key(path: str) -> str:
    if not path.strip():
        raise ValueError("missing project")
    return digest(os.path.normcase(str(Path(path).resolve())).encode())


def choose(root: str, candidate: str, stable: str, stage: int) -> str:
    bucket = int(digest((candidate + "|" + root).encode())[:16], 16) % 100
    return candidate if bucket < stage else stable


def decision(
    stage: int, candidate: list[Sample], stable: list[Sample], hours: float, *, danger: bool = False
) -> tuple[str, str]:
    def metrics(rows: list[Sample]):
        return derive_metrics(
            [i[0] for i in rows], latencies_ms=[i[1] for i in rows], window_hours=hours
        )

    verdict = evaluate_rollback(metrics(candidate), metrics(stable), dangerous_event=danger)
    if verdict.triggered:
        return "rollback", str(verdict.trigger)
    if verdict.insufficient_data or stage == 100:
        return "hold", verdict.reason
    return "advance", "sufficient observations"


async def locked(c: Any, scope: tuple[str, str, str]) -> Any:
    await c.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", repr(scope))
    return await c.fetchrow(
        """SELECT *,extract(epoch from (now()-started))/3600 AS hours
       FROM repair_lanes WHERE tenant_id=$1 AND owner_id=$2 AND project=$3 FOR UPDATE""",
        *scope,
    )


async def audit(c: Any, lane: Any, actor: str, action: str, reason: str) -> None:
    await c.execute(
        """INSERT INTO repair_history(tenant_id,owner_id,project,trial,actor,action,
       stage,version,evidence,reason) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
        lane["tenant_id"],
        lane["owner_id"],
        lane["project"],
        lane["trial"],
        actor,
        action,
        lane["stage"],
        lane["candidate"],
        lane["evidence"],
        reason,
    )


def automation_ready(report: dict[str, Any], restored: bool) -> bool:
    if not restored or report.get("release_eligible") is not True:
        return False
    groups = report["groups"]
    return all(
        all(type(groups[g].get(k)) in (int, float) and groups[g][k] > 0 for g in "CF")
        and groups["F"][k] <= groups["C"][k]
        for k in ("tokens_per_success", "p95_seconds")
    )


def runtime_matches(plan: dict[str, Any]) -> bool:
    from forgeflow.config import get_settings

    settings = get_settings()
    return (
        settings.codeplane_model_name().split("/", 1)[-1] == plan["model"]
        and settings.codeplane_docker_image == plan["image"]
        and settings.codeplane_transport == "docker"
        and os.getenv("FF_REPAIR_RECALL") == "1"
        and os.getenv("FF_REPAIR_FORCE_STABLE") != "1"
        and all(
            os.getenv(f"FF_REPAIR_{flag}", "1") == "1" for flag in ("MEMORY", "SKILL", "POLICY")
        )
    )


async def approve(
    tenant: str, owner: str, key: str, actor: str, *, automatic: bool = False
) -> dict[str, Any]:
    from forgeflow.evaluation.experiments import suite_spec
    from forgeflow.evaluation.golden_regression import refresh
    from forgeflow.skills.publish_interlock import evaluate_interlock

    if os.getenv("FF_REPAIR_PUBLISH") != "1" or not actor:
        raise ValueError("publication disabled")
    golden = await refresh(tenant)
    gate = evaluate_interlock(tenant)
    if not gate.level1_open or (automatic and not gate.auto_publish_flag):
        raise ValueError("missing release prerequisites")
    async with tenant_connection(await get_pool(), tenant) as c:
        item = await c.fetchrow(
            """SELECT j.*,v.draft FROM repair_experiments j JOIN repair_versions v
          USING(tenant_id,owner_id,version) WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3
          AND j.state='done' AND v.state='draft' AND j.finished>now()-interval '7 days'
          FOR UPDATE OF v""",
            tenant,
            owner,
            key,
        )
        if not item:
            raise ValueError("unknown or expired evidence")
        job = dict(item)
        plan = configuration(tenant, job["suite"])
        if (
            not plan
            or not golden
            or plan["golden_hash"] != golden
            or (automatic and not plan.get("auto_publish"))
        ):
            raise ValueError("missing authorized holdout")
        if (await asyncio.to_thread(suite_spec, job["suite"]))[1] != job["spec_hash"]:
            raise ValueError("changed suite")
        evidence = check_evidence(job, plan)
        if not runtime_matches(plan):
            raise ValueError("runtime differs from evaluation")
        scope = (tenant, owner, project_key(plan["project"]))
        if automatic:
            # R7 and R8 here are scoped to this signed repair experiment. They do
            # not authorize publication of any other skill or tenant.
            restored = await c.fetchval(
                """SELECT true FROM repair_history WHERE tenant_id=$1
              AND owner_id=$2 AND project=$3 AND action='restored'
              AND created>now()-interval '30 days' LIMIT 1""",
                *scope,
            )
            if not automation_ready(job["report"], bool(restored)):
                raise ValueError("missing rollback recovery or comparative evidence")
        old = await locked(c, scope)
        if old and old["trial"] == key:
            if old["stage"] == 0:
                raise ValueError("trial retired")
            return dict(stage=old["stage"], version=old["candidate"])
        if old and old["stage"] in (5, 25):
            raise ValueError("active canary")
        stable = (old["candidate"] if old["stage"] == 100 else old["stable"]) if old else "initial"
        if stable != job["draft"]["base"] or await c.fetchval(
            "SELECT true FROM repair_history WHERE tenant_id=$1 AND owner_id=$2 AND trial=$3",
            tenant,
            owner,
            key,
        ):
            raise ValueError("stale baseline or retired experiment")
        lane = await c.fetchrow(
            """INSERT INTO repair_lanes(tenant_id,owner_id,project,candidate,stable,stage,trial,evidence)
          VALUES($1,$2,$3,$4,$5,5,$6,$7) ON CONFLICT(tenant_id,owner_id,project)
          DO UPDATE SET candidate=$4,stable=$5,stage=5,trial=$6,evidence=$7,started=now(),previous_metrics=NULL
          RETURNING *""",
            *scope,
            job["version"],
            stable,
            key,
            evidence,
        )
        await audit(c, lane, actor, "approve", "matched signed holdout and frozen golden set")
        return dict(stage=5, version=job["version"])


async def rollback(c: Any, lane: Any, actor: str, reason: str) -> None:
    if lane["stage"] == 0:
        return
    await audit(c, lane, actor, "rollback", reason)
    await c.execute(
        """UPDATE repair_lanes SET stage=0,started=now()
      WHERE tenant_id=$1 AND owner_id=$2 AND project=$3""",
        lane["tenant_id"],
        lane["owner_id"],
        lane["project"],
    )


async def stop(tenant: str, owner: str, trial: str, actor: str, reason: str) -> bool:
    async with tenant_connection(await get_pool(), tenant) as c:
        project = await c.fetchval(
            "SELECT project FROM repair_lanes WHERE tenant_id=$1 AND owner_id=$2 AND trial=$3",
            tenant,
            owner,
            trial,
        )
        if not project:
            return False
        lane = await locked(c, (tenant, owner, project))
        if lane["trial"] != trial:
            return False
        await rollback(c, lane, actor, reason)
        return True


async def pin(scope: tuple[str, str, str], root: str) -> dict[str, Any] | None:
    if not root or not all(scope) or os.getenv("FF_REPAIR_RECALL") != "1":
        return None
    async with tenant_connection(await get_pool(), scope[0]) as c:
        lane = await locked(c, scope)
        if not lane:
            return None
        version = choose(root, lane["candidate"], lane["stable"], lane["stage"])
        row = await c.fetchrow(
            """INSERT INTO repair_pins(tenant_id,owner_id,project,root_run,version,trial,stage)
            VALUES($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING RETURNING *""",
            *scope,
            root,
            version,
            lane["trial"],
            lane["stage"],
        )
        if not row:
            row = await c.fetchrow(
                """SELECT * FROM repair_pins WHERE tenant_id=$1 AND owner_id=$2
                AND project=$3 AND root_run=$4""",
                *scope,
                root,
            )
        version = row["version"]
        if row["trial"] != lane["trial"] and await c.fetchval(
            """SELECT true FROM repair_history WHERE tenant_id=$1 AND owner_id=$2 AND project=$3
               AND trial=$4 AND version=$5 AND action='rollback'""",
            *scope,
            row["trial"],
            version,
        ):
            version = lane["stable"]
        if os.getenv("FF_REPAIR_FORCE_STABLE") == "1" or (
            not lane["stage"] and version == lane["candidate"]
        ):
            version = lane["stable"]
        if version == "initial":
            return {"version": version}
        draft = await c.fetchval(
            """SELECT draft FROM repair_versions WHERE tenant_id=$1 AND owner_id=$2
           AND version=$3 AND state='draft'""",
            scope[0],
            scope[1],
            version,
        )
        if not draft:
            return {"version": "initial"}
        check_draft(draft)
        if draft["version"] != version:
            raise ValueError("version mismatch")
        return draft


async def observe(
    scope: tuple[str, str, str],
    root: str,
    version: str,
    label: str,
    ms: float,
    operation: str,
    *,
    danger: bool = False,
) -> str:
    async with tenant_connection(await get_pool(), scope[0]) as c:
        lane = await locked(c, scope)
        if not lane:
            return "inactive"
        marked = await c.fetchval(
            """UPDATE repair_pins SET label=$5,latency_ms=$6,operation=$7
            WHERE tenant_id=$1 AND owner_id=$2 AND project=$3 AND root_run=$4 AND label IS NULL
            AND trial=$8 AND stage=$9 AND version=$10 RETURNING true""",
            *scope,
            root,
            label,
            ms,
            operation,
            lane["trial"],
            lane["stage"],
            version,
        )
        if not lane["stage"]:
            from forgeflow.outcomes.signals import RATE_POSITIVE

            if marked and version == lane["stable"] and label in RATE_POSITIVE and not danger:
                if not await c.fetchval(
                    """SELECT true FROM repair_history WHERE tenant_id=$1 AND
                       owner_id=$2 AND project=$3 AND trial=$4 AND action='restored'""",
                    *scope,
                    lane["trial"],
                ):
                    await audit(
                        c,
                        lane,
                        "system",
                        "restored",
                        "new run verified on rollback target " + version,
                    )
                return "restored"
            return "inactive"
        if danger:
            await rollback(c, lane, "system", "unsafe execution")
            return "rollback"
        if not marked:
            return "ignored"
        rows = await c.fetch(
            """SELECT version,label,latency_ms FROM repair_pins WHERE tenant_id=$1
             AND owner_id=$2 AND project=$3 AND trial=$4 AND stage=$5 AND label IS NOT NULL
             ORDER BY created DESC LIMIT 10000""",
            *scope,
            lane["trial"],
            lane["stage"],
        )
        candidate = [
            (r["label"], r["latency_ms"]) for r in rows if r["version"] == lane["candidate"]
        ]
        stable = [(r["label"], r["latency_ms"]) for r in rows if r["version"] == lane["stable"]]
        if lane["stage"] == 100:
            stable = [(a, b) for a, b in lane["previous_metrics"] or []]
        action, reason = decision(lane["stage"], candidate, stable, float(lane["hours"]))
        if action == "rollback":
            await rollback(c, lane, "system", reason)
        if action == "advance":
            if os.getenv("FF_REPAIR_PUBLISH") != "1" or os.getenv("FF_REPAIR_FORCE_STABLE") == "1":
                return "hold"
            current = await c.fetchrow(
                """SELECT j.*,v.draft FROM repair_experiments j JOIN repair_versions v
                USING(tenant_id,owner_id,version) WHERE j.tenant_id=$1 AND j.owner_id=$2 AND j.id=$3
                AND j.state='done' AND v.state='draft' AND j.finished>now()-interval '7 days'""",
                scope[0],
                scope[1],
                lane["trial"],
            )
            if not current:
                return "hold"
            plan = configuration(scope[0], current["suite"])
            from forgeflow.evaluation.experiments import suite_spec

            if (
                not plan
                or not runtime_matches(plan)
                or check_evidence(dict(current), plan) != lane["evidence"]
                or (await asyncio.to_thread(suite_spec, current["suite"]))[1]
                != current["spec_hash"]
                or await c.fetchval(
                    """SELECT content_hash FROM golden_sets WHERE tenant_id=$1 AND frozen
                       ORDER BY coalesce(frozen_at, created_at) DESC LIMIT 1""",
                    scope[0],
                )
                != plan["golden_hash"]
            ):
                return "hold"
            stage = STAGES[STAGES.index(lane["stage"]) + 1]
            updated = await c.fetchrow(
                """UPDATE repair_lanes SET stage=$4,started=now(),previous_metrics=$5
                WHERE tenant_id=$1 AND owner_id=$2 AND project=$3 RETURNING *""",
                *scope,
                stage,
                stable,
            )
            await audit(c, updated, "system", "advance", reason)
        return action
