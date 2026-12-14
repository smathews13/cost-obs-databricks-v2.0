"""Configurable response masking for identities and query text."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import threading
import time
from typing import Any

_IDENTITY_KEYS = {
    "client_user",
    "actor",
    "created_by",
    "display_name",
    "email_address",
    "creator",
    "email",
    "executed_as_user_id",
    "executed_by",
    "granted_by",
    "identity",
    "principal",
    "principal_name",
    "owner",
    "requester",
    "run_as",
    "run_as_user",
    "subject_id",
    "user",
    "user_email",
    "user_id",
    "user_identity",
    "user_name",
    "username",
    "users",
}
_QUERY_TEXT_KEYS = {
    "generated_sql",
    "query",
    "query_preview",
    "query_text",
    "query_sql",
    "sql",
    "sql_preview",
    "sql_text",
    "statement",
    "statement_preview",
    "statement_text",
}
_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+")
_FREEFORM_DETAIL = {"detail", "error", "error_message", "message", "reason", "warning"}
_cache_lock = threading.Lock()
_cache: tuple[float, dict[str, bool]] = (0.0, {})
_CACHE_SECONDS = 5.0


def masking_config(*, force_refresh: bool = False) -> dict[str, bool]:
    """Read Lakebase-backed privacy settings with a short bounded cache."""

    global _cache
    now = time.monotonic()
    with _cache_lock:
        cached_at, cached = _cache
    if not force_refresh and cached and now - cached_at < _CACHE_SECONDS:
        return dict(cached)
    config = {"mask_identities": False, "mask_query_text": False}
    try:
        from backend.db import lb_get_config

        stored = lb_get_config("app_settings", raise_on_error=True)
        if isinstance(stored, dict):
            config = {
                "mask_identities": bool(stored.get("mask_identities", False)),
                "mask_query_text": bool(stored.get("mask_query_text", False)),
            }
    except Exception:
        # Another process may have tightened the policy since our last read.
        # An unavailable store must never cause us to deliver unmasked data.
        config = {"mask_identities": True, "mask_query_text": True}
    with _cache_lock:
        _cache = (now, config)
    return dict(config)


def reset_masking_config_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = (0.0, {})


def _mask_identity(value: Any) -> Any:
    if isinstance(value, list):
        return [_mask_identity(item) for item in value]
    if value is None:
        return None
    key = os.environ.get("COST_OBS_MASKING_KEY", "").encode()
    # Keep distinct report labels across workers without publishing a key or
    # using an unkeyed hash of predictable email addresses.
    if not key and (secret := os.environ.get("DATABRICKS_CLIENT_SECRET")):
        key = hmac.new(secret.encode(), b"cost-obs:report-identity:v1", hashlib.sha256).digest()
    if not key:
        return "[masked identity]"
    digest = hmac.new(key, str(value).encode(), hashlib.sha256).hexdigest()[:12]
    return f"identity-{digest}"


def mask_payload(
    payload: Any,
    *,
    mask_identities: bool,
    mask_query_text: bool,
    parent_key: str = "",
    scrub_unstructured: bool = False,
) -> Any:
    """Recursively mask configured fields while preserving response shape."""

    normalized_parent = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", parent_key).lower()
    if normalized_parent == "reason" and payload in (
        "shared_scope_unsupported", "usage_query_failed", "warehouse_access", "grants_missing",
    ):
        return payload
    if scrub_unstructured and normalized_parent in _FREEFORM_DETAIL and isinstance(payload, (str, list, dict)):
        return "Report detail is available to an app administrator."
    if normalized_parent == "users" and type(payload) in (int, float):
        return payload  # Aggregate count, not the user list.
    if mask_identities and normalized_parent in _IDENTITY_KEYS and not isinstance(payload, (dict, list)):
        return _mask_identity(payload)
    if mask_query_text and normalized_parent in _QUERY_TEXT_KEYS:
        return None if payload is None else "[query text masked]"
    if isinstance(payload, dict):
        return {
            key: mask_payload(
                value,
                mask_identities=mask_identities,
                mask_query_text=mask_query_text,
                parent_key=str(key),
                scrub_unstructured=scrub_unstructured,
            )
            for key, value in payload.items()
            if not (scrub_unstructured and _EMAIL.search(str(key)))
        }
    if isinstance(payload, list):
        return [
            mask_payload(
                item,
                mask_identities=mask_identities,
                mask_query_text=mask_query_text,
                parent_key=parent_key,
                scrub_unstructured=scrub_unstructured,
            )
            for item in payload
        ]
    if scrub_unstructured and isinstance(payload, str):
        return _EMAIL.sub("[masked identity]", payload)
    return payload
