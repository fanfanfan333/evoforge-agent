"""Exercise the opt-in ASGI path without buffering the event stream."""

import asyncio

import pytest

from forgeflow.middleware.inline import InlineHTTP

pytestmark = pytest.mark.asyncio


def scope(method="GET", path="/health"):
    return dict(
        type="http",
        method=method,
        path=path,
        query_string=b"",
        headers=[],
        scheme="http",
        server=("localhost", 80),
        client=("127.0.0.1", 10000),
    )


async def disconnected():
    return {"type": "http.disconnect"}


async def test_downstream_send_waits_for_the_actual_socket():
    blocked, release = asyncio.Event(), asyncio.Event()
    messages = []
    resumed = []

    async def send(event):
        if event.get("body") == b"data: one\n\n":
            blocked.set()
            await release.wait()
        messages.append(event)

    async def stream(_, receive, push):
        await push(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"set-cookie", b"a=b"), (b"set-cookie", b"c=d")],
            }
        )
        await push({"type": "http.response.body", "body": b"data: one\n\n", "more_body": True})
        resumed.append(release.is_set())
        await push({"type": "http.response.body", "body": b"data: [DONE]\n\n"})

    pending = asyncio.create_task(InlineHTTP(stream)(scope(), disconnected, send))
    try:
        await asyncio.wait_for(blocked.wait(), 2)
        await asyncio.sleep(0)
    finally:
        release.set()
        await asyncio.wait_for(pending, 2)
    assert resumed == [True]
    assert [v for k, v in messages[0]["headers"] if k == b"set-cookie"] == [b"a=b", b"c=d"]
    assert [m["body"] for m in messages[1:]] == [b"data: one\n\n", b"data: [DONE]\n\n"]


@pytest.mark.parametrize("started", [False, True])
async def test_preserve_original_handler_exception(started):
    async def fail(_, receive, send):
        if started:
            await send({"type": "http.response.start", "status": 200})
        raise ValueError("original failure")

    async def sink(_):
        pass

    with pytest.raises(ValueError, match="original failure"):
        await asyncio.wait_for(InlineHTTP(fail)(scope(), disconnected, sink), 2)


async def test_disconnect_cancels_the_producer_while_sending():
    entered, finished = asyncio.Event(), asyncio.Event()

    async def sink(event):
        if event["type"] == "http.response.body":
            entered.set()
            await asyncio.Event().wait()

    async def stream(_, receive, send):
        try:
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"chunk", "more_body": True})
            await asyncio.Event().wait()
        finally:
            finished.set()

    job = asyncio.create_task(InlineHTTP(stream)(scope(), disconnected, sink))
    await asyncio.wait_for(entered.wait(), 2)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(job, 2)
    assert finished.is_set()


async def test_replay_only_one_sanitized_body_then_deliver_disconnect():
    pieces = iter(
        (
            {"type": "http.request", "body": b'{"intent": "contact ', "more_body": True},
            {"type": "http.request", "body": b'18812345678"}', "more_body": False},
            {"type": "http.disconnect"},
        )
    )
    received = []

    async def receive():
        return next(pieces)

    async def sink(_):
        pass

    async def echo(_, read, send):
        received.extend([await read(), await read()])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    stack = InlineHTTP(echo)
    stack.inner_first = (stack.inner_first[0], stack.inner_first[-1])
    await asyncio.wait_for(stack(scope("POST", "/workspace/tasks"), receive, sink), 2)
    assert b"18812345678" not in received[0]["body"]
    assert b"[REDACTED:phone]" in received[0]["body"]
    assert received[1] == {"type": "http.disconnect"}
