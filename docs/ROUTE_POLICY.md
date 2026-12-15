# API route role matrix

Generated from `app/backend/route_policy.py` by `scripts/generate_route_matrix.py`;
the middleware enforces exactly this table and refuses any route not listed.
A test fails if this file is out of date.

| Role | Who |
|---|---|
| public | Anyone who can reach the app; no data |
| signed_in | Workspace app access; only the caller's own app identity and role |
| viewer | Signed-in user explicitly assigned the Consumer role, or an app admin |
| viewer (redacted) | Same entitlement; infrastructure details are removed for non-admins |
| admin | App owner or admin in app permissions |

| Principal | Meaning |
|---|---|
| app_sp | The app service principal runs the query or call |
| user_oauth | Runs as the signed-in user's forwarded OAuth token; never falls back to the app service principal |
| user_oauth_or_app_sp | Setup steps: the admin's token for grants that need their privileges, else the app service principal |
| user_identity | Reads only the signed-in user's identity |
| none | No data access |

`CAN_USE` is necessary to open the app but does not grant report access. An app
admin must explicitly assign each reader in Settings → User permissions. Reports
use the app's configured workspace scope, not the viewer's personal Unity
Catalog permissions. Viewer report responses (including data used by exports)
always mask identity and SQL fields; admin report masking is configurable.

Delegated Unity Catalog grants require the signed-in app admin's own authority
for the target securable (`GET /api/setup/role-preflight`).

| Method | Path | Principal | Minimum role | Kind |
|---|---|---|---|---|
| GET | `/api/ai-gateway/by-model` | app_sp | viewer | report |
| GET | `/api/ai-gateway/by-route` | app_sp | viewer | report |
| GET | `/api/ai-gateway/by-user` | app_sp | viewer | report |
| GET | `/api/ai-gateway/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/ai-gateway/status` | app_sp | viewer (redacted) | report |
| GET | `/api/ai-gateway/summary` | app_sp | viewer | report |
| GET | `/api/ai-gateway/timeseries` | app_sp | viewer | report |
| GET | `/api/aiml/by-category` | app_sp | viewer | report |
| GET | `/api/aiml/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/aiml/debug-ml-clusters` | app_sp | admin | diagnostic |
| GET | `/api/aiml/endpoints` | app_sp | viewer | report |
| GET | `/api/aiml/providers` | app_sp | viewer | report |
| GET | `/api/aiml/sku-catalog` | app_sp | viewer | report |
| GET | `/api/aiml/summary` | app_sp | viewer | report |
| GET | `/api/aiml/timeseries` | app_sp | viewer | report |
| GET | `/api/apps/connected-artifacts` | app_sp | viewer | report |
| GET | `/api/apps/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/apps/kpi-trend` | app_sp | viewer | report |
| GET | `/api/apps/summary` | app_sp | viewer | report |
| GET | `/api/apps/thumbnail` | app_sp | viewer | status |
| GET | `/api/aws-actual/by-charge-type` | app_sp | viewer | report |
| GET | `/api/aws-actual/by-cluster` | app_sp | viewer | report |
| GET | `/api/aws-actual/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/aws-actual/status` | app_sp | viewer | report |
| GET | `/api/aws-actual/summary` | app_sp | viewer | report |
| GET | `/api/aws-actual/timeseries` | app_sp | viewer | report |
| GET | `/api/azure-actual/by-charge-type` | app_sp | viewer | report |
| GET | `/api/azure-actual/by-cluster` | app_sp | viewer | report |
| GET | `/api/azure-actual/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/azure-actual/status` | app_sp | viewer | report |
| GET | `/api/azure-actual/summary` | app_sp | viewer | report |
| GET | `/api/azure-actual/timeseries` | app_sp | viewer | report |
| GET | `/api/billing-diag` | app_sp | admin | diagnostic |
| GET | `/api/billing/account` | app_sp | viewer | report |
| GET | `/api/billing/account-details` | app_sp | viewer | report |
| GET | `/api/billing/aws-costs` | app_sp | viewer | report |
| GET | `/api/billing/aws-costs-timeseries` | app_sp | viewer | report |
| GET | `/api/billing/by-product` | app_sp | viewer | report |
| GET | `/api/billing/by-workspace` | app_sp | viewer | report |
| GET | `/api/billing/cloud-costs-bundle` | app_sp | viewer | report |
| GET | `/api/billing/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/billing/dashboard-bundle-fast` | app_sp | viewer | report |
| GET | `/api/billing/etl-breakdown` | app_sp | viewer | report |
| GET | `/api/billing/infra-bundle` | app_sp | viewer | report |
| GET | `/api/billing/infra-costs` | app_sp | viewer | report |
| GET | `/api/billing/infra-costs-timeseries` | app_sp | viewer | report |
| GET | `/api/billing/interactive-breakdown` | app_sp | viewer | report |
| GET | `/api/billing/kpi-trend` | app_sp | viewer | report |
| GET | `/api/billing/kpis-bundle` | app_sp | viewer | report |
| GET | `/api/billing/pipeline-objects` | app_sp | viewer | report |
| GET | `/api/billing/platform-kpi-trend` | app_sp | viewer | report |
| GET | `/api/billing/platform-kpis` | app_sp | viewer | report |
| GET | `/api/billing/sku-breakdown` | app_sp | viewer | report |
| GET | `/api/billing/spend-anomalies` | app_sp | viewer | report |
| GET | `/api/billing/spend-by-user-group` | app_sp | viewer | report |
| GET | `/api/billing/sql-breakdown` | app_sp | viewer | report |
| GET | `/api/billing/summary` | app_sp | viewer | report |
| GET | `/api/billing/timeseries` | app_sp | viewer | report |
| GET | `/api/billing/workspaces` | app_sp | viewer | report |
| GET | `/api/budget/configurations` | app_sp | admin | report |
| GET | `/api/budget/configurations/{config_id}` | app_sp | admin | report |
| GET | `/api/budget/dashboard` | app_sp | admin | report |
| GET | `/api/budget/policies` | app_sp | admin | report |
| GET | `/api/budget/policies/{policy_id}` | app_sp | admin | report |
| POST | `/api/cache/clear` | app_sp | admin | settings |
| POST | `/api/conversational/message` | user_oauth | viewer | conversational |
| POST | `/api/conversational/reply` | user_oauth | viewer | conversational |
| GET | `/api/conversational/status` | user_oauth | viewer | conversational |
| GET | `/api/dbsql/by-source` | app_sp | viewer | report |
| GET | `/api/dbsql/by-user` | app_sp | viewer | report |
| GET | `/api/dbsql/by-warehouse` | app_sp | viewer | report |
| GET | `/api/dbsql/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/dbsql/queries-by-user` | app_sp | admin | report |
| GET | `/api/dbsql/status` | app_sp | viewer | report |
| GET | `/api/dbsql/summary` | app_sp | viewer | report |
| GET | `/api/dbsql/timeseries` | app_sp | viewer | report |
| GET | `/api/dbsql/top-queries` | app_sp | viewer | report |
| GET | `/api/dbsql/top-queries-by-source` | app_sp | viewer | report |
| GET | `/api/dbsql/warehouse-type-timeseries` | app_sp | viewer | report |
| GET | `/api/debug-env` | app_sp | admin | diagnostic |
| GET | `/api/debug/lakebase-info` | app_sp | admin | diagnostic |
| POST | `/api/debug/parity-check` | app_sp | admin | diagnostic |
| GET | `/api/debug/parity-status` | app_sp | admin | diagnostic |
| POST | `/api/debug/rebuild-mvs` | app_sp | admin | diagnostic |
| GET | `/api/debug/run` | app_sp | admin | diagnostic |
| POST | `/api/debug/sync-lakebase` | app_sp | admin | diagnostic |
| GET | `/api/deployment` | app_sp | viewer (redacted) | status |
| GET | `/api/deployment-path` | none | public | status |
| GET | `/api/deployment-path/diagnostics` | app_sp | admin | diagnostic |
| GET | `/api/gcp-actual/by-project` | app_sp | viewer | report |
| GET | `/api/gcp-actual/by-service` | app_sp | viewer | report |
| GET | `/api/gcp-actual/by-sku` | app_sp | viewer | report |
| GET | `/api/gcp-actual/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/gcp-actual/status` | app_sp | viewer | report |
| GET | `/api/gcp-actual/summary` | app_sp | viewer | report |
| GET | `/api/gcp-actual/timeseries` | app_sp | viewer | report |
| GET | `/api/genie-cost/dashboard-bundle` | app_sp | viewer (redacted) | report |
| GET | `/api/genie-cost/diagnostics` | app_sp | admin | diagnostic |
| GET | `/api/health` | none | public | status |
| GET | `/api/health/detailed` | app_sp | admin | diagnostic |
| GET | `/api/health/lakebase` | app_sp | viewer (redacted) | status |
| GET | `/api/health/sql-warehouse` | app_sp | viewer (redacted) | status |
| GET | `/api/permissions/check` | app_sp | admin | identity |
| GET | `/api/ping` | none | public | status |
| POST | `/api/prewarm` | app_sp | viewer | report |
| GET | `/api/query-diag` | app_sp | admin | diagnostic |
| GET | `/api/settings` | app_sp | admin | settings |
| PUT | `/api/settings` | app_sp | admin | settings |
| GET | `/api/settings/account-price-multiplier` | app_sp | viewer | report |
| GET | `/api/settings/account-prices` | app_sp | admin | settings |
| GET | `/api/settings/alert-thresholds` | app_sp | admin | settings |
| POST | `/api/settings/alert-thresholds` | app_sp | admin | settings |
| POST | `/api/settings/alerts/run` | app_sp | admin | settings |
| GET | `/api/settings/app-links` | app_sp | admin | settings |
| GET | `/api/settings/architecture-pdf` | app_sp | viewer | status |
| POST | `/api/settings/auth-mode` | app_sp | admin | settings |
| GET | `/api/settings/auth-status` | app_sp | viewer (redacted) | status |
| GET | `/api/settings/azure-connections` | app_sp | admin | settings |
| POST | `/api/settings/azure-connections` | app_sp | admin | settings |
| DELETE | `/api/settings/azure-connections/{connection_id}` | app_sp | admin | settings |
| GET | `/api/settings/billing-access` | app_sp | admin | settings |
| GET | `/api/settings/branding` | app_sp | admin | settings |
| PUT | `/api/settings/branding/organizations` | app_sp | admin | settings |
| DELETE | `/api/settings/branding/organizations/{domain}` | app_sp | admin | settings |
| DELETE | `/api/settings/branding/organizations/{domain}/logo` | app_sp | admin | settings |
| GET | `/api/settings/branding/organizations/{domain}/logo` | app_sp | admin | settings |
| PUT | `/api/settings/branding/organizations/{domain}/logo` | app_sp | admin | settings |
| GET | `/api/settings/catalog` | app_sp | admin | settings |
| POST | `/api/settings/catalog` | app_sp | admin | settings |
| GET | `/api/settings/cloud-connections` | app_sp | admin | settings |
| POST | `/api/settings/cloud-connections` | app_sp | admin | settings |
| DELETE | `/api/settings/cloud-connections/{connection_id}` | app_sp | admin | settings |
| GET | `/api/settings/cloud-provider` | app_sp | viewer | status |
| GET | `/api/settings/config` | app_sp | admin | settings |
| GET | `/api/settings/materialized-view-runbook` | app_sp | admin | settings |
| DELETE | `/api/settings/mv-sources` | app_sp | admin | settings |
| GET | `/api/settings/mv-sources` | app_sp | viewer | status |
| POST | `/api/settings/mv-sources` | app_sp | admin | settings |
| GET | `/api/settings/mv-sources/preview` | app_sp | admin | settings |
| GET | `/api/settings/pricing-mode` | app_sp | viewer | status |
| PUT | `/api/settings/pricing-mode` | app_sp | admin | settings |
| POST | `/api/settings/refresh-mvs` | app_sp | admin | settings |
| GET | `/api/settings/resources` | app_sp | admin | settings |
| GET | `/api/settings/schedule` | app_sp | admin | settings |
| POST | `/api/settings/schedule` | app_sp | admin | settings |
| GET | `/api/settings/tables` | app_sp | admin | settings |
| GET | `/api/settings/usage-tracking` | user_identity | viewer | status |
| PUT | `/api/settings/usage-tracking` | user_identity | viewer | settings |
| GET | `/api/settings/user-permissions` | app_sp | admin | settings |
| POST | `/api/settings/user-permissions` | app_sp | admin | settings |
| GET | `/api/settings/warehouses` | app_sp | admin | settings |
| GET | `/api/settings/webhook` | app_sp | admin | settings |
| POST | `/api/settings/webhook` | app_sp | admin | settings |
| POST | `/api/settings/webhook/send-alert` | app_sp | admin | settings |
| POST | `/api/settings/webhook/test` | app_sp | admin | settings |
| GET | `/api/setup-diag` | app_sp | admin | diagnostic |
| POST | `/api/setup/aws-cur/create-tables` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/aws-cur/refresh` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/aws-cur/status` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/bootstrap-admin` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/bootstrap-state` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/complete` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/create-tables` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/created-tables` | user_oauth_or_app_sp | admin | setup |
| DELETE | `/api/setup/drop-materialized-views` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/ensure-catalog` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/ensure-schema` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/grant-catalog-access` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/grant-sp-system-access` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/list-catalogs` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/list-schemas` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/list-workspaces` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/mark-complete` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/mv-overrides` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/mv-overrides` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/preflight-catalog` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/readiness` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/refresh-tables` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/rerun` | user_oauth_or_app_sp | admin | setup |
| POST | `/api/setup/reset-bootstrap` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/role-preflight` | user_oauth | admin | setup |
| POST | `/api/setup/save-workspace-filter` | user_oauth_or_app_sp | admin | setup |
| GET | `/api/setup/status` | app_sp | viewer (redacted) | status |
| GET | `/api/setup/workspace-filter` | app_sp | viewer | status |
| GET | `/api/sql/warehouse-health` | app_sp | viewer | report |
| GET | `/api/sql/warehouse-health/idle-time` | app_sp | viewer | report |
| GET | `/api/sql/warehouse-health/{warehouse_id}` | app_sp | viewer | report |
| GET | `/api/tagging/available-tags` | app_sp | viewer | report |
| GET | `/api/tagging/cost-by-tag` | app_sp | viewer | report |
| GET | `/api/tagging/cost-by-tag-key` | app_sp | viewer | report |
| GET | `/api/tagging/coverage-timeseries` | app_sp | viewer | report |
| GET | `/api/tagging/dashboard-bundle` | app_sp | viewer | report |
| GET | `/api/tagging/summary` | app_sp | viewer | report |
| GET | `/api/tagging/top-objects-by-tag` | app_sp | viewer | report |
| GET | `/api/tagging/untagged/clusters` | app_sp | viewer | report |
| GET | `/api/tagging/untagged/endpoints` | app_sp | viewer | report |
| GET | `/api/tagging/untagged/jobs` | app_sp | viewer | report |
| GET | `/api/tagging/untagged/pipelines` | app_sp | viewer | report |
| GET | `/api/tagging/untagged/warehouses` | app_sp | viewer | report |
| GET | `/api/user/feedback-targets` | app_sp | viewer | status |
| GET | `/api/user/me` | user_identity | signed_in | identity |
| GET | `/api/user/organization` | app_sp | signed_in | identity |
| GET | `/api/user/organization/logo` | app_sp | signed_in | identity |
| GET | `/api/user/scope` | user_identity | viewer | identity |
| GET | `/api/user/service-principals` | app_sp | admin | report |
| GET | `/api/users-groups/bundle` | app_sp | viewer | report |
| GET | `/api/users-groups/debug-groups` | app_sp | admin | diagnostic |
| GET | `/api/users-groups/groups-bundle` | app_sp | viewer | report |
| GET | `/api/users-groups/report-config` | app_sp | admin | report |
| POST | `/api/users-groups/report-config/user-alert` | app_sp | admin | settings |
| DELETE | `/api/users-groups/report-config/user-alert/{email_or_id}` | app_sp | admin | settings |
| POST | `/api/users-groups/report-config/weekly-report` | app_sp | admin | settings |
| DELETE | `/api/users-groups/report-config/weekly-report/{email_or_id}` | app_sp | admin | settings |
| POST | `/api/users-groups/send-test-report` | app_sp | admin | settings |
| GET | `/api/users-groups/user-detail/{email}` | app_sp | admin | report |
| GET | `/api/users-groups/user-growth` | app_sp | viewer | report |
