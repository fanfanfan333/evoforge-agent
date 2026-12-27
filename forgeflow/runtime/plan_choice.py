"""Use a short local decode to rank bounded alternatives derived from this request."""

from __future__ import annotations

from typing import Any


def choose(
    prompt: str, size: int, inference: list[dict[str, Any]], model: Any = None
) -> tuple[int | None, int]:
    from forgeflow.models.provider import get_model

    model = model or get_model()
    if not getattr(model, "local_batching", False) or not 2 <= size <= 8:
        raise ValueError("plan selection requires a local batch server and bounded alternatives")
    # A classification has a fixed width of one token. The first forward pass
    # produces the entire label. Free-form generation still requires EOS.
    reply = model.invoke(prompt, max_tokens=1, choice_count=size)
    meta = reply.response_metadata
    label = reply.content if isinstance(reply.content, str) else ""
    timing = meta.get("inference") or {}
    total = (reply.usage_metadata or {}).get("total_tokens", 0)
    valid = (
        meta.get("finish_reason") in {"stop", "length"}
        and timing.get("predicted_n") == 1
        and timing.get("cache_n") == 0
        and len(label) == 1
        and label in "ABCDEFGH"[:size]
    )
    if timing:
        inference.append({**timing, "options": size, "selection": label if valid else ""})
    return (ord(label) - 65 if valid else None), total
