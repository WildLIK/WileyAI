import json

from fastapi.testclient import TestClient

from core import memory_privacy, providers, window_text
from core.api import create_app


def test_window_selection_requires_explicit_one_use_tickets_and_stays_out_of_chat(tmp_path, monkeypatch):
    calls = []
    reference = window_text.WindowRef(7, 42, 0, "Синтетическое окно")
    captured = "Ручное синтетическое выделение 47"
    monkeypatch.setattr(window_text, "visible_windows", lambda: [reference])

    async def read(selection):
        assert selection == reference
        calls.append("read")
        return captured

    async def verified(settings, root):
        return settings.provider == "ollama" and root == tmp_path

    async def infer(settings, messages, *, private_context_root=None, **_):
        assert settings.provider == "ollama" and private_context_root == tmp_path
        calls.append(messages)
        yield "Проверочный локальный ответ."

    monkeypatch.setattr(window_text, "read_selection", read)
    monkeypatch.setattr(memory_privacy, "verified_local", verified)
    monkeypatch.setattr(providers, "chat", infer)
    with TestClient(create_app(tmp_path, "synthetic-window-text-token"), headers={
        "Authorization": "Bearer synthetic-window-text-token",
    }) as client:
        assert client.post("/window-text/read", json={"ticket": "a" * 32}).status_code == 400
        assert calls == []
        grant = client.post("/window-text/windows").json()[0]
        assert grant["title"] == reference.title and set(grant) == {"ticket", "title"}
        assert calls == []
        preview = client.post("/window-text/read", json={"ticket": grant["ticket"]}).json()
        assert preview["text"] == captured and calls == ["read"]
        assert client.post("/window-text/read", json={"ticket": grant["ticket"]}).status_code == 400
        answer = client.post("/window-text/analyze", json={"ticket": preview["ticket"], "question": "Объясни"})
        assert answer.json() == {"text": "Проверочный локальный ответ."}
        assert json.loads(calls[-1][-1]["content"]) == {"selection": captured, "question": "Объясни"}
        assert client.post("/window-text/analyze", json={"ticket": preview["ticket"]}).status_code == 400
        assert client.get("/messages").json() == []
        assert client.get("/memories").json() == []


def test_window_selection_refuses_untrusted_and_paired_routes(tmp_path, monkeypatch):
    monkeypatch.setattr(window_text, "visible_windows", lambda: [window_text.WindowRef(7, 42, 0, "Тест")])
    calls = []

    async def read(_):
        return "Синтетическое выделение"

    async def untrusted(*_):
        return False

    async def infer(*_args, **_kwargs):
        calls.append("must-not-dispatch")
        yield ""

    monkeypatch.setattr(window_text, "read_selection", read)
    monkeypatch.setattr(memory_privacy, "verified_local", untrusted)
    monkeypatch.setattr(providers, "chat", infer)
    with TestClient(create_app(tmp_path, "synthetic-window-text-token"), headers={
        "Authorization": "Bearer synthetic-window-text-token",
    }) as client:
        assert client.post("/window-text/windows", headers={"X-Wiley-Device-Scope": "paired-pc"}).status_code == 403
        item = client.post("/window-text/windows").json()[0]
        preview = client.post("/window-text/read", json={"ticket": item["ticket"]}).json()
        assert client.post("/window-text/analyze", json={"ticket": preview["ticket"]}).status_code == 400
        assert calls == []
