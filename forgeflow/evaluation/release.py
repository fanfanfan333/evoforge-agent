"""Server-owned release contracts. Development scores never authorize routing."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from pathlib import Path
from typing import Any

from forgeflow.evaluation.repair import digest
from forgeflow.experience.outcome_labels import propose


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def seal(value: Any, secret: str) -> str:
    if len(secret) < 32:
        raise ValueError("missing release signing key")
    return hmac.new(secret.encode(), canonical(value), hashlib.sha256).hexdigest()


def validate(value: Any, signature: str, secret: str) -> None:
    if not hmac.compare_digest(seal(value, secret), signature):
        raise ValueError("invalid release evidence")


def check_draft(draft: dict[str, Any]) -> None:
    expected = propose([(r, {"label": draft["label"]}) for r in draft["sources"]])
    if not expected:
        raise ValueError("ineligible draft")
    expected["base"] = draft["base"]
    expected["version"] = digest((expected["version"] + expected["base"]).encode())
    if draft != expected:
        raise ValueError("candidate does not match its sources or rule version")


def disjoint(cases: list[dict[str, Any]], prior: list[dict[str, Any]]) -> None:
    seen: set[tuple[str, ...]] = set()

    def keys(c: dict[str, Any]) -> set[tuple[str, ...]]:
        fields = ("instance_id", "repository", "issue_id", "cluster", "sha", "patch_fingerprint")
        if not all(isinstance(c.get(k), str) and c[k].strip() for k in fields):
            raise ValueError("missing provenance")
        if not re.fullmatch("[a-f0-9]{40}", c["sha"]) or not re.fullmatch(
            "[a-f0-9]{64}", c["patch_fingerprint"]
        ):
            raise ValueError("invalid source fingerprint")
        repo = c["repository"].strip().lower()
        return {
            ("id", c["instance_id"]),
            ("issue", repo, c["issue_id"]),
            ("patch", c["patch_fingerprint"]),
            ("family", c["cluster"].strip().casefold()),
            ("revision", repo, c["sha"]),
        }

    for old in prior:
        seen.update(keys(old))
    for c in cases:
        current = keys(c)
        if seen & current:
            raise ValueError("issue family overlaps another partition")
        seen.update(current)


def configuration(tenant: str, suite: str) -> dict[str, Any] | None:
    name = os.getenv("FF_REPAIR_RELEASE_FILE")
    reserved = suite.lower().startswith("holdout-")
    if reserved and not name:
        raise ValueError("unregistered holdout")
    if not name or suite == "example":
        return None
    raw = Path(name).read_bytes()
    if digest(raw) != os.getenv("FF_REPAIR_RELEASE_SHA256"):
        raise ValueError("release manifest drift")
    plan = json.loads(raw)
    if plan["tenant"] != tenant or plan["suite"] != suite:
        if reserved or plan["suite"].casefold() == suite.casefold():
            raise ValueError("reserved suite")
        return None
    return plan


def verify_plan(
    job: dict[str, Any], paths: list[Path], image: str, model: str
) -> dict[str, Any] | None:
    plan = configuration(job["tenant_id"], job["suite"])
    if not plan:
        return None
    check_draft(job["draft"])
    cases = [json.loads(p.read_bytes()) for p in paths]
    disjoint(cases, plan["prior"])
    if (
        plan["purpose"] != "holdout"
        or not job["suite"].startswith("holdout-")
        or plan["ids"] != [case["instance_id"] for case in cases]
        or plan["version"] != job["version"]
        or plan["owner"] != job["owner_id"]
        or plan["spec_hash"] != job["spec_hash"]
        or plan["image"] != image
        or plan["model"] != model
        or len(cases) < 30
        or len({c["repository"].strip().lower() for c in cases}) < 3
        or not re.fullmatch("sha256:[a-f0-9]{64}", plan["golden_hash"])
        or not set(job["draft"]["sources"]) <= set(plan["training_runs"])
        or not plan["prior"]
    ):
        raise ValueError("unregistered experiment or insufficient coverage")
    return plan


def signed_result(
    job: dict[str, Any], report: dict[str, Any], plan: dict[str, Any], rows: list[dict[str, Any]]
) -> None:
    from forgeflow.evaluation.experiments import summarize

    ids = plan["ids"]
    if len(ids) < 30 or not rows or report.get("synthetic_sources") is not False:
        raise ValueError("insufficient evidence")
    paired = summarize(ids, rows)
    if any(report.get(k) != value for k, value in paired.items()):
        raise ValueError("submitted metrics disagree with original receipts")
    if any(
        r["model"] != plan["model"]
        or r["image"] != plan["image"]
        or r["purpose"] != "evaluation_only"
        or r["seed"] != 42
        or r["limit"] != 2048
        for r in rows
    ):
        raise ValueError("source or budget drift")
    report.update(
        purpose="holdout",
        release_eligible=paired["allowed"] is True
        and all(g["tokens"] is not None for g in paired["groups"].values()),
        trial=job["id"],
        tenant=job["tenant_id"],
        owner=job["owner_id"],
        version=job["version"],
        spec_hash=job["spec_hash"],
        plan_hash=digest(canonical(plan)),
        receipts_hash=digest(canonical(rows)),
        draft_hash=digest(canonical(job["draft"])),
    )
    report["signature"] = seal(report, os.getenv("FF_REPAIR_SIGNING_KEY", ""))


def check_evidence(job: dict[str, Any], plan: dict[str, Any]) -> str:
    report = dict(job["report"])
    validate(report, report.pop("signature", ""), os.getenv("FF_REPAIR_SIGNING_KEY", ""))
    check_draft(job["draft"])
    expected = dict(
        purpose="holdout",
        release_eligible=True,
        allowed=True,
        synthetic_sources=False,
        trial=job["id"],
        tenant=job["tenant_id"],
        owner=job["owner_id"],
        version=job["version"],
        spec_hash=job["spec_hash"],
        plan_hash=digest(canonical(plan)),
        draft_hash=digest(canonical(job["draft"])),
    )
    if (
        any(report.get(k) != v for k, v in expected.items())
        or report["missing"]
        or report["regressions"]
    ):
        raise ValueError("evidence is not applicable")
    return digest(canonical(report))
