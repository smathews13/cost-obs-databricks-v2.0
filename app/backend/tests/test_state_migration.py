import json
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import migrate_delta_to_lakebase as migration  # noqa: E402


class _Cursor:
    def __init__(self, state):
        self.state = state
        self.row = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, sql, params=None):
        if "INSERT INTO app_config" in sql:
            key, wrapped = params
            self.state[key] = json.loads(json.dumps(wrapped.obj))
        elif "SELECT value FROM app_config" in sql:
            value = self.state.get(params[0])
            self.row = (value,) if value is not None else None

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self):
        self.state = {}

    def cursor(self):
        return _Cursor(self.state)


def test_plaintext_credentials_become_reconfiguration_markers():
    original = {
        "tenant_id": "tenant",
        "client_secret": "plaintext",
        "nested": {"token": "plaintext", "credential_name": "governed-credential"},
        "secret_ref": {"scope": "cost-obs", "key": "azure-client"},
    }

    migrated = migration._sanitize_state(original)

    assert migrated["tenant_id"] == "tenant"
    assert "client_secret" not in migrated
    assert "token" not in migrated["nested"]
    assert migrated["nested"]["credential_name"] == "governed-credential"
    assert migrated["secret_ref"] == {"scope": "cost-obs", "key": "azure-client"}
    assert migrated["requires_secret_reconfiguration"] is True
    assert migrated["nested"]["requires_secret_reconfiguration"] is True


def test_webhook_url_is_not_copied_to_lakebase(monkeypatch):
    monkeypatch.setattr(
        migration,
        "_namespace",
        lambda *_args: {"slack_webhook_url": "https://hooks.slack.com/services/secret"},
    )
    conn = _Connection()

    metadata = migration._migrate_webhook(None, conn, "cat", "sch")

    assert metadata["rows"] == 1
    assert conn.state["webhook_settings"] == {
        "requires_secret_reconfiguration": True,
    }


def test_empty_source_tables_verify_without_invalid_any_queries(monkeypatch):
    monkeypatch.setattr(migration, "_read_rows", lambda *_args: [])
    assert migration._migrate_permissions(None, _Connection(), "cat", "sch")["rows"] == 0
    assert migration._migrate_cloud_connections(
        None, _Connection(), "cat", "sch"
    )["rows"] == 0


def test_v1_namespace_and_share_selections_migrate_in_runtime_format(monkeypatch):
    rows = {
        "app_settings": [
            {"id": "workspace_filter", "settings_json": '{"workspace_ids": ["123"]}'},
            {"id": "alerts", "settings_json": '{"daily_budget": 500}'},
            {"id": "pricing", "settings_json": '{"use_account_prices": true}'},
        ],
        "app_mv_sources": [{
            "label": "region", "catalog": "shared", "schema": "usage",
            "tables": '["daily_usage_summary"]', "workspace_ids": '["123"]',
        }],
    }
    monkeypatch.setattr(migration, "_read_rows", lambda *_args: rows.get(_args[-1]))
    conn = _Connection()
    migration._migrate_workspace_scope(None, conn, "cat", "sch")
    migration._migrate_alerts(None, conn, "cat", "sch")
    migration._migrate_pricing(None, conn, "cat", "sch")
    migration._migrate_mv_sources(None, conn, "cat", "sch")
    assert conn.state["workspace_filter"] == {"workspace_ids": ["123"]}
    assert conn.state["alert_thresholds"] == {"daily_budget": 500}
    assert conn.state["pricing_settings"] == {"use_account_prices": True}
    assert conn.state["mv_sources"][0]["tables"] == ["daily_usage_summary"]
    assert conn.state["mv_sources"][0]["workspace_ids"] == ["123"]


@pytest.mark.parametrize("value", ['"123"', "[null]", "[true]"])
def test_bad_v1_workspace_policy_cannot_become_an_unrestricted_policy(monkeypatch, value):
    monkeypatch.setattr(migration, "_read_rows", lambda *_args: [
        {"id": "workspace_filter", "settings_json": f'{{"workspace_ids": {value}}}'},
    ])
    conn = _Connection()
    with pytest.raises(ValueError, match="Invalid v1 workspace scope"):
        migration._migrate_workspace_scope(None, conn, "cat", "sch")
    assert not conn.state


@pytest.mark.parametrize(("legacy_row", "expected"), [
    ({"workspace_ids": "123, 456"}, ["123", "456"]),
    ({"workspace_ids_json": "[]"}, []),
    (None, []),
])
def test_legacy_workspace_policy_is_verified_and_persisted(monkeypatch, legacy_row, expected):
    rows = {"app_settings": [], "app_workspace_filter": [legacy_row] if legacy_row else []}
    monkeypatch.setattr(migration, "_read_rows", lambda *_args: rows[_args[-1]])
    conn = _Connection()
    conn.state["workspace_filter"] = {}  # Earlier upgrade checkpoint.
    migration._migrate_workspace_scope(None, conn, "cat", "sch")
    assert conn.state["workspace_filter"] == {"workspace_ids": expected}


def test_workspace_policy_repair_preserves_a_valid_v2_admin_policy(monkeypatch):
    def unexpected_source(*_args):
        pytest.fail("A valid v2 policy must take precedence over v1 state")

    monkeypatch.setattr(migration, "_read_rows", unexpected_source)
    conn = _Connection()
    conn.state["workspace_filter"] = {"workspace_ids": ["456"]}
    assert migration._migrate_workspace_scope(None, conn, "cat", "sch")["preserved"]
    assert conn.state["workspace_filter"] == {"workspace_ids": ["456"]}
    assert "workspace_scope_verified" in migration._DATASETS


@pytest.mark.parametrize("selection", ['"daily_usage_summary"', "{", '[""]'])
def test_bad_shared_table_selection_cannot_become_all_tables(monkeypatch, selection):
    monkeypatch.setattr(migration, "_read_rows", lambda *_args: [
        {"label": "region", "catalog": "shared", "schema": "usage", "tables": selection},
    ])
    conn = _Connection()
    with pytest.raises(ValueError, match="Invalid v1 shared-source tables"):
        migration._migrate_mv_sources(None, conn, "cat", "sch")
    assert not conn.state


def test_refresh_state_round_trips_native_spark_dates_in_lakebase_json(monkeypatch):
    rows = [{
        "table_name": "daily_usage_summary",
        "last_full_refresh": datetime(2026, 12, 10, 18, 30, tzinfo=timezone.utc),
        "watermark": date(2026, 12, 9),
        "refresh_count": 4,
    }]
    monkeypatch.setattr(
        migration, "_read_rows",
        lambda _spark, _catalog, _schema, table: rows if table == "app_mv_refresh_state" else None,
    )
    conn = _Connection()

    result = migration._migrate_refresh_state(None, conn, "cat", "sch")

    assert result["rows"] == 1
    assert conn.state["mv_refresh_state"] == [{
        "table_name": "daily_usage_summary",
        "last_full_refresh": "2026-12-10T18:30:00+00:00",
        "watermark": "2026-12-09",
        "refresh_count": 4,
    }]


def test_setup_waits_for_migration_before_refreshing_legacy_gold():
    job = SETUP_PYTHON.parents[1] / "bundle" / "resources" / "jobs.yml"
    tasks = yaml.safe_load(job.read_text())["resources"]["jobs"]["cost_obs_setup"]["tasks"]
    gold = next(task for task in tasks if task["task_key"] == "build_gold")
    assert {"task_key": "migrate_delta"} in gold["depends_on"]


@pytest.mark.parametrize(
    ("condition", "missing"),
    [("TABLE_OR_VIEW_NOT_FOUND", True), ("INSUFFICIENT_PERMISSIONS", False)],
)
def test_spark_connect_checks_optional_table_on_collect(condition, missing):
    class SparkError(Exception):
        def getCondition(self):
            return condition

    def collect():
        raise SparkError(condition)

    spark = SimpleNamespace(table=lambda _name: SimpleNamespace(collect=collect))
    if missing:
        assert migration._read_rows(spark, "cat", "sch", "optional") is None
    else:
        with pytest.raises(SparkError, match="INSUFFICIENT_PERMISSIONS"):
            migration._read_rows(spark, "cat", "sch", "optional")


def test_dataset_marker_is_written_only_after_verified_migrator(monkeypatch):
    conn = _Connection()

    @contextmanager
    def fake_pg_conn():
        yield conn

    marked = []
    monkeypatch.setattr(migration, "pg_conn", fake_pg_conn)
    monkeypatch.setattr(migration, "_is_step_done", lambda *_args: False)
    monkeypatch.setattr(
        migration,
        "_mark_step_done",
        lambda _conn, step, metadata: marked.append((step, metadata)),
    )
    monkeypatch.setitem(
        migration._MIGRATORS,
        "app_settings",
        lambda *_args: {"rows": 1, "checksum": "verified"},
    )

    migration._run_dataset(None, "cat", "sch", "app_settings")
    assert marked[0][0].endswith(":app_settings")
    assert marked[0][1]["checksum"] == "verified"

    marked.clear()
    monkeypatch.setitem(
        migration._MIGRATORS,
        "app_settings",
        lambda *_args: (_ for _ in ()).throw(RuntimeError("interrupted")),
    )
    with pytest.raises(RuntimeError, match="interrupted"):
        migration._run_dataset(None, "cat", "sch", "app_settings")
    assert marked == []
