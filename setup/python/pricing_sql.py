"""Temporal list-price SQL used by setup-time Genie curation.

Kept identical to app/backend/queries/pricing.py (setup jobs cannot import the
app package); test_temporal_pricing asserts the two render the same SQL.
"""

from __future__ import annotations

import re

TEMPORAL_PRICE_JOIN_MARKER = "/* TEMPORAL_LIST_PRICE_JOIN */"

_CURRENT_PRICE_JOIN = re.compile(
    r"""LEFT\s+JOIN\s+system\.billing\.list_prices\s+p\s+
        ON\s+u\.sku_name\s*=\s*p\.sku_name\s+
        AND\s+u\.cloud\s*=\s*p\.cloud\s+
        AND\s+p\.price_end_time\s+IS\s+NULL""",
    re.IGNORECASE | re.VERBOSE,
)


def temporal_list_price_join(
    usage_alias: str = "u",
    price_alias: str = "p",
) -> str:
    """Join one deterministic USD list price row in effect when usage occurred.

    Rule: among rows for the same account, SKU, cloud and usage unit whose
    window [price_start_time, price_end_time) contains the usage time, take the
    latest start; ties go to the earliest end, then the higher effective price.

    Implemented without a per-row correlated lookup: the (small) price table is
    cut into disjoint segments at every start and end boundary, each segment
    keeps its winning row, and usage equi-joins to the one segment containing
    its timestamp. Output columns match the previous form: pricing,
    price_start_time, price_end_time.
    """

    usage_ts = (
        f"COALESCE({usage_alias}.usage_start_time, CAST({usage_alias}.usage_date AS TIMESTAMP))"
    )
    return f"""LEFT JOIN (
  WITH usd_prices AS (
    SELECT account_id, sku_name, cloud, usage_unit, price_start_time, price_end_time, pricing
    FROM system.billing.list_prices
    WHERE currency_code = 'USD'
  ),
  price_bounds AS (
    SELECT account_id, sku_name, cloud, usage_unit, price_start_time AS bound FROM usd_prices
    UNION
    SELECT account_id, sku_name, cloud, usage_unit, price_end_time AS bound
    FROM usd_prices WHERE price_end_time IS NOT NULL
  ),
  price_segments AS (
    SELECT account_id, sku_name, cloud, usage_unit, bound AS segment_start,
      LEAD(bound) OVER (
        PARTITION BY account_id, sku_name, cloud, usage_unit ORDER BY bound
      ) AS segment_end
    FROM price_bounds
  ),
  segment_winners AS (
    SELECT
      s.account_id, s.sku_name, s.cloud, s.usage_unit, s.segment_start, s.segment_end,
      c.pricing, c.price_start_time, c.price_end_time,
      ROW_NUMBER() OVER (
        PARTITION BY s.account_id, s.sku_name, s.cloud, s.usage_unit, s.segment_start
        ORDER BY
          c.price_start_time DESC,
          COALESCE(c.price_end_time, TIMESTAMP '9999-12-31 23:59:59') ASC,
          COALESCE(c.pricing.effective_list.default, c.pricing.default, 0) DESC,
          COALESCE(c.pricing.default, 0) DESC,
          TO_JSON(c.pricing) DESC
      ) AS price_rank
    FROM price_segments s
    JOIN usd_prices c
      ON c.account_id = s.account_id
      AND c.sku_name = s.sku_name
      AND c.cloud = s.cloud
      AND c.usage_unit = s.usage_unit
      AND c.price_start_time <= s.segment_start
      AND (c.price_end_time IS NULL OR c.price_end_time > s.segment_start)
  )
  SELECT account_id, sku_name, cloud, usage_unit, segment_start, segment_end,
    pricing, price_start_time, price_end_time
  FROM segment_winners
  WHERE price_rank = 1
) {price_alias}
  ON {price_alias}.account_id = {usage_alias}.account_id
  AND {price_alias}.sku_name = {usage_alias}.sku_name
  AND {price_alias}.cloud = {usage_alias}.cloud
  AND {price_alias}.usage_unit = {usage_alias}.usage_unit
  AND {usage_ts} >= {price_alias}.segment_start
  AND ({price_alias}.segment_end IS NULL OR {usage_ts} < {price_alias}.segment_end)"""


def apply_temporal_list_price_joins(sql: str) -> str:
    """Expand explicit markers and legacy current-price joins in SQL templates."""

    rendered = sql.replace(TEMPORAL_PRICE_JOIN_MARKER, temporal_list_price_join())
    return _CURRENT_PRICE_JOIN.sub(temporal_list_price_join(), rendered)
