"""On-demand repair runtime preflight. No database or Docker calls from status reads."""

from __future__ import annotations

import subprocess
import time
from typing import Any
from uuid import uuid4

from forgeflow.config import get_settings
from forgeflow.evaluation.repair import isolated_tests

_evidence: dict[str, tuple[float, str, str]] = {}

_CONTRACT = b"""
import os
from pathlib import Path
import pytest


def test_unprivileged():
    assert os.getuid() != 0
    assert not Path('/var/run/docker.sock').exists()
    assert not os.environ.get('GITHUB_TOKEN')
    assert not os.environ.get('POSTGRES_URL')


def test_read_only_root():
    assert os.statvfs('/').f_flag & os.ST_RDONLY
    with pytest.raises(OSError):
        Path('/forgeflow-probe').touch()


def test_no_external_interface():
    assert {p.name for p in Path('/sys/class/net').iterdir()} == {'lo'}
"""


def rollout_drill() -> dict[str, Any]:
    from forgeflow.outcomes.signals import ACCEPTED_EXPLICIT, FAILED_SYSTEM
    from forgeflow.rollout.controller import (
        apply_stage_decision,
        decide_stage,
        routed_version,
        set_tenant_rollout_enabled,
        start_rollout,
    )
    from forgeflow.rollout.metrics import derive_metrics
    from forgeflow.rollout.store import InMemoryRolloutStore

    store = InMemoryRolloutStore()
    tenant = "drill-" + uuid4().hex
    set_tenant_rollout_enabled(tenant, True)
    try:
        rollout = start_rollout(
            tenant,
            skill_id="repair",
            candidate_version="trial",
            incumbent_version="stable",
            stage_pct=100,
            store=store,
        )

        def route() -> str:
            return str(
                routed_version(tenant, skill_id="repair", seed="same", store=store)[
                    "serving_version"
                ]
            )

        before = route()
        decision = decide_stage(
            derive_metrics([FAILED_SYSTEM] * 50, window_hours=25),
            derive_metrics([ACCEPTED_EXPLICIT] * 50, window_hours=25),
            current_pct=100,
        )
        apply_stage_decision(tenant, rollout, decision, store=store)
        return dict(
            previous=before,
            serving_version=route(),
            action=decision.action,
            rollback_records=len(store.list_rollbacks(tenant, rollout.id)),
        )
    finally:
        set_tenant_rollout_enabled(tenant, False)


def check_runtime(tenant: str) -> dict[str, Any]:
    if not tenant:
        raise ValueError("tenant required")
    _evidence.pop(tenant, None)
    settings = get_settings()
    configured = settings.codeplane_docker_image
    image = subprocess.check_output(
        ["docker", "image", "inspect", configured, "--format", "{{.Id}}"], text=True, timeout=10
    ).strip()
    results = isolated_tests({}, _CONTRACT, image, timeout=30)
    drill = rollout_drill()
    if results == {
        "test_unprivileged": "passed",
        "test_read_only_root": "passed",
        "test_no_external_interface": "passed",
    }:
        _evidence[tenant] = (time.monotonic(), configured, image)
    return {
        "image": image,
        "tests": results,
        "offline_rollout": drill,
        "production_rollout_verified": False,
    }


def INTERLOCK_PROBE() -> dict[str, Any]:
    from forgeflow.skills.publish_interlock import probe_tenant

    entry = _evidence.get(probe_tenant.get())
    settings = get_settings()
    if (
        not entry
        or time.monotonic() - entry[0] > 900
        or settings.codeplane_transport != "docker"
        or settings.codeplane_docker_image != entry[1]
        or entry[1] != entry[2]
    ):
        return {
            "ok": False,
            "evidence": "无证据：需固定 Docker 镜像 ID、启用 docker 执行并完成当前租户隔离检查（15 分钟有效）",
        }
    return {"ok": True, "evidence": f"受限用户、只读根目录和网络隔离检查通过，镜像 {entry[2]}"}
