"""One completion event per HTTP request, outside FastAPI's error and auth handlers."""

import asyncio
import json
import logging
import os
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.logs import SeverityNumber
from starlette.datastructures import Headers, MutableHeaders
from starlette.routing import Mount

from backend import access_audit
from backend.route_policy import trusted_email

SERVICE = "cost-obs-v2"
logger = logging.getLogger("cost_obs.api_access")
logger.setLevel(logging.INFO)
diagnostics = logging.getLogger("cost_obs.telemetry")
_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD", "TRACE", "CONNECT"}


class Signals:
    """Private SDK providers: never auto-instrument headers, SQL, URLs or exception messages."""

    def __init__(self, traces, metrics, logs):
        self.tracer = traces.get_tracer(SERVICE)
        self.logs = logs.get_logger(SERVICE)
        meter = metrics.get_meter(SERVICE)
        self.count = meter.create_counter("cost_obs.http.requests", unit="{request}")
        self.duration = meter.create_histogram("http.server.request.duration", unit="s")

    @classmethod
    def configured(cls, cleanup):
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip().rstrip("/")
        if not endpoint or os.getenv("OTEL_SDK_DISABLED", "").lower() == "true":
            return None
        # The exporters here speak OTLP/HTTP (protobuf). Databricks Apps telemetry
        # sets OTEL_EXPORTER_OTLP_ENDPOINT to its gRPC-only sidecar together with
        # OTEL_EXPORTER_OTLP_PROTOCOL=grpc, where every HTTP export would fail, so
        # any other protocol skips external export. Local audit events are unaffected,
        # and Apps telemetry still collects them from the app's stdout.
        protocol = os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL", "").strip().lower() or "http/protobuf"
        if protocol != "http/protobuf":
            diagnostics.warning(
                "OTLP export skipped: OTEL_EXPORTER_OTLP_PROTOCOL=%s, and this app exports "
                "OTLP/HTTP only. To export to your own collector, set "
                "OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf with its HTTPS endpoint. Local API "
                "audit events stay on.",
                protocol,
            )
            return None
        url = urlsplit(endpoint)
        if (
            not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
            )
        ):
            raise ValueError("Expected an HTTPS OTLP collector or local HTTP collector")
        from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource(
            {
                "service.name": os.getenv("OTEL_SERVICE_NAME") or SERVICE,
                "service.instance.id": uuid4().hex,
            }
        )
        traces = TracerProvider(resource=resource, shutdown_on_exit=False)
        cleanup.callback(traces.shutdown)
        traces.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint + "/v1/traces", timeout=3))
        )
        logs = LoggerProvider(resource=resource, shutdown_on_exit=False)
        cleanup.callback(logs.shutdown)
        logs.add_log_record_processor(
            BatchLogRecordProcessor(OTLPLogExporter(endpoint + "/v1/logs", timeout=3))
        )
        reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(endpoint + "/v1/metrics", timeout=3)
        )
        metrics = MeterProvider(resource=resource, metric_readers=[reader], shutdown_on_exit=False)
        cleanup.callback(metrics.shutdown)
        return cls(traces, metrics, logs)

    def finish(self, span, event, labels, seconds):
        span.set_attributes(labels)
        if event["outcome"] in {"failed", "cancelled"}:
            span.set_status(trace.StatusCode.ERROR)
        self.logs.emit(body=event["event"], attributes=event, severity_number=SeverityNumber.INFO)
        self.count.add(1, labels)
        self.duration.record(seconds, labels)


def route_templates(routes):
    """Include hidden and prefixed routes, even when auth short-circuits routing."""
    for route in routes:
        contexts = getattr(route, "effective_route_contexts", None)
        for item in contexts() if contexts else (route,):
            if hasattr(item, "path_regex"):
                yield item.path_regex, item.path + ("/{path}" if isinstance(item, Mount) else "")


def _outcome(status, complete, failure):
    if failure:
        return failure
    if not complete or status >= 500:
        return "failed"
    if status in (401, 403):
        return "denied"
    if status >= 400:
        return "rejected"
    return "redirect" if status >= 300 else "success"


class RequestLoggingMiddleware:
    def __init__(self, app, routes=None):
        self.app = app
        self.templates = tuple(route_templates(routes or ()))
        self.cleanup = ExitStack()
        try:
            self.signals = Signals.configured(self.cleanup)
        except Exception:
            self.signals = None
            diagnostics.error(
                "OpenTelemetry initialization failed; local API auditing remains active"
            )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            try:
                await self.app(scope, receive, send)
            finally:
                if scope["type"] == "lifespan":
                    try:
                        await asyncio.to_thread(self.cleanup.close)
                    except Exception:
                        diagnostics.error("OpenTelemetry shutdown failed")
            return

        method = scope["method"] if scope["method"] in _METHODS else "_OTHER"
        path = scope["path"]
        route = next(
            (
                name
                for regex, name in self.templates
                if regex.fullmatch(path)
                and (not path.startswith("/api/") or name.startswith("/api/"))
            ),
            "unmatched",
        )
        email = trusted_email(Headers(scope=scope))
        actor = access_audit._alias("user", email) if email else "unverified"
        request_id = uuid4().hex
        token = access_audit.request_id.set(request_id)
        started = time.perf_counter()
        status = 0
        complete = False
        failure = None
        span = None
        context = ExitStack()

        async def send_response(message):
            nonlocal status, complete
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["x-request-id"] = request_id
            await send(message)
            if message["type"] == "http.response.pathsend" or (
                message["type"] == "http.response.body" and not message.get("more_body")
            ):
                complete = True

        try:
            if self.signals:
                try:
                    span = context.enter_context(
                        self.signals.tracer.start_as_current_span(
                            f"{method} {route}",
                            context=Context(),
                            kind=trace.SpanKind.SERVER,
                            attributes={"cost_obs.request_id": request_id},
                            record_exception=False,
                            set_status_on_exception=False,
                        )
                    )
                except Exception:
                    diagnostics.error("OpenTelemetry span unavailable")
            await self.app(scope, receive, send_response)
        except BaseException as exc:
            failure = "cancelled" if isinstance(exc, asyncio.CancelledError) else "failed"
            raise
        finally:
            try:
                seconds = time.perf_counter() - started
                status = status or (499 if failure == "cancelled" else 500)
                labels = {
                    "http.request.method": method,
                    "http.route": route,
                    "http.response.status_code": status,
                    "outcome": _outcome(status, complete, failure),
                }
                role = scope.get("state", {}).get("cost_obs_role")
                event = {
                    "event": "cost_obs.api_access",
                    "version": 1,
                    "service": SERVICE,
                    "role": role
                    if role in ("admin", "consumer", "restricted", "installer")
                    else "not_evaluated",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "request_id": request_id,
                    "actor": actor,
                    "duration_ms": round(seconds * 1000, 3),
                    "response_complete": complete,
                    **labels,
                }
                if span:
                    try:
                        ids = span.get_span_context()
                        if ids.is_valid:
                            event.update(
                                trace_id=f"{ids.trace_id:032x}", span_id=f"{ids.span_id:016x}"
                            )
                    except Exception:
                        diagnostics.error("OpenTelemetry correlation unavailable")
                logger.info("%s", json.dumps(event, separators=(",", ":")))
                if span:
                    self.signals.finish(span, event, labels, seconds)
            except Exception:
                diagnostics.error("HTTP telemetry emission failed")
            finally:
                access_audit.request_id.reset(token)
                try:
                    context.close()
                except Exception:
                    diagnostics.error("OpenTelemetry span close failed")


class AuditedFastAPI(FastAPI):
    def build_middleware_stack(self):
        # Starlette's ServerErrorMiddleware is outside all add_middleware calls.
        return RequestLoggingMiddleware(super().build_middleware_stack(), self.routes)
