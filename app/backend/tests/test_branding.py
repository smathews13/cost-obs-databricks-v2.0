"""Organization branding: nothing customer-specific ships; admins add domains, names, marks and logos."""
import base64
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import branding
from backend.routers import branding as branding_routes

ADMIN = {"X-Forwarded-Email": "admin@example.com"}
VIEWER = {"X-Forwarded-Email": "viewer@example.com"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 64
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
REPO = Path(__file__).resolve().parents[3]


@pytest.fixture
def store(monkeypatch):
    rows: dict[str, dict] = {}

    def execute_query(sql, params=None, **_):
        if "logo_data" in sql:
            row = rows.get(params["domain"])
            return [{"logo_mime": row.get("logo_mime"), "logo_data": row.get("logo_data")}] if row else []
        return [{k: v for k, v in row.items() if k != "logo_data"} for _, row in sorted(rows.items())]

    def execute_write(sql, params=None):
        now = datetime.now(timezone.utc)
        if sql.startswith("MERGE"):
            row = rows.setdefault(params["domain"], {"domain": params["domain"]})
            row.update(name=params["name"], monogram=params["mark"], updated_by=params["actor"], updated_at=now)
        elif sql.startswith("DELETE"):
            rows.pop(params["domain"], None)
        elif "logo_mime = NULL" in sql:
            rows[params["domain"]].update(logo_mime=None, logo_data=None, logo_updated_at=None)
        elif sql.startswith("UPDATE"):
            rows[params["domain"]].update(logo_mime=params["mime"], logo_data=params["data"], logo_updated_at=now)
        return 1

    monkeypatch.setattr("backend.db.execute_query", execute_query)
    monkeypatch.setattr("backend.db.execute_write", execute_write)
    monkeypatch.setattr(branding, "_table", lambda: "c.s.app_branding_organizations")
    monkeypatch.setattr(branding, "_ensure_table", lambda: None)
    branding.forget_cache()
    yield rows
    branding.forget_cache()


@pytest.fixture
def client(store):
    app = FastAPI()
    app.include_router(branding_routes.user_router, prefix="/api/user")
    app.include_router(branding_routes.settings_router, prefix="/api/settings")
    return TestClient(app)


def test_no_customer_logo_or_domain_ships_in_the_repository():
    assert not (REPO / "app/frontend/public/brand/domain-icons").exists()
    assert not (REPO / "app/static/brand/domain-icons").exists()
    assert list(branding.BUILT_IN) == ["databricks.com"]
    source = (REPO / "app/frontend/src/utils/organizations.ts").read_text()
    assert "domain-icons" not in source


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Example.COM", "example.com"), ("someone@corp.example.org", "corp.example.org"), (".example.com.", "example.com"),
     ("example", ""), ("exa mple.com", ""), ("<b>.com", ""), ("", ""), (None, "")],
)
def test_domains_are_normalized_like_pia(value, expected):
    assert branding.normalize_domain(value) == expected


def test_names_and_marks_reject_markup_and_bad_lengths():
    assert branding.normalize_name("  Example   Games ") == "Example Games"
    assert branding.normalize_name("<script>") == ""
    assert branding.normalize_name("x" * 121) == ""
    assert branding.normalize_monogram("eg") == "EG"
    assert branding.normalize_monogram("TOO LONG") == ""
    assert branding.normalize_monogram("ABCDE") == ""
    assert branding.monogram_for_domain("example.com") == "EX"


def test_logos_are_checked_by_their_bytes_and_svg_is_refused():
    assert branding.logo_type(PNG) == "image/png"
    assert branding.logo_type(JPEG) == "image/jpeg"
    assert branding.logo_type(WEBP) == "image/webp"
    for bad in (SVG, b"GIF89a....", b""):
        with pytest.raises(branding.BrandingRefusal):
            branding.logo_type(bad)
    with pytest.raises(branding.BrandingRefusal, match="256 KB"):
        branding.logo_type(PNG + b"\x00" * branding.MAX_LOGO_BYTES)


def test_unknown_domains_show_initials_and_never_another_organization(client):
    me = client.get("/api/user/organization", headers={"X-Forwarded-Email": "pat@unknown-studio.example"}).json()
    assert me == {"domain": "unknown-studio.example", "name": "unknown-studio.example", "monogram": "UN",
                  "logo_version": None, "source": "unknown"}
    db = client.get("/api/user/organization", headers={"X-Forwarded-Email": "sam@databricks.com"}).json()
    assert (db["name"], db["source"]) == ("Databricks", "built-in")


def test_admin_adds_an_organization_then_its_logo(client, store):
    saved = client.put("/api/settings/branding/organizations", headers=ADMIN,
                       json={"domain": "Example.com", "name": "Example Games"})
    assert saved.status_code == 200
    assert saved.json()["monogram"] == "EX" and store["example.com"]["updated_by"] == "admin@example.com"

    assert client.put("/api/settings/branding/organizations/unnamed.example/logo", headers=ADMIN, content=PNG).status_code == 404
    assert client.put("/api/settings/branding/organizations/example.com/logo", headers=ADMIN, content=SVG).status_code == 400
    assert client.put("/api/settings/branding/organizations/example.com/logo", headers=ADMIN, content=PNG).status_code == 200
    assert base64.b64decode(store["example.com"]["logo_data"]) == PNG

    mine = client.get("/api/user/organization", headers={"X-Forwarded-Email": "pat@example.com"}).json()
    assert mine["name"] == "Example Games" and mine["logo_version"]
    logo = client.get("/api/user/organization/logo", headers={"X-Forwarded-Email": "pat@example.com"})
    assert logo.status_code == 200 and logo.content == PNG and logo.headers["content-type"] == "image/png"
    assert logo.headers["x-content-type-options"] == "nosniff"

    listing = client.get("/api/settings/branding", headers=ADMIN).json()
    assert [o["domain"] for o in listing["organizations"]] == ["databricks.com", "example.com"]

    assert client.delete("/api/settings/branding/organizations/example.com/logo", headers=ADMIN).json() == {"removed": True}
    assert client.get("/api/user/organization/logo", headers={"X-Forwarded-Email": "pat@example.com"}).status_code == 404
    assert client.delete("/api/settings/branding/organizations/example.com", headers=ADMIN).json() == {"removed": True}
    assert "example.com" not in store


def test_invalid_input_and_limits_are_refused(client, store, monkeypatch):
    bad = client.put("/api/settings/branding/organizations", headers=ADMIN, json={"domain": "nodot", "name": "X"})
    assert bad.status_code == 400 and "email domain" in bad.json()["detail"]
    assert client.put("/api/settings/branding/organizations", headers=ADMIN,
                      json={"domain": "a.example", "name": "<x>"}).status_code == 400
    monkeypatch.setattr(branding, "MAX_ORGANIZATIONS", 1)
    assert client.put("/api/settings/branding/organizations", headers=ADMIN, json={"domain": "a.example", "name": "A"}).status_code == 200
    assert client.put("/api/settings/branding/organizations", headers=ADMIN, json={"domain": "b.example", "name": "B"}).status_code == 400


def test_a_store_outage_never_breaks_the_user_menu(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("warehouse down")

    monkeypatch.setattr("backend.db.execute_query", broken)
    monkeypatch.setattr(branding, "_table", lambda: "c.s.app_branding_organizations")
    branding.forget_cache()
    assert branding.organization_for_email("sam@databricks.com")["name"] == "Databricks"
    assert branding.organization_for_email("pat@example.com")["source"] == "unknown"


def test_route_policy_lets_signed_in_users_read_only_their_own_organization():
    from backend.app import app

    async def role(email):
        return {"admin@example.com": "admin", "viewer@example.com": "consumer"}.get(email, "restricted")

    with patch("backend.routers.user._get_user_role", AsyncMock(side_effect=role)):
        c = TestClient(app, raise_server_exceptions=False)
        unassigned = {"X-Forwarded-Email": "new@example.com"}
        assert c.get("/api/user/organization", headers=unassigned).status_code != 403
        for method, path in [("GET", "/api/settings/branding"),
                             ("PUT", "/api/settings/branding/organizations"),
                             ("PUT", "/api/settings/branding/organizations/example.com/logo"),
                             ("DELETE", "/api/settings/branding/organizations/example.com")]:
            assert c.request(method, path, headers=VIEWER).status_code == 403, (method, path)
            assert c.request(method, path, headers=unassigned).status_code == 403, (method, path)


# ── Regression tests for the review findings ──────────────────────────────────

def test_a_mark_that_grows_when_uppercased_is_refused_not_hidden(client, store):
    assert branding.normalize_monogram("ßßßß") == ""
    r = client.put("/api/settings/branding/organizations", headers=ADMIN,
                   json={"domain": "example.com", "name": "Example", "monogram": "ßßßß"})
    assert r.status_code == 400 and store == {}


def test_an_edited_databricks_row_is_an_admin_row_with_logo_controls_and_reset(client, store):
    client.put("/api/settings/branding/organizations", headers=ADMIN,
               json={"domain": "databricks.com", "name": "Databricks Field", "monogram": "DBF"})
    row = next(o for o in client.get("/api/settings/branding", headers=ADMIN).json()["organizations"]
               if o["domain"] == "databricks.com")
    assert (row["source"], row["built_in_default"], row["monogram"]) == ("admin", True, "DBF")
    assert client.put("/api/settings/branding/organizations/databricks.com/logo", headers=ADMIN, content=PNG).status_code == 200
    assert client.delete("/api/settings/branding/organizations/databricks.com", headers=ADMIN).status_code == 200
    restored = client.get("/api/user/organization", headers={"X-Forwarded-Email": "sam@databricks.com"}).json()
    assert (restored["name"], restored["source"]) == ("Databricks", "built-in")


def test_removing_an_unknown_domain_or_its_logo_is_a_404(client):
    assert client.delete("/api/settings/branding/organizations/never.example", headers=ADMIN).status_code == 404
    assert client.delete("/api/settings/branding/organizations/never.example/logo", headers=ADMIN).status_code == 404


def test_uploads_are_capped_while_streaming(client, store):
    client.put("/api/settings/branding/organizations", headers=ADMIN, json={"domain": "example.com", "name": "Example"})

    def chunks():
        for _ in range(8):
            yield b"\x89PNG\r\n\x1a\n" + b"\x00" * (64 * 1024)

    assert client.put("/api/settings/branding/organizations/example.com/logo", headers=ADMIN, content=chunks()).status_code == 413
    bad_header = {**ADMIN, "Content-Length": str(len(PNG))}
    assert client.put("/api/settings/branding/organizations/example.com/logo", headers=bad_header, content=PNG).status_code == 200
    assert "logo_data" in store["example.com"]


def test_an_outage_is_remembered_instead_of_queried_on_every_request(monkeypatch):
    calls = []

    def broken(*_a, **_k):
        calls.append(1)
        raise RuntimeError("warehouse down")

    monkeypatch.setattr("backend.db.execute_query", broken)
    monkeypatch.setattr(branding, "_table", lambda: "c.s.app_branding_organizations")
    branding.forget_cache()
    for _ in range(5):
        assert branding.organization_for_email("pat@example.com")["source"] == "unknown"
    assert len(calls) == 1
    branding.forget_cache()


def test_a_read_that_started_before_a_save_does_not_cache_old_rows(store, monkeypatch):
    store["example.com"] = {"domain": "example.com", "name": "Old", "monogram": "EX", "updated_by": "a", "updated_at": ""}
    real = __import__("backend.db", fromlist=["execute_query"]).execute_query

    def slow(sql, params=None, **kw):
        rows = real(sql, params, **kw)
        store["example.com"]["name"] = "New"  # an admin saves while this read is in flight
        branding.forget_cache()
        return rows

    monkeypatch.setattr("backend.db.execute_query", slow)
    assert branding.stored_organizations()[0]["name"] == "Old"
    monkeypatch.setattr("backend.db.execute_query", real)
    assert branding.stored_organizations()[0]["name"] == "New"


def test_logo_bytes_are_served_from_memory_while_the_version_is_unchanged(client, store, monkeypatch):
    client.put("/api/settings/branding/organizations", headers=ADMIN, json={"domain": "example.com", "name": "Example"})
    client.put("/api/settings/branding/organizations/example.com/logo", headers=ADMIN, content=PNG)
    real = __import__("backend.db", fromlist=["execute_query"]).execute_query
    logo_reads = []

    def counting(sql, params=None, **kw):
        if "logo_data" in sql:
            logo_reads.append(1)
        return real(sql, params, **kw)

    monkeypatch.setattr("backend.db.execute_query", counting)
    for _ in range(3):
        assert client.get("/api/user/organization/logo", headers={"X-Forwarded-Email": "pat@example.com"}).content == PNG
    assert len(logo_reads) == 1
