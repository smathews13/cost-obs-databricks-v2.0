from backend.lakebase_read import (
    PG_INFRA_CLUSTERS,
    PG_INFRA_SUMMARY,
    PG_INFRA_TIMESERIES,
)
from backend.materialized_views_remaining import (
    CREATE_DAILY_INFRA_CLUSTER_SPEND,
    MERGE_DAILY_INFRA_CLUSTER_SPEND,
)
from backend.queries import (
    AWS_COST_ESTIMATE,
    AWS_COST_TIMESERIES,
    INFRA_COST_ESTIMATE,
    INFRA_COST_TIMESERIES,
)


def test_infra_gold_stores_billed_dbus_and_priced_spend_separately():
    for sql in (CREATE_DAILY_INFRA_CLUSTER_SPEND, MERGE_DAILY_INFRA_CLUSTER_SPEND):
        assert "AS total_dbus" in sql
        assert "AS total_spend" in sql
        assert "price_segments" in sql
        assert "total_dbu_hours" not in sql
        assert "estimated_dbu_hours" not in sql


def test_infra_reads_never_alias_billed_quantity_as_dollars():
    assert "SUM(total_dbus) AS total_dbus" in PG_INFRA_CLUSTERS
    assert "SUM(total_spend) AS total_spend" in PG_INFRA_CLUSTERS
    assert "SUM(total_dbus) AS total_dbus" in PG_INFRA_TIMESERIES
    assert "SUM(total_spend) AS total_spend" in PG_INFRA_TIMESERIES
    assert "SUM(daily_spend) AS total_cost" in PG_INFRA_SUMMARY
    for sql in (PG_INFRA_CLUSTERS, PG_INFRA_TIMESERIES, PG_INFRA_SUMMARY):
        assert "total_dbu_hours" not in sql


def test_legacy_aws_routes_use_truthful_dbu_spend_contract():
    assert AWS_COST_ESTIMATE == INFRA_COST_ESTIMATE
    assert AWS_COST_TIMESERIES == INFRA_COST_TIMESERIES
    for sql in (AWS_COST_ESTIMATE, AWS_COST_TIMESERIES):
        normalized = sql.upper()
        assert "AS TOTAL_DBUS" in normalized
        assert "AS TOTAL_SPEND" in normalized
        assert "price_segments" in sql
        assert "estimated_dbu_hours" not in sql
        assert "estimated_aws_cost" not in sql
