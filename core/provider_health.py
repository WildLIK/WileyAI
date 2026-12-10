"""Failure and timing semantics shared by the existing provider paths."""
import asyncio
from contextlib import aclosing
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import time

import httpx


REASONS = {
    "offline": "Сеть недоступна. Проверьте подключение.",
    "connection": "Не удалось подключиться к серверу модели. Проверьте адрес и запуск сервера.",
    "connect_timeout": "Сервер не ответил при подключении.",
    "first_timeout": "Первый фрагмент модели не получен вовремя.",
    "next_timeout": "Модель перестала присылать ответ.",
    "total_timeout": "Достигнуто ограничение общего времени запроса.",
    "queue_timeout": "Другой запрос ещё занимает очередь. Повторите после его завершения.",
    "authorization": "Подключение требует входа или действующего ключа.",
    "rate_limit": "Провайдер ограничил частоту запросов. Повторите позже.",
    "quota": "Квота провайдера исчерпана. Проверьте лимит в аккаунте.",
    "server": "Сервер модели временно недоступен.",
    "model_missing": "Выбранная модель недоступна на этом сервере.",
    "resources": "Серверу не хватает оперативной или видеопамяти для модели.",
    "configuration": "Проверьте настройки источника и выбранную модель.",
    "format": "Провайдер вернул ответ в неподдерживаемом формате.",
    "interrupted": "Поток от провайдера прервался.",
    "unknown": "Не удалось получить ответ модели.",
}

class ProviderFailure(ValueError):
    def __init__(self, code, *, retry_after=None, schema_unsupported=False):
        self.code = code
        self.retry_after = retry_after
        self.schema_unsupported = schema_unsupported
        super().__init__(REASONS[code])

    def event(self):
        return {"code": self.code, "text": str(self), "retry_after": self.retry_after}


def retry_seconds(value):
    if value is None:
        return None
    try:
        wait = float(value)
    except ValueError:
        try:
            stamp = parsedate_to_datetime(value)
            wait = (stamp - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return math.ceil(max(0, wait)) if math.isfinite(wait) else None


def failure_for_status(status, retry_after=None, body=""):
    body = body[:16384].casefold()
    schema = status in {400, 422} and any(word in body for word in ("response_format", "json_schema", "structured output"))
    if status in {401, 403}:
        code = "authorization"
    elif any(word in body for word in ("insufficient_quota", "quota_exceeded", "billing_hard_limit", "billing_not_active", "usage_limit_exceeded")) or status == 402:
        code = "quota"
    elif status == 429:
        code = "rate_limit"
    elif any(word in body for word in ("out of memory", "more system memory", "memory allocation", "insufficient vram")) or status == 507:
        code = "resources"
    elif status == 404 or "model_not_found" in body:
        code = "model_missing"
    elif status >= 500:
        code = "server"
    else:
        code = "configuration"
    return ProviderFailure(code, retry_after=retry_seconds(retry_after) if code in {"rate_limit", "server"} else None,
                           schema_unsupported=schema)


def classify(error):
    if isinstance(error, ProviderFailure):
        return error
    if isinstance(error, httpx.HTTPStatusError):
        response = error.response
        body = response.text if response.is_stream_consumed else ""
        return failure_for_status(response.status_code, response.headers.get("Retry-After"), body)
    status = getattr(error, "status", None)
    if isinstance(status, int) and status >= 400:
        return failure_for_status(status, body=str(getattr(error, "code", "")))
    remote_code = str(getattr(error, "code", ""))
    if remote_code:
        failure = failure_for_status(400, body=remote_code)
        if failure.code != "configuration":
            return failure
    if isinstance(error.__cause__, httpx.HTTPError):
        return classify(error.__cause__)
    if isinstance(error, (httpx.ConnectTimeout,)):
        return ProviderFailure("connect_timeout")
    if isinstance(error, httpx.ConnectError):
        cause = error
        while cause is not None:
            if isinstance(cause, OSError) and cause.errno in {51, 65, 101, 113, 10051, 10065}:
                return ProviderFailure("offline")
            cause = cause.__cause__
        return ProviderFailure("connection")
    if isinstance(error, (httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError)):
        return ProviderFailure("interrupted")
    if isinstance(error, (json.JSONDecodeError, KeyError, TypeError)):
        return ProviderFailure("format")
    if isinstance(error, MemoryError):
        return ProviderFailure("resources")
    return ProviderFailure("unknown")


@dataclass(frozen=True)
class Budget:
    first: float
    next: float
    total: float

LOCAL = Budget(110, 45, 240)
REMOTE = Budget(60, 32, 150)
transport_metrics = ContextVar("provider_transport_metrics", default=None)


async def bounded_output(source, budget, *, deadline=None, metrics=None):
    total_deadline = deadline if deadline is not None else time.monotonic() + budget.total
    text_deadline = time.monotonic() + budget.first
    seen = False
    async with aclosing(source):
        while True:
            until = min(total_deadline, text_deadline)
            try:
                remaining = until - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                token = transport_metrics.set(metrics)
                try:
                    item = await asyncio.wait_for(anext(source), remaining)
                finally:
                    transport_metrics.reset(token)
            except StopAsyncIteration:
                return
            except TimeoutError as error:
                code = "total_timeout" if until == total_deadline else "next_timeout" if seen else "first_timeout"
                raise ProviderFailure(code) from error
            if item.get("type") == "delta" and item.get("text"):
                seen = True
                text_deadline = time.monotonic() + budget.next
            yield item
