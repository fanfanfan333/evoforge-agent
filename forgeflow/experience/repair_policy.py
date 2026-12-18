"""Offline selection between reviewed repair procedures, never autonomous publication."""

from __future__ import annotations

import json
from typing import Any

from forgeflow.evaluation.repair import digest
from forgeflow.experience.outcome_labels import RULES


def procedures() -> dict[str, list[str]]:
    choices: dict[str, list[str]] = {"baseline": []}
    for kind in ("test_failure", "verified"):
        memory, step, route = RULES[kind]
        choices[route] = [memory, step, "Execution order: " + route]
    return choices


def learn(training: list[dict[str, Any]], reserved: set[str]) -> dict[str, Any]:
    """Select the best observed procedure, breaking ties in favour of the baseline."""
    scores = {k: 0 for k in procedures()}
    used = set()
    for row in training:
        key = row["id"]
        if not key or key in reserved or key in used or row.get("purpose") != "training":
            raise ValueError("duplicate or reserved source")
        used.add(key)
        values = row["outcomes"]
        if set(values) != set(scores) or not set(values.values()) <= {
            "verified",
            "failed",
            "regression",
            "unmeasured",
        }:
            raise ValueError("incomplete observation")
        for name, value in values.items():
            scores[name] += {"verified": 1, "regression": -1}.get(value, 0)
    chosen = max(scores, key=lambda k: scores[k]) if len(used) >= 3 else "baseline"
    state = dict(
        sources=sorted(used),
        scores=scores,
        route=chosen,
        guidance=procedures()[chosen],
        release_eligible=False,
    )
    return {**state, "version": digest(json.dumps(state, sort_keys=True).encode())}
