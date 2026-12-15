import asyncio

import pytest
from fastapi import HTTPException

from backend import db
from backend import workspace_filter as wf


def _pool(monkeypatch, ids):
    monkeypatch.setattr(wf, "get_configured_workspace_ids", lambda: list(ids))


def test_requested_workspaces_are_narrowed_to_the_saved_pool(monkeypatch):
    _pool(monkeypatch, ["111", "222"])
    clause = wf.build_ws_filter_clause(id_list=["222", "999"])
    assert clause == "AND CAST(u.workspace_id AS STRING) IN ('222')"


def test_requesting_only_out_of_pool_workspaces_returns_nothing(monkeypatch):
    _pool(monkeypatch, ["111"])
    assert wf.build_ws_filter_clause(id_list=["999"]) == "AND 1 = 0"
    assert wf.build_ws_filter_clause(single_id="999") == "AND 1 = 0"


def test_unsafe_or_empty_requests_fall_back_to_the_pool_not_everything(monkeypatch):
    _pool(monkeypatch, ["111"])
    expected = "AND CAST(u.workspace_id AS STRING) IN ('111')"
    assert wf.build_ws_filter_clause(id_list=["'; DROP TABLE x; --"]) == expected
    assert wf.build_ws_filter_clause(id_list=[]) == expected


def test_without_a_pool_requests_pick_any_workspace(monkeypatch):
    _pool(monkeypatch, [])
    assert (
        wf.build_ws_filter_clause(id_list=["999"])
        == "AND CAST(u.workspace_id AS STRING) IN ('999')"
    )
    assert wf.build_ws_filter_clause(id_list=[]) == ""


def test_ai_gateway_requests_cannot_widen_the_saved_pool(monkeypatch):
    from backend.routers import ai_gateway

    _pool(monkeypatch, ["111"])
    sql, params = ai_gateway._apply_workspace_filter("WHERE x {workspace_filter}", ["111", "999"])
    assert params == {"ws_0": "111"}
    sql, params = ai_gateway._apply_workspace_filter("WHERE x {workspace_filter}", ["999"])
    assert "AND 1 = 0" in sql and params == {}


def test_kpi_total_workspaces_counts_only_the_scope(monkeypatch):
    _pool(monkeypatch, ["111", "222"])
    assert wf.scoped_workspace_ids(None) == ["111", "222"]
    assert wf.scoped_workspace_ids(["222", "999"]) == ["222"]
    _pool(monkeypatch, [])
    assert wf.scoped_workspace_ids(None) is None


def test_filter_is_applied_to_every_branch_of_a_union_query():
    sql = "SELECT 1 FROM a u WHERE x AND u.usage_quantity > 0 UNION ALL SELECT 2 FROM b u WHERE y AND u.usage_quantity > 0"
    out = wf.inject_ws_filter(sql, "AND CAST(u.workspace_id AS STRING) IN ('111')")
    assert out.count("IN ('111')") == 2


def test_dashboard_worker_and_its_parallel_queries_keep_the_cache_scope(monkeypatch):
    pool = ["111"]
    monkeypatch.setattr(wf, "_load_configured_workspace_ids", lambda: list(pool))
    policy_token = wf._request_policy.set({})
    source_token = db.set_source_labels(["shared-region"])
    auth_token = db._user_token.set("unused-test-token")
    try:
        db.bundle_cache_key("sql", "start", "end", None)
        scope = db.capture_dashboard_scope()
    finally:
        wf._request_policy.reset(policy_token)
        db.reset_source_labels(source_token)
        db._user_token.reset(auth_token)
    pool[:] = ["222"]

    def query():
        return [{
            "scope": wf.build_ws_filter_clause(),
            "sources": db.selected_source_labels(),
            "has_user_token": bool(db._user_token.get()),
        }]

    result = scope.run(db.execute_queries_parallel, [("one", query), ("two", query)])
    expected = [{
        "scope": "AND CAST(u.workspace_id AS STRING) IN ('111')",
        "sources": ["shared-region"],
        "has_user_token": False,
    }]
    assert result == {"one": expected, "two": expected}


@pytest.mark.asyncio
async def test_cached_explicit_selection_cannot_outlive_a_workspace_restriction(monkeypatch):
    from backend.app import UserAuthMiddleware

    pool = ["111", "222"]
    monkeypatch.setattr(wf, "_load_configured_workspace_ids", lambda: list(pool))
    cache = {}

    async def resolve(_scope, _receive, _send):
        key = db.bundle_cache_key("costs", "start", "end", ["222"])
        if not cache:
            pool[:] = ["111"]  # Admin save between this request's key and SQL.
        if key not in cache:
            cache[key] = await asyncio.to_thread(wf.build_ws_filter_clause, id_list=["222"])

    handle = UserAuthMiddleware(resolve)
    await handle({"type": "http"}, None, None)
    await handle({"type": "http"}, None, None)
    assert list(cache.values()) == ["AND CAST(u.workspace_id AS STRING) IN ('222')", "AND 1 = 0"]


def test_fresh_install_restores_scope_before_serving_reports(monkeypatch, tmp_path):
    from backend.routers import setup

    monkeypatch.setenv("DATABRICKS_APP_NAME", "cost-test")
    monkeypatch.delenv("COST_OBS_DEPLOYMENT_MODE", raising=False)
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)
    monkeypatch.setattr(setup, "SETTINGS_DIR", str(tmp_path))
    path = tmp_path / "workspace_filter.json"
    monkeypatch.setattr(wf, "_SETTINGS_FILE", str(path))
    monkeypatch.setattr(setup, "_read_saved_workspace_ids", lambda *, strict: ["111"] if strict else [])
    assert wf.build_ws_filter_clause(id_list=["999"]) == "AND 1 = 0"
    path.write_text('{"workspace_ids": ["bad id"]}')
    with pytest.raises(HTTPException) as error:
        wf.get_configured_workspace_ids()
    assert error.value.status_code == 503


def test_upgrade_enforces_migrated_workspace_policy(monkeypatch, tmp_path):
    monkeypatch.setenv("COST_OBS_DEPLOYMENT_MODE", "migrate")
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)
    path = tmp_path / "workspace_filter.json"
    path.write_text('{"workspace_ids": []}')
    monkeypatch.setattr(wf, "_SETTINGS_FILE", str(path))

    def load(key, *, raise_on_error=False):
        assert key == "workspace_filter" and raise_on_error
        return {"workspace_ids": ["111"]}

    monkeypatch.setattr(db, "lb_get_config", load)
    assert wf.build_ws_filter_clause(id_list=["999"]) == "AND 1 = 0"
    assert wf.build_ws_filter_clause() == "AND CAST(u.workspace_id AS STRING) IN ('111')"


@pytest.mark.parametrize("old_value", [None, {}])
def test_upgrade_reads_v1_policy_if_old_migration_did_not_preserve_it(monkeypatch, old_value):
    from backend.routers import setup

    monkeypatch.setenv("COST_OBS_DEPLOYMENT_MODE", "migrate")
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)
    monkeypatch.setattr(db, "lb_get_config", lambda *_, **_kw: old_value)
    monkeypatch.setattr(setup, "_read_legacy_workspace_policy", lambda: {"workspace_ids": ["111"]})
    assert wf.build_ws_filter_clause(id_list=["999"]) == "AND 1 = 0"
    assert wf.build_ws_filter_clause() == "AND CAST(u.workspace_id AS STRING) IN ('111')"


def test_upgrade_does_not_read_an_unrestricted_scope_when_lakebase_fails(monkeypatch):
    monkeypatch.setenv("COST_OBS_DEPLOYMENT_MODE", "migrate")
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("Lakebase unavailable")

    monkeypatch.setattr(db, "lb_get_config", unavailable)
    with pytest.raises(HTTPException) as exc:
        wf.build_ws_filter_clause()
    assert exc.value.status_code == 503
