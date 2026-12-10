from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from core.backups import Backups
from core.chatspaces import Spaces
from core.storage import Store


def test_legacy_revision_is_migrated_once(tmp_path):
    with sqlite3.connect(tmp_path / "wileyai.db") as db:
        db.execute("CREATE TABLE memories (id TEXT PRIMARY KEY, content TEXT NOT NULL, created TEXT NOT NULL)")
        db.execute("INSERT INTO memories VALUES ('legacy','Проверочный протокол','2026-10-01T10:00:00+00:00')")
    store = Store(tmp_path)
    assert store.memories()[0]["status"] == "active"
    updated = store.edit_memory("legacy", "Новый протокол", "fact", False, expected_revision=1)
    assert updated["revision"] == 2
    assert [row["content"] for row in Store(tmp_path).memory_revisions("legacy")] == [
        "Новый протокол", "Проверочный протокол",
    ]
    with pytest.raises(ValueError, match="изменилась"):
        store.edit_memory("legacy", "Устаревшая правка", "fact", False, expected_revision=1)


def test_context_reads_only_relevant_current_revisions(tmp_path):
    store = Store(tmp_path)
    target = store.add_memory("Лиственница использует протокол Т", "project", entity="Лиственница")
    old = store.add_memory("Лиственница использовала протокол П", "project")
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    store.add_memory("Лиственница сегодня проверяет плату", "event", expires_at=past)
    store.add_memory("Пример про тропические деревья", "fact", pinned=True)
    store.edit_memory(old["id"], old["content"], "project", False, status="archived")

    assert [row["id"] for row in store.memory_context("Сведения о Лиственнице")] == [target["id"]]
    assert not store.memory_context("Расскажи о физике")
    assert store.memories(status="archived")[0]["id"] == old["id"]
    assert store.memories(status="expired")[0]["status"] == "expired"
    assert store.memories(category="project", entity="лиственница")[0]["id"] == target["id"]
    assert not store.memory_context("Лиственница", ranked=[old])


def test_delete_removes_history_and_prevents_replaying_backup_or_source(tmp_path):
    store = Store(tmp_path)
    original = store.add_message("user", "Я предпочитаю синий цвет")
    candidate, = store.suggest_memories(original["id"])
    fact = store.accept_memory(candidate["id"], candidate["content"], None)
    store.edit_memory(fact["id"], "Предпочитаю зелёный цвет", "preference", False)
    backup = Backups(store)
    previous = backup.export()

    store.remove("memories", fact["id"])
    assert not store.memory_revisions(fact["id"])
    assert not store.suggest_memories(original["id"])
    backup.restore(backup.preview(previous)["ticket"])
    assert not store.memories(status="all")
    assert not store.suggest_memories(original["id"])
    with store.db() as db:
        assert db.execute("SELECT id FROM memory_tombstones").fetchone()[0] == fact["id"]
        assert not db.execute("SELECT 1 FROM memory_revisions").fetchone()


def test_backup_keeps_revisions_lifecycle_and_open_candidates(tmp_path):
    first = Store(tmp_path / "first")
    entry = first.add_memory("Орбита использует протокол П", "project")
    first.edit_memory(entry["id"], "Орбита использовала протокол П", None, False, status="archived")
    first.suggest_memories(first.add_message("user", "Я предпочитаю понятные примеры")["id"])
    second = Store(tmp_path / "second")
    backup = Backups(second)
    backup.restore(backup.preview(Backups(first).export())["ticket"])

    assert second.memories(status="archived")[0]["id"] == entry["id"]
    assert len(second.memory_revisions(entry["id"])) == 2
    assert len(second.memory_candidates()) == 1


def test_v11_snapshot_is_read_and_current_revision_is_seeded(tmp_path):
    source = Store(tmp_path / "source")
    item = source.add_memory("Изолированное старое воспоминание")
    value = json.loads(Backups(source).export())
    value["version"] = 11
    for key in ("memory_revisions", "memory_tombstones", "memory_suppressed_sources", "memory_links"):
        value["data"].pop(key)
    for field in ("status", "entity", "expires_at", "source_kind"):
        value["data"]["memories"][0].pop(field)
    target = Store(tmp_path / "target")
    backup = Backups(target)
    backup.restore(backup.preview(json.dumps(value).encode("utf-8"))["ticket"])
    assert target.memories()[0]["id"] == item["id"]
    assert target.memory_revisions(item["id"])[0]["revision"] == 1


@pytest.mark.parametrize("secret", ["Мой пароль: TEST-SYNTHETIC", "Bearer TEST-SYNTHETIC", "sk-T3stFakeToken1234"])
def test_secrets_are_rejected_at_persistence_boundary(tmp_path, secret):
    store = Store(tmp_path)
    with pytest.raises(ValueError, match="секрет"):
        store.add_memory(secret)
    assert store.memories() == []


def test_sqlite_write_failure_leaves_previous_head_and_index(tmp_path):
    store = Store(tmp_path)
    item = store.add_memory("Орбита использует старый протокол")
    with store.db() as db:
        db.execute("CREATE TRIGGER simulated_disk_full BEFORE INSERT ON memory_revisions WHEN new.revision=2 "
                   "BEGIN SELECT raise(ABORT, 'disk full'); END")
    with pytest.raises(sqlite3.DatabaseError, match="disk full"):
        store.edit_memory(item["id"], "Совершенно новая версия", None, False)
    assert store.memories("Орбита")[0]["revision"] == 1
    assert not store.memories("Совершенно новая версия")
    assert len(store.memory_revisions(item["id"])) == 1


def test_link_expansion_is_scoped_cycle_safe_and_removed_with_record(tmp_path):
    store = Store(tmp_path)
    one = store.add_memory("Лиственница общий план")
    two = store.add_memory("Чертёж платы уточнён")
    three = store.add_memory("Согласовать размеры корпуса")
    spaces = Spaces(store)
    project = spaces.create_project("Отдельный проект")
    foreign = store.for_chat(spaces.create_chat(project_id=project["id"])["id"])
    alien = foreign.add_memory("Чужой факт")
    store.link_memories(one["id"], two["id"], "applies_to")
    store.link_memories(two["id"], one["id"], "refers_to")
    store.link_memories(two["id"], three["id"], "refers_to")
    with pytest.raises(ValueError, match="недоступна"):
        store.link_memories(one["id"], alien["id"], "applies_to")

    assert [row["id"] for row in store.memory_context("Лиственница")] == [one["id"], two["id"]]
    store.remove_memory(two["id"], expected_revision=1)
    assert [row["id"] for row in store.memory_context("Лиственница")] == [one["id"]]
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM memory_links").fetchone()


def test_stale_forget_keeps_newer_content(tmp_path):
    store = Store(tmp_path)
    entry = store.add_memory("Краткий вариант")
    latest = store.edit_memory(entry["id"], "Подробный вариант", None, False)
    with pytest.raises(ValueError, match="изменилась"):
        store.remove_memory(entry["id"], expected_revision=entry["revision"])
    assert store.memories()[0]["revision"] == latest["revision"]


def test_forget_blocks_candidate_with_previous_fact_content(tmp_path):
    store = Store(tmp_path)
    old = "Я предпочитаю короткие примеры"
    item = store.add_memory(old)
    store.edit_memory(item["id"], "Я предпочитаю подробные примеры", None, False)
    user = store.add_message("user", old)
    assert store.suggest_memories(user["id"])
    store.remove_memory(item["id"])
    assert not store.memory_candidates()
    assert not store.suggest_memories(user["id"])


def test_expired_suggestion_has_no_effect_and_can_be_suggested_again(tmp_path):
    store = Store(tmp_path)
    text = "Я предпочитаю короткие примеры"
    oldest, = store.suggest_memories(store.add_message("user", text)["id"])
    with store.db() as db:
        db.execute("UPDATE memory_candidates SET expires_at='2025-01-01T00:00:00+00:00' WHERE id=?", (oldest["id"],))
    assert not store.memory_candidates()
    with pytest.raises(ValueError, match="устарело"):
        store.accept_memory(oldest["id"], text, None)
    newer, = store.suggest_memories(store.add_message("user", text)["id"])
    assert newer["id"] != oldest["id"]
