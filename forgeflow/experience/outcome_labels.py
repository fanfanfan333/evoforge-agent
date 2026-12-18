"""Minimized, typed signals for the repair learner. No model-generated instruction is stored."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from forgeflow.security.injection_detector import detect_injection

RULES = {
    "boundary_failure": (
        "Boundary assertions failed on empty or extreme inputs.",
        "Reproduce empty and single-item inputs first, then check the normal path and its return type.",
        "reproduce_first",
    ),
    "ordering_failure": (
        "Assertions about order or duplicate handling failed.",
        "Trace equal keys and duplicates separately. Check ordering and multiplicity after the edit.",
        "regression_first",
    ),
    "encoding_failure": (
        "Text normalization or encoding assertions failed.",
        "Preserve valid Unicode and ASCII inputs. Check normalization at both boundaries.",
        "regression_first",
    ),
    "test_failure": (
        "A visible assertion failed after editing.",
        "Reproduce the failing assertion before editing. Trace the caller and test the "
        "boundary case together with the existing behavior.",
        "reproduce_first",
    ),
    "no_tests": (
        "No measured test verdict was available.",
        "Check collection and run the relevant tests before claiming a repair. "
        "If no checks run, report the missing evidence.",
        "verify_collection",
    ),
    "verified": (
        "Independent reproduction and regression checks passed.",
        "Preserve the original passing examples and add a separate reproduction for the bug.",
        "regression_first",
    ),
}


def accepted_observation(record: Any) -> dict[str, Any] | None:
    from forgeflow.skills.learning import verified_run

    if not verified_run(record) or detect_injection(record.intent).flagged:
        return None
    cp = record.codeplane
    tests = cp.get("tests") or {}
    if (
        cp.get("committed") is not True
        or tests.get("measured") is not True
        or tests.get("verdict") != "passed"
        or type(tests.get("passed")) is not int
        or tests["passed"] < 1
        or tests.get("failed") != 0
        or tests.get("errors") != 0
    ):
        return None
    if not any(
        t.get("tool") == "code.execute" and t.get("status") == "ok" and t.get("executed") is True
        for t in record.tool_invocations
    ):
        return None
    return {"label": "verified", "scope": "python_repair"}


def observation(
    code: dict[str, Any], status: str, evaluation: bool, intent: str
) -> dict[str, Any] | None:
    if evaluation or status != "failed" or not code or detect_injection(intent).flagged:
        return None
    tests = code.get("tests") or {}
    if (
        tests.get("errors")
        or type(tests.get("failed", 0)) is not int
        or any(code.get(k) for k in ("timed_out", "cancelled", "infra_error", "budget_exhausted"))
    ):
        return None
    if tests.get("verdict") == "failed" and tests.get("failed", 0) > 0:
        label = "test_failure"
        # Only the finite category crosses the storage boundary. Never persist case text.
        families = {
            "boundary_failure": {"empty", "zero", "missing", "boundary", "overflow", "underflow"},
            "ordering_failure": {"order", "ordered", "duplicate", "duplicates", "sort", "sorted"},
            "encoding_failure": {"unicode", "utf8", "ascii", "encoding", "normalize"},
        }
        names = tests.get("failed_cases") or []
        if isinstance(names, list):
            tokens = set(
                re.findall("[a-z0-9]+", " ".join(str(x)[:256] for x in names[:30]).lower())
            )
            matches = [family for family, keys in families.items() if tokens & keys]
            if len(matches) == 1:
                label = matches[0]
    elif tests.get("verdict") == "unmeasured":
        label = "no_tests"
    else:
        return None
    return {"label": label, "scope": "python_repair"}


def propose(rows: list[tuple[str, dict[str, Any]]]) -> dict[str, Any] | None:
    from forgeflow.skills.evolution_loop import EVOLVE_TRIGGER_MIN_FAILURES

    sources = sorted({key for key, _ in rows if key})
    if len(sources) < EVOLVE_TRIGGER_MIN_FAILURES:
        return None
    labels = {r["label"] for _, r in rows}
    if len(labels) != 1:
        return None
    label = labels.pop()
    if label not in RULES or label == "no_tests":
        return None
    memory, step, route = RULES[label]
    draft = {
        "sources": sources,
        "label": label,
        "memory": memory,
        "steps": [step],
        "route": route,
        "status": "draft",
        "permission_delta": [],
        "applies_when": "Python code repair with reproducible test evidence",
        "counterexample": "No collected assertions or environmental failure",
        "stop_when": "A previously passing check fails or verification is unavailable",
        "change": step,
    }
    draft["version"] = hashlib.sha256(json.dumps(draft, sort_keys=True).encode()).hexdigest()
    return draft


def INTERLOCK_PROBE() -> dict[str, Any]:
    signal = {"tests": {"verdict": "failed", "failed": 1}}
    ok = (
        observation(signal, "failed", False, "repair") is not None
        and observation(signal, "completed", False, "repair") is None
        and observation(signal, "failed", True, "repair") is None
        and observation({}, "failed", False, "repair") is None
    )
    from forgeflow.outcomes.labeler import derive_label
    from forgeflow.outcomes.signals import (
        ACCEPTED_EXPLICIT,
        UNKNOWN,
        is_miner_positive,
        success_rate,
    )

    unknown = derive_label(run_status="completed", hard_pass=None)
    ok = (
        ok
        and unknown == UNKNOWN
        and not is_miner_positive(unknown)
        and is_miner_positive(ACCEPTED_EXPLICIT)
        and success_rate([unknown]) is None
        and success_rate([unknown, ACCEPTED_EXPLICIT]) == 1.0
    )
    return {
        "ok": ok,
        "evidence": "未知结果不计成功，评测样本不回写" if ok else "无证据：结果标签自检失败",
    }
