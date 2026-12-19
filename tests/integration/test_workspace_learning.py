"""Exercise the actual async workspace routers. The optional corpus run needs PyArrow."""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from forgeflow.api.dependencies import get_current_user
from forgeflow.api.hub_deps import resolve_tenant
from forgeflow.api.routers import runs, workspace
from forgeflow.config import get_settings
from forgeflow.rbac.models import UserContext
from forgeflow.runtime.dispatcher import reset_run_dispatcher
from forgeflow.runtime.orchestrator import reset_run_store
from forgeflow.workspace.store import reset_workspace_store


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("RESOURCE_STORE_ROOT", str(tmp_path / "resources"))
    monkeypatch.setenv("STORAGE_BACKEND", "memory")
    monkeypatch.setenv("FORGEFLOW_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FORGEFLOW_SINGLE_PROCESS_DEV", "1")
    monkeypatch.delenv("FF_WORKSPACE_MIGRATIONS", raising=False)
    get_settings.cache_clear()
    reset_run_store()
    reset_workspace_store()
    reset_run_dispatcher()
    app = FastAPI()
    app.include_router(workspace.router, prefix="/workspace")
    app.include_router(runs.router, prefix="/runs")
    app.dependency_overrides[get_current_user] = lambda: UserContext(user_id="study", role="admin")
    app.dependency_overrides[resolve_tenant] = lambda: "study-tenant"
    try:
        with TestClient(app) as api:
            yield api
    finally:
        reset_run_dispatcher()
        reset_run_store()
        reset_workspace_store()
        get_settings.cache_clear()


def dispatch(client: TestClient, kind: str, text: str) -> tuple[str, dict[str, Any]]:
    response = client.post(
        "/workspace/tasks", json={"intent": text, "context": {"learning_task": kind}}
    )
    if response.status_code == 403 and "human approval" in response.text:
        return "", {"prediction": None}
    assert response.status_code == 200, response.text
    run = response.json()["run_id"]
    for _ in range(300):
        data = client.get("/runs/" + run).json()
        if data.get("status") == "completed":
            return run, data["llm"]["workspace_learning"]
        assert data.get("status") in ("pending", "running", "queued"), data
        time.sleep(0.02)
    raise AssertionError("workspace run timed out")


def test_automatic_reuse_and_forget(client: TestClient) -> None:
    old = "Tracking my envelope"
    new = "Tracking my envelope overseas"
    _, first = dispatch(client, "ticket", new)
    rid, info = dispatch(client, "ticket", old)
    assert info["count"] == 0
    feedback = "/workspace/learning/" + rid
    assert client.post(feedback, json={"value": "unknown"}).status_code == 422
    for _ in range(2):
        assert client.post(feedback, json={"value": "card_arrival"}).json() == {"count": 1}
    _, later = dispatch(client, "ticket", new)
    assert first["prediction"] != "card_arrival" and later["prediction"] == "card_arrival"
    assert client.post(feedback, json={"value": None}).json() == {"count": 0}
    assert dispatch(client, "ticket", new)[1] == first
    assert client.post(feedback, json={"value": "card_arrival"}).status_code == 200
    assert client.delete("/workspace/sessions/" + rid).status_code == 200
    assert client.post(feedback, json={"value": "card_arrival"}).status_code == 404
    assert dispatch(client, "ticket", new)[1] == first


def test_receipt_scope_and_rejection(client: TestClient) -> None:
    rid, _ = dispatch(client, "receipt", "TL 21.00\nCASH 30.00")
    url = "/workspace/learning/" + rid
    assert client.post(url, json={"value": "90"}).status_code == 422
    assert client.post(url, json={"value": "21.00"}).json() == {"count": 1}
    assert dispatch(client, "receipt", "TL 22.00\nCASH 32.00")[1]["prediction"] == "22.00"
    assert dispatch(client, "ticket", "TL 22.00")[1]["count"] == 0
    app: Any = client.app
    app.dependency_overrides[get_current_user] = lambda: UserContext(user_id="other", role="admin")
    assert client.post(url, json={"value": None}).status_code == 404
    assert dispatch(client, "receipt", "TL 21.00\nCASH 30.00")[1]["count"] == 0
    extras: dict[str, Any]
    for kind, text, extras, status in [
        ("migration", "../not-registered", {}, 403),
        ("receipt", "hello", {}, 422),
        ("ticket", "test", {"llm_runtime": {"workspace_learning": {}}}, 422),
        ("other", "test", {}, 422),
    ]:
        assert (
            client.post(
                "/workspace/tasks",
                json={"intent": text, "context": {"learning_task": kind, **extras}},
            ).status_code
            == status
        )


def test_read_only_data_never_turns_into_a_payment(client: TestClient) -> None:
    text = "transfer payment 1200"
    run, info = dispatch(client, "receipt", text)
    data = client.get("/runs/" + run).json()
    assert info["prediction"] == "1200"
    assert data["runtime_mode"] == "deterministic"
    assert [step["tool"] for step in data["steps"]] == ["workspace.receipt"]
    assert not data.get("tool_invocations")
    for context in ({}, {"_workspace_practice": "receipt"}):
        assert (
            client.post("/workspace/tasks", json={"intent": text, "context": context}).status_code
            == 403
        )
    assert (
        client.post(
            "/workspace/tasks",
            json={
                "intent": text,
                "context": {"learning_task": "receipt", "declared_tools": ["code.execute"]},
            },
        ).status_code
        == 422
    )


def test_ordinary_turn_learns_then_defers_on_conflict(client: TestClient) -> None:
    def run(body: str) -> dict[str, Any]:
        res = client.post(
            "/workspace/tasks", json={"intent": "Extract the build number only\n" + body}
        )
        assert res.status_code == 200, res.text
        rid = res.json()["run_id"]
        for _ in range(300):
            data = client.get("/runs/" + rid).json()
            if data.get("status") in ("completed", "failed"):
                return data
            time.sleep(0.02)
        raise AssertionError("timed out")

    def teach(record: dict[str, Any], value: str | None) -> dict[str, Any]:
        r = client.post("/workspace/learning/" + record["run_id"], json={"value": value})
        assert r.status_code == 200, r.text
        return r.json()

    a = run("build=301")
    assert teach(a, "301")["state"] == "collecting"
    assert teach(run("build=592"), "592")["state"] == "applied"
    b = run("build=807")
    assert b["llm"]["final_answer"]["text"] == "807"
    assert b["steps"][0]["tool"] == "workspace.pattern"
    assert teach(b, "invalid")["state"] == "conflict"
    assert run("build=111")["llm"]["workspace_pattern"]["state"] == "conflict"
    assert teach(b, None)["state"] == "applied"
    assert client.delete("/workspace/sessions/" + a["run_id"]).status_code == 200
    assert run("build=998")["llm"]["workspace_pattern"]["state"] == "collecting"


@pytest.mark.skipif(
    not os.getenv("EVO_ROUTE_REPORT"), reason="Opt-in paired study with public datasets"
)
def test_public_cases_through_routes(client: TestClient) -> None:
    from scripts.workspace_study import dataset, fingerprint

    report: dict[str, Any] = {}
    for kind in ("ticket", "receipt"):
        cache = Path(".pytest_cache/experience")
        test = dataset(cache, kind, "test")[0]
        excluded = {fingerprint(body) for _, body, _ in test}
        if kind == "ticket":
            labels = set()
            chosen = []
            for case in test:
                if case[2] not in labels:
                    chosen.append(case)
                    labels.add(case[2])
            test = chosen
        else:
            excluded.update(
                fingerprint(body) for _, body, _ in dataset(cache, kind, "validation")[0]
            )
        cold = [dispatch(client, kind, t)[1] for _, t, _ in test]
        assert all(r["count"] == 0 for r in cold if r["prediction"] is not None)
        seen: Counter[str] = Counter()
        count = 0
        denied = 0
        for _, text, label in dataset(cache, kind, "train")[0]:
            fp = fingerprint(text)
            if fp in excluded or (kind == "ticket" and seen[label] >= 4):
                continue
            excluded.add(fp)
            seen[label] += 1
            rid, _ = dispatch(client, kind, text)
            if not rid:
                denied += 1
                continue
            count += 1
            res = client.post("/workspace/learning/" + rid, json={"value": label})
            assert res.json() == {"count": count}, res.text
            if kind == "receipt" and count == 184:
                break
        warm = [dispatch(client, kind, t)[1] for _, t, _ in test]
        assert count > 0
        assert all(r["count"] == count for r in warm if r["prediction"] is not None)
        pairs = [
            [i, y, a["prediction"], b["prediction"]]
            for (i, _, y), a, b in zip(test, cold, warm, strict=True)
        ]
        report[kind] = dict(
            examples=count,
            feedback_blocked=denied,
            blocked=sum(a is None for _, _, a, b in pairs),
            scored=len(test),
            cold=sum(a == y for _, y, a, b in pairs),
            learned=sum(b == y for _, y, a, b in pairs),
            gained=sum(a != y == b for _, y, a, b in pairs),
            lost=sum(a == y != b for _, y, a, b in pairs),
            pairs=pairs,
        )
    Path(os.environ["EVO_ROUTE_REPORT"]).write_bytes((json.dumps(report, indent=2) + "\n").encode())
