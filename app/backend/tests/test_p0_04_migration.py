"""P0-04: v1 -> v2 migration and rollback, proven on a versioned v1 fixture.

A fake Spark serves the fixture tables and records any write attempt; a fake
Lakebase applies the migration's SQL inside real transaction semantics (commit
on clean exit, discard on error), matching shared_setup_lib.pg_conn.
"""
import copy
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import migrate_delta_to_lakebase as migration  # noqa: E402
import shared_setup_lib  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "v1_state_1.2.json").read_text())


# ── fake Spark ───────────────────────────────────────────────────────────────
class _Row(dict):
    def asDict(self, recursive=True):  # noqa: N802 - Spark API
        return dict(self)


class _Frame:
    def __init__(self, rows):
        self.rows = rows

    def collect(self):
        return [_Row(r) for r in self.rows]


class FakeSpark:
    def __init__(self, tables):
        self.tables = copy.deepcopy(tables)
        self.writes = []

    def table(self, name):
        key = name.split(".")[-1].strip("`")
        if key not in self.tables:
            err = Exception(f"{key} not found")
            err.getCondition = lambda: "TABLE_OR_VIEW_NOT_FOUND"
            raise err
        return _Frame(self.tables[key])

    def sql(self, statement, *args, **kwargs):
        self.writes.append(statement)
        raise AssertionError("the migration must not write to v1 Delta tables")


# ── fake Lakebase with transactions ──────────────────────────────────────────
def _obj(value):
    return getattr(value, "obj", value)


class _Cursor:
    def __init__(self, data):
        self.data = data
        self.result = []
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params=()):
        q = " ".join(sql.split())
        d = self.data
        self.result = []
        if q.startswith("CREATE TABLE IF NOT EXISTS public.setup_state"):
            return
        if q.startswith("SELECT 1 FROM public.setup_state WHERE step"):
            self.result = [(1,)] if params[0] in d["setup_state"] else []
        elif q.startswith("INSERT INTO public.setup_state"):
            d["setup_state"][params[0]] = _obj(params[2])
        elif q.startswith("DELETE FROM public.setup_state"):
            doomed = [s for s in d["setup_state"] if s == "migrate_delta" or s.startswith("migrate_delta:")]
            for s in doomed:
                del d["setup_state"][s]
            self.rowcount = len(doomed)
        elif q.startswith("INSERT INTO user_permissions"):
            d["user_permissions"][params[0]] = params[1]
        elif q.startswith("SELECT subject_id, role FROM user_permissions"):
            self.result = [(k, d["user_permissions"][k]) for k in params[0] if k in d["user_permissions"]]
        elif q.startswith("INSERT INTO app_config"):
            key, value = params[0], _obj(params[1])
            if "WHERE app_config.value IS NULL" in q and d["app_config"].get(key) not in (None, {}):
                return
            d["app_config"][key] = json.loads(json.dumps(value))
        elif q.startswith("SELECT value FROM app_config WHERE key"):
            v = d["app_config"].get(params[0])
            self.result = [(v,)] if v is not None else []
        elif q.startswith("INSERT INTO cloud_connections"):
            d["cloud_connections"][params[0]] = json.loads(json.dumps(_obj(params[4])))
        elif q.startswith("SELECT id, config FROM cloud_connections"):
            self.result = [(k, d["cloud_connections"][k]) for k in params[0] if k in d["cloud_connections"]]
        else:
            raise AssertionError(f"unexpected SQL in migration: {q[:120]}")

    def fetchone(self):
        return self.result[0] if self.result else None

    def fetchall(self):
        return list(self.result)


class _Conn:
    def __init__(self, data):
        self.data = data

    def cursor(self):
        return _Cursor(self.data)


class FakeLakebase:
    def __init__(self):
        self.store = {"setup_state": {}, "user_permissions": {}, "app_config": {}, "cloud_connections": {}}

    @contextmanager
    def pg_conn(self):
        working = copy.deepcopy(self.store)
        yield _Conn(working)
        self.store = working  # commit only on clean exit; an exception discards


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("COST_OBS_CATALOG", "v1_cat")
    monkeypatch.setenv("COST_OBS_SCHEMA", "v1_sch")
    lake = FakeLakebase()
    monkeypatch.setattr(migration, "pg_conn", lake.pg_conn)
    return lake


def _state(store):
    """Durable app state, without timestamps."""
    return {
        "user_permissions": store["user_permissions"],
        "app_config": store["app_config"],
        "cloud_connections": store["cloud_connections"],
        "markers": sorted(store["setup_state"]),
    }


# ── criterion 1: versioned fixture, exact counts, secret references ─────────
def test_fixture_migrates_every_state_type_with_exact_counts(env):
    spark = FakeSpark(FIXTURE["tables"])
    report = migration.migrate(spark)
    expected = FIXTURE["expected"]

    assert set(report["datasets"]) == set(migration._DATASETS) == set(expected)
    for name, want in expected.items():
        got = report["datasets"][name]
        assert got["outcome"] == "migrated", name
        assert got["target_rows"] == want["target_rows"], name
        assert got["checksum"], name
    assert report["datasets"]["permissions"]["source_rows"] == 5

    store = env.store
    assert store["user_permissions"] == expected["permissions"]["roles"]
    assert store["app_config"]["workspace_filter"] == {"workspace_ids": ["1001", "1002"]}
    assert store["app_config"]["refresh_log"] == {"last_refresh": "2026-12-01T05:00:00Z"}
    assert store["cloud_connections"]["gcp-1"]["secret_ref"] == {"scope": "cost-obs", "key": "gcp-sa"}
    assert store["cloud_connections"]["aws-1"]["requires_secret_reconfiguration"] is True
    assert store["app_config"]["webhook_settings"]["requires_secret_reconfiguration"] is True
    assert store["app_config"]["app_settings"]["company_name"] == "Acme"
    dumped = json.dumps(store)
    assert "hooks.slack.com" not in dumped and "plaintext-not-a-secret" not in dumped
    assert spark.writes == []  # v1 is read only


# ── criterion 4 (replacement): deterministic parity of v1 state vs v2 ───────
def test_migrated_state_matches_the_sanitized_v1_source(env):
    migration.migrate(FakeSpark(FIXTURE["tables"]))
    src = FIXTURE["tables"]
    pricing = json.loads(next(r for r in src["app_settings"] if r["id"] == "pricing")["settings_json"])
    schedule = json.loads(next(r for r in src["app_settings"] if r["id"] == "schedule")["settings_json"])
    alerts = json.loads(next(r for r in src["app_settings"] if r["id"] == "alerts")["settings_json"])
    cfg = env.store["app_config"]
    assert cfg["pricing_settings"] == pricing
    assert cfg["schedule_settings"] == schedule
    assert cfg["alert_thresholds"] == alerts
    assert [s["label"] for s in cfg["mv_sources"]] == ["west4", "east1"]
    assert cfg["mv_sources"][0]["tables"] == ["daily_usage_summary"]
    assert "tables" not in cfg["mv_sources"][1]  # v1 empty selection means "all"


# ── criterion 2: reruns are idempotent and never clobber v2 edits ───────────
def test_rerun_is_a_no_op_and_keeps_admin_edits_made_in_v2(env):
    spark = FakeSpark(FIXTURE["tables"])
    migration.migrate(spark)
    first = _state(env.store)
    env.store["user_permissions"]["new-admin@example.com"] = "admin"  # edited in v2 after cutover
    env.store["app_config"]["workspace_filter"] = {"workspace_ids": ["9999"]}
    second_report = migration.migrate(spark)
    assert all(d["outcome"] == "already_migrated" for d in second_report["datasets"].values())
    assert env.store["user_permissions"]["new-admin@example.com"] == "admin"
    assert env.store["app_config"]["workspace_filter"] == {"workspace_ids": ["9999"]}
    assert set(first["markers"]) <= set(_state(env.store)["markers"])


# ── criterion 3: a failure at any dataset boundary resumes cleanly ──────────
@pytest.mark.parametrize("failing", migration._DATASETS)
def test_failure_after_any_dataset_resumes_to_the_same_final_state(env, monkeypatch, failing):
    clean = FakeLakebase()
    monkeypatch.setattr(migration, "pg_conn", clean.pg_conn)
    migration.migrate(FakeSpark(FIXTURE["tables"]))
    expected = _state(clean.store)

    monkeypatch.setattr(migration, "pg_conn", env.pg_conn)
    original = migration._MIGRATORS[failing]

    def crash_after_writes(*args):
        original(*args)
        raise RuntimeError(f"simulated crash after {failing}")

    monkeypatch.setitem(migration._MIGRATORS, failing, crash_after_writes)
    with pytest.raises(RuntimeError, match="simulated crash"):
        migration.migrate(FakeSpark(FIXTURE["tables"]))
    step = f"{migration._ROOT_STEP}:{failing}"
    assert step not in env.store["setup_state"]  # its writes and marker rolled back together
    assert "migrate_delta" not in env.store["setup_state"]

    monkeypatch.setitem(migration._MIGRATORS, failing, original)
    report = migration.migrate(FakeSpark(FIXTURE["tables"]))
    assert report["datasets"][failing]["outcome"] == "migrated"
    assert _state(env.store) == expected


# ── criterion 5: machine-readable report and a tested rollback ──────────────
def test_report_is_versioned_and_recorded_in_setup_state(env):
    report = migration.migrate(FakeSpark(FIXTURE["tables"]))
    assert report["report_version"] == migration.REPORT_VERSION
    assert report["migration_version"] == migration.MIGRATION_VERSION
    assert report["v1_tables_modified"] is False
    recorded = env.store["setup_state"][migration._ROOT_STEP]
    assert recorded["report_version"] == migration.REPORT_VERSION
    assert recorded["datasets"] == report["datasets"]
    json.dumps(report)  # serializable


def test_rollback_then_retry_rereads_v1_including_post_rollback_edits(env):
    spark = FakeSpark(FIXTURE["tables"])
    migration.migrate(spark)
    record = migration.prepare_cutover_retry("acceptance failed")
    assert record["migration_markers_cleared"] == len(migration._DATASETS) + 2
    assert "rollback_to_v1" in env.store["setup_state"]
    assert not any(s.startswith("migrate_delta") for s in env.store["setup_state"])

    # Users are back on v1 and add an admin there; the retried cutover picks it up.
    spark.tables["app_user_permissions"].append({"email": "late-admin@example.com", "role": "admin"})
    report = migration.migrate(spark)
    assert report["datasets"]["permissions"]["outcome"] == "migrated"
    assert env.store["user_permissions"]["late-admin@example.com"] == "admin"
    assert spark.writes == []


def test_absent_v1_tables_are_reported_not_invented(env):
    report = migration.migrate(FakeSpark({}))
    assert all(d["outcome"].startswith("skipped_") or d["target_rows"] in (0, 1)
               for d in report["datasets"].values())
    assert report["datasets"]["permissions"]["outcome"] == "skipped_source_not_found"


# ── mode detection fails closed ──────────────────────────────────────────────
class _Resp:
    def __init__(self, state="SUCCEEDED", rows=(("1",),)):
        self.status = type("S", (), {"state": type("E", (), {"value": state})()})()
        self.result = type("R", (), {"data_array": [list(r) for r in rows]})()


class _W:
    def __init__(self, resp=None, error=None):
        self._resp, self._error = resp, error
        self.statement_execution = self

    def execute_statement(self, **_):
        if self._error:
            raise self._error
        return self._resp


@pytest.mark.parametrize(
    "client",
    [_W(error=RuntimeError("warehouse unreachable")), _W(resp=_Resp(state="PENDING", rows=())), _W(resp=_Resp(rows=()))],
)
def test_deployment_mode_probe_fails_closed(monkeypatch, client):
    monkeypatch.setenv("COST_OBS_CATALOG", "c")
    monkeypatch.setenv("COST_OBS_SCHEMA", "s")
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "w")
    monkeypatch.setenv("DEPLOYMENT_MODE", "auto")
    monkeypatch.setattr(shared_setup_lib, "_get_workspace_client", lambda: client)
    with pytest.raises(RuntimeError, match="Set DEPLOYMENT_MODE"):
        shared_setup_lib.detect_deployment_mode()


def test_deployment_mode_probe_detects_v1_and_explicit_mode_skips_probe(monkeypatch):
    monkeypatch.setenv("COST_OBS_CATALOG", "c")
    monkeypatch.setenv("COST_OBS_SCHEMA", "s")
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "w")
    monkeypatch.setenv("DEPLOYMENT_MODE", "auto")
    monkeypatch.setattr(shared_setup_lib, "_get_workspace_client", lambda: _W(resp=_Resp(rows=(("1",),))))
    assert shared_setup_lib.detect_deployment_mode() == "migrate"
    monkeypatch.setattr(shared_setup_lib, "_get_workspace_client", lambda: _W(resp=_Resp(rows=(("0",),))))
    assert shared_setup_lib.detect_deployment_mode() == "fresh"
    monkeypatch.setenv("DEPLOYMENT_MODE", "migrate")
    monkeypatch.setattr(shared_setup_lib, "_get_workspace_client", lambda: _W(error=RuntimeError("not called")))
    assert shared_setup_lib.detect_deployment_mode() == "migrate"


# ── usage policy reruns keep other bindings ──────────────────────────────────
def test_usage_policy_rerun_keeps_existing_workspace_bindings_and_tags(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("ENABLE_USAGE_POLICY", "true")
    monkeypatch.setenv("DATABRICKS_ACCOUNT_ID", "acct")
    monkeypatch.setattr(shared_setup_lib, "_get_workspace_client", lambda: SimpleNamespace(get_workspace_id=lambda: 42))
    sent = {}
    existing = SimpleNamespace(
        policy_id="p1", policy_name="cost-observability", binding_workspace_ids=[7, 8],
        custom_tags=[SimpleNamespace(key="team", value="finops")],
    )

    class _Policies:
        def list(self):
            return [existing]

        def update(self, policy_id, desired):
            sent["desired"] = desired
            return SimpleNamespace(policy_id=policy_id)

        def get(self, policy_id):
            d = sent["desired"]
            return SimpleNamespace(policy_name=d.policy_name, binding_workspace_ids=d.binding_workspace_ids, custom_tags=d.custom_tags)

    import databricks.sdk as sdk

    monkeypatch.setattr(sdk, "AccountClient", lambda account_id: SimpleNamespace(budget_policy=_Policies()))

    @contextmanager
    def no_db():
        yield SimpleNamespace(cursor=lambda: None)

    monkeypatch.setattr(shared_setup_lib, "pg_conn", no_db)
    monkeypatch.setattr(shared_setup_lib, "_mark_step_done", lambda *a, **k: None)
    shared_setup_lib.setup_usage_policy()
    assert sent["desired"].binding_workspace_ids == [7, 8, 42]
    tags = {(t.key, t.value) for t in sent["desired"].custom_tags}
    assert tags == {("team", "finops"), ("cost_observability", "true")}


def test_seed_genie_never_creates_a_duplicate_space_when_it_cannot_list(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.delenv("GENIE_SPACE_ID", raising=False)

    @contextmanager
    def no_stored_id():
        raise RuntimeError("lakebase down")
        yield  # pragma: no cover

    monkeypatch.setattr(shared_setup_lib, "pg_conn", no_stored_id)
    created = []

    def do(method, path, **kwargs):
        if method == "GET":
            raise RuntimeError("list failed")
        created.append(path)
        return {"space_id": "dup"}

    with pytest.raises(RuntimeError, match="Could not check for an existing"):
        shared_setup_lib._ensure_genie_space(SimpleNamespace(api_client=SimpleNamespace(do=do)))
    assert created == []


def test_seed_genie_reuses_an_existing_space_by_name(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.delenv("GENIE_SPACE_ID", raising=False)

    @contextmanager
    def empty_store():
        yield SimpleNamespace(cursor=lambda: _Cursor({"setup_state": {}, "user_permissions": {}, "app_config": {}, "cloud_connections": {}}))

    monkeypatch.setattr(shared_setup_lib, "pg_conn", empty_store)
    listed = {"spaces": [{"title": shared_setup_lib._GENIE_SPACE_NAME, "space_id": "existing-1"}]}
    w = SimpleNamespace(api_client=SimpleNamespace(do=lambda method, path, **k: listed))
    assert shared_setup_lib._ensure_genie_space(w) == "existing-1"
