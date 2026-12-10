import asyncio
from contextlib import aclosing
import json

import httpx
import pytest

from core.provider_health import Budget, failure_for_status, classify, bounded_output


@pytest.mark.parametrize(("status","body","code"), [
    (401, {}, "authorization"),
    (403, {}, "authorization"),
    (404, {"error": {"code": "model_not_found"}}, "model_missing"),
    (429, {"error": {"code": "insufficient_quota"}}, "quota"),
    (429, {}, "rate_limit"),
    (500, {}, "server"),
    (503, {"error": "model requires more system memory"}, "resources"),
    (400, {}, "configuration"),
])
def test_http_failure_classification(status, body, code):
    failure = failure_for_status(status, "2", json.dumps(body))
    assert failure.code == code
    assert failure.retry_after == (2 if code in {"rate_limit", "server"} else None)


def test_deadline_is_for_output_not_keepalives_and_closes_source():
    async def run(has_text):
        closed = asyncio.Event()

        async def provider():
            try:
                if has_text:
                    yield {"type": "delta", "text": "Полезный фрагмент."}
                for _ in range(20):
                    await asyncio.sleep(.04)
                    yield {"type": "stage"}
            finally:
                closed.set()

        found = []
        with pytest.raises(Exception) as error:
            async with aclosing(bounded_output(provider(), Budget(.12, .12, .8))) as output:
                async for event in output:
                    found.append(event["type"])
        assert classify(error.value).code == ("next_timeout" if has_text else "first_timeout")
        assert ("delta" in found) == has_text
        assert closed.is_set()

    asyncio.run(run(False))
    asyncio.run(run(True))


def test_cancellation_closes_source_without_repeating():
    async def run():
        closed = asyncio.Event()

        async def provider():
            try:
                yield {"type": "delta", "text": "Начало"}
                await asyncio.Event().wait()
            finally:
                closed.set()

        async with aclosing(bounded_output(provider(), Budget(1, 1, 3))) as stream:
            assert (await anext(stream))["text"] == "Начало"
            task = asyncio.create_task(anext(stream))
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert closed.is_set()
        assert classify(httpx.ConnectError("sensitive server address")).code == "connection"
    asyncio.run(run())


def test_reserve_is_verified_local_and_never_mixes_answers(monkeypatch):
    from core import providers
    from core.config import Settings
    from core.model_routing import AnswerRecovery
    from core.provider_health import ProviderFailure

    async def run(case):
        calls = []
        preferred = Settings(model="primary", fast_model="reserve")

        async def catalog(settings):
            assert settings.base_url == preferred.base_url
            return [{"id": "reserve", "size": 200, "remote": case == "remote"}]

        async def output(source):
            calls.append(source.model)
            if source.model == "primary":
                if case == "started":
                    yield {"type": "delta", "text": "Начало"}
                raise ProviderFailure("model_missing")
            yield {"type": "delta", "text": "Резерв"}

        monkeypatch.setattr(providers, "list_models", catalog)
        recovery, seen = AnswerRecovery(), []
        try:
            async for event in recovery.answer(preferred, preferred, "selected", output,
                    allow_recovery=case != "manual", timing={}, elapsed=lambda: 0):
                seen.append(event)
        except ProviderFailure as error:
            assert case != "allowed" and error.code == "model_missing"
        assert calls == (["primary", "reserve"] if case == "allowed" else ["primary"])
        assert any(item.get("stage") == "fallback" for item in seen) == (case == "allowed")

    for case in ("allowed", "remote", "started", "manual"):
        asyncio.run(run(case))


def test_partial_survives_failed_stream_once(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from core import providers
    from core.api import create_app
    from core.provider_health import ProviderFailure

    async def provider(*args, **kwargs):
        yield "Проверочный фрагмент сохранился."
        raise ProviderFailure("interrupted")

    monkeypatch.setattr(providers, "chat", provider)
    token = "partial-test-token-0123456789"
    with TestClient(create_app(tmp_path, token), headers={"Authorization": "Bearer " + token}) as client:
        result = client.post("/chat", json={"text": "Что такое инерция?", "request_id": "partial-test"})
        events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
        error = next(x for x in events if x["type"] == "error")
        assert error["code"] == "interrupted" and error["partial_saved"]
        messages = client.get("/messages").json()
        assert len(messages) == 2 and messages[1]["role"] == "assistant"
        assert messages[1]["content"].startswith("Проверочный фрагмент сохранился.")
        assert "Частичный ответ" in messages[1]["content"]
        assert client.post("/chat", json={"text": "Что такое инерция?", "request_id": "partial-test"}).status_code == 409


def test_long_retry_after_defers_both_attempts_and_catalog(monkeypatch):
    from core import providers
    from core.config import Settings
    from core.model_routing import AnswerRecovery
    from core.provider_health import ProviderFailure

    async def run():
        calls = []
        settings = Settings(model="primary", fast_model="reserve")
        recovery = AnswerRecovery()

        async def catalog(_):
            pytest.fail("The server asked for a longer pause")

        async def stream(source):
            calls.append(source.model)
            if len(calls) == 1:
                raise ProviderFailure("server", retry_after=120)
            yield {"type": "delta", "text": "Unexpected"}

        monkeypatch.setattr(providers, "list_models", catalog)
        for _ in range(2):
            with pytest.raises(ProviderFailure) as error:
                async for _ in recovery.answer(settings, settings, "selected", stream,
                        allow_recovery=True, timing={}, elapsed=lambda: 0):
                    pass
            assert error.value.retry_after == 120
        assert calls == ["primary"]
    asyncio.run(run())
