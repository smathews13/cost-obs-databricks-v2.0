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
| signed_in | Workspace app access; only the caller's own app identity and role |
| viewer | Signed-in user explicitly assigned the Consumer role, or an app admin |
| viewer (redacted) | Same entitlement; infrastructure details are removed for non-admins |
| admin | App owner or admin in app permissions |

| Principal | Meaning |
|---|---|
| app_sp | The app service principal runs the query or call |
| user_oauth | Runs as the signed-in user's forwarded OAuth token; never falls back to the app service principal |
| user_oauth_or_app_sp | Setup steps: the admin's token for grants that need their privileges, else the app service principal |
| user_identity | Reads only the signed-in user's identity |
| none | No data access |

`CAN_USE` is necessary to open the app but does not grant report access. An app
admin must explicitly assign each reader in Settings → User permissions. Reports
use the app's configured workspace scope, not the viewer's personal Unity
Catalog permissions. Viewer report responses (including data used by exports)
always mask identity and SQL fields; admin report masking is configurable.

Delegated Unity Catalog grants require the signed-in app admin's own authority
for the target securable (`GET /api/setup/role-preflight`).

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
