import asyncio
import socket
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from backend import alerting
from backend.routers import settings


def _public_dns(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]


def _private_dns(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]


def test_cloud_connection_rejects_plaintext_credentials():
    with pytest.raises(ValidationError):
        settings.CloudConnectionCreate(
            name="aws",
            provider="aws",
            secret_access_key="plaintext",
        )


def test_cloud_connection_accepts_governed_secret_refs_only():
    model = settings.CloudConnectionCreate(
        name="aws",
        provider="aws",
        secret_refs={
            "access_key_id": {"scope": "cost-obs", "key": "aws-access-key"},
            "secret_access_key": {"scope": "cost-obs", "key": "aws-secret-key"},
        },
    )
    assert model.secret_refs["secret_access_key"].scope == "cost-obs"


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.slack.com/services/T/B/X",
        "https://hooks.slack.com@127.0.0.1/services/T/B/X",
        "https://127.0.0.1/services/T/B/X",
        "https://hooks.slack.com/services/T/B/X?redirect=http://127.0.0.1",
        "https://hooks.slack.com/other/T/B/X",
    ],
)
def test_slack_webhook_validation_rejects_ssrf_shapes(url):
    with pytest.raises(ValueError):
        settings._validate_slack_webhook_url(url, resolver=_public_dns)


def test_slack_webhook_requires_public_dns():
    url = "https://hooks.slack.com/services/T123/B123/token_123"
    assert settings._validate_slack_webhook_url(url, resolver=_public_dns) == url
    with pytest.raises(ValueError, match="public"):
        settings._validate_slack_webhook_url(url, resolver=_private_dns)


def test_webhook_persistence_writes_reference_not_url(monkeypatch):
    saved = []
    monkeypatch.setattr("backend.db.lakebase_available", lambda: True)
    monkeypatch.setattr(
        "backend.db.lb_set_config_strict",
        lambda key, value: saved.append((key, value)),
    )

    settings._save_webhook_to_table(
        {"secret_ref": {"scope": "cost-obs", "key": "slack-webhook"}}
    )

    assert saved == [(
        "webhook_settings",
        {"secret_ref": {"scope": "cost-obs", "key": "slack-webhook"}},
    )]
    assert "hooks.slack.com" not in repr(saved)


def test_slack_transport_returns_redirect_without_following(monkeypatch):
    connection = Mock()
    connection.getresponse.return_value.status = 302
    factory = Mock(return_value=connection)
    monkeypatch.setattr(settings, "_PinnedHTTPSConnection", factory)

    assert settings._post_slack("https://hooks.slack.com/services/T/B/mock", {}, resolver=_public_dns) == 302
    factory.assert_called_once_with("hooks.slack.com", "8.8.8.8", timeout=10)
    assert connection.request.call_args.args == ("POST", "/services/T/B/mock")
    connection.request.assert_called_once()
    connection.close.assert_called_once()


def test_slack_reference_failure_does_not_expose_secret(monkeypatch, caplog):
    monkeypatch.setattr(settings, "_resolve_secret", Mock(side_effect=RuntimeError("test-secret")))
    with pytest.raises(HTTPException) as exc_info:
        settings._validate_and_save_webhook_ref({"scope": "cost-obs", "key": "slack"})
    assert exc_info.value.status_code == 422
    assert "test-secret" not in exc_info.value.detail
    assert "test-secret" not in caplog.text


@pytest.mark.parametrize("failure_point", ["_resolved_slack_webhook_url", "_post_slack"])
def test_slack_endpoint_and_scheduler_redact_failure(monkeypatch, caplog, failure_point):
    request = Mock()
    monkeypatch.setattr(settings, "_require_admin", Mock())
    monkeypatch.setattr(settings, "_resolved_slack_webhook_url", lambda: "mock-url")
    monkeypatch.setattr(settings, failure_point, Mock(side_effect=RuntimeError("test-secret")))
    monkeypatch.setattr(alerting, "evaluate_alerts", lambda: {"breaches": [{"type": "mock"}]})

    test_result = asyncio.run(settings.test_webhook(request))
    send_result = asyncio.run(settings.send_webhook_alert({}))
    schedule_result = alerting.run_alert_check()

    assert not test_result["success"]
    assert not send_result["success"]
    assert not schedule_result["sent"]
    assert "test-secret" not in repr((test_result, send_result, schedule_result))
    assert "test-secret" not in caplog.text


def _dns(*addresses):
    def resolver(*_args, **_kwargs):
        family = {4: socket.AF_INET, 6: socket.AF_INET6}
        return [
            (family[6 if ":" in a else 4], socket.SOCK_STREAM, 6, "", (a, 443))
            for a in addresses
        ]
    return resolver


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.slack.com:443/services/T1/B1/abc",
        "https://HOOKS.SLACK.COM/services/T1/B1/abc",
    ],
)
def test_slack_webhook_accepts_documented_shapes(url):
    assert settings._validate_slack_webhook_url(url, resolver=_public_dns)


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.slack.com:8443/services/T1/B1/abc",
        "https://hooks.slack.com/services/T1/B1/abc/",
        "https://hooks.slack.com/services/T1/B1/abc#frag",
        "https://user:pw@hooks.slack.com/services/T1/B1/abc",
        "https://hooks.slack.com.evil.example/services/T1/B1/abc",
        "ftp://hooks.slack.com/services/T1/B1/abc",
    ],
)
def test_slack_webhook_rejects_other_shapes(url):
    with pytest.raises(ValueError):
        settings._validate_slack_webhook_url(url, resolver=_public_dns)


@pytest.mark.parametrize(
    "addresses",
    [
        ("::1",),
        ("::ffff:127.0.0.1",),
        ("fd00:ec2::254",),
        ("169.254.169.254",),
        ("10.0.0.5",),
        ("192.168.1.10",),
        ("172.16.0.1",),
        ("8.8.8.8", "10.0.0.5"),  # mixed public and private answers
        (),  # empty answer
    ],
)
def test_slack_webhook_rejects_non_public_dns(addresses):
    with pytest.raises(ValueError):
        settings._validate_slack_webhook_url(
            "https://hooks.slack.com/services/T1/B1/abc", resolver=_dns(*addresses)
        )


def test_slack_delivery_resolves_once_and_connects_to_the_validated_address(monkeypatch):
    calls = []

    def resolver(*args, **kwargs):
        calls.append(args)
        return _public_dns()

    connection = Mock()
    connection.getresponse.return_value.status = 200
    factory = Mock(return_value=connection)
    monkeypatch.setattr(settings, "_PinnedHTTPSConnection", factory)

    assert settings._post_slack("https://hooks.slack.com/services/T1/B1/abc", {"text": "x"}, resolver=resolver) == 200
    assert len(calls) == 1
    factory.assert_called_once_with("hooks.slack.com", "8.8.8.8", timeout=10)


def test_slack_delivery_refuses_private_dns_before_connecting(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(settings, "_PinnedHTTPSConnection", factory)
    with pytest.raises(ValueError):
        settings._post_slack("https://hooks.slack.com/services/T1/B1/abc", {}, resolver=_private_dns)
    factory.assert_not_called()


def test_webhook_save_reports_failure_when_lakebase_write_fails(monkeypatch):
    monkeypatch.setattr("backend.db.lakebase_available", lambda: True)

    def failing(*_args, **_kwargs):
        raise RuntimeError("connection refused")

    monkeypatch.setattr("backend.db.lb_set_config_strict", failing)
    monkeypatch.setattr(settings, "_resolve_secret", lambda ref: "https://hooks.slack.com/services/T1/B1/abc")
    monkeypatch.setattr(settings, "_validate_slack_webhook_url", lambda url, **kw: url)
    with pytest.raises(HTTPException) as exc_info:
        settings._validate_and_save_webhook_ref({"scope": "cost-obs", "key": "slack"})
    assert exc_info.value.status_code == 503


def test_pinned_connection_dials_address_and_verifies_slack_hostname(monkeypatch):
    dialed = []
    monkeypatch.setattr(settings.socket, "create_connection", lambda addr, timeout: dialed.append(addr) or "raw-sock")
    conn = settings._PinnedHTTPSConnection("hooks.slack.com", "8.8.8.8", timeout=10)
    context = Mock()
    context.wrap_socket.return_value = "tls-sock"
    conn._context = context
    conn.connect()
    assert dialed == [("8.8.8.8", 443)]
    context.wrap_socket.assert_called_once_with("raw-sock", server_hostname="hooks.slack.com")
    assert conn.sock == "tls-sock"
