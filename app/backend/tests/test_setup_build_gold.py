import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "setup" / "python"))

from shared_setup_lib import (  # noqa: E402
    _INITIAL_SCHEMA_SQL,
    _PG_STATE_TABLES,
    _get_app_sp_identities,
    _gold_hard_errors,
    _gold_lookback_days,
    _grant_app_sp_uc_privileges,
    _grant_built_gold_to_app,
    _grant_pg_objects_to_roles,
    _grant_pg_schema_to_role,
    _grant_setup_state_to_role,
    _grant_warehouse_gold,
    _require_successful_lakebase_sync,
    _verify_lakebase_has_gold,
    _verify_sp_can_read_gold,
    build_gold,
)


@pytest.fixture
def gold_env(monkeypatch):
    monkeypatch.setenv("COST_OBS_CATALOG", "acme_catalog")
    monkeypatch.setenv("COST_OBS_SCHEMA", "cost_obs")
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "abc123")
    monkeypatch.setenv("ENDPOINT_NAME", "projects/cost-obs-db/branches/production/endpoints/primary")
    monkeypatch.setenv("DEPLOYMENT_MODE", "fresh")
    monkeypatch.setenv("LOOKBACK_DAYS", "180")

    conn = MagicMock()
    monkeypatch.setattr("shared_setup_lib._resolve_lakebase_env", lambda: None)
    monkeypatch.setattr("shared_setup_lib._is_step_done", lambda *_a, **_k: False)
    monkeypatch.setattr("shared_setup_lib._mark_step_done", lambda *_a, **_k: None)
    monkeypatch.setattr("shared_setup_lib._grant_built_gold_to_app", lambda *_a, **_k: None)

    class _Ctx:
        def __enter__(self):
            return conn

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("shared_setup_lib.pg_conn", lambda: _Ctx())
    return conn


def test_lookback_clamps(monkeypatch):
    monkeypatch.setenv("LOOKBACK_DAYS", "not-a-number")
    assert _gold_lookback_days() == 180
    monkeypatch.setenv("LOOKBACK_DAYS", "9000")
    assert _gold_lookback_days() == 730
    monkeypatch.setenv("LOOKBACK_DAYS", "90")
    assert _gold_lookback_days() == 90


def test_optional_skips_are_not_hard_errors():
    assert _gold_hard_errors({
        "daily_usage_summary": "created",
        "daily_cloud_actuals": "skipped: optional source not connected",
        "__mv_timings__": {"daily_usage_summary": 1.2},
        "error": None,
    }) == []


def test_fresh_forces_full_rebuild(gold_env, monkeypatch):
    seen = {}

    def create_mvs(**kwargs):
        seen["create"] = kwargs
        return {
            "daily_usage_summary": "created",
            "lakebase_sync": {"ok": 8, "total": 8},
        }

    def sync_all(*_a, **_k):
        raise AssertionError("fresh path should not re-run a full sync when create already synced")

    monkeypatch.setenv("DEPLOYMENT_MODE", "fresh")
    build_gold(_create_mvs=create_mvs, _sync_all=sync_all)
    assert seen["create"]["force_full_rebuild"] is True
    assert seen["create"]["catalog"] == "acme_catalog"
    assert seen["create"]["lookback_days"] == 180


def test_migrate_reuses_mvs_and_full_syncs_lakebase(gold_env, monkeypatch):
    seen = {}

    def create_mvs(**kwargs):
        seen["create"] = kwargs
        return {
            "daily_usage_summary": "refreshed",
            "lakebase_sync": {"ok": 2, "total": 8},
        }

    def sync_all(catalog, schema, full=False):
        seen["sync"] = {"catalog": catalog, "schema": schema, "full": full}
        return {"ok": 8, "total": 8}

    monkeypatch.setenv("DEPLOYMENT_MODE", "migrate")
    build_gold(_create_mvs=create_mvs, _sync_all=sync_all)
    assert seen["create"]["force_full_rebuild"] is False
    assert seen["sync"] == {"catalog": "acme_catalog", "schema": "cost_obs", "full": True}


def test_required_table_error_raises(gold_env, monkeypatch):
    monkeypatch.setenv("DEPLOYMENT_MODE", "fresh")
    with pytest.raises(RuntimeError, match="daily_usage_summary"):
        build_gold(
            _create_mvs=lambda **_k: {"daily_usage_summary": "error: warehouse timeout"},
            _sync_all=lambda *_a, **_k: {"skipped": True},
        )


def test_fresh_fails_when_lakebase_copy_is_empty(gold_env, monkeypatch):
    monkeypatch.setenv("DEPLOYMENT_MODE", "fresh")
    with pytest.raises(RuntimeError, match="Lakebase gold copy"):
        build_gold(
            _create_mvs=lambda **_k: {
                "daily_usage_summary": "created",
                "lakebase_sync": {"ok": 0, "total": 8, "skipped": False},
            },
            _sync_all=lambda *_a, **_k: {"ok": 0, "total": 8, "skipped": False},
        )


def test_require_lakebase_sync_rejects_skipped_and_required_errors():
    with pytest.raises(RuntimeError, match="skipped"):
        _require_successful_lakebase_sync({"skipped": True, "reason": "lakebase_unavailable"})
    with pytest.raises(RuntimeError, match="daily_usage_summary"):
        _require_successful_lakebase_sync({
            "skipped": False,
            "ok": 0,
            "total": 2,
            "tables": {
                "daily_usage_summary": {"error": "no postgres API"},
                "daily_cloud_actuals": {"error": "optional"},
            },
        })
    _require_successful_lakebase_sync({
        "skipped": False,
        "ok": 1,
        "total": 2,
        "tables": {
            "daily_usage_summary": {"table": "daily_usage_summary", "rows": 10},
            "daily_cloud_actuals": {"error": "optional source missing"},
        },
    })


def test_verify_fails_when_lakebase_gold_is_empty(monkeypatch):
    class _Cur:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql):
            return None

        def fetchone(self):
            return (0,)

    class _Conn:
        def cursor(self):
            return _Cur()

    class _Pg:
        def __enter__(self):
            return _Conn()

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr("shared_setup_lib.pg_conn", lambda: _Pg())
    with pytest.raises(RuntimeError, match="no rows"):
        _verify_lakebase_has_gold()


def test_verify_fails_when_sp_lacks_catalog_access(monkeypatch):
    monkeypatch.setattr("shared_setup_lib._get_app_sp_identities", lambda: ("sp-uuid", "123"))
    monkeypatch.setattr("shared_setup_lib._warehouse_query", lambda *_a, **_k: [])
    with pytest.raises(RuntimeError, match="missing"):
        _verify_sp_can_read_gold("acme_catalog", "cost_obs")


def test_verify_passes_when_sp_has_required_privileges(monkeypatch):
    monkeypatch.setattr("shared_setup_lib._get_app_sp_identities", lambda: ("sp-uuid", "123"))

    def query(sql, **_k):
        if "catalog_privileges" in sql:
            return [["USE_CATALOG"]]
        if "schema_privileges" in sql:
            return [["USE_SCHEMA"]]
        assert "table_privileges" in sql and "table_name = 'daily_usage_summary'" in sql
        return [["SELECT"]]

    monkeypatch.setattr("shared_setup_lib._warehouse_query", query)
    _verify_sp_can_read_gold("acme_catalog", "cost_obs")


def test_verify_accepts_gold_owned_by_app_with_no_direct_table_grant(monkeypatch):
    monkeypatch.setattr("shared_setup_lib._get_app_sp_identities", lambda: ("sp-uuid", "123"))

    def query(sql, **_k):
        if "catalog_privileges" in sql:
            return [["USE CATALOG"]]
        if "schema_privileges" in sql:
            return [["USE SCHEMA"]]
        if "table_privileges" in sql:
            return []
        assert "table_owner" in sql
        return [["sp-uuid"]]

    monkeypatch.setattr("shared_setup_lib._warehouse_query", query)
    _verify_sp_can_read_gold("acme_catalog", "cost_obs")


@pytest.mark.parametrize("failure", [RuntimeError("no rows"), psycopg.errors.UndefinedTable("gone")])
def test_build_gold_reruns_when_marker_set_but_lakebase_missing(gold_env, monkeypatch, failure):
    monkeypatch.setenv("DEPLOYMENT_MODE", "fresh")
    monkeypatch.setattr("shared_setup_lib._is_step_done", lambda *_a, **_k: True)
    monkeypatch.setattr(
        "shared_setup_lib._verify_lakebase_has_gold",
        MagicMock(side_effect=failure),
    )
    seen = {}

    def create_mvs(**kwargs):
        seen["ran"] = True
        return {"daily_usage_summary": "created", "lakebase_sync": {"ok": 8, "total": 8}}

    build_gold(_create_mvs=create_mvs, _sync_all=lambda *_a, **_k: {"ok": 8, "total": 8})
    assert seen.get("ran") is True


def test_healthy_upgrade_marker_repairs_grants_without_rebuilding(gold_env, monkeypatch):
    monkeypatch.setenv("DEPLOYMENT_MODE", "migrate")
    monkeypatch.setattr("shared_setup_lib._is_step_done", lambda *_a, **_k: True)
    monkeypatch.setattr("shared_setup_lib._verify_lakebase_has_gold", lambda: None)
    repair = MagicMock()
    monkeypatch.setattr("shared_setup_lib._grant_built_gold_to_app", repair)
    never = MagicMock(side_effect=AssertionError("must not rebuild"))

    build_gold(_create_mvs=never, _sync_all=never)
    repair.assert_called_once_with("acme_catalog", "cost_obs")
    never.assert_not_called()


def test_grant_failure_does_not_mark_build_complete(gold_env, monkeypatch):
    mark = MagicMock()
    monkeypatch.setattr("shared_setup_lib._mark_step_done", mark)
    monkeypatch.setattr(
        "shared_setup_lib._grant_built_gold_to_app", MagicMock(side_effect=RuntimeError("grant denied"))
    )
    with pytest.raises(RuntimeError, match="grant denied"):
        build_gold(
            _create_mvs=lambda **_: {"lakebase_sync": {"ok": 8, "total": 8}},
            _sync_all=lambda *_a, **_k: pytest.fail("fresh build already synced"),
        )
    mark.assert_not_called()


def test_uc_bootstrap_only_grants_namespace_and_creation(monkeypatch):
    monkeypatch.setenv("COST_OBS_CATALOG", "acme_catalog")
    monkeypatch.setenv("COST_OBS_SCHEMA", "cost_obs")
    monkeypatch.setattr("shared_setup_lib._get_app_sp_uuid", lambda: "sp-uuid")
    seen = []
    monkeypatch.setattr("shared_setup_lib._warehouse_query", lambda sql, **_k: seen.append(sql) or [])
    _grant_app_sp_uc_privileges()
    assert seen == [
        "CREATE SCHEMA IF NOT EXISTS `acme_catalog`.`cost_obs`",
        "GRANT USE CATALOG ON CATALOG `acme_catalog` TO `sp-uuid`",
        "GRANT USE SCHEMA ON SCHEMA `acme_catalog`.`cost_obs` TO `sp-uuid`",
        "GRANT CREATE TABLE ON SCHEMA `acme_catalog`.`cost_obs` TO `sp-uuid`",
    ]


def test_bundle_grantee_is_bound_app_not_ambient_oauth_client(monkeypatch):
    monkeypatch.setenv("APP_NAME", "cost-obs-test")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "job-runner")
    workspace = MagicMock()
    workspace.api_client.do.return_value = {"service_principal_client_id": "app-sp"}
    workspace.service_principals.list.return_value = [SimpleNamespace(id=71)]
    monkeypatch.setattr("shared_setup_lib._get_workspace_client", lambda: workspace)

    assert _get_app_sp_identities() == ("app-sp", "71")
    workspace.api_client.do.assert_called_once_with("GET", "/api/2.0/apps/cost-obs-test")
    workspace.service_principals.list.assert_called_once_with(filter="applicationId eq app-sp")


def test_uc_gold_only_grants_present_named_tables_and_fallback_views(monkeypatch):
    seen = []

    def query(statement):
        seen.append(statement)
        if len(seen) == 1:
            return [
                ["daily_usage_summary", "MANAGED", "installer"],
                ["daily_query_stats", "MANAGED", "sp-uuid"],
                ["daily_usage_summary__unified", "VIEW", "installer"],
                ["app_workspace_filter", "MANAGED", "installer"],
                ["unrelated_customer_table", "MANAGED", "installer"],
            ]
        return []

    monkeypatch.setattr("shared_setup_lib._warehouse_query", query)
    _grant_warehouse_gold(
        "acme", "cost_obs", "sp-uuid", {"daily_usage_summary", "daily_query_stats", "optional_missing"}
    )
    assert "table_name IN (" in seen[0]
    assert "unrelated_customer_table" not in seen[0]
    assert seen[1:] == [
        "GRANT SELECT, MODIFY ON TABLE `acme`.`cost_obs`.`daily_usage_summary` TO `sp-uuid`",
        "GRANT SELECT ON VIEW `acme`.`cost_obs`.`daily_usage_summary__unified` TO `sp-uuid`",
        "GRANT SELECT, MODIFY ON TABLE `acme`.`cost_obs`.`app_workspace_filter` TO `sp-uuid`",
    ]


def test_post_build_grant_scope_uses_the_gold_registry(gold_env, monkeypatch):
    monkeypatch.setenv("COST_OBS_PG_GOLD_SCHEMA", "custom_gold")
    monkeypatch.setattr("shared_setup_lib._get_app_sp_identities", lambda: ("sp-uuid", "123"))
    warehouse_grants, lakebase_grants = MagicMock(), MagicMock()
    monkeypatch.setattr("shared_setup_lib._grant_warehouse_gold", warehouse_grants)
    monkeypatch.setattr("shared_setup_lib._grant_pg_objects_to_roles", lakebase_grants)

    _grant_built_gold_to_app("acme", "cost_obs")
    catalog, schema, role, uc_tables = warehouse_grants.call_args.args
    assert (catalog, schema, role) == ("acme", "cost_obs", "sp-uuid")
    assert {"daily_usage_summary", "dbsql_cost_per_query", "daily_dbsql_top"} <= uc_tables
    conn, schema, pg_tables, roles = lakebase_grants.call_args.args
    assert (conn, schema, roles) == (gold_env, "custom_gold", ["sp-uuid", "123"])
    assert {"daily_usage_summary", "daily_dbsql_top", "agg_sync_state_v2"} <= pg_tables
    assert "dbsql_cost_per_query" not in pg_tables


def _pg_sql_calls(cursor):
    return [s if isinstance(s, str) else s.as_string() for (s, *_), _ in cursor.execute.call_args_list]


def test_lakebase_gold_schema_grants_only_create_and_usage_for_app_role():
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    _grant_pg_schema_to_role(conn, "cost_obs_gold", "sp-uuid")
    assert _pg_sql_calls(cur) == ['GRANT USAGE, CREATE ON SCHEMA "cost_obs_gold" TO "sp-uuid"']


def test_lakebase_object_grants_use_only_managed_tables_and_their_sequences():
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchall.return_value = [
        ("table", "build_progress", "installer"),
        ("table", "app_config", "sp-uuid"),
        ("sequence", "build_progress_id_seq", "installer"),
    ]
    _grant_pg_objects_to_roles(conn, "app_state", _PG_STATE_TABLES, ["sp-uuid", "123"])
    args = cur.execute.call_args_list[0].args
    assert args[1] == ("app_state", sorted(_PG_STATE_TABLES), "app_state")
    assert "d.refobjsubid > 0" in args[0]
    assert _pg_sql_calls(cur)[1:] == [
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE "app_state"."build_progress" TO "sp-uuid", "123"',
        'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE "app_state"."app_config" TO "123"',
        'GRANT USAGE ON SEQUENCE "app_state"."build_progress_id_seq" TO "sp-uuid", "123"',
    ]


def test_lakebase_initial_migration_tables_match_the_grant_allowlist():
    assert _PG_STATE_TABLES == set(re.findall(
        r"^CREATE TABLE IF NOT EXISTS (\w+)", _INITIAL_SCHEMA_SQL.read_text(), re.MULTILINE,
    ))


def test_app_role_can_read_and_record_setup_state_without_a_public_grantee():
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    _grant_setup_state_to_role(conn, "sp-uuid")
    assert _pg_sql_calls(cur) == [
        'GRANT USAGE ON SCHEMA public TO "sp-uuid"',
        'GRANT SELECT, INSERT, UPDATE ON public.setup_state TO "sp-uuid"',
    ]
