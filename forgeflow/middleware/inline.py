"""One Starlette streaming boundary for the existing ordered HTTP policies."""

from functools import partial

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from forgeflow.middleware.audit import AuditMiddleware
from forgeflow.middleware.auth import RBACMiddleware
from forgeflow.middleware.rate_limit import RateLimitMiddleware
from forgeflow.middleware.security import SecurityMiddleware
from forgeflow.middleware.security_headers import SecurityHeadersMiddleware


class InlineHTTP(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp) -> None:
        super().__init__(app)
        self.inner_first = (
            SecurityMiddleware(app),
            RateLimitMiddleware(app),
            RBACMiddleware(app),
            AuditMiddleware(app),
            SecurityHeadersMiddleware(app),
        )

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Each policy can still short circuit. The same request carries verified
        # identity, tenant and sanitized body into Starlette's wrapped receive.
        for policy in self.inner_first:
            call_next = partial(policy.dispatch, call_next=call_next)
        return await call_next(request)
