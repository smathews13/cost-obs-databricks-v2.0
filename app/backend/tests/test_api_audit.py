import asyncio
import json
import re
from contextlib import ExitStack
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from backend import access_audit, api_audit
from backend.app import app


def events(caplog):
    return [json.loads(r.getMessage()) for r in caplog.records if r.name == "cost_obs.api_access"]


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_PROTOCOL", raising=False)
    monkeypatch.setenv("DATABRICKS_APP_NAME", "demo")
    monkeypatch.setenv("COST_OBS_MASKING_KEY", "test-key")


@pytest.mark.asyncio
async def test_all_registered_http_methods_before_dispatch(caplog):
    # Exercise the production outer boundary without executing customer writes.
    boundary = app.build_middleware_stack()
    assert isinstance(boundary, api_audit.RequestLoggingMiddleware)

    async def denied(scope, receive, send):
        await send({"type": "http.response.start", "status": 403, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    boundary.app = denied
    expected = []
    for root in app.routes:
        for route in (
            root.effective_route_contexts() if hasattr(root, "effective_route_contexts") else [root]
        ):
            for method in sorted(getattr(route, "methods", ()) or ()):
                path = re.sub(r"\{[^}]+\}", "123", route.path)
                expected.append((method, route.path))
                await boundary(
                    {"type": "http", "path": path, "method": method, "headers": []},
                    AsyncMock(),
                    AsyncMock(),
                )
    rows = events(caplog)
    assert len(expected) > 100
    assert [(row["http.request.method"], row["http.route"]) for row in rows] == expected
    assert {row["outcome"] for row in rows} == {"denied"}
    assert len({row["request_id"] for row in rows}) == len(expected)


def test_live_stack_health_denial_and_preflight(caplog):
    client = TestClient(app)
    health = client.get("/api/health")
    denied = client.post("/api/settings/user-permissions")
    preflight = client.options(
        "/api/health",
        headers={
            "origin": "http://localhost:5173",
            "access-control-request-method": "GET",
        },
    )
    assert health.status_code == 200 and denied.status_code == 401
    rows = events(caplog)
    assert [row["request_id"] for row in rows] == [
        response.headers["x-request-id"] for response in (health, denied, preflight)
    ]
    assert rows[1]["outcome"] == "denied"
    change = next(
        json.loads(r.getMessage()) for r in caplog.records if r.name == "cost_obs.access_audit"
    )
    assert change["request_id"] == rows[1]["request_id"]


def test_hidden_route_failure_and_unknown_path(caplog):
    api = api_audit.AuditedFastAPI()

    @api.post("/hidden/{user}", include_in_schema=False)
    def hidden(user: str):
        raise RuntimeError("private-exception")

    client = TestClient(api, raise_server_exceptions=False)
    result = client.post(
        "/hidden/alice@example.org?token=private-query",
        headers={"X-Forwarded-Email": "alice@example.org", "X-Request-ID": "private-id"},
        json={"sql": "private-body"},
    )
    assert result.status_code == 500
    assert client.get("/private-missing").status_code == 404
    failure, missing = events(caplog)
    assert failure["http.route"] == "/hidden/{user}" and failure["outcome"] == "failed"
    assert failure["actor"] == access_audit._alias("user", "alice@example.org")
    assert failure["request_id"] == result.headers["x-request-id"]
    assert missing["http.route"] == "unmatched" and missing["outcome"] == "rejected"
    assert "private-" not in str(events(caplog)) and "alice" not in str(events(caplog))


@pytest.mark.asyncio
async def test_cancelled_stream_preserves_actual_status(caplog):
    async def stream(scope, receive, send):
        await send({"type": "http.response.start", "headers": [], "status": 200})
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await api_audit.RequestLoggingMiddleware(stream)(
            {"type": "http", "path": "/stream", "method": "GET", "headers": []},
            AsyncMock(),
            AsyncMock(),
        )
    [event] = events(caplog)
    assert event["outcome"] == "cancelled" and not event["response_complete"]
    assert event["http.response.status_code"] == 200
    assert access_audit.request_id.get() == "-"


def test_otel_correlation_and_bounded_dimensions(monkeypatch, caplog):
    traces, logs = TracerProvider(), LoggerProvider()
    spans, records = InMemorySpanExporter(), InMemoryLogRecordExporter()
    traces.add_span_processor(SimpleSpanProcessor(spans))
    logs.add_log_record_processor(SimpleLogRecordProcessor(records))
    reader = InMemoryMetricReader()
    meters = MeterProvider(metric_readers=[reader])
    signals = api_audit.Signals(traces, meters, logs)
    monkeypatch.setattr(api_audit.Signals, "configured", staticmethod(lambda cleanup: signals))
    api = api_audit.AuditedFastAPI()
    with TestClient(api) as client:
        assert client.get("/not-found?secret=private").status_code == 404
    [event] = events(caplog)
    [span] = spans.get_finished_spans()
    [record] = records.get_finished_logs()
    assert span.context.trace_id == record.log_record.trace_id == int(event["trace_id"], 16)
    assert record.log_record.attributes["request_id"] == event["request_id"]
    metrics = reader.get_metrics_data().resource_metrics[0].scope_metrics[0].metrics
    assert {m.name for m in metrics} == {"cost_obs.http.requests", "http.server.request.duration"}
    for metric in metrics:
        assert set(metric.data.data_points[0].attributes) == {
            "http.request.method",
            "http.route",
            "http.response.status_code",
            "outcome",
        }
    meters.shutdown()
    traces.shutdown()
    logs.shutdown()


def test_bad_exporter_configuration_keeps_audit(monkeypatch, caplog):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "not-an-endpoint")
    assert TestClient(api_audit.AuditedFastAPI()).get("/missing").status_code == 404
    assert len(events(caplog)) == 1


@pytest.mark.parametrize("sampler", ["always_on", "always_off"])
def test_otlp_batch_export_and_shutdown(monkeypatch, caplog, sampler):
    from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.logs.export import LogRecordExportResult
    from opentelemetry.sdk.metrics.export import MetricExportResult
    from opentelemetry.sdk.trace.export import SpanExportResult

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.org")
    monkeypatch.setenv("OTEL_TRACES_SAMPLER", sampler)
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    exported = set()

    def capture(result):
        def export(exporter, batch, **kwargs):
            exported.add(exporter._endpoint)
            return result

        return export

    monkeypatch.setattr(OTLPLogExporter, "export", capture(LogRecordExportResult.SUCCESS))
    monkeypatch.setattr(OTLPMetricExporter, "export", capture(MetricExportResult.SUCCESS))
    monkeypatch.setattr(OTLPSpanExporter, "export", capture(SpanExportResult.SUCCESS))
    with TestClient(api_audit.AuditedFastAPI()) as client:
        assert client.get("/missing").status_code == 404
    assert len(events(caplog)) == 1
    expected = {"metrics", "logs"}
    if sampler == "always_on":
        expected.add("traces")
    assert exported == {f"https://collector.example.org/v1/{signal}" for signal in expected}


@pytest.mark.parametrize("protocol", ["grpc", "http/json"])
def test_apps_grpc_sidecar_skips_export_but_keeps_audit(monkeypatch, caplog, protocol):
    # Databricks Apps telemetry: gRPC-only sidecar on localhost:4314.
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4314")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", protocol)
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    assert api_audit.Signals.configured(ExitStack()) is None
    assert any("OTLP export skipped" in r.getMessage() for r in caplog.records)
    assert TestClient(api_audit.AuditedFastAPI()).get("/missing").status_code == 404
    assert len(events(caplog)) == 1


def test_explicit_http_protobuf_still_exports(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://collector.example.org")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "http/protobuf")
    monkeypatch.delenv("OTEL_SDK_DISABLED", raising=False)
    with ExitStack() as cleanup:
        assert api_audit.Signals.configured(cleanup) is not None
