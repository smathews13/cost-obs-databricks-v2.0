# cost-obs v2.1

[![Update from Git](https://img.shields.io/badge/Update%20from-Git-FF3621?style=for-the-badge&logo=databricks&logoColor=white)](#receiving-updates-from-git)

Cost observability for Databricks accounts, delivered as a Databricks App. The
React interface and FastAPI service provide spend, attribution, tagging,
warehouse-efficiency, Databricks Apps, Genie, and Unity Gateway views.

> **Support status:** v2.1 is a field-engineering beta for selected customer
> deployments. It is not an official Databricks product and is not covered by
> Databricks Support SLAs. Coordinate deployment and support with your
> Databricks account team.

## Current architecture

![v2 request and refresh paths: FastAPI reads Lakebase by default, a SQL warehouse builds gold tables and handles fallback, and Ask Genie uses the signed-in user](docs/images/architecture.svg)

- A SQL warehouse builds and refreshes 25+ governed gold tables from Unity
  Catalog system tables.
- Lakebase stores application state and serves copied gold aggregates by
  default.
- When Lakebase is unavailable, empty, or reloading, supported requests fall
  back to warehouse gold. Source-label filters use warehouse unified views.
- FastAPI runs with two workers. Dashboard SQL and Lakebase operations use the
  app service principal; Ask Genie and selected user/permission operations use
  the signed-in user.
- Genie and Unity Gateway are optional. Their tabs degrade explicitly when the
  required space, grants, or administrator-managed usage source is absent.

See [Architecture](docs/cost-obs-architecture-v2.md) for data flow, identity
boundaries, serving modes, and source behavior.

## Explore spend

These previews use the v2 React components with synthetic data, not a live workspace.
For installation instructions, skip to [Deployment](#deployment).

**Check the scope.** Compare total spend, DBUs and daily average across the
selected workspaces before drilling into a particular workload.

![Spend summary for six example workspaces over 45 days](docs/images/kpi.png)

**Find the spike.** The calendar highlights the largest day-over-day changes.
Switch to Table for the dollar amounts, then filter to the affected dates
and compare workspaces.

![Spend calendar showing a 31% increase on December 10 followed by a 19% decrease](docs/images/calendar.png)

**Separate charged and free-tier Genie usage.** In this example, $4,500 of
the $6,000 total was charged. Compare Genie Code, Genie One and Genie Agents,
then open Workspaces or Spaces to see where usage originated.

![Genie overview with charged and free-tier spend by product across three workspaces](docs/images/genie.png)

## Deployment

Customer fresh installs and v1 upgrades are supported **only through the
Databricks Asset Bundle in `bundle/`**. Do not create the app from Git or deploy
the `app/` directory manually for the first install.

Use the sole deployment guide:
[Cost Observability v2.1 Deployment](docs/DEPLOYMENT_V2.1.md).

### Access and recovery — updated 2026-12-16

Before upgrading, confirm an Admin can sign in and assign Consumer or Admin
to each approved viewer. App `CAN_USE` alone permits launch, not report access.
Consumers see the full configured reporting scope, potentially the whole account.
Dashboard filters do not restrict a viewer to their own workspaces.

- Consumer reports mask recognized identities and SQL text. The underlying
  gold tables retain sensitive data, so restrict direct Unity Catalog access.
- For missing permissions, use **Settings → Identity & Permissions**. The
  generated SQL now includes warehouse events, jobs, job run timelines and
  audit. An authorized operator applies the grants and assigns warehouse
  `CAN USE` separately. Restarting the app does not grant access.
- Review `cost_obs.access_change` in application logs for role and workspace
  scope changes and denied writes. For the initial owner, check the setup
  job output. A committed owner assignment produces one masked event.
  Rerunning setup with an existing administrator does not create another.
- An empty workspace list explicitly selects **all workspaces**. Invalid
  lists are rejected. If the app cannot verify the saved scope, reports
  stop rather than showing the whole account. If a save fails, retry and
  confirm the selected workspaces in Settings. Deployments configured with
  `COST_OBS_WORKSPACES` must change the list in deployment configuration.
- Reports are hidden during a transient access-check failure. A successful
  retry keeps the active tab and drafts; denial clears the session. Report
  errors preserve known status codes so unsupported shared data is not
  mistaken for a query failure.

### Receiving updates from Git

**December 15 update:** The initial-owner audit change is in the setup job.
To update that job, redeploy the bundle and run `cost_obs_setup` using your
existing target and configuration. This does not backfill historical events.
The report, workspace and branding changes are in the app.

After the bundle install, you can pull new releases from this repository with Deploy from Git instead of rerunning the bundle. Updates from Git replace the app code only; when release notes say the bundle or the setup job changed, rerun `databricks bundle deploy` and `databricks bundle run cost_obs_setup` with the same target instead.

One-time setup, on the app the bundle created (`cost-observability` for `-t fresh`):

```bash
databricks apps update cost-observability \
  --git-url https://github.com/smathews13/cost-obs-databricks-v2.0 \
  --git-provider gitHub
```

Or, in the UI, edit the app and enter the repository URL in **Configure Git repository**. The repository is public, so no Git credential is needed.

To update, click the arrow next to **Deploy**, choose **Deploy using a different source**, select **From Git**, enter branch `main`, set **Source code path** to `app`, and click **Deploy**.

What carries over to a Git update: the warehouse and Lakebase bindings belong to the app, so they stay. The catalog and schema the bundle set are saved to Lakebase when the app starts, and the app reads them from there when the repository's `app/app.yaml` does not set them. The Lakebase endpoint is looked up from the binding, and the setup job is found by name. Start the bundle-installed app at least once on this release before the first Git update.

## Your organization's name and logo

Nothing customer-specific ships in this repository. Databricks is the only
built-in organization; people from any other email domain show with an
initials badge until an admin sets their organization up, once:

- **Settings > Branding**: add your email domain with your organization's name
  and an optional short mark (1 to 4 characters), and save. Then choose
  **Upload logo** on that row.
- Logos are PNG, JPEG or WebP up to 256 KB. SVG is not accepted, because an SVG
  can carry script and these images are shown to everyone who opens the app.

Organizations are stored in the `app_branding_organizations` table in the app's
catalog and schema, so every update from Git keeps them. Branding is display
only: it never grants access or changes report scope.

## Product coverage

- Databricks spend by product, SKU, workspace, user, job, pipeline, and app
- DBSQL attribution, query-cost detail, warehouse health, and idle-cost signals
- Tag coverage and untagged-resource analysis
- AI/ML cost inside Unity Gateway, plus optional token/service telemetry
- Static Genie cost reporting and an optional Ask Genie experience
- Cloud infrastructure estimates, with optional connected invoice actuals
- Shared warehouse-gold sources with source capability and provenance labels
- Alerts, settings, app roles, response caching, and scheduled gold refresh

## Operator and developer documentation

- [Pre-deployment checklist](docs/PRE_DEPLOYMENT_CHECKLIST.md)
- [Permissions and identities](docs/PERMISSIONS.md)
- [Access controls and audit events](docs/ACCESS_HARDENING.md)
- [Post-deploy smoke check](docs/post-deploy-smoke-check.md)
- [Support runbook](docs/support-runbook.md)
- [v1 to v2 migration](docs/MIGRATION_V1_TO_V2.md)
- [Rollback and uninstall](docs/ROLLBACK_AND_UNINSTALL.md)
- [Data retention](docs/DATA_RETENTION.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [Genie setup](docs/GENIE_SETUP.md)
- [Unity Gateway setup](docs/AI_GATEWAY_SETUP.md)
- [Local development](docs/LOCAL_DEVELOPMENT.md)

Historical design decisions are records, not operating instructions:
[v2.1 design record](docs/V2.1_SPEC.md).

## Data collection

Every HTTP request reaching the application produces a `cost_obs.api_access`
completion event in the application logs, including undocumented routes,
health checks, preflight, denials and failures. Match `X-Request-ID` to the
event's `request_id` and any related `cost_obs.access_change` events. The
events contain route templates and masked actors, not raw URLs, headers,
request bodies or SQL.

For optional OTLP/HTTP export of access logs, metrics and traces, set
`OTEL_EXPORTER_OTLP_ENDPOINT` to an approved HTTPS collector base URL and
redeploy. Keep `OTEL_EXPORTER_OTLP_HEADERS` in secret management. The export
speaks OTLP/HTTP only: with Databricks Apps telemetry turned on, the platform
points the endpoint at its gRPC sidecar (`OTEL_EXPORTER_OTLP_PROTOCOL=grpc`), so
the app skips external export and logs why; Apps telemetry still collects the
audit events from the app's logs. See
[audit coverage and verification](docs/ACCESS_HARDENING.md#http-access-and-opentelemetry).
Local audit logging is independent of trace sampling and product analytics.

Optional usage telemetry is off by default. A Databricks employee can enable it
in **Settings → Experimental**. Set `DBDEMOS_TRACKER_DISABLED=1` to force it off.
User email values are hashed before an event is sent.

## License and customization

cost-obs is released under the Databricks License; see [LICENSE](LICENSE).
Third-party notices for its dependencies are in [NOTICE](NOTICE).

Customers may customize their copy. Keep local changes in a fork and review
upstream diffs before upgrading; customized deployments are supported by their
owners, not by this repository's release process.
