"""Publication status and owner-only repair experiment management."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from forgeflow.api.dependencies import get_current_user
from forgeflow.api.hub_deps import resolve_tenant
from forgeflow.rbac.models import UserContext

router = APIRouter()


@router.get("/interlock")
async def get_publish_interlock(tenant: str = Depends(resolve_tenant)) -> dict:
    """Return the tenant's publish-interlock status (R1–R8 + evidence).

    Payload (``InterlockStatus.to_dict``):

    * ``requirements`` — every R1–R8 probe outcome with its evidence
      reference (无证据则注明);
    * ``level1_open`` / ``level1_missing`` — the manual-approval channel
      (R1–R6) and its missing items;
    * ``auto_publish_flag`` — the tenant's ``evolution.auto_publish`` switch;
    * ``released`` / ``missing`` — whether the interlock is lifted (R1–R8 ∧
      flag) and which requirements are still unmet.
    """
    from forgeflow.skills.publish_interlock import evaluate_interlock

    return evaluate_interlock(tenant).to_dict()


class ExperimentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    suite: str = Field(default="example", pattern=r"^[A-Za-z0-9_-]{1,48}$")


def require_owner(user: UserContext = Depends(get_current_user)) -> str:
    from forgeflow.config import get_settings
    from forgeflow.experience.repair_store import enabled

    if not user.user_id or user.user_id == "anonymous":
        raise HTTPException(403, "Identity required")
    if not enabled() or get_settings().storage_backend != "postgres":
        raise HTTPException(409, "Repair learning requires enabled PostgreSQL storage")
    return user.user_id


@router.post("/preflight")
async def preflight(
    tenant: str = Depends(resolve_tenant), user: UserContext = Depends(get_current_user)
) -> dict:
    import asyncio
    import subprocess

    from forgeflow.sandbox.real_isolation import check_runtime

    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    try:
        return await asyncio.to_thread(check_runtime, tenant)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, "Docker preflight failed") from exc


@router.get("/versions")
async def repair_versions(
    tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> list[dict]:
    from forgeflow.experience.repair_store import list_versions

    return await list_versions(tenant, owner)


@router.get("/runs/{run_id}/lineage")
async def lineage(
    run_id: str, tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> list[dict]:
    from forgeflow.experience.repair_store import list_versions

    return await list_versions(tenant, owner, run_id)


@router.post("/runs/{run_id}/revoke")
async def revoke_source(
    run_id: str, tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> dict:
    from forgeflow.experience.repair_store import revoke

    await revoke(tenant, owner, run_id)
    return {"status": "revoked"}


@router.post("/experiments", status_code=202)
async def start_experiment(
    payload: ExperimentIn,
    tenant: str = Depends(resolve_tenant),
    owner: str = Depends(require_owner),
) -> dict:
    from forgeflow.evaluation.experiments import submit

    try:
        return {"id": await submit(tenant, owner, payload.version, payload.suite)}
    except (LookupError, ValueError, OSError) as exc:
        raise HTTPException(404, "Unknown draft or suite") from exc


@router.post("/experiments/{job_id}/retry", status_code=202)
async def retry_experiment(
    job_id: str, tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> dict:
    from forgeflow.evaluation.experiments import retry_failed

    if not await retry_failed(tenant, owner, job_id):
        raise HTTPException(409, "Experiment cannot be retried")
    return {"id": job_id}


@router.get("/experiments/{job_id}")
async def get_experiment(
    job_id: str, tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> dict:
    from forgeflow.evaluation.experiments import lookup

    row = await lookup(tenant, owner, job_id)
    if not row:
        raise HTTPException(404, "Unknown experiment")
    return row


@router.get("/experiments/{job_id}/patch")
async def get_patch(
    job_id: str,
    case: str,
    tenant: str = Depends(resolve_tenant),
    owner: str = Depends(require_owner),
) -> dict:
    import asyncio
    import os
    from pathlib import Path

    from forgeflow.evaluation.experiments import load_patch, lookup

    job = await lookup(tenant, owner, job_id)
    directory = os.getenv("FF_REPAIR_OUTPUT")
    if not job or not directory:
        raise HTTPException(404, "Patch unavailable")
    try:
        return {"patch": await asyncio.to_thread(load_patch, Path(directory), job, case)}
    except (OSError, KeyError, ValueError) as exc:
        raise HTTPException(404, "Patch unavailable or changed") from exc


@router.post("/experiments/{job_id}/approve")
async def approve_experiment(
    job_id: str,
    tenant: str = Depends(resolve_tenant),
    owner: str = Depends(require_owner),
    user: UserContext = Depends(get_current_user),
) -> dict:
    from forgeflow.rollout.repair import approve

    if user.role != "admin":
        raise HTTPException(403, "Administrator required")
    try:
        return await approve(tenant, owner, job_id, user.user_id)
    except (ValueError, OSError, KeyError) as exc:
        raise HTTPException(409, "Release evidence incomplete, stale or blocked") from exc


@router.post("/experiments/{job_id}/rollback")
async def rollback_experiment(
    job_id: str, tenant: str = Depends(resolve_tenant), owner: str = Depends(require_owner)
) -> dict:
    from forgeflow.rollout.repair import stop

    if not await stop(tenant, owner, job_id, owner, "owner requested rollback"):
        raise HTTPException(404, "No current rollout")
    return {"stage": 0}
