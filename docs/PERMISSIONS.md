# Permissions and Identities

v2 separates the signed-in user, app service principal, deployment operator,
and privileged administrators. Do not solve a missing grant by making the app
service principal a workspace, metastore, or account administrator.

## Identity matrix

| Operation | Identity | Required access |
|---|---|---|
| DAB deploy | Deployment operator | Create/update Apps, Jobs, Lakebase; target workspace access |
| Gold build/refresh | App service principal | Warehouse `CAN USE`; UC use/select/create privileges |
| Lakebase serve/state/sync | App service principal | Bound `CAN_CONNECT_AND_CREATE`; runtime schema/role grants |
| Dashboard viewer requests | App service principal for data; signed-in email for app role | Viewer/admin app role |
| Settings, rebuild, permissions changes | App service principal for data plus signed-in administrator check | App administrator role |
| Ask Genie | Signed-in user | Space, warehouse, and curated-table access |
| Group/entitlement lookup | Forwarded user token where present; SP fallback | Relevant SCIM/workspace API read access |
| Unity Gateway derived usage | App service principal | `SELECT` on the administrator-managed table |

## Core Unity Catalog grants

The app service principal needs:

- `USE CATALOG` on `system`;
- `USE SCHEMA` and `SELECT` for required system tables;
- `USE CATALOG`, `USE SCHEMA`, and table-creation/write privileges in the
  configured gold catalog/schema;
- `SELECT` on registered shared-source schemas;
- `CAN USE` on the bound SQL warehouse.

Core billing requires `system.billing.usage` and
`system.billing.list_prices`. Other system tables enable SQL, compute,
Lakeflow, workspace-name, serving, tagging, and KPI capabilities. Setup and
readiness classify missing optional access rather than treating every table as
a core blocker.

Use the grant bundle produced by setup/readiness for the deployed app service
principal. Do not copy a principal ID from another app or release.

## Application roles

Application roles control API actions; they do not grant Unity Catalog access.

- **Viewer:** dashboard reads and report access.
- **Administrator:** settings mutations, rebuilds, app role management, and
  other protected operations.

FastAPI enforces roles server-side. Hiding a frontend control is not a security
boundary.

## API route matrix

Every API route has a principal and a minimum role, enforced by middleware
(`app/backend/route_policy.py`); unlisted routes are refused. The full table is
in [API route role matrix](ROUTE_POLICY.md). Forwarded identity headers are
trusted only inside Databricks Apps. Diagnostic responses are admin-only and
have credentials redacted; a few status responses the dashboard needs (SQL
warehouse, Lakebase, deployment, setup status, Genie cost) drop infrastructure
identifiers for non-admins. Dashboards state their scope: static reports are
account reporting read by the app service principal, and Ask Genie runs as the
signed-in user.

## Genie exception

Ask Genie intentionally uses the signed-in user. A user can therefore view the
cost dashboard through app-service-principal gold while lacking Ask Genie
access, or vice versa. Diagnose those permissions separately.

## Unity Gateway exception

The account-admin-only source is prepared outside the app. Grant the app
service principal access to the derived table only. Never grant account-admin
to the app.

## Verification

After deployment:

1. confirm readiness names the current app service principal;
2. confirm core warehouse and system-table checks pass;
3. test a viewer and administrator;
4. test Ask Genie as a representative non-admin user;
5. verify source-label/shared-source access with the app service principal.
