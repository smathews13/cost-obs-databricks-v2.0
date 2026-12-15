"""Workspace-scoping filter for environment, migrated, or locally saved policies.

Set COST_OBS_WORKSPACES to a comma-separated list of workspace IDs to scope
the dashboard to specific workspaces only.  All workspaces are shown when the
variable and saved policy do not restrict access.

Example:
    COST_OBS_WORKSPACES=3233745148968388,1234567890123456
"""

import json
import logging
import os
import re
from contextvars import ContextVar

logger = logging.getLogger(__name__)

_SETTINGS_FILE = os.path.join(
    os.path.dirname(__file__), "..", ".settings", "workspace_filter.json"
)

_SAFE_ID_RE = re.compile(r'^[a-zA-Z0-9_\-\.]+$')
_request_policy: ContextVar[dict[str, tuple[str, ...]] | None] = ContextVar(
    "workspace_policy", default=None,
)


def _is_safe_id(s: str) -> bool:
    """Accept numeric IDs and UUID/string workspace IDs; block anything that could inject SQL."""
    return bool(s and _SAFE_ID_RE.fullmatch(s))


def uses_migrated_workspace_policy() -> bool:
    return os.environ.get("COST_OBS_DEPLOYMENT_MODE") == "migrate"


def validate_workspace_policy(value: object) -> list[str]:
    if not isinstance(value, dict) or not isinstance(value.get("workspace_ids"), list):
        raise ValueError("Missing or invalid saved workspace policy")
    if any(type(i) not in (int, str) for i in value["workspace_ids"]):
        raise ValueError("Invalid workspace ID type in saved policy")
    ids = [str(i).strip() for i in value["workspace_ids"]]
    if not all(_is_safe_id(i) for i in ids):
        raise ValueError("Invalid workspace ID in saved policy")
    return list(dict.fromkeys(ids))


def clear_cache() -> None:
    """No-op — kept for call-site compatibility. Cache was removed to fix multi-worker staleness."""
    pass


def get_configured_workspace_ids() -> list[str]:
    """Use one verified scope for both queries and cache keys within a request."""
    snapshot = _request_policy.get()
    if snapshot is None:
        return _load_configured_workspace_ids()
    if "ids" not in snapshot:
        snapshot.setdefault("ids", tuple(_load_configured_workspace_ids()))
    return list(snapshot["ids"])


def _load_configured_workspace_ids() -> list[str]:
    """Read deployment configuration first, then the authoritative saved policy."""
    raw = os.environ.get("COST_OBS_WORKSPACES", "").strip()
    if raw:
        parts = [w.strip() for w in raw.split(",") if w.strip()]
        valid = [p for p in parts if _is_safe_id(p)]
        invalid = sorted(set(parts) - set(valid))
        if invalid:
            logger.warning("COST_OBS_WORKSPACES: ignoring unsafe values: %s", invalid)
        if not valid:
            from fastapi import HTTPException

            raise HTTPException(503, "The configured workspace scope is invalid.")
        return valid
    if uses_migrated_workspace_policy():
        from fastapi import HTTPException

        from backend.db import lb_get_config
        from backend.routers.setup import _read_legacy_workspace_policy

        try:
            stored = lb_get_config("workspace_filter", raise_on_error=True)
            if stored is None or stored == {}:
                # Older migrations could omit the row or write an empty object
                # for a legacy CSV policy. Neither proves all-workspace access.
                stored = _read_legacy_workspace_policy()
            return validate_workspace_policy(stored)
        except Exception as exc:
            logger.warning("Unable to verify the migrated workspace policy: %s", exc)
            raise HTTPException(503, "The migrated workspace scope could not be verified.") from exc
    try:
        if not os.path.exists(_SETTINGS_FILE):
            if not os.getenv("DATABRICKS_APP_NAME", "").strip():
                return []
            # A request may arrive before startup restores the ephemeral file.
            from backend.routers.setup import restore_workspace_filter_from_delta

            restore_workspace_filter_from_delta()
        with open(_SETTINGS_FILE) as f:
            return validate_workspace_policy(json.load(f))
    except Exception as exc:
        from fastapi import HTTPException

        raise HTTPException(503, "The saved workspace scope could not be verified.") from exc


def build_ws_filter_clause(
    col: str = "u.workspace_id",
    single_id: str | None = None,
    id_list: list[str] | None = None,
) -> str:
    """Return a SQL AND clause for workspace filtering, or empty string.

    id_list   — list of IDs from multi-select; takes precedence over env/file config.
    single_id — single ID (legacy compat); takes precedence over env/file config.

    Uses STRING comparison so both numeric and UUID-format workspace IDs are handled correctly.
    """
    ids = scoped_workspace_ids(id_list, single_id)
    if ids is None:
        return ""
    if not ids:
        return "AND 1 = 0"
    quoted = ", ".join(f"'{i}'" for i in ids)
    return f"AND CAST({col} AS STRING) IN ({quoted})"


def scoped_workspace_ids(
    id_list: list[str] | None = None, single_id: str | None = None
) -> list[str] | None:
    """Workspaces a request may see, or None when nothing restricts it.

    The admin-saved pool bounds every request; a caller can narrow it, never widen
    it. An empty list means the request asked only for workspaces outside the pool.
    """
    pool = get_configured_workspace_ids()
    requested = id_list if id_list is not None else ([single_id] if single_id else None)
    valid = [i for i in requested or [] if _is_safe_id(i)]
    if valid:
        return [i for i in valid if i in set(pool)] if pool else valid
    return list(pool) if pool else None


def pool_cache_tag() -> str:
    """The saved pool as a cache-key fragment.

    Explicit workspace selections are bounded by the pool too, so both types
    of requests must use a different key after an admin changes the pool.
    """
    return ",".join(sorted(get_configured_workspace_ids()))


def is_workspace_scoped() -> bool:
    """True when workspace IDs restrict data to specific workspaces."""
    return bool(get_configured_workspace_ids())


def inject_ws_filter(sql: str, clause: str) -> str:
    """Inject the workspace filter after every usage_quantity guard in a billing SQL string.

    Queries that UNION SQL and non-SQL usage carry one guard per branch; filtering
    only the first would leave the other branch unscoped.
    """
    if not clause:
        return sql
    for anchor in ("AND u.usage_quantity > 0", "AND usage_quantity > 0"):
        if anchor in sql:
            return sql.replace(anchor, f"{anchor}\n    {clause}")
    return sql
