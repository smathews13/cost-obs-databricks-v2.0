import asyncio

import pytest

from backend.routers import settings, user


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv("ENDPOINT_NAME", raising=False)
    monkeypatch.delenv("PGHOST", raising=False)
    monkeypatch.setattr("backend.db.lakebase_available", lambda: False)
    monkeypatch.setattr("backend.db.get_catalog_schema", lambda: ("cat", "sch"))
    monkeypatch.setattr(settings, "_ensure_permissions_table", lambda: None)
    monkeypatch.setattr(user, "app_creator_email", lambda: "creator@example.com")


def _delta_raises(monkeypatch, message):
    def _boom(*_a, **_k):
        raise RuntimeError(message)

    monkeypatch.setattr("backend.db.execute_query", _boom)


def _role(email):
    return asyncio.run(user._get_user_role(email))


def test_unreadable_permissions_grant_no_admin_role(monkeypatch):
    _delta_raises(monkeypatch, "PERMISSION_DENIED: no SELECT on app_user_permissions")
    assert _role("viewer@example.com") == "restricted"
    assert _role("Creator@example.com") == "restricted"


def test_a_permissions_table_that_does_not_exist_yet_fails_closed(monkeypatch):
    _delta_raises(monkeypatch, "[TABLE_OR_VIEW_NOT_FOUND] app_user_permissions")
    assert _role("anyone@example.com") == "restricted"


def test_authoritative_lakebase_roles_do_not_fall_back_after_revocation(monkeypatch):
    monkeypatch.setenv("ENDPOINT_NAME", "test-endpoint")
    rows = [{"email": "reader@example.com", "role": "consumer"}]
    monkeypatch.setattr("backend.db.lakebase_query", lambda *_a: rows)
    monkeypatch.setattr(
        "backend.db.execute_query", lambda *_a, **_kw: pytest.fail("stale UC authority must not be used")
    )
    assert _role("Reader@Example.com") == "consumer"
    rows.clear()
    assert _role("reader@example.com") == "restricted"
    assert settings._load_user_permissions()["consumers"] == []


def test_lakebase_outage_does_not_restore_revoked_roles(monkeypatch):
    monkeypatch.setenv("PGHOST", "fixture")

    def unavailable(*_a):
        raise RuntimeError("Lakebase unavailable")

    monkeypatch.setattr("backend.db.lakebase_query", unavailable)
    monkeypatch.setattr(
        "backend.db.execute_query", lambda *_a, **_kw: pytest.fail("must not fall back")
    )
    assert _role("reader@example.com") == "restricted"
    assert settings._load_user_permissions()["unavailable"] is True


def test_settings_admin_check_follows_the_same_rule(monkeypatch):
    _delta_raises(monkeypatch, "warehouse unreachable")
    perms = settings._load_user_permissions()
    assert perms.get("unavailable") is True
    assert settings._is_admin_email("viewer@example.com", perms) is False
    assert settings._is_admin_email("creator@example.com", perms) is False
    assert settings._is_admin_email("anyone@example.com", {"admins": [], "consumers": []}) is False


def test_first_admin_route_never_overwrites_admins_it_could_not_read(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.routers import setup

    _delta_raises(monkeypatch, "warehouse unreachable")
    saved = []
    monkeypatch.setattr(settings, "_save_user_permissions_to_table", lambda *a, **k: saved.append(a))
    app = FastAPI()
    app.include_router(setup.router, prefix="/api/setup")
    res = TestClient(app).post(
        "/api/setup/bootstrap-admin", headers={"X-Forwarded-Email": "creator@example.com"}
    )
    assert res.status_code == 403
    assert saved == []
