"""
Shared setup library for cost-obs V2 onboarding notebooks.

Each function maps to one task in the cost_obs_setup Databricks job:
  validate()           → 01_validate_prereqs
  bootstrap_lakebase() → 02_lakebase_bootstrap
  build_gold()         → 02c_build_gold
  seed_genie()         → 03_seed_genie
  setup_usage_policy() → 04_usage_policy_setup
  verify()             → 05_post_setup_verify

All functions are idempotent. They check setup_state in Lakebase before
running and write a completion marker on success.
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Generator
from uuid import uuid4

import psycopg
from databricks.sdk import WorkspaceClient
from psycopg import sql as pg_sql

# ---------------------------------------------------------------------------
# Connection helpers
# ---------------------------------------------------------------------------

def _get_workspace_client() -> WorkspaceClient:
    return WorkspaceClient()


def _resolve_lakebase_env() -> None:
    """Derive Lakebase connection env vars from the SDK when the App resource
    binding hasn't injected them (e.g. when running as a setup job task).

    Requires ENDPOINT_NAME to be set to the full endpoint path, e.g.
    ``projects/<name>/branches/production/endpoints/primary``.
    Populates PGHOST, PGDATABASE, PGUSER if they are absent.
    """
    if os.environ.get("PGHOST"):
        return  # already injected by App runtime binding — nothing to do
    endpoint_name = os.environ.get("ENDPOINT_NAME", "")
    if not endpoint_name:
        return
    w = _get_workspace_client()
    try:
        # Use raw API to avoid SDK version dependency — w.postgres may not exist
        # on older SDK versions bundled with the workspace runtime.
        ep = w.api_client.do("GET", f"/api/2.0/postgres/{endpoint_name}")
        host = (ep.get("status") or {}).get("hosts", {}).get("host", "")
        if host:
            os.environ["PGHOST"] = host
    except Exception as e:
        print(f"[_resolve_lakebase_env] WARNING: could not resolve PGHOST: {e}")
    os.environ.setdefault("PGDATABASE", "databricks_postgres")
    if not os.environ.get("PGUSER"):
        try:
            me = w.current_user.me()
            # Lakebase maps the JWT sub claim to a PG role. For human users the
            # sub is the email address; for service principals it is their client UUID.
            pguser = me.user_name or ""
            if pguser:
                os.environ["PGUSER"] = pguser
        except Exception as e:
            print(f"[_resolve_lakebase_env] WARNING: could not determine PGUSER: {e}")


def _get_pg_conn_str() -> str:
    _resolve_lakebase_env()
    host = os.environ["PGHOST"]
    port = os.environ.get("PGPORT", "5432")
    database = os.environ["PGDATABASE"]
    user = os.environ.get("PGUSER", "token")
    sslmode = os.environ.get("PGSSLMODE", "require")
    schema = os.environ.get("COST_OBS_SCHEMA", "cost_obs")
    return (
        f"host={host} port={port} dbname={database} user={user} sslmode={sslmode} "
        f"options='-c search_path={schema}'"
    )


def _make_oauth_connection(conn_str: str) -> psycopg.Connection:
    """Open a psycopg connection using a fresh OAuth token."""
    w = _get_workspace_client()
    endpoint_name = os.environ["ENDPOINT_NAME"]
    # POST /api/2.0/postgres/credentials with {"endpoint": "<full_path>"}
    resp = w.api_client.do(
        "POST", "/api/2.0/postgres/credentials", body={"endpoint": endpoint_name}
    )
    token = resp.get("token", "")
    return psycopg.connect(conn_str, password=token)


@contextmanager
def pg_conn() -> Generator[psycopg.Connection, None, None]:
    conn_str = _get_pg_conn_str()
    conn = _make_oauth_connection(conn_str)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# setup_state helpers
# ---------------------------------------------------------------------------

# Release recorded in setup_state so support can tell which setup ran.
SETUP_VERSION = "2.1"

_SETUP_STATE_DDL = """
CREATE TABLE IF NOT EXISTS public.setup_state (
    step        TEXT PRIMARY KEY,
    completed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    metadata    JSONB
);
"""


def _ensure_setup_state(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(_SETUP_STATE_DDL)


def _is_step_done(conn: psycopg.Connection, step: str) -> bool:
    _ensure_setup_state(conn)
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM public.setup_state WHERE step = %s", (step,))
        return cur.fetchone() is not None


def _mark_step_done(conn: psycopg.Connection, step: str, metadata: dict | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.setup_state (step, completed_at, metadata)
            VALUES (%s, %s, %s)
            ON CONFLICT (step) DO UPDATE
              SET completed_at = EXCLUDED.completed_at,
                  metadata = EXCLUDED.metadata
            """,
            (step, datetime.now(timezone.utc), psycopg.types.json.Jsonb(metadata or {})),
        )


# ---------------------------------------------------------------------------
# Task implementations
# ---------------------------------------------------------------------------

def _probe_existing_deployment(w: WorkspaceClient) -> dict:
    """Return signals used to distinguish a fresh deploy from a 1.1 upgrade.

    The reliable discriminator is whether a prior cost-obs deployment already
    built its materialized views in the target schema — `daily_usage_summary`
    is created by the 1.x app and persists. We deliberately do NOT key off the
    Lakebase `setup_state` table: it is a v2-only artifact that gets populated
    by earlier tasks *during the current run*, so its presence indicates
    "v2 setup has run before", not "a 1.1 deployment exists".
    """
    catalog = os.environ["COST_OBS_CATALOG"]
    schema = os.environ["COST_OBS_SCHEMA"]
    wh_id = os.environ["DATABRICKS_WAREHOUSE_ID"]

    signals: dict = {"has_v1_mv": False}

    try:
        resp = w.statement_execution.execute_statement(
            warehouse_id=wh_id,
            statement=(
                f"SELECT COUNT(*) FROM system.information_schema.tables "
                f"WHERE table_catalog = '{catalog}' "
                f"AND table_schema = '{schema}' "
                f"AND table_name = 'daily_usage_summary'"
            ),
            wait_timeout="30s",
        )
        state = getattr(getattr(getattr(resp, "status", None), "state", None), "value", None) or str(
            getattr(getattr(resp, "status", None), "state", "") or ""
        )
        if "SUCCEEDED" not in str(state).upper():
            raise RuntimeError(f"probe statement did not finish (state={state})")
        rows = (resp.result.data_array or []) if resp.result else []
        if not rows:
            raise RuntimeError("probe statement returned no rows")
        signals["has_v1_mv"] = int(rows[0][0]) > 0
    except Exception as exc:
        # Fail closed: guessing "fresh" would skip the v1 migration and rebuild
        # gold over the v1 schema.
        raise RuntimeError(
            "Could not tell whether a v1 install exists in "
            f"{catalog}.{schema} ({exc}). Set DEPLOYMENT_MODE to 'fresh' or "
            "'migrate' (the -t fresh and -t upgrade targets do this) and rerun."
        ) from exc

    return signals


def detect_deployment_mode() -> str:
    """Resolve `DEPLOYMENT_MODE` to a concrete "fresh" or "migrate" value.

    Reads the bundle-variable-driven env var, then probes real state when set
    to "auto" (default). Each setup task calls this independently — the probe
    is idempotent and does not rely on the resolved value propagating across
    task processes (base_parameters carry the raw "auto"/"fresh"/"migrate").
    """
    raw = (os.environ.get("DEPLOYMENT_MODE") or "auto").strip().lower()
    if raw in ("fresh", "migrate"):
        print(f"[detect_deployment_mode] Operator override: {raw}")
        return raw
    if raw != "auto":
        print(
            f"[detect_deployment_mode] Unknown DEPLOYMENT_MODE={raw!r}; treating as 'auto'."
        )

    signals = _probe_existing_deployment(_get_workspace_client())
    mode = "migrate" if signals["has_v1_mv"] else "fresh"
    print(f"[detect_deployment_mode] Detected mode={mode} (signals={signals})")
    return mode


def validate() -> None:
    """Check env vars, UC permissions, and warehouse connectivity."""
    # PGHOST/PGDATABASE/PGUSER are derived from the SDK if missing (job task path)
    _resolve_lakebase_env()
    required = ["ENDPOINT_NAME", "DATABRICKS_WAREHOUSE_ID", "COST_OBS_CATALOG", "COST_OBS_SCHEMA"]
    missing = [v for v in required if not os.environ.get(v)]
    if missing:
        raise EnvironmentError(f"Missing required environment variables: {missing}")

    # Verify warehouse is reachable via SDK
    w = _get_workspace_client()
    try:
        import databricks.sdk as _sdk
        sdk_ver = getattr(_sdk, "__version__", "unknown")
    except Exception:
        sdk_ver = "unknown"
    has_postgres = hasattr(w, "postgres")
    print(f"[validate] databricks-sdk={sdk_ver} hasattr(w.postgres)={has_postgres}")
    wh_id = os.environ["DATABRICKS_WAREHOUSE_ID"]
    wh = w.warehouses.get(wh_id)
    print(f"[validate] Warehouse '{wh.name}' ({wh_id}) — state: {wh.state}")

    # Verify Lakebase connectivity
    with pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            version = cur.fetchone()[0]
            print(f"[validate] Lakebase connected — {version}")

    # Decide fresh install vs 1.1 migration (for logging here; each downstream
    # task re-probes independently since env vars don't cross task processes).
    mode = detect_deployment_mode()
    if mode == "migrate":
        print(
            "[validate] Migration mode: existing 1.1 state detected. "
            "Existing MVs are reused (incremental gold); Lakebase + Genie are created."
        )
    else:
        print("[validate] Fresh install mode: no prior cost-obs state detected.")

    print("[validate] All prerequisites satisfied.")


def _ensure_app_on_sys_path() -> None:
    """Put the bundled app package on sys.path so setup can reuse gold builders.

    Workspace layout: ``.../files/setup/python`` and ``.../files/app``.
    Local layout: ``<repo>/setup/python`` and ``<repo>/app``.
    """
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    files_root = os.path.dirname(os.path.dirname(here))
    app_dir = os.path.join(files_root, "app")
    if os.path.isdir(app_dir) and app_dir not in sys.path:
        sys.path.insert(0, app_dir)


def _gold_lookback_days() -> int:
    raw = (os.environ.get("LOOKBACK_DAYS") or "180").strip()
    try:
        days = int(raw)
    except ValueError:
        days = 180
    return max(1, min(days, 730))


def _gold_hard_errors(results: dict) -> list[str]:
    errors: list[str] = []
    for name, status in results.items():
        if name.startswith("__"):
            continue
        if isinstance(status, str) and status.startswith("error"):
            errors.append(f"{name}: {status}")
    return errors


def build_gold(*, _create_mvs=None, _sync_all=None) -> None:
    """Build warehouse gold and copy dashboard aggregates into Lakebase.

    Fresh: full CREATE OR REPLACE of MVs + gold, then Lakebase load.
    Migrate: reuse existing MVs (incremental MERGE), create any missing v2
    gold tables, then a full Lakebase backfill so dashboards do not wait on
    a Settings rebuild.
    """
    _resolve_lakebase_env()
    catalog = os.environ["COST_OBS_CATALOG"]
    schema = os.environ["COST_OBS_SCHEMA"]
    lookback = _gold_lookback_days()
    mode = detect_deployment_mode()
    force_full = mode == "fresh"

    with pg_conn() as conn:
        already_built = _is_step_done(conn, "build_gold")
    if already_built:
        try:
            _verify_lakebase_has_gold()
        except (RuntimeError, psycopg.errors.UndefinedTable) as exc:
            print(f"[build_gold] Marker present but gold copy is missing ({exc}) — re-running.")
        else:
            _grant_built_gold_to_app(catalog, schema)
            print("[build_gold] Already complete — refreshed object grants without rebuilding.")
            return

    print(
        f"[build_gold] mode={mode} catalog={catalog} schema={schema} "
        f"lookback_days={lookback} force_full={force_full}"
    )

    create_mvs = _create_mvs
    sync_all = _sync_all
    if create_mvs is None or sync_all is None:
        _ensure_app_on_sys_path()
        from backend.lakebase_sync import sync_all_aggregates
        from backend.materialized_views import create_materialized_views
        create_mvs = create_mvs or create_materialized_views
        sync_all = sync_all or sync_all_aggregates

    results = create_mvs(
        catalog=catalog,
        schema=schema,
        lookback_days=lookback,
        force_full_rebuild=force_full,
    )
    if not isinstance(results, dict):
        raise RuntimeError(f"Gold build returned unexpected result: {results!r}")
    if results.get("error"):
        raise RuntimeError(f"Gold build refused: {results['error']}")
    hard = _gold_hard_errors(results)
    if hard:
        raise RuntimeError("Gold build failed for required tables: " + "; ".join(hard))

    table_status = {
        k: v for k, v in results.items() if not str(k).startswith("__") and isinstance(v, str)
    }
    print(f"[build_gold] warehouse tables: {table_status}")

    # Fresh already full-syncs inside create_materialized_views. Migrate uses
    # incremental MV refresh, so Lakebase still needs a one-time full copy.
    sync_summary = results.get("lakebase_sync")
    if mode == "migrate" or not sync_summary or (
        isinstance(sync_summary, dict) and sync_summary.get("skipped")
    ):
        sync_summary = sync_all(catalog, schema, full=True)
        print(f"[build_gold] lakebase_sync (full): {sync_summary}")
    else:
        print(f"[build_gold] lakebase_sync: {sync_summary}")
    _require_successful_lakebase_sync(sync_summary)
    _grant_built_gold_to_app(catalog, schema)

    with pg_conn() as conn:
        _mark_step_done(conn, "build_gold", {
            "mode": mode,
            "catalog": catalog,
            "schema": schema,
            "lookback_days": lookback,
            "force_full": force_full,
            "tables": table_status,
        })
    print("[build_gold] Complete.")


def _get_app_sp_identities() -> tuple[str, str]:
    """Return (oauth_role, scim_id) for the app service principal.

    Lakebase OAuth `current_user` is the app SP *client UUID*, not the SCIM
    numeric id. Grants must target that UUID or the app connects but has
    USAGE/CREATE = false on the working schema.
    """
    w = _get_workspace_client()
    app_name = os.environ.get("APP_NAME", "").strip()
    if app_name:
        # A bundle job's ambient OAuth client can be the job runner, not the app
        # receiving the grants. Prefer the app named by the bundle task.
        app = w.api_client.do("GET", f"/api/2.0/apps/{app_name}")
        client_id = (app.get("service_principal_client_id") or "").strip()
        if not client_id:
            raise RuntimeError(f"App '{app_name}' has no service_principal_client_id")
    else:
        client_id = os.environ.get("DATABRICKS_CLIENT_ID", "").strip()
        if not client_id:
            raise EnvironmentError(
                "DATABRICKS_CLIENT_ID not set and APP_NAME not set — cannot derive SP UUID"
            )
    sps = list(w.service_principals.list(filter=f"applicationId eq {client_id}"))
    if not sps:
        raise RuntimeError(f"Service principal with client_id={client_id} not found in workspace")
    return client_id, str(sps[0].id)


def _get_app_sp_uuid() -> str:
    """OAuth role name the app actually logs in as (SP client UUID)."""
    client_id, _scim_id = _get_app_sp_identities()
    return client_id


def _warehouse_query(statement: str, *, wait_timeout: str = "30s"):
    """Run a SQL warehouse statement as the setup identity and return data_array."""
    from databricks.sdk.service.sql import StatementState

    w = _get_workspace_client()
    wh_id = os.environ["DATABRICKS_WAREHOUSE_ID"]
    stmt = w.statement_execution.execute_statement(
        warehouse_id=wh_id,
        statement=statement,
        wait_timeout=wait_timeout,
    )
    for _ in range(30):
        state = getattr(stmt.status, "state", None) if stmt.status else None
        if state in (
            StatementState.SUCCEEDED,
            StatementState.FAILED,
            StatementState.CANCELED,
            StatementState.CLOSED,
        ):
            break
        time.sleep(2)
        stmt = w.statement_execution.get_statement(stmt.statement_id)
    state = getattr(stmt.status, "state", None) if stmt.status else None
    if state != StatementState.SUCCEEDED:
        err = getattr(stmt.status, "error", None) if stmt.status else None
        raise RuntimeError(f"Warehouse statement failed ({state}): {err or statement}")
    return (stmt.result.data_array or []) if stmt.result else []


def _grant_app_sp_uc_privileges() -> None:
    """Grant namespace access and creation in the dedicated app schema.

    The installer builds the initial tables; the app can also build new tables.
    SELECT and MODIFY on installer-created objects are granted after the build.
    """
    catalog = _uc_ident(os.environ["COST_OBS_CATALOG"])
    schema = _uc_ident(os.environ["COST_OBS_SCHEMA"])
    sp_uuid = _uc_ident(_get_app_sp_uuid())
    _warehouse_query(f"CREATE SCHEMA IF NOT EXISTS {catalog}.{schema}")
    grants = (
        f"GRANT USE CATALOG ON CATALOG {catalog} TO {sp_uuid}",
        f"GRANT USE SCHEMA ON SCHEMA {catalog}.{schema} TO {sp_uuid}",
        f"GRANT CREATE TABLE ON SCHEMA {catalog}.{schema} TO {sp_uuid}",
    )
    for sql in grants:
        _warehouse_query(sql)
        print(f"[bootstrap_lakebase] {sql}")


def _uc_ident(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _uc_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


# Existing v1 state/fallback tables can predate the setup job. The app can
# create missing tables itself; never grant a customer-defined table implicitly.
_UC_LEGACY_TABLES = frozenset({
    "app_alert_thresholds", "app_cloud_connections", "app_mv_refresh_state",
    "app_pricing_settings", "app_refresh_log", "app_response_cache",
    "app_schedule_settings", "app_settings", "app_workspace_filter",
    "actual_bronze", "actuals_bronze", "actuals_gold", "actuals_silver",
    "use_cases", "use_case_objects",
})


def _grant_warehouse_gold(catalog: str, schema: str, role: str, tables: set[str]) -> None:
    """Grant only known app objects that exist, including pre-upgrade objects."""
    write_tables = tables | _UC_LEGACY_TABLES
    reads = {"dbsql_cost_per_query_prpr"} | {f"{t}__unified" for t in tables}
    allowed = write_tables | reads
    names = ", ".join(_uc_string(t) for t in sorted(allowed))
    rows = _warehouse_query(
        "SELECT table_name, table_type, table_owner FROM system.information_schema.tables "
        f"WHERE table_catalog = {_uc_string(catalog)} AND table_schema = {_uc_string(schema)} "
        f"AND table_name IN ({names})"
    )
    for name, kind, owner in rows:
        if name not in allowed or owner == role:
            continue
        # A legacy table name may refer to a view. Never request MODIFY on a view
        # or on a shared/foreign object.
        access = "SELECT"
        if name in write_tables and kind in ("MANAGED", "EXTERNAL", "MANAGED_SHALLOW_CLONE"):
            access += ", MODIFY"
        target = ".".join(map(_uc_ident, (catalog, schema, name)))
        object_type = "VIEW" if kind == "VIEW" else "TABLE"
        _warehouse_query(f"GRANT {access} ON {object_type} {target} TO {_uc_ident(role)}")


def _grant_built_gold_to_app(catalog: str, schema: str) -> None:
    """Bridge the installer/app ownership split without schema-wide DML."""
    _ensure_app_on_sys_path()
    from backend.lakebase_sync import _SYNC_EXCLUDE, _SYNC_STATE_TABLE
    from backend.materialized_views import _TABLE_REFRESH_CONFIG, CORE_GOLD_CREATE, EXTRA_CREATE

    oauth_role, scim_id = _get_app_sp_identities()
    _grant_warehouse_gold(catalog, schema, oauth_role, set(CORE_GOLD_CREATE) | set(EXTRA_CREATE))
    with pg_conn() as conn:
        _grant_pg_objects_to_roles(
            conn,
            _pg_gold_schema(),
            (set(_TABLE_REFRESH_CONFIG) - _SYNC_EXCLUDE) | {_SYNC_STATE_TABLE},
            list(dict.fromkeys([oauth_role, scim_id])),
        )


def _require_successful_lakebase_sync(summary: object) -> None:
    """Fail setup when gold did not actually land in Lakebase."""
    if not isinstance(summary, dict) or summary.get("skipped"):
        reason = summary.get("reason") if isinstance(summary, dict) else summary
        raise RuntimeError(
            f"Lakebase gold copy was skipped ({reason}). "
            "The dashboard cannot serve spend until Lakebase sync succeeds."
        )
    ok = int(summary.get("ok") or 0)
    total = int(summary.get("total") or 0)
    tables = summary.get("tables") or {}
    required_errors: list[str] = []
    if isinstance(tables, dict) and tables:
        optional = set()
        try:
            from backend.materialized_views import OPTIONAL_GOLD_TABLES
            optional = set(OPTIONAL_GOLD_TABLES)
        except Exception:
            optional = {
                "daily_ai_gateway",
                "daily_cloud_actuals",
                "daily_azure_actuals",
                "daily_gcp_actuals",
                "use_case_dashboard_objects",
            }
        optional.add("dbsql_cost_per_query")
        for name, rec in tables.items():
            if name in optional:
                continue
            if isinstance(rec, dict) and rec.get("error"):
                required_errors.append(f"{name}: {rec['error']}")
        usage = tables.get("daily_usage_summary")
        if not isinstance(usage, dict) or usage.get("error"):
            required_errors.append("daily_usage_summary did not copy")
    elif ok < total or ok == 0:
        required_errors.append(f"synced {ok}/{total} tables")
    if required_errors:
        raise RuntimeError(
            "Lakebase gold copy incomplete: " + "; ".join(required_errors)
        )


def _grant_setup_state_to_role(conn: psycopg.Connection, role: str) -> None:
    """Let the app read setup markers (deployment path, setup version) and
    record its own setup_complete. setup_state lives in public, outside the
    schemas granted above."""
    with conn.cursor() as cur:
        target = pg_sql.Identifier(role)
        cur.execute(pg_sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(target))
        cur.execute(pg_sql.SQL("GRANT SELECT, INSERT, UPDATE ON public.setup_state TO {}").format(target))


def _grant_pg_schema_to_role(conn: psycopg.Connection, schema_name: str, role: str) -> None:
    """Let the app resolve and create objects in its dedicated schema."""
    with conn.cursor() as cur:
        cur.execute(pg_sql.SQL("GRANT USAGE, CREATE ON SCHEMA {} TO {}").format(
            pg_sql.Identifier(schema_name), pg_sql.Identifier(role),
        ))


_PG_STATE_TABLES = frozenset({
    "setup_state", "app_config", "build_progress", "alerts", "alert_events",
    "user_permissions", "tagging_rules", "workspace_cache", "cloud_connections", "response_cache",
})


def _grant_pg_objects_to_roles(
    conn: psycopg.Connection, schema: str, tables: set[str] | frozenset[str], roles: list[str]
) -> None:
    """Grant managed tables and only sequences owned by their columns."""
    with conn.cursor() as cur:
        cur.execute(
            """
            WITH app_tables AS (
                SELECT c.oid, c.relname, c.relowner
                FROM pg_catalog.pg_class c
                JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s AND c.relname::text = ANY(%s)
                  AND c.relkind IN ('r', 'p')
            )
            SELECT 'table', relname, pg_catalog.pg_get_userbyid(relowner) FROM app_tables
            UNION ALL
            SELECT 'sequence', s.relname, pg_catalog.pg_get_userbyid(s.relowner)
            FROM app_tables t
            JOIN pg_catalog.pg_depend d ON d.refobjid = t.oid AND d.refobjsubid > 0
                AND d.classid = 'pg_catalog.pg_class'::regclass
                AND d.refclassid = 'pg_catalog.pg_class'::regclass AND d.deptype IN ('a', 'i')
            JOIN pg_catalog.pg_class s ON s.oid = d.objid AND s.relkind = 'S'
            JOIN pg_catalog.pg_namespace n ON n.oid = s.relnamespace AND n.nspname = %s
            ORDER BY 1, 2
            """,
            (schema, sorted(tables), schema),
        )
        for kind, name, owner in cur.fetchall():
            grantees = [pg_sql.Identifier(role) for role in roles if role != owner]
            if not grantees:
                continue
            grant = (
                "GRANT USAGE ON SEQUENCE {} TO {}"
                if kind == "sequence"
                else "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {} TO {}"
            )
            cur.execute(pg_sql.SQL(grant).format(
                pg_sql.Identifier(schema, name), pg_sql.SQL(", ").join(grantees),
            ))


def _pg_gold_schema() -> str:
    return os.environ.get("COST_OBS_PG_GOLD_SCHEMA", "cost_obs_gold")


_INITIAL_SCHEMA_SQL = (
    Path(__file__).parent.parent.parent
    / "migrations"
    / "lakebase"
    / "001_initial_schema.sql"
)


def _run_migration_file(conn: psycopg.Connection, path: Path) -> None:
    """Execute a SQL migration file as a single transaction."""
    with open(path) as f:
        sql = f.read()
    with conn.cursor() as cur:
        cur.execute(sql)
    print(f"[bootstrap_lakebase] Ran migration: {path}")


def _ensure_endpoint_scale_to_zero() -> None:
    """Apply 0.5–4 CU + 5-minute suspend on the existing primary endpoint.

    DAB `default_endpoint_settings` only affect newly created endpoints.
    Production branches stay awake unless we patch the live endpoint too.
    """
    endpoint = os.environ.get("ENDPOINT_NAME", "")
    if not endpoint:
        print("[bootstrap_lakebase] ENDPOINT_NAME unset — skipping scale-to-zero")
        return
    w = _get_workspace_client()
    try:
        w.api_client.do(
            "PATCH",
            f"/api/2.0/postgres/{endpoint}",
            query={
                "update_mask": (
                    "spec.autoscaling_limit_min_cu,"
                    "spec.autoscaling_limit_max_cu,"
                    "spec.suspend_timeout_duration"
                )
            },
            body={
                "spec": {
                    "autoscaling_limit_min_cu": 0.5,
                    "autoscaling_limit_max_cu": 4.0,
                    "suspend_timeout_duration": "300s",
                }
            },
        )
        print("[bootstrap_lakebase] Endpoint scale-to-zero set (0.5–4 CU, 300s suspend)")
    except Exception as e:
        print(f"[bootstrap_lakebase] WARNING: could not set scale-to-zero: {e}")


def _ensure_initial_owner(conn: psycopg.Connection) -> tuple[str, bool]:
    """Atomically bind a fresh install to the bundle installer."""

    installer = os.environ.get("INSTALLER_EMAIL", "").strip().lower()
    if not installer or "@" not in installer or len(installer) > 320:
        raise EnvironmentError(
            "INSTALLER_EMAIL is required for a fail-closed install and must be "
            "the bundle installer's email address"
        )
    with conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtext('cost_obs_initial_owner'))")
        cur.execute(
            "SELECT subject_id FROM user_permissions "
            "WHERE subject_type = 'user' AND role IN ('owner', 'admin') "
            "ORDER BY granted_at LIMIT 1"
        )
        existing = cur.fetchone()
        if existing:
            owner = str(existing[0]).strip().lower()
            return owner, False
        cur.execute(
            """
            INSERT INTO user_permissions
              (subject_id, subject_type, role, granted_by, granted_at)
            VALUES (%s, 'user', 'owner', %s, now())
            ON CONFLICT (subject_id) DO UPDATE
              SET subject_type = 'user',
                  role = 'owner',
                  granted_by = EXCLUDED.granted_by,
                  granted_at = EXCLUDED.granted_at
            """,
            (installer, installer),
        )
    return installer, True


def bootstrap_lakebase() -> None:
    """Create app schemas, roles, and the initial state tables and grants."""
    if not _INITIAL_SCHEMA_SQL.is_file():
        raise FileNotFoundError(
            "The bundle did not upload migrations/lakebase/001_initial_schema.sql. "
            "Deploy the complete bundle again before rerunning setup."
        )
    schema = os.environ["COST_OBS_SCHEMA"]
    catalog = os.environ["COST_OBS_CATALOG"]
    gold_schema = _pg_gold_schema()
    if any(s.lower() == "public" for s in (schema, gold_schema)):
        raise ValueError("Use dedicated Lakebase app schemas. Only setup_state belongs in public.")
    _ensure_endpoint_scale_to_zero()
    _grant_app_sp_uc_privileges()

    with pg_conn() as conn:
        # 1. Create working schema FIRST — the connection string sets search_path
        #    to this schema, so this must succeed before any table DDL runs.
        with conn.cursor() as cur:
            cur.execute(pg_sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(pg_sql.Identifier(schema)))
        print(f"[bootstrap_lakebase] Schema '{schema}' ready.")

        # Role + grants always re-run. A completed setup_state marker used to
        # skip them, which left the app SP without CREATE on schemas that the
        # deployer (not the app) created — sync then failed at runtime.
        oauth_role, scim_id = _get_app_sp_identities()
        # OAuth login is the client UUID. Also grant the SCIM id in case a
        # workspace maps that way; duplicates are harmless.
        grant_roles = list(dict.fromkeys([oauth_role, scim_id]))
        with conn.cursor() as cur:
            cur.execute(pg_sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(pg_sql.Identifier(gold_schema)))
        with conn.cursor() as cur:
            cur.execute("SELECT current_role")
            current_role_row = cur.fetchone()
        current_role = current_role_row[0] if current_role_row else "current_user"
        for sp_uuid in grant_roles:
            with conn.cursor() as cur:
                cur.execute("SAVEPOINT create_role")
                try:
                    cur.execute(pg_sql.SQL("CREATE ROLE {} LOGIN").format(pg_sql.Identifier(sp_uuid)))
                    print(f"[bootstrap_lakebase] Created OAuth role {sp_uuid}")
                except Exception as e:
                    if "already exists" in str(e).lower():
                        cur.execute("ROLLBACK TO SAVEPOINT create_role")
                        print(f"[bootstrap_lakebase] OAuth role {sp_uuid} already exists")
                    else:
                        raise
                cur.execute("RELEASE SAVEPOINT create_role")
            _grant_pg_schema_to_role(conn, schema, sp_uuid)
            _grant_pg_schema_to_role(conn, gold_schema, sp_uuid)
            print(
                f"[bootstrap_lakebase] Grants applied for {sp_uuid} on "
                f"schemas {schema} and {gold_schema}"
            )
        # 5. Schema migration 001 always runs: every statement is idempotent,
        # and installs bootstrapped by an older release need the tables added
        # since (user_permissions, app_config, ...) before the owner check.
        _ensure_setup_state(conn)
        for sp_uuid in grant_roles:
            _grant_setup_state_to_role(conn, sp_uuid)
        _run_migration_file(conn, _INITIAL_SCHEMA_SQL)
        _grant_pg_objects_to_roles(conn, schema, _PG_STATE_TABLES, grant_roles)

        owner, created = _ensure_initial_owner(conn)
        if not _is_step_done(conn, "bootstrap_lakebase"):
            _mark_step_done(conn, "bootstrap_lakebase", {
                "catalog": catalog,
                "schema": schema,
                "sp_uuid": oauth_role,
                "current_role": current_role,
                "initial_owner": owner,
            })

    # pg_conn commits on successful exit. The separate setup job has no app
    # masking key; use the same generic fallback as the runtime audit logger.
    if created:
        print(json.dumps({
            "event": "cost_obs.access_change", "version": 1, "id": uuid4().hex,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": "bootstrap_admin", "actor": "masked", "outcome": "saved",
            "storage": "lakebase", "changes": [{"subject": "masked", "from": None, "to": "owner"}],
        }))
    print("[bootstrap_lakebase] Complete.")


_GENIE_SPACE_NAME = "cost-obs"


def _enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _persist_genie_space_id(space_id: str) -> None:
    """Store the space id so the app can find it without a DAB env binding."""
    payload = json.dumps({"space_id": space_id})
    try:
        with pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO app_config (key, value, updated_at)
                    VALUES ('genie_space_id', %s::jsonb, now())
                    ON CONFLICT (key) DO UPDATE
                      SET value = EXCLUDED.value, updated_at = now()
                    """,
                    (payload,),
                )
        print(f"[seed_genie] Wrote space_id={space_id} to Lakebase app_config.")
    except Exception as exc:
        print(f"[seed_genie] WARNING — could not persist space id to Lakebase: {type(exc).__name__}: {exc}")


def _ensure_genie_space(w) -> str:
    """Reuse GENIE_SPACE_ID, a stored id, or an existing cost-obs space; else create one."""
    env_id = os.environ.get("GENIE_SPACE_ID", "").strip()
    if env_id:
        print(f"[seed_genie] Using GENIE_SPACE_ID from env: {env_id}")
        return env_id
    try:
        with pg_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT value FROM app_config WHERE key = %s", ("genie_space_id",))
                row = cur.fetchone()
        if row and row[0]:
            val = row[0]
            if isinstance(val, dict):
                stored = str(val.get("space_id") or "").strip()
            else:
                stored = str(val).strip().strip('"')
            if stored:
                print(f"[seed_genie] Reusing stored space_id={stored}")
                return stored
    except Exception as exc:
        print(f"[seed_genie] No stored space id yet ({type(exc).__name__}).")

    try:
        listed = w.api_client.do("GET", "/api/2.0/genie/spaces")
        spaces = listed.get("spaces") or listed.get("data") or []
        for space in spaces:
            name = space.get("title") or space.get("display_name") or space.get("name") or ""
            sid = space.get("space_id") or space.get("id") or ""
            if name == _GENIE_SPACE_NAME and sid:
                print(f"[seed_genie] Reusing existing '{_GENIE_SPACE_NAME}' space {sid}")
                return str(sid)
    except Exception as exc:
        # Creating a space without knowing whether one exists would leave a
        # duplicate on every rerun; stop instead.
        raise RuntimeError(
            f"Could not check for an existing '{_GENIE_SPACE_NAME}' Genie space "
            f"({type(exc).__name__}). Rerun setup, or set GENIE_SPACE_ID."
        ) from exc

    warehouse_id = os.environ.get("DATABRICKS_WAREHOUSE_ID", "").strip()
    if not warehouse_id:
        print("[seed_genie] Cannot create a Genie space — DATABRICKS_WAREHOUSE_ID is empty.")
        return ""
    from genie_curation import TRUSTED_ASSETS
    # identifiers must be sorted or the Genie API rejects the export proto
    tables = sorted(
        ({"identifier": t, "column_configs": []} for t in TRUSTED_ASSETS),
        key=lambda r: r["identifier"],
    )
    serialized = json.dumps(
        {"version": 2, "data_sources": {"tables": tables}, "benchmarks": {"questions": []}},
        indent=2,
    )
    body = {
        "warehouse_id": warehouse_id,
        "display_name": _GENIE_SPACE_NAME,
        "title": _GENIE_SPACE_NAME,
        "description": "Cost observability — natural-language questions over Databricks billing system tables.",
        "serialized_space": serialized,
    }
    try:
        created = w.api_client.do("POST", "/api/2.0/genie/spaces", body=body)
    except Exception as exc:
        print(f"[seed_genie] Create Genie space failed ({type(exc).__name__}): {exc}")
        raise
    space_id = str(created.get("space_id") or created.get("id") or "").strip()
    if space_id:
        print(f"[seed_genie] Created Genie space {space_id} ({_GENIE_SPACE_NAME})")
    else:
        print(f"[seed_genie] Create returned no space id: {created}")
    return space_id


def _seed_genie_serialized(
    w,
    space_id: str,
    trusted_assets,
    instructions: str,
    example_queries,
    benchmark_questions,
) -> bool:
    """Write the whole curation as the space's serialized definition.

    One PATCH of `serialized_space` (version 2: tables, text instructions,
    example SQL, sample questions) is the supported way to configure a Genie
    space; the per-section endpoints `_try_api_seed_genie` tries return 404 on
    current workspaces. Ids are deterministic 32-hex strings, ascending within
    each list. Returns False on any API error so the caller can try the legacy
    endpoints.
    """

    def _ids(section: int, count: int) -> list[str]:
        return [f"{section:02x}{n + 1:030x}" for n in range(count)]

    tables = sorted(trusted_assets)
    examples = list(example_queries)
    questions = list(benchmark_questions)
    serialized = {
        "version": 2,
        "config": {
            "sample_questions": [
                {"id": i, "question": [q]} for i, q in zip(_ids(1, len(questions)), questions)
            ],
        },
        "data_sources": {"tables": [{"identifier": t} for t in tables]},
        "instructions": {
            "text_instructions": [{"id": _ids(2, 1)[0], "content": [instructions]}],
            "example_question_sqls": [
                {"id": i, "question": [e.question], "sql": [e.sql]}
                for i, e in zip(_ids(3, len(examples)), examples)
            ],
        },
    }
    try:
        current = w.api_client.do("GET", f"/api/2.0/genie/spaces/{space_id}") or {}
        body = {
            "title": current.get("title") or _GENIE_SPACE_NAME,
            "description": current.get("description") or "Databricks cost questions over this account's usage and pricing.",
            "warehouse_id": current.get("warehouse_id") or os.environ.get("DATABRICKS_WAREHOUSE_ID", ""),
            "serialized_space": json.dumps(serialized),
        }
        if current.get("etag"):
            body["etag"] = current["etag"]
        w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{space_id}", body=body)
    except Exception as exc:
        print(f"[seed_genie] Serialized-space curation failed ({type(exc).__name__}: {exc})")
        return False
    print(
        f"[seed_genie] Curated space {space_id} via serialized_space: {len(tables)} tables, "
        f"{len(examples)} example queries, {len(questions)} sample questions."
    )
    return True


def seed_genie() -> None:
    """Create (if needed) and curate the customer Genie space.

    Empty DAB genie bindings break deploy, so this task creates the space at
    setup time, stores the id in Lakebase, grants the app SP CAN_RUN, and
    best-effort seeds instructions. Re-running is idempotent.
    """
    if not _enabled("ENABLE_GENIE"):
        with pg_conn() as conn:
            _mark_step_done(
                conn,
                "seed_genie",
                {"enabled": False, "verified": True, "reason": "disabled_by_bundle"},
            )
        print("[seed_genie] Disabled by bundle configuration.")
        return

    w = _get_workspace_client()
    genie_space_id = _ensure_genie_space(w)
    if not genie_space_id:
        raise RuntimeError("Could not create or resolve a Genie space for cost-obs.")
    _persist_genie_space_id(genie_space_id)

    from genie_curation import (
        BENCHMARK_QUESTIONS,
        EXAMPLE_QUERIES,
        INSTRUCTIONS,
        TRUSTED_ASSETS,
        render_manual_setup_doc,
    )

    # (1) Reachability probe — a read-only GET on the space. This does NOT
    # create a throwaway conversation (the old probe did) and doesn't depend on
    # any SDK waiter/timeout semantics; a 200 means the space exists and the
    # setup identity can see it.
    reachable = False
    try:
        w.api_client.do("GET", f"/api/2.0/genie/spaces/{genie_space_id}")
        reachable = True
    except Exception as exc:
        print(
            f"[seed_genie] WARNING — cannot reach Genie space {genie_space_id}. "
            f"Check the space_id is correct and the setup identity can view it. "
            f"Error: {type(exc).__name__}: {exc}"
        )

    if not reachable:
        raise RuntimeError(f"Configured Genie space {genie_space_id} is not reachable")

    # (3) Best-effort API seeding. The Databricks Genie space configuration
    # endpoints aren't part of the stable SDK yet, so we try a few known
    # candidate paths via the raw API client. If none succeed, we skip and
    # fall through to the manual-setup file (step 4).
    # The serialized definition (one PATCH, the supported Genie API) first;
    # the per-section endpoints are a fallback for older workspaces.
    api_seeded = _seed_genie_serialized(
        w,
        genie_space_id,
        TRUSTED_ASSETS,
        INSTRUCTIONS,
        EXAMPLE_QUERIES,
        BENCHMARK_QUESTIONS,
    ) or _try_api_seed_genie(
        w,
        genie_space_id,
        TRUSTED_ASSETS,
        INSTRUCTIONS,
        EXAMPLE_QUERIES,
        BENCHMARK_QUESTIONS,
    )

    # (4) Manual-setup fallback — always write the markdown doc. This is what
    # operators actually consume today; the API path above is aspirational.
    doc_path = "/Workspace/Shared/cost-obs/genie_curation.md"
    try:
        _write_workspace_file(w, doc_path, render_manual_setup_doc())
        print(f"[seed_genie] Wrote curation reference to {doc_path}")
    except Exception as exc:
        # Non-fatal — the doc is nice-to-have, and the notebook also prints it.
        print(f"[seed_genie] WARNING — could not write {doc_path}: {type(exc).__name__}: {exc}")

    # Print the doc to notebook output regardless so operators always have it
    # inline in the setup-job logs, even if the workspace-file write failed.
    print("\n" + "=" * 72)
    print("Genie space curation content (paste into the Genie UI if the setup")
    print("job didn't seed programmatically — see `Manual Setup` heading below)")
    print("=" * 72)
    print(render_manual_setup_doc())
    print("=" * 72 + "\n")

    if not api_seeded:
        raise RuntimeError(
            "Genie was enabled but curation APIs did not accept every required "
            "configuration section. Disable Genie or complete curation before retrying."
        )
    _verify_genie_curation(w, genie_space_id, TRUSTED_ASSETS)
    _grant_genie_viewers(w, genie_space_id)

    with pg_conn() as conn:
        _mark_step_done(conn, "seed_genie", {
            "enabled": True,
            "verified": True,
            "space_id": genie_space_id,
            "reachable": reachable,
            "api_seeded": api_seeded,
            "manual_doc": doc_path,
        })
    print(
        f"[seed_genie] Complete. space_id={genie_space_id}, reachable={reachable}, "
        f"api_seeded={api_seeded}, manual_doc={doc_path}."
    )


def _grant_app_sp_can_run_genie(w, space_id: str) -> bool:
    """Best-effort: grant the app service principal CAN_RUN on the Genie space.

    The app-resource binding was removed from the DAB (an empty space_id breaks
    deploy), so the SP's access is issued here at runtime instead. Resolves the
    app SP's client_id (application id) and PATCHes the workspace permissions
    for the space. The Genie permissions object type is not yet stable in the
    public API, so we try known candidate paths and return False if none apply —
    the caller then prints a manual-grant instruction.

    PATCH (not PUT) is used so we add the app SP without clobbering existing ACLs.
    """
    client_id = os.environ.get("DATABRICKS_CLIENT_ID", "").strip()
    if not client_id:
        app_name = os.environ.get("APP_NAME", "").strip()
        if not app_name:
            print("[seed_genie] Skipping SP grant — neither DATABRICKS_CLIENT_ID nor APP_NAME is set.")
            return False
        try:
            app = w.api_client.do("GET", f"/api/2.0/apps/{app_name}")
            client_id = (app.get("service_principal_client_id") or "").strip()
        except Exception as exc:
            print(f"[seed_genie] Skipping SP grant — could not look up app '{app_name}': {type(exc).__name__}: {exc}")
            return False
    if not client_id:
        print("[seed_genie] Skipping SP grant — could not resolve app service principal client id.")
        return False

    acl = {"access_control_list": [{"service_principal_name": client_id, "permission_level": "CAN_RUN"}]}
    for object_type in ("genie", "dashboards"):
        path = f"/api/2.0/permissions/{object_type}/{space_id}"
        try:
            w.api_client.do("PATCH", path, body=acl)
            print(f"[seed_genie] Granted app SP {client_id} CAN_RUN on Genie space via {path}.")
            return True
        except Exception as exc:
            print(f"[seed_genie] Permissions path {path} unavailable ({type(exc).__name__}) — trying next.")
    return False


def _grant_genie_viewers(w, space_id: str) -> None:
    """Give the configured group CAN_RUN on the Genie space.

    Ask Genie runs as the signed-in person (on-behalf-of), so everyone who uses
    it needs CAN_RUN on the space; a space the setup identity creates is
    otherwise open only to its creator and workspace admins. GENIE_VIEWER_GROUP
    names the group ("users", every workspace user, by default); "none" skips
    the grant. PATCH adds the grant without touching the existing ACL. Setup
    fails if the grant doesn't apply, so a space nobody can use never ships
    silently.
    """
    group = (os.environ.get("GENIE_VIEWER_GROUP") or "users").strip()
    if group.lower() == "none":
        print(
            "[seed_genie] GENIE_VIEWER_GROUP=none: no group was given CAN_RUN. Grant it on the "
            f"Genie space ({space_id}) to everyone who should use Ask Genie."
        )
        return
    path = f"/api/2.0/permissions/genie/{space_id}"
    w.api_client.do(
        "PATCH",
        path,
        body={"access_control_list": [{"group_name": group, "permission_level": "CAN_RUN"}]},
    )
    acl = (w.api_client.do("GET", path) or {}).get("access_control_list", [])
    if not any(
        entry.get("group_name") == group
        and any(
            perm.get("permission_level") in ("CAN_RUN", "CAN_EDIT", "CAN_MANAGE")
            for perm in entry.get("all_permissions", [])
        )
        for entry in acl
    ):
        raise RuntimeError(f"Genie space {space_id}: CAN_RUN for group '{group}' did not apply")
    print(f"[seed_genie] Granted group '{group}' CAN_RUN on Genie space {space_id}.")


def _verify_genie_curation(w, space_id: str, trusted_assets) -> None:
    """Read the saved space and prove the required table spine is present."""

    saved = w.api_client.do(
        "GET",
        f"/api/2.0/genie/spaces/{space_id}?include_serialized_space=true",
    )
    serialized = json.dumps(saved, sort_keys=True)
    missing = [asset for asset in trusted_assets if asset not in serialized]
    if missing:
        raise RuntimeError(
            f"Genie curation verification failed; missing trusted assets: {missing}"
        )
    print(
        f"[seed_genie] Verified saved curation for {len(trusted_assets)} trusted assets."
    )


def _try_api_seed_genie(
    w,
    space_id: str,
    trusted_assets,
    instructions: str,
    example_queries,
    benchmark_questions,
) -> bool:
    """Best-effort call to the Databricks Genie space configuration REST endpoints.

    Returns True if we successfully posted curation content. False when we hit
    HTTP 404 / 405 / permission errors — signals to fall back to the manual
    workspace-file path.
    """
    # These endpoint paths are the current best guess based on the /api/2.0/genie/*
    # surface. Databricks' Genie configuration API is still shipping; if these
    # 404 we just skip and rely on the manual-setup doc.
    candidate_endpoints = [
        (f"/api/2.0/genie/spaces/{space_id}/instructions", {"instructions": instructions}),
        (
            f"/api/2.0/genie/spaces/{space_id}/trusted_assets",
            {"assets": [{"table_full_name": t} for t in trusted_assets]},
        ),
        (
            f"/api/2.0/genie/spaces/{space_id}/example_queries",
            {
                "examples": [
                    {"question": eq.question, "sql": eq.sql, "note": eq.note}
                    for eq in example_queries
                ]
            },
        ),
        (
            f"/api/2.0/genie/spaces/{space_id}/sample_questions",
            {"questions": [{"text": q} for q in benchmark_questions]},
        ),
    ]

    successes = 0
    for path, body in candidate_endpoints:
        try:
            # api_client.do() is the Databricks SDK's raw REST call — works for
            # any endpoint the SDK doesn't expose a typed method for.
            w.api_client.do(method="POST", path=path, body=body)
            print(f"[seed_genie] Seeded via API: {path}")
            successes += 1
        except Exception as exc:
            print(f"[seed_genie] API path {path} unavailable ({type(exc).__name__}) — skipping.")
    return successes == len(candidate_endpoints)


def _write_workspace_file(w, path: str, content: str) -> None:
    """Write a UTF-8 text file to /Workspace/... via the workspace API."""
    from databricks.sdk.service.workspace import ImportFormat, Language  # type: ignore

    # Ensure parent dir exists.
    parent = "/".join(path.split("/")[:-1])
    try:
        w.workspace.mkdirs(parent)
    except Exception:
        pass  # already exists is fine

    import base64
    encoded = base64.b64encode(content.encode("utf-8")).decode("ascii")
    w.workspace.import_(
        path=path,
        format=ImportFormat.AUTO,
        language=Language.PYTHON,  # ignored for AUTO/text but the SDK signature requires it
        content=encoded,
        overwrite=True,
    )


def setup_usage_policy() -> None:
    """Create/update and read-back verify the optional account budget policy."""
    if not _enabled("ENABLE_USAGE_POLICY"):
        with pg_conn() as conn:
            _mark_step_done(
                conn,
                "usage_policy",
                {"enabled": False, "verified": True, "reason": "disabled_by_bundle"},
            )
        print("[setup_usage_policy] Disabled by bundle configuration.")
        return

    account_id = os.environ.get("DATABRICKS_ACCOUNT_ID", "").strip()
    if not account_id:
        raise EnvironmentError(
            "DATABRICKS_ACCOUNT_ID is required when ENABLE_USAGE_POLICY=true"
        )
    policy_name = (
        os.environ.get("USAGE_POLICY_NAME", "").strip() or "cost-observability"
    )
    workspace_id = int(_get_workspace_client().get_workspace_id())

    from databricks.sdk import AccountClient
    from databricks.sdk.service.billing import BudgetPolicy
    from databricks.sdk.service.compute import CustomPolicyTag

    account = AccountClient(account_id=account_id)
    existing = next(
        (
            policy
            for policy in account.budget_policy.list()
            if str(policy.policy_name or "") == policy_name
        ),
        None,
    )
    # Rerunning setup must not drop workspaces or tags someone else bound to
    # an existing policy: merge ours into what is already there.
    bound = {int(item) for item in (getattr(existing, "binding_workspace_ids", None) or [])}
    existing_tags = [
        tag for tag in (getattr(existing, "custom_tags", None) or [])
        if (str(tag.key or ""), str(tag.value or "")) != ("cost_observability", "true")
    ]
    desired = BudgetPolicy(
        policy_name=policy_name,
        binding_workspace_ids=sorted(bound | {workspace_id}),
        custom_tags=[
            *existing_tags,
            CustomPolicyTag(key="cost_observability", value="true"),
        ],
    )
    if existing and existing.policy_id:
        policy = account.budget_policy.update(existing.policy_id, desired)
    else:
        policy = account.budget_policy.create(policy=desired)
    policy_id = str(policy.policy_id or "")
    if not policy_id:
        raise RuntimeError("Usage policy API returned no policy_id")

    verified = account.budget_policy.get(policy_id)
    workspace_ids = {int(item) for item in (verified.binding_workspace_ids or [])}
    tags = {
        (str(tag.key or ""), str(tag.value or ""))
        for tag in (verified.custom_tags or [])
    }
    if (
        verified.policy_name != policy_name
        or workspace_id not in workspace_ids
        or ("cost_observability", "true") not in tags
    ):
        raise RuntimeError("Usage policy read-back verification failed")

    with pg_conn() as conn:
        _mark_step_done(
            conn,
            "usage_policy",
            {
                "enabled": True,
                "verified": True,
                "policy_id": policy_id,
                "policy_name": policy_name,
                "workspace_id": workspace_id,
            },
        )
    print(f"[setup_usage_policy] Verified policy {policy_name} ({policy_id}).")


def _verify_sp_can_read_gold(catalog: str, schema: str) -> None:
    sp_uuid, scim_id = _get_app_sp_identities()
    grantees = ", ".join(map(_uc_string, dict.fromkeys([sp_uuid, scim_id])))
    catalog_filter = f"catalog_name = {_uc_string(catalog)} AND grantee IN ({grantees})"
    schema_filter = f"{catalog_filter} AND schema_name = {_uc_string(schema)}"
    catalog_rows = _warehouse_query(
        "SELECT privilege_type FROM system.information_schema.catalog_privileges "
        f"WHERE {catalog_filter}"
    )
    schema_rows = _warehouse_query(
        "SELECT privilege_type FROM system.information_schema.schema_privileges "
        f"WHERE {schema_filter}"
    )
    if "USE CATALOG" not in _uc_privilege_names(catalog_rows):
        raise RuntimeError(f"App service principal {sp_uuid} is missing USE CATALOG on {catalog}.")
    if "USE SCHEMA" not in _uc_privilege_names(schema_rows):
        raise RuntimeError(f"App service principal {sp_uuid} is missing USE SCHEMA on {catalog}.{schema}.")

    gold_filter = (
        f"table_catalog = {_uc_string(catalog)} AND table_schema = {_uc_string(schema)} "
        "AND table_name = 'daily_usage_summary'"
    )
    table_rows = _warehouse_query(
        "SELECT privilege_type FROM system.information_schema.table_privileges "
        f"WHERE {gold_filter} AND grantee IN ({grantees})"
    )
    can_read = "SELECT" in _uc_privilege_names(table_rows + schema_rows + catalog_rows)
    if not can_read:
        owners = _warehouse_query(
            "SELECT table_owner FROM system.information_schema.tables "
            f"WHERE {gold_filter}"
        )
        can_read = any(row and row[0] in (sp_uuid, scim_id) for row in owners)
    if not can_read:
        raise RuntimeError(
            f"App service principal {sp_uuid} is missing SELECT on {catalog}.{schema}.daily_usage_summary."
        )
    print(f"[verify] App service principal {sp_uuid} can use {catalog}.{schema}.")


def _uc_privilege_names(rows: list) -> set[str]:
    return {str(row[0]).upper().replace("_", " ").strip() for row in rows if row}


def _verify_lakebase_has_gold() -> None:
    gold_schema = _pg_gold_schema()
    with pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f'SELECT COUNT(*) FROM "{gold_schema}"."daily_usage_summary"'
            )
            row = cur.fetchone()
    count = int(row[0]) if row else 0
    if count <= 0:
        raise RuntimeError(
            f'Lakebase "{gold_schema}"."daily_usage_summary" has no rows. '
            "Gold copy did not run."
        )
    print(f"[verify] Lakebase gold daily_usage_summary has {count} rows.")


def _verified_optional_step(step: str, enabled: bool) -> dict:
    with pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT metadata FROM public.setup_state WHERE step = %s",
                (step,),
            )
            row = cur.fetchone()
    metadata = row[0] if row and isinstance(row[0], dict) else {}
    if not metadata or metadata.get("verified") is not True:
        raise RuntimeError(f"Optional setup step {step} has no verified marker")
    if bool(metadata.get("enabled")) != enabled:
        raise RuntimeError(
            f"Optional setup step {step} marker does not match bundle configuration"
        )
    return metadata


def verify() -> None:
    """Run smoke checks and write the final setup_complete marker."""
    catalog = os.environ["COST_OBS_CATALOG"]
    schema = os.environ["COST_OBS_SCHEMA"]

    _warehouse_query("SELECT COUNT(*) FROM system.billing.usage LIMIT 1")
    print("[verify] system.billing.usage is queryable.")

    gold_rows = _warehouse_query(
        f"SELECT COUNT(*) FROM `{catalog}`.`{schema}`.`daily_usage_summary`"
    )
    gold_count = int(gold_rows[0][0]) if gold_rows else 0
    if gold_count <= 0:
        raise RuntimeError(
            f"{catalog}.{schema}.daily_usage_summary is missing or empty. "
            "Re-run cost_obs_setup."
        )
    print(f"[verify] Gold table {catalog}.{schema}.daily_usage_summary has {gold_count} rows.")

    _verify_lakebase_has_gold()
    _verify_sp_can_read_gold(catalog, schema)

    genie_enabled = _enabled("ENABLE_GENIE")
    genie_metadata = _verified_optional_step("seed_genie", genie_enabled)
    if genie_enabled:
        from genie_curation import TRUSTED_ASSETS

        _verify_genie_curation(
            _get_workspace_client(),
            str(genie_metadata.get("space_id") or ""),
            TRUSTED_ASSETS,
        )
    _verified_optional_step(
        "usage_policy",
        _enabled("ENABLE_USAGE_POLICY"),
    )

    with pg_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT step, completed_at FROM public.setup_state ORDER BY completed_at")
            rows = cur.fetchall()
            print(f"[verify] setup_state entries: {[r[0] for r in rows]}")

        _mark_step_done(conn, "setup_complete", {
            "catalog": catalog,
            "schema": schema,
            "verified_at": datetime.now(timezone.utc).isoformat(),
            "setup_version": SETUP_VERSION,
            "bundle_target": os.environ.get("BUNDLE_TARGET", "") or None,
            "bundle_commit": os.environ.get("BUNDLE_COMMIT", "") or None,
        })

    print("[verify] Setup complete.")
