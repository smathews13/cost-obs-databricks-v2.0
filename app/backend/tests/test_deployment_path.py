"""P0-06: the bundle is the only supported first install; Git-only installs fail closed."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from backend import deployment_path as dp


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    dp._reset_for_tests()
    for name in ("COST_OBS_DEPLOYMENT_PATH", "COST_OBS_BUNDLE_TARGET", "PGHOST", "ENDPOINT_NAME"):
        monkeypatch.delenv(name, raising=False)
    yield
    dp._reset_for_tests()


@pytest.mark.parametrize(
    ("env_path", "bound", "markers", "expected"),
    [
        ("bundle", False, None, dp.BUNDLE),
        ("BUNDLE", True, {}, dp.BUNDLE),
        ("", True, {"bootstrap_lakebase": {}}, dp.GIT_UPDATE),
        ("", True, {"setup_complete": {}}, dp.UNSUPPORTED),  # wizard-only marker is not the setup job
        ("", True, {}, dp.UNSUPPORTED),
        ("", False, {}, dp.UNSUPPORTED),
        ("", True, None, dp.UNKNOWN),
    ],
)
def test_classify(env_path, bound, markers, expected):
    assert dp.classify(env_path, bound, markers) == expected


def test_git_update_of_bundle_install_is_supported_and_reports_setup(monkeypatch):
    monkeypatch.setenv("PGHOST", "instance.database.example")
    markers = {
        "bootstrap_lakebase": {"completed_at": "2026-12-01T00:00:00+00:00", "metadata": {}},
        "setup_complete": {
            "completed_at": "2026-12-01T01:00:00+00:00",
            "metadata": {"setup_version": "2.1", "bundle_target": "fresh", "bundle_commit": "abc123"},
        },
    }
    with patch.object(dp, "_read_setup_markers", return_value=markers):
        info = dp.resolve(force=True)
    assert info["path"] == dp.GIT_UPDATE and info["supported"] is True and info["message"] == ""
    assert info["setup"]["setup_version"] == "2.1"
    assert info["setup"]["bundle_target"] == "fresh"
    assert info["setup"]["bundle_commit"] == "abc123"
    assert dp.blocks_request("/api/billing/summary") is False


def test_git_only_install_blocks_api_but_not_status_routes():
    with patch.object(dp, "_read_setup_markers", return_value={}):
        info = dp.resolve(force=True)
    assert info["supported"] is False
    assert "Databricks Asset Bundle" in info["message"]
    assert dp.blocks_request("/api/billing/summary")
    assert dp.blocks_request("/api/setup/create-tables")
    for allowed in ("/api/health", "/api/deployment-path", "/api/user/me", "/"):
        assert not dp.blocks_request(allowed), allowed


def test_unreadable_lakebase_never_blocks(monkeypatch):
    monkeypatch.setenv("PGHOST", "instance.database.example")
    with patch.object(dp, "_read_setup_markers", return_value=None):
        assert dp.resolve(force=True)["path"] == dp.UNKNOWN
    assert not dp.blocks_request("/api/billing/summary")


def test_nothing_blocks_before_first_resolve():
    assert dp.cached_path() is None
    assert not dp.blocks_request("/api/billing/summary")


def test_middleware_returns_409_with_message_on_unsupported_install():
    from fastapi.testclient import TestClient

    from backend.app import app

    with patch.object(dp, "_read_setup_markers", return_value={}):
        dp.resolve(force=True)
    client = TestClient(app)
    with patch("backend.routers.user._get_user_role", AsyncMock(return_value="consumer")):
        blocked = client.get("/api/billing/summary", headers={"X-Forwarded-Email": "viewer@example.com"})
    assert blocked.status_code == 409
    assert blocked.json()["error"] == "unsupported_deployment_path"
    status = client.get("/api/deployment-path")
    assert status.status_code == 200
    assert status.json()["supported"] is False


def test_diagnostics_require_admin_and_report_ownership(monkeypatch):
    from starlette.requests import Request

    from backend.routers import deployment, user

    def request(email):
        headers = [(b"x-forwarded-email", email.encode())] if email else []
        return Request({"type": "http", "headers": headers})

    with pytest.raises(HTTPException) as missing:
        asyncio.run(user.require_admin(request("")))
    assert missing.value.status_code == 401
    with patch.object(user, "_get_user_role", AsyncMock(return_value="viewer")):
        with pytest.raises(HTTPException) as viewer:
            asyncio.run(user.require_admin(request("viewer@example.com")))
    assert viewer.value.status_code == 403
    assert any(
        getattr(dep.call, "__name__", "") == "require_admin"
        for route in deployment.router.routes
        if route.path == "/deployment-path/diagnostics"
        for dep in route.dependant.dependencies
    )

    monkeypatch.setenv("COST_OBS_DEPLOYMENT_PATH", "bundle")
    monkeypatch.setenv("COST_OBS_BUNDLE_TARGET", "fresh")
    monkeypatch.setenv("DATABRICKS_CLIENT_ID", "sp-uuid")
    monkeypatch.setenv("ENDPOINT_NAME", "projects/p/branches/production/endpoints/primary")
    with patch("backend.routers.health.deployment_metadata", AsyncMock(return_value={
        "commit_sha": "abc123", "deployed_at": "2026-12-11T00:00:00Z", "source": "databricks_apps_api",
    })), patch("backend.db.get_catalog_schema_info", return_value={"catalog": "c", "schema": "s", "source": "env"}), \
            patch.object(dp, "_read_setup_markers", return_value={"bootstrap_lakebase": {}}):
        body = asyncio.run(deployment.get_deployment_diagnostics())
    assert body["path"] == dp.BUNDLE and body["bundle_target"] == "fresh"
    assert body["app"]["commit"] == "abc123"
    assert body["resources"]["app_service_principal"] == "sp-uuid"
    assert body["resources"]["storage"]["source"] == "env"
    assert body["setup"]["bootstrapped"] is True
