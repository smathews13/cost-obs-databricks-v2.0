"""Setup role preflight (P0-03): name the roles a setup step needs before it runs.

Unity Catalog grants use the signed-in user's credentials. App-owned
bootstrap uses the app service principal's existing privileges and does not
depend on the caller's Unity Catalog roles.
"""
from __future__ import annotations

import logging
import os
from typing import Any

logger = logging.getLogger(__name__)

# What each setup action needs from the person running it.
REQUIRED_ROLES: dict[str, list[str]] = {
    "grant-sp-system-access": ["metastore_admin"],
    "grant-sp-audit-access": ["metastore_admin"],  # when system.access is available
    "enable-audit-system-schema": ["system_schema_admin"],  # separate from SQL grants
    "ensure-catalog": [],
    "ensure-schema": [],
    "grant-catalog-access": ["catalog_grant_authority"],
    "grant-schema-access": ["schema_grant_authority"],
    "create-tables": [],  # runs as the app service principal, granted by bootstrap
    "refresh-tables": [],
}

ROLE_DESCRIPTIONS = {
    "workspace_admin": "Workspace admin (member of the workspace admins group)",
    "metastore_admin": "Metastore admin (owner of the Unity Catalog metastore, or in its owner group)",
    "catalog_grant_authority": "Metastore admin, app catalog owner, or MANAGE on the app catalog",
    "schema_grant_authority": (
        "Metastore admin, app catalog or schema owner, or MANAGE on the app schema with USE CATALOG"
    ),
    "system_schema_admin": "Account admin or metastore admin (to enable an unavailable system schema)",
}

_DELEGATED_ACTIONS = frozenset(action for action, roles in REQUIRED_ROLES.items() if roles)


def _user_client(user_token: str):
    from databricks.sdk import WorkspaceClient

    host = os.getenv("DATABRICKS_HOST", "")
    if not (user_token and host):
        return None
    return WorkspaceClient(host=host, token=user_token, auth_type="pat")


def caller_roles(
    user_token: str, catalog: str = "", schema: str = "", *, expected_email: str = "", client=None,
) -> dict[str, Any]:
    """Roles of the signed-in user. Unknown is None, never assumed True."""
    roles: dict[str, Any] = {
        "identity": None,
        "workspace_admin": None,
        "metastore_admin": None,
        "catalog_owner": None,
        "schema_owner": None,
        "catalog_manage": None,
        "schema_manage": None,
        "account_admin": None,  # not visible from a workspace token
        "token_present": bool(user_token),
    }
    if not user_token:
        return roles
    try:
        w = client if client is not None else _user_client(user_token)
        if w is None:
            return roles
        me = w.current_user.me()
        identity = (getattr(me, "user_name", None) or "").strip()
        if not identity or (expected_email and identity.casefold() != expected_email.casefold()):
            return roles
        roles["identity"] = identity
        groups = {str(getattr(g, "display", "") or "") for g in (getattr(me, "groups", None) or [])}
        roles["workspace_admin"] = "admins" in groups
    except Exception as exc:  # noqa: BLE001
        logger.info("Role preflight: current user lookup failed (%s)", type(exc).__name__)
        return roles
    principals = {identity, *groups} - {""}
    try:
        owner = getattr(w.metastores.summary(), "owner", None)
        roles["metastore_admin"] = owner in principals if owner else None
    except Exception as exc:  # noqa: BLE001
        logger.info("Role preflight: metastore lookup failed (%s)", type(exc).__name__)
    if not catalog or roles["metastore_admin"] is True:
        return roles
    from databricks.sdk.service.catalog import Privilege, SecurableType

    def owner_role(get_resource, name):
        try:
            owner = getattr(get_resource(name), "owner", None)
            return owner in principals if owner else None
        except Exception as exc:  # noqa: BLE001
            logger.info("Role preflight: Unity Catalog owner lookup failed (%s)", type(exc).__name__)
            return None

    def has_privilege(securable, name, privilege):
        # A scoped response can omit grants the caller cannot see. Only positive
        # evidence of the exact privilege counts; ALL PRIVILEGES excludes MANAGE.
        try:
            response = w.grants.get_effective(securable.value, name)
            for assignment in response.privilege_assignments or []:
                if assignment.principal not in principals:
                    continue
                for grant in assignment.privileges or []:
                    if grant.privilege is privilege:
                        return True
                    if privilege is Privilege.USE_CATALOG and grant.privilege is Privilege.ALL_PRIVILEGES:
                        return True
        except Exception as exc:  # noqa: BLE001
            logger.info("Role preflight: effective grant lookup failed (%s)", type(exc).__name__)
        return None

    roles["catalog_owner"] = owner_role(lambda name: w.catalogs.get(name), catalog)
    if roles["catalog_owner"] is not True:
        roles["catalog_manage"] = has_privilege(SecurableType.CATALOG, catalog, Privilege.MANAGE)
        if schema:
            full_name = f"{catalog}.{schema}"
            roles["schema_owner"] = owner_role(lambda name: w.schemas.get(name), full_name)
            if roles["schema_owner"] is not True:
                if has_privilege(SecurableType.CATALOG, catalog, Privilege.USE_CATALOG):
                    roles["schema_manage"] = has_privilege(SecurableType.SCHEMA, full_name, Privilege.MANAGE)
    return roles


def _has(role: str, roles: dict[str, Any]) -> bool | None:
    alternatives = {
        "catalog_grant_authority": ("metastore_admin", "catalog_owner", "catalog_manage"),
        "schema_grant_authority": ("metastore_admin", "catalog_owner", "schema_owner", "schema_manage"),
        "system_schema_admin": ("metastore_admin", "account_admin"),
    }
    if keys := alternatives.get(role):
        values = [roles.get(key) for key in keys]
        if any(v is True for v in values):
            return True
        return False if all(v is False for v in values) else None
    return roles.get(role)


def evaluate(action: str, roles: dict[str, Any]) -> dict[str, Any]:
    """missing: roles known to be absent. unknown: roles that could not be checked."""
    required = REQUIRED_ROLES.get(action, [])
    verified = bool(roles.get("token_present") and roles.get("identity"))
    missing = [r for r in required if verified and _has(r, roles) is False]
    unknown = [r for r in required if not verified or _has(r, roles) is None]
    return {
        "action": action,
        "required": [{"role": r, "description": ROLE_DESCRIPTIONS.get(r, r)} for r in required],
        "missing": missing,
        "unknown": unknown,
        "allowed": action in REQUIRED_ROLES and not missing and not unknown,
        "requires_verified_caller": action in _DELEGATED_ACTIONS,
    }


def preflight(
    user_token: str, catalog: str = "", schema: str = "", *, expected_email: str = "", client=None,
) -> dict[str, Any]:
    roles = caller_roles(user_token, catalog, schema, expected_email=expected_email, client=client)
    return {
        "roles": roles,
        "actions": {action: evaluate(action, roles) for action in REQUIRED_ROLES},
    }
