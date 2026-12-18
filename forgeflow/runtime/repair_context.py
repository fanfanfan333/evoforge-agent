"""Private, permission-neutral repair guidance for approved project versions."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any

from forgeflow.config import get_settings
from forgeflow.evaluation.repair import digest
from forgeflow.rollout.repair import observe, pin, project_key

log = logging.getLogger(__name__)
SKILL = "repair-guidance"


def render(ctx: Any, draft: dict[str, Any]) -> str:
    from forgeflow.codeplane.runner.context_block import render_context_block

    v = draft["version"]
    memory = []
    skills = []
    if os.getenv("FF_REPAIR_MEMORY", "1") == "1":
        memory.append({"id": SKILL, "scope": "private", "content": draft["memory"]})
    steps = list(draft["steps"]) if os.getenv("FF_REPAIR_SKILL", "1") == "1" else []
    if os.getenv("FF_REPAIR_POLICY", "1") == "1":
        steps.append("Execution order: " + draft["route"])
    if steps:
        skills.append(
            {
                "id": SKILL,
                "name": "Python repair",
                "version": v,
                "steps": steps,
                "description": " ".join(steps),
                "instructions": " ".join(steps),
            }
        )
    ctx.injected_memory.extend(memory)
    ctx.injected_skills.extend(skills)
    return render_context_block({"skill_context": skills, "memory_context": memory})


async def attach(ctx: Any, task: Any, run: str) -> dict[str, Any] | None:
    if (
        os.getenv("FF_REPAIR_RECALL") != "1"
        or not ctx.user_id
        or ctx.user_id == "anonymous"
        or not ctx.tenant_id
        or getattr(task, "_functional_eval", False)
        or get_settings().storage_backend != "postgres"
        or task.context.get("instruction_draft")
    ):
        return None
    path = task.context.get("repo_path")
    if not isinstance(path, str) or not path.strip():
        return None
    try:
        project = project_key(path)
        root = (
            getattr(task, "_recovery_source", "")
            or task.context.get("parent_run_id")
            or task.context.get("continued_from_run_id")
            or run
        )
        draft = await pin((ctx.tenant_id, ctx.user_id, project), root)
        if draft is None:
            return None
        info = {
            "project": project,
            "root": root,
            "version": draft["version"],
            "adoption": "unknown",
        }
        if draft["version"] != "initial":
            block = render(ctx, draft)
            if not block:
                return None
            info.update(rank=1, context_hash=digest(block.encode()), route=draft["route"])
        return info
    except Exception:
        log.warning("Repair selection unavailable", exc_info=True)
        return None


async def delegate(parent: Any, child: Any, role: str, meta: dict[str, Any]) -> None:
    info = parent._repair_selection
    child._repair_selection = None
    child.injected_skills = [s for s in child.injected_skills if s.get("id") != SKILL]
    if role != "code_review" or meta.get("evaluation_only") or info["version"] == "initial":
        return
    if (parent.user_id, parent.tenant_id) != (child.user_id, child.tenant_id):
        return
    try:
        draft = await pin((parent.tenant_id, parent.user_id, info["project"]), info["root"])
        if not draft or draft["version"] != info["version"]:
            return
        block = render(child, draft)
        if block:
            meta["repair_selection"] = {
                "version": info["version"],
                "context_hash": digest(block.encode()),
                "role": role,
                "adoption": "unknown",
            }
    except Exception:
        log.warning("Repair delegation unavailable", exc_info=True)


async def finish(ctx: Any, record: Any) -> None:
    from forgeflow.outcomes.signals import ACCEPTED_IMPLICIT, FAILED_SYSTEM
    from forgeflow.skills.learning import verified_run

    info = ctx._repair_selection
    try:
        signal = record.llm.get("repair_signal")
        if signal:
            signal["base"] = info["version"]
        cp = record.codeplane
        injected = cp.get("injected") or {}
        used = any(
            s.get("id") == SKILL and s.get("version") == info["version"]
            for s in (injected.get("skills") or [])
            if isinstance(s, dict)
        ) or any(s.get("id") == SKILL for s in injected.get("memory", []) if isinstance(s, dict))
        ran = any(
            t.get("tool") == "code.execute" and t.get("executed") is True
            for t in record.tool_invocations
        )
        info["injected"] = used
        if ran:
            info["operation"] = "code.execute"
        if not ran or (info["version"] != "initial" and not used):
            return
        tests = cp.get("tests") or {}
        if tests.get("measured") is not True or tests.get("errors"):
            return
        if tests.get("verdict") == "passed" and tests.get("passed", 0) > 0 and verified_run(record):
            label = ACCEPTED_IMPLICIT
        elif (
            tests.get("failed", 0) > 0
            and tests.get("verdict") == "failed"
            and not tests.get("errors")
        ):
            label = FAILED_SYSTEM
        else:
            return
        ms = (
            datetime.fromisoformat(record.completed_at) - datetime.fromisoformat(record.created_at)
        ).total_seconds() * 1000
        if ms <= 0:
            return
        info["monitor"] = await observe(
            (ctx.tenant_id, ctx.user_id, info["project"]),
            info["root"],
            info["version"],
            label,
            ms,
            "code.execute",
        )
    except Exception:
        log.warning("Repair monitoring unavailable", exc_info=True)
