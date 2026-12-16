"""Structured access-control events for the operator's application log sink."""
import hashlib
import hmac
import json
import logging
import os
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import uuid4

logger = logging.getLogger("cost_obs.access_audit")
logger.setLevel(logging.INFO)
request_id = ContextVar("cost_obs_request_id", default="-")

POST_ACTIONS = {
    "/api/settings/user-permissions": "roles",
    "/api/setup/bootstrap-admin": "bootstrap_admin",
    "/api/setup/save-workspace-filter": "workspace_scope",
}


def _alias(kind: str, value: str) -> str:
    key = os.getenv("COST_OBS_MASKING_KEY") or os.getenv("DATABRICKS_CLIENT_SECRET")
    if not key:
        return "masked"
    message = f"cost-obs:audit:v1:{kind}:{value}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()[:24]


def record(action: str, actor: str, outcome: str, **details) -> None:
    event = {
        "event": "cost_obs.access_change", "version": 1, "id": uuid4().hex,
        "timestamp": datetime.now(UTC).isoformat(), "action": action, "outcome": outcome,
        "request_id": request_id.get(),
        "actor": _alias("user", actor.strip().lower()) if actor else "unverified",
        **details,
    }
    logger.info("%s", json.dumps(event, separators=(",", ":")))


def roles_saved(actor: str, before: dict, pairs: list[tuple[str, str]], action: str) -> None:
    previous = {email.strip().lower(): "consumer" for email in before.get("consumers", [])}
    previous.update({email.strip().lower(): "admin" for email in before.get("admins", [])})
    if before.get("owner"):
        previous[before["owner"].strip().lower()] = "owner"
    current = {email: role for role, email in pairs}
    changes = [
        {"subject": _alias("user", email), "from": previous.get(email), "to": current.get(email)}
        for email in sorted(previous.keys() | current.keys())
        if previous.get(email) != current.get(email)
    ]
    record(action, actor, "saved" if changes else "unchanged", changes=changes)


def scope_saved(actor: str, before: list[str] | None, after: list[str], storage: str) -> None:
    def scope(ids):
        if ids is None:
            return {"mode": "unknown"}
        return {"mode": "selected" if ids else "all",
                "workspaces": [_alias("workspace", item) for item in sorted(set(ids))]}

    record("workspace_scope", actor, "partial" if storage == "file_only" else "saved",
           storage=storage, before=scope(before), after=scope(after),
           deployment_override=bool(os.getenv("COST_OBS_WORKSPACES", "").strip()))
