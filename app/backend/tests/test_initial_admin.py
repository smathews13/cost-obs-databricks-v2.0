import sys
from pathlib import Path

import pytest

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import shared_setup_lib as setup  # noqa: E402
from shared_setup_lib import _ensure_initial_owner  # noqa: E402


class _Cursor:
    def __init__(self, existing=None):
        self.existing = existing
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchone(self):
        return self.existing


class _Connection:
    def __init__(self, existing=None):
        self.cur = _Cursor(existing)

    def cursor(self):
        return self.cur


def test_initial_owner_is_atomically_bound_to_installer(monkeypatch):
    monkeypatch.setenv("INSTALLER_EMAIL", "Installer@Example.com")
    conn = _Connection()

    assert _ensure_initial_owner(conn) == ("installer@example.com", True)
    sql = "\n".join(call[0] for call in conn.cur.calls)
    assert "pg_advisory_xact_lock" in sql
    assert "INSERT INTO user_permissions" in sql
    assert ("installer@example.com", "installer@example.com") in [
        params for _, params in conn.cur.calls
    ]


def test_existing_owner_is_preserved(monkeypatch):
    monkeypatch.setenv("INSTALLER_EMAIL", "new@example.com")
    conn = _Connection(existing=("owner@example.com",))

    assert _ensure_initial_owner(conn) == ("owner@example.com", False)
    assert not any("INSERT INTO user_permissions" in sql for sql, _ in conn.cur.calls)


def test_missing_installer_identity_fails_closed(monkeypatch):
    monkeypatch.delenv("INSTALLER_EMAIL", raising=False)
    with pytest.raises(EnvironmentError, match="INSTALLER_EMAIL is required"):
        _ensure_initial_owner(_Connection())


def test_missing_bootstrap_sql_fails_before_mutating_resources(monkeypatch, tmp_path):
    monkeypatch.setattr(setup, "_INITIAL_SCHEMA_SQL", tmp_path / "not-uploaded.sql")
    monkeypatch.setattr(setup, "_ensure_endpoint_scale_to_zero", lambda: pytest.fail("mutated endpoint"))
    with pytest.raises(FileNotFoundError, match="The bundle did not upload migrations"):
        setup.bootstrap_lakebase()


@pytest.mark.parametrize("created,rollback", [(False, False), (True, False), (True, True)])
def test_rerun_on_older_install_applies_schema_before_owner_check(monkeypatch, tmp_path, capsys, created, rollback):
    """An install bootstrapped by an older release must get new 001 tables on rerun."""
    from contextlib import contextmanager

    sql_file = tmp_path / "001.sql"
    sql_file.write_text("CREATE TABLE IF NOT EXISTS user_permissions (subject_id TEXT);")
    order = []
    monkeypatch.setattr(setup, "_INITIAL_SCHEMA_SQL", sql_file)
    monkeypatch.setenv("COST_OBS_SCHEMA", "cost_obs")
    monkeypatch.setenv("COST_OBS_CATALOG", "acme")
    monkeypatch.setattr(setup, "_ensure_endpoint_scale_to_zero", lambda: None)
    monkeypatch.setattr(setup, "_grant_app_sp_uc_privileges", lambda: None)
    monkeypatch.setattr(setup, "_get_app_sp_identities", lambda: ("sp-uuid", "sp-uuid"))
    monkeypatch.setattr(setup, "_grant_pg_schema_to_role", lambda *a: order.append("grant_schema"))
    monkeypatch.setattr(setup, "_grant_pg_objects_to_roles", lambda *a: order.append("grant_objects"))
    monkeypatch.setattr(setup, "_grant_setup_state_to_role", lambda *a: order.append("grant_setup_state"))
    monkeypatch.setattr(setup, "_ensure_setup_state", lambda conn: order.append("setup_state"))
    monkeypatch.setattr(setup, "_run_migration_file", lambda conn, path: order.append("migrate"))
    monkeypatch.setattr(setup, "_is_step_done", lambda conn, step: True)
    monkeypatch.setattr(setup, "_ensure_initial_owner", lambda conn: order.append("owner") or ("o@example.com", created))
    monkeypatch.setattr(setup, "_mark_step_done", lambda *a, **k: pytest.fail("rerun must not re-mark"))

    @contextmanager
    def fake_conn():
        yield _Connection(existing=("sp-uuid",))
        if rollback:
            raise RuntimeError("commit failed")

    monkeypatch.setattr(setup, "pg_conn", fake_conn)
    if rollback:
        with pytest.raises(RuntimeError, match="commit failed"):
            setup.bootstrap_lakebase()
    else:
        setup.bootstrap_lakebase()
    output = capsys.readouterr().out
    assert "o@example.com" not in output
    assert output.count("cost_obs.access_change") == int(created and not rollback)
    assert "grant_setup_state" in order
    assert order.index("migrate") < order.index("grant_objects") < order.index("owner")


@pytest.mark.parametrize("env_var", ["COST_OBS_SCHEMA", "COST_OBS_PG_GOLD_SCHEMA"])
def test_bootstrap_refuses_to_make_public_an_app_schema(monkeypatch, env_var):
    monkeypatch.setenv("COST_OBS_CATALOG", "acme")
    monkeypatch.setenv("COST_OBS_SCHEMA", "cost_obs")
    monkeypatch.setenv(env_var, "public")
    monkeypatch.setattr(setup, "_ensure_endpoint_scale_to_zero", lambda: pytest.fail("mutated endpoint"))
    with pytest.raises(ValueError, match="Only setup_state belongs in public"):
        setup.bootstrap_lakebase()
