# Cost Observability v2: access and privacy mitigations

**Decision, 14 December 2026:** The automated checks passed. Keep the release
in draft until a second user verifies the deployed app and a data owner checks
effective storage permissions. The controls support a shared reporting audience.
They do not isolate different audiences within one deployment.

**Scope:** v2 changes `d9f22822`, `0cb9d697`, and `859d66f8`, including bundle setup and
the shipped UI. This is not a verification of v1, a running customer
deployment, or previously granted access.

## 1. Forwarded identity and the Apps proxy

Databricks documents that the [Apps reverse proxy supplies identity headers](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/http-headers).
The app accepts one valid forwarded email only in the Apps runtime. It rejects
missing, duplicate, or ambiguous identities on protected routes. The former
local trust override no longer enables access. Delegated actions require a
single forwarded token paired with that identity. Genie and setup grants check
the caller's identity before using delegated credentials.

**Boundary:** The runtime marker identifies the intended environment; it does
not authenticate a network connection. Keep the container reachable only
through Databricks Apps. Do not reuse this trust model for a direct endpoint
or another hosting platform.

**Evidence:** [Route tests](../app/backend/tests/test_route_policy.py) cover
untrusted and ambiguous identities, unclassified routes, and the published
[route matrix](ROUTE_POLICY.md). These tests simulate the proxy.

## 2. Who can see spend

`CAN_USE` and a scope notice alone are insufficient. Opening the app and
reading reports are now separate permissions.

- A signed-in user without an app role can check their own access. The UI
  shows an access notice instead of requesting dashboards. The API separately
  denies report requests with HTTP 403.
- Only explicit Consumers and Administrators can read reports. Settings
  changes, privileged setup, diagnostics, and individual user drill-downs
  require an Administrator. The installer becomes the initial owner; setup
  preserves an existing owner rather than assigning the first visitor.
- Lakebase is authoritative when configured; legacy installations otherwise
  use their Unity Catalog permissions table. Missing or unreadable permissions
  do not restore access from a local file or stale replica.
- The server checks roles on protected requests and marks responses private
  and non-cacheable. The UI rechecks access every 15 seconds while active
  and separates report caches by identity and role. This does not recall
  information already displayed or downloaded.

**Boundary:** Static reports use the app service principal, so an approved
Consumer sees the deployment's configured workspace scope, potentially the
whole account. A dashboard filter is not an authorization rule. Ask Genie
uses the caller's own permissions without falling back to the app identity.
See [Databricks app and user authorization](https://docs.databricks.com/aws/en/dev-tools/databricks-apps/auth).

**Before upgrading:** Confirm an active owner and explicitly enroll intended
viewers in Settings → User permissions. If teams are entitled to different
workspaces, use separately scoped deployments or implement server-enforced
per-user scope before admitting them to a shared instance.

**Evidence:** [Role outage and revocation tests](../app/backend/tests/test_permissions_unavailable.py),
[owner initialization](../app/backend/tests/test_initial_admin.py), and
[restricted UI behavior](../app/frontend/src/components/__tests__/AppReportAccess.test.tsx).

## 3. Gold data, identities, SQL previews, and exports

The server masks recognized identities and SQL fields in Consumer report
responses even when admin masking is off. It also removes email-bearing keys,
scrubs embedded emails and selected error details, and preserves aggregate
counts and spend. Keyed aliases keep users distinct when a masking key or
app credential is available; otherwise identities receive a generic label.
Masking happens on the response, not on the shared cached result. The UI
builds exports from those report responses. Genie answers are governed by
the caller's data permissions, not the report mask.

Bundle setup now grants data access to named Unity Catalog tables and views,
not every object in the schema. Lakebase grants target managed tables and
their owned sequences, not all future objects or the `PUBLIC` role. The app
still needs namespace and creation rights in its dedicated schemas. Repair
runs refresh named grants even when a healthy build can be reused.

**Boundary:** Masking is not anonymization. Warehouse Gold retains per-query
text, and Lakebase receives top-query previews of up to 200 characters, not
the full per-query table. Direct database access, shares, and saved exports
are outside the API controls. Setup deliberately does not revoke historical
customer grants.

**Before release:** Follow the [Gold access audit](GOLD_DATA_ACCESS.md).
Check ownership, inherited and default privileges, group memberships, shares,
and direct access as the test viewer. Have the owner remove unneeded grants
after confirming refresh and fallback still work. For a no-retained-SQL
policy, disable collection across producers and copies and address historical
data before onboarding. Report masking alone cannot meet that policy.

**Evidence:** [Masking tests](../app/backend/tests/test_privacy_masking.py),
the admin → Consumer → admin cached-response test in the route suite, and
[Gold installation, upgrade, and repair tests](../app/backend/tests/test_setup_build_gold.py).

## 4. Setup authority and startup behavior

The app administrator role does not confer Unity Catalog authority. The
wizard verifies the delegated identity and checks the relevant grant
authority before applying changes. Catalog and schema checks are separate;
the system-table action requires verified metastore administration. Workspace
admin status alone is insufficient. See [Unity Catalog grant authority](https://docs.databricks.com/aws/en/data-governance/unity-catalog/manage-privileges/).

If authority or delegated scope cannot be confirmed, the wizard returns
manual SQL or warehouse instructions instead of retrying as the app. Partial
operations report outstanding SQL. The default bundle requests Genie user
authorization, so manual grants are expected. Storage repair asks for catalog
use and dedicated schema use/table creation, not catalog-wide schema creation
or schema-wide data access. Source-read repairs request named table reads.

Startup checks readiness without attempting self-grants, warehouse permission
changes, or system-schema enablement. The app can still use existing rights
to prepare storage. Bundle jobs run with their configured operator identity;
the app does not need to become a metastore or account administrator.

**Evidence:** [Setup grant tests](../app/backend/tests/test_setup_user_grants.py)
cover mismatched identities, unavailable scopes, partial results, and startup
both before and after initial setup. See the [operator guide](PERMISSIONS.md).

## HTTP access and OpenTelemetry

The application logs `cost_obs.api_access` once at HTTP request completion,
outside authorization, CORS and error handling. It does not rely on the
OpenAPI list. This covers public and protected routes, hidden routes, static
requests, health checks, malformed requests that reach the app, and unknown
paths. It cannot observe traffic rejected upstream or guarantee a final event
if the process is killed. Configure protected retention and monitor ingestion
at your log destination; these events are not a tamper-proof ledger.

Search by the response `X-Request-ID` to find the UTC timestamp, service,
method, route template, HTTP status, outcome, duration, completion flag,
actor alias, and role when evaluated. Unknown paths are `unmatched`. A
cancelled stream can have a 200 status and `response_complete=false`.
HTTP outcomes describe transport results, not business-level success.
Use the separate access-change events for the result of a role or scope write.

To enable export, configure `OTEL_EXPORTER_OTLP_ENDPOINT` with an approved
HTTPS base URL, plus secret-backed `OTEL_EXPORTER_OTLP_HEADERS` if required.
Redeploy the app. The SDK appends `/v1/logs`, `/v1/traces`, and `/v1/metrics`
and exports in batches. No collector is contacted by default. Trace sampling
does not sample access logs. `OTEL_SDK_DISABLED=true` disables external
export without affecting local events.

The exporters speak OTLP/HTTP (`http/protobuf`). Any other
`OTEL_EXPORTER_OTLP_PROTOCOL` skips external export with a warning in the app
logs. Databricks Apps telemetry sets `grpc` and points the endpoint at its
sidecar, so with app telemetry on the app does not export itself; the audit
events reach the telemetry tables through the app's logs.

Verify with `GET /api/health`. Match the request ID in the local event and
collector log, then check the trace ID if sampled. Check `cost_obs.http.requests`
and `http.server.request.duration` by method, route, status and outcome.
The metrics do not use actor or request IDs as dimensions. Export failures
do not block requests; a collector outage can cause dropped batches.

## Audit trail for access changes

Search the application logs for `cost_obs.access_change` (logger
`cost_obs.access_audit`, INFO). Each JSON event includes a unique ID, UTC
timestamp, format version, actor alias, action, and outcome. No new database
grant or dashboard permission is needed to emit events.

- `roles` and `bootstrap_admin`: successful writes record only changed
  subjects and their previous and new roles. A null role means no assignment.
  A save with no role differences is `unchanged`. Lakebase reads the prior
  roles under the write lock and logs success after commit. Legacy Delta
  uses the pre-save snapshot. A bootstrap check that finds an existing
  administrator without writing is not a change. For the initial Lakebase
  owner, search the **setup job output** for `cost_obs.access_change`.
  The job records `bootstrap_admin` only after commit, with generic masked
  identities because it runs separately from the app.
- `workspace_scope`: compare `before` and `after`. `selected` lists workspace
  aliases, `all` means the saved restriction was cleared, and `unknown`
  indicates an unavailable prior snapshot. `deployment_override` flags when
  deployment settings take precedence over the saved policy. Check `storage`:
  `lakebase` or `file_and_delta` means the save succeeded. If the Delta
  write fails, the running app keeps the previous policy and returns 503.
  Retry the save and verify the selected workspaces before restarting.
- The same write routes record `denied` for HTTP 401/403, `rejected` for
  other 4xx responses, and `failed` for 5xx responses. Bootstrap errors
  returned as application-level failures are also recorded. An unverified
  caller is labeled `unverified`. Review repeated denials, new admins, and
  changes from selected workspaces to all workspaces.

Audit events use keyed aliases for people and workspaces, distinct from
report aliases. They omit raw emails, workspace IDs, request bodies, SQL,
tokens, exception text, and report contents. Set a stable `COST_OBS_MASKING_KEY`
through the deployment's secret management for consistent aliases across
restarts. Otherwise the app credential is used; rotating the effective key
changes aliases. With neither key available, identifiers become `masked`.

**Retention boundary:** These are application logs, not an immutable database
ledger. Logging is separate from the write transaction. Restrict log access,
forward events to a retained operator-controlled sink, and verify delivery.
Use deployment and platform audit records for bundle installation, environment
changes, and direct database edits outside these app routes.

**Evidence:** [Audit event tests](../app/backend/tests/test_access_audit.py)
cover role changes, failed commits, denied writes, scope changes and repair,
partial persistence, and masking with and without a key.

## 5. Live multi-user validation and release criteria

**Pending, not passed.** Use an isolated deployment, synthetic data, and two
distinct signed-in people. Follow the [live acceptance procedure](LIVE_ACCESS_VERIFICATION.md).
Record the tested commit, deployment link, date, and result for each item
without retaining real identifiers, SQL, credentials, or customer spend.

- [ ] Administrator sees the expected test totals and warms the report cache.
- [ ] Second user with `CAN_USE` only sees the notice and cannot read reports.
- [ ] After Consumer assignment, included totals match, excluded workspaces
  stay excluded, and reports, CSV, and PDF contain no raw test identities or SQL.
- [ ] Admin-only actions remain unavailable. A grant attempt without sufficient
  Unity Catalog authority leaves permissions unchanged.
- [ ] Removing the role blocks subsequent reads and clears the active dashboard
  on its next access check. Direct Gold access is independently verified.
- [ ] The data owner confirms the effective grants and retention policy, and
  the operator verifies a normal refresh and warehouse fallback.
- [ ] Confirm the retained log destination receives the test role assignment,
  revocation, scope change, and denied write, with matching aliases and no
  raw test identifiers or report contents.

## Automated evidence and next safeguards

On `859d66f8`, 645 Python tests passed across the backend, unit, and release
script suites, including 11 new audit cases (three deprecation warnings).
All 150 frontend tests passed across 30 files on `0cb9d697`; the audit
change was backend-only. These are whole-suite counts, not distinct security
checks. The derived public tree passed publication policy and secret scanning.
Fresh and upgrade bundle configurations were validated before the startup
follow-up. Configuration validation is not a deployment or live access test.

**Recommended next safeguards, not implemented here:** Require review of
new report fields for masking whenever the report schema changes. Schedule
periodic reviews of Consumer membership and direct grants.
Re-run the live checks after changes to identity, storage, or export behavior.
