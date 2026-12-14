"""Enforce backend.route_policy for every /api request (P0-03)."""
from __future__ import annotations

import json
import logging

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from backend import access_audit, route_policy

logger = logging.getLogger(__name__)


class RoutePolicyMiddleware:
    """Pure ASGI: authorize by the route matrix and redact responses by kind.

    - Unclassified /api routes are refused (fail closed).
    - Opening the app is not a report entitlement.
    - admin routes need the app admin role.
    - viewer_redacted responses drop infrastructure identifiers for non-admins.
    - diagnostic responses always pass through credential redaction.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if scope["type"] != "http" or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        policy = route_policy.policy_for(scope.get("method", "GET"), path)
        if policy is None:
            if scope.get("method") == "OPTIONS":
                await self.app(scope, receive, send)
                return
            await JSONResponse({"detail": "Not found"}, status_code=404)(scope, receive, send)
            return
        if policy.min_role == "public":
            await self.app(scope, receive, send)
            return

        async def send_private(message):
            if message["type"] == "http.response.start":
                status = message["status"]
                if status >= 400 and scope["method"] == "POST":
                    action = access_audit.POST_ACTIONS.get(path.rstrip("/"))
                    if action:
                        outcome = "denied" if status in (401, 403) else "failed" if status >= 500 else "rejected"
                        access_audit.record(action, email, outcome, http_status=status)
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "private, no-store"
            await send(message)

        email = route_policy.trusted_email(Headers(scope=scope))
        if not email:
            await JSONResponse({"detail": "Trusted app identity required"}, status_code=401)(
                scope, receive, send_private
            )
            return
        from backend.routers.user import _get_user_role

        role = await _get_user_role(email)
        scope.setdefault("state", {})["cost_obs_role"] = role
        is_admin = role == "admin"
        if policy.min_role == "admin" and not is_admin:
            await JSONResponse({"detail": "Admin access required"}, status_code=403)(scope, receive, send_private)
            return
        if policy.min_role in {"viewer", "viewer_redacted"} and role not in {"consumer", "admin"}:
            await JSONResponse({"detail": "An app administrator must grant you Cost Observability report access."},
                               status_code=403)(scope, receive, send_private)
            return

        transform = None
        if policy.kind == "diagnostic":
            transform = route_policy.redact_credentials
        elif policy.min_role == "viewer_redacted" and not is_admin:
            transform = route_policy.redact_for_viewer
        if transform is None:
            await self.app(scope, receive, send_private)
            return
        await self._send_transformed(scope, receive, send_private, transform)

    async def _send_transformed(self, scope, receive, send, transform):
        start: dict | None = None
        chunks: list[bytes] = []

        async def capture(message):
            nonlocal start
            if message["type"] == "http.response.start":
                start = message
                return
            if message["type"] == "http.response.body":
                chunks.append(message.get("body", b""))
                if message.get("more_body"):
                    return
                body = b"".join(chunks)
                headers = list(start.get("headers", [])) if start else []
                content_type = next((v for k, v in headers if k.lower() == b"content-type"), b"")
                if b"json" in content_type and body:
                    try:
                        body = json.dumps(transform(json.loads(body))).encode()
                    except ValueError:
                        logger.debug("Route policy: non-JSON body left unchanged")
                headers = [(k, v) for k, v in headers if k.lower() != b"content-length"]
                headers.append((b"content-length", str(len(body)).encode()))
                await send({**(start or {"type": "http.response.start", "status": 200}), "headers": headers})
                await send({"type": "http.response.body", "body": body})
                return
            await send(message)

        await self.app(scope, receive, capture)
