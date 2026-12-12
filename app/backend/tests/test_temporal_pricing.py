import sys
from pathlib import Path

import pytest

from backend import lakebase_read, workspace_filter
from backend.materialized_views import CORE_GOLD_CREATE, gold_share_create_sql
from backend.materialized_views_extra import EXTRA_CREATE, EXTRA_MERGE
from backend.materialized_views_remaining import REMAINING_CREATE, REMAINING_MERGE
from backend.queries.pricing import apply_temporal_list_price_joins
from backend.routers import billing


def _priced_sql(queries):
    return [sql for sql in queries.values() if "system.billing.list_prices" in sql]


def test_all_gold_create_merge_and_share_sql_uses_effective_date_prices():
    groups = (
        CORE_GOLD_CREATE,
        EXTRA_CREATE,
        EXTRA_MERGE,
        REMAINING_CREATE,
        REMAINING_MERGE,
        gold_share_create_sql(),
    )
    sql_statements = [sql for group in groups for sql in _priced_sql(group)]
    assert sql_statements
    for sql in sql_statements:
        assert "price_segments" in sql
        assert "segment_winners" in sql
        assert "p.account_id = u.account_id" in sql
        assert "p.usage_unit = u.usage_unit" in sql
        assert "segment_end IS NULL OR" in sql
        assert "p.price_end_time IS NULL" not in sql


def test_temporal_join_rewrite_is_idempotent_and_deterministic():
    legacy = """SELECT *
FROM system.billing.usage u
LEFT JOIN system.billing.list_prices p
  ON u.sku_name = p.sku_name
  AND u.cloud = p.cloud
  AND p.price_end_time IS NULL
"""
    once = apply_temporal_list_price_joins(legacy)
    assert apply_temporal_list_price_joins(once) == once
    assert "ROW_NUMBER() OVER" in once
    assert "price_rank = 1" in once


@pytest.mark.asyncio
@pytest.mark.parametrize("saved_pool,expected_queries", [(["123"], 1), ([], 2)])
async def test_kpi_spend_trend_prices_live_usage_and_mv_fallback(
    monkeypatch, saved_pool, expected_queries,
):
    monkeypatch.setattr(workspace_filter, "get_configured_workspace_ids", lambda: saved_pool)
    monkeypatch.setattr(billing, "delta_cache_get", lambda *_: None)
    monkeypatch.setattr(billing, "delta_cache_put", lambda *_, **_kw: None)
    monkeypatch.setattr(billing, "_check_mv_available", lambda: True)
    monkeypatch.setattr(billing, "get_catalog_schema", lambda: ("test_cat", "test_schema"))
    monkeypatch.setattr(billing, "apply_mv_overrides", lambda sql, *_: sql)
    monkeypatch.setattr(lakebase_read, "gold_read", lambda *_: [])
    monkeypatch.setattr(lakebase_read, "warehouse_view_fallback", lambda: True)
    monkeypatch.setattr(lakebase_read, "dual_read", lambda *args: args[-2])
    queries = []

    def execute(sql, _params):
        queries.append(sql)
        if "daily_usage_summary" in sql:
            return []
        return [{"date": "2026-01-01", "value": 20}]

    monkeypatch.setattr(billing, "execute_query", execute)
    await billing.get_kpi_trend("total_spend", "2026-01-01", "2026-01-02", "daily", None)
    assert len(queries) == expected_queries
    sql = queries[-1]
    assert "price_segments" in sql
    assert "segment_winners" in sql
    # Same price basis as gold total_spend (pricing.default), so live and gold agree.
    assert "COALESCE(p.pricing.default, 0)" in sql
    assert "p.pricing.effective_list.default" not in sql
    assert ("IN ('123')" in sql) == bool(saved_pool)


def test_genie_examples_ground_historical_questions_with_temporal_prices():
    setup_python = Path(__file__).parents[3] / "setup" / "python"
    sys.path.insert(0, str(setup_python))
    try:
        from genie_curation import EXAMPLE_QUERIES, INSTRUCTIONS
    finally:
        sys.path.remove(str(setup_python))

    assert "Never apply the currently active price to historical usage" in INSTRUCTIONS
    for example in EXAMPLE_QUERIES:
        assert "price_segments" in example.sql
        assert "segment_winners" in example.sql
        assert "p.price_end_time IS NULL" not in example.sql


def test_setup_copy_of_the_pricing_helper_renders_identical_sql():
    import importlib.util
    from pathlib import Path

    from backend.queries import pricing

    path = Path(__file__).parents[3] / "setup" / "python" / "pricing_sql.py"
    spec = importlib.util.spec_from_file_location("setup_pricing_sql", path)
    setup_pricing = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(setup_pricing)
    assert setup_pricing.temporal_list_price_join() == pricing.temporal_list_price_join()
    legacy = "LEFT JOIN system.billing.list_prices p ON u.sku_name = p.sku_name AND u.cloud = p.cloud AND p.price_end_time IS NULL"
    assert setup_pricing.apply_temporal_list_price_joins(legacy) == pricing.apply_temporal_list_price_joins(legacy)


def test_every_warehouse_query_is_priced_at_the_effective_date(monkeypatch):
    from contextlib import contextmanager

    from backend import db

    seen = []

    class _Cursor:
        description = []
        rowcount = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, query, params=None):
            seen.append(query)

        def fetchall(self):
            return []

    class _Conn:
        def cursor(self):
            return _Cursor()

    @contextmanager
    def fake_connection(*_a, **_k):
        yield _Conn()

    monkeypatch.setattr(db, "get_connection", fake_connection)
    legacy = (
        "SELECT SUM(u.usage_quantity * p.pricing.default) FROM system.billing.usage u\n"
        "LEFT JOIN system.billing.list_prices p\n  ON u.sku_name = p.sku_name\n"
        "  AND u.cloud = p.cloud\n  AND p.price_end_time IS NULL"
    )
    db.execute_query(legacy, no_cache=True)
    db.execute_write(legacy)
    assert len(seen) == 2
    for query in seen:
        assert "price_end_time IS NULL\n" not in query.split("price_segments")[0]
        assert "price_segments" in query and "segment_winners" in query


def test_no_current_only_price_join_survives_in_backend_sources():
    import re
    from pathlib import Path

    from backend.queries.pricing import _CURRENT_PRICE_JOIN, TEMPORAL_PRICE_JOIN_MARKER

    backend = Path(__file__).parents[1]
    offenders = []
    for source in backend.rglob("*.py"):
        if "/tests/" in str(source) or source.name == "pricing.py" or "/assets/" in str(source):
            continue
        text = _CURRENT_PRICE_JOIN.sub(TEMPORAL_PRICE_JOIN_MARKER, source.read_text())
        for match in re.finditer(r"JOIN\s+system\.billing\.(list_prices|account_prices)\b", text):
            line = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{source.relative_to(backend)}:{line}")
    assert offenders == [], offenders
