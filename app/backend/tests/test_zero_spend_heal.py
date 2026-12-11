"""A day with DBUs but $0 spend is a broken write; the incremental MERGE widens its window back to it so the day
heals (it never did with a fixed 14-day window), and the merge key is null-safe on workspace_id."""
from datetime import date

from backend import materialized_views as mv


def test_zero_spend_day_with_dbus_widens_merge_window():
    rows = [
        {"usage_date": "2026-11-12", "total_dbus": 1.8e6, "total_spend": 543630.0},
        {"usage_date": "2026-11-13", "total_dbus": 1.85e6, "total_spend": 0.0},
    ]
    heal = mv.earliest_zero_spend_day(rows)
    assert heal == date(2026, 11, 13)
    assert mv.merge_window_start(date(2026, 11, 27), heal) == date(2026, 11, 13)


def test_no_usage_is_not_a_price_gap():
    assert mv.earliest_zero_spend_day([{"usage_date": "2026-11-13", "total_dbus": 0, "total_spend": 0}]) is None
    assert mv.merge_window_start(date(2026, 11, 27), None) == date(2026, 11, 27)


def test_merge_keys_are_null_safe_on_workspace_id():
    src = open(mv.__file__).read()
    assert "tgt.workspace_id = src.workspace_id" not in src
    assert "tgt.workspace_id <=> src.workspace_id" in src


def test_near_zero_spend_day_is_still_broken():
    # Nov 13, 2026 kept $37 on a NULL-workspace row against 1.85M DBUs: not exactly $0, still a broken day.
    rows = [{"usage_date": "2026-11-13", "total_dbus": 1_851_604, "total_spend": 37.0},
            {"usage_date": "2026-11-14", "total_dbus": 1_630_000, "total_spend": 500_000.0}]
    assert mv.earliest_zero_spend_day(rows) == date(2026, 11, 13)
