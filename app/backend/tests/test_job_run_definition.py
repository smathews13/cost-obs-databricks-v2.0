"""Job runs and the success rate share one definition: distinct finished runs from system.lakeflow.job_run_timeline.
The old card divided timeline-slice successes by billing line items with a job_id (several per run), so a ~78%
success rate showed as ~27%."""
from backend import queries
from backend.materialized_views_viewer import (
    CREATE_DAILY_LAKEFLOW_STATS,
    MERGE_DAILY_LAKEFLOW_STATS,
)

FINISHED = "COUNT(DISTINCT CASE WHEN result_state IS NOT NULL THEN run_id END)"
SUCCEEDED = "COUNT(DISTINCT CASE WHEN result_state = 'SUCCEEDED' THEN run_id END)"


def _flat(sql: str) -> str:
    return " ".join(sql.split())


def test_gold_lakeflow_stats_count_distinct_runs():
    for sql in (CREATE_DAILY_LAKEFLOW_STATS, MERGE_DAILY_LAKEFLOW_STATS):
        flat = _flat(sql)
        assert f"{FINISHED} AS total_runs" in flat
        assert f"{SUCCEEDED} AS successful_runs" in flat


def test_live_lakeflow_stats_count_distinct_runs():
    flat = _flat(queries.LAKEFLOW_JOB_STATS)
    assert f"{FINISHED} as total_runs" in flat and f"{SUCCEEDED} as successful_runs" in flat
