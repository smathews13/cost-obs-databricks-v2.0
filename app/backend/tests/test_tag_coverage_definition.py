"""Untagged billing rows carry an empty custom_tags map, not NULL, so "tagged" must also require a non-empty map.
With only IS NOT NULL the gold daily_tag_coverage counted every row as tagged and the Tagging tab showed 100%."""
import re

from backend.materialized_views_extra import CREATE_DAILY_TAG_COVERAGE, MERGE_DAILY_TAG_COVERAGE


def _tagged_condition(sql: str) -> str:
    m = re.search(r"SUM\(CASE WHEN (.*?) THEN u\.usage_quantity", sql, re.S)
    assert m, "tagged_spend CASE not found"
    return " ".join(m.group(1).split())


def test_tagged_spend_excludes_empty_custom_tags_map():
    for sql in (CREATE_DAILY_TAG_COVERAGE, MERGE_DAILY_TAG_COVERAGE):
        assert _tagged_condition(sql) == "u.custom_tags IS NOT NULL AND size(u.custom_tags) > 0"
