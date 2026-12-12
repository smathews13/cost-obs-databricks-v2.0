# Cost Observability v2.1 Deployment

This is the sole customer deployment guide for v2.1. Fresh installs and v1
upgrades use the Databricks Asset Bundle (DAB) in `bundle/`. Creating a
Databricks App from Git, manually syncing `app/`, or running a legacy deploy
script is not supported.

## Choose the motion

| Starting state | Target | Result |
|---|---|---|
| No prior cost-obs deployment | `fresh` | New app, Lakebase project, setup job, and warehouse gold |
| Existing v1 deployment | `upgrade` | Side-by-side v2 app and Lakebase; existing v1 catalog/schema/warehouse reused |

The target pins `deployment_mode`; do not use `auto` for a customer change.
Read [v1 to v2 migration](MIGRATION_V1_TO_V2.md) before an upgrade.

## Prerequisites

Complete the [pre-deployment checklist](PRE_DEPLOYMENT_CHECKLIST.md). At minimum
you need:

- a Databricks workspace with Apps and Unity Catalog enabled;
- Databricks CLI 0.240 or newer, authenticated to that workspace;
- a Serverless or Pro SQL warehouse (Serverless Medium is the starting
  recommendation);
- a dedicated target catalog/schema or the existing v1 catalog/schema;
- access to `system.billing.usage` and `system.billing.list_prices`;
- a workspace administrator and a metastore administrator for the grants
  described in [Permissions](PERMISSIONS.md).

Use a CLI profile or `DATABRICKS_HOST` to select the workspace. The workspace
host cannot be passed as a bundle variable.

```bash
databricks auth profiles
databricks current-user me --profile <customer-profile>
databricks --version
```

## Fresh install

From the repository root:

```bash
cd bundle
databricks bundle validate -t fresh --profile <customer-profile> \
  --var="catalog=<catalog>" \
  --var="schema=<schema>" \
  --var="warehouse_id=<warehouse-id>"

databricks bundle deploy -t fresh --profile <customer-profile> \
  --var="catalog=<catalog>" \
  --var="schema=<schema>" \
  --var="warehouse_id=<warehouse-id>"

databricks bundle run cost_obs_setup -t fresh --profile <customer-profile> \
  --var="catalog=<catalog>" \
  --var="schema=<schema>" \
  --var="warehouse_id=<warehouse-id>"

databricks bundle run cost_obs_app -t fresh --profile <customer-profile> \
  --var="catalog=<catalog>" \
  --var="schema=<schema>" \
  --var="warehouse_id=<warehouse-id>"
```

The setup job validates prerequisites, bootstraps Lakebase, builds warehouse
gold, copies serving aggregates into Lakebase, and verifies the result.
Genie and account usage-policy setup are skipped unless enabled. Tasks are
idempotent and can be rerun for repair. `bundle deploy` alone creates the App
resource; running `cost_obs_app` starts compute and deploys the application.
Use `bundle run cost_obs_app` for restarts after a code deployment too. Deploying
the synced folder directly with `databricks apps deploy <app-name>` does not
send the bundle's environment settings, including the target schema and
upgrade mode.

## Upgrade from v1

Keep v1 running while v2 is installed. Pass the live v1 catalog, schema, and
warehouse:

```bash
cd bundle
databricks bundle validate -t upgrade --profile <customer-profile> \
  --var="catalog=<v1-catalog>" \
  --var="schema=<v1-schema>" \
  --var="warehouse_id=<v1-warehouse-id>"

databricks bundle deploy -t upgrade --profile <customer-profile> \
  --var="catalog=<v1-catalog>" \
  --var="schema=<v1-schema>" \
  --var="warehouse_id=<v1-warehouse-id>"

databricks bundle run cost_obs_setup -t upgrade --profile <customer-profile> \
  --var="catalog=<v1-catalog>" \
  --var="schema=<v1-schema>" \
  --var="warehouse_id=<v1-warehouse-id>"

databricks bundle run cost_obs_app -t upgrade --profile <customer-profile> \
  --var="catalog=<v1-catalog>" \
  --var="schema=<v1-schema>" \
  --var="warehouse_id=<v1-warehouse-id>"
```

The `upgrade` target creates `cost-observability-v2` and a new Lakebase project,
preserves the existing warehouse gold, migrates supported app state, creates
new gold tables, and fills Lakebase before cutover. Do not remove v1 until the
v2 smoke check passes.

## Optional configuration

Pass optional variables consistently to `validate`, `deploy`, and `run`:

| Variable | Purpose |
|---|---|
| `enable_genie` | Set to `true` to configure and verify Ask Genie during setup (default: `false`) |
| `genie_space_id` | When Genie setup is enabled, reuse an existing space; empty lets setup create one |
| `ai_gateway_usage_table` | Omit for a core install (default: `disabled`). To enable the Unity Gateway usage rollup, set this to the administrator-managed table after it is created and access is granted. |
| `enable_usage_policy` | Set to `true` to configure and verify an account usage policy (default: `false`) |
| `databricks_account_id` | Account UUID required when enabling usage-policy setup |
| `lakebase_project_name` | Override the default Lakebase project name; pass the matching endpoint below |
| `lakebase_endpoint_name` | Full endpoint path, `projects/<project>/branches/production/endpoints/primary` |
| `lakebase_read_mode` | `on` for customer serving; `shadow`/`off` are diagnostic modes |

If you change the Lakebase project name, set `lakebase_endpoint_name` to match
it. Do not replace the full path with a short endpoint name. Manage dashboard
workspace scope in the app's Settings after setup.

See [Genie setup](GENIE_SETUP.md) and
[Unity Gateway setup](AI_GATEWAY_SETUP.md) for optional feature dependencies.

## What DAB owns

The bundle owns:

- the Databricks App and its committed frontend artifact;
- the SQL warehouse and Lakebase resource bindings;
- the Lakebase project and its production endpoint settings;
- the setup job and environment injection.

The setup job owns runtime work the infrastructure provider cannot safely do:
Unity Catalog grants, Lakebase role/default privileges, gold construction and
copy, Genie curation/grants, and verification.

## Validate the result

Check the setup run and app deployment:

```bash
databricks bundle summary -t <fresh-or-upgrade> --profile <customer-profile>
databricks jobs get-run <setup-run-id> --profile <customer-profile> -o json
databricks apps get <app-name> --profile <customer-profile> -o json
```

Then complete [Post-deploy smoke check](post-deploy-smoke-check.md). The minimum
pass is:

- the setup job succeeded;
- the app reports `RUNNING`;
- core readiness is `ready` or `core_ready`;
- DBU Spend shows data for a known active period;
- Lakebase gold has a current sync watermark;
- optional Genie or Unity Gateway features either work or show a clear
  unavailable state.

## Update or repair

For a normal v2 update, check out the desired release and rerun `bundle deploy`,
`bundle run cost_obs_setup`, and `bundle run cost_obs_app` with the same target
and variables. Do not destroy first.

If setup fails, fix the named prerequisite and rerun `cost_obs_setup`; do not
manually recreate individual resources. Use the
[Support runbook](support-runbook.md) for diagnosis and
[Rollback and uninstall](ROLLBACK_AND_UNINSTALL.md) for recovery or removal.
