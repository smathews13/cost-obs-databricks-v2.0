# Data Retention

cost-obs does not replace the customer's system-table retention policy. It
creates customer-owned analytical and application data with separate
lifecycles.

## Warehouse gold

- Initial customer setup builds a 180-day lookback.
- Setup clamps supported lookback values to 30–730 days.
- Incremental refreshes reprocess recent windows; they do not extend source
  system-table retention.
- Gold tables remain in the configured Unity Catalog schema until the customer
  drops them.
- Per-query detail can be larger than daily aggregates and is not copied into
  Lakebase.

Changing the configured history window requires a full rebuild and should be
treated as a data/compute cost decision.

## Lakebase

- Serving gold is a replaceable copy of warehouse gold.
- Application settings, roles, alerts, tagging rules, connection metadata,
  cache entries, and refresh/sync history persist until changed or the project
  is deleted.
- Response-cache rows expire by application TTL; expiry is not a substitute
  for project deletion.
- Bundle destroy soft-deletes the project. Purge is permanent and separately
  confirmed.

## Shared and optional data

- Shared-source gold follows the provider's source retention and the receiving
  app's refresh window.
- Cloud invoice exports, Unity Gateway derived usage, Genie spaces, and Delta
  shares are customer/admin-owned and keep their own retention policies.
- Uninstall does not automatically delete those external resources.

## Personal and sensitive data

Gold can contain workspace IDs, user identifiers, object names, query
previews, ownership metadata, and customer tags. Access is governed by the
customer's Unity Catalog, Lakebase, warehouse, and app-role policies.

Optional product-usage telemetry is off by default and hashes user email
values. It does not change customer data retention.

## Removal

Follow [Rollback and uninstall](ROLLBACK_AND_UNINSTALL.md). Decide separately
whether to retain warehouse gold for audit/recovery, delete the Lakebase
project, and remove customer-managed integrations.
