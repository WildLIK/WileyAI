"""Optional answer-model selection after the existing command handlers decline."""
import asyncio
from collections import OrderedDict
from contextlib import aclosing
import math
import re
import time
from urllib.parse import urlsplit

import httpx

from . import providers
from .config import Settings
from .provider_groups import MAX_GROUP_ATTEMPTS
from .provider_health import LOCAL, REMOTE, ProviderFailure, bounded_output, classify

_ARITHMETIC = r"(?:[\d +*/×÷−-]|ноль|один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|плюс|минус|умножить|делить|на)+"
_SIMPLE = re.compile(
    rf"(?:что такое [\w -]+|переведи на (?:английский|русский) [\w -]+|"
    rf"сколько будет {_ARITHMETIC})[?.!]?"
)
_COMPLEX = re.compile(r"\b(?:и|или|затем|сравни|объясни|почему|как|докажи|подробно|распиши|план|который|которого)\b")
_GROUP_FALLBACK_ERRORS = {
    "authorization", "quota", "rate_limit", "server", "connection", "connect_timeout",
    "model_missing", "resources", "first_timeout", "interrupted", "offline",
}


def local_ollama(settings):
    return settings.provider == "ollama" and urlsplit(settings.base_url).hostname in {"localhost", "127.0.0.1", "::1"}


def source_label(settings):
    return getattr(settings, "route_label", "") or {"ollama": "Ollama", "compatible": "Совместимый API", "chatgpt": "ChatGPT"}[settings.provider] + " · " + settings.model


def installed_local(catalog, model):
    return isinstance(catalog, list) and any(
        isinstance(item, dict) and item.get("id") == model and type(item.get("size")) is int
        and item["size"] > 0 and not item.get("remote") for item in catalog
    )


class AnswerRecovery:
    """Limits attempts of the existing answer stage, below all tool dispatch."""

    def __init__(self):
        self.cooldown = OrderedDict()
        self.group_state = {}

    @staticmethod
    def key(settings):
        return settings.provider, settings.base_url, settings.model

    def remember(self, settings, failure):
        if failure.code not in {"connection", "connect_timeout", "server", "rate_limit"}:
            return
        key = self.key(settings)
        self.cooldown[key] = (time.monotonic() + max(2, failure.retry_after or 8),
                              failure.code, failure.retry_after)
        self.cooldown.move_to_end(key)
        if len(self.cooldown) > 32:
            self.cooldown.popitem(last=False)

    def account_status(self, selected):
        health = self.group_state.get(selected.route_id)
        if health is None:
            return {"code": "unchecked", "retry_after": None}
        until, code = health
        retry = max(0, math.ceil(until - time.monotonic())) if math.isfinite(until) else None
        return {"code": code, "retry_after": retry or None}

    def record_account(self, selected, failure=None):
        code = failure.code if failure else "ready"
        until = 0
        if code in {"authorization", "configuration", "model_missing"}:
            until = math.inf
        elif failure:
            pause = failure.retry_after if failure.retry_after is not None else (300 if code == "quota" else 8)
            until = time.monotonic() + max(2, pause)
        self.group_state[selected.route_id] = until, code

    def retain_accounts(self, config):
        keep = {account.route_id for group in config.groups for account in group.accounts}
        if config.local_fallback_model:
            keep.add(("local-group-fallback", config.local_fallback_model))
        self.group_state = {key: value for key, value in self.group_state.items() if key in keep}

    async def grouped_answer(self, routes, factory, timing, elapsed):
        deadline = time.monotonic() + REMOTE.total
        has_local = local_ollama(routes[-1])
        attempts = 0
        last_error = None
        for position, selected in enumerate(routes):
            if attempts >= MAX_GROUP_ATTEMPTS or time.monotonic() >= deadline:
                break
            local = local_ollama(selected)
            if has_local and not local and attempts >= MAX_GROUP_ATTEMPTS - 1:
                reserve_health = self.group_state.get(routes[-1].route_id)
                if reserve_health is None or reserve_health[0] <= time.monotonic():
                    continue
            health = self.group_state.get(selected.route_id)
            if health and health[0] > time.monotonic():
                failure = ProviderFailure(health[1], retry_after=self.account_status(selected)["retry_after"])
                if failure.code not in _GROUP_FALLBACK_ERRORS:
                    raise failure
                last_error = last_error or failure
                continue
            source = source_label(selected)
            if position:
                yield {"type": "live_stage", "stage": "fallback", "source": source}
            yield {"type": "live_stage", "stage": "model" if local else "remote", "source": source}
            attempts += 1
            timing["provider_attempts"] = attempts
            timing["model_begin_ms"] = elapsed()
            transport = {}
            timing["provider_transport"] = transport
            seen = False
            try:
                async with aclosing(bounded_output(factory(selected), LOCAL if local else REMOTE, deadline=deadline, metrics=transport)) as output:
                    async for update in output:
                        if update["type"] == "delta" and update.get("text") and not seen:
                            seen = True
                            timing["model_first_ms"] = elapsed()
                            yield {"type": "live_stage", "stage": "generating", "source": source}
                        yield update
                if not seen:
                    raise ProviderFailure("format")
                self.record_account(selected)
                return
            except (ProviderFailure, httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                if isinstance(error, providers.IncompleteResponse) and not isinstance(error, providers.RemoteIncomplete):
                    raise
                failure = error.failure if isinstance(error, providers.RemoteIncomplete) else classify(error)
                if failure.code == "unknown":
                    raise ProviderFailure("configuration") from None
                self.record_account(selected, failure)
                if seen or failure.code not in _GROUP_FALLBACK_ERRORS:
                    raise failure from None
                last_error = failure
        raise last_error or ProviderFailure("total_timeout")

    async def answer(self, primary, preferred, tier, factory, *, allow_recovery=False, group_routes=(), timing, elapsed):
        if group_routes:
            async with aclosing(self.grouped_answer(group_routes, factory, timing, elapsed)) as output:
                async for update in output:
                    yield update
            return
        local = local_ollama(primary)
        budget = LOCAL if local else REMOTE
        deadline = time.monotonic() + budget.total
        selected = primary
        limit = 2 if allow_recovery and local and preferred.fast_model else 1
        for attempt in range(limit):
            source = source_label(selected)
            key = self.key(selected)
            seen = False
            try:
                cooling = self.cooldown.get(key) if limit > 1 else None
                if cooling and cooling[0] > time.monotonic():
                    raise ProviderFailure(cooling[1], retry_after=cooling[2])
                if cooling:
                    self.cooldown.pop(key, None)
                    cooling = None
                yield {"type": "live_stage", "stage": "model" if local else "remote", "source": source}
                timing["provider_attempts"] = timing.get("provider_attempts", 0) + 1
                timing["model_begin_ms"] = elapsed()
                transport = {}
                timing["provider_transport"] = transport
                async with aclosing(bounded_output(factory(selected), budget, deadline=deadline, metrics=transport)) as output:
                    async for update in output:
                        if update["type"] == "delta" and update.get("text") and not seen:
                            seen = True
                            timing["model_first_ms"] = elapsed()
                            yield {"type": "live_stage", "stage": "generating", "source": source}
                        yield update
                self.cooldown.pop(key, None)
                if transport.get("eval_duration", 0) > 0 and transport.get("eval_count", 0) > 0:
                    transport["tokens_per_s"] = round(transport["eval_count"] * 1e9 / transport["eval_duration"], 2)
                return
            except (ProviderFailure, httpx.HTTPError, ValueError, KeyError, TypeError) as error:
                # Limit/repetition and application validation errors retain their existing semantics.
                if isinstance(error, providers.IncompleteResponse) and not isinstance(error, providers.RemoteIncomplete):
                    raise
                failure = error.failure if isinstance(error, providers.RemoteIncomplete) else classify(error)
                if cooling is None and limit > 1:
                    self.remember(selected, failure)
                if seen or attempt + 1 == limit:
                    if failure.code == "unknown":
                        raise
                    raise failure from error
                reserve = preferred.model if tier == "fast" else preferred.fast_model.strip()
                retry_window = failure.retry_after if failure.retry_after is not None else .25
                if (failure.code in {"model_missing", "resources", "server"} and retry_window <= 2
                        and (cooling is None or failure.retry_after is None)
                        and reserve and reserve != selected.model):
                    try:
                        catalog = await asyncio.wait_for(providers.list_models(preferred), 1.0)
                    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError):
                        catalog = []
                    if installed_local(catalog, reserve):
                        selected = preferred.model_copy(update={"model": reserve})
                        yield {"type": "live_stage", "stage": "fallback", "source": source_label(selected)}
                        await asyncio.sleep(max(.25, retry_window))
                        continue
                if cooling is None and failure.code in {"connection", "connect_timeout", "rate_limit", "server"}:
                    wait = failure.retry_after if failure.retry_after is not None else .25
                    if wait <= 2 and (failure.code != "rate_limit" or failure.retry_after is not None):
                        self.cooldown.pop(key, None)
                        yield {"type": "live_stage", "stage": "recovering", "source": source}
                        await asyncio.sleep(max(.25, wait))
                        continue
                if failure.code == "unknown":
                    raise
                raise failure from error


async def answer_model(settings: Settings, text: str, *, has_sources: bool) -> tuple[Settings, str]:
    if not settings.fast_model.strip():
        return settings, "manual"
    if not local_ollama(settings):
        return settings, "manual"
    fast = settings.fast_model.strip()
    text = " ".join(text.casefold().split())
    if (has_sources or len(text) > 100 or len(text.split()) > 12 or not _SIMPLE.fullmatch(text)
            or _COMPLEX.search(text) or fast == settings.model or fast.casefold().endswith((":cloud", "-cloud"))):
        return settings, "selected"
    try:
        models = await asyncio.wait_for(providers.list_models(settings), timeout=1.0)
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError):
        return settings, "fast_unavailable"
    if not installed_local(models, fast):
        return settings, "fast_unavailable"
    return settings.model_copy(update={"model": fast}), "fast"
