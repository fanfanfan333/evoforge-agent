"""Workspace BFF routes — the async dispatch + session surface (INC32 ADR-01/06).

Lives in the **same** FastAPI app as everything else (ADR-06): reusing the
existing RBAC / tenant / JWT / audit / rate-limit middleware and — crucially —
sharing the in-process ``RunEventBus`` + ``MemoryRunStore``, which a separate
process could not reach (the SSE stream and the running entity must live in one
address space).

Endpoints:
  * ``POST /workspace/tasks``           — async dispatch; returns the handle at once
  * ``GET  /workspace/sessions``        — group the tenant's runs into conversations
  * ``GET  /workspace/sessions/{sid}``  — one conversation's run headers
  * ``DELETE /workspace/sessions/{sid}`` — soft-delete a conversation (INC42 / Q4=A / Q5=B)

``POST /tasks`` (synchronous) is **unchanged** — the async lifecycle is exposed
only here (ADR-01). RBAC is gated by ``ROUTE_PERMISSION_MAP``'s ``/workspace``
entries (both added by INC32; the ``DELETE`` entry added by INC42; no existing
entry touched).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from forgeflow.api.dependencies import get_current_user
from forgeflow.api.hub_deps import resolve_tenant
from forgeflow.api.hub_schemas import (
    RunHandleResponse,
    SessionListResponse,
    SessionSummaryResponse,
    WorkspaceSessionDetailResponse,
    WorkspaceTaskCreateRequest,
)
from forgeflow.api.routers.tasks import _admission_guard
from forgeflow.config import get_settings
from forgeflow.governance.policy_engine import evaluate_task_entry
from forgeflow.rbac.models import UserContext
from forgeflow.runtime.attachments import (
    AttachmentTooLargeError,
    prepare_attachments,
)
from forgeflow.runtime.dispatcher import (
    RunCapacityError,
    RunIdempotencyConflict,
    RunStorageError,
    get_run_dispatcher,
)
from forgeflow.runtime.orchestrator import (
    RequestContext,
    TaskCreate,
    _is_code_task,
    get_run_store,
    strip_reserved_context,
)
from forgeflow.workspace.store import get_workspace_store

logger = logging.getLogger(__name__)
router = APIRouter()


def _request_digest(request: WorkspaceTaskCreateRequest) -> str:
    payload = request.model_dump(exclude={"request_key"})
    limit = int(get_settings().multimodal_max_bytes)
    for attachment in payload.get("attachments", []):
        encoded = attachment.get("data_base64") or ""
        if len(encoded) > 4 * ((limit + 2) // 3):
            raise AttachmentTooLargeError("附件超过大小限制")
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > limit:
            raise AttachmentTooLargeError("附件超过大小限制")
        attachment["data_base64"] = hashlib.sha256(raw).hexdigest()
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class LearningFeedback(BaseModel):
    value: str | None = Field(..., max_length=160)


@router.get("/learning/options")
async def learning_options(user: UserContext = Depends(get_current_user)) -> dict:
    from forgeflow.experience.ticket_categories import CATEGORIES
    from forgeflow.runtime.workspace_learning import projects

    return {"categories": CATEGORIES, "projects": list(projects(user.role))}


@router.post("/learning/{run_id}")
async def learning_feedback(run_id: str, change: LearningFeedback,
                            user: UserContext = Depends(get_current_user),
                            tenant: str = Depends(resolve_tenant)) -> dict:
    from forgeflow.runtime.dispatcher import load_run_header
    from forgeflow.runtime.workspace_learning import notebook

    record = await load_run_header(tenant, run_id)
    if not record or record.actor_user_id != user.user_id or record.tenant_id != tenant:
        raise HTTPException(404, "任务不存在")
    info = record.llm.get("workspace_learning")
    # A failed ordinary answer can be corrected explicitly. It is never
    # treated as a positive example just because the model generated it.
    if record.status in ("completed", "failed") and record.llm.get("workspace_pattern"):
        from forgeflow.experience.transformations import observe

        try:
            book = await asyncio.to_thread(notebook, tenant, user.user_id)
            return await asyncio.to_thread(observe, book, record.intent, run_id, change.value)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if (record.status != "completed" or not isinstance(info, dict)
            or info.get("kind") not in ("ticket", "receipt")
            or not any(s.get("step_id") == "workspace-learning" and s.get("status") == "ok"
                       and s.get("tool") == "workspace." + info["kind"]
                       for s in record.steps)):
        raise HTTPException(409, "缺少可学习的已完成任务记录")
    try:
        book = await asyncio.to_thread(notebook, tenant, user.user_id)
        count = await asyncio.to_thread(book.feedback, info["kind"], record.intent, run_id, change.value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"count": count}


@router.get("/identity")
async def workspace_identity(user: UserContext = Depends(get_current_user),
                             tenant: str = Depends(resolve_tenant)):
    return {"tenant_id": tenant, "user_id": user.user_id}


@router.get("/requests/{request_key}", response_model=RunHandleResponse)
async def get_request_run(request_key: str, user: UserContext = Depends(get_current_user),
                          tenant: str = Depends(resolve_tenant)):
    from forgeflow.runtime.dispatcher import load_run_header, request_run_id

    run_id = request_run_id(tenant, user.user_id, request_key)
    record = await load_run_header(tenant, run_id)
    if record is None or record.actor_user_id != user.user_id:
        raise HTTPException(status_code=404, detail="Run not found")
    return RunHandleResponse(run_id=run_id, thread_id=record.thread_id or run_id,
                             status=record.status, session_id=record.session_id,
                             parent_run_id=record.parent_run_id)


@router.post("/tasks", response_model=RunHandleResponse)
async def create_workspace_task(
    request: WorkspaceTaskCreateRequest,
    user: UserContext = Depends(get_current_user),
    tenant: str = Depends(resolve_tenant),
    # FastAPI injects Request. Direct calls from local clients omit it.
    http_request: Request = None,  # type: ignore[assignment]
):
    """Create a task and **dispatch it asynchronously**; return the handle now.

    Same admission + risk + attachment + code-gate checks as the synchronous
    ``POST /tasks`` (INC32 must not open a weaker door), but the run itself
    executes in the background so the caller can address it (SSE / Stop /
    artifacts) immediately.
    """
    request.context = strip_reserved_context(request.context)
    mode = request.context.get("learning_task")
    if "learning_task" in request.context:
        from forgeflow.experience.workspace_examples import candidates
        from forgeflow.runtime.workspace_learning import projects

        if (mode not in ("ticket", "receipt", "migration") or request.attachments
                or request.workflow_type != "generic" or not request.intent.strip()
                or len(request.intent) > 12000 or user.user_id == "anonymous"
                or request.context.keys() - {"learning_task", "continued_from_run_id", "parent_run_id"}):
            raise HTTPException(422, "请选择单项任务并输入纯文本")
        if mode == "migration" and request.intent not in await asyncio.to_thread(projects, user.role, request.intent):
            raise HTTPException(403, "仅能执行已授权的项目")
        if mode == "receipt":
            try:
                if not candidates(request.intent):
                    raise ValueError("小票中未找到金额")
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
    if "handoff_results" in request.context:
        from forgeflow.runtime.handoff import validate_handoff_results
        try:
            validate_handoff_results(request.context["handoff_results"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if request.session_id:
        previous = await get_workspace_store().list_session_runs(tenant, request.session_id)
        if not previous or any(r.actor_user_id != user.user_id for r in previous):
            raise HTTPException(status_code=404, detail="Session not found")

    # A parent relationship is an object reference, not just a label: attaching
    # to another user's run would disclose that it exists and let a new task
    # inherit its context. Resolve it through the same owner-scoped reader as
    # GET /runs/{id}, and return 404 so the id stays unconfirmable.
    parent_run_id = request.parent_run_id or str(
        request.context.get("parent_run_id") or ""
    )
    if parent_run_id:
        from forgeflow.runtime.dispatcher import load_run_header

        parent = await load_run_header(tenant, parent_run_id)
        if (
            parent is None
            or parent.tenant_id != tenant
            or parent.actor_user_id != user.user_id
        ):
            raise HTTPException(status_code=404, detail="Parent run not found")
    # Cross-project handoff source: same owner-scoped check as a parent.
    # This also hydrates the source into the in-process run store, so
    # the orchestrator's server-side derivation (``_codeplane_args``)
    # can find it even after a restart. A foreign / missing source is
    # a generic 404, never a disclosure of whose run it was.
    handoff_from = request.context.get("handoff_from_run_id")
    if handoff_from:
        if not isinstance(handoff_from, str) or not handoff_from.strip():
            raise HTTPException(status_code=422, detail="handoff_from_run_id 无效")
        from forgeflow.runtime.dispatcher import load_run_header

        source = await load_run_header(tenant, handoff_from.strip())
        if (
            source is None
            or source.tenant_id != tenant
            or source.actor_user_id != user.user_id
        ):
            raise HTTPException(status_code=404, detail="Handoff source run not found")
    # These two executors only read data. A word on a receipt isn't a request
    # to move money. The action is fixed here, never supplied by the caller.
    operation = {
        "ticket": "Classify one ticket locally",
        "receipt": "Read the total from one receipt locally",
    }.get(mode or "", request.intent)
    decision = await evaluate_task_entry(user.user_id, user.role, operation, tenant_id=tenant)
    if not decision.allowed:
        raise HTTPException(status_code=403, detail=decision.reason)
    if decision.requires_approval:
        raise HTTPException(
            status_code=403,
            detail=f"high-risk task requires human approval: {decision.reason}",
        )

    try:
        raw_digest = _request_digest(request) if request.request_key else None
    except AttachmentTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail="附件内容无效") from exc

    ctx = RequestContext(tenant_id=tenant, user_id=user.user_id, role=user.role)
    if request.request_key:
        from forgeflow.runtime.dispatcher import request_run_id
        from forgeflow.runtime.gate import check_code_permission, describe_code_denial
        from forgeflow.runtime.input_scope import InputReferenceError, prepare_input_scope

        raw_task = TaskCreate(intent=request.intent, title=request.title or request.intent[:60],
                              workflow_type=request.workflow_type, context=dict(request.context))
        try:
            await prepare_input_scope(raw_task, ctx)
        except InputReferenceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        if _is_code_task(raw_task, ctx) and not check_code_permission(user.role, "code.execute"):
            raise HTTPException(status_code=403, detail=describe_code_denial(user.role, "code.execute"))
        if request.session_id or request.parent_run_id:
            raise HTTPException(status_code=409, detail="幂等任务不支持指定会话或父任务")
        run_id = request_run_id(tenant, user.user_id, request.request_key)
        try:
            prior = await get_workspace_store().get(tenant, run_id)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="workspace storage unavailable") from exc
        if prior is not None:
            if prior.actor_user_id != user.user_id or prior.request_digest != raw_digest:
                raise HTTPException(status_code=409, detail="幂等键已用于不同任务或历史请求无法核验")
            raw_task.intent = prior.intent
            if _is_code_task(raw_task, ctx) and not check_code_permission(user.role, "code.execute"):
                raise HTTPException(status_code=403, detail=describe_code_denial(user.role, "code.execute"))
            return RunHandleResponse(run_id=run_id, thread_id=run_id, status=prior.status,
                                     session_id=prior.session_id, parent_run_id=prior.parent_run_id)

    # Replays remain available when admission of new work is paused.
    _admission_guard(request.workflow_type)

    try:
        prepared = await prepare_attachments(request.attachments, intent=request.intent)
    except AttachmentTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc

    task = TaskCreate(
        intent=prepared.intent,
        title=request.title or request.intent[:60],
        workflow_type=request.workflow_type,
        context=strip_reserved_context({**request.context, **prepared.context}),
    )
    if mode:
        task.context["_workspace_practice"] = mode

    # Parent relationships supplied by the workspace API are input references too.
    task.context["parent_run_id"] = request.parent_run_id or task.context.get("parent_run_id", "")
    from forgeflow.runtime.input_scope import InputReferenceError, prepare_input_scope

    try:
        await prepare_input_scope(task, ctx)
    except InputReferenceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    # INC27 — the code-plane gate is checked BEFORE dispatch so a role that may
    # start a run but may not drive the code agent is refused with no run record.
    from forgeflow.runtime.gate import check_code_permission, describe_code_denial

    if _is_code_task(task, ctx) and not check_code_permission(user.role, "code.execute"):
        raise HTTPException(
            status_code=403, detail=describe_code_denial(user.role, "code.execute")
        )

    if (not mode and not request.attachments and request.workflow_type == "generic"
            and user.user_id != "anonymous" and not _is_code_task(task, ctx)
            and not request.context.keys() - {"parent_run_id", "continued_from_run_id"}):
        from forgeflow.experience.transformations import recall, split_request
        from forgeflow.runtime.grounded import calculate, contract
        from forgeflow.runtime.orchestrator import resolve_agent_runtime_mode
        from forgeflow.runtime.workspace_learning import notebook

        standalone = not (request.context or request.session_id or parent_run_id)
        aggregate = getattr(http_request.state, "workspace_aggregate", None) if http_request else None
        if standalone and (aggregate is not None or calculate(task.intent) is not None):
            task.context["_workspace_practice"] = "statistics"
            if aggregate is not None:
                task.context["_workspace_aggregate"] = aggregate
        elif standalone and contract(task.intent) and resolve_agent_runtime_mode() in ("react", "llm"):
            task.context["_workspace_practice"] = "brief"
        elif split_request(task.intent):
            try:
                book = await asyncio.to_thread(notebook, tenant, user.user_id)
                pattern = await asyncio.to_thread(recall, book, task.intent)
                task.context["_workspace_pattern"] = pattern
                if pattern.get("state") == "applied":
                    task.context["_workspace_practice"] = "pattern"
            except Exception:
                logger.warning("Pattern lookup unavailable, running ordinary task", exc_info=True)
    idempotency: dict[str, str] = {}
    if request.request_key and raw_digest is not None:
        idempotency = {"request_key": request.request_key, "request_digest": raw_digest}
    try:
        handle = await get_run_dispatcher().dispatch(
            task, ctx, session_id=request.session_id, parent_run_id=request.parent_run_id,
            **idempotency,
        )
    except RunCapacityError as exc:
        raise HTTPException(
            status_code=503, detail=str(exc), headers={"Retry-After": "5"}
        ) from exc
    except RunStorageError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except RunIdempotencyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    logger.info(
        "workspace dispatch | run=%s session=%s parent=%s by=%s",
        handle.run_id,
        handle.session_id,
        handle.parent_run_id,
        user.user_id,
    )
    return RunHandleResponse(**handle.to_dict())


@router.get("/sessions", response_model=SessionListResponse)
async def list_sessions(
    limit: int = Query(20, ge=1, le=100),
    tenant: str = Depends(resolve_tenant),
    user: UserContext = Depends(get_current_user),
):
    """List the tenant's conversations (newest activity first)."""
    store = get_workspace_store()
    groups = await store.list_sessions(
        tenant, limit=limit, actor_user_id=user.user_id
    )
    items = [SessionSummaryResponse(**group) for group in groups]
    # ``total`` is the tenant's whole session count, not the page size:
    # ``list_sessions`` slices to ``limit``, so ``len(items)`` used to read
    # 20 for any tenant with >20 sessions (same bug ``/runs`` already fixed
    # by counting separately).
    total = await store.count_sessions(tenant, actor_user_id=user.user_id)
    return SessionListResponse(total=total, items=items)


@router.get("/sessions/{session_id}", response_model=WorkspaceSessionDetailResponse)
async def get_session(session_id: str, tenant: str = Depends(resolve_tenant),
                      user: UserContext = Depends(get_current_user)):
    """Fetch one conversation's run headers (oldest first)."""
    runs = await get_workspace_store().list_session_runs(tenant, session_id)
    if not runs or any(r.actor_user_id != user.user_id for r in runs):
        raise HTTPException(status_code=404, detail="Session not found")
    earliest = runs[0]
    return WorkspaceSessionDetailResponse(
        session_id=session_id,
        title=earliest.title or earliest.intent[:60],
        runs=[r.to_dict() for r in runs],
    )


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, tenant: str = Depends(resolve_tenant),
                         user: UserContext = Depends(get_current_user)):
    """Soft-delete one conversation and all of its runs (INC42 / Q4=A + Q5=B).

    Deleting history is a **soft delete**: every run of ``session_id`` for this
    tenant gets ``deleted_at = now`` and every read path then filters it out —
    the rows are **kept**, so the audit chain survives. ``tenant_id`` is a
    mandatory predicate inside ``soft_delete_session`` (a cross-tenant call can
    never touch another tenant's session).

    HTTP semantics are honest:
      * an existing session with ≥1 live run → **200** ``{session_id, deleted}``;
      * an unknown / already-deleted / cross-tenant session → **404**
        (``deleted == 0`` — honest, never a fabricated success);
      * a role without ``execute:workflows`` → **403** at the RBAC middleware
        (``("DELETE", "/workspace")`` → ``("execute", "workflows")``).

    RBAC is aligned with ``canExecute`` on the home page (Q6=A): only an
    identity that may start a task may delete one.
    """
    from forgeflow.config import get_settings
    owned = await get_workspace_store().list_session_runs(tenant, session_id)
    if not owned or any(r.actor_user_id != user.user_id for r in owned):
        raise HTTPException(status_code=404, detail="Session not found")
    records = owned if get_settings().openviking_sync_enabled else []
    deleted = await get_workspace_store().soft_delete_session(tenant, session_id, actor_user_id=user.user_id)
    if deleted == 0:
        raise HTTPException(status_code=404, detail="Session not found")
    # INC42 (P1 — FIX-1) — invalidate the **process-local** run cache so the soft
    # delete is immediately visible to ``GET /runs`` / ``GET /runs/{id}``.
    # ``soft_delete_session`` only flips ``deleted_at`` in ``workspace_runs``;
    # without this, a run this process created (``MemoryRunStore``) would still be
    # served and ``history.ts::mergeHistoryRuns`` lists the volatile ``GET /runs``
    # items first ⇒ the deleted session would "resurrect" on the home page. Only
    # the success branch (``deleted > 0``) invalidates; the 404 branch above must
    # never touch the store. ``workspace.py`` already imports from ``orchestrator``
    # at module scope (no new cycle — ``orchestrator`` imports ``workspace`` only
    # lazily inside functions).
    discarded = get_run_store().discard_session(session_id, tenant_id=tenant, actor_user_id=user.user_id)
    samples = [r.run_id for r in owned if (r.llm or {}).get("workspace_learning")
               or (r.llm or {}).get("workspace_pattern")]
    if samples:
        from forgeflow.runtime.workspace_learning import notebook

        book = await asyncio.to_thread(notebook, tenant, user.user_id)
        await asyncio.to_thread(book.forget_runs, samples)
    if records:
        from forgeflow.context.viking_history import revoke_history
        await revoke_history(tenant, records)
    logger.info(
        "workspace session soft-deleted | session=%s runs=%d discarded=%d",
        session_id,
        deleted,
        discarded,
    )
    return {"session_id": session_id, "deleted": deleted}
