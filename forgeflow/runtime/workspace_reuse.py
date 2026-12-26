"""Opt-in short replay for immutable workspace inputs. Only index run references."""

from __future__ import annotations

import json
import os
import time
from collections import OrderedDict
from threading import Lock
from typing import Any

from forgeflow.experience.workspace_examples import key
from forgeflow.workspace.store import get_workspace_store

_recent: OrderedDict[str, tuple[float, str, str]] = OrderedDict()
_lock = Lock()


def identity(ctx: Any, kind: str, intent: str, version: str) -> str:
    return key(json.dumps([ctx.tenant_id, ctx.user_id, ctx.role, kind, intent, version]))


def seconds() -> int:
    # The local planner must classify the current evidence, including retries.
    if os.getenv("FF_WORKSPACE_PLAN") == "1":
        return 0
    try:
        return max(0, min(300, int(os.environ.get("FF_WORKSPACE_REUSE_SECONDS", "0"))))
    except ValueError:
        return 0


def remember(token: str, run_id: str, answer: str) -> None:
    if token and seconds():
        with _lock:
            _recent[token] = time.monotonic(), run_id, key(answer)
            _recent.move_to_end(token)
            if len(_recent) > 256:
                _recent.popitem(last=False)


async def previous(token: str, ctx: Any, kind: str) -> tuple[str, dict[str, Any]] | None:
    ttl = seconds()
    if not token or not ttl:
        return None
    with _lock:
        hit = _recent.get(token)
    if not hit or time.monotonic() - hit[0] >= ttl:
        return None
    record = await get_workspace_store().get(ctx.tenant_id, hit[1])
    if (
        not record
        or record.status != "completed"
        or record.outcome != "success"
        or record.tenant_id != ctx.tenant_id
        or record.actor_user_id != ctx.user_id
        or record.actor_role != ctx.role
        or record.deleted_at
    ):
        return None
    llm = record.llm or {}
    info = llm.get("workspace_learning") or {}
    answer = (llm.get("final_answer") or {}).get("text")
    if (
        info.get("kind") != kind
        or not isinstance(answer, str)
        or not answer
        or key(answer) != hit[2]
    ):
        return None
    result: dict[str, Any] = {"kind": kind, "reused": True, "source_run": record.run_id}
    if kind == "migration":
        report = info.get("report") or {}
        if (
            report.get("outcome") != "verified"
            or "```diff\n" not in answer
            or "\n```" not in answer
        ):
            return None
        result["report"] = {
            k: report[k] for k in ("source", "candidate", "image", "outcome", "original")
        }
        answer = (
            "复用上次通过检查的补丁，本次未重跑测试。\n\n" + answer.rsplit("\n```", 1)[0] + "\n```"
        )
    elif kind == "brief":
        if info.get("review", {}).get("issues") != []:
            return None
    else:
        return None
    return answer, result
