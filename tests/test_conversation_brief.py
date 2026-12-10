from core.conversation_brief import compact
from core.storage import Store
from core.backups import Backups
import pytest


def test_forgotten_sources_and_derived_replies_leave_generation_history_only(tmp_path):
    chat = Store(tmp_path)
    first = chat.add_message("assistant", "До решения")
    original = chat.add_message("user", "Мы решили использовать тестовый маркер Маяк.")
    fact = chat.add_memory(original["content"], source_message_id=original["id"])
    direct = chat.add_message("assistant", "Маяк выбран.", [fact])
    follow_up = chat.add_message("user", "Как называется ориентир?")
    derived = chat.add_message("assistant", "Это Маяк.")
    backup = Backups(chat)
    before = backup.export()
    chat.remove_memory(fact["id"])
    for restore in (False, True):
        if restore:
            backup.restore(backup.preview(before)["ticket"])
        visible = [r["id"] for r in chat.list("messages")]
        assert all(r["id"] in visible for r in (original, direct, derived))
        assert [r["id"] for r in chat.generation_history(50)] == [first["id"], follow_up["id"]]
    new = chat.add_message("assistant", "Ответ после удаления")
    assert chat.generation_history(2)[-1]["id"] == new["id"]
    late = chat.add_message("assistant", "Ответ модели из устаревшего снимка.", [fact])
    assert late["id"] not in [r["id"] for r in chat.generation_history(50)]
    with pytest.raises(ValueError, match="исключён"):
        chat.add_memory(original["content"], source_message_id=original["id"])


def test_chat_does_not_send_forgotten_fact_back_to_local_model(tmp_path, monkeypatch):
    import json
    from fastapi.testclient import TestClient
    from core import memory_privacy, providers
    from core.api import create_app

    token = "fixture-forget-local-only-123"
    chat = Store(tmp_path)
    original = chat.add_message("user", "Мы выбрали метку КЛЕНОВЫЙ-КУПОЛ.")
    entry = chat.add_memory(original["content"], source_message_id=original["id"])
    chat.add_message("assistant", "КЛЕНОВЫЙ-КУПОЛ", [entry])
    chat.remove_memory(entry["id"])
    payloads = []
    async def verified(*_):
        return True
    async def model(_, messages, **kwargs):
        payloads.append(json.dumps(messages,ensure_ascii=False))
        yield "Подходящих воспоминаний нет."
    monkeypatch.setattr(memory_privacy, "verified_local", verified)
    monkeypatch.setattr(providers, "chat", model)
    with TestClient(create_app(tmp_path,token),headers={"Authorization":"Bearer "+token}) as client:
        result = client.post("/chat",json={"text":"Какую метку мы выбрали?"})
    assert '"type": "done"' in result.text
    assert len(payloads) == 1 and "КЛЕНОВЫЙ-КУПОЛ" not in payloads[0]


def test_long_chat_keeps_only_relevant_source_bound_decisions(tmp_path):
    chat = Store(tmp_path)
    decision = chat.add_message("user", "Мы решили использовать лён для фильтра.")
    chat.add_message("assistant", "Мы решили использовать СЛУЖЕБНЫЙ_МАРКЕР.")
    secret = chat.add_message("user", "Решили использовать другой материал фильтра.")
    chat.add_message("user", "Решили записать token=synthetic-secret-marker")
    for i in range(25):
        chat.add_message("user" if i%2 else "assistant",f"Сообщение {i}")
    with chat.db() as db:
        db.execute("INSERT INTO memory_suppressed_sources VALUES(?)",(secret["id"],))
    rows = chat.list("messages")
    brief,recent=compact(chat,rows,"Продолжим работу с фильтром",450)
    assert decision["id"] in brief and "лён" in brief and len(recent)==12
    assert all(x not in brief for x in ("СЛУЖЕБНЫЙ_МАРКЕР","token=","другой материал"))
    assert compact(chat,rows,"Новый вопрос про город",450)==("",[])
    assert not compact(chat,rows,"Какая сегодня погода?",450)[0]
