"""Route role matrix (P0-03): every API route has a principal and a minimum role.

Principals
- ``app_sp``: the app service principal runs the query or call (account-wide
  reporting, settings, setup bookkeeping).
- ``user_oauth``: runs as the signed-in user through their forwarded OAuth
  token, never falling back to the app service principal (Ask Genie,
  permission checks).
- ``user_oauth_or_app_sp``: setup steps that use the signed-in admin's token
  for grants when present and the app service principal otherwise.
- ``user_identity``: reads only the signed-in user's identity.
- ``none``: no data access (liveness and deployment-path status).

Minimum roles
- ``public``: no identity required.
- ``signed_in``: platform-authenticated caller, with no report entitlement.
- ``viewer``: signed-in caller explicitly listed as a consumer or admin.
- ``viewer_redacted``: same entitlement; infrastructure identifiers in the
  response (IDs, hosts, service principals, deployers, space inventories) are
  removed for non-admins.
- ``admin``: app admin (owner or admin in app permissions).

Kinds: report, status, identity, conversational, settings, setup, diagnostic.
Diagnostic responses are admin-only and pass through credential redaction.

The middleware in app.py enforces this table. A route missing from the table is
refused (fail closed), and tests assert the table covers every route.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

PRINCIPALS = {"app_sp", "user_oauth", "user_oauth_or_app_sp", "user_identity", "none"}
ROLES = {"public", "signed_in", "viewer", "viewer_redacted", "admin"}
KINDS = {"report", "status", "identity", "conversational", "settings", "setup", "diagnostic"}


@dataclass(frozen=True)
class RoutePolicy:
    principal: str
    min_role: str
    kind: str


ROUTES: dict[tuple[str, str], RoutePolicy] = {
    ("GET", "/api/ai-gateway/by-model"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/ai-gateway/by-route"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/ai-gateway/by-user"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/ai-gateway/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/ai-gateway/status"): RoutePolicy("app_sp", "viewer_redacted", "report"),
    ("GET", "/api/ai-gateway/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/ai-gateway/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/by-category"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/debug-ml-clusters"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/aiml/endpoints"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/providers"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/sku-catalog"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aiml/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/apps/connected-artifacts"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/apps/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/apps/kpi-trend"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/apps/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/apps/thumbnail"): RoutePolicy("app_sp", "viewer", "status"),
    ("GET", "/api/aws-actual/by-charge-type"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aws-actual/by-cluster"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aws-actual/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aws-actual/status"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aws-actual/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/aws-actual/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/by-charge-type"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/by-cluster"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/status"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/azure-actual/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing-diag"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/billing/account"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/account-details"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/aws-costs"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/aws-costs-timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/by-product"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/by-workspace"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/cloud-costs-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/dashboard-bundle-fast"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/etl-breakdown"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/infra-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/infra-costs"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/infra-costs-timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/interactive-breakdown"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/kpi-trend"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/kpis-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/pipeline-objects"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/platform-kpi-trend"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/platform-kpis"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/sku-breakdown"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/spend-anomalies"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/spend-by-user-group"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/sql-breakdown"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/billing/workspaces"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/budget/configurations"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/budget/configurations/{config_id}"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/budget/dashboard"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/budget/policies"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/budget/policies/{policy_id}"): RoutePolicy("app_sp", "admin", "report"),
    ("POST", "/api/cache/clear"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/conversational/message"): RoutePolicy("user_oauth", "viewer", "conversational"),
    ("POST", "/api/conversational/reply"): RoutePolicy("user_oauth", "viewer", "conversational"),
    ("GET", "/api/conversational/status"): RoutePolicy("user_oauth", "viewer", "conversational"),
    ("GET", "/api/dbsql/by-source"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/by-user"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/by-warehouse"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/queries-by-user"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/dbsql/status"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/top-queries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/top-queries-by-source"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/dbsql/warehouse-type-timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/debug-env"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/debug/lakebase-info"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("POST", "/api/debug/parity-check"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/debug/parity-status"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("POST", "/api/debug/rebuild-mvs"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/debug/run"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("POST", "/api/debug/sync-lakebase"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/deployment"): RoutePolicy("app_sp", "viewer_redacted", "status"),
    ("GET", "/api/deployment-path"): RoutePolicy("none", "public", "status"),
    ("GET", "/api/deployment-path/diagnostics"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/gcp-actual/by-project"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/by-service"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/by-sku"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/status"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/gcp-actual/timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/genie-cost/dashboard-bundle"): RoutePolicy("app_sp", "viewer_redacted", "report"),
    ("GET", "/api/genie-cost/diagnostics"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/health"): RoutePolicy("none", "public", "status"),
    ("GET", "/api/health/detailed"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/health/lakebase"): RoutePolicy("app_sp", "viewer_redacted", "status"),
    ("GET", "/api/health/sql-warehouse"): RoutePolicy("app_sp", "viewer_redacted", "status"),
    ("GET", "/api/permissions/check"): RoutePolicy("app_sp", "admin", "identity"),
    ("GET", "/api/ping"): RoutePolicy("none", "public", "status"),
    ("POST", "/api/prewarm"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/query-diag"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/settings"): RoutePolicy("app_sp", "admin", "settings"),
    ("PUT", "/api/settings"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/account-price-multiplier"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/settings/account-prices"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/alert-thresholds"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/alert-thresholds"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/alerts/run"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/app-links"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/branding"): RoutePolicy("app_sp", "admin", "settings"),
    ("PUT", "/api/settings/branding/organizations"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/settings/branding/organizations/{domain}"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/branding/organizations/{domain}/logo"): RoutePolicy("app_sp", "admin", "settings"),
    ("PUT", "/api/settings/branding/organizations/{domain}/logo"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/settings/branding/organizations/{domain}/logo"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/architecture-pdf"): RoutePolicy("app_sp", "viewer", "status"),
    ("POST", "/api/settings/auth-mode"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/auth-status"): RoutePolicy("app_sp", "viewer_redacted", "status"),
    ("GET", "/api/settings/azure-connections"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/azure-connections"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/settings/azure-connections/{connection_id}"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/billing-access"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/catalog"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/catalog"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/cloud-connections"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/cloud-connections"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/settings/cloud-connections/{connection_id}"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/cloud-provider"): RoutePolicy("app_sp", "viewer", "status"),
    ("GET", "/api/settings/config"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/materialized-view-runbook"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/settings/mv-sources"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/mv-sources"): RoutePolicy("app_sp", "viewer", "status"),
    ("POST", "/api/settings/mv-sources"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/mv-sources/preview"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/pricing-mode"): RoutePolicy("app_sp", "viewer", "status"),
    ("PUT", "/api/settings/pricing-mode"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/refresh-mvs"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/resources"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/schedule"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/schedule"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/tables"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/usage-tracking"): RoutePolicy("user_identity", "viewer", "status"),
    ("PUT", "/api/settings/usage-tracking"): RoutePolicy("user_identity", "viewer", "settings"),
    ("GET", "/api/settings/user-permissions"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/user-permissions"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/warehouses"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/settings/webhook"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/webhook"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/webhook/send-alert"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/settings/webhook/test"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/setup-diag"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("POST", "/api/setup/aws-cur/create-tables"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/aws-cur/refresh"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/aws-cur/status"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/bootstrap-admin"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/bootstrap-state"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/complete"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/create-tables"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/created-tables"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("DELETE", "/api/setup/drop-materialized-views"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/ensure-catalog"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/ensure-schema"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/grant-catalog-access"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/grant-sp-system-access"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/list-catalogs"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/list-schemas"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/list-workspaces"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/mark-complete"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/mv-overrides"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/mv-overrides"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/preflight-catalog"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/readiness"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/role-preflight"): RoutePolicy("user_oauth", "admin", "setup"),
    ("POST", "/api/setup/refresh-tables"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/rerun"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/reset-bootstrap"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("POST", "/api/setup/save-workspace-filter"): RoutePolicy("user_oauth_or_app_sp", "admin", "setup"),
    ("GET", "/api/setup/status"): RoutePolicy("app_sp", "viewer_redacted", "status"),
    ("GET", "/api/setup/workspace-filter"): RoutePolicy("app_sp", "viewer", "status"),
    ("GET", "/api/sql/warehouse-health"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/sql/warehouse-health/idle-time"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/sql/warehouse-health/{warehouse_id}"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/available-tags"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/cost-by-tag"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/cost-by-tag-key"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/coverage-timeseries"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/dashboard-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/summary"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/top-objects-by-tag"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/untagged/clusters"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/untagged/endpoints"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/untagged/jobs"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/untagged/pipelines"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/tagging/untagged/warehouses"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/user/feedback-targets"): RoutePolicy("app_sp", "viewer", "status"),
    ("GET", "/api/user/me"): RoutePolicy("user_identity", "signed_in", "identity"),
    ("GET", "/api/user/organization"): RoutePolicy("app_sp", "signed_in", "identity"),
    ("GET", "/api/user/organization/logo"): RoutePolicy("app_sp", "signed_in", "identity"),
    ("GET", "/api/user/scope"): RoutePolicy("user_identity", "viewer", "identity"),
    ("GET", "/api/user/service-principals"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/users-groups/bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/users-groups/debug-groups"): RoutePolicy("app_sp", "admin", "diagnostic"),
    ("GET", "/api/users-groups/groups-bundle"): RoutePolicy("app_sp", "viewer", "report"),
    ("GET", "/api/users-groups/report-config"): RoutePolicy("app_sp", "admin", "report"),
    ("POST", "/api/users-groups/report-config/user-alert"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/users-groups/report-config/user-alert/{email_or_id}"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/users-groups/report-config/weekly-report"): RoutePolicy("app_sp", "admin", "settings"),
    ("DELETE", "/api/users-groups/report-config/weekly-report/{email_or_id}"): RoutePolicy("app_sp", "admin", "settings"),
    ("POST", "/api/users-groups/send-test-report"): RoutePolicy("app_sp", "admin", "settings"),
    ("GET", "/api/users-groups/user-detail/{email}"): RoutePolicy("app_sp", "admin", "report"),
    ("GET", "/api/users-groups/user-growth"): RoutePolicy("app_sp", "viewer", "report"),

}

# Keys removed from viewer_redacted responses for non-admins.
VIEWER_REDACTED_KEYS = frozenset({
    "warehouse_id", "instance_name", "page_url", "host", "workspace_url",
    "sp_client_id", "sp_user_name", "sp_display_name", "client_id",
    "deployer", "creator", "endpoint", "endpoint_name", "current_user",
    "spaces", "table", "source_table",
})
# Keys and values always removed from diagnostic responses.
_CREDENTIAL_KEY = re.compile(r"(token|secret|password|authorization|cookie|credential|private_key)", re.I)
_CREDENTIAL_VALUE = re.compile(
    r"(dapi[0-9a-f]{32}|hooks\.slack\.com/services/|-----BEGIN [A-Z ]*PRIVATE KEY-----|Bearer\s+\S+)",
    re.I,
)


def _template_regex(template: str) -> re.Pattern[str]:
    parts = []
    for segment in template.strip("/").split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            parts.append(".+" if segment.endswith(":path}") else "[^/]+")
        else:
            parts.append(re.escape(segment))
    return re.compile("^/" + "/".join(parts) + "$")


@lru_cache(maxsize=1)
def _compiled() -> list[tuple[str, re.Pattern[str], RoutePolicy, int]]:
    rows = []
    for (method, template), policy in ROUTES.items():
        literal = sum(1 for s in template.split("/") if s and not s.startswith("{"))
        rows.append((method, _template_regex(template), policy, literal))
    # Prefer the most literal match, e.g. /api/settings/mv-sources/preview over {param}.
    rows.sort(key=lambda r: -r[3])
    return rows


def policy_for(method: str, path: str) -> RoutePolicy | None:
    method = method.upper()
    if method == "HEAD":
        method = "GET"
    for row_method, pattern, policy, _ in _compiled():
        if row_method == method and pattern.match(path):
            return policy
    return None


def identity_is_trusted() -> bool:
    """Only enable proxy identity inside a Databricks Apps deployment."""
    return bool(os.getenv("DATABRICKS_APP_NAME", "").strip())


def _single_proxy_header(headers, name: str) -> str:
    if not identity_is_trusted():
        return ""
    values = headers.getlist(name) if hasattr(headers, "getlist") else [
        value for key, value in headers.items() if key.lower() == name
    ]
    if not values or len(values) != 1:
        return ""
    value = values[0].strip()
    if not value or "," in value or any(char.isspace() or ord(char) < 33 or ord(char) > 126 for char in value):
        return ""
    return value


def trusted_email(headers) -> str:
    """Signed-in user's email from trusted forwarded headers, else ""."""
    email = _single_proxy_header(headers, "x-forwarded-email")
    return email.lower() if re.fullmatch(r"[^@]+@[^@]+", email) else ""


def request_email(request: Any) -> str:
    """Use the same proxy boundary in middleware and request handlers."""
    return trusted_email(request.headers)


def trusted_request_token(request: Any) -> str:
    """Only consume a single proxy token paired with an unambiguous identity."""
    if not request_email(request):
        return ""
    return _single_proxy_header(request.headers, "x-forwarded-access-token")


def redact_for_viewer(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: redact_for_viewer(v) for k, v in value.items() if k not in VIEWER_REDACTED_KEYS}
    if isinstance(value, list):
        return [redact_for_viewer(v) for v in value]
    return value


def redact_credentials(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if _CREDENTIAL_KEY.search(str(k)) and not isinstance(v, bool) and v not in (None, "", [], {}):
                out[k] = "[redacted]"
            else:
                out[k] = redact_credentials(v)
        return out
    if isinstance(value, list):
        return [redact_credentials(v) for v in value]
    if isinstance(value, str) and _CREDENTIAL_VALUE.search(value):
        return _CREDENTIAL_VALUE.sub("[redacted]", value)
    return value
