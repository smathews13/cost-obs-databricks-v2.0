import asyncio
import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

import pytest

from backend import db
from backend.routers import ai_gateway, dbsql_base


def test_lakebase_failure_trips_cooldown_instead_of_waiting_each_request(monkeypatch):
    calls = []

    class _Pool:
        def getconn(self, timeout=None):
            calls.append(timeout)
            raise TimeoutError("couldn't get a connection")

    monkeypatch.setattr(db, "_get_lakebase_pool", lambda: _Pool())
    monkeypatch.setattr(db, "_lakebase_down_until", 0.0)
    with pytest.raises(RuntimeError):
        with db.get_pg_conn():
            pass
    assert calls == [db._LAKEBASE_GETCONN_TIMEOUT_S]
    assert db.lakebase_available() is False
    with pytest.raises(RuntimeError, match="recent connection failure"):
        with db.get_pg_conn():
            pass
    assert len(calls) == 1
    monkeypatch.setattr(db, "_lakebase_down_until", time.monotonic() - 1)
    assert db.lakebase_available() is True


def test_ws_ids_accepts_ui_csv_and_drops_unsafe(monkeypatch):
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)
    monkeypatch.setattr("backend.workspace_filter.get_configured_workspace_ids", lambda: [])
    assert ai_gateway._ws_ids("222,111", None) == ["111", "222"]
    assert ai_gateway._ws_ids("1'; DROP TABLE x--", ["333"]) == ["333"]
    assert ai_gateway._ws_ids(None, None) is None


def test_workspace_filter_binds_strings_not_ints():
    sql, params = ai_gateway._apply_workspace_filter("WHERE 1=1 {workspace_filter}", ["abc-123"])
    assert "CAST(workspace_id AS STRING) IN (:ws_0)" in sql
    assert params == {"ws_0": "abc-123"}


def test_billing_sums_across_workspaces_and_splits_by_tokens():
    billing = ai_gateway._billing_by_date([
        {"usage_date": "2026-10-01", "estimated_cost_usd": 6},
        {"usage_date": "2026-10-01", "estimated_cost_usd": 4},
    ])
    assert billing == {"2026-10-01": 10.0}
    rows = ai_gateway._annotate_costs([
        {"usage_date": "2026-10-01", "model_name": "a", "total_tokens": 300},
        {"usage_date": "2026-10-01", "model_name": "b", "total_tokens": 100},
    ], billing)
    assert [r["estimated_cost_usd"] for r in rows] == [7.5, 2.5]


def test_inventory_timeout_returns_empty_shape(monkeypatch):
    from backend import unity_gateway as ug
    monkeypatch.setattr(ug, "INVENTORY_TIMEOUT_S", 0.05)
    ug._inventory_cache.clear()
    out = ug.cached_inventory("slow", lambda: time.sleep(0.5) or {"available": True}, {"spaces": []})
    assert out["available"] is False and out["spaces"] == []


def test_genie_conversation_count_pages_through(monkeypatch):
    from backend import unity_gateway as ug
    pages = {None: (["c"] * 100, "t1"), "t1": (["c"] * 42, None)}

    def list_conversations(space_id, page_size, include_all, page_token=None):
        convs, nxt = pages[page_token]
        return SimpleNamespace(conversations=convs, next_page_token=nxt)

    genie = SimpleNamespace(
        list_spaces=lambda page_size: SimpleNamespace(spaces=[]),
        list_conversations=list_conversations,
    )
    monkeypatch.setattr(ug, "get_workspace_client", lambda: SimpleNamespace(genie=genie))
    out = ug.list_genie_space_inventory("space-1")
    assert out["configured_conversation_count"] == 142
    assert out["configured_conversation_count_capped"] is False


def test_idle_time_gold_row_without_name_falls_back_to_id(monkeypatch):
    import asyncio

    from backend import lakebase_read
    from backend.routers import warehouse_health as wh

    row = {"warehouse_id": "abc123", "warehouse_name": None, "warehouse_type": "CLASSIC",
           "total_running_minutes": 120, "idle_minutes": 60, "total_spend": 5,
           "estimated_idle_spend": None}
    monkeypatch.setattr(wh, "_warehouse_scope_blocked", lambda: False)
    monkeypatch.setattr(wh, "_idle_time_cache", None)
    monkeypatch.setattr(lakebase_read, "gold_read", lambda *a, **k: [row])
    monkeypatch.setattr(lakebase_read, "warehouse_view_fallback", lambda: False)
    # No dates: the default-date path used to import missing backend.db helpers and 500.
    out = asyncio.run(wh.get_warehouse_idle_time(None, None, None))
    [w] = out["warehouses"]
    assert w["warehouse_name"] == "abc123"
    assert w["idle_pct"] == 50.0
    assert w["estimated_idle_spend"] is None

    row.update(warehouse_id=None)
    monkeypatch.setattr(wh, "_idle_time_cache", None)
    out = asyncio.run(wh.get_warehouse_idle_time("2026-10-01", "2026-10-07", None))
    assert out["warehouses"][0]["warehouse_name"] == "Unattributed"


def test_dbsql_status_falls_back_to_warehouse_when_lakebase_rollup_is_missing(
    monkeypatch,
):
    from backend import lakebase_read

    monkeypatch.setattr(lakebase_read, "warehouse_view_fallback", lambda: False)
    monkeypatch.setattr(
        "backend.db.lakebase_query",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError('relation "daily_dbsql_source" does not exist')
        ),
    )
    monkeypatch.setattr(
        dbsql_base,
        "execute_query",
        lambda query, *_args, **_kwargs: (
            [{"table_name": "dbsql_cost_per_query"}]
            if "information_schema.tables" in query
            else [{
                "earliest_date": "2026-11-01",
                "latest_date": "2026-12-01",
                "total_rows": 1,
            }]
        ),
    )

    router = dbsql_base.create_dbsql_router("dbsql_cost_per_query")
    endpoint = next(route.endpoint for route in router.routes if route.path == "/status")
    result = asyncio.run(endpoint())

    assert result["mv_available"] is True
    assert result["table"] == "dbsql_cost_per_query"


def test_ai_gateway_uses_configured_table_when_lakebase_gold_is_empty(monkeypatch):
    from backend import lakebase_read

    monkeypatch.setenv("AI_GATEWAY_USAGE_TABLE", "system.ai_gateway.usage")
    monkeypatch.setattr(ai_gateway, "delta_cache_get", lambda *_args: None)
    monkeypatch.setattr(ai_gateway, "delta_cache_put", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ai_gateway, "_render_usage_sql", lambda *_args: "SELECT 1")
    monkeypatch.setattr(lakebase_read, "gold_read", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        ai_gateway,
        "execute_queries_parallel",
        lambda *_args, **_kwargs: {
            "summary": [{
                "total_requests": 7,
                "success_count": 7,
                "error_count": 0,
            }],
            "by_model": [],
            "by_route": [],
            "by_user": [],
            "timeseries": [],
            "billing": [],
        },
    )
    monkeypatch.setattr(
        "backend.unity_gateway.list_unity_gateway_inventory",
        lambda: {"available": True, "model_services": [], "mcp_services": []},
    )

    result = ai_gateway.get_ai_gateway_dashboard_bundle(
        start_date="2026-11-01",
        end_date="2026-12-01",
        workspace_ids=None,
        workspace_id=None,
    )

    assert result["configured"] is True
    assert result["summary"]["total_requests"] == 7


@pytest.mark.parametrize(
    ("error_code", "reason"),
    [
        ("DATATYPE_MISMATCH.CAST_WITHOUT_SUGGESTION", "usage_schema_mismatch"),
        ("INSUFFICIENT_PERMISSIONS", "usage_permission_denied"),
        ("TABLE_OR_VIEW_NOT_FOUND", "usage_source_not_found"),
        ("UNEXPECTED", "usage_query_failed"),
    ],
)
def test_ai_gateway_status_explains_failure_without_raw_sql(monkeypatch, error_code, reason):
    def broken_query(*_args, **_kwargs):
        raise RuntimeError(f"[{error_code}] SELECT private_internal_column")

    monkeypatch.setenv("AI_GATEWAY_USAGE_TABLE", "system.ai_gateway.usage")
    monkeypatch.setattr(ai_gateway, "_render_usage_sql", lambda *_args: "SELECT 1")
    monkeypatch.setattr(ai_gateway, "execute_query", broken_query)
    result = asyncio.run(ai_gateway.get_ai_gateway_status())

    assert result["configured"] is True
    assert result["accessible"] is False
    assert result["error"] == reason
    assert "private_internal_column" not in str(result)


def test_ai_gateway_failed_query_is_not_cached_as_zero(monkeypatch):
    from backend import lakebase_read

    writes = []
    fail = True

    def query(*_args, **_kwargs):
        if fail:
            raise RuntimeError("[DATATYPE_MISMATCH] changed upstream schema")
        return []

    monkeypatch.setenv("AI_GATEWAY_USAGE_TABLE", "system.ai_gateway.usage")
    monkeypatch.setattr(ai_gateway, "delta_cache_get", lambda *_args: None)
    monkeypatch.setattr(ai_gateway, "delta_cache_put", lambda *args, **_kwargs: writes.append(args))
    monkeypatch.setattr(ai_gateway, "_render_usage_sql", lambda *_args: "SELECT 1")
    monkeypatch.setattr(lakebase_read, "gold_read", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(ai_gateway, "execute_query", query)
    monkeypatch.setattr(
        "backend.unity_gateway.list_unity_gateway_inventory",
        lambda: {"available": True, "model_services": [], "mcp_services": []},
    )
    params = dict(start_date="2026-11-01", end_date="2026-12-01", workspace_ids=None, workspace_id=None)
    broken = ai_gateway.get_ai_gateway_dashboard_bundle(**params)

    assert broken["available"] is False
    assert broken["reason"] == "usage_schema_mismatch"
    assert "summary" not in broken
    assert broken["inventory"]["available"] is True
    assert not writes

    fail = False
    recovered = ai_gateway.get_ai_gateway_dashboard_bundle(**params)
    assert recovered["summary"]["total_requests"] == 0
    assert len(writes) == 1


@pytest.mark.parametrize("query_name", ["summary", "by_source"])
def test_warehouse_sql_average_uses_the_same_query_count_as_gold(query_name):
    template = dbsql_base._build_queries("raw_queries")[query_name]
    query = template.format(catalog="unused", schema="unused").replace(
        "`unused`.`unused`.`raw_queries`", "raw_queries"
    )
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE raw_queries (start_time TEXT, query_source_type TEXT, "
            "query_attributed_dollars_estimation REAL, query_attributed_dbus_estimation REAL, "
            "duration_seconds REAL, executed_by TEXT, warehouse_id TEXT)"
        )
        conn.executemany(
            "INSERT INTO raw_queries VALUES ('2026-12-01', 'SQL', ?, 1, 1, 'user', 'warehouse')",
            [(6.0,), (None,)],
        )
        row = conn.execute(query, {"start_date": "2026-12-01", "end_date": "2026-12-01"}).fetchone()

    assert row["total_spend"] == 6
    assert row["avg_cost_per_query"] == 3
