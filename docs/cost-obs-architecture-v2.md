# cost-obs v2.1 Architecture

> Customer-safe architecture reference · Current as of 2026-12-10

cost-obs is a Databricks App with a React client and a FastAPI service. A SQL
warehouse computes governed gold from Unity Catalog system tables. Lakebase
stores application state and is the normal serving database for copied gold.
Warehouse gold remains the durable analytical copy and the fallback path.

## System view

```
Browser / React
  authenticated Databricks Apps session
              |
              v
FastAPI (2 workers)
  app roles, validation, source labels, response shaping
        |                              |
        | normal serving               | build, fallback, source filters
        v                              v
Lakebase (Postgres)              SQL warehouse
  copied serving gold              25+ UC gold tables
  settings and roles               built from system.*
  alerts and cache                 unified shared-source views
        ^                              |
        | app-managed range copy       |
        +------------------------------+

Ask Genie ---------------- signed-in user ----------------> Genie space
Unity Gateway catalog ---- app service principal --------> workspace APIs
```

## Data planes

| Plane | Purpose | Principal |
|---|---|---|
| Browser/API | Authenticated UI, filters, role enforcement | Signed-in Databricks Apps user |
| Lakebase serving | Dashboard bundles, app state, cache, refresh status | App service principal through the Lakebase binding |
| Warehouse gold | Build/refresh, fallback reads, source-label filtering | App service principal through the SQL warehouse binding |
| Ask Genie | Conversational cost questions | Signed-in user's workspace identity |
| SCIM/user exceptions | Group and entitlement lookup where available | Forwarded user token first, app service principal fallback |
| Unity Gateway catalog | Registered model/MCP service inventory | App service principal |

Forwarded identity is never treated as authority for administrator operations
without the application's server-side role check.

## Warehouse-gold pipeline

The warehouse reads account-level system tables and builds more than 25
customer gold tables. The exact inventory is code-owned by the materialized
view registries; examples include:

- core spend: `daily_usage_summary`, `daily_product_breakdown`,
  `daily_workspace_breakdown`, and `daily_sku_breakdown`;
- SQL: `sql_tool_attribution`, `daily_query_stats`, `daily_dbsql_source`,
  `daily_dbsql_top`, `daily_dbsql_warehouse_type`, and
  `daily_warehouse_idle`;
- products: Apps, Genie, AI/ML, jobs/pipelines, users, tags, KPIs, and
  optimizer findings;
- optional sources: Unity Gateway usage and connected cloud invoice gold.

The setup job performs a 180-day initial build. Scheduled and administrator
refreshes incrementally reprocess recent source windows. The warehouse copy is
the analytical source of truth; Lakebase copies are replaceable serving data.

## Lakebase serving and fallback modes

`COST_OBS_LAKEBASE_READ` controls serving:

| Mode | Served response | Intended use |
|---|---|---|
| `on` (customer default) | Lakebase first; warehouse gold on Lakebase error, empty result with available gold, missing binding, or active reload | Supported steady state |
| `shadow` | Warehouse gold; Lakebase queried in the background for parity logging | Migration diagnostics |
| `off` | Warehouse gold only | Recovery diagnostics |

In `on`, the app does not silently manufacture zeroes. If neither serving copy
can answer, the route returns an unavailable/degraded result.

After a warehouse build, the app range-replaces the affected date window in
Lakebase under the same write guard. Per-table watermarks track warehouse build
and Lakebase copy separately. The sync is app-managed; Databricks managed
synced tables and a Unity Catalog catalog over Lakebase are not used.

## Shared sources and source labels

Administrators can register compatible warehouse-gold sources, commonly from
Delta Sharing.

1. Local and compatible shared tables are validated in the warehouse.
2. Unified warehouse views add a `source_label` provenance column.
3. Unfiltered rows are copied into Lakebase for normal serving.
4. A request that filters `source_labels` is routed to warehouse unified views,
   because the Lakebase serving shape does not retain `source_label`.
5. If a selected source lacks a required table, the API reports that capability
   as unavailable rather than returning an invented empty result.

Connected cloud invoice actuals are not published through the gold-sharing
runbook.

## Application state

Lakebase is authoritative for application-written state:

- configuration, schedule, workspace scope, and shared-source registry;
- administrator/viewer role overrides;
- alerts, alert events, tagging rules, and cloud connections;
- shared response cache and workspace-name cache;
- setup state, build progress, refresh history, and sync watermarks;
- the Genie space ID created or reused by setup.

Some migration/recovery compatibility writes may remain in Delta or local
storage. They are not the normal serving source.

## Genie and Unity Gateway

The Genie tab is static reporting from gold. Ask Genie is a separate
conversation surface against one curated Genie space. Setup creates or reuses
the space and grants the app service principal `CAN_RUN`, but conversation
calls use the signed-in user so that user's space and Unity Catalog permissions
apply.

Unity Gateway contains AI/ML cost views. Token, latency, request, and service
analytics are optional because `system.ai_gateway.usage` requires account-admin
access. An account admin must publish a readable derived table and provide its
FQN. The Catalog sub-tab uses workspace APIs and may have different coverage
than usage gold.

## Security and data boundaries

- Databricks Apps authenticates browser sessions; FastAPI enforces viewer and
  administrator roles on every protected operation.
- The app service principal receives `CAN USE` on the bound warehouse and
  `CAN_CONNECT_AND_CREATE` on the Lakebase binding. Unity Catalog grants are
  separate and least-privilege.
- Warehouse gold and Lakebase remain in the customer environment. The browser
  never receives database credentials.
- Workspace scope is enforced in API queries. Lakebase is not exposed as a
  general end-user SQL endpoint.
- Source labels identify provenance but are not an authorization boundary.
- Secrets and connection values must not be stored in documentation, source
  labels, logs, or generated reports.
- Optional usage telemetry is off by default and hashes user email values.

See [Permissions and identities](PERMISSIONS.md) for the operator grant model.

## Refresh and failure behavior

| Condition | Behavior |
|---|---|
| Lakebase gold is ready | Serve from Lakebase |
| Lakebase query fails or returns empty while warehouse gold has rows | Serve warehouse gold and log the fallback |
| Lakebase table is mid full reload | Serve warehouse gold |
| Source-label filter is active | Read warehouse unified views |
| Optional source/table is absent | Mark only that capability unavailable |
| Required source/grant is absent | Setup or route fails with a remediation message |
| Concurrent build/refresh starts | Cross-worker write guard serializes the operation |

Billing system tables can lag by minutes to hours. The product reports
freshness watermarks and does not claim real-time spend.

## Deployment boundary

DAB owns the app, bindings, Lakebase project, endpoint settings, and setup job.
The setup job owns grants and data initialization that cannot be declared
safely at plan time. Databricks Apps starts FastAPI with two workers and serves
the committed frontend artifact; customer deployment does not build the
frontend.

See [the deployment guide](DEPLOYMENT_V2.1.md) for the supported fresh and
upgrade motions.
