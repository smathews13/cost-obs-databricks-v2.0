from backend.privacy import mask_payload


def test_recognized_report_codes_survive_consumer_masking():
    codes = ["shared_scope_unsupported", "usage_query_failed", "warehouse_access", "grants_missing"]
    result = mask_payload(
        [{"reason": code} for code in [*codes, "private detail", {"error": "private detail"}]],
        mask_identities=True, mask_query_text=True, scrub_unstructured=True,
    )
    assert [row["reason"] for row in result[:4]] == codes
    assert "private detail" not in str(result)
