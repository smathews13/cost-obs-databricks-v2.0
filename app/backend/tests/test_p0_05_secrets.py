"""P0-05: credentials never persist or leak; outbound requests stay on documented hosts."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

SETUP_PYTHON = Path(__file__).parents[3] / "setup" / "python"
sys.path.insert(0, str(SETUP_PYTHON))

import migrate_delta_to_lakebase as migration  # noqa: E402
import retire_v1_secrets as retire  # noqa: E402

from backend.routers import apps, settings, users_groups  # noqa: E402

SLACK = "https://hooks.slack.com/" + "services/T000/B000/" + "x" * 16
PAT = "dapi" + "0123456789abcdef" * 2


class _Row(dict):
    def asDict(self, recursive=True):  # noqa: N802 - Spark Row API
        return dict(self)


class _Table:
    def __init__(self, rows):
        self.rows = rows

    def collect(self):
        return [_Row(r) for r in self.rows]


class _FakeSpark:
    """Just enough Spark for the v1 scrub: table reads, parameterized UPDATE, VACUUM."""

    def __init__(self, tables):
        self.tables = tables
        self.statements = []

    def table(self, name):
        key = name.split(".")[-1].strip("`")
        if key not in self.tables:
            err = Exception("missing")
            err.getCondition = lambda: "TABLE_OR_VIEW_NOT_FOUND"
            raise err
        return _Table(self.tables[key])

    def sql(self, statement, args=None):
        self.statements.append(statement)
        table = statement.split("`.`")[-1].split("`")[0] if "`.`" in statement else None
        if statement.startswith("UPDATE") and "= :value" in statement:
            column = statement.split("SET `")[1].split("`")[0]
            key_col = statement.split("WHERE `")[1].split("`")[0]
            for row in self.tables[table]:
                if row[key_col] == args["key"]:
                    row[column] = args["value"]
        elif statement.startswith("UPDATE") and "= NULL" in statement:
            column = statement.split("SET `")[1].split("`")[0]
            for row in self.tables[table]:
                row[column] = None


def _v1_tables():
    return {
        "app_settings": [
            {"id": "webhook", "settings_json": json.dumps({"slack_webhook_url": SLACK, "enabled": True})},
            {"id": "app", "settings_json": json.dumps({"feedback_url": SLACK, "company_name": "Acme"})},
            {"id": "pricing", "settings_json": json.dumps({"mode": "list"})},
        ],
        "app_cloud_connections": [
            {"id": "aws-1", "config_json": json.dumps({"role_arn": "arn:aws:iam::1:role/x", "secret_access_key": "s3cr3t"})},
            {"id": "gcp-1", "config_json": json.dumps({"project": "p", "secret_ref": {"scope": "s", "key": "k"}})},
        ],
        "app_webhook_settings": [{"id": 1, "slack_webhook_url": SLACK}],
    }


def test_retire_v1_scrub_removes_every_plaintext_credential_and_reports():
    tables = _v1_tables()
    spark = _FakeSpark(tables)
    report = retire.scrub(spark, "cat", "sch", now=datetime(2026, 12, 11, tzinfo=timezone.utc))

    assert report["rows_with_plaintext_before"] == {
        "app_settings": 2, "app_cloud_connections": 1, "app_webhook_settings": 1,
    }
    assert report["rows_with_plaintext_after"] == {
        "app_settings": 0, "app_cloud_connections": 0, "app_webhook_settings": 0,
    }
    dumped = json.dumps(tables)
    assert "hooks.slack.com" not in dumped and "s3cr3t" not in dumped
    # Non-secret settings and governed references survive.
    gcp = json.loads(tables["app_cloud_connections"][1]["config_json"])
    assert gcp["secret_ref"] == {"scope": "s", "key": "k"}
    app = json.loads(tables["app_settings"][1]["settings_json"])
    assert app["company_name"] == "Acme" and app["requires_secret_reconfiguration"] is True
    assert sorted(report["vacuumed"]) == ["app_cloud_connections", "app_settings", "app_webhook_settings"]
    assert report["delta_history_clear_after"] == "2026-12-18T00:00:00+00:00"
    assert report["report_version"] == retire.REPORT_VERSION


def test_retire_v1_scrub_is_idempotent_and_skips_missing_tables():
    tables = _v1_tables()
    del tables["app_webhook_settings"]
    spark = _FakeSpark(tables)
    retire.scrub(spark, "cat", "sch")
    spark.statements.clear()
    second = retire.scrub(spark, "cat", "sch")
    assert not any(s.startswith("UPDATE") for s in spark.statements)
    assert second["vacuumed"] == [] and "app_webhook_settings" not in second["rows_rewritten"]


def test_retire_v1_scrub_fails_loudly_if_anything_remains(monkeypatch):
    spark = _FakeSpark(_v1_tables())
    monkeypatch.setattr(spark, "sql", lambda *a, **k: None)  # writes silently do nothing
    with pytest.raises(RuntimeError, match="remain"):
        retire.scrub(spark, "cat", "sch")


def test_already_flagged_row_that_still_holds_a_secret_is_detected():
    assert retire._contains_secret({"requires_secret_reconfiguration": True, "token": "abc"})
    assert not retire._contains_secret({"requires_secret_reconfiguration": True, "region": "us"})


@pytest.mark.parametrize("value", [SLACK, PAT, "-----BEGIN " + "PRIVATE KEY-----\nabc", "AKIA" + "ABCDEFGHIJKLMNOP"])
def test_secret_values_are_dropped_whatever_key_they_use(value):
    migrated = migration._sanitize_state({"harmless_name": value, "keep": "x"})
    assert "harmless_name" not in migrated and migrated["keep"] == "x"
    assert migrated["requires_secret_reconfiguration"] is True
    connection = settings._sanitize_connection({"notes": value, "name": "c"})
    assert "notes" not in connection and connection["requires_secret_reconfiguration"] is True


def test_startup_scrub_rewrites_legacy_files_and_deletes_the_azure_file(tmp_path, monkeypatch):
    cloud = tmp_path / "cloud_connections.json"
    azure = tmp_path / "azure_connections.json"
    cloud.write_text(json.dumps([{"id": "a", "provider": "aws", "secret_access_key": "s3cr3t"}]))
    azure.write_text(json.dumps([{"id": "z", "client_secret": "az-secret", "tenant_id": "t"}]))
    monkeypatch.setattr(settings, "SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "CLOUD_CONNECTIONS_FILE", str(cloud))
    monkeypatch.setattr(settings, "AZURE_CONNECTIONS_FILE", str(azure))

    result = settings.scrub_legacy_connection_files()

    assert result == {"files_rewritten": 1, "files_deleted": 1, "credentials_removed": 2}
    assert not azure.exists()
    text = cloud.read_text()
    assert "s3cr3t" not in text and "az-secret" not in text
    saved = json.loads(text)
    assert {c["id"] for c in saved} == {"a", "z"}
    assert next(c for c in saved if c["id"] == "z")["provider"] == "azure"
    assert settings.scrub_legacy_connection_files()["credentials_removed"] == 0


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://cost-obs-123.aws.databricksapps.com", "https://cost-obs-123.aws.databricksapps.com"),
        ("https://my-app-1.azure.databricksapps.com/", "https://my-app-1.azure.databricksapps.com"),
        ("http://cost-obs-123.aws.databricksapps.com", ""),
        ("https://evil.example/x.databricksapps.com", ""),
        ("https://cost-obs.databricksapps.com.evil.example", ""),
        ("https://user:pw@cost-obs-123.aws.databricksapps.com", ""),
        ("https://cost-obs-123.aws.databricksapps.com:8443", ""),
        ("https://cost-obs-123.aws.databricksapps.com/path", ""),
        ("https://cost-obs-123.aws.databricksapps.com?x=1", ""),
        ("https://databricksapps.com", ""),
        ("https://169.254.169.254", ""),
    ],
)
def test_thumbnail_fetch_only_targets_databricks_apps_origins(url, expected):
    assert apps._safe_app_origin(url) == expected


def test_thumbnail_client_never_follows_redirects():
    source = Path(apps.__file__).read_text()
    assert "follow_redirects=True" not in source


@pytest.mark.parametrize("email", ['a" or userName pr "x', "a\\b@example.com", "a)b@example.com", "", "a\nb@x.com"])
def test_scim_user_filter_rejects_injection(email):
    with pytest.raises(ValueError):
        users_groups._scim_user_filter(email)


def test_scim_user_filter_accepts_normal_email():
    assert users_groups._scim_user_filter("first.last+tag@example.com") == 'userName eq "first.last+tag@example.com"'


def test_no_route_mints_or_returns_personal_access_tokens():
    from backend.app import app

    paths = {getattr(r, "path", "") for r in app.routes}
    assert "/api/setup/generate-token" not in paths
    backend = Path(apps.__file__).parents[1]
    for source in backend.rglob("*.py"):
        if "/tests/" in str(source):
            continue
        assert "tokens.create(" not in source.read_text(), source


def test_smtp_errors_never_echo_server_text_or_password(monkeypatch):
    import smtplib

    from backend import email_service

    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_USERNAME", "user")
    monkeypatch.setenv("SMTP_PASSWORD", "hunter2-pw")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "from@example.com")

    class _Boom:
        def __init__(self, *a, **k):
            raise smtplib.SMTPResponseException(535, b"auth hunter2-pw rejected")

    monkeypatch.setattr(email_service.smtplib, "SMTP", _Boom)
    monkeypatch.setattr(email_service.smtplib, "SMTP_SSL", _Boom, raising=False)
    result = email_service.test_smtp_connection()
    assert result["success"] is False
    assert "hunter2-pw" not in json.dumps(result)
    assert "rejected" not in json.dumps(result)
    assert "SMTP 535" in result["error"]
