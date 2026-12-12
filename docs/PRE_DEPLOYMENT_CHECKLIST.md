# Pre-deployment Checklist

Use this before either customer motion in
[DEPLOYMENT_V2.1.md](DEPLOYMENT_V2.1.md). Do not begin a DAB deploy until every
required item has an owner.

## Deployment decision

- [ ] Motion is `fresh` or `upgrade`; customer target and app name are agreed.
- [ ] A maintenance/cutover window is scheduled.
- [ ] Upgrade only: v1 remains available until the v2 smoke check passes.
- [ ] Local customizations and the exact source commit to deploy are recorded.

## Workspace and CLI

- [ ] Databricks Apps and Unity Catalog are enabled.
- [ ] Databricks CLI 0.240+ is installed.
- [ ] A CLI profile authenticates to the intended customer workspace.
- [ ] `databricks current-user me --profile <profile>` returns the expected
      identity and workspace.
- [ ] The deployer can create/update Apps, Jobs, and Lakebase resources.

Do not collect a personal access token in a document or handoff. Use the
customer's approved CLI authentication.

## Required resource values

- [ ] Target catalog: `________________`
- [ ] Target schema: `________________`
- [ ] SQL warehouse ID: `________________`
- [ ] Lakebase project name: `________________`
- [ ] Workspace scope (empty/all or explicit IDs): `________________`
- [ ] Upgrade only: catalog/schema/warehouse match the live v1 deployment.

Use a Serverless or Pro warehouse. Serverless Medium is the recommended
starting point for the initial 180-day gold build.

## Data access

- [ ] `system.billing.usage` is readable by the administrator who will apply
      grants.
- [ ] `system.billing.list_prices` is readable.
- [ ] The target catalog/schema can hold 25+ gold tables.
- [ ] A workspace administrator can grant the app service principal `CAN USE`
      on the warehouse.
- [ ] A metastore administrator can apply the generated Unity Catalog grants.
- [ ] Optional system-table access is classified as enabled or accepted as
      unavailable.

See [Permissions](PERMISSIONS.md) for the identity/grant matrix.

## Optional capabilities

- [ ] Genie: create/reuse choice and space owner are recorded.
- [ ] Unity Gateway telemetry: an account admin owns the derived usage table,
      refresh, and grants.
- [ ] Shared sources: provider, recipient catalog/schema, source labels, and
      capability expectations are recorded.
- [ ] Cloud invoice actuals: the customer owns the cloud export and connected
      Unity Catalog tables.
- [ ] `databricks_account_id` is available if account-level APIs are required.

Missing optional dependencies must produce an explicit unavailable state; they
do not block core billing deployment.

## Upgrade safety

- [ ] Current v1 catalog/schema/warehouse values are exported.
- [ ] v1 app state that should migrate is reviewed.
- [ ] Current alerts, workspace scope, and administrators are recorded.
- [ ] A rollback owner and decision point are named.
- [ ] The v1 app will not be destroyed as part of the v2 deploy.

Read [v1 to v2 migration](MIGRATION_V1_TO_V2.md) and
[Rollback and uninstall](ROLLBACK_AND_UNINSTALL.md).

## Final gate

- [ ] `databricks bundle validate` succeeds with the exact target/profile/vars
      that will be deployed.
- [ ] No secrets, customer identifiers, or internal-only documents were added
      to the public mirror payload.
- [ ] Operator has the [post-deploy smoke check](post-deploy-smoke-check.md).
