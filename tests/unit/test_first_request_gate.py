"""Enforce real, distinct first requests and check the non-polling SSE lifecycle."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage

from forgeflow.config import Settings
from forgeflow.models import provider
from forgeflow.runtime.token_stream import TokenStreamRegistry
from scripts.concurrent_study import cases
from scripts.first_request_gate import ARCHIVE, ENGINE, assess, compare_extra, load
from scripts.serve_parallel import command


async def test_wait_for_token_open_and_cancel() -> None:
    registry = TokenStreamRegistry()
    first, second = (
        asyncio.create_task(registry.wait_for_open("id", asyncio.Event())) for _ in range(2)
    )
    await asyncio.sleep(0)
    assert not first.done() and not second.done()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    token = registry.open("id")
    assert await asyncio.wait_for(second, 1) is token
    assert not registry._waiting
    assert await registry.wait_for_open("id", asyncio.Event()) is token
    registry.release("id")


async def test_bus_may_finish_before_or_after_subscription() -> None:
    for early in (False, True):
        registry = TokenStreamRegistry()
        event = asyncio.Event()
        task = asyncio.create_task(registry.wait_for_open("id", event))
        if not early:
            await asyncio.sleep(0)
        event.set()
        assert await asyncio.wait_for(task, 1) is None
        assert not registry._waiting


async def test_real_local_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            requests.append(
                (
                    self.path,
                    self.headers.get("Authorization"),
                    json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                )
            )
            if len(requests) == 3:
                self.send_response(307)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}
                ).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            monkeypatch.setenv("FF_LOCAL_BATCHING", "1")
            monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "temporary")
            monkeypatch.setenv(
                "OPENAI_COMPATIBLE_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1"
            )
            monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
            model = provider._build_openai_compatible(Settings.model_construct(), False)
            assert isinstance(model, provider.OpenAICompatibleChatModel)
            msgs = [HumanMessage(content="你好")]
            assert model.invoke(msgs).content == "ok"
            assert (await model.ainvoke(msgs)).content == "ok"
            with pytest.raises(provider.OpenAICompatibleError, match="307"):
                await model.ainvoke(msgs)
        finally:
            server.shutdown()
            thread.join(timeout=2)
    assert len(requests) == 3
    for path, auth, payload in requests:
        assert path == "/v1/chat/completions" and auth == "Bearer temporary"
        assert payload["cache_prompt"] is False and "temporary" not in str(payload)


def test_gate_uses_previous_median_and_recorded_quality() -> None:
    report = assess(load(ARCHIVE, "run"))
    assert report["limit_seconds"] == 0.4375
    assert report["accepted"] == 54 and report["calls"] == 39
    assert report["quality_passed"] and not report["all_rounds_within_target"]
    assert report["passed"] is False


def test_draft_is_optional_and_cache_stays_off(tmp_path: Path) -> None:
    file = tmp_path / "local"
    file.touch()
    base = command(file, file, 11517, 8, 4096, "local", pool=16384)
    draft = command(file, file, 11517, 8, 4096, "local", pool=16384, prompt_draft=True)
    assert "--spec-type" not in base
    assert draft[: len(base)] == base
    assert draft[draft.index("--spec-type") + 1] == "ngram-simple"
    assert "--no-cache-prompt" in draft and "--no-cache-idle-slots" in draft
    assert draft[draft.index("--cache-ram") + 1] == "0"
    assert "ngram-cache" not in draft


def test_model_returns_only_timing_and_draft_counts() -> None:
    counts = dict(draft_n=32, draft_n_accepted=21, cache_n=0)
    result = provider._parse_openai_response(
        dict(choices=[dict(message=dict(content="done"))], timings=dict(**counts, other=9))
    )
    assert result.generations[0].message.response_metadata["inference"] == counts


def test_previous_successes_are_required() -> None:
    cohort = load(ARCHIVE, "run")
    cohort[0]["rows"][0].update(answer="", ok=False)
    cohort[0]["ok"] -= 1
    report = assess(cohort)
    assert report["accepted"] == 53 > report["baseline_accepted"]
    assert not report["quality_passed"]


def test_disjoint_extra_tasks_and_paired_regression() -> None:
    assert len({c[1] for group in ("extended", "extra") for c in cases(group)}) == 36
    baseline = json.loads((ENGINE / "control.json").read_bytes())
    validation = json.loads((ENGINE / "validation.json").read_bytes())
    assert not compare_extra(baseline, validation)["regressions"]
    before = json.loads((ENGINE / "before-checks/validation.json").read_bytes())
    assert before["ok"] == baseline["ok"]
    assert len(compare_extra(baseline, before)["regressions"]) == 2
    row = validation["rows"][1]
    row.update(answer="", ok=False)
    validation["ok"] -= 1
    assert compare_extra(baseline, validation)["regressions"] == [row["prompt"].splitlines()[0]]


def test_archive_evidence_for_engine_comparison() -> None:
    for folder, stem in ((ENGINE, "run"), (ENGINE, "plain"), (ENGINE / "draft-only", "run")):
        cohort = load(folder, stem)
        assert assess(cohort)["previous_scores"] == dict(writing=18, repair=18, stats=18)
        for run in cohort:
            kept = sum(
                event.get("draft_n_accepted", 0)
                for row in run["rows"]
                for event in (row["report"] or row["review"] or {}).get("inference", [])
            )
            assert (kept > 0) == (stem == "run")


@pytest.mark.parametrize(
    "key",
    [
        "cache",
        "answer",
        "truncated_time",
        "inference",
        "duplicate",
        "score",
        "workload",
        "tests",
        "draft",
        "p95",
        "history",
    ],
)
def test_bad_measurements_cannot_pass(key: str) -> None:
    cohort = load(ARCHIVE, "run")
    run = cohort[0]
    row = run["rows"][0]
    if key == "cache":
        row["review"]["inference"][0]["cache_n"] = 1
    elif key == "answer":
        row["reused"] = True
    elif key == "truncated_time":
        run["seconds"] = 0.15
    elif key == "inference":
        row["review"]["inference"] = []
    elif key == "duplicate":
        cohort[1] = cohort[0]
    elif key == "score":
        row["answer"] = ""
    elif key == "workload":
        row["prompt"] = "different"
    elif key == "draft":
        row["review"]["inference"][0].update(draft_n=7, draft_n_accepted=8)
    elif key == "p95":
        run["p95_ms"] = 1
    elif key == "history":
        row["review"]["prior_tasks"] = 10
    else:
        run["rows"][2]["report"]["attempts"][-1]["result"]["test"] = "failed"
    with pytest.raises(ValueError):
        assess(cohort)
