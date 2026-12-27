"""Run HTTP policies once, then stream the response directly to the ASGI sender."""

import asyncio
from contextlib import suppress
from functools import partial

from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from forgeflow.middleware.audit import AuditMiddleware
from forgeflow.middleware.auth import RBACMiddleware
from forgeflow.middleware.rate_limit import RateLimitMiddleware
from forgeflow.middleware.security import SecurityMiddleware
from forgeflow.middleware.security_headers import SecurityHeadersMiddleware


class InlineHTTP:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.inner_first = (
            SecurityMiddleware(app),
            RateLimitMiddleware(app),
            RBACMiddleware(app),
            AuditMiddleware(app),
            SecurityHeadersMiddleware(app),
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Rejections still go through the outer audit and header policies.
        for policy in self.inner_first:
            call_next = partial(policy.dispatch, call_next=call_next)
        return await call_next(request)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope, receive)
        ready: asyncio.Future[Response | None] = asyncio.get_running_loop().create_future()
        release = asyncio.Event()
        worker: asyncio.Task[None] | None = None

        async def stream() -> None:
            # SecurityMiddleware may already have consumed and sanitized the body.
            # Never re-read the original bytes or synthesize a second request.
            body = getattr(request, "_body", None)

            async def replay() -> Message:
                nonlocal body
                if body is None:
                    return await receive()
                chunk, body = body, None
                return {"type": "http.request", "body": chunk, "more_body": False}

            async def forward(message: Message) -> None:
                if message["type"] == "http.response.start":
                    # Only status and headers are inspected by the outer policies.
                    # Share the raw list so duplicate Set-Cookie fields survive.
                    head = Response(status_code=message["status"])
                    head.raw_headers = message.setdefault("headers", [])
                    ready.set_result(head)
                    await release.wait()
                await send(message)

            try:
                await self.app(scope, receive if body is None else replay, forward)
            finally:
                if not ready.done():
                    ready.set_result(None)

        async def route(_: Request) -> Response:
            nonlocal worker
            # Inherit the verified tenant context even after RBAC returns.
            worker = asyncio.create_task(stream())
            head = await ready
            if head is None:
                await worker  # propagate the actual error before response.start
                raise RuntimeError("No response returned")
            return head

        try:
            response = await self.dispatch(request, route)
            if worker is None:
                await response(scope, receive, send)
            else:
                release.set()
                await worker
        finally:
            if worker is not None and not worker.done():
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
