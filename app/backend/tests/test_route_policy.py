"""P0-03: every route is classified, and the matrix is enforced in middleware."""
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route

from backend import route_policy
from backend.app import app
from backend.route_policy_middleware import RoutePolicyMiddleware

VIEWER = {"X-Forwarded-Email": "viewer@example.com"}
ADMIN = {"X-Forwarded-Email": "admin@example.com"}


async def _role(email):
    return "admin" if email.startswith("admin@") else "consumer"


@pytest.fixture
def client():
    with patch("backend.routers.user._get_user_role", AsyncMock(side_effect=_role)):
        yield TestClient(app, raise_server_exceptions=False)


def _live_routes():
    spec = app.openapi()
    return {(m.upper(), p) for p, ops in spec["paths"].items() for m in ops}


def test_every_route_has_an_explicit_principal_and_role():
    live = _live_routes()
    table = set(route_policy.ROUTES)
    assert live - table == set(), "unclassified routes"
    assert table - live == set(), "stale entries in the route matrix"
    for key, policy in route_policy.ROUTES.items():
        assert policy.principal in route_policy.PRINCIPALS, key
        assert policy.min_role in route_policy.ROLES, key
        assert policy.kind in route_policy.KINDS, key


def test_every_mutation_is_admin_unless_it_is_user_scoped():
    user_scoped = {
        ("POST", "/api/conversational/message"),
        ("POST", "/api/conversational/reply"),
        ("PUT", "/api/settings/usage-tracking"),  # own preference, Databricks accounts only
        ("POST", "/api/prewarm"),  # warms the shared read cache, no state change
    }
    for (method, path), policy in route_policy.ROUTES.items():
        if method in {"POST", "PUT", "PATCH", "DELETE"} and (method, path) not in user_scoped:
            assert policy.min_role == "admin", (method, path)


def test_every_diagnostic_is_admin_only():
    diagnostics = [k for k, p in route_policy.ROUTES.items() if p.kind == "diagnostic"]
    assert len(diagnostics) >= 15
    assert all(route_policy.ROUTES[k].min_role == "admin" for k in diagnostics)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        # diagnostics
        ("GET", "/api/debug/run"),
        ("GET", "/api/debug/lakebase-info"),
        ("GET", "/api/health/detailed"),
        ("GET", "/api/debug-env"),
        ("GET", "/api/setup-diag"),
        ("GET", "/api/query-diag"),
        ("GET", "/api/billing-diag"),
        ("GET", "/api/genie-cost/diagnostics"),
        ("GET", "/api/aiml/debug-ml-clusters"),
        ("GET", "/api/deployment-path/diagnostics"),
        # settings
        ("GET", "/api/settings"),
        ("GET", "/api/settings/resources"),
        ("GET", "/api/settings/cloud-connections"),
        ("GET", "/api/settings/webhook"),
        ("POST", "/api/settings/webhook"),
        ("POST", "/api/settings/user-permissions"),
        ("PUT", "/api/settings"),
        ("POST", "/api/cache/clear"),
        # budgets
        ("GET", "/api/budget/dashboard"),
        ("GET", "/api/budget/policies"),
        # SCIM
        ("GET", "/api/users-groups/user-detail/someone@example.com"),
        ("GET", "/api/users-groups/debug-groups"),
        ("GET", "/api/users-groups/report-config"),
        # setup
        ("POST", "/api/setup/create-tables"),
        ("POST", "/api/setup/grant-sp-system-access"),
        ("GET", "/api/setup/readiness"),
    ],
)
def test_viewer_is_denied_admin_routes(client, method, path):
    if (method, path) not in route_policy.ROUTES and not route_policy.policy_for(method, path):
        pytest.skip(f"{path} not mounted in this build")
    response = client.request(method, path, headers=VIEWER)
    assert response.status_code == 403, (method, path, response.status_code)


def test_viewer_reads_dashboards_and_ask_genie_never_uses_the_app_principal(client):
    policy = route_policy.policy_for("GET", "/api/billing/summary")
    assert policy.min_role == "viewer" and policy.principal == "app_sp"
    for path in ("/api/conversational/message", "/api/conversational/reply"):
        ask = route_policy.policy_for("POST", path)
        assert ask.principal == "user_oauth" and ask.min_role == "viewer"
    # A viewer without a forwarded OAuth token is refused, not served as the app SP.
    response = client.post("/api/conversational/message", headers=VIEWER, json={"message": "hi"})
    assert response.status_code in (401, 403, 503)


def test_missing_or_untrusted_identity_is_refused(client, monkeypatch):
    assert client.get("/api/billing/summary").status_code == 401
    monkeypatch.delenv("COST_OBS_TRUST_FORWARDED_IDENTITY", raising=False)
    monkeypatch.delenv("DATABRICKS_APP_NAME", raising=False)
    # Outside Databricks Apps, a client-supplied identity header is not trusted.
    assert client.get("/api/settings/resources", headers=ADMIN).status_code == 401
    monkeypatch.setenv("DATABRICKS_APP_NAME", "cost-obs")
    assert route_policy.trusted_email({"x-forwarded-email": "admin@example.com"}) == "admin@example.com"


def test_public_and_unknown_routes(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/does-not-exist", headers=ADMIN).status_code == 404


def _mini_app(payload, path):
    async def handler(_request):
        return JSONResponse(payload)

    return RoutePolicyMiddleware(Starlette(routes=[Route(path, handler)]))


def test_viewer_redacted_responses_hide_infrastructure_for_viewers_only():
    payload = {
        "status": "warm",
        "warehouse_id": "abc123",
        "inventory": {"space_count": 2, "spaces": [{"title": "Finance"}]},
        "sp_client_id": "uuid",
    }
    path = "/api/genie-cost/dashboard-bundle"
    with patch("backend.routers.user._get_user_role", AsyncMock(side_effect=_role)):
        mini = TestClient(_mini_app(payload, path))
        viewer = mini.get(path, headers=VIEWER).json()
        admin = mini.get(path, headers=ADMIN).json()
    assert viewer == {"status": "warm", "inventory": {"space_count": 2}}
    assert admin == payload


def test_diagnostics_are_credential_redacted_even_for_admins():
    payload = {
        "host": "https://example.cloud.databricks.com",
        "token": "dapi" + "0123456789abcdef" * 2,
        "has_token": True,
        "detail": "Authorization: Bearer abc.def",
        "nested": {"client_secret": "s"},
    }
    path = "/api/debug-env"
    with patch("backend.routers.user._get_user_role", AsyncMock(side_effect=_role)):
        body = TestClient(_mini_app(payload, path)).get(path, headers=ADMIN).json()
    assert body["token"] == "[redacted]" and body["nested"]["client_secret"] == "[redacted]"
    assert body["has_token"] is True and "Bearer abc" not in body["detail"]
    assert body["host"] == payload["host"]


def test_static_and_conversational_scopes_are_distinct_and_visible(client):
    with patch("backend.workspace_filter.get_configured_workspace_ids", return_value=["1", "2"]):
        body = client.get("/api/user/scope", headers=VIEWER).json()
    assert body["static_report"]["principal"] == "app_service_principal"
    assert body["static_report"]["coverage"] == "selected_workspaces"
    assert body["static_report"]["workspace_count"] == 2
    assert body["ask_genie"]["principal"] == "signed_in_user"
    assert body["ask_genie"]["identity"] in ("viewer@example.com", "[masked identity]")
    with patch("backend.workspace_filter.get_configured_workspace_ids", return_value=[]):
        body = client.get("/api/user/scope", headers=VIEWER).json()
    assert body["static_report"]["coverage"] == "all_workspaces"


def test_pdf_export_states_the_report_scope():
    from pathlib import Path

    source = (Path(__file__).parents[2] / "frontend" / "src" / "utils" / "pdfExport.ts").read_text()
    assert "REPORT_SCOPE_LINE" in source and "app service principal" in source


class _Me:
    def __init__(self, user, groups):
        self.user_name = user
        self.groups = [type("G", (), {"display": g})() for g in groups]


class _Client:
    def __init__(self, user="admin@example.com", groups=("users",), metastore_owner="metastore-admins", catalog_owner=None):
        self.current_user = type("CU", (), {"me": lambda _s: _Me(user, groups)})()
        self.metastores = type("M", (), {"summary": lambda _s: type("S", (), {"owner": metastore_owner})()})()
        self.catalogs = type("C", (), {"get": lambda _s, name: type("Cat", (), {"owner": catalog_owner})()})()


def test_role_preflight_reports_missing_roles_before_mutation():
    from backend import role_preflight

    result = role_preflight.preflight("tok", "app_cat", client=_Client(groups=("users",)))
    assert result["roles"]["workspace_admin"] is False
    assert result["roles"]["metastore_admin"] is False
    assert result["actions"]["grant-sp-system-access"]["missing"] == ["metastore_admin"]
    assert result["actions"]["ensure-catalog"]["missing"] == ["metastore_admin_or_catalog_owner"]
    assert result["actions"]["grant-sp-audit-access"]["unknown"] == ["account_admin"]
    assert result["actions"]["create-tables"]["allowed"] is True

    ok = role_preflight.preflight("tok", "app_cat", client=_Client(groups=("admins", "metastore-admins")))
    assert ok["roles"]["workspace_admin"] is True and ok["roles"]["metastore_admin"] is True
    assert ok["actions"]["grant-sp-system-access"]["allowed"] is True


def test_role_preflight_without_a_user_token_never_uses_the_app_principal():
    from backend import role_preflight

    roles = role_preflight.caller_roles("")
    assert roles["token_present"] is False
    assert roles["metastore_admin"] is None and roles["workspace_admin"] is None


def test_privileged_setup_step_returns_412_before_changing_anything(client):
    from backend import role_preflight

    def no_roles(*_a, **_k):
        return {"identity": "admin@example.com", "workspace_admin": True, "metastore_admin": False,
                "catalog_owner": False, "account_admin": None, "token_present": True}

    with patch.object(role_preflight, "caller_roles", side_effect=no_roles), \
            patch("backend.routers.setup.get_catalog_schema", return_value=("app_cat", "app_sch")), \
            patch("backend.db.get_user_workspace_client", side_effect=AssertionError("must not mutate")):
        response = client.post("/api/setup/grant-catalog-access", headers=ADMIN)
    assert response.status_code == 412
    assert response.json()["detail"]["missing_roles"] == ["metastore_admin_or_catalog_owner"]


def test_published_route_matrix_matches_the_enforced_table():
    import importlib.util
    from pathlib import Path

    root = Path(__file__).parents[3]
    spec = importlib.util.spec_from_file_location("gen", root / "scripts" / "generate_route_matrix.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    assert (root / "docs" / "ROUTE_POLICY.md").read_text(encoding="utf-8") == gen.render(), (
        "Run: python scripts/generate_route_matrix.py"
    )
