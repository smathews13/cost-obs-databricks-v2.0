# Known Limitations

- v2.1 is a field-engineering beta, not an official Databricks product or
  Databricks Support SLA offering.
- Billing system tables can lag by minutes to hours; dashboards are not
  real-time.
- Dollar values are list price unless the specific account-pricing feature and
  source are available. Cloud credits, commitments, and invoice adjustments
  may not be represented.
- Lakebase-first serving can fall back to warehouse gold. First response
  latency and cost can change when a warehouse must start.
- Source-label filters use warehouse unified views because the current
  Lakebase serving shape does not retain provenance labels.
- Per-query detail is warehouse-backed and not copied into Lakebase.
- Shared sources are capability-based; a source can support some tabs and not
  others.
- Unity Gateway request/token analytics require an account-admin-managed
  derived table. The app does not create it.
- Ask Genie uses the signed-in user and can be unavailable even when static
  cost reporting works.
- Genie answers are limited to the curated space and should reject unsupported
  cloud-invoice or query-detail questions.
- Connected cloud invoice actuals depend on customer-managed exports and are
  not published through the gold-sharing runbook.
- Workspace, warehouse, compute, and identity metadata can have different
  regional or permission coverage. The app labels degraded scope where known.
- Lakebase project deletion is soft by default, so a deleted project name can
  block immediate redeployment until it is restored, renamed, or explicitly
  purged.
- Local customizations can conflict with upstream updates and are supported by
  their owners.

Report a limitation as a bug only when the app hides the constraint, returns a
misleading zero, crosses an identity boundary, or contradicts the documented
fallback/source behavior.
