"""Setup role preflight (P0-03): name the roles a setup step needs before it runs.

Setup mixes three identities: the app service principal (creates and owns app
tables), the signed-in admin's OAuth token (grants that need their privileges),
and account-level roles (audit logs). This module checks the signed-in admin's
own roles with their token only, never the app service principal, so a missing
role is reported before any GRANT or CREATE runs.
"""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# What each privileged setup action needs from the person running it.
REQUIRED_ROLES: dict[str, list[str]] = {
    "grant-sp-system-access": ["metastore_admin"],  # GRANT on system.* schemas
    "grant-sp-audit-access": ["account_admin"],  # system.access.audit
    "ensure-catalog": ["metastore_admin_or_catalog_owner"],
    "grant-catalog-access": ["metastore_admin_or_catalog_owner"],
    "create-tables": [],  # runs as the app service principal, granted by bootstrap
    "refresh-tables": [],
}

ROLE_DESCRIPTIONS = {
    "workspace_admin": "Workspace admin (member of the workspace admins group)",
    "metastore_admin": "Metastore admin (owner of the Unity Catalog metastore, or in its owner group)",
    "metastore_admin_or_catalog_owner": "Metastore admin, or owner of the app catalog",
    "account_admin": "Databricks account admin (needed only for audit-log access)",
}


def _user_client(user_token: str):
    from databricks.sdk import WorkspaceClient

    host = os.getenv("DATABRICKS_HOST", "")
    if not (user_token and host):
        return None
    return WorkspaceClient(host=host, token=user_token, auth_type="pat")


def caller_roles(user_token: str, catalog: str = "", *, client=None) -> dict[str, Any]:
    """Roles of the signed-in user. Unknown is None, never assumed True."""
    roles: dict[str, Any] = {
        "identity": None,
        "workspace_admin": None,
        "metastore_admin": None,
        "catalog_owner": None,
        "account_admin": None,  # not visible from a workspace token
        "token_present": bool(user_token),
    }
    w = client if client is not None else _user_client(user_token)
    if w is None:
        return roles
    groups: set[str] = set()
    try:
        me = w.current_user.me()
        roles["identity"] = getattr(me, "user_name", None)
        groups = {str(getattr(g, "display", "") or "") for g in (getattr(me, "groups", None) or [])}
        roles["workspace_admin"] = "admins" in groups
    except Exception as exc:  # noqa: BLE001
        logger.info("Role preflight: current user lookup failed (%s)", type(exc).__name__)
        return roles
    principals = {roles["identity"], *groups} - {None, ""}
    try:
        owner = getattr(w.metastores.summary(), "owner", None)
        roles["metastore_admin"] = bool(owner and owner in principals)
    except Exception as exc:  # noqa: BLE001
        logger.info("Role preflight: metastore lookup failed (%s)", type(exc).__name__)
    if catalog:
        try:
            owner = getattr(w.catalogs.get(catalog), "owner", None)
            roles["catalog_owner"] = bool(owner and owner in principals)
        except Exception as exc:  # noqa: BLE001
            logger.info("Role preflight: catalog lookup failed (%s)", type(exc).__name__)
    return roles


def _has(role: str, roles: dict[str, Any]) -> bool | None:
    if role == "metastore_admin_or_catalog_owner":
        values = [roles.get("metastore_admin"), roles.get("catalog_owner")]
        if any(v is True for v in values):
            return True
        return False if all(v is False for v in values) else None
    return roles.get(role)


def evaluate(action: str, roles: dict[str, Any]) -> dict[str, Any]:
    """missing: roles known to be absent. unknown: roles that could not be checked."""
    required = REQUIRED_ROLES.get(action, [])
    missing = [r for r in required if _has(r, roles) is False]
    unknown = [r for r in required if _has(r, roles) is None]
    return {
        "action": action,
        "required": [{"role": r, "description": ROLE_DESCRIPTIONS.get(r, r)} for r in required],
        "missing": missing,
        "unknown": unknown,
        "allowed": not missing,
    }


def preflight(user_token: str, catalog: str = "", *, client=None) -> dict[str, Any]:
    roles = caller_roles(user_token, catalog, client=client)
    return {
        "roles": roles,
        "actions": {action: evaluate(action, roles) for action in REQUIRED_ROLES},
    }
