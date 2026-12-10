import json

from fastapi.testclient import TestClient

from core import providers
from core.api import create_app


def test_memory_commands_confirm_choose_and_cancel_without_a_model(tmp_path, monkeypatch):
    async def model(*args, **kwargs):
        raise AssertionError("local memory command invoked a model")
        yield ""

    monkeypatch.setattr(providers, "chat", model)
    token = "memory-commands-probe-0123456789"
    with TestClient(create_app(tmp_path, token), headers={"Authorization": "Bearer " + token}) as api:
        def turn(text):
            reply = api.post("/chat", json={"text": text, "mode": "conversation"})
            events = [json.loads(line[6:]) for line in reply.text.splitlines() if line.startswith("data: ")]
            return next(event["message"]["content"] for event in events if event["type"] == "done")

        assert "подтверд" in turn("Запомни, что проект Орбита использует SQLite").lower()
        assert api.get("/memories").json() == []
        turn("Нет")
        assert api.get("/memories").json() == []
        turn("Запомни, что проект Орбита использует SQLite")
        turn("Да")
        assert len(api.get("/memories").json()) == 1
        assert "SQLite" in turn("Что ты знаешь о проекте Орбита?")
        turn("Не удаляй воспоминание")
        assert len(api.get("/memories").json()) == 1
        assert "подтверд" in turn("Забудь, что проект Орбита использует SQLite").lower()
        turn("Да")
        assert api.get("/memories").json() == []
