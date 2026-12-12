# Unity Gateway Dependencies

The Unity Gateway product area has two data sources:

- AI/ML cost views from normal billing gold;
- optional request, token, latency, error, and service telemetry from a derived
  Unity Gateway usage table.

The first works with core cost deployment. The second requires account-admin
preparation.

## Derived usage table

`system.ai_gateway.usage` is account-admin restricted. cost-obs does not request
account-admin credentials and does not create a privileged source during
deployment.

An account admin must:

1. create a customer-governed derived table from `system.ai_gateway.usage`;
2. schedule its refresh;
3. grant the cost-obs app service principal `USE CATALOG`, `USE SCHEMA`, and
   `SELECT`;
4. provide the three-part FQN as `ai_gateway_usage_table` during bundle
   deployment.

The app supports current and legacy source column families and builds optional
`daily_ai_gateway` gold when the source is configured.

Project explicit usage columns instead of `SELECT *`. In particular, a view
that includes the nested `invocation_metadata` field can stop resolving when
Databricks adds fields to it, even if the app never reads that field. The
traffic reports use `workspace_id`, `event_time`, `service_name` (or
`endpoint_name`), `destination_model`, `requester`, `input_tokens`,
`output_tokens`, `total_tokens`, `latency_ms`, `status_code`, and
`service_type`. Apply your workspace and requester-data policies to this
projection before granting access.

## Catalog sub-tab

Model and MCP service inventory comes from Unity Gateway workspace APIs rather
than the derived usage table. Catalog and telemetry can therefore have
different availability and coverage.

## Failure behavior

- Missing derived table: billing-based AI/ML cost remains available; telemetry
  shows unavailable.
- Missing source grant: setup reports the exact FQN/principal that needs access.
- Missing optional gold: the rest of the gold build continues.
- Incompatible source schema: the dashboard distinguishes a broken source
  from zero traffic and recommends refreshing the table or recreating the view.

Do not grant the app service principal account-admin solely to enable this
feature.
