# v1 to v2.1 Migration

The supported migration is a side-by-side DAB upgrade. v1 stays available
until v2 passes validation.

## Preserved

- existing Unity Catalog catalog/schema and compatible gold tables;
- existing SQL warehouse;
- supported settings, app roles, alerts, and workspace scope migrated into
  Lakebase;
- source billing history, which remains in Databricks system tables.

## New in v2

- a separate v2 Databricks App;
- a Lakebase project and serving copy;
- additional warehouse gold tables;
- static Genie cost and Ask Genie surfaces;
- Unity Gateway as the AI/ML parent surface;
- DAB-owned setup and repair.

## Procedure

1. Complete [Pre-deployment checklist](PRE_DEPLOYMENT_CHECKLIST.md).
2. Record v1 catalog, schema, warehouse, administrators, workspace scope,
   alerts, and known customizations.
3. Check out the exact v2 release commit.
4. Follow the `upgrade` commands in
   [DEPLOYMENT_V2.1.md](DEPLOYMENT_V2.1.md), passing the v1
   catalog/schema/warehouse.
5. Let `cost_obs_setup` migrate supported state, incrementally refresh existing
   gold, create new gold, and full-load Lakebase.
6. Complete [Post-deploy smoke check](post-deploy-smoke-check.md).
7. Cut users over only after headline totals and migrated state are accepted.
8. Retain v1 for the agreed rollback period.

## Validation

The migration writes a versioned report (`migration-report.v1`) to the
setup job output and to Lakebase `setup_state` under the
`migrate_delta:v1.2-to-v2.v1` step: for each dataset, the outcome, source and
target row counts, and a checksum, plus `v1_tables_modified: false`. Items
flagged `requires_secret_reconfiguration` need their credentials re-entered as
secret references in Settings.

Setup refuses to guess the deployment mode: if it cannot tell whether a v1
install exists, it stops and asks for `DEPLOYMENT_MODE` (the `-t upgrade`
target sets `migrate`).

Then compare v1 and v2 with the same:

- date range and workspace scope;
- list-price/account-price setting;
- source selection;
- system-table freshness window.

Expected product-shape changes are not data loss: AI/ML appears under Unity
Gateway, Genie reporting is a separate tab, and optional capabilities can show
explicitly unavailable.

## Failure handling

- A failed v2 setup does not require destroying v1.
- Fix the named prerequisite and rerun the idempotent setup job.
- Do not force `fresh` against the v1 schema as a shortcut; it can rebuild gold
  and bypass migration expectations.
- If cutover has occurred and v2 is unusable, follow
  [Rollback and uninstall](ROLLBACK_AND_UNINSTALL.md).
