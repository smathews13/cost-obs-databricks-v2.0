"""Only verified Databricks grantors can delegate app SP privileges during setup."""

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from databricks import sql as dbsql
from databricks.sdk.service.catalog import Privilege
from starlette.requests import Request

from backend import db, role_preflight
from backend.routers import setup


def _request(*, token="caller-token", email="admin@example.com"):
    headers = [(b"x-forwarded-email", email.encode())]
    if token:
        headers.append((b"x-forwarded-access-token", token.encode()))
    return Request({"type": "http", "headers": headers})


def _sdk_client(
    *, identity="admin@example.com", metastore_owner="meta-team", catalog_owner="catalog-team",
    schema_owner="schema-team", groups=(), grants=None,
):
    return SimpleNamespace(
        current_user=SimpleNamespace(me=Mock(return_value=SimpleNamespace(
            user_name=identity, groups=[SimpleNamespace(display=g) for g in groups],
        ))),
        metastores=SimpleNamespace(summary=Mock(return_value=SimpleNamespace(owner=metastore_owner))),
        catalogs=SimpleNamespace(get=Mock(return_value=SimpleNamespace(owner=catalog_owner))),
        schemas=SimpleNamespace(get=Mock(return_value=SimpleNamespace(owner=schema_owner))),
        grants=SimpleNamespace(get_effective=Mock(side_effect=lambda kind, _: SimpleNamespace(
            privilege_assignments=[SimpleNamespace(
                principal=identity, privileges=[
                    SimpleNamespace(privilege=p) for p in (grants or {}).get(kind, [])
                ],
            )],
        ))),
    )


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("DATABRICKS_HOST", "https://workspace.example.com/")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/wh-1")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "app-sp")
    monkeypatch.setattr(setup, "get_catalog_schema", lambda: ("cat", "sch"))
    monkeypatch.setattr(db, "execute_query", Mock(side_effect=AssertionError("SP fallback")))
    monkeypatch.setattr(setup, "get_workspace_client", Mock(side_effect=AssertionError("SP fallback")))


@pytest.mark.parametrize("reason", ["missing_token", "lookup_failed", "mismatched_email", "workspace_admin_only"])
def test_system_grants_fail_closed_with_actionable_sql(monkeypatch, configured, reason):
    sdk = _sdk_client(groups=("admins",), metastore_owner=None)
    if reason == "lookup_failed":
        sdk.metastores.summary.side_effect = RuntimeError("scope missing")
    if reason == "workspace_admin_only":
        sdk.metastores.summary.return_value.owner = "not-the-caller"
    monkeypatch.setattr(role_preflight, "_user_client", Mock(return_value=sdk))
    connect = Mock(side_effect=AssertionError("must not connect"))
    monkeypatch.setattr(dbsql, "connect", connect)
    out = asyncio.run(setup.grant_sp_system_access(_request(
        token="" if reason == "missing_token" else "caller-token",
        email="other@example.com" if reason == "mismatched_email" else "admin@example.com",
    )))
    assert not out["ok"] and not out["role_preflight"]["allowed"] and out["applied"] == 0
    assert "metastore admin" in out["message"]
    assert "GRANT SELECT ON TABLE `system`.`access`.`audit` TO `app-sp`;" in out["grants_sql"]
    connect.assert_not_called()
    if reason == "missing_token":
        role_preflight._user_client.assert_not_called()


def test_untrusted_raw_and_ambient_tokens_are_not_used_for_grants(monkeypatch, configured):
    monkeypatch.setattr(setup.route_policy, "identity_is_trusted", lambda: False)
    user_client = Mock(side_effect=AssertionError("must not inspect unverified token"))
    monkeypatch.setattr(role_preflight, "_user_client", user_client)
    connect = Mock(side_effect=AssertionError("must not connect"))
    monkeypatch.setattr(dbsql, "connect", connect)
    ctx = db._user_token.set("ambient-admin-token")
    try:
        out = asyncio.run(setup.grant_catalog_access(_request()))
    finally:
        db._user_token.reset(ctx)
    assert out.status_code == 412 and b"catalog_grant_authority" in out.body
    user_client.assert_not_called()
    connect.assert_not_called()


def _capture_grants(monkeypatch, side_effect=None):
    conn = MagicMock()
    conn.__enter__.return_value = conn
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.execute.side_effect = side_effect
    connect = Mock(return_value=conn)
    monkeypatch.setattr(dbsql, "connect", connect)
    return connect, cursor


def test_system_grant_uses_metastore_admin_token_including_audit(monkeypatch, configured):
    monkeypatch.setattr(role_preflight, "_user_client", Mock(return_value=_sdk_client(groups=("meta-team",))))
    connect, cursor = _capture_grants(monkeypatch)
    out = asyncio.run(setup.grant_sp_system_access(_request()))
    assert out["ok"] and out["applied"] == len(setup.SYSTEM_TABLE_GRANTS)
    connect.assert_called_once_with(
        server_hostname="workspace.example.com", http_path="/sql/1.0/warehouses/wh-1",
        access_token="caller-token", enable_telemetry=False,
    )
    ran = [c.args[0] for c in cursor.execute.call_args_list]
    assert "GRANT SELECT ON TABLE `system`.`access`.`audit` TO `app-sp`" in ran
    assert not any("CREATE" in stmt or "MANAGE" in stmt for stmt in ran)


@pytest.mark.parametrize("scope, groups, outcome", [
    ("catalog", ("catalog-team",), 1),
    ("catalog", ("schema-team",), 0),
    ("schema", ("schema-team",), 2),
])
def test_catalog_and_schema_grant_authority_are_separate(monkeypatch, configured, scope, groups, outcome):
    monkeypatch.setattr(role_preflight, "_user_client", Mock(return_value=_sdk_client(groups=groups)))
    connect, cursor = _capture_grants(monkeypatch)
    out = asyncio.run(setup.grant_catalog_access(_request(), scope=scope))
    assert cursor.execute.call_count == outcome
    if not outcome:
        assert out.status_code == 412
        connect.assert_not_called()
        return
    assert out["ok"]
    expect_securable = "ON CATALOG `cat`" if scope == "catalog" else "ON SCHEMA `cat`.`sch`"
    for grant in cursor.execute.call_args_list:
        assert expect_securable in grant.args[0] and grant.args[0].endswith("TO `app-sp`")
        assert not any(priv in grant.args[0] for priv in ("MANAGE", "MODIFY", "SELECT", "CREATE SCHEMA"))


@pytest.mark.parametrize("catalog_privileges, expected", [
    ([Privilege.ALL_PRIVILEGES], False),
    ([Privilege.MANAGE], True),
])
def test_manage_is_not_implied_by_all_privileges(catalog_privileges, expected):
    result = role_preflight.preflight(
        "caller-token", "cat", "sch", client=_sdk_client(grants={"CATALOG": catalog_privileges}),
    )
    assert result["actions"]["grant-catalog-access"]["allowed"] is expected
    assert not result["actions"]["grant-sp-system-access"]["allowed"]


@pytest.mark.parametrize("catalog_privileges, expected", [([], False), ([Privilege.USE_CATALOG], True)])
def test_schema_manage_requires_parent_use_catalog(catalog_privileges, expected):
    result = role_preflight.preflight(
        "caller-token", "cat", "sch",
        client=_sdk_client(grants={"CATALOG": catalog_privileges, "SCHEMA": [Privilege.MANAGE]}),
    )
    assert result["actions"]["grant-schema-access"]["allowed"] is expected
    assert not role_preflight.evaluate("unexpected-action", result["roles"])["allowed"]


@pytest.mark.parametrize("during", ["connect", "execute"])
def test_delegated_sql_scope_failure_never_falls_back(monkeypatch, configured, during):
    monkeypatch.setattr(role_preflight, "_user_client", Mock(return_value=_sdk_client(groups=("catalog-team",))))
    connect, cursor = _capture_grants(monkeypatch)
    target = connect if during == "connect" else cursor.execute
    target.side_effect = RuntimeError("OAuth scope missing for caller-token")
    out = asyncio.run(setup.grant_catalog_access(_request()))
    assert not out["ok"] and out["obo_scope_missing"]
    assert out["applied"] == 0 and out["failed"] == 1
    assert "caller-token" not in str(out)
    assert out["sql"].count("TO `app-sp`;") == 1
    assert connect.call_count == 1
    db.execute_query.assert_not_called()
    setup.get_workspace_client.assert_not_called()


def test_partial_grants_report_only_unapplied_sql(monkeypatch, configured):
    monkeypatch.setattr(role_preflight, "_user_client", Mock(return_value=_sdk_client(groups=("schema-team",))))
    _, cursor = _capture_grants(monkeypatch, [None, RuntimeError("PERMISSION_DENIED")])
    out = asyncio.run(setup.grant_catalog_access(_request(), scope="schema"))
    assert not out["ok"] and out["applied"] == 1 and out["failed"] == 1
    assert out["sql"] == "GRANT CREATE TABLE ON SCHEMA `cat`.`sch` TO `app-sp`;"
    assert cursor.execute.call_count == 2


def test_created_tables_lists_gold_and_config_tables(monkeypatch):
    import asyncio
    monkeypatch.setattr(setup, "get_catalog_schema", lambda: ("cat", "sch"))
    monkeypatch.setattr(
        setup, "check_materialized_views_exist",
        lambda catalog, schema, names, raise_on_failure=False: {n: n != "daily_sku_breakdown" for n in names},
    )
    out = asyncio.run(setup.get_created_tables())
    assert (out["catalog"], out["schema"]) == ("cat", "sch")
    by_name = {t["name"]: t["exists"] for t in out["tables"]}
    assert by_name["daily_sku_breakdown"] is False
    assert by_name["daily_usage_summary"] is True
    assert by_name["app_workspace_filter"] is True


def test_pregranted_sp_bootstrap_creates_resources_without_grants(monkeypatch, configured):
    sp = SimpleNamespace(
        catalogs=SimpleNamespace(get=Mock(side_effect=RuntimeError("CATALOG_NOT_FOUND")), create=Mock()),
        schemas=SimpleNamespace(get=Mock(return_value=object()), create=Mock()),
    )
    monkeypatch.setattr(setup, "get_workspace_client", Mock(return_value=sp))
    monkeypatch.setattr(dbsql, "connect", Mock(side_effect=AssertionError("must not grant")))
    assert asyncio.run(setup.ensure_catalog())["ok"]
    assert asyncio.run(setup.ensure_schema())["ok"]
    sp.catalogs.create.assert_called_once_with(name="cat")
    sp.schemas.create.assert_not_called()
    dbsql.connect.assert_not_called()


def test_table_results_skip_build_steps_and_metadata():
    out = setup._table_results({
        "catalog": "ok", "schema": "exists", "__mv_timings__": {"x": 1}, "__note": "n",
        "daily_usage_summary": "refreshed", "daily_sku_breakdown": "created",
    })
    assert out == {"daily_usage_summary": "refreshed", "daily_sku_breakdown": "created"}


def test_sp_cannot_create_catalog_without_existing_privileges(monkeypatch, configured):
    sp = SimpleNamespace(catalogs=SimpleNamespace(
        get=Mock(side_effect=RuntimeError("CATALOG_NOT_FOUND")),
        create=Mock(side_effect=RuntimeError("PERMISSION_DENIED: CREATE CATALOG required")),
    ))
    monkeypatch.setattr(setup, "get_workspace_client", Mock(return_value=sp))
    monkeypatch.setattr(dbsql, "connect", Mock(side_effect=AssertionError("must not grant")))
    out = asyncio.run(setup.ensure_catalog())
    assert not out["ok"] and "ask someone with CREATE CATALOG" in out["message"]
    assert "GRANT CREATE CATALOG" not in out["grants_sql"]
    assert "TO `app-sp`" in out["grants_sql"]
    dbsql.connect.assert_not_called()


def test_readiness_fix_does_not_grant_writes_to_external_sources():
    sql = setup._build_fix_sql("regional-source.billing.usage", "app-sp")
    assert "SELECT ON TABLE `regional-source`.billing.usage" in sql
    assert "MODIFY" not in sql and "CREATE" not in sql


@pytest.mark.parametrize("setup_complete", [False, True])
def test_startup_checks_permissions_without_changing_them(monkeypatch, tmp_path, setup_complete):
    from backend import app as app_module
    from backend import deployment_path
    from backend.routers import permissions, settings

    check = Mock()
    monkeypatch.setattr(permissions, "_check_permissions_sync", check)
    monkeypatch.setattr(app_module, "setup_and_check_warehouse", Mock())
    monkeypatch.setattr(app_module, "setup_materialized_views", Mock())
    monkeypatch.setattr(deployment_path, "resolve", Mock(return_value={"path": "bundle", "supported": True}))
    monkeypatch.setattr(setup, "SETUP_DONE_FILE", str(tmp_path / "not-present"))
    monkeypatch.setattr(db, "read_dbfs_setup_complete", Mock(return_value=setup_complete))
    monkeypatch.setattr(db, "persist_env_catalog_schema", Mock())
    monkeypatch.setattr(settings, "scrub_legacy_connection_files", Mock(return_value={
        "files_rewritten": 0, "files_deleted": 0,
    }))
    monkeypatch.setattr(settings, "restore_refresh_log_from_delta", Mock())
    monkeypatch.setattr(settings, "_prewarm_tables_cache", Mock())
    monkeypatch.setattr(setup, "restore_workspace_filter_from_delta", Mock())
    client = Mock()
    client.current_user.me.return_value.user_name = "existing-owner"
    client.metastores.current.return_value.metastore_id = "test-metastore"
    monkeypatch.setattr(db, "get_workspace_client", Mock(return_value=client))
    sql = Mock()
    monkeypatch.setattr(db, "execute_query", sql)

    app_module.startup_tasks()

    check.assert_called_once_with()
    client.system_schemas.enable.assert_not_called()
    client.permissions.update.assert_not_called()
    sql.assert_not_called()


def test_catalog_preflight_denial_is_not_ready(monkeypatch, configured):
    sp = SimpleNamespace(catalogs=SimpleNamespace(
        get=Mock(side_effect=RuntimeError("PERMISSION_DENIED: USE CATALOG required")),
    ))
    monkeypatch.setattr(setup, "get_workspace_client", Mock(return_value=sp))
    out = asyncio.run(setup.preflight_catalog_endpoint(_request()))
    assert out["status"] == "catalog_check_failed" and not out["ok"]
    assert "GRANT USE CATALOG ON CATALOG `cat` TO `app-sp`;" in out["grants_sql"]


def test_table_build_runs_as_sp_even_with_an_ambient_caller(monkeypatch, configured):
    def build(*args, **kwargs):
        assert db._user_token.get() == ""
        return {"catalog": "ok", "schema": "created"}

    monkeypatch.setattr(setup, "_persist_task_state", lambda: None)
    monkeypatch.setattr(setup, "_create_task_state", {
        "status": "running", "table_progress": {}, "table_errors": {},
    })
    monkeypatch.setattr(setup, "create_materialized_views", build)
    monkeypatch.setattr(setup, "_verify_built_objects_as_sp", lambda *a: {"ok": True})
    for fn in ("_ensure_permissions_table", "_ensure_refresh_log_table", "_ensure_schedule_table",
               "_ensure_workspace_filter_table"):
        monkeypatch.setattr(f"backend.routers.settings.{fn}", Mock())
    monkeypatch.setattr(db, "_ensure_response_cache_table", Mock())
    connect = Mock(side_effect=AssertionError("must not connect as caller"))
    monkeypatch.setattr(dbsql, "connect", connect)
    ctx = db._user_token.set("ambient-caller")
    try:
        setup._create_tables_task("cat", "sch", user_token="legacy-caller")
        assert db._user_token.get() == "ambient-caller"
    finally:
        db._user_token.reset(ctx)
    assert setup._create_task_state["status"] == "done"
    connect.assert_not_called()


def test_created_tables_reports_a_failed_listing(monkeypatch):
    import asyncio

    import pytest
    from fastapi import HTTPException

    def _fail(catalog, schema, names, raise_on_failure):
        assert raise_on_failure
        raise RuntimeError("could not list tables in cat.sch: PERMISSION_DENIED")
    monkeypatch.setattr(setup, "get_catalog_schema", lambda: ("cat", "sch"))
    monkeypatch.setattr(setup, "check_materialized_views_exist", _fail)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(setup.get_created_tables())
    assert exc.value.status_code == 503 and "PERMISSION_DENIED" in exc.value.detail


def test_verification_skips_tables_the_build_skipped(monkeypatch):
    probed = []

    def _probe(sql):
        probed.append(sql)
        if "daily_cloud_actuals" in sql:
            raise RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] daily_cloud_actuals")
    monkeypatch.setattr(setup, "_execute_as_sp", _probe)
    out = setup._verify_built_objects_as_sp("cat", "sch", frozenset({"daily_cloud_actuals"}))
    assert out["ok"] and not any("daily_cloud_actuals" in q for q in probed)
    assert not setup._verify_built_objects_as_sp("cat", "sch")["ok"]
