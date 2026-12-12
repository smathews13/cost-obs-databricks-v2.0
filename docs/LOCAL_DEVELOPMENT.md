# Local Development

Local development is for code and unit-test work. It is not a customer
deployment path; customer fresh/upgrade deployment uses DAB.

## Prerequisites

- Python 3.11+
- `uv`
- Node.js or Bun
- a Databricks CLI profile when testing workspace-backed APIs

## Python environment

From the repository root:

```bash
uv sync --extra dev
uv run pytest app/backend/tests
uv run ruff check app setup scripts
uv run ruff format --check app setup scripts
```

For workspace-backed local runs, use an approved CLI profile and export only
the non-secret configuration the route requires:

```bash
export DATABRICKS_CONFIG_PROFILE=<profile>
export DATABRICKS_WAREHOUSE_ID=<warehouse-id>
export COST_OBS_CATALOG=<catalog>
export COST_OBS_SCHEMA=<schema>
export COST_OBS_LAKEBASE_READ=off
uv run uvicorn backend.app:app --app-dir app --host 127.0.0.1 --port 8080
```

Lakebase-backed local testing additionally requires the bound-style Postgres
variables and full `ENDPOINT_NAME`. Do not commit credentials or a customer
endpoint.

## Frontend

```bash
cd app/frontend
bun install --frozen-lockfile
bun run dev
```

Vite runs on port 5173 and proxies `/api` to the backend on port 8080.

Checks:

```bash
bun run lint
bun run test
bun run build
```

The production build writes to `app/static`. Commit that artifact when frontend
source changes. DAB customer deploys serve the committed build.

## Generated documentation

```bash
python3 scripts/check_docs.py
python3 scripts/generate_architecture_pdf.py
python3 scripts/generate_mv_share_runbook.py
python3 scripts/generate_thumbnail.py
```

Use each generator's `--check` mode in verification.

## Identity caveat

A local CLI profile does not reproduce Databricks Apps forwarded headers,
signed-in-user tokens, app roles, or resource bindings. Unit-test those
boundaries with mocks; use a deployed development target for end-to-end
identity testing.
