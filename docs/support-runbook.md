# Support Runbook

v2.1 is field-supported, not covered by Databricks Support SLAs. Start with the
failed layer and collect only the evidence needed for that symptom.

## First checks

1. Confirm the setup job's latest run and failed task.
2. Confirm the Databricks App is `RUNNING`.
3. Call `/api/health`, then `/api/setup/readiness?refresh=true`.
4. In **Settings → Data & tables**, compare the warehouse build and Lakebase
   sync watermarks.
5. In **Settings → Debugger**, run diagnostics.

Do not rebuild or destroy resources before recording the failed task, readiness
response, and watermarks.

## Setup job failed

| Failed task | Check |
|---|---|
| `validate` | Profile/workspace, warehouse ID, catalog/schema, endpoint path, deployment target |
| `bootstrap_lakebase` | Lakebase project/endpoint status, app binding, OAuth role/default privileges |
| `migrate_delta` | Upgrade target, v1 state location, source read grants |
| `build_gold` | Required system-table grants, catalog/schema DDL grants, warehouse capacity |
| `seed_genie` | Space ID, space visibility, `CAN_RUN` grant; core app can continue without Genie |
| `setup_usage_policy` | Account ID and account-level privilege; assess whether this optional capability may remain degraded |
| `verify` | Read the specific failed readiness assertion; do not assume earlier tasks failed |

After fixing the prerequisite, rerun `cost_obs_setup` with the same target,
profile, and variables.

## App is not running

- Inspect the Apps deployment status and startup logs.
- Confirm the deployed source contains the committed `app/static` frontend.
- Confirm the SQL warehouse and Lakebase bindings exist.
- Confirm `ENDPOINT_NAME` is a full
  `projects/.../branches/production/endpoints/primary` path.
- Confirm the command starts `backend.app:app` with two workers.

Do not run a frontend build in the customer workspace.

## Dashboard is empty or unavailable

1. Check readiness for core `system.billing` grants.
2. Choose a date range known to contain usage.
3. Check warehouse gold row counts and build watermark.
4. Check Lakebase sync watermark.
5. If Lakebase is failing, set `COST_OBS_LAKEBASE_READ=off` only as a temporary
   diagnostic/recovery action; redeploy the bundle to make a durable change.

An empty Lakebase copy should fall back to warehouse gold. If both copies are
empty, fix the build/source problem rather than clearing caches repeatedly.

## Data is stale

- Billing system tables can lag by minutes to hours.
- If the warehouse build watermark is stale, inspect the scheduled rebuild.
- If build is current but Lakebase sync is stale, inspect per-table sync status.
- If both are current, clear the affected tab cache from the app; do not run a
  full rebuild for a response-cache issue.

## Source-label filter fails

Source-label filters intentionally use warehouse unified views.

- Confirm the shared source is registered and its catalog/schema are readable.
- Confirm the selected source publishes the gold table required by the tab.
- Confirm the warehouse is available even when unfiltered Lakebase reads work.
- Treat a typed capability-unavailable response as expected for a partial
  share.

## Genie is unavailable

- Static Genie cost reporting depends on billing gold, not a Genie space.
- Ask Genie requires a stored/configured space ID and user access to the space
  and curated tables.
- Verify setup's `seed_genie` task and the signed-in user's permissions.
- Do not replace user-authenticated Ask Genie with app-service-principal calls
  as a troubleshooting shortcut.

## Unity Gateway is unavailable

- AI/ML cost views can work from billing gold without token telemetry.
- Request/token/latency views require the configured administrator-managed
  derived usage table.
- Catalog inventory depends on workspace API permissions and can differ from
  usage coverage.
- Follow [Unity Gateway setup](AI_GATEWAY_SETUP.md).

## Permission failures

Use [Permissions](PERMISSIONS.md). Verify the failing principal: dashboard and
build paths normally use the app service principal; Ask Genie and selected
identity operations are user-context exceptions.

## Escalation package

Provide:

- source commit, bundle target, and app name;
- setup run ID and failed task;
- app deployment state;
- redacted readiness/diagnostics output;
- warehouse build and Lakebase sync watermarks;
- affected tab, date range, workspace/source-label filters;
- whether warehouse-only mode changes the symptom.

Never include tokens, database credentials, webhook secrets, or customer data
rows.
