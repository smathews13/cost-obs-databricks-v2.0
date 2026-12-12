"""Run the temporal list-price join on fixture rows in a Databricks SQL warehouse (P0-01).

The join in app/backend/queries/pricing.py is rendered with fixture tables in
place of system.billing.list_prices and system.billing.usage, then executed, so
the boundary rules are checked on real rows rather than SQL text.

Usage:
  python scripts/verify_temporal_pricing.py --profile <cli-profile> --warehouse-id <id>
Exit code 0 when every case matches.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app")]

from backend.queries.pricing import temporal_list_price_join  # noqa: E402


def _price(account, sku, cloud, unit, currency, start, end, default, effective=None):
    end_sql = f"TIMESTAMP '{end}'" if end else "CAST(NULL AS TIMESTAMP)"
    eff = default if effective is None else effective
    return (
        f"('{account}', '{sku}', '{cloud}', '{unit}', '{currency}', TIMESTAMP '{start}', {end_sql}, "
        f"named_struct('default', CAST({default} AS DECIMAL(30,18)), "
        f"'effective_list', named_struct('default', CAST({eff} AS DECIMAL(30,18)))))"
    )


BASE_PRICES = [
    # Boundary: A for January, B from February 1 (open-ended).
    _price("acct", "SKU_A", "AWS", "DBU", "USD", "2026-01-01 00:00:00", "2026-02-01 00:00:00", 1.0),
    _price("acct", "SKU_A", "AWS", "DBU", "USD", "2026-02-01 00:00:00", None, 2.0),
    # Overlap: two open rows cover March; the later start wins.
    _price("acct", "SKU_O", "AWS", "DBU", "USD", "2026-01-01 00:00:00", None, 3.0),
    _price("acct", "SKU_O", "AWS", "DBU", "USD", "2026-03-01 00:00:00", None, 4.0),
    # Retired SKU: priced until February only.
    _price("acct", "SKU_R", "AWS", "DBU", "USD", "2026-01-01 00:00:00", "2026-02-01 00:00:00", 5.0),
    # Rows that must never match USD/DBU/AWS/acct usage.
    _price("acct", "SKU_M", "AWS", "DBU", "EUR", "2026-01-01 00:00:00", None, 90.0),
    _price("acct", "SKU_M", "AWS", "HOUR", "USD", "2026-01-01 00:00:00", None, 91.0),
    _price("acct", "SKU_M", "AZURE", "DBU", "USD", "2026-01-01 00:00:00", None, 92.0),
    _price("other", "SKU_M", "AWS", "DBU", "USD", "2026-01-01 00:00:00", None, 93.0),
    _price("acct", "SKU_M", "AWS", "DBU", "USD", "2026-01-01 00:00:00", None, 6.0),
    # Gap: an open price resumes after a shorter overlapping one ends.
    _price("acct", "SKU_G", "AWS", "DBU", "USD", "2026-01-01 00:00:00", None, 7.0),
    _price("acct", "SKU_G", "AWS", "DBU", "USD", "2026-02-01 00:00:00", "2026-03-01 00:00:00", 8.0),
    # Same start: the earlier end wins.
    _price("acct", "SKU_T", "AWS", "DBU", "USD", "2026-01-01 00:00:00", None, 9.0),
    _price("acct", "SKU_T", "AWS", "DBU", "USD", "2026-01-01 00:00:00", "2026-06-01 00:00:00", 10.0),
]
FUTURE_PRICE = _price("acct", "SKU_A", "AWS", "DBU", "USD", "2027-01-01 00:00:00", None, 99.0)

USAGE = [
    ("jan_last_minute", "SKU_A", "2026-01-31 23:59:00", "2026-01-31", 1.0),
    ("feb_first_instant", "SKU_A", "2026-02-01 00:00:00", "2026-02-01", 2.0),
    ("overlap_march", "SKU_O", "2026-03-15 00:00:00", "2026-03-15", 4.0),
    ("overlap_february", "SKU_O", "2026-02-15 00:00:00", "2026-02-15", 3.0),
    ("retired_after_end", "SKU_R", "2026-02-10 00:00:00", "2026-02-10", None),
    ("mismatched_rows_ignored", "SKU_M", "2026-02-10 00:00:00", "2026-02-10", 6.0),
    ("gap_inside_override", "SKU_G", "2026-02-15 00:00:00", "2026-02-15", 8.0),
    ("gap_after_override_ends", "SKU_G", "2026-03-15 00:00:00", "2026-03-15", 7.0),
    ("same_start_earlier_end_wins", "SKU_T", "2026-03-01 00:00:00", "2026-03-01", 10.0),
    ("same_start_after_short_row", "SKU_T", "2026-07-01 00:00:00", "2026-07-01", 9.0),
]


def _sql(prices: list[str]) -> str:
    usage_rows = ",\n    ".join(
        f"('{case}', 'acct', '{sku}', 'AWS', 'DBU', TIMESTAMP '{ts}', DATE '{d}')"
        for case, sku, ts, d, _ in USAGE
    )
    join = temporal_list_price_join().replace("FROM system.billing.list_prices", "FROM fixture_prices")
    return f"""
WITH fixture_prices AS (
  SELECT * FROM VALUES
    {", ".join(prices)}
  AS t(account_id, sku_name, cloud, usage_unit, currency_code, price_start_time, price_end_time, pricing)
),
fixture_usage AS (
  SELECT * FROM VALUES
    {usage_rows}
  AS t(case_name, account_id, sku_name, cloud, usage_unit, usage_start_time, usage_date)
)
SELECT u.case_name, CAST(p.pricing.default AS DOUBLE) AS price
FROM fixture_usage u
{join}
ORDER BY u.case_name
"""


def _run(profile: str, warehouse: str, statement: str) -> dict[str, float | None]:
    body = {"warehouse_id": warehouse, "wait_timeout": "50s", "statement": statement}
    out = subprocess.run(
        ["databricks", "api", "post", "/api/2.0/sql/statements", "--profile", profile, "--json", json.dumps(body)],
        capture_output=True, text=True, check=True,
    ).stdout
    result = json.loads(out)
    state = result.get("status", {}).get("state")
    if state != "SUCCEEDED":
        raise SystemExit(f"statement {state}: {json.dumps(result.get('status'))[:800]}")
    rows = result.get("result", {}).get("data_array", [])
    return {r[0]: (float(r[1]) if r[1] is not None else None) for r in rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    parser.add_argument("--warehouse-id", required=True)
    args = parser.parse_args()
    expected = {case: price for case, _, _, _, price in USAGE}
    history = _run(args.profile, args.warehouse_id, _sql(BASE_PRICES))
    with_future = _run(args.profile, args.warehouse_id, _sql(BASE_PRICES + [FUTURE_PRICE]))
    failures = []
    for case, want in expected.items():
        if history.get(case) != want:
            failures.append(f"{case}: expected {want}, got {history.get(case)}")
        if with_future.get(case) != history.get(case):
            failures.append(f"{case}: a future price changed history ({history.get(case)} -> {with_future.get(case)})")
    for line in failures:
        print("[FAIL]", line)
    if not failures:
        print(f"[OK] {len(expected)} temporal pricing cases matched, and a future price changed none of them.")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
