# Gold data access and upgrade audit

Gold contains account-level reporting data. The dashboard reads it as the app
service principal (SP). The app's roles, masking, and report permissions do
not apply to direct SQL warehouse or Lakebase connections, Delta Sharing
recipients, or saved exports. Do not grant the app's viewer group database
access just to let it use the dashboard.

## What bundle setup grants

- **Unity Catalog:** The setup identity creates the dedicated app schema and
  grants the app SP `USE CATALOG`, `USE SCHEMA`, and `CREATE TABLE` there.
  The build task grants `SELECT` and, for app-managed writable tables,
  `MODIFY` on named Gold and fallback tables that exist. Known fallback
  views receive `SELECT` only. No `SELECT` or `MODIFY` is granted on the
  whole schema. The app still needs `CAN USE` on its SQL warehouse.
- **Lakebase:** The app binding needs `CAN_CONNECT_AND_CREATE` because the
  runtime creates tables. Bundle setup grants `USAGE, CREATE` on the two
  dedicated app schemas to the app's mapped roles. It grants table DML
  only on named state and synced Gold tables (including the sync watermark),
  and `USAGE` only on sequences owned by columns of those tables. It does
  not grant access on all tables/sequences or change default privileges.
  `public.setup_state` is a special case: `USAGE` on schema `public` and
  `SELECT, INSERT, UPDATE` on that table, **to the named app roles**, not to
  PostgreSQL's `PUBLIC` pseudo-role. Do not configure `public` as an app or
  Gold storage schema.
- **Fresh, upgrade, and repair:** Setup creates or migrates state before
  granting its named objects. The build grants named Gold objects after
  a successful copy. A rerun refreshes grants even if healthy Gold already
  has a completion marker. Missing optional objects are not granted; the
  runtime owns objects it creates itself. Grant owner-managed custom
  sources individually; a table is not automatically trusted because it is
  in the same schema.

Setup does not revoke existing grants, change ownership, or undo customer
defaults. An old schema grant may be indistinguishable from a customer grant
on the same role and schema. An administrator should audit and narrow it
explicitly after confirming the app identity and any v1 rollback or downstream
dependencies. Older SQL grant templates in `setup/sql/` may still contain
blanket grants; use the bundle or the current wizard's scoped repair SQL
instead.

## Preflight and manual audit

1. **Identify the principals and locations.** Record the app's current client
   UUID (not the display name), the mapped Lakebase login, the bundle job's Run
   as identity, and the actual catalog/schema, Lakebase project/branch/database
   and schemas. Verify warehouse `CAN USE` for the job identity and current app
   SP. The job identity needs the rights to build the configured Gold, copy it
   into Lakebase, and grant the resulting objects; bootstrap is not a request
   to give the app or job account/metastore admin. Keep both data schemas
   dedicated to the app, especially if reusing a catalog or branch. Have the
   relevant owner grant missing object privileges instead of widening all
   schema permissions. If a table replacement requires ownership, resolve
   ownership for that named object with its owner; a blanket grant is not the
   substitute.
2. **Check Unity Catalog as the catalog/schema owner or an authorized auditor.**
   Run `SHOW GRANTS ON CATALOG <catalog>`, `SHOW GRANTS ON SCHEMA
   <catalog>.<schema>` and `SHOW GRANTS ON TABLE <fully-qualified-object>` for
   `daily_usage_summary`, `dbsql_cost_per_query`, `daily_dbsql_top`, and
   `use_case_query_objects` if present (include legacy/preview variants and
   `__unified` views where used). Review `SELECT`, `MODIFY`, `ALL PRIVILEGES`,
   `MANAGE`, ownership, and catalog/schema inheritance for `account users`,
   viewer groups, and other shared principals. Check nested group membership
   and any Delta Sharing exports of those objects separately. Keep the two
   mandatory billing source reads to `system.billing.usage` and
   `system.billing.list_prices`; grant optional system or administrator-managed
   sources by exact table when enabled. Query detail specifically needs
   `SELECT` on `system.query.history` for the build/warehouse paths that use it,
   plus the corresponding `USE CATALOG` and `USE SCHEMA`.
3. **Check Lakebase as a branch owner or an authorized auditor.** Check
   database `CONNECT` and role memberships, schema `USAGE` and `CREATE`, and
   relation and column privileges (including `PUBLIC`). Check `public`,
   the working schema, and the Gold schema, not just `search_path`. In `psql`,
   run `\l+`, `\dn+`, `\dp public.setup_state`, `\dp <working_schema>.*`,
   `\dp <gold_schema>.*`, `\ddp`, and `\du+`. In ACL output the empty grantee
   (`=…/grantor`) means `PUBLIC`. In default privileges review both global
   rules and schema-specific rules for the setup, app, and previous creator
   roles. `USAGE` on `public` is not table access; unrestricted `CREATE` on a
   schema in the app's search path is a separate issue. The app installer
   does not alter database-wide or `public` defaults.
4. **Verify effective access before removing legacy rules.** Check with the
   app SP and a representative non-admin viewer, not a catalog owner,
   Lakebase owner, or superuser. Confirm the app SP can read the expected
   objects and run a routine refresh, and that an ordinary app viewer has no
   direct database access unless separately authorized. In Lakebase,
   `has_schema_privilege('<login>', '<schema>', 'USAGE')` and
   `has_any_column_privilege('<login>', '<schema>.daily_dbsql_top', 'SELECT')`
   include effective memberships and `PUBLIC`; use the equivalent check on
   other sensitive objects. First install exact grants needed by approved
   consumers and exercise the Lakebase read and warehouse fallback. Then have
   the relevant owner remove only the scoped current/default grants they have
   approved removing. Removing defaults does not remove existing table ACLs.

## SQL text retention

- The warehouse `dbsql_cost_per_query` holds per-query statement text; the
  Lakebase sync excludes that table. Audit `dbsql_cost_per_query_prpr` too
  if retained from an older deployment.
- The `daily_dbsql_top` build stores the first 200 characters of each top
  statement (up to 50 per day on a full build) in warehouse Gold and copies
  that preview, IDs, and links to Lakebase. This is query text, not an
  anonymized value. `use_case_query_objects` can also derive its object label
  from query text (up to 100 characters).
- The previews and text-derived labels are still used by SQL Warehousing's
  text search, drill-downs, and exports, and by use-case object display.
  Dropping a column or filtering only the bootstrap copy would break those
  workflows or leave the recurring refresh and warehouse fallback storing
  or returning the same content. This change intentionally leaves those
  data shapes intact, including existing history. Restrict direct access
  to the named objects and caches/exports that carry dashboard data. If a
  deployment requires no retained text, change all producers, consumers,
  fallback paths, and shared artifacts together, and plan historical
  cleanup separately (including Delta history, Lakebase recovery history,
  and retained exports).
