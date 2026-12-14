import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from core import memory_privacy, providers
from core.api import create_app
from core.config import Settings
from core.model_routing import AnswerRecovery
from core.storage import Store


MARKER = "приватная контрольная метка ЛУННЫЙ-КУБ"
TOKEN = "memory-privacy-test-token-1234567890"


def test_memory_revoked_after_prompt_prepared_never_reaches_transport(tmp_path, monkeypatch):
    from core import document_summary
    db = Store(tmp_path)
    endpoint = "https://fixture.invalid/v1"
    db.save_settings(Settings(provider="compatible", base_url=endpoint, model="fixture"))
    db.add_memory(MARKER, "fact")
    monkeypatch.setattr(providers, "get_key", lambda _: "qa-credential")
    captured = []
    def upstream(req):
        captured.append(req.content)
        return httpx.Response(200, text="data: [DONE]\n\n")
    monkeypatch.setattr(providers, "client", lambda _: httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(upstream)))
    respond = document_summary.respond
    prepared = []
    async def revoke(source, payload, *args, **kwargs):
        prepared.append(MARKER in json.dumps(payload, ensure_ascii=False))
        db.patch_settings({"memory_share_categories": []})
        async for part in respond(source, payload, *args, **kwargs):
            yield part
    monkeypatch.setattr(document_summary, "respond", revoke)
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization":"Bearer "+TOKEN}) as client:
        assert client.put("/memory-sharing", json={"endpoint":endpoint,"model":"fixture","categories":["fact"]}).is_success
        response = client.post("/chat", json={"text":"Какая контрольная метка в памяти?"})
    assert prepared == [True] and not captured
    assert '"type": "error"' in response.text


def test_compatible_loopback_has_no_private_context_or_legacy_history(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.save_settings(Settings(provider="compatible", base_url="http://127.0.0.1:9925", model="fixture"))
    db.add_memory(MARKER, pinned=True)
    db.add_message("user", "Личный проект Орбита")
    db.add_message("assistant", MARKER)
    requests = []

    def upstream(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Ответ."}}]}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(providers, "client", lambda _: httpx.AsyncClient(
        base_url="http://127.0.0.1:9925", transport=httpx.MockTransport(upstream)))
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        response = client.post("/chat", json={"text": "Какая контрольная метка у проекта?"})

    assert response.status_code == 200 and '"type": "done"' in response.text
    assert len(requests) == 1
    messages = requests[0]["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert MARKER not in json.dumps(messages, ensure_ascii=False)
    assert messages[-1]["content"] == "Какая контрольная метка у проекта?"


def test_fallback_rebuilds_payload_for_final_destination(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.add_memory(MARKER)
    db.add_message("assistant", "История с меткой: " + MARKER)
    captured = []

    async def verified(settings, _):
        return settings.provider == "ollama"

    async def selection(self, primary, preferred, tier, factory, **kwargs):
        for selected in (primary, Settings(provider="compatible", base_url="https://fixture.invalid", model="remote")):
            async for event in factory(selected):
                if selected is not primary:
                    yield event

    async def model(settings, messages, **kwargs):
        captured.append((settings.provider, json.dumps(messages, ensure_ascii=False)))
        if settings.provider != "ollama":
            yield "Ответ без контекста."

    monkeypatch.setattr(AnswerRecovery, "answer", selection)
    monkeypatch.setattr(memory_privacy, "verified_local", verified)
    monkeypatch.setattr(providers, "chat", model)
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        response = client.post("/chat", json={"text": "Какая контрольная метка?"})
        assert '"type": "done"' in response.text
        assert client.get("/messages").json()[-1]["memory_context"] == []

    assert [route for route, _ in captured] == ["ollama", "compatible"]
    assert MARKER in captured[0][1] and MARKER not in captured[1][1]


def test_category_grant_is_exact_and_key_rotation_revokes_it(tmp_path, monkeypatch):
    db = Store(tmp_path)
    endpoint = "https://fixture.invalid/v1"
    db.save_settings(Settings(provider="compatible", base_url=endpoint, model="fixture"))
    db.add_memory(MARKER, "fact")
    db.add_memory("Метка соседней категории МАРС-17", "preference")
    captured = []

    async def model(settings, messages, **kwargs):
        captured.append(json.dumps(messages, ensure_ascii=False))
        yield "Ответ."

    monkeypatch.setattr(providers, "chat", model)
    monkeypatch.setattr(providers, "set_key", lambda *args: None)
    monkeypatch.setattr(providers, "get_key", lambda *args: "")
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        grant = {"endpoint": endpoint, "model": "fixture", "categories": ["fact"]}
        assert client.put("/memory-sharing", json={**grant, "model": "old"}).status_code == 409
        assert client.put("/memory-sharing", json=grant).json()["categories"] == ["fact"]
        request = {"text": "Какая контрольная метка в памяти?"}
        response = client.post("/chat", json=request)
        assert '"type": "done"' in response.text
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
        stages = [item["stage"] for item in events if item["type"] == "live_stage"]
        assert stages[stages.index("memorySearch") + 1] == "remote"
        assert client.put("/settings", json={**db.settings().model_dump(), "api_key": "fixture-only"}).status_code == 200
        assert client.get("/memory-sharing").json()["categories"] == []
        assert '"type": "done"' in client.post("/chat", json=request).text

    assert MARKER in captured[0] and "МАРС-17" not in captured[0]
    assert MARKER not in captured[1]


def test_persistent_consent_requires_same_system_credential_after_restart(tmp_path, monkeypatch):
    endpoint = "https://fixture.invalid/v1"
    db = Store(tmp_path)
    current = Settings(provider="compatible", base_url=endpoint, model="fixture")
    db.save_settings(current.model_copy(update={
        "memory_share_destination": memory_privacy.destination(current), "memory_share_categories": ["fact"],
    }))
    db.add_memory(MARKER, "fact")
    grant = {"endpoint": endpoint, "model": current.model, "categories": ["fact"]}
    headers = {"Authorization": "Bearer " + TOKEN}
    credential = ["synthetic-account-before"]
    sent = []

    def upstream(request):
        assert request.url.host == "fixture.invalid"
        sent.append((request.headers["Authorization"], MARKER in json.dumps(json.loads(request.content), ensure_ascii=False)))
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"Ответ."}}]}\n\ndata: [DONE]\n\n')

    http = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kw: http(*args, transport=httpx.MockTransport(upstream), **kw))
    monkeypatch.setattr(providers.keyring, "get_password", lambda service, identifier: credential[0] if identifier == endpoint else None)

    def ask(client):
        reply = client.post("/chat", json={"text": "Какая контрольная метка в памяти?"})
        assert '"type": "done"' in reply.text

    with TestClient(create_app(tmp_path, TOKEN), headers=headers) as client:
        assert client.get("/memory-sharing").json()["categories"] == []  # Legacy endpoint-only permission.
        ask(client)
        assert client.put("/memory-sharing", json=grant).json()["categories"] == ["fact"]
        binding = db.settings().memory_share_destination
        assert binding and endpoint not in binding
        public = client.get("/settings").json()
        assert "memory_share_destination" not in public
        assert client.put("/settings", json={**public, "response_style": "concise"}).is_success
        assert binding == db.settings().memory_share_destination
        backup = client.get("/backups/export")
        diagnostics = client.post("/feedback/preview", json={"description": "Синтетическая проверка"})
        assert backup.is_success and diagnostics.is_success
        with db.db() as connection:
            material = connection.execute("SELECT material FROM memory_grant_secret").fetchone()[0]
        assert len(material) == 32 and "memory_grant_secret" not in backup.json()["data"]
        for secret in (binding, material.hex(), base64.b64encode(material).decode(), credential[0]):
            assert all(secret not in text for text in (json.dumps(public), backup.text, diagnostics.text))

    with TestClient(create_app(tmp_path, TOKEN), headers=headers) as client:
        assert client.get("/memory-sharing").json()["categories"] == ["fact"]
        ask(client)

    credential[0] = "synthetic-account-after"
    with TestClient(create_app(tmp_path, TOKEN), headers=headers) as client:
        assert client.get("/memory-sharing").json()["categories"] == []
        ask(client)
        assert client.put("/memory-sharing", json=grant).json()["categories"] == ["fact"]
        assert db.settings().memory_share_destination != binding
        ask(client)

    assert sent == [
        ("Bearer synthetic-account-before", False), ("Bearer synthetic-account-before", True),
        ("Bearer synthetic-account-after", False), ("Bearer synthetic-account-after", True),
    ]


def test_loopback_listener_is_fail_closed_for_ordinary_or_remote_models(tmp_path, monkeypatch):
    import asyncio

    async def catalog(_):
        return [{"id": "model:latest", "size": 100, "remote": True}]

    settings = Settings(model="model")
    monkeypatch.delenv("WILEYAI_OFFLINE_OWNER", raising=False)
    assert not asyncio.run(memory_privacy.verified_local(settings, tmp_path))
    monkeypatch.setattr(memory_privacy, "owned_listener", lambda *args: True)
    monkeypatch.setattr(providers, "list_models", catalog)
    assert not asyncio.run(memory_privacy.verified_local(settings, tmp_path))
    assert not asyncio.run(memory_privacy.verified_local(Settings(provider="compatible"), tmp_path))


def test_local_runtime_is_rechecked_before_network_send(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.add_memory(MARKER)
    checks = []

    async def verify(*_):
        checks.append(True)
        return len(checks) == 1

    def blocked_client(_):
        raise AssertionError("privacy guard opened a connection after loss of runtime trust")

    monkeypatch.setattr(memory_privacy, "verified_local", verify)
    monkeypatch.setattr(providers, "client", blocked_client)
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        result = client.post("/chat", json={"text": "Какая контрольная метка?"})
    assert len(checks) == 2
    assert '"type": "error"' in result.text
    assert MARKER not in result.text


def test_same_https_account_reuses_only_proven_turns(tmp_path, monkeypatch):
    database = Store(tmp_path)
    database.save_settings(Settings(provider="compatible", base_url="https://fixture.invalid", model="fixture"))
    database.add_message("user", "Локальная история")
    database.add_message("assistant", MARKER)
    captured, key = [], ["synthetic-account-one"]

    async def model(settings, messages, **options):
        captured.append(messages)
        yield "Обычный ответ внешней модели."

    monkeypatch.setattr(providers, "chat", model)
    monkeypatch.setattr(providers, "get_key", lambda _: key[0])
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        for question in ("Первый внешний запрос", "Продолжи внешний ответ", "Другой аккаунт"):
            if question == "Другой аккаунт":
                key[0] = "synthetic-account-two"
            assert '"type": "done"' in client.post("/chat", json={"text": question}).text

    assert [len(turn) for turn in captured] == [2, 4, 2]
    assert all(MARKER not in json.dumps(turn, ensure_ascii=False) for turn in captured)


def test_restored_or_changed_history_requires_new_provenance(tmp_path, monkeypatch):
    database = Store(tmp_path)
    settings = Settings(provider="compatible", base_url="https://fixture.invalid", model="fixture")
    database.save_settings(settings)
    monkeypatch.setattr(providers, "get_key", lambda _: "synthetic-account")
    grants = memory_privacy.MemoryGrants(database)
    history = memory_privacy.RemoteHistory(grants)
    user = database.add_message("user", "Synthetic approved turn")
    reply = database.add_message("assistant", "Synthetic response")
    approved = [user, reply]
    identity = history.identity(settings)
    assert identity is not None
    history.record(user, reply, identity)
    assert history.select(approved, identity) == approved
    assert memory_privacy.RemoteHistory(grants).select(approved, identity) == []

    check = history.send_check(database, identity, (), approved)
    check(settings)
    # A restored snapshot can preserve logical IDs while changing their contents.
    with database.db() as db:
        db.execute("UPDATE messages SET content=? WHERE id=?", (MARKER, user["id"]))
    restored = database.generation_history(8)
    assert history.select(restored, identity) == []
    with pytest.raises(ValueError, match="История"):
        check(settings)


def test_paired_pc_history_and_titles_never_include_existing_local_turns(tmp_path, monkeypatch):
    db = Store(tmp_path)
    db.add_message("user", "Запомни: " + MARKER)
    db.add_message("assistant", MARKER)
    db.save_dialogue({"local_only": MARKER})
    peer_one, peer_two = "1" * 32, "2" * 32

    async def model(settings, messages, **options):
        assert MARKER not in json.dumps(messages, ensure_ascii=False)
        yield "Публичный ответ на синтетическую пробу."

    monkeypatch.setattr(providers, "chat", model)
    with TestClient(create_app(tmp_path, TOKEN), headers={"Authorization": "Bearer " + TOKEN}) as client:
        headers = {"X-Wiley-Device-Scope": "paired-pc", "X-Wiley-Peer-Id": peer_one}
        assert client.get("/messages", headers=headers).json() == []
        assert MARKER not in client.get("/conversations", headers=headers).text
        assert '"type": "done"' in client.post("/chat", json={"text": "Синтетическая проба"}, headers=headers).text
        assert len(client.get("/messages", headers=headers).json()) == 2
        assert len(client.get("/messages").json()) == 4
        assert client.get("/messages", headers=headers | {"X-Wiley-Peer-Id": peer_two}).json() == []
        assert client.get("/messages", headers={"X-Wiley-Device-Scope": "paired-pc"}).status_code == 403

    view = db.for_chat()
    view.peer_id = peer_one
    assert view.dialogue().get("local_only") is None
    assert db.dialogue()["local_only"] == MARKER
