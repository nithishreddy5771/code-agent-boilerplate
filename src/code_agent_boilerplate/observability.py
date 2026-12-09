"""Structured logs and optional OpenTelemetry spans, both keyed by run id.

Tracing is off unless an OTLP endpoint is configured and the OpenTelemetry
packages are installed, so the starter keeps its small dependency set.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

RUN_ID: ContextVar[str] = ContextVar("run_id", default="-")
_TRACER: Any = None


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with the run id that produced it."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
            "run_id": getattr(record, "run_id", RUN_ID.get()),
        }
        payload.update(getattr(record, "fields", {}) or {})
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger("code_agent")
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False


@contextmanager
def run_context(run_id: str) -> Iterator[None]:
    """Every log line and span inside this block carries ``run_id``."""
    token = RUN_ID.set(run_id)
    try:
        yield
    finally:
        RUN_ID.reset(token)


def log(event: str, **fields: Any) -> None:
    logging.getLogger("code_agent").info(
        event, extra={"fields": fields, "run_id": RUN_ID.get()}
    )


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[None]:
    if _TRACER is None:
        yield
        return
    with _TRACER.start_as_current_span(name) as current:
        for key, value in attributes.items():
            current.set_attribute(key, value)
        yield


def init_tracing(endpoint: str, service_name: str = "code-agent") -> bool:
    """Send spans over OTLP when an endpoint is set and the SDK is installed."""
    global _TRACER
    if not endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    _TRACER = trace.get_tracer(service_name)
    return True
