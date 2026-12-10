import asyncio
from contextlib import aclosing
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from core import providers
from core.api import create_app


def account(name, host="alpha.invalid", key="synthetic-test-key", model="test-model"):
    return {"id": str(uuid4()), "name": name, "base_url": f"https://{host}/custom/v1beta/openai", "model": model, "key": key}


def group(name, *accounts):
    return {"id": str(uuid4()), "name": name, "accounts": accounts}


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    keys, requests, outcomes = {}, [], {}

    def remove(service, identifier):
        keys.pop((service, identifier), None)

    monkeypatch.setattr(providers.keyring, "get_password", lambda service, identifier: keys.get((service, identifier)))
    monkeypatch.setattr(providers.keyring, "set_password", lambda service, identifier, value: keys.__setitem__((service, identifier), value))
    monkeypatch.setattr(providers.keyring, "delete_password", remove)

    def dispatch(request):
        if request.url.host not in {"alpha.invalid", "beta.invalid", "gamma.invalid", "manual.invalid", "127.0.0.1"}:
            raise AssertionError("Unexpected outbound provider route")
        body = json.loads(request.content) if request.method == "POST" else None
        authorization = request.headers.get("Authorization", "")
        requests.append((request.method, request.url.host, request.url.path, authorization, body))
        if request.url.host == "127.0.0.1":
            assert request.url.path == "/api/chat"
            return httpx.Response(200, text='{"message":{"content":"Локальный проверочный ответ."},"done":true}\n')
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "test-model"}]})
        outcome = outcomes.get(authorization.removeprefix("Bearer "), 200)
        if isinstance(outcome, tuple):
            code, retry_after = outcome
            return httpx.Response(code, headers={"Retry-After": str(retry_after)}, json={"error": "synthetic remote detail"})
        if outcome != 200 and outcome != "partial":
            return httpx.Response(outcome, json={"error": "synthetic remote detail"})
        payload = 'data: {"choices":[{"delta":{"content":"Контрольный ответ получен."}}]}\n\n'
        if outcome != "partial":
            payload += 'data: [DONE]\n\n'
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=payload)

    with monkeypatch.context() as patch:
        original_client = httpx.AsyncClient
        patch.setattr(providers.httpx, "AsyncClient", lambda *args, **kwargs: original_client(*args, transport=httpx.MockTransport(dispatch), **kwargs))
        app = create_app(tmp_path, "provider-groups-test-auth")
        with TestClient(app, headers={"Authorization": "Bearer provider-groups-test-auth"}) as client:
            current = app.state.store.settings()
            app.state.store.save_settings(current.model_copy(update={
                "provider": "compatible", "base_url": "https://manual.invalid/v1", "model": "test-model",
                "avatar_expressions": False, "memory_suggestions": False,
            }))
            yield client, app.state.store, keys, requests, outcomes


def settings(client, primary, *fallback, switch_accounts=False, switch_groups=False, local_model=""):
    response = client.put("/provider-groups", json={
        "revision": client.get("/provider-groups").json()["revision"],
        "active_group": primary["id"], "switch_accounts": switch_accounts,
        "fallback_groups": [candidate["id"] for candidate in fallback] if switch_groups else [],
        "local_fallback_model": local_model,
        "groups": [primary, *fallback],
    })
    assert response.status_code == 200, response.text
    return response.json()


def chat(client, text="Приведи пример инерции для учащегося"):
    response = client.post("/chat", json={"text": text, "request_id": str(uuid4())})
    assert response.status_code == 200
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_in_group_priority_cross_group_cap_and_private_context(fixture):
    client, store, keys, requests, outcomes = fixture
    first = account("Первый", key="test-alpha-key")
    second = account("Второй", key="test-alpha-reserve")
    other = account("Другой", host="beta.invalid", key="test-beta-key")
    beyond_cap = account("Лишний", host="gamma.invalid", key="test-gamma-key")
    # A local fact normally has a memory consent matching the first endpoint/model.
    value = store.settings().model_copy(update={"base_url": first["base_url"]})
    store.save_settings(value)
    grant = client.put("/memory-sharing", json={"endpoint": value.base_url, "model": value.model, "categories": ["fact"]})
    assert grant.json()["categories"] == ["fact"]
    client.post("/memories", json={"text": "Инерция: маркер только в локальном факте", "category": "fact"})
    outcome = settings(client, group("Альфа", first, second), group("Бета", other), group("Гамма", beyond_cap),
                       switch_accounts=True, switch_groups=True)
    assert outcome["groups"][0]["accounts"][0]["has_key"] is True
    assert "test-alpha-key" not in json.dumps(outcome)
    assert set(keys.values()) == {"test-alpha-key", "test-alpha-reserve", "test-beta-key", "test-gamma-key"}
    with store.db() as db:
        assert "test-alpha-key" not in str([dict(row) for row in db.execute("SELECT * FROM config")])
    outcomes.update({"test-alpha-key": (429, 60), "test-alpha-reserve": 503, "test-beta-key": 401})
    events = chat(client)
    assert [row[3] for row in requests] == ["Bearer test-alpha-key", "Bearer test-alpha-reserve", "Bearer test-beta-key"]
    assert {row[2] for row in requests} == {"/custom/v1beta/openai/chat/completions"}
    assert all(len(row[4]["messages"]) == 2 for row in requests)
    assert all("маркер только в локальном факте" not in json.dumps(row[4], ensure_ascii=False) for row in requests)
    assert "synthetic remote detail" not in json.dumps(events)
    statuses = client.get("/provider-groups").json()["groups"]
    assert statuses[0]["accounts"][0]["code"] == "rate_limit"
    assert statuses[0]["accounts"][0]["retry_after"] > 0
    assert statuses[1]["accounts"][0]["code"] == "authorization"
    assert client.post("/provider-groups/" + first["id"] + "/check").json()["code"] == "rate_limit"
    assert len(requests) == 3


def test_switches_are_independent_partial_answer_stops_fallback(fixture):
    client, _, _, requests, outcomes = fixture
    first = account("Первый", key="test-primary")
    second = account("Второй", key="test-ignored")
    other = account("Резерв", host="beta.invalid", key="test-allowed")
    aa, bb = group("Альфа", first, second), group("Бета", other)
    settings(client, aa, bb, switch_accounts=False, switch_groups=True)
    outcomes.update({"test-primary": 401, "test-allowed": 200})
    assert any(event["type"] == "done" for event in chat(client))
    assert [row[3] for row in requests] == ["Bearer test-primary", "Bearer test-allowed"]
    requests.clear()
    fixed = {**first, "key": "test-changed"}
    settings(client, {**aa, "accounts": [fixed, second]}, bb, switch_accounts=True, switch_groups=True)
    outcomes.update({"test-changed": "partial"})
    events = chat(client, "Объясни инерцию на другом примере")
    errors = [event for event in events if event["type"] == "error"]
    assert len(errors) == 1 and errors[0]["partial_saved"]
    assert [row[3] for row in requests] == ["Bearer test-changed"]


def test_address_change_revokes_inherited_key_and_invalid_body_redacts_secret(fixture):
    client, _, keys, requests, _ = fixture
    primary = account("Первый", key="test-retired-key")
    aa = group("Альфа", primary)
    settings(client, aa)
    updated = {**primary, "base_url": "https://beta.invalid/v1"}
    del updated["key"]
    after = settings(client, {**aa, "accounts": [updated]})
    assert after["groups"][0]["accounts"][0]["has_key"] is False
    assert "test-retired-key" not in keys.values()
    chat(client)
    assert requests[0][1:4] == ("beta.invalid", "/v1/chat/completions", "")
    error = client.put("/provider-groups", json={"groups": [{"accounts": [{"key": ["must-not-leak"]}]}]})
    assert error.status_code == 422 and "must-not-leak" not in error.text
    error = client.post("/memory-transfer/export", json={"password": ["bundle-must-not-leak"]})
    assert error.status_code == 422 and "bundle-must-not-leak" not in error.text


def test_local_group_reserve_spends_one_slot_and_requires_attestation(fixture, monkeypatch):
    from core import memory_privacy

    client, _, _, requests, outcomes = fixture
    primary = account("Первый", key="test-disabled-primary")
    secondary = account("Второй", key="test-disabled-secondary")
    other = account("Третий", host="gamma.invalid", key="must-not-be-picked")
    aa, bb = group("Облако", primary, secondary), group("Другой источник", other)
    settings(client, aa, bb, switch_accounts=True, switch_groups=True, local_model="test-local")
    outcomes.update({"test-disabled-primary": 401, "test-disabled-secondary": 401})
    async def verify(selected, _root):
        return False

    monkeypatch.setattr(memory_privacy, "verified_local", verify)
    events = chat(client)
    assert any(event.get("code") == "connection" for event in events)
    assert [row[1] for row in requests] == ["alpha.invalid", "alpha.invalid"]
    requests.clear()
    # Rotate keys to simulate new authorized cloud attempts, with the local slot
    # freshly attested by the fixture. The third cloud account stays outside the cap.
    outcomes.update({"test-rotated-primary": 429, "test-rotated-secondary": 503})
    primary["key"], secondary["key"] = "test-rotated-primary", "test-rotated-secondary"
    settings(client, aa, bb, switch_accounts=True, switch_groups=True, local_model="test-local:latest")

    async def verify_latest(selected, _root):
        return selected.provider == "ollama" and selected.model == "test-local:latest"

    monkeypatch.setattr(memory_privacy, "verified_local", verify_latest)
    requests.clear()
    events = chat(client, "Как работает инерция в вакууме?")
    assert any("Локальный проверочный ответ" in event.get("text", "") for event in events)
    assert [row[1] for row in requests] == ["alpha.invalid", "alpha.invalid", "127.0.0.1"]
    assert requests[-1][3] == ""
    assert len(requests[-1][4]["messages"]) == 2


def test_model_catalog_probe_is_explicit_and_never_uses_manual_key(fixture):
    client, store, _, requests, _ = fixture
    providers.set_key(store.settings(), "synthetic-manual-only-key")
    primary = account("Проверка", key="synthetic-account-probe-key")
    settings(client, group("Группа для проверки", primary))
    assert client.get("/models").json()["group_model"] == "test-model"
    assert requests == []
    status = client.post("/provider-groups/" + primary["id"] + "/check").json()
    assert status == {"code": "ready", "retry_after": None}
    assert requests == [("GET", "alpha.invalid", "/custom/v1beta/openai/models", "Bearer synthetic-account-probe-key", None)]

    result = client.get("/provider-groups").json()
    assert result["groups"][0]["accounts"][0]["code"] == "ready"
    assert "synthetic-account-probe-key" not in json.dumps(result)


def test_group_cancellation_does_not_dispatch_reserve(fixture):
    from core.model_routing import AnswerRecovery
    from core.provider_groups import ProviderGroups

    client, store, _, _, _ = fixture
    settings(client, group("Отмена", account("Основной"), account("Запасной")), switch_accounts=True)
    current = store.settings()
    routes = ProviderGroups(store).routes(current)

    async def run():
        started = asyncio.Event()
        closed = asyncio.Event()
        calls = []

        async def output(source):
            calls.append(source.route_id)
            started.set()
            try:
                await asyncio.Event().wait()
                yield {"type": "delta", "text": "Не должен появиться"}
            finally:
                closed.set()

        recovery = AnswerRecovery()
        async with aclosing(recovery.answer(current, current, "manual", output, group_routes=routes,
                                             timing={}, elapsed=lambda: 0)) as events:
            assert (await anext(events))["stage"] == "remote"
            blocked = asyncio.create_task(anext(events))
            await started.wait()
            blocked.cancel()
            with pytest.raises(asyncio.CancelledError):
                await blocked
        assert closed.is_set() and calls == [routes[0].route_id]

    asyncio.run(run())


def test_terminal_group_error_remains_terminal_during_cooldown(fixture):
    client, _, _, requests, outcomes = fixture
    primary = account("Основной", key="test-configuration")
    reserve = account("Резерв", host="beta.invalid", key="test-reserve")
    settings(client, group("Первая", primary), group("Вторая", reserve), switch_groups=True)
    outcomes["test-configuration"] = 400
    for _ in range(2):
        events = chat(client)
        assert [event["code"] for event in events if event["type"] == "error"] == ["configuration"]
        assert not any(event.get("stage") == "fallback" for event in events)
    assert [row[3] for row in requests] == ["Bearer test-configuration"]


def test_retry_after_uses_authorized_account_and_preserves_manual_selection(fixture):
    client, store, _, requests, outcomes = fixture
    manual = store.settings()
    providers.set_key(manual, "synthetic-manual-only")
    primary = account("Основной", key="synthetic-first")
    reserve = account("Запасной", key="synthetic-second")
    aa = group("Облако", primary, reserve)
    saved = settings(client, aa, switch_accounts=True)
    retry_after = 10 * 86400
    outcomes["synthetic-first"] = (429, retry_after)
    assert any(event["type"] == "done" for event in chat(client, "Объясни явление дифракции"))
    requests.clear()
    events = chat(client, "Приведи пример из оптики")
    assert any(event.get("stage") == "fallback" for event in events)
    assert [row[3] for row in requests] == ["Bearer synthetic-second"]
    assert len(requests[0][4]["messages"]) == 2  # Group routes never inherit another turn.
    remaining = client.get("/provider-groups").json()["groups"][0]["accounts"][0]["retry_after"]
    assert 9 * 86400 < remaining <= retry_after

    for item in (primary, reserve):
        del item["key"]
    assert client.put("/provider-groups", json={
        "revision": saved["revision"], "active_group": None, "groups": [aa]
    }).status_code == 200
    requests.clear()
    assert any(event["type"] == "done" for event in chat(client))
    assert [row[1:4] for row in requests] == [("manual.invalid", "/v1/chat/completions", "Bearer synthetic-manual-only")]
    assert store.settings() == manual


def test_offline_local_reserve_leaves_last_attempt_for_available_cloud_account(fixture):
    from core.model_routing import AnswerRecovery
    from core.provider_groups import ProviderGroups
    from core.provider_health import ProviderFailure

    client, store, _, _, _ = fixture
    primary = group("Облако", account("Один"), account("Два"), account("Три"), account("Четыре"))
    settings(client, primary, switch_accounts=True, local_model="local-test")
    current = store.settings()
    routes = ProviderGroups(store).routes(current)
    recovery = AnswerRecovery()
    recovery.record_account(routes[-1], ProviderFailure("connection", retry_after=60))
    calls = []

    async def output(source):
        calls.append(source.route_id)
        if source.route_id != routes[2].route_id:
            raise ProviderFailure("server")
        yield {"type": "delta", "text": "Ответ третьего аккаунта"}

    async def run():
        return [event async for event in recovery.answer(current, current, "manual", output,
                group_routes=routes, timing={}, elapsed=lambda: 0)]

    assert asyncio.run(run())[-1]["text"] == "Ответ третьего аккаунта"
    assert calls == [route.route_id for route in routes[:3]]


def test_missing_group_credential_at_manual_endpoint_recovers_after_explicit_check(fixture):
    from core.provider_groups import KEY_SERVICE

    client, store, keys, requests, _ = fixture
    primary = account("Основной", key="synthetic-group-secret")
    reserve = account("Резерв", host="beta.invalid", key="synthetic-reserve-secret")
    current = store.settings().model_copy(update={"base_url": primary["base_url"]})
    store.save_settings(current)
    providers.set_key(current, "synthetic-manual-secret")
    settings(client, group("Первая", primary), group("Вторая", reserve), switch_groups=True)
    slot = next(slot for slot, value in keys.items() if slot[0] == KEY_SERVICE and value == primary["key"])
    del keys[slot]

    assert any(event["type"] == "done" for event in chat(client))
    assert [row[3] for row in requests] == ["Bearer synthetic-reserve-secret"]
    assert client.get("/provider-groups").json()["groups"][0]["accounts"][0]["code"] == "authorization"

    keys[slot] = primary["key"]
    requests.clear()
    assert client.post("/provider-groups/" + primary["id"] + "/check").json()["code"] == "ready"
    assert any(event["type"] == "done" for event in chat(client))
    assert [(row[0], row[3]) for row in requests] == [
        ("GET", "Bearer synthetic-group-secret"), ("POST", "Bearer synthetic-group-secret"),
    ]


def test_large_configuration_keeps_all_cooldowns_and_three_attempt_limit(fixture):
    from core.model_routing import AnswerRecovery
    from core.provider_groups import ProviderGroups
    from core.provider_health import ProviderFailure

    client, store, _, _, _ = fixture
    accounts = [account(f"Модель {i}", key=None) for i in range(72)]
    primary = group("Основная", *accounts)
    reserves = [group(f"Резерв {i}", account("Резерв", key=None)) for i in range(10)]
    settings(client, primary, *reserves, switch_groups=True, switch_accounts=True)
    config = ProviderGroups(store)
    routes = config.routes(store.settings())
    recovery = AnswerRecovery()
    for saved in config.get().groups[0].accounts[:67]:
        recovery.record_account(saved, ProviderFailure("rate_limit", retry_after=600))
    calls = []

    async def output(source):
        calls.append(source.route_id)
        if source.route_id != routes[69].route_id:
            raise ProviderFailure("authorization")
        yield {"type": "delta", "text": "Резерв после 67 ограничений"}

    async def run():
        return [event async for event in recovery.grouped_answer(routes, output, {}, lambda: 0)]

    assert asyncio.run(run())[-1]["text"] == "Резерв после 67 ограничений"
    assert calls == [route.route_id for route in routes[67:70]]
    settings(client, {**primary, "accounts": accounts[65:69]})
    recovery.retain_accounts(config.get())
    assert set(recovery.group_state) == {route.route_id for route in routes[65:69]}


def test_group_config_size_limit_rejects_chunked_input_before_validation(fixture):
    from core.provider_groups import MAX_CONFIG_BYTES

    client, _, keys, requests, _ = fixture
    response = client.put("/provider-groups", headers={"Content-Type": "application/json"},
                          content=iter((b" " * MAX_CONFIG_BYTES, b"x")))
    assert response.status_code == 413
    assert client.get("/provider-groups").json()["revision"] == 0
    assert keys == {} and requests == []
