"""Write docs/ROUTE_POLICY.md from backend.route_policy (the enforced matrix)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app")]

from backend.route_policy import ROUTES  # noqa: E402

HEADER = """# API route role matrix

Generated from `app/backend/route_policy.py` by `scripts/generate_route_matrix.py`;
the middleware enforces exactly this table and refuses any route not listed.
A test fails if this file is out of date.

| Role | Who |
|---|---|
| public | Anyone who can reach the app; no data |
| viewer | Any signed-in app user (workspace CAN_USE on the app) |
| viewer (redacted) | Any signed-in user; IDs, hosts, service principals, deployers and Genie space lists are removed for non-admins |
| admin | App owner or admin in app permissions |

| Principal | Meaning |
|---|---|
| app_sp | The app service principal runs the query or call |
| user_oauth | Runs as the signed-in user's forwarded OAuth token; never falls back to the app service principal |
| user_oauth_or_app_sp | Setup steps: the admin's token for grants that need their privileges, else the app service principal |
| user_identity | Reads only the signed-in user's identity |
| none | No data access |

Setup steps also check the signed-in admin's workspace, metastore and catalog
roles before changing anything (`GET /api/setup/role-preflight`); account admin
is needed only for audit-log access.

| Method | Path | Principal | Minimum role | Kind |
|---|---|---|---|---|
"""


def render() -> str:
    rows = []
    for (method, path), policy in sorted(ROUTES.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        role = "viewer (redacted)" if policy.min_role == "viewer_redacted" else policy.min_role
        rows.append(f"| {method} | `{path}` | {policy.principal} | {role} | {policy.kind} |")
    return HEADER + "\n".join(rows) + "\n"


if __name__ == "__main__":
    (ROOT / "docs" / "ROUTE_POLICY.md").write_text(render(), encoding="utf-8")
    print(f"wrote docs/ROUTE_POLICY.md ({len(ROUTES)} routes)")
