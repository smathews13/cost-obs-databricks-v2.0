# Permissions and Identities

v2 separates the signed-in user, app service principal, deployment operator,
and privileged administrators. Do not solve a missing grant by making the app
service principal a workspace, metastore, or account administrator.

## Identity matrix

| Operation | Identity | Required access |
|---|---|---|
| DAB deploy | Deployment operator | Create/update Apps, Jobs, Lakebase; target workspace access |
| Gold build/refresh | Bundle job identity for scheduled refresh; app service principal for in-app rebuild | Warehouse `CAN USE`; UC use/select/create privileges |
| Lakebase serve/state/sync | App service principal at runtime; job identity for bundle setup and sync | Bound `CAN_CONNECT_AND_CREATE`; runtime schema/role grants |
| Dashboard viewer requests | App service principal for data; signed-in email for app role | App `CAN_USE` plus explicit in-app Consumer or Administrator role |
| Settings, rebuild, permissions changes | App service principal for data plus signed-in administrator check | App administrator role |
| Ask Genie | Signed-in user | Space, warehouse, and curated-table access |
| Dashboard group/entitlement lookup | App service principal | Relevant SCIM/workspace API read access |
| Unity Gateway derived usage | App service principal | `SELECT` on the administrator-managed table |

## Core Unity Catalog grants

The app service principal needs:

- `USE CATALOG` on `system`;
- `USE SCHEMA` and `SELECT` for required system tables;
- `USE CATALOG` and `USE SCHEMA` on the dedicated Gold storage, `CREATE TABLE`
  there and read/write privileges only on the app-managed objects that need them;
- `SELECT` on the registered shared-source tables that are used;
- `CAN USE` on the bound SQL warehouse.

Core billing requires `system.billing.usage` and
`system.billing.list_prices`. Other system tables enable SQL, compute,
Lakeflow, workspace-name, serving, tagging, and KPI capabilities. Setup and
readiness classify missing optional access rather than treating every table as
a core blocker.

Use the grant bundle produced by setup/readiness for the deployed app service
principal. Do not copy a principal ID from another app or release.
The wizard attempts an automatic grant only with a matching delegated user
identity and verified authority on the relevant Unity Catalog resource. It
never substitutes the app's credentials. The shipped bundle requests Genie
user authorization, not broad SQL and catalog scopes. For that default, use
the copyable SQL in setup/readiness and have an authorized grantor run it.
If the storage catalog or schema is missing, have an authorized operator
create the dedicated storage before applying the grants.
App startup does not change Unity Catalog or warehouse permissions, or enable
system schemas. If `system.access` is unavailable, an authorized Databricks
administrator can enable it before granting access to the named tables. Core
billing can still run without the optional workspace metadata.

## Application roles

Application roles control API actions; they do not grant Unity Catalog access.

- **Consumer (viewer):** dashboard reads and report access.
- **Administrator:** settings mutations, rebuilds, app role management, and
  other protected operations.

`CAN_USE` alone only permits opening the app. Before upgrading, make sure that
all intended viewers are explicitly listed in **Settings → User permissions**.
For Databricks Apps with a Lakebase binding, Lakebase is authoritative for
roles in every reporting mode. The app does not read stale Delta copies or
local files if Lakebase is unavailable. Requests fail closed. Reports still
show the app deployment's configured workspace scope, which can be
account-wide; a viewer's own Unity Catalog grants do not filter these reports.
Only assign the Consumer role to users authorized for that entire scope.

Non-admin report responses, including the data used to create CSV and PDF
exports, always mask recognized identities and SQL text. Identity-based
drill-down and SQL by-user detail require an app admin. Masking does not turn a
report into anonymous data or protect direct access to the underlying data.
See [Gold data access and upgrade audit](GOLD_DATA_ACCESS.md).

## API route matrix

Every API route has a principal and a minimum role, enforced by middleware
(`app/backend/route_policy.py`); unlisted routes are refused. The full table is
in [API route role matrix](ROUTE_POLICY.md). Databricks documents that its
[Apps reverse proxy supplies the forwarded identity headers](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/http-headers).
Run this app only behind that proxy; do not expose the container directly or
reuse its Apps runtime configuration in another hosting environment. The app
rejects missing and ambiguous forwarded identity, and checks the calling
identity before using delegated credentials for Genie or grants.
Diagnostic responses are admin-only and
have credentials redacted; a few status responses the dashboard needs (SQL
warehouse, Lakebase, deployment, setup status, Genie cost) drop infrastructure
identifiers for non-admins. Dashboards state their scope: static reports are
account reporting read by the app service principal, and Ask Genie runs as the
signed-in user.

## Genie exception

Ask Genie requires app report access and uses the signed-in user, never the
service principal. A user may be able to view reports but not have Genie
access. Genie data is governed by the user's permissions; report masking
is not a filter on free-form Genie answers.

## Unity Gateway exception

The account-admin-only source is prepared outside the app. Grant the app
service principal access to the derived table only. Never grant account-admin
to the app.

## Verification

After deployment:

1. confirm readiness names the current app service principal;
2. confirm core warehouse and system-table checks pass;
3. run the [live second-user acceptance checks](LIVE_ACCESS_VERIFICATION.md);
4. test Ask Genie as a representative non-admin user where enabled;
5. verify source-label/shared-source access with the app service principal.
