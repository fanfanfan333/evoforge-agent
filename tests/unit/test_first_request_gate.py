"""Enforce real, distinct first requests and check the non-polling SSE lifecycle."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from langchain_core.messages import HumanMessage

from forgeflow.config import Settings
from forgeflow.models import provider
from forgeflow.runtime.token_stream import TokenStreamRegistry
from scripts.first_request_gate import ARCHIVE, assess, load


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


@pytest.mark.parametrize(
    "key",
    ["cache", "answer", "truncated_time", "inference", "duplicate", "score", "workload", "tests"],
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
    else:
        run["rows"][2]["report"]["attempts"][-1]["result"]["test"] = "failed"
    with pytest.raises(ValueError):
        assess(cohort)
