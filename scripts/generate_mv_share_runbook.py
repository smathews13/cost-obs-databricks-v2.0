#!/usr/bin/env python3
"""Generate the standalone Databricks gold publisher/share Run All notebook.

The warehouse builds gold from system.* and publishes those Unity Catalog
tables through a Delta Share. Receiving apps import compatible shared gold
into Lakebase during refresh. Lakebase itself is not shared.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

OUTPUTS = (
    ROOT / "notebooks" / "cost_obs_mv_share_publisher.py",
    ROOT / "app" / "backend" / "assets" / "cost_obs_mv_share_publisher.py",
)


def _table_sql() -> dict[str, str]:
    from backend.materialized_views import CORE_GOLD_CREATE, gold_share_create_sql

    table_sql = gold_share_create_sql()
    missing_core = [name for name in CORE_GOLD_CREATE if name not in table_sql]
    if missing_core:
        raise RuntimeError(
            "Share-publisher gold SQL is missing core tables: " + ", ".join(missing_core)
        )
    return table_sql


def render() -> str:
    table_sql = _table_sql()
    from backend.materialized_views import CORE_GOLD_CREATE, OPTIONAL_SHARE_TABLES

    table_dependencies = {
        name: sorted(
            set(
                re.findall(
                    r"system\.[a-z_]+\.[a-z_]+",
                    sql,
                    flags=re.IGNORECASE,
                )
            )
        )
        for name, sql in table_sql.items()
    }
    source_tables = sorted(
        {table for dependencies in table_dependencies.values() for table in dependencies}
    )
    payload = json.dumps(table_sql, sort_keys=False, separators=(",", ":"))
    dependency_payload = json.dumps(
        table_dependencies,
        sort_keys=False,
        separators=(",", ":"),
    )
    source_payload = json.dumps(source_tables, separators=(",", ":"))
    optional_payload = json.dumps(sorted(OPTIONAL_SHARE_TABLES), separators=(",", ":"))
    core_payload = json.dumps(list(CORE_GOLD_CREATE), separators=(",", ":"))
    invoice_payload = json.dumps(
        ["daily_cloud_actuals", "daily_azure_actuals", "daily_gcp_actuals"],
        separators=(",", ":"),
    )
    contract_hash = hashlib.sha256(payload.encode()).hexdigest()
    return f"""# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "5"
# ///
# MAGIC %md
# MAGIC # Cost Observability — Gold Table Share Publisher
# MAGIC
# MAGIC Run this notebook with **Run All** in a workspace that can read `system.*`
# MAGIC through a SQL warehouse. It builds v2 gold tables in Unity Catalog from those
# MAGIC system tables, publishes the warehouse gold through a Delta Share, and
# MAGIC optionally grants an existing recipient access to that share.
# MAGIC
# MAGIC **What this publishes**
# MAGIC - Warehouse gold (`daily_*` and related aggregates) built from `system.*`
# MAGIC - Optional Unity Gateway gold when its administrator-managed source is configured
# MAGIC - Connected cloud invoice actuals are intentionally out of scope
# MAGIC
# MAGIC **What this does not publish**
# MAGIC - Lakebase / Postgres copies. Those are the local app serving path in the
# MAGIC   app workspace. Recipients do **not** receive Lakebase over Delta Sharing.
# MAGIC
# MAGIC **Sharing mode** (`share_mode` widget)
# MAGIC - `table` (default, upgrade-safe): shares the individual gold tables built in
# MAGIC   this run without replacing an existing table-level share.
# MAGIC - `schema` (recommended for new shares): shares the whole target schema, so every
# MAGIC   current **and future** gold table flows to recipients without re-running the
# MAGIC   share step. Converting an existing table-level share requires an explicit
# MAGIC   `allow_schema_migration=yes` confirmation because recipient access must be
# MAGIC   checked first.
# MAGIC
# MAGIC **Required privileges**
# MAGIC - Read the referenced `system.*` tables
# MAGIC - `USE CATALOG` and `CREATE SCHEMA` on the target catalog
# MAGIC - `CREATE SHARE` on the metastore and ownership of the resulting share
# MAGIC - `SELECT` on every generated gold table
# MAGIC
# MAGIC The notebook is idempotent. Re-running replaces available gold data,
# MAGIC converges the share to the requested mode without duplicate-object errors,
# MAGIC skips permission-dependent or unconfigured optional tables, and fails loudly
# MAGIC on required-table errors.
# MAGIC
# MAGIC Contract: `{contract_hash}`

# COMMAND ----------

import json
import re
from typing import Any

spark: Any = globals().get("spark")
display: Any = globals().get("display")


def _widget(name: str, default: str, label: str) -> None:
    try:
        dbutils.widgets.get(name)  # noqa: F821
    except Exception:
        dbutils.widgets.text(name, default, label)  # noqa: F821


def _dropdown(name: str, default: str, choices: list, label: str) -> None:
    try:
        dbutils.widgets.get(name)  # noqa: F821
    except Exception:
        dbutils.widgets.dropdown(name, default, choices, label)  # noqa: F821


_widget("target_catalog", "main", "Target catalog")
_widget("target_schema", "cost_obs_shared", "Target schema")
_widget("share_name", "cost_obs_share", "Delta Share name")
_dropdown("share_mode", "table", ["table", "schema"], "Share mode")
_dropdown("allow_schema_migration", "no", ["no", "yes"], "Replace existing table share")
_widget("recipient_name", "", "Existing recipient name (optional)")
_widget("lookback_days", "180", "Billing/query lookback days")
_widget("ai_gateway_table", "", "Unity Gateway usage table FQN (optional)")

CATALOG = dbutils.widgets.get("target_catalog").strip()  # noqa: F821
SCHEMA = dbutils.widgets.get("target_schema").strip()  # noqa: F821
SHARE = dbutils.widgets.get("share_name").strip()  # noqa: F821
SHARE_MODE = dbutils.widgets.get("share_mode").strip().lower()  # noqa: F821
ALLOW_SCHEMA_MIGRATION = dbutils.widgets.get("allow_schema_migration").strip().lower()  # noqa: F821
RECIPIENT = dbutils.widgets.get("recipient_name").strip()  # noqa: F821
LOOKBACK_DAYS = int(dbutils.widgets.get("lookback_days"))  # noqa: F821
AI_GATEWAY_TABLE = dbutils.widgets.get("ai_gateway_table").strip()  # noqa: F821

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
_FQN = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*(\\.[A-Za-z_][A-Za-z0-9_-]*){{0,2}}$")
for field, value in {{
    "target_catalog": CATALOG,
    "target_schema": SCHEMA,
    "share_name": SHARE,
}}.items():
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"{{field}} must be a single catalog identifier: {{value!r}}")
if RECIPIENT and not _IDENTIFIER.fullmatch(RECIPIENT):
    raise ValueError("recipient_name must be a single recipient identifier")
if AI_GATEWAY_TABLE and not _FQN.fullmatch(AI_GATEWAY_TABLE.replace("`", "")):
    raise ValueError("ai_gateway_table must be a table name or catalog.schema.table")
if SHARE_MODE not in ("schema", "table"):
    raise ValueError("share_mode must be 'schema' or 'table'")
if ALLOW_SCHEMA_MIGRATION not in ("yes", "no"):
    raise ValueError("allow_schema_migration must be 'yes' or 'no'")
if not 30 <= LOOKBACK_DAYS <= 730:
    raise ValueError("lookback_days must be between 30 and 730")

print(f"Publishing warehouse gold to {{CATALOG}}.{{SCHEMA}}")
print(f"Delta Share: {{SHARE}}  (mode: {{SHARE_MODE}})")
print(f"Recipient: {{RECIPIENT or 'not granted by this run'}}")
print("Lakebase is not part of this share. Receiving apps import shared gold into Lakebase.")

# COMMAND ----------

SOURCE_TABLES = json.loads({source_payload!r})
TABLE_DEPENDENCIES = json.loads({dependency_payload!r})
OPTIONAL_TABLES = set(json.loads({optional_payload!r}))
CORE_TABLES = json.loads({core_payload!r})
INVOICE_GOLD = json.loads({invoice_payload!r})
OPTIONAL_WIDGETS = {{
    "daily_ai_gateway": ("ai_gateway_table", AI_GATEWAY_TABLE),  # Unity Gateway usage table FQN
}}
CURRENT_IDENTITY = spark.sql("SELECT current_user() AS principal").first()["principal"]
missing_access = []
for source_table in SOURCE_TABLES:
    try:
        spark.sql(f"SELECT * FROM {{source_table}} LIMIT 0").collect()
    except Exception as exc:
        missing_access.append((source_table, str(exc)))

if missing_access:
    display(
        spark.createDataFrame(
            missing_access,
            "source_table STRING, error STRING",
        )
    )
    principal = str(CURRENT_IDENTITY).replace("`", "``")
    schemas = sorted({{".".join(table.split(".")[:2]) for table, _ in missing_access}})
    grant_lines = ["-- Run as a metastore admin:"]
    grant_lines.append(f"GRANT USE CATALOG ON CATALOG system TO `{{principal}}`;")
    for schema_name in schemas:
        grant_lines.append(
            f"GRANT USE SCHEMA ON SCHEMA {{schema_name}} TO `{{principal}}`;"
        )
    for table_name, _ in missing_access:
        grant_lines.append(
            f"GRANT SELECT ON TABLE {{table_name}} TO `{{principal}}`;"
        )
    print("\\n".join(grant_lines))
    print(
        "Continuing with partial capability. Gold tables that depend on inaccessible "
        "system tables will be skipped."
    )
else:
    print(f"Permission preflight passed for {{len(SOURCE_TABLES)}} system tables.")

# COMMAND ----------

TABLE_SQL = json.loads({payload!r})
missing_source_tables = {{table for table, _ in missing_access}}


def _is_optional_miss(table_name: str, message: str) -> bool:
    if table_name not in OPTIONAL_TABLES:
        return False
    lowered = message.lower()
    return (
        "table_or_view_not_found" in lowered
        or "cannot be found" in lowered
        or "table or view" in lowered
        or "sqlstate: 42p01" in lowered
    )


spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{{CATALOG}}`.`{{SCHEMA}}`")

build_results = []
for table_name, template in TABLE_SQL.items():
    required_widget = OPTIONAL_WIDGETS.get(table_name)
    if required_widget and not required_widget[1]:
        build_results.append(
            (
                table_name,
                "SKIPPED_OPTIONAL",
                0,
                f"Widget {{required_widget[0]}} is empty; not building optional gold",
            )
        )
        continue
    blocked_by = sorted(
        missing_source_tables.intersection(TABLE_DEPENDENCIES[table_name])
    )
    if blocked_by:
        build_results.append(
            (
                table_name,
                "SKIPPED_PERMISSION",
                0,
                "Missing SELECT on " + ", ".join(blocked_by),
            )
        )
        continue
    print(f"Building {{table_name}} ...")
    try:
        spark.sql(
            template.format(
                catalog=CATALOG,
                schema=SCHEMA,
                billing_lookback_days=LOOKBACK_DAYS,
                ai_gateway_table=AI_GATEWAY_TABLE,
            )
        )
        row_count = spark.sql(
            f"SELECT COUNT(*) AS row_count FROM `{{CATALOG}}`.`{{SCHEMA}}`.`{{table_name}}`"
        ).first()["row_count"]
        build_results.append((table_name, "READY", int(row_count), None))
    except Exception as exc:
        if _is_optional_miss(table_name, str(exc)):
            build_results.append(
                (
                    table_name,
                    "SKIPPED_OPTIONAL",
                    0,
                    "Optional source is not connected",
                )
            )
        else:
            build_results.append((table_name, "FAILED", 0, str(exc)))

failed = [row for row in build_results if row[1] == "FAILED"]
skipped = [row for row in build_results if row[1] == "SKIPPED_PERMISSION"]
skipped_optional = [row for row in build_results if row[1] == "SKIPPED_OPTIONAL"]
display(
    spark.createDataFrame(
        build_results,
        "table_name STRING, status STRING, row_count LONG, error STRING",
    )
)
if failed:
    raise RuntimeError(
        "Gold table build failed: " + ", ".join(row[0] for row in failed)
    )
ready_names = set(row[0] for row in build_results if row[1] == "READY")
core_missing = [name for name in CORE_TABLES if name not in ready_names]
if core_missing:
    raise RuntimeError(
        "Required gold tables were not built: " + ", ".join(core_missing)
    )
if skipped:
    print(
        f"Skipped {{len(skipped)}} permission-dependent gold tables: "
        + ", ".join(row[0] for row in skipped)
    )
if skipped_optional:
    print(
        f"Skipped {{len(skipped_optional)}} optional gold tables: "
        + ", ".join(row[0] for row in skipped_optional)
    )

# COMMAND ----------

spark.sql(
    f"CREATE SHARE IF NOT EXISTS `{{SHARE}}` "
    "COMMENT 'Cost Observability warehouse gold tables'"
)

schema_fqn = f"{{CATALOG}}.{{SCHEMA}}"
ready_tables = [row[0] for row in build_results if row[1] == "READY"]

# Inventory the share so the run is idempotent and can reconcile an existing
# table-level share into a schema-level one (a schema object and a table object
# from the same schema cannot coexist).
current_objects = []
for row in spark.sql(f"SHOW ALL IN SHARE `{{SHARE}}`").collect():
    d = row.asDict()
    current_objects.append(
        (str(d.get("shared_object") or ""), str(d.get("type") or "").upper())
    )
schema_shared = any(
    obj.lower() == schema_fqn.lower() and typ == "SCHEMA"
    for obj, typ in current_objects
)

share_results = []

if SHARE_MODE == "schema":
    # A schema share covers every current AND future gold table in the schema, so
    # recipients keep working as new aggregates land without re-running share.
    # Never point this at a live app schema that also holds invoice actuals.
    existing_tables = [
        str(row["tableName"])
        for row in spark.sql(f"SHOW TABLES IN `{{CATALOG}}`.`{{SCHEMA}}`").collect()
    ]
    leaked_invoices = [name for name in INVOICE_GOLD if name in existing_tables]
    if leaked_invoices:
        raise RuntimeError(
            "Schema share would publish invoice gold tables: "
            + ", ".join(leaked_invoices)
            + ". Use share_mode=table, or choose a gold-only schema."
        )
    stale_tables = [
        obj for obj, typ in current_objects
        if typ == "TABLE" and obj.lower().startswith(schema_fqn.lower() + ".")
    ]
    if stale_tables and not schema_shared and ALLOW_SCHEMA_MIGRATION != "yes":
        raise RuntimeError(
            "This share already contains table-level objects. To avoid disrupting "
            "recipient access, the runbook will not replace them automatically. "
            "Keep share_mode=table, or first grant the recipient app service principal "
            "USE CATALOG, USE SCHEMA, and SELECT ON SCHEMA; then rerun with "
            "allow_schema_migration=yes."
        )
    for obj in stale_tables:
        cat, sch, tbl = obj.split(".", 2)
        spark.sql(f"ALTER SHARE `{{SHARE}}` REMOVE TABLE `{{cat}}`.`{{sch}}`.`{{tbl}}`")
        share_results.append((obj, "REMOVED (replaced by schema share)"))
    if schema_shared:
        share_results.append((schema_fqn, "SCHEMA ALREADY SHARED"))
    else:
        spark.sql(f"ALTER SHARE `{{SHARE}}` ADD SCHEMA `{{CATALOG}}`.`{{SCHEMA}}`")
        share_results.append((schema_fqn, "SCHEMA ADDED"))
else:
    if schema_shared:
        raise RuntimeError(
            f"Share `{{SHARE}}` already shares the whole schema {{schema_fqn}}. "
            "Use share_mode=schema, or manually REMOVE SCHEMA before using table mode."
        )
    existing = {{obj.lower() for obj, _ in current_objects}}
    for table_name in ready_tables:
        full_name = f"{{CATALOG}}.{{SCHEMA}}.{{table_name}}"
        if full_name.lower() not in existing:
            spark.sql(
                f"ALTER SHARE `{{SHARE}}` "
                f"ADD TABLE `{{CATALOG}}`.`{{SCHEMA}}`.`{{table_name}}`"
            )
            share_results.append((table_name, "ADDED"))
        else:
            share_results.append((table_name, "ALREADY SHARED"))

if RECIPIENT:
    spark.sql(f"GRANT SELECT ON SHARE `{{SHARE}}` TO RECIPIENT `{{RECIPIENT}}`")

display(
    spark.createDataFrame(
        share_results,
        "object STRING, share_status STRING",
    )
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## Next step in the receiving workspace
# MAGIC
# MAGIC 1. Create or refresh a catalog from the provider/recipient share. That catalog
# MAGIC    contains the **warehouse gold tables**, not Lakebase.
# MAGIC 2. Open **cost-obs → Settings → Data & tables → Shared sources** and add the
# MAGIC    receiving catalog and schema.
# MAGIC 3. Run the receiving app's gold refresh. It validates compatible shared
# MAGIC    tables, labels rows with `source_label` on warehouse unified views, and
# MAGIC    imports compatible rows into Lakebase. Unfiltered dashboard reads stay on
# MAGIC    Lakebase. A source-label filter reads warehouse unified views because
# MAGIC    serving copies do not store `source_label`. `dbsql_cost_per_query` is
# MAGIC    warehouse-built and is not copied into Lakebase.
# MAGIC
# MAGIC Grant the receiving app's service principal durable schema-level access so
# MAGIC it can discover current and future gold tables:
# MAGIC ```sql
# MAGIC GRANT USE CATALOG ON CATALOG `<recipient_catalog>` TO `<app_client_id>`;
# MAGIC GRANT USE SCHEMA ON SCHEMA `<recipient_catalog>`.`<shared_schema>` TO `<app_client_id>`;
# MAGIC GRANT SELECT ON SCHEMA `<recipient_catalog>`.`<shared_schema>` TO `<app_client_id>`;
# MAGIC ```

# COMMAND ----------

print("Runbook complete.")
print(f"Share mode: {{SHARE_MODE}}")
print(f"Gold tables built: {{len(ready_tables)}}")
print(f"Tables skipped for permissions: {{len(skipped)}}")
print(f"Optional tables skipped: {{len(skipped_optional)}}")
print(f"Share: {{SHARE}}")
print(f"Warehouse gold schema: {{CATALOG}}.{{SCHEMA}}")
print("Lakebase was not published.")
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = render()
    if args.check:
        stale = [path for path in OUTPUTS if not path.exists() or path.read_text() != rendered]
        if stale:
            raise SystemExit(f"{', '.join(map(str, stale))} is stale; run {Path(__file__).name}")
        return 0
    for output in OUTPUTS:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered)
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
