"""A workspace scope must not break the warehouse gold fallback.

Callers build one workspace clause for both the live system-table SQL (usage
aliased `u`) and the gold read. The gold `daily_*` tables have no alias, so with
COST_OBS_WORKSPACES set the gold fallback failed with UNRESOLVED_COLUMN on
`u`.`workspace_id`.
"""
import pytest

import backend.db as db
from backend import lakebase_read
from backend import workspace_filter as wf


@pytest.fixture
def scoped(monkeypatch):
    monkeypatch.setenv("COST_OBS_WORKSPACES", "1111,2222")
    monkeypatch.setenv("COST_OBS_LAKEBASE_READ", "off")
    monkeypatch.setattr(db, "get_catalog_schema", lambda: ("cat", "sch"))
    monkeypatch.setattr(db, "source_label_filter_clause", lambda sql: "")
    monkeypatch.setattr(db, "apply_mv_overrides", lambda sql, cat, sch: sql)
    captured = []
    monkeypatch.setattr(db, "execute_query", lambda sql, params=None, **kw: captured.append(sql) or [{"n": 1}])
    return captured


def test_gold_ws_filter_drops_the_live_alias():
    assert lakebase_read.gold_ws_filter("AND CAST(u.workspace_id AS STRING) IN ('1')") == (
        "AND CAST(workspace_id AS STRING) IN ('1')"
    )
    assert lakebase_read.gold_ws_filter("AND CAST(workspace_id AS STRING) IN ('1')") == (
        "AND CAST(workspace_id AS STRING) IN ('1')"
    )
    assert lakebase_read.gold_ws_filter("") == ""
    assert lakebase_read.gold_ws_filter("AND 1 = 0") == "AND 1 = 0"


def test_gold_read_fallback_with_a_scoped_live_clause(scoped):
    live_clause = wf.build_ws_filter_clause()  # default column: u.workspace_id
    assert "u.workspace_id" in live_clause
    rows = lakebase_read.gold_read("users_summary", "SELECT 1", {"start_date": "a", "end_date": "b"}, live_clause)
    assert rows == [{"n": 1}]
    (sql,) = scoped
    assert "u.workspace_id" not in sql
    assert "CAST(workspace_id AS STRING) IN ('1111', '2222')" in sql


def test_aiml_gold_fallback_with_a_scoped_live_clause(scoped, monkeypatch):
    from backend.materialized_views_extra import AIML_GOLD_SQL
    from backend.routers import aiml

    name = next(iter(AIML_GOLD_SQL))
    # aiml binds these at import time; patch its references too.
    monkeypatch.setattr(aiml, "execute_query", db.execute_query, raising=False)
    monkeypatch.setattr(aiml, "source_label_filter_clause", db.source_label_filter_clause, raising=False)
    live_clause = wf.build_ws_filter_clause()
    aiml._gold_then_live(name, "SELECT 1", {"start_date": "a", "end_date": "b"}, "SELECT live", live_clause)
    assert scoped, "expected the AI/ML gold query to run"
    assert all("u.workspace_id" not in sql for sql in scoped)
