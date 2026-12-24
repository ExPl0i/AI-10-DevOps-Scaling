"""Трассировка: путь одного запроса через все сервисы (Т4.Б1.5).

    setup_tracing("trips", app)       вызывает common/service.py при запуске сервиса
    setup_tracing("worker")           вызывает vision/celery_app.py в процессе воркера

После этого каждый запрос оставляет участки (span): прием запроса, вызов соседа, запрос к базе. У участков одного
запроса общий идентификатор трассы. Соседу он едет в заголовке traceparent:

    traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-03
                 версия, трасса, участок отправителя, флаги

Флаги складываются: 1 – трассу сохраняют, 2 – идентификатор трассы случайный.

Готовые участки фоновый поток раз в секунду отправляет в Jaeger по протоколу OTLP. Jaeger не отвечает – участки
пропадают, а сервис работает дальше.
"""

import logging

import requests
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import Decision, ParentBased, Sampler, SamplingResult, TraceIdRatioBased

from config import settings

QUIET_URLS = "/health,/ready,/metrics"       # служебные адреса: их спрашивают Docker и Prometheus, а не пользователи


class RootSampler(Sampler):
    """Готовое: решает, сохранять ли новую трассу. У продолжения чужой трассы решение уже принято, см. ParentBased.

    Запрос к базе или соседу без родителя трассу не начинает: сервис trips дважды в секунду проверяет исходящий
    ящик, и такие трассы завалили бы все остальные. Из запросов пользователей сохраняется доля rate."""

    def __init__(self, rate: float):
        self.ratio = TraceIdRatioBased(rate)

    def should_sample(self, parent_context, trace_id, name, kind=None, *args, **kwargs) -> SamplingResult:
        if kind is trace.SpanKind.CLIENT:
            return SamplingResult(Decision.DROP)
        return self.ratio.should_sample(parent_context, trace_id, name, kind, *args, **kwargs)

    def get_description(self) -> str:
        return f"RootSampler({self.ratio.rate})"


def make_exporter() -> OTLPSpanExporter:
    """Готовое: отправитель участков в Jaeger. trust_env=False – мимо прокси, Jaeger стоит в той же сети."""
    session = requests.Session()
    session.trust_env = False
    return OTLPSpanExporter(endpoint=f"{settings.otlp_endpoint}/v1/traces", session=session, timeout=3)


# ================================================================ З1. Подключение OpenTelemetry

def make_provider(service: str) -> TracerProvider:
    """Источник участков сервиса: кто их создает (Resource), какие сохранять (sampler), куда отправлять (processor)."""
    resource = Resource.create({
        "service.name": service,
        "service.version": settings.version,
        "deployment.environment.name": settings.stand,
    })
    provider = TracerProvider(resource=resource, sampler=ParentBased(root=RootSampler(settings.trace_sample)))
    if settings.otlp_endpoint:                             # не задан в быстрых тестах: отправлять некуда
        provider.add_span_processor(BatchSpanProcessor(make_exporter(), schedule_delay_millis=1000))
    return provider


def instrument_app(app) -> None:
    """Участок на каждый запрос к сервису. Заголовок traceparent есть – участок продолжает трассу отправителя."""
    FastAPIInstrumentor.instrument_app(app, excluded_urls=QUIET_URLS, exclude_spans=["receive", "send"])


def instrument_libraries() -> None:
    """Участок на каждый вызов соседа (httpx, он же добавляет traceparent) и на каждый запрос к базе (psycopg)."""
    HTTPXClientInstrumentor().instrument()
    try:
        from opentelemetry.instrumentation.psycopg import PsycopgInstrumentor
    except ImportError:                                    # у шлюза базы нет, и библиотеки psycopg в его образе нет
        return
    PsycopgInstrumentor().instrument()


# ================================================================ Готовое

def setup_tracing(service: str, app=None) -> None:
    """Источник участков один на процесс. В тестах несколько сервисов живут в одном процессе: остается первый."""
    logging.getLogger("opentelemetry").setLevel(logging.CRITICAL)      # Jaeger выключен – не жаловаться каждую секунду
    if not isinstance(trace.get_tracer_provider(), TracerProvider):
        trace.set_tracer_provider(make_provider(service))
        instrument_libraries()
    if app is not None:
        instrument_app(app)
