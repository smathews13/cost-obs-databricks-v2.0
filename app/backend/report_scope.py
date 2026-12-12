"""Who a result was computed as, and over which workspaces (P0-03).

Static reports and Ask Genie use different identities on purpose. Static
reports are account reporting run by the app service principal; Ask Genie runs
as the signed-in user and never falls back to the app service principal. Both
describe themselves with these blocks so the UI and exports can say so.
"""
from __future__ import annotations

from typing import Any


def static_scope() -> dict[str, Any]:
    from backend.workspace_filter import get_configured_workspace_ids

    try:
        ids = list(get_configured_workspace_ids() or [])
    except Exception:  # noqa: BLE001 - scope display must not break reports
        ids = []
    return {
        "kind": "static_report",
        "principal": "app_service_principal",
        "coverage": "selected_workspaces" if ids else "all_workspaces",
        "workspace_count": len(ids) or None,
        "summary": (
            f"Account reporting read by the app service principal, limited to {len(ids)} configured workspaces."
            if ids
            else "Account reporting read by the app service principal across all workspaces."
        ),
    }


def conversational_scope(email: str) -> dict[str, Any]:
    return {
        "kind": "ask_genie",
        "principal": "signed_in_user",
        "identity": email or None,
        "coverage": "signed_in_user_permissions",
        "summary": (
            f"Answers run as {email} and only use data that account can access."
            if email
            else "Answers run as the signed-in user and only use data that account can access."
        ),
    }
