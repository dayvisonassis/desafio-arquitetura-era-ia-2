"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector.

O que vai para o trace é decidido aqui, numa configuração só (config.CAPTURE_CONTENT, derivada de APP_ENV):
em production, só metadados (empresa, origem, tokens, ids de documentos); em development, também a
pergunta, as mensagens enviadas ao modelo e a resposta. CPF e salário são redigidos depois, no Collector.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span, key: str, value) -> None:
    """Grava um atributo de conteúdo só quando o ambiente permite."""
    if config.CAPTURE_CONTENT:
        span.set_attribute(key, value)


def messages_json(messages: list[dict]) -> str:
    """Mensagens no formato de gen_ai.input.messages / gen_ai.output.messages (GenAI semantic conventions)."""
    return json.dumps([{"role": m["role"], "parts": [{"type": "text", "content": m["content"]}]} for m in messages],
                      ensure_ascii=False)


def trace_id_hex(span) -> str:
    return format(span.get_span_context().trace_id, "032x")
