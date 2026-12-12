"""Which deployment path installed this app, and whether it is supported.

The Databricks Asset Bundle is the only supported first install for v2: it
creates the Lakebase project, the resource bindings and the ``cost_obs_setup``
job, and that job writes ``bootstrap_lakebase`` to Lakebase ``setup_state``.
Deploy from Git is supported only for pulling updates into an app the bundle
installed. An app created directly from Git has none of that infrastructure, so
it fails closed with a precise message instead of looking healthy.

Paths:
- ``bundle``: deployed by the bundle (``COST_OBS_DEPLOYMENT_PATH=bundle``).
- ``git_update``: code deployed from Git into an app whose Lakebase shows the
  bundle's setup job ran.
- ``unsupported_git_install``: no bundle marker and either no Lakebase binding
  or a reachable Lakebase without the setup job's marker.
- ``unknown``: the evidence could not be read yet (for example Lakebase is
  bound but unreachable). Unknown never blocks the app.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

RELEASE = "2.1"

BUNDLE = "bundle"
GIT_UPDATE = "git_update"
UNSUPPORTED = "unsupported_git_install"
UNKNOWN = "unknown"

UNSUPPORTED_MESSAGE = (
    "This app was created with Deploy from Git, which is not a supported way to "
    "install cost-obs v2. Install it with the Databricks Asset Bundle "
    "(databricks bundle deploy, then databricks bundle run cost_obs_setup); see "
    "docs/DEPLOYMENT_V2.1.md. After the bundle install, Deploy from Git can be "
    "used to pull updates."
)

# Requests that stay available on an unsupported install so the UI can show
# the message and operators can diagnose it.
ALLOWED_WHEN_UNSUPPORTED = (
    "/api/health",
    "/api/deployment-path",
    "/api/user/me",
)

_CACHE_TTL_SECONDS = 60.0
_lock = threading.Lock()
_cached: dict[str, Any] | None = None
_cached_at = 0.0


def _lakebase_bound() -> bool:
    return bool(os.getenv("PGHOST", "").strip() or os.getenv("ENDPOINT_NAME", "").strip())


def _read_setup_markers() -> dict[str, Any] | None:
    """Return ``{step: {completed_at, metadata}}`` from Lakebase, or None if unreadable."""
    from backend.db import get_pg_conn

    try:
        with get_pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('public.setup_state') IS NOT NULL")
                row = cur.fetchone()
                if not row or not row[0]:
                    return {}
                cur.execute(
                    "SELECT step, completed_at, metadata FROM public.setup_state"
                )
                markers: dict[str, Any] = {}
                for step, completed_at, metadata in cur.fetchall():
                    markers[str(step)] = {
                        "completed_at": completed_at.isoformat() if completed_at else None,
                        "metadata": metadata if isinstance(metadata, dict) else {},
                    }
                return markers
    except Exception as exc:
        logger.debug("deployment path: setup_state unreadable: %s", exc)
        return None


def classify(env_path: str, lakebase_bound: bool, markers: dict[str, Any] | None) -> str:
    """Pure decision used by resolve(); kept separate for tests."""
    if env_path.strip().lower() == BUNDLE:
        return BUNDLE
    if not lakebase_bound:
        return UNSUPPORTED
    if markers is None:
        return UNKNOWN
    if "bootstrap_lakebase" in markers:
        return GIT_UPDATE
    return UNSUPPORTED


def _setup_summary(markers: dict[str, Any] | None) -> dict[str, Any]:
    if not markers:
        return {"bootstrapped": False, "completed": False}
    complete = markers.get("setup_complete") or {}
    meta = complete.get("metadata") or {}
    bootstrap = markers.get("bootstrap_lakebase") or {}
    return {
        "bootstrapped": "bootstrap_lakebase" in markers,
        "bootstrapped_at": bootstrap.get("completed_at"),
        "completed": bool(complete),
        "completed_at": complete.get("completed_at"),
        "setup_version": meta.get("setup_version"),
        "bundle_target": meta.get("bundle_target"),
        "bundle_commit": meta.get("bundle_commit"),
        "steps": sorted(markers),
    }


def resolve(force: bool = False) -> dict[str, Any]:
    """Return the deployment path and support status. Never raises."""
    global _cached, _cached_at
    with _lock:
        if not force and _cached is not None and time.monotonic() - _cached_at < _CACHE_TTL_SECONDS:
            return dict(_cached)
    env_path = os.getenv("COST_OBS_DEPLOYMENT_PATH", "")
    bound = _lakebase_bound()
    markers = _read_setup_markers() if bound else {}
    path = classify(env_path, bound, markers)
    result = {
        "path": path,
        "supported": path != UNSUPPORTED,
        "message": UNSUPPORTED_MESSAGE if path == UNSUPPORTED else "",
        "release": RELEASE,
        "bundle_target": os.getenv("COST_OBS_BUNDLE_TARGET", "").strip() or None,
        "setup": _setup_summary(markers),
    }
    with _lock:
        _cached, _cached_at = dict(result), time.monotonic()
    return result


def cached_path() -> str | None:
    """Last resolved path without doing I/O (None until the first resolve)."""
    with _lock:
        return None if _cached is None else str(_cached.get("path"))


def refresh_in_background() -> None:
    threading.Thread(target=resolve, kwargs={"force": True}, daemon=True,
                     name="deployment-path").start()


def blocks_request(path: str) -> bool:
    """True when an unsupported install must refuse this request path."""
    if cached_path() != UNSUPPORTED:
        return False
    if not path.startswith("/api/"):
        return False
    return not any(path == p or path.startswith(p + "/") for p in ALLOWED_WHEN_UNSUPPORTED)


def _reset_for_tests() -> None:
    global _cached, _cached_at
    with _lock:
        _cached, _cached_at = None, 0.0
