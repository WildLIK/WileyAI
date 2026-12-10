import json

import httpx
import pytest
from fastapi.testclient import TestClient

from core import memory_privacy, providers
from core.api import create_app
from core.document_library import Library

TOKEN = "fixture-private-documents-0123456789"


@pytest.fixture
def model_connection(tmp_path, monkeypatch):
    app = create_app(tmp_path, TOKEN)
    store = app.state.store
    store.patch_settings({"provider": "compatible", "base_url": "https://model.example.test/v1", "model": "reader"})
    key = ["test-account-a"]
    monkeypatch.setattr(providers, "get_key", lambda settings: key[0])
    calls = []

    async def transport(self, request):
        calls.append(request)
        return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"OK"},"finish_reason":"stop"}]}\n\n')

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", transport)
    with TestClient(app, headers={"Authorization": "Bearer " + TOKEN}) as client:
        yield client, store, key, calls


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


def test_cloud_turn_requires_exact_selected_snapshot_and_ignores_actions(model_connection, monkeypatch):
    api, store, _, calls = model_connection
    library = Library(store)
    doc = library.add("selected.txt", "Selected document alpha")
    library.add("other.txt", "Other private data")
    store.add_message("assistant", "Private prior answer")
    body = {"text": "открой загрузки", "document_ids": [doc["id"]]}
    assert api.post("/chat", json=body).status_code == 400
    assert api.post("/documents/preflight", json={**body, "web_search": True}).status_code == 400
    assert api.post("/documents/preflight", json=body, headers={"X-Wiley-Device-Scope":"paired-pc","X-Wiley-Peer-Id":"a"*32}).status_code == 403
    preview = api.post("/documents/preflight", json=body).json()
    assert preview["files"] == [{"name": "selected.txt", "characters": len("Selected document alpha")}]
    assert preview["destination"] == "https://model.example.test/v1/chat/completions"
    assert preview["model"] == "reader" and "test-account-a" not in str(preview)
    assert not calls
    assert api.post("/chat",json={**body,"text":"Другая просьба","document_ticket":preview["ticket"]}).status_code == 400
    grant = api.post("/documents/preflight", json=body).json()["ticket"]
    original = library.read(doc["id"])
    library.replace_text(doc["id"], original["digest"], doc["name"], "Selected document beta")
    assert api.post("/chat",json={**body,"document_ticket":grant}).status_code == 400
    grant = api.post("/documents/preflight", json=body).json()["ticket"]

    from core import documents, media_manager
    monkeypatch.setattr(media_manager, "consume", lambda *args: pytest.fail("document turn consumed a pending action"))
    prepare = documents.selected_context
    def edit_after_acceptance(*args):
        library.replace_text(doc["id"], library.read(doc["id"])["digest"], doc["name"], "Edited during turn")
        return prepare(*args)
    monkeypatch.setattr(documents, "selected_context", edit_after_acceptance)
    result = events(api.post("/chat",json={**body,"document_ticket":grant}))
    assert any(event["type"] == "done" for event in result), result
    assert len(calls) == 1
    sent = json.loads(calls[0].content)["messages"]
    assert "Selected document beta" in str(sent)
    assert all(value not in str(sent) for value in ("Other private data", "Private prior answer", "Edited during turn"))
    assert api.post("/chat",json={**body,"document_ticket":grant}).status_code == 400


@pytest.mark.parametrize("change", ["model", "key", "http"])
def test_changed_destination_requires_fresh_approval(model_connection, change):
    api, store, key, calls = model_connection
    body = {"text": "текст", "document_ids": [Library(store).add("f.txt", "Private text")["id"]]}
    ticket = api.post("/documents/preflight", json=body).json()["ticket"]
    if change == "model":
        store.patch_settings({"model": "different"})
    elif change == "key":
        key[0] = "test-account-b"
    else:
        store.patch_settings({"base_url": "http://127.0.0.1:8888"})
        assert api.post("/documents/preflight", json=body).status_code == 400
    assert api.post("/chat", json={**body, "document_ticket": ticket}).status_code == 400
    assert not calls


def test_key_rotation_stops_schema_retry_at_transport(model_connection, monkeypatch):
    api, store, key, calls = model_connection
    async def reject_schema(self, request):
        calls.append(request)
        key[0] = "test-account-b"
        return httpx.Response(400, text="response_format unsupported")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_schema)
    body = {"text": "Перескажи", "full_document": True, "document_ids": [Library(store).add("f.txt", "Фрагмент. " * 120)["id"]]}
    ticket = api.post("/documents/preflight", json=body).json()["ticket"]
    result = events(api.post("/chat", json={**body, "document_ticket": ticket}))
    assert [event for event in result if event["type"] == "error"], result
    assert len(calls) == 1 and calls[0].headers["Authorization"] == "Bearer test-account-a"


@pytest.mark.parametrize("full", [False, True])
def test_unattested_ollama_does_not_receive_a_document(model_connection, monkeypatch, full):
    api, store, _, calls = model_connection
    store.patch_settings({"provider": "ollama", "base_url": "http://127.0.0.1:11434"})
    async def untrusted(*args):
        return False
    monkeypatch.setattr(memory_privacy, "verified_local", untrusted)
    body = {"text": "прочитай", "document_ids":[Library(store).add("f.txt", "Документ")["id"]], "full_document": full}
    assert api.post("/documents/preflight", json=body).status_code == 400
    result = events(api.post("/chat", json=body))
    assert any(event["type"] == "error" for event in result)
    assert not calls


def test_mail_explicit_decision_cannot_move_to_another_draft_or_key(model_connection):
    api, _, key, calls = model_connection
    draft = api.post("/mail/drafts", json={"subject":"Тема","body":"Private draft"}).json()
    path = "/mail/drafts/" + draft["id"] + "/suggest"
    body = {"instructions":"Опиши результат", "expected_updated": draft["updated"]}
    assert api.post(path, json={**body, "allow_cloud":True}).status_code == 400
    preview = api.post(path + "-preview",json=body).json()
    assert not calls and "Private draft" not in str(preview)
    assert api.post(path, json={**body,"allow_cloud":True,"consent_ticket":preview["ticket"],"instructions":"другой запрос"}).status_code == 400
    other = api.post("/mail/drafts", json={"subject":"Тема","body":"Other private draft"}).json()
    ticket = api.post(path + "-preview",json=body).json()["ticket"]
    assert api.post("/mail/drafts/" + other["id"] + "/suggest", json={
        **body, "allow_cloud":True, "consent_ticket":ticket, "expected_updated":other["updated"]
    }).status_code == 400
    ticket = api.post(path + "-preview",json=body).json()["ticket"]
    key[0] = "test-account-b"
    assert api.post(path, json={**body,"allow_cloud":True,"consent_ticket":ticket}).status_code == 400
    assert not calls
    ticket = api.post(path + "-preview",json=body).json()["ticket"]
    reply = api.post(path, json={**body,"allow_cloud":True,"consent_ticket":ticket})
    assert reply.status_code == 200 and reply.json()["text"] == "OK"
    assert len(calls) == 1 and "Private draft" in calls[0].content.decode()


@pytest.mark.parametrize("changed", ["bearer", "subject"])
def test_chatgpt_rechecks_live_subject_and_actual_bearer_after_token_refresh(model_connection, monkeypatch, changed):
    api, store, _, calls = model_connection
    oauth = api.app.state.chatgpt
    value = {"subject": "subject-a", "access_token": "fixtureA", "email": "owner@example.test"}
    monkeypatch.setattr(oauth, "read", lambda: value.copy())
    async def switched_token():
        if changed == "subject":
            value.update(subject="subject-b", access_token="fixtureB")
        return "fixtureB"
    monkeypatch.setattr(oauth, "token", switched_token)
    store.patch_settings({"provider":"chatgpt","chatgpt_connection":oauth.identifier})
    body = {"text":"Что в файле?", "document_ids":[Library(store).add("f.txt","Private text")["id"]]}
    preview = api.post("/documents/preflight", json=body).json()
    assert preview["account"] == "owner@example.test" and "fixtureA" not in str(preview)
    result = events(api.post("/chat", json={**body, "document_ticket":preview["ticket"]}))
    assert any(event["type"] == "error" for event in result), result
    assert not calls


def test_cloud_flag_cannot_bypass_unverified_local_mail_transport(model_connection, monkeypatch):
    api, store, _, calls = model_connection
    store.patch_settings({"provider":"ollama","base_url":"http://127.0.0.1:11434"})
    async def untrusted(*args):
        return False
    monkeypatch.setattr(memory_privacy, "verified_local", untrusted)
    draft = api.post("/mail/drafts",json={"subject":"Тема","body":"Sensitive mail content"}).json()
    path = "/mail/drafts/" + draft["id"] + "/suggest"
    body = {"instructions":"Опиши результат", "allow_cloud":True, "expected_updated":draft["updated"]}
    assert api.post(path + "-preview",json=body).status_code == 400
    assert api.post(path,json=body).status_code == 400
    assert not calls
