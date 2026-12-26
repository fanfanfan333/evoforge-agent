"""Run workspace code proposals on the same local, continuously batched model as text."""

from __future__ import annotations

import json
from typing import Any

from forgeflow.skills.import_migration import Failure, Move


def complete(
    prompt: str,
    measurements: list[dict[str, Any]],
    *,
    structured: bool = False,
    expression: bool = False,
) -> tuple[str, int]:
    from forgeflow.models.provider import OpenAICompatibleChatModel, get_model

    model = get_model()
    if not isinstance(model, OpenAICompatibleChatModel) or not model.local_batching:
        raise ValueError("code proposals require the configured local batch server")
    if expression:
        message = model.invoke(prompt, max_tokens=96, stop=["\n"])
    else:
        message = model.invoke(
            prompt, max_tokens=256 if structured else 768, json_object=structured
        )
    meta = message.response_metadata
    if meta.get("inference"):
        measurements.append(meta["inference"])
    count = message.usage_metadata["total_tokens"] if message.usage_metadata else 0
    if meta.get("finish_reason") != "stop" or not isinstance(message.content, str):
        return "", count
    return message.content, count


def migrate_import(
    issue: Failure, names: list[str], measurements: list[dict[str, Any]]
) -> tuple[Move | None, int]:
    answer, count = complete(
        f"Python 3.11 no longer exposes {issue.name} from {issue.module}. "
        f"Which standard library submodule now exports it and which of {names} moved there? "
        'Return only JSON {"target":"module.submodule","names":["symbol"]}.',
        measurements,
        structured=True,
    )
    try:
        data = json.loads(answer)
        moved = data["names"]
        if not isinstance(moved, list) or not set(moved).issubset(names) or issue.name not in moved:
            return None, count
        target = data["target"]
        if isinstance(target, str):
            return Move(issue.module, target, tuple(sorted(set(moved)))), count
    except (ValueError, KeyError, TypeError):
        pass
    return None, count
