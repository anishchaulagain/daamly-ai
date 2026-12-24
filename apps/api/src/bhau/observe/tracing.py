"""Exporting traces, when somewhere is listening.

The code creates spans unconditionally: a scan, each stage, each model call.
Without a configured exporter those go to OpenTelemetry's no-op tracer and
cost next to nothing. Setting ``OTEL_EXPORTER_OTLP_ENDPOINT`` -- the standard
variable, so any OTLP backend works -- turns them into real traces. Locally,
``docker compose --profile observability up`` starts Jaeger on
http://localhost:16686 with OTLP on port 4318.
"""

from __future__ import annotations

import logging
import os

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

logger = logging.getLogger(__name__)

SERVICE_NAME = "daamly-api"

_configured = False


def configure_tracing() -> bool:
    """Start exporting spans if an OTLP endpoint is configured.

    Returns whether it did. Safe to call more than once: OpenTelemetry allows
    the global tracer provider to be set only once per process.
    """
    global _configured
    if _configured:
        return True

    if not (
        os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    ):
        return False

    # Imported here so a deployment without tracing never loads the exporter.
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    service = os.environ.get("OTEL_SERVICE_NAME", SERVICE_NAME)
    provider = TracerProvider(resource=Resource.create({"service.name": service}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)

    _configured = True
    logger.info("exporting traces over OTLP as %s", service)
    return True
