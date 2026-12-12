"""Resumable v1.2 Delta-state migration into Lakebase."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import date, datetime, timezone
from hashlib import sha256
from typing import Any

import psycopg
from shared_setup_lib import _is_step_done, _mark_step_done, pg_conn

MIGRATION_VERSION = "v1.2-to-v2.v1"
_ROOT_STEP = f"migrate_delta:{MIGRATION_VERSION}"
_DATASETS = (
    "permissions",
    "app_settings",
    "workspace_scope_verified",
    "cloud_connections",
    "mv_sources",
    "refresh_state",
    "alerts",
    "pricing",
    "webhook",
    "schedule",
)

_SECRET_KEYS = {
    "access_key_id",
    "client_secret",
    "password",
    "private_key",
    "secret_access_key",
    "service_account_key",
    "slack_webhook_url",
    "token",
    "webhook_url",
}
_SECRET_REF_KEYS = {
    "credential_name",
    "external_location",
    "secret_key",
    "secret_ref",
    "secret_scope",
    "service_credential",
}


def _read_rows(spark, catalog: str, schema: str, table: str) -> list[dict[str, Any]] | None:
    try:
        rows = spark.table(f"`{catalog}`.`{schema}`.`{table}`").collect()
    except Exception as exc:
        # Spark Connect may not resolve the table until collect(). Missing optional
        # tables are expected; access failures and broken reads must still stop setup.
        get_condition = getattr(exc, "getCondition", None) or getattr(exc, "getErrorClass", None)
        if callable(get_condition) and get_condition() == "TABLE_OR_VIEW_NOT_FOUND":
            return None
        raise
    return [
        row.asDict(recursive=True) if hasattr(row, "asDict") else dict(row)
        for row in rows
    ]


def _json_value(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list, bool, int, float)):
        return value
    if isinstance(value, str):
        try:
            import json

            return json.loads(value)
        except (TypeError, ValueError):
            return default
    return default


_SECRET_VALUE_PATTERNS = (
    re.compile(r"hooks\.slack\.com/services/", re.IGNORECASE),
    re.compile(r"\bdapi[0-9a-f]{32}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r'"private_key"\s*:'),
)


def _looks_like_secret_value(value: Any) -> bool:
    return isinstance(value, str) and any(p.search(value) for p in _SECRET_VALUE_PATTERNS)


def _sanitize_state(value: Any) -> Any:
    """Keep governed references and convert native dates to JSON-safe values."""

    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [_sanitize_state(item) for item in value]
    if not isinstance(value, dict):
        return value
    cleaned: dict[str, Any] = {}
    removed = False
    for key, item in value.items():
        normalized = str(key).strip().lower()
        if normalized in _SECRET_KEYS or _looks_like_secret_value(item) or (
            any(part in normalized for part in ("password", "private_key", "secret", "token"))
            and normalized not in _SECRET_REF_KEYS
            and not normalized.endswith("_ref")
        ):
            if item:
                removed = True
            continue
        cleaned[str(key)] = _sanitize_state(item)
    if removed:
        cleaned["requires_secret_reconfiguration"] = True
    return cleaned


def _checksum(value: Any) -> str:
    import json

    return sha256(
        json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def _upsert_config(conn: psycopg.Connection, key: str, value: Any) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app_config (key, value, updated_at)
            VALUES (%s, %s, now())
            ON CONFLICT (key) DO UPDATE
              SET value = EXCLUDED.value, updated_at = now()
            """,
            (key, psycopg.types.json.Jsonb(value)),
        )


def _verify_config(conn: psycopg.Connection, key: str, expected: Any) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM app_config WHERE key = %s", (key,))
        row = cur.fetchone()
    actual = row[0] if row else None
    if _checksum(actual) != _checksum(expected):
        raise RuntimeError(f"Verification failed for app_config.{key}")


def _latest(rows: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    candidates = [row for row in rows if row.get(key) is not None]
    if not candidates:
        return None
    return max(candidates, key=lambda row: str(row.get("updated_at") or ""))


def _namespace(
    spark, catalog: str, schema: str, namespace: str, *, strict: bool = False
) -> dict[str, Any] | None:
    rows = _read_rows(spark, catalog, schema, "app_settings")
    if rows is None:
        return None
    matches = [row for row in rows if str(row.get("id") or "") == namespace]
    row = _latest(matches, "id")
    if not row:
        return None
    value = _json_value(row.get("settings_json"), None if strict else {})
    if strict and not isinstance(value, dict):
        raise ValueError(f"Invalid v1 settings for {namespace}")
    return value if isinstance(value, dict) else {}


def _migrate_permissions(spark, conn, catalog, schema) -> dict:
    rows = _read_rows(spark, catalog, schema, "app_user_permissions")
    if rows is None:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    normalized = {}
    for row in rows:
        email = str(row.get("email") or row.get("subject_id") or "").strip().lower()
        role = str(row.get("role") or "consumer").strip().lower()
        if not email:
            continue
        normalized[email] = "owner" if role == "owner" else (
            "admin" if role == "admin" else "consumer"
        )
    if not normalized:
        return {"rows": 0, "source_rows": len(rows), "checksum": _checksum(normalized)}
    with conn.cursor() as cur:
        for email, role in normalized.items():
            cur.execute(
                """
                INSERT INTO user_permissions
                  (subject_id, subject_type, role, granted_by, granted_at)
                VALUES (%s, 'user', %s, 'v1.2-migration', now())
                ON CONFLICT (subject_id) DO UPDATE
                  SET subject_type = 'user', role = EXCLUDED.role,
                      granted_by = EXCLUDED.granted_by
                """,
                (email, role),
            )
        cur.execute(
            "SELECT subject_id, role FROM user_permissions "
            "WHERE subject_id = ANY(%s)",
            (list(normalized),),
        )
        verified = {str(row[0]): str(row[1]) for row in cur.fetchall()}
    if verified != normalized:
        raise RuntimeError("Verification failed for migrated permissions")
    return {"rows": len(normalized), "source_rows": len(rows), "checksum": _checksum(normalized)}


def _migrate_app_settings(spark, conn, catalog, schema) -> dict:
    value = _namespace(spark, catalog, schema, "app")
    if value is None:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    value = _sanitize_state(value)
    _upsert_config(conn, "app_settings", value)
    _verify_config(conn, "app_settings", value)
    return {"rows": 1, "checksum": _checksum(value)}


def _migrate_workspace_scope(spark, conn, catalog, schema) -> dict:
    # Earlier candidates could checkpoint a missing row or {}. Reverify with
    # a new checkpoint, but never overwrite a v2 administrator's valid policy.
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM app_config WHERE key = %s", ("workspace_filter",))
        existing = cur.fetchone()
    if existing and existing[0] is not None and existing[0] != {}:
        ids = existing[0].get("workspace_ids") if isinstance(existing[0], dict) else None
        _validate_workspace_ids(ids)
        return {"rows": 1, "checksum": _checksum(existing[0]), "preserved": True}
    value = _namespace(spark, catalog, schema, "workspace_filter", strict=True)
    if value is None:
        rows = _read_rows(spark, catalog, schema, "app_workspace_filter") or []
        row = _latest(rows, "workspace_ids_json") or _latest(rows, "workspace_ids")
        if row and row.get("workspace_ids_json") is not None:
            ids = _json_value(row["workspace_ids_json"], None)
        else:
            ids = [part.strip() for part in str((row or {}).get("workspace_ids") or "").split(",") if part.strip()]
    else:
        ids = value.get("workspace_ids")
    ids = _validate_workspace_ids(ids)
    value = {"workspace_ids": ids}
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app_config (key, value, updated_at)
            VALUES (%s, %s, now())
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
            WHERE app_config.value IS NULL OR app_config.value IN ('{}'::jsonb, 'null'::jsonb)
            """,
            ("workspace_filter", psycopg.types.json.Jsonb(value)),
        )
    _verify_config(conn, "workspace_filter", value)
    return {"rows": 1, "checksum": _checksum(value)}


def _validate_workspace_ids(ids: Any) -> list[str]:
    if not isinstance(ids, list) or not all(
        type(i) in (str, int) and re.fullmatch(r"[a-zA-Z0-9_.-]+", str(i).strip()) for i in ids
    ):
        raise ValueError("Invalid v1 workspace scope; migration cannot safely continue")
    return list(dict.fromkeys(str(i).strip() for i in ids))


def _migrate_cloud_connections(spark, conn, catalog, schema) -> dict:
    rows = _read_rows(spark, catalog, schema, "app_cloud_connections")
    if rows is None:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    expected: dict[str, dict[str, Any]] = {}
    with conn.cursor() as cur:
        for row in rows:
            connection_id = str(row.get("id") or "").strip()
            if not connection_id:
                continue
            config = _sanitize_state(_json_value(row.get("config_json"), {}))
            expected[connection_id] = config
            cur.execute(
                """
                INSERT INTO cloud_connections
                  (id, name, provider, created_at, config, updated_at)
                VALUES (%s, %s, %s, %s, %s, now())
                ON CONFLICT (id) DO UPDATE
                  SET name = EXCLUDED.name, provider = EXCLUDED.provider,
                      created_at = EXCLUDED.created_at, config = EXCLUDED.config,
                      updated_at = now()
                """,
                (
                    connection_id,
                    row.get("name"),
                    row.get("provider"),
                    str(row.get("created_at") or ""),
                    psycopg.types.json.Jsonb(config),
                ),
            )
        if not expected:
            return {"rows": 0, "checksum": _checksum(expected)}
        cur.execute(
            "SELECT id, config FROM cloud_connections WHERE id = ANY(%s)",
            (list(expected),),
        )
        verified = {str(row[0]): row[1] for row in cur.fetchall()}
    if _checksum(verified) != _checksum(expected):
        raise RuntimeError("Verification failed for migrated cloud connections")
    return {"rows": len(expected), "checksum": _checksum(expected)}


def _migrate_mv_sources(spark, conn, catalog, schema) -> dict:
    rows = _read_rows(spark, catalog, schema, "app_mv_sources")
    if rows is None:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    sources = []
    for row in rows:
        source = {
            key: row.get(key)
            for key in (
                "label", "catalog", "schema",
                "cloud", "added_at",
            )
            if row.get(key) is not None
        }
        for key in ("tables", "workspace_ids"):
            if row.get(key) is None:
                continue
            selected = _json_value(row[key], None)
            if not isinstance(selected, list) or not all(
                type(item) in (str, int) and str(item).strip() for item in selected
            ):
                raise ValueError(f"Invalid v1 shared-source {key}; migration cannot safely continue")
            # v1 reads an empty selection as omitted, not as zero tables.
            if selected:
                source[key] = [str(item).strip() for item in selected]
        sources.append(_sanitize_state(source))
    _upsert_config(conn, "mv_sources", sources)
    _verify_config(conn, "mv_sources", sources)
    return {"rows": len(sources), "checksum": _checksum(sources)}


def _migrate_refresh_state(spark, conn, catalog, schema) -> dict:
    migrated: dict[str, Any] = {}
    logs = _read_rows(spark, catalog, schema, "app_refresh_log")
    if logs is not None:
        row = max(logs, key=lambda item: str(item.get("updated_at") or ""), default=None)
        if row:
            migrated["refresh_log"] = _json_value(row.get("log_json"), {})
    refresh_rows = _read_rows(spark, catalog, schema, "app_mv_refresh_state")
    if refresh_rows is not None:
        migrated["mv_refresh_state"] = _sanitize_state(refresh_rows)
    if not migrated:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    for key, value in migrated.items():
        _upsert_config(conn, key, value)
        _verify_config(conn, key, value)
    return {"rows": len(migrated), "checksum": _checksum(migrated)}


def _migrate_single_config(
    spark,
    conn,
    catalog: str,
    schema: str,
    *,
    namespace: str,
    legacy_table: str,
    legacy_column: str,
    target_key: str,
) -> dict:
    value = _namespace(spark, catalog, schema, namespace)
    if value is None:
        rows = _read_rows(spark, catalog, schema, legacy_table)
        row = max(rows or [], key=lambda item: str(item.get("updated_at") or ""), default=None)
        value = _json_value(row.get(legacy_column), {}) if row else None
        if legacy_column == "slack_webhook_url" and row:
            value = {"slack_webhook_url": row.get(legacy_column) or ""}
    if value is None:
        return {"skipped": True, "reason": "source_not_found", "rows": 0}
    value = _sanitize_state(value)
    _upsert_config(conn, target_key, value)
    _verify_config(conn, target_key, value)
    return {"rows": 1, "checksum": _checksum(value)}


def _migrate_webhook(spark, conn, catalog, schema) -> dict:
    return _migrate_single_config(
        spark,
        conn,
        catalog,
        schema,
        namespace="webhook",
        legacy_table="app_webhook_settings",
        legacy_column="slack_webhook_url",
        target_key="webhook_settings",
    )


def _migrate_schedule(spark, conn, catalog, schema) -> dict:
    return _migrate_single_config(
        spark,
        conn,
        catalog,
        schema,
        namespace="schedule",
        legacy_table="app_schedule_settings",
        legacy_column="settings_json",
        target_key="schedule_settings",
    )


def _migrate_alerts(spark, conn, catalog, schema) -> dict:
    return _migrate_single_config(
        spark, conn, catalog, schema, namespace="alerts",
        legacy_table="app_alert_thresholds", legacy_column="settings_json",
        target_key="alert_thresholds",
    )


def _migrate_pricing(spark, conn, catalog, schema) -> dict:
    return _migrate_single_config(
        spark, conn, catalog, schema, namespace="pricing",
        legacy_table="app_pricing_settings", legacy_column="settings_json",
        target_key="pricing_settings",
    )


_MIGRATORS: dict[str, Callable[..., dict]] = {
    "permissions": _migrate_permissions,
    "app_settings": _migrate_app_settings,
    "workspace_scope_verified": _migrate_workspace_scope,
    "cloud_connections": _migrate_cloud_connections,
    "mv_sources": _migrate_mv_sources,
    "refresh_state": _migrate_refresh_state,
    "alerts": _migrate_alerts,
    "pricing": _migrate_pricing,
    "webhook": _migrate_webhook,
    "schedule": _migrate_schedule,
}


def _run_dataset(spark, catalog: str, schema: str, dataset: str) -> dict:
    step = f"{_ROOT_STEP}:{dataset}"
    with pg_conn() as conn:
        if _is_step_done(conn, step):
            print(f"[migrate] {dataset} — verified marker exists, skipping.")
            return {"already_done": True}
        metadata = _MIGRATORS[dataset](spark, conn, catalog, schema)
        metadata.update(
            {
                "dataset": dataset,
                "version": MIGRATION_VERSION,
                "migrated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        _mark_step_done(conn, step, metadata)
        print(f"[migrate] {dataset} — verified ({metadata}).")
        return metadata


REPORT_VERSION = "migration-report.v1"
_ROLLBACK_STEP = "rollback_to_v1"


def _secret_flags(value: Any) -> int:
    if isinstance(value, dict):
        own = 1 if value.get("requires_secret_reconfiguration") else 0
        return own + sum(_secret_flags(v) for v in value.values())
    if isinstance(value, list):
        return sum(_secret_flags(v) for v in value)
    return 0


def build_report(catalog: str, schema: str, outcomes: dict[str, dict]) -> dict[str, Any]:
    """Machine-readable migration report recorded in setup_state and printed."""
    datasets = {}
    for name in _DATASETS:
        meta = dict(outcomes.get(name) or {})
        if meta.get("already_done"):
            outcome = "already_migrated"
        elif meta.get("skipped"):
            outcome = f"skipped_{meta.get('reason') or 'unknown'}"
        else:
            outcome = "migrated"
        datasets[name] = {
            "outcome": outcome,
            "target_rows": meta.get("rows"),
            "source_rows": meta.get("source_rows", meta.get("rows")),
            "checksum": meta.get("checksum"),
        }
    return {
        "report_version": REPORT_VERSION,
        "migration_version": MIGRATION_VERSION,
        "catalog": catalog,
        "schema": schema,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "datasets": datasets,
        "v1_tables_modified": False,
        "next_steps": [
            "Re-enter any credentials flagged requires_secret_reconfiguration (Settings).",
            "Compare v1 and v2 headline totals for the same range before moving users.",
            "To roll back, route users to v1 and run cost_obs_rollback_to_v1.",
        ],
    }


def prepare_cutover_retry(reason: str) -> dict[str, Any]:
    """Roll back a v1 -> v2 cutover: record why, and clear migration checkpoints.

    v1 is never modified by the migration, so rolling back means sending users
    back to v1. Clearing the v2 migration markers makes the next upgrade run
    re-read v1's current state (including edits made after the rollback)
    instead of skipping datasets that were migrated earlier.
    """
    with pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.setup_state WHERE step = 'migrate_delta' OR step LIKE %s",
                ("migrate_delta:%",),
            )
            cleared = getattr(cur, "rowcount", None)
        record = {
            "reason": reason or "unspecified",
            "rolled_back_at": datetime.now(timezone.utc).isoformat(),
            "migration_markers_cleared": cleared,
        }
        _mark_step_done(conn, _ROLLBACK_STEP, record)
    print(f"[rollback] Cleared migration checkpoints; v1 is the source of truth again ({record}).")
    return record


def migrate(spark_session=None) -> dict[str, Any]:
    """Migrate each logical state group with an independent durable checkpoint.

    Reads v1 Delta tables only; never writes to them. Returns the report.
    """

    if spark_session is None:
        try:
            from pyspark.sql import SparkSession

            spark_session = SparkSession.getActiveSession()
        except Exception as exc:
            raise RuntimeError("Spark is required for v1.2 state migration") from exc
    if spark_session is None:
        raise RuntimeError("Spark is required for v1.2 state migration")

    catalog = os.environ["COST_OBS_CATALOG"]
    schema = os.environ["COST_OBS_SCHEMA"]
    outcomes = {
        dataset: _run_dataset(spark_session, catalog, schema, dataset)
        for dataset in _DATASETS
    }

    with pg_conn() as conn:
        incomplete = [
            dataset
            for dataset in _DATASETS
            if not _is_step_done(conn, f"{_ROOT_STEP}:{dataset}")
        ]
        if incomplete:
            raise RuntimeError(f"Migration checkpoints missing after run: {incomplete}")
        report = build_report(catalog, schema, outcomes)
        _mark_step_done(conn, _ROOT_STEP, {"version": MIGRATION_VERSION, **report})
        # Compatibility marker for setup status readers; written only after all
        # versioned markers and target verification succeed.
        _mark_step_done(
            conn,
            "migrate_delta",
            {"version": MIGRATION_VERSION, "root_step": _ROOT_STEP},
        )
    import json as _json

    print("[migrate] Delta → Lakebase state migration verified complete.")
    print(_json.dumps(report, indent=2, default=str))
    return report
