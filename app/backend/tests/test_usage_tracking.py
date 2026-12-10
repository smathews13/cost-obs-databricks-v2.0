"""The usage-tracking switch: only @databricks.com accounts see it, it starts off, the environment can lock it."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import usage_tracking

DB = {"X-Forwarded-Email": "sam.mathews@databricks.com"}
CUSTOMER = {"X-Forwarded-Email": "analyst@take2.example"}


def _client(monkeypatch):
    store: dict = {}

    def execute_query(sql, params=None, **_):
        return [store["row"]] if "row" in store else []

    def execute_write(sql, params=None):
        if sql.startswith("DELETE"):
            store.pop("row", None)
        else:
            store["row"] = {"enabled": params["enabled"], "updated_by": params["actor"]}
        return 1

    monkeypatch.setattr("backend.db.execute_query", execute_query)
    monkeypatch.setattr("backend.db.execute_write", execute_write)
    monkeypatch.setattr(usage_tracking, "_table", lambda: "c.s.app_usage_tracking")
    monkeypatch.setattr(usage_tracking, "_ensure_table", lambda: None)
    app = FastAPI()
    app.include_router(usage_tracking.router, prefix="/api/settings")
    return TestClient(app), store


def test_hidden_from_anyone_without_a_databricks_account(monkeypatch):
    monkeypatch.delenv("DBDEMOS_TRACKER_DISABLED", raising=False)
    client, store = _client(monkeypatch)
    for headers in (CUSTOMER, {}, {"X-Forwarded-Email": "a@databricks.com.example.org"}):
        assert client.get("/api/settings/usage-tracking", headers=headers).status_code == 404
        assert client.put("/api/settings/usage-tracking", headers=headers, json={"enabled": True}).status_code == 404
    assert store == {}


def test_starts_off_and_a_databricks_user_can_turn_it_on_and_off(monkeypatch):
    monkeypatch.delenv("DBDEMOS_TRACKER_DISABLED", raising=False)
    client, store = _client(monkeypatch)
    r = client.get("/api/settings/usage-tracking", headers=DB).json()
    assert (r["mode"], r["enabled"], r["demo_name"]) == ("switch", False, usage_tracking.DEMO_NAME)
    assert client.put("/api/settings/usage-tracking", headers=DB, json={"enabled": True}).json()["enabled"] is True
    assert store["row"] == {"enabled": True, "updated_by": "sam.mathews@databricks.com"}
    assert usage_tracking.tracking_enabled() is True
    assert client.put("/api/settings/usage-tracking", headers=DB, json={"enabled": False}).json()["enabled"] is False


def test_the_environment_locks_it(monkeypatch):
    client, store = _client(monkeypatch)
    monkeypatch.setenv("DBDEMOS_TRACKER_DISABLED", "1")
    assert client.get("/api/settings/usage-tracking", headers=DB).json()["mode"] == "forced-off"
    assert client.put("/api/settings/usage-tracking", headers=DB, json={"enabled": True}).status_code == 409
    monkeypatch.setenv("DBDEMOS_TRACKER_DISABLED", "0")
    assert client.get("/api/settings/usage-tracking", headers=DB).json() ["enabled"] is True
    assert store == {}


def test_page_pattern_matches_pages_only():
    for path, page in [("/", True), ("/settings", True), ("/api/billing/x", False), ("/assets/a.js", False), ("/favicon.ico", False)]:
        assert bool(usage_tracking.PAGE_PATTERN.match(path)) is page
