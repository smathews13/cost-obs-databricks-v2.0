"""Remove plaintext credentials that a retired v1 app left in its Delta tables.

The v2 migration never copies credentials (see migrate_delta_to_lakebase), but
the v1 tables keep them so v1 stays a working rollback target. Once v1 is
retired, run the ``cost_obs_retire_v1`` job: it rewrites every v1 row without
credentials, verifies that none remain, and vacuums the tables. Delta time
travel keeps the previous files until the table's retention window passes; the
report says when a second VACUUM will remove them.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from migrate_delta_to_lakebase import (
    _json_value,
    _looks_like_secret_value,
    _read_rows,
    _sanitize_state,
)

REPORT_VERSION = "retire-v1-secrets.v1"
_DEFAULT_RETENTION = timedelta(days=7)

# (table, key column, JSON column) for JSON blobs that may hold credentials.
_JSON_TABLES = (
    ("app_settings", "id", "settings_json"),
    ("app_cloud_connections", "id", "config_json"),
)
# (table, column) for columns that only ever hold a credential.
_PLAINTEXT_COLUMNS = (("app_webhook_settings", "slack_webhook_url"),)


def _fq(catalog: str, schema: str, table: str) -> str:
    return f"`{catalog}`.`{schema}`.`{table}`"


def _strip_flag(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip_flag(v) for k, v in value.items() if k != "requires_secret_reconfiguration"}
    if isinstance(value, list):
        return [_strip_flag(v) for v in value]
    return value


def _contains_secret(value: Any) -> bool:
    """True if a JSON value still holds anything the sanitizer would remove."""
    if isinstance(value, (dict, list)):
        return _strip_flag(_sanitize_state(value)) != _strip_flag(value)
    return _looks_like_secret_value(value)


def find_plaintext(spark, catalog: str, schema: str) -> dict[str, int]:
    """Count rows per table that still hold plaintext credentials."""
    found: dict[str, int] = {}
    for table, _key, column in _JSON_TABLES:
        rows = _read_rows(spark, catalog, schema, table)
        if rows is None:
            continue
        found[table] = sum(1 for row in rows if _contains_secret(_json_value(row.get(column), None)))
    for table, column in _PLAINTEXT_COLUMNS:
        rows = _read_rows(spark, catalog, schema, table)
        if rows is None:
            continue
        found[table] = sum(1 for row in rows if row.get(column))
    return found


def scrub(spark, catalog: str, schema: str, *, now: datetime | None = None) -> dict[str, Any]:
    """Rewrite v1 rows without credentials, verify, vacuum and return a report."""
    now = now or datetime.now(timezone.utc)
    before = find_plaintext(spark, catalog, schema)
    rewritten: dict[str, int] = {}
    for table, key, column in _JSON_TABLES:
        rows = _read_rows(spark, catalog, schema, table)
        if rows is None:
            continue
        count = 0
        for row in rows:
            value = _json_value(row.get(column), None)
            if not _contains_secret(value):
                continue
            spark.sql(
                f"UPDATE {_fq(catalog, schema, table)} SET `{column}` = :value WHERE `{key}` = :key",
                args={"value": json.dumps(_sanitize_state(value), sort_keys=True), "key": row.get(key)},
            )
            count += 1
        rewritten[table] = count
    for table, column in _PLAINTEXT_COLUMNS:
        rows = _read_rows(spark, catalog, schema, table)
        if rows is None:
            continue
        count = sum(1 for row in rows if row.get(column))
        if count:
            spark.sql(f"UPDATE {_fq(catalog, schema, table)} SET `{column}` = NULL WHERE `{column}` IS NOT NULL")
        rewritten[table] = count
    after = find_plaintext(spark, catalog, schema)
    if any(after.values()):
        raise RuntimeError(f"Plaintext credentials remain after scrub: {after}")
    vacuumed = []
    for table in sorted(set(rewritten) | set(before)):
        if rewritten.get(table):
            spark.sql(f"VACUUM {_fq(catalog, schema, table)}")
            vacuumed.append(table)
    history_clear_after = (now + _DEFAULT_RETENTION).isoformat() if vacuumed else None
    return {
        "report_version": REPORT_VERSION,
        "catalog": catalog,
        "schema": schema,
        "ran_at": now.isoformat(),
        "rows_with_plaintext_before": before,
        "rows_rewritten": rewritten,
        "rows_with_plaintext_after": after,
        "vacuumed": vacuumed,
        "delta_history_clear_after": history_clear_after,
        "next_step": (
            "Run VACUUM on the vacuumed tables again after delta_history_clear_after "
            "(or rerun this job) to delete the earlier file versions."
            if vacuumed else ""
        ),
    }
