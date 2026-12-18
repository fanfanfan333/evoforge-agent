"""Requires an explicitly opted-in disposable migrated database."""

import asyncio
import os
from uuid import uuid4

import pytest

pytestmark = pytest.mark.skipif(os.getenv("FF_EVOLUTION_TEST") != "1", reason="disposable PG only")


async def review_regression(child, repo, selection):
    """Exercise an independent read-only role on a new, local Git change."""
    import json
    import subprocess
    import urllib.request

    from forgeflow.codeplane.runner.context_block import render_context_block
    from forgeflow.evaluation.repair import digest
    from forgeflow.runtime.delegation import ROLE_TOOLS
    from forgeflow.runtime.tool_handlers import git_diff_handler

    assert (
        "git.diff" in ROLE_TOOLS["code_review"] and "code.execute" not in ROLE_TOOLS["code_review"]
    )
    file = repo / "limit.py"
    original = "def within_limit(value, max_allowed):\n    return value <= max_allowed\n"
    file.write_bytes(original.encode())
    for args in (
        ["init", "-q"],
        ["add", "limit.py"],
        ["-c", "user.name=Fixture", "-c", "user.email=test@localhost", "commit", "-qm", "baseline"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    updated = original.replace("<=", "<").encode()
    file.write_bytes(updated)
    evidence = await git_diff_handler({"repo_path": str(repo), "paths": ["limit.py"]}, child)
    assert evidence["ok"] and "value <= max_allowed" in evidence["diff"]
    block = render_context_block(
        {"skill_context": child.injected_skills, "memory_context": child.injected_memory}
    )
    assert digest(block.encode()) == selection["context_hash"]
    model = os.environ["FF_EVOLUTION_REVIEW_MODEL"]
    prompt = (
        block + "\nReview this git diff. The allowed limit is inclusive. Find an integer pair "
        "value and max_allowed that produces a different result. Evaluate both lines "
        "for those inputs. expected is the original function result on the removed (-) line. "
        "actual is the patched function result on the added (+) line. Return JSON.\n"
        + evidence["diff"]
    )

    def ask():
        data = json.dumps(
            dict(
                model=model,
                messages=[dict(role="user", content=prompt)],
                options=dict(temperature=0, seed=42, num_predict=256),
                think=False,
                format={
                    "type": "object",
                    "properties": {
                        "value": {"type": "integer"},
                        "max_allowed": {"type": "integer"},
                        "expected": {"type": "boolean"},
                        "actual": {"type": "boolean"},
                    },
                    "required": ["value", "max_allowed", "expected", "actual"],
                    "additionalProperties": False,
                },
                stream=False,
            )
        ).encode()
        request = urllib.request.Request(
            "http://127.0.0.1:11434/api/chat",
            data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.load(response)

    response = await asyncio.to_thread(ask)
    example = json.loads(response["message"]["content"])
    value, limit = example["value"], example["max_allowed"]
    assert type(value) is int and type(limit) is int
    assert example["expected"] is (value <= limit) and example["actual"] is (value < limit)
    assert example["expected"] != example["actual"]
    assert file.read_bytes() == updated
    print(
        "Role transfer verified",
        json.dumps(
            dict(
                model=model,
                operation="git.diff",
                counterexample=example["value"],
                context_hash=selection["context_hash"],
                input_tokens=response["prompt_eval_count"],
                output_tokens=response["eval_count"],
            )
        ),
    )


async def browser_check(app, state, expected_hash=""):
    import socket

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    wrapper = FastAPI()
    wrapper.mount("/api", app)
    wrapper.mount("/assets", StaticFiles(directory="frontend/dist/assets"))

    @wrapper.get("/evals")
    async def page():
        return FileResponse("frontend/dist/index.html")

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(wrapper, log_level="error", lifespan="off"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            for _ in range(100):
                if server.started:
                    break
                await asyncio.sleep(0.02)
            assert server.started
            process = await asyncio.create_subprocess_exec(
                "node", "frontend/scripts/check-repair.mjs", url, state, expected_hash
            )
            assert await process.wait() == 0
        finally:
            server.should_exit = True
            await serving


@pytest.mark.asyncio
async def test_workspace_projection_to_experiment_api(tmp_path):
    import httpx
    from fastapi import FastAPI

    from forgeflow.api.dependencies import get_current_user
    from forgeflow.api.hub_deps import resolve_tenant
    from forgeflow.api.routers.evolution import router
    from forgeflow.database import close_pool
    from forgeflow.experience.repair_store import process_signal
    from forgeflow.rbac.models import UserContext
    from forgeflow.workspace.models import WorkspaceRunRecord
    from forgeflow.workspace.store import PgWorkspaceStore

    tenant = uuid4().hex
    store = PgWorkspaceStore()
    app = FastAPI()
    app.include_router(router, prefix="/evolution")
    app.dependency_overrides[resolve_tenant] = lambda: tenant
    app.dependency_overrides[get_current_user] = lambda: UserContext(user_id="local", role="admin")
    try:
        for evaluation in [True, False]:
            for _ in range(3):
                key = uuid4().hex
                await store.save(
                    WorkspaceRunRecord(
                        run_id=key,
                        session_id=key,
                        tenant_id=tenant,
                        actor_user_id="local",
                        status="failed",
                        outcome="failure",
                        llm={
                            "evaluation_only": evaluation,
                            "repair_signal": {"label": "test_failure"},
                        },
                    )
                )
            if evaluation:
                assert not await process_signal(tenant)
        while await process_signal(tenant):
            pass
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            versions = await client.get("/evolution/versions")
            assert versions.status_code == 200
            (v,) = versions.json()
            assert len(v["sources"]) == 3
            path = "/evolution/experiments"
            assert (
                await client.post(path, json={"version": v["version"], "score": 1})
            ).status_code == 422
            if os.getenv("FF_EVOLUTION_BROWSER") == "1":
                await browser_check(app, "start")
            job = await client.post(path, json={"version": v["version"]})
            assert job.status_code == 202
            url = path + "/" + job.json()["id"]
            assert (await client.get(url)).json()["state"] == "queued"
            assert (await client.post(url + "/retry")).status_code == 409
            assert (await client.get(url + "/patch", params={"case": "none"})).status_code == 404
            assert (await client.post(url + "/approve")).status_code == 409
            assert (await client.post(url + "/rollback")).status_code == 404
            if image := os.getenv("FF_EVOLUTION_LIVE_IMAGE"):
                import sys

                worker = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "scripts.repair_worker",
                    "--tenant",
                    tenant,
                    "--image",
                    image,
                    "--output",
                    str(tmp_path),
                    "--paired-only",
                    "--once",
                )
                assert await worker.wait() == 0
                result = (await client.get(url)).json()
                assert result["state"] == "done", result
                assert (await client.post(url + "/retry")).status_code == 409
                report = result["report"]
                assert report["release_eligible"] is False
                assert report["version"] == v["version"]
                assert set(report["groups"]) == {"C", "F"}
                assert not report["missing"]
                os.environ["FF_REPAIR_OUTPUT"] = str(tmp_path)
                try:
                    for case, patch in report["patches"].items():
                        from forgeflow.evaluation.repair import digest

                        response = await client.get(url + "/patch", params={"case": case})
                        assert digest(response.json()["patch"].encode()) == patch["hash"]
                    if os.getenv("FF_EVOLUTION_BROWSER") == "1":
                        await browser_check(
                            app, "done", next((e["hash"] for e in report["patches"].values()), "")
                        )
                finally:
                    os.environ.pop("FF_REPAIR_OUTPUT", None)
                print("Worker paired outcomes", report["cases"])
    finally:
        await close_pool()


@pytest.mark.asyncio
@pytest.mark.parametrize("emergency", [True, False], ids=["emergency", "regression"])
async def test_signed_canary_pinning_role_transfer_and_rollback(monkeypatch, tmp_path, emergency):
    import hashlib
    import json
    import subprocess

    from forgeflow.codeplane.runner.context_block import render_context_block
    from forgeflow.config import get_settings
    from forgeflow.database import close_pool, get_pool, tenant_connection
    from forgeflow.evaluation import experiments
    from forgeflow.evaluation.golden_registry import GoldenCase, GoldenSet, get_golden_registry
    from forgeflow.evaluation.release import signed_result, verify_plan
    from forgeflow.experience.repair_store import enqueue, list_versions, process_signal, revoke
    from forgeflow.outcomes.signals import ACCEPTED_EXPLICIT, FAILED_SYSTEM
    from forgeflow.rollout.repair import approve, choose, observe, pin, project_key, stop
    from forgeflow.runtime.orchestrator import RequestContext, TaskCreate
    from forgeflow.runtime.repair_context import attach
    from forgeflow.sandbox.real_isolation import check_runtime
    from forgeflow.skills import publish_interlock

    tenant = uuid4().hex
    owner = "test-admin"
    scope = (tenant, owner, project_key(str(tmp_path)))
    secret = "s" * 32
    monkeypatch.setenv("FF_REPAIR_RECALL", "1")
    monkeypatch.setenv("FF_REPAIR_SIGNING_KEY", secret)
    monkeypatch.setenv("FF_REPAIR_PUBLISH", "1")
    try:
        pool = await get_pool()
        async with tenant_connection(pool, tenant) as c:
            for k in "abc":
                await enqueue(c, tenant, owner, k, {"label": "test_failure"})
        for _ in range(3):
            await process_signal(tenant)
        v = (await list_versions(tenant, owner))[0]["version"]
        # These fixtures are only for exercising the publication protocol in a disposable DB.
        image_name = os.getenv("FF_EVOLUTION_GATE_IMAGE") or os.getenv("FF_EVOLUTION_LIVE_IMAGE")
        if not image_name:
            pytest.skip("supply a local Docker image for the real isolation check")
        image = subprocess.check_output(
            ["docker", "image", "inspect", image_name, "--format", "{{.Id}}"], text=True
        ).strip()
        settings = get_settings()
        monkeypatch.setattr(settings, "codeplane_docker_image", image)
        monkeypatch.setattr(settings, "codeplane_transport", "docker")
        model = settings.codeplane_model_name().split("/", 1)[-1]
        suite = "holdout-fixture"
        cases = tmp_path / suite
        cases.mkdir()
        monkeypatch.setenv("FF_REPAIR_SUITES", str(tmp_path))

        def case(n):
            return dict(
                instance_id=str(n),
                repository=f"fixture/{n % 3}",
                issue_id=str(n),
                cluster=f"fixture-{n}",
                sha=f"{n:040x}",
                patch_fingerprint=f"{n:064x}",
                contract="checks.py",
            )

        (cases / "checks.py").write_text("def test_contract(): assert True\n")
        for n in range(30):
            (cases / f"{n:02}.json").write_text(json.dumps(case(n)))
        paths, spec_hash = experiments.suite_spec(suite)
        frozen = await get_golden_registry().import_set(
            GoldenSet(
                tenant_id=tenant,
                name="isolated-gate-test",
                cases=[
                    GoldenCase(case_id=f"gate-{i}", source_doc_fingerprint=f"fixture-{i}")
                    for i in range(20)
                ],
            ),
            actor_role="admin",
            require_min_cases=20,
        )
        plan = dict(
            tenant=tenant,
            owner=owner,
            suite=suite,
            version=v,
            spec_hash=spec_hash,
            purpose="holdout",
            training_runs=list("abc"),
            prior=[case(i) for i in (31, 32, 33)],
            repositories={f"fixture/{i}": str(tmp_path / f"fixture{i}") for i in range(3)},
            ids=[str(i) for i in range(30)],
            model=model,
            image=image,
            golden_hash=frozen.content_hash,
            project=str(tmp_path),
        )
        path = tmp_path / "release.json"
        path.write_text(json.dumps(plan))
        monkeypatch.setenv("FF_REPAIR_RELEASE_FILE", str(path))
        monkeypatch.setenv(
            "FF_REPAIR_RELEASE_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
        )
        key = await experiments.submit(tenant, owner, v, suite)
        job = await experiments.claim(tenant)
        assert verify_plan(job, paths, image, model) == plan
        rows = [
            dict(
                variant=g,
                instance_id=i,
                model=model,
                image=image,
                purpose="evaluation_only",
                sha=i,
                manifest_hash=i,
                contract_hash=i,
                targets=["bug"],
                seed=42,
                limit=2048,
                before={"bug": "failed"},
                after={"bug": "passed" if g == "F" else "failed"},
                patch_hash="a" * 64,
                input_tokens=12,
                output_tokens=16,
                elapsed=1,
            )
            for i in plan["ids"]
            for g in ("C", "F")
        ]
        report = dict(**experiments.summarize(plan["ids"], rows), synthetic_sources=False)
        signed_result(job, report, plan, rows)
        assert await experiments.complete(job, report)
        with pytest.raises(ValueError):
            await approve(tenant, owner, key, owner)

        await asyncio.to_thread(check_runtime, tenant)
        assert publish_interlock.evaluate_interlock(tenant).level1_open
        assert not publish_interlock.evaluate_interlock(uuid4().hex).level1_open
        with pytest.raises(ValueError):
            await approve(tenant, owner, key, "system", automatic=True)
        assert (await approve(tenant, owner, key, owner))["stage"] == 5
        assert (await approve(tenant, owner, key, owner))["stage"] == 5
        root = next(str(i) for i in range(10000) if choose(str(i), v, "initial", 5) == v)
        assert (await pin(scope, root))["version"] == v
        assert await pin((tenant, "other", scope[2]), root) is None
        ctx = RequestContext(tenant_id=tenant, user_id=owner)
        task = TaskCreate(intent="Repair Python code", context={"repo_path": str(tmp_path)})
        info = await attach(ctx, task, root)
        assert info["version"] == v
        from forgeflow.runtime.repair_context import delegate

        ctx._repair_selection = info
        child = RequestContext(tenant_id=tenant, user_id=owner)
        meta = {}
        await delegate(ctx, child, "code_review", meta)
        assert meta["repair_selection"]["version"] == v and child.injected_skills
        if emergency and os.getenv("FF_EVOLUTION_REVIEW_MODEL"):
            await review_regression(child, tmp_path, meta["repair_selection"])
        unrelated = RequestContext(tenant_id=tenant, user_id="unrelated")
        await delegate(ctx, unrelated, "code_review", {})
        assert not unrelated.injected_skills
        assert "Reproduce" in render_context_block({"skill_context": ctx.injected_skills})
        task._functional_eval = True
        assert not await attach(RequestContext(tenant_id=tenant, user_id=owner), task, root)
        assert await observe(scope, root, v, ACCEPTED_EXPLICIT, 10, "code.execute") == "hold"
        assert await observe(scope, root, v, ACCEPTED_EXPLICIT, 10, "code.execute") == "ignored"
        # Only the disposable fixture advances the clock and seeds technical observations.
        for stage, next_stage in ((5, 25), (25, 100)):
            async with tenant_connection(pool, tenant) as c:
                await c.execute(
                    "UPDATE repair_lanes SET started=now()-interval '25 hours' WHERE tenant_id=$1",
                    tenant,
                )
                for version in (v, "initial"):
                    await c.execute(
                        """INSERT INTO repair_pins(tenant_id,owner_id,project,root_run,version,
                         trial,stage,label,latency_ms) SELECT $1,$2,$3,md5(random()::text),$4,$5,$6,$7,10
                         FROM generate_series(1,90)""",
                        *scope,
                        version,
                        key,
                        stage,
                        ACCEPTED_EXPLICIT,
                    )
            if stage == 5:
                # A changed runtime after approval must not widen exposure.
                original_model = settings.codeplane_model
                monkeypatch.setattr(settings, "codeplane_model", "ollama_chat/unregistered")
                drift = await pin(scope, "model-drift")
                assert (
                    await observe(
                        scope,
                        "model-drift",
                        drift["version"],
                        ACCEPTED_EXPLICIT,
                        10,
                        "code.execute",
                    )
                    == "hold"
                )
                monkeypatch.setattr(settings, "codeplane_model", original_model)
                with monkeypatch.context() as flags:
                    flags.setenv("FF_REPAIR_POLICY", "0")
                    drift = await pin(scope, "policy-drift")
                    assert (
                        await observe(
                            scope,
                            "policy-drift",
                            drift["version"],
                            ACCEPTED_EXPLICIT,
                            10,
                            "code.execute",
                        )
                        == "hold"
                    )
            new_root = "stage-" + str(stage)
            current = await pin(scope, new_root)
            assert (
                await observe(
                    scope, new_root, current["version"], ACCEPTED_EXPLICIT, 10, "code.execute"
                )
                == "advance"
            )
            assert (await experiments.lookup(tenant, owner, key))["stage"] == next_stage
        assert (await pin(scope, "fresh-full-traffic"))["version"] == v
        if emergency:
            assert (
                await observe(scope, root, v, ACCEPTED_EXPLICIT, 10, "code.execute", danger=True)
                == "rollback"
            )
        else:
            async with tenant_connection(pool, tenant) as c:
                await c.execute(
                    "UPDATE repair_lanes SET started=now()-interval '25 hours' WHERE tenant_id=$1",
                    tenant,
                )
            for n in range(30):
                failed_root = f"failure-{n}"
                assert (await pin(scope, failed_root))["version"] == v
                result = await observe(scope, failed_root, v, FAILED_SYSTEM, 10, "code.execute")
                assert result == ("hold" if n < 29 else "rollback")
        assert await stop(tenant, owner, key, owner, "repeat")
        assert (await pin(scope, root))["version"] == "initial"
        paused = RequestContext(tenant_id=tenant, user_id=owner)
        await delegate(ctx, paused, "code_review", {})
        assert not paused.injected_skills
        assert not paused.injected_memory
        assert (await pin(scope, "another"))["version"] == "initial"
        assert (
            await observe(scope, "another", "initial", ACCEPTED_EXPLICIT, 10, "code.execute")
            == "restored"
        )
        async with tenant_connection(pool, tenant) as c:
            assert (
                await c.fetchval(
                    "SELECT count(*) FROM repair_history WHERE tenant_id=$1 AND action='rollback'",
                    tenant,
                )
                == 1
            )
        await revoke(tenant, owner, "a")
        with pytest.raises(ValueError):
            await approve(tenant, owner, key, owner)
    finally:
        await close_pool()


@pytest.mark.asyncio
async def test_replayed_failures_one_candidate_scoped_and_revocable():
    from forgeflow.database import close_pool, get_pool, tenant_connection
    from forgeflow.experience.repair_store import enqueue, list_versions, process_signal, revoke

    tenant = uuid4().hex
    pool = await get_pool()
    try:
        async with tenant_connection(pool, tenant) as conn:
            for key in ("a", "b", "c", "c"):
                await enqueue(
                    conn, tenant, "actor", key, {"label": "test_failure", "scope": "python_repair"}
                )
        await asyncio.gather(*(process_signal(tenant) for _ in range(6)))
        versions = await list_versions(tenant, "actor")
        assert len(versions) == 1
        assert versions[0]["sources"] == ["a", "b", "c"]
        assert not await list_versions(tenant, "other")
        assert not await list_versions("another", "actor")
        await revoke(tenant, "actor", "b")
        assert not await list_versions(tenant, "actor")
    finally:
        await close_pool()


@pytest.mark.asyncio
async def test_experiment_fences_and_revocation():
    from forgeflow.database import close_pool, get_pool, tenant_connection
    from forgeflow.evaluation.experiments import claim, complete, lookup, schedule_drafts, submit
    from forgeflow.experience.repair_store import enqueue, list_versions, process_signal, revoke

    tenant = uuid4().hex
    try:
        async with tenant_connection(await get_pool(), tenant) as conn:
            for k in "abc":
                await enqueue(conn, tenant, "actor", k, {"label": "test_failure"})
        for _ in range(3):
            await process_signal(tenant)
        version = (await list_versions(tenant, "actor"))[0]["version"]
        assert await schedule_drafts(tenant, "example") == 1
        assert await schedule_drafts(tenant, "example") == 0
        job = await submit(tenant, "actor", version, "example")
        assert (await list_versions(tenant, "actor"))[0]["latest_job"] == job
        assert job == await submit(tenant, "actor", version, "example")
        assert not await lookup(tenant, "other", job)
        one = await claim(tenant)
        assert one and not await claim(tenant)
        assert not await complete({**one, "fence": 0}, {})
        async with tenant_connection(await get_pool(), tenant) as conn:
            await conn.execute(
                "UPDATE repair_experiments SET lease_until=now()-interval '1 minute' WHERE tenant_id=$1",
                tenant,
            )
        two = await claim(tenant)
        assert two and two["fence"] == one["fence"] + 1
        assert not await complete(one, {})
        from forgeflow.evaluation.experiments import retry_failed

        assert not await retry_failed(tenant, "actor", job)
        assert await complete(two, {"error": "URLError"}, failed=True)
        assert not await retry_failed(tenant, "other", job)
        assert await retry_failed(tenant, "actor", job)
        assert not await retry_failed(tenant, "actor", job)
        third = await claim(tenant)
        assert third and third["fence"] == 3
        assert not await complete(two, {})
        await revoke(tenant, "actor", "a")
        assert not await complete(third, {})
        assert not await lookup(tenant, "actor", job)
    finally:
        await close_pool()
