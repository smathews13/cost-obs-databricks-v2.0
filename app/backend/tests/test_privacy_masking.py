import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend import privacy
from backend.routers import settings


def test_identity_and_query_masking_preserves_response_shape(monkeypatch):
    monkeypatch.setenv("COST_OBS_MASKING_KEY", "unit-test-key")
    payload = {
        "user_email": "alice@example.com",
        "owner": "alice@example.com",
        "query_text": "SELECT secret FROM table",
        "nested": [{"executed_by": "bob@example.com", "total_spend": 42}],
    }

    masked = privacy.mask_payload(
        payload,
        mask_identities=True,
        mask_query_text=True,
    )

    assert masked["user_email"].startswith("identity-")
    assert masked["owner"] == masked["user_email"]
    assert masked["nested"][0]["executed_by"].startswith("identity-")
    assert masked["query_text"] == "[query text masked]"
    assert masked["nested"][0]["total_spend"] == 42


def test_identity_masking_fails_closed_without_pseudonym_key(monkeypatch):
    monkeypatch.delenv("COST_OBS_MASKING_KEY", raising=False)
    monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)
    assert privacy.mask_payload(
        {"requester": "alice@example.com"},
        mask_identities=True,
        mask_query_text=False,
    ) == {"requester": "[masked identity]"}


def test_apps_key_keeps_report_aliases_distinct_without_a_separate_setting(monkeypatch):
    monkeypatch.delenv("COST_OBS_MASKING_KEY", raising=False)
    monkeypatch.setenv("DATABRICKS_CLIENT_SECRET", "test-app-secret")
    payload = [{"userId": "123"}, {"executed_by": "123"}, {"userId": "456"}]
    masked = privacy.mask_payload(payload, mask_identities=True, mask_query_text=True)
    assert masked[0]["userId"].startswith("identity-")
    assert masked[0]["userId"] == masked[1]["executed_by"]
    assert masked[0]["userId"] != masked[2]["userId"]
    assert privacy.mask_payload(payload, mask_identities=True, mask_query_text=True) == masked


def test_masking_config_fails_closed_even_after_caching_an_unmasked_policy():
    privacy.reset_masking_config_cache()
    with patch(
        "backend.db.lb_get_config",
        return_value={"mask_identities": False, "mask_query_text": False},
    ):
        assert privacy.masking_config(force_refresh=True) == {
            "mask_identities": False,
            "mask_query_text": False,
        }
    # Do not mock lb_get_config: its ordinary best-effort behavior is to
    # swallow connection errors, which must not happen for privacy decisions.
    with patch("backend.db.get_pg_conn", side_effect=RuntimeError("lakebase down")):
        assert privacy.masking_config(force_refresh=True) == {
            "mask_identities": True,
            "mask_query_text": True,
        }
    privacy.reset_masking_config_cache()


def test_settings_expose_and_accept_masking_controls(monkeypatch):
    with (
        patch.object(settings, "get_app_settings", return_value={
            **settings._APP_SETTINGS_DEFAULTS,
            "mask_identities": True,
            "mask_query_text": True,
        }),
        patch.object(settings, "_load_alert_thresholds", return_value={}),
        patch.object(settings, "_load_pricing_settings", return_value={}),
        patch.object(settings, "load_schedule_settings", return_value={}),
        patch.object(settings, "_webhook_masked", return_value={}),
        patch.object(settings, "_capabilities", return_value={}),
    ):
        snapshot = settings._settings_snapshot(type("Request", (), {})())
    assert snapshot["experimental"]["mask_identities"] is True
    assert snapshot["experimental"]["mask_query_text"] is True


def test_sql_payload_masks_previews_and_keeps_user_metrics(monkeypatch):
    monkeypatch.delenv("COST_OBS_MASKING_KEY", raising=False)
    monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)
    masked = privacy.mask_payload({
        "top_queries": [{"statement_preview": "SELECT sensitive_text", "cost": 9}],
        "users": [{"executed_by": "alice@example.com", "query_count": 8, "total_spend": 42}],
    }, mask_identities=True, mask_query_text=True)
    assert masked["top_queries"] == [{"statement_preview": "[query text masked]", "cost": 9}]
    assert masked["users"] == [{"executed_by": "[masked identity]", "query_count": 8, "total_spend": 42}]


def test_privacy_save_reports_failure_if_policy_cannot_be_committed(monkeypatch):
    monkeypatch.setattr(settings, "get_app_settings", lambda: {})
    with patch("backend.db.lb_patch_config", side_effect=RuntimeError("Lakebase unavailable")):
        with pytest.raises(HTTPException) as exc:
            settings.save_app_settings({"mask_query_text": True})
    assert exc.value.status_code == 503


def test_viewer_cannot_read_other_users_in_settings(monkeypatch):
    monkeypatch.setattr(settings, "_load_user_permissions", lambda: {
        "admins": ["admin@example.com"], "consumers": ["viewer@example.com", "other@example.com"],
        "owner": "admin@example.com",
    })
    request = SimpleNamespace(headers={"X-Forwarded-Email": "viewer@example.com"})
    result = asyncio.run(settings.get_user_permissions(request))
    assert result["current_role"] == "consumer"
    assert result["admins"] == result["consumers"] == []
    assert result["owner"] is None
