from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.backups import Backups
from core.chatspaces import Spaces
from core.memory import fingerprint
from core.memory_automation import configure, consolidate, preview_consolidation, project_summary
from core.memory_commands import MemoryCommands
from core.storage import Store


OWNER_PREFERENCE = "Я предпочитаю ответы в виде коротких списков"


@pytest.fixture
def clock(monkeypatch):
    state = [datetime(2026, 12, 3, 10, tzinfo=timezone.utc)]
    now = lambda: state[0].isoformat()
    monkeypatch.setattr("core.storage.now", now)
    monkeypatch.setattr("core.memory_automation.now", now)
    return state


def offer(store, text, role="user"):
    return store.suggest_memories(store.add_message(role, text)["id"])


def new_chat(store, project_id=None):
    return store.for_chat(Spaces(store).create_chat(project_id=project_id)["id"])


def test_promotion_requires_consent_new_days_and_distinct_chats(tmp_path, clock):
    base = Store(tmp_path)
    other = new_chat(base)
    assert offer(base, OWNER_PREFERENCE)
    clock[0] += timedelta(seconds=1)
    configure(base, ["preference"])
    offer(base, OWNER_PREFERENCE)
    offer(other, OWNER_PREFERENCE)
    assert not base.memories()
    clock[0] += timedelta(days=1)
    offer(other, OWNER_PREFERENCE)
    saved, = base.memories()
    assert saved["source_kind"] == "automatic"
    assert saved["category"] == "preference" and saved["source_message_id"]
    assert not base.memory_candidates()
    assert base.memory_revisions(saved["id"])[0]["source_kind"] == "automatic"
    offer(base, OWNER_PREFERENCE)
    assert len(base.memories()) == 1


def test_revocation_and_new_grant_do_not_reuse_prior_evidence(tmp_path, clock):
    base = Store(tmp_path)
    other = new_chat(base)
    configure(base, ["preference"])
    offer(base, OWNER_PREFERENCE)
    configure(base, [])
    clock[0] += timedelta(days=1)
    configure(base, ["preference"])
    offer(other, OWNER_PREFERENCE)
    assert base.memories() == []
    assert base.memory_candidates()


def test_chat_optout_removes_earlier_observations_and_blocks_new_ones(tmp_path, clock):
    base = Store(tmp_path)
    configure(base, ["preference"])
    offer(base, OWNER_PREFERENCE)
    reply = MemoryCommands().handle(base, "Не запоминай этот разговор", "unused")
    assert "выключены" in reply.text
    clock[0] += timedelta(days=1)
    assert not offer(base, OWNER_PREFERENCE)
    offer(new_chat(base), OWNER_PREFERENCE)
    assert base.memories() == []


@pytest.mark.parametrize("text", [
    "Я предпочитаю короткие ответы, наверное", "В фильме. Я предпочитаю короткие ответы",
    "Я предпочитаю короткие ответы, если это игра", "> Я предпочитаю короткие ответы",
    "Я предпочитаю короткие ответы. Она сказала это первой", "Я предпочитаю короткие ответы под токеном sk-fake-example",
    "Я предпочитаю короткие ответы?", "Я предпочитаю короткие ответы только сегодня",
])
def test_uncertain_quoted_temporary_and_secret_sources_are_ineligible(tmp_path, text):
    base = Store(tmp_path)
    configure(base, ["preference"])
    assert not offer(base, text)
    assert base.memories() == []


def test_peer_and_assistant_turns_do_not_provide_local_evidence(tmp_path, clock):
    base = Store(tmp_path)
    configure(base, ["preference"])
    assert not offer(base, OWNER_PREFERENCE, "assistant")
    peer = base.for_chat()
    peer.peer_id = "test-peer"
    remote = peer.add_message("user", OWNER_PREFERENCE)
    assert not base.suggest_memories(remote["id"])
    assert not base.memory_candidates()


def test_project_summary_uses_exact_scope_and_reports_structured_status_conflict(tmp_path):
    base = Store(tmp_path)
    spaces = Spaces(base)
    first = spaces.create_project("Орбита")
    second = spaces.create_project("Орбита Лайт")
    orbita, second_chat = new_chat(base, first["id"]), new_chat(base, second["id"])
    assert not offer(base, "Цель проекта Орбита: Проверить протокол")
    assert not offer(orbita, "Цель проекта Орбита Лайт: Проверить корпус")
    proposal, = offer(orbita, "Цель проекта Орбита: Проверить протокол")
    orbita.accept_memory(proposal["id"], proposal["content"], None)
    proposal, = offer(orbita, "В проекте Орбита мы решили разделить хранилища")
    orbita.accept_memory(proposal["id"], proposal["content"], None)
    for project, text in (
        (orbita, "Технология проекта Орбита: SQLite"),
        (orbita, "Статус проекта Орбита для Windows: Профиль проверен"),
        (orbita, "Статус проекта Орбита для Windows: Профиль заблокирован"),
        (orbita, "Статус проекта Орбита для Android: Профиль ожидает проверки"),
        (second_chat, "Цель проекта Орбита Лайт: Секретная вторая область"),
    ):
        project.add_memory(text, "project")
    orbita.save_task("Проверить синтетическую сборку", "task", None)
    summary = project_summary(orbita)
    assert summary["project"]["id"] == first["id"]
    assert summary["sections"]["goal"][0]["value"] == "Проверить протокол"
    assert summary["sections"]["technology"][0]["value"] == "SQLite"
    assert summary["sections"]["decision"][0]["value"] == "разделить хранилища"
    assert summary["tasks"][0]["title"] == "Проверить синтетическую сборку"
    assert len(summary["conflicts"]) == 1 and summary["conflicts"][0]["platform"] == "windows"
    assert all(row["platform"] != "windows" for row in summary["sections"]["status"])
    assert "Секретная вторая область" not in str(summary)
    assert project_summary(base)["project"] is None
    commands = MemoryCommands()
    context = commands.handle(orbita, "Что ты знаешь о проекте Орбита?", "test").text
    assert "SQLite" in context and "противоречивые" in context and "заблокирован" not in context
    assert "Секретная вторая область" not in commands.handle(orbita, "Что ты знаешь о проекте Орбита Лайт?", "test").text
    rows = orbita.memory_context("Профиль заблокирован Windows")
    assert not any("заблокирован" in row["content"] and "Windows" in row["content"] for row in rows)
    side, other = summary["conflicts"][0]["items"]
    consolidate(orbita, side["id"], "mark_disputed", side["revision"], other["id"], other["revision"])
    checked = project_summary(orbita)
    assert not checked["conflicts"] and other["id"] in {row["id"] for row in checked["sections"]["status"]}


def test_project_auto_evidence_does_not_cross_scope_or_promote_transient_status(tmp_path, clock):
    base = Store(tmp_path)
    configure(base, ["project"])
    spaces = Spaces(base)
    first = spaces.create_project("Орбита")
    second = spaces.create_project("Тайга")
    a, b = new_chat(base, first["id"]), new_chat(base, second["id"])
    offer(a, "Цель проекта: Проверить воспроизводимость")
    offer(a, "Статус проекта: Протокол принят")
    clock[0] += timedelta(days=1)
    offer(b, "Цель проекта: Проверить воспроизводимость")
    assert not a.memories() and not b.memories()
    followup = new_chat(base, first["id"])
    offer(followup, "Цель проекта: Проверить воспроизводимость")
    offer(followup, "Статус проекта: Протокол принят")
    entry, = a.memories()
    assert entry["source_kind"] == "automatic" and entry["entity"] == first["name"]
    proposal, = a.memory_candidates()
    assert proposal["content"] == "Статус проекта: Протокол принят"


def test_consolidation_requires_current_revision_and_only_archives_older_duplicates(tmp_path):
    store = Store(tmp_path)
    first = store.add_memory("Ярлык тестового архива", pinned=True)
    second = store.add_memory("Технический дубликат для имитации старого импорта")
    with store.db() as db:
        db.execute("UPDATE memories SET content=?,fingerprint=? WHERE id=?", (first["content"], fingerprint(first["content"]), second["id"]))
    step, = preview_consolidation(store)["duplicates"]
    assert step["id"] == second["id"] and step["keep_id"] == first["id"]
    with pytest.raises(ValueError):
        consolidate(store, first["id"], "archive_duplicate", first["revision"], second["id"])
    assert store.memories()[0]["pinned"] == 1
    result = consolidate(store, second["id"], "archive_duplicate", step["revision"], step["keep_id"])
    assert result["status"] == "archived"
    assert len(store.memories()) == 1
    assert len(store.memories(status="all")) == 2
    with pytest.raises(ValueError):
        consolidate(store, second["id"], "archive_duplicate", step["revision"], step["keep_id"])


def test_automatic_provenance_roundtrips_but_consent_never_transfers(tmp_path, clock):
    first = Store(tmp_path / "first")
    configure(first, ["preference"])
    offer(first, OWNER_PREFERENCE)
    clock[0] += timedelta(days=1)
    offer(new_chat(first), OWNER_PREFERENCE)
    second = Store(tmp_path / "second")
    backup = Backups(second)
    bundle = Backups(first).export()
    assert b'"version":13' in bundle and b"memory_auto_policy" not in bundle
    backup.restore(backup.preview(bundle)["ticket"])
    assert second.memories()[0]["source_kind"] == "automatic"
    clock[0] += timedelta(days=1)
    other_preference = "Я предпочитаю таблицы для обзоров"
    offer(second, other_preference)
    clock[0] += timedelta(days=1)
    offer(new_chat(second), other_preference)
    assert len(second.memories()) == 1


def test_memory_automation_endpoints_and_attached_text_do_not_create_candidates(tmp_path, monkeypatch):
    async def local_fixture(*args, **kwargs):
        yield "Тестовый ответ."

    async def not_verified(*args, **kwargs):
        return False

    monkeypatch.setattr("core.providers.chat", local_fixture)
    monkeypatch.setattr("core.memory_privacy.verified_local", not_verified)
    token = "windows-automation-test-0123456789"
    with TestClient(create_app(tmp_path, token), headers={"Authorization": "Bearer " + token}) as api:
        assert api.get("/memory-automation").json() == {"categories": []}
        saved = api.put("/memory-automation", json={"categories": ["preference"]})
        assert saved.status_code == 200 and saved.json() == {"categories": ["preference"]}
        assert api.get("/memory-project-summary").json()["project"] is None
        peer = {"X-Wiley-Device-Scope": "paired-pc", "X-Wiley-Peer-Id": "1" * 32}
        assert api.get("/memory-project-summary", headers=peer).status_code == 403
        assert api.put("/memory-automation", json={"categories": []}, headers=peer).status_code == 403
        added = api.post("/documents", files={"file": ("neutral.txt", b"Local neutral fixture")})
        assert added.status_code == 200
        result = api.post("/chat", json={"text": OWNER_PREFERENCE, "document_ids": [added.json()["id"]]})
        assert result.status_code == 200
        assert api.get("/memory-candidates").json() == []
        assert api.get("/memories").json() == []
