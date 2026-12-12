# Rollback and Uninstall

Rollback preserves customer data whenever possible. Uninstall is destructive
and requires explicit confirmation from the customer owner.

## Roll back an application update

1. Check out the previously accepted release commit.
2. Run `databricks bundle validate`, then `databricks bundle deploy` with the
   same target/profile/variables.
3. Run `cost_obs_setup` only if that release's guide requires it or resources
   need repair.
4. Repeat the smoke check.

Do not run `bundle destroy` for an application rollback.

## Roll back a v1 to v2 cutover

1. Route users back to the still-running v1 app. The migration only reads v1
   tables, so v1 is exactly as it was.
2. Record the rollback and clear the v2 migration checkpoints:

   ```bash
   cd bundle
   databricks bundle run cost_obs_rollback_to_v1 -t upgrade \
     --params ROLLBACK_REASON="<why>"
   ```

   This writes `rollback_to_v1` to Lakebase `setup_state`. The next
   `cost_obs_setup -t upgrade` run then re-reads v1's current state,
   including any edits made in v1 after the rollback.
3. Stop v2 scheduled refreshes if they interfere with shared v1 gold.
4. Preserve v2 logs, setup state, and Lakebase for diagnosis.
5. Correct v2 and rerun setup, or proceed to uninstall after customer approval.

The upgrade target is intentionally side-by-side so v1 remains the safe
rollback surface.

## Retire v1 after cutover

v2 never copies credentials from v1, but v1's own Delta tables keep any
plaintext Slack webhook or cloud credential so v1 stays a working rollback
target. When v2 is accepted and you will not roll back, run:

```bash
cd bundle
databricks bundle run cost_obs_retire_v1 -t upgrade
```

The job rewrites the v1 rows in `app_settings`, `app_cloud_connections` and
`app_webhook_settings` without credentials, verifies that none remain (it
fails otherwise), vacuums those tables, and records a report in Lakebase
`setup_state` under `retire_v1_secrets`. Delta keeps earlier file versions
until the table's retention window passes; the report's
`delta_history_clear_after` says when to run the job again so a second VACUUM
deletes them. After that, v1 can no longer be used for rollback with its
original alert and cloud credentials.

## Uninstall v2

Before removal:

- export any customer-owned configuration or alert history they want to keep;
- identify whether the target catalog/schema is shared with v1 or another app;
- identify customer-managed Genie, Unity Gateway, sharing, and cloud-export
  resources that are outside bundle ownership;
- record the app, job, Lakebase project, and bundle root path.

Then:

```bash
cd bundle
databricks bundle destroy -t <target> --profile <customer-profile> \
  --var="catalog=<catalog>" \
  --var="schema=<schema>" \
  --var="warehouse_id=<warehouse-id>"
```

Review the destroy plan before confirmation. Do not drop a reused v1
catalog/schema or customer-owned source tables.

## Lakebase soft deletion

Bundle destroy soft-deletes the Lakebase project. Its name can remain reserved
for approximately seven days. Only purge when the customer has approved
permanent removal and no recovery is needed:

```bash
databricks postgres delete-project projects/<project-name> --purge \
  --profile <customer-profile>
```

Purge is irreversible.

## Data left outside bundle ownership

Depending on deployment and integrations, uninstall may leave:

- warehouse gold in the configured Unity Catalog schema;
- a reused or customer-owned Genie space;
- an administrator-managed Unity Gateway derived table and refresh job;
- Delta shares/recipients and receiving catalogs;
- connected cloud billing exports.

These are not removed automatically because they may be shared or retained for
audit/recovery. The customer data owner must approve each deletion separately.
