import json
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from fastapi.testclient import TestClient

from backend import access_audit, db, workspace_filter
from backend.app import app
from backend.routers import settings, setup, user

ADMIN = "admin@example.com"
READER = "reader@example.com"
ROLES = "/api/settings/user-permissions"
SCOPE = "/api/setup/save-workspace-filter"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("COST_OBS_MASKING_KEY", "test-only-audit-key")
    monkeypatch.delenv("COST_OBS_WORKSPACES", raising=False)
    monkeypatch.setattr(user, "_get_user_role", AsyncMock(return_value="admin"))
    monkeypatch.setattr(settings, "_load_user_permissions", lambda: {
        "owner": ADMIN, "admins": [ADMIN], "consumers": [READER],
    })
    monkeypatch.setattr(settings, "_permission_owner", AsyncMock(return_value={"email": ADMIN}))
    monkeypatch.setattr(db, "get_catalog_schema", lambda: ("test", "app"))
    monkeypatch.setattr(db, "clear_query_cache", Mock())
    monkeypatch.setattr(workspace_filter, "get_configured_workspace_ids", lambda: ["987654321"])
    return TestClient(app, headers={"X-Forwarded-Email": ADMIN})


def event(caplog):
    [raw] = [r.getMessage() for r in caplog.records if r.name == access_audit.logger.name]
    for private in ("@example.com", "987654321", "test-only-audit-key", "PRIVATE SQL", "private-token"):
        assert private not in raw
    data = json.loads(raw)
    assert data["event"] == "cost_obs.access_change" and data["timestamp"] and data["id"]
    assert data["actor"] == access_audit._alias("user", ADMIN)
    return data


@pytest.mark.parametrize("lakebase", [True, False])
def test_role_changes_are_normalized_and_only_log_differences(client, caplog, monkeypatch, lakebase):
    monkeypatch.delenv("ENDPOINT_NAME", raising=False)
    monkeypatch.setenv("PGHOST", "test" if lakebase else "")
    connection = MagicMock()
    cursor = connection.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [(ADMIN, "owner"), (READER, "consumer"), ("old@example.com", "admin")]
    monkeypatch.setattr(db, "get_pg_conn", lambda: connection)
    monkeypatch.setattr(settings, "_ensure_permissions_table", Mock())
    monkeypatch.setattr(db, "execute_write", Mock())
    result = client.post(ROLES, json={"admins": [ADMIN, READER.upper()], "consumers": ["new@example.com"]})
    assert result.status_code == 200
    data = event(caplog)
    assert data["outcome"] == "saved" and data["action"] == "roles"
    expected = {(None, "consumer"), ("consumer", "admin")}
    if lakebase:
        expected.add(("admin", None))  # actual locked snapshot, not the earlier role check
    assert {(change["from"], change["to"]) for change in data["changes"]} == expected


def test_failed_commit_never_reports_success(client, caplog, monkeypatch):
    monkeypatch.setenv("PGHOST", "test")
    connection = MagicMock()
    connection.__exit__.side_effect = RuntimeError("PRIVATE SQL")
    monkeypatch.setattr(db, "get_pg_conn", lambda: connection)
    assert client.post(ROLES, json={"admins": [ADMIN]}).status_code == 500
    assert event(caplog)["outcome"] == "failed"


@pytest.mark.parametrize("path", list(access_audit.POST_ACTIONS))
def test_denied_writes_do_not_log_request_content(client, caplog, monkeypatch, path):
    monkeypatch.setattr(user, "_get_user_role", AsyncMock(return_value="consumer"))
    result = client.post(path, json={"other": "PRIVATE SQL"}, headers={"Authorization": "private-token"})
    assert result.status_code == 403
    assert event(caplog)["outcome"] == "denied"


@pytest.mark.parametrize("storage", ["lakebase", "file_and_delta", "delta_failed"])
def test_scope_clearing_requires_durable_persistence(client, caplog, monkeypatch, tmp_path, storage):
    monkeypatch.setattr(setup, "SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(workspace_filter, "uses_migrated_workspace_policy", lambda: storage == "lakebase")
    monkeypatch.setattr(db, "lb_patch_config", Mock())
    monkeypatch.setattr(db, "delta_cache_invalidate", Mock())
    path = tmp_path / "workspace_filter.json"
    previous = '{"workspace_ids":["987654321"]}'
    path.write_text(previous)
    failure = RuntimeError("PRIVATE SQL") if storage == "delta_failed" else None
    monkeypatch.setattr(setup, "_write_saved_workspace_ids", Mock(side_effect=failure))
    response = client.post(SCOPE, json={"workspace_ids": []})
    data = event(caplog)
    if failure:
        assert response.status_code == 503 and data["outcome"] == "failed"
        assert path.read_text() == previous
        return
    assert response.status_code == 200
    assert data["storage"] == storage and data["before"]["mode"] == "selected"
    assert data["after"] == {"mode": "all", "workspaces": []}
    assert data["outcome"] == "saved"


@pytest.mark.parametrize("body", [{}, {"workspace_ids": "111"}, {"workspace_ids": ["invalid id"]}])
def test_invalid_scope_never_clears_saved_pool(client, monkeypatch, body):
    write = Mock()
    monkeypatch.setattr(setup, "_persist_workspace_scope", write)
    assert client.post(SCOPE, json=body).status_code == 400
    write.assert_not_called()


def test_scope_repair_marks_unavailable_prior_scope_unknown(client, caplog, monkeypatch):
    monkeypatch.setattr(workspace_filter, "uses_migrated_workspace_policy", lambda: True)
    monkeypatch.setattr(workspace_filter, "get_configured_workspace_ids", Mock(side_effect=ValueError()))
    monkeypatch.setattr(db, "lb_patch_config", Mock())
    assert client.post(SCOPE, json={"workspace_ids": ["987654321"]}).status_code == 200
    data = event(caplog)
    assert data["before"] == {"mode": "unknown"}
    assert data["after"]["mode"] == "selected"
    assert data["after"]["workspaces"] == [access_audit._alias("workspace", "987654321")]


def test_missing_key_never_uses_raw_identifiers(client, caplog, monkeypatch):
    monkeypatch.delenv("COST_OBS_MASKING_KEY")
    monkeypatch.delenv("DATABRICKS_CLIENT_SECRET", raising=False)
    access_audit.roles_saved(ADMIN, {}, [("owner", ADMIN)], "bootstrap_admin")
    data = event(caplog)
    assert data["actor"] == data["changes"][0]["subject"] == "masked"
