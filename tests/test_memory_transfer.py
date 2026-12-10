from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import uuid

import pytest

from core.chatspaces import Spaces
from core.memory_transfer import MemoryTransfer, MAX_ENVELOPE_BYTES, decrypt, encrypt
from core.storage import Store


VECTOR = json.loads((Path(__file__).parent / "fixtures" / "r09-memory-transfer.json").read_text(encoding="utf-8"))
PASSWORD = VECTOR["password"]


def test_android_interoperability_vector_and_authenticated_envelope():
    fixed = json.dumps(VECTOR["envelope"]).encode("utf-8")
    assert decrypt(fixed, PASSWORD) == VECTOR["payload"]
    produced = encrypt(VECTOR["payload"], PASSWORD)
    assert produced != encrypt(VECTOR["payload"], PASSWORD)
    assert decrypt(produced, PASSWORD) == VECTOR["payload"]
    with pytest.raises(ValueError, match="пароль|повреждён"):
        decrypt(fixed, "wrong password")
    altered = VECTOR["envelope"] | {"ciphertext": "A" + VECTOR["envelope"]["ciphertext"][1:]}
    with pytest.raises(ValueError, match="пароль|повреждён"):
        decrypt(json.dumps(altered).encode(), PASSWORD)


def test_bad_structure_duplicate_ids_secrets_and_size_are_rejected():
    row, = VECTOR["payload"]["records"]
    for payload in (
        {"records": [row, row], "deleted": []},
        {"records": [row], "deleted": [row["id"]]},
        {"records": [row | {"text": "Мой пароль: TEST-SYNTHETIC"}], "deleted": []},
        {"records": [row | {"created_at": True}], "deleted": []},
        {"records": [row | {"category": "profile"}], "deleted": []},
        {"records": [row | {"text": "а" * 401}], "deleted": []},
    ):
        with pytest.raises(ValueError):
            encrypt(payload, PASSWORD)
    with pytest.raises(ValueError):
        decrypt(b"x" * (MAX_ENVELOPE_BYTES + 1), PASSWORD)


def test_transfer_preview_selective_memory_and_replay(tmp_path):
    source = Store(tmp_path / "left")
    receiver = Store(tmp_path / "right")
    source.add_message("user", "Личная история остаётся на устройстве")
    original = source.add_memory("Избранное про Альтаир", "project", pinned=True)
    source.add_memory("Не переносить профиль", "profile")
    source.add_memory("На сегодня только", "project", expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat())
    memory = source.add_memory("Архив остаётся локально", "project")
    source.edit_memory(memory["id"], memory["content"], "project", False, status="archived")
    blob, counts = MemoryTransfer.export(source, PASSWORD, ["project"])
    assert counts == {"records": 1, "deleted": 0, "skipped": 3}

    manager = MemoryTransfer()
    preview = manager.preview(receiver, blob, PASSWORD)
    assert preview["additions"] == 1 and not receiver.memories()
    applied = manager.apply(receiver, preview["ticket"])
    assert applied["added"] == 1 and not receiver.messages()
    saved, = receiver.memories()
    assert saved["id"] == original["id"] and saved["source_kind"] == "imported" and saved["pinned"] == 1
    new = manager.preview(receiver, blob, PASSWORD)
    assert new["duplicates"] == 1 and manager.apply(receiver, new["ticket"])["added"] == 0
    with pytest.raises(ValueError, match="устарел"):
        manager.apply(receiver, new["ticket"])


def test_tombstones_require_explicit_deletion_and_block_resurrection(tmp_path):
    source = Store(tmp_path / "left")
    receiver = Store(tmp_path / "right")
    manager = MemoryTransfer()
    fact = source.add_memory("Запись, которую владелец забудет")
    old_blob, _ = manager.export(source, PASSWORD)
    manager.apply(receiver, manager.preview(receiver, old_blob, PASSWORD)["ticket"])
    source.remove_memory(fact["id"])
    deleted_blob, _ = manager.export(source, PASSWORD)
    preview = manager.preview(receiver, deleted_blob, PASSWORD)
    assert preview["deletions"] == 1
    assert manager.apply(receiver, preview["ticket"])["deleted"] == 0
    assert receiver.memories()
    manager.apply(receiver, manager.preview(receiver, deleted_blob, PASSWORD)["ticket"], apply_deletions=True)
    assert not receiver.memories() and not receiver.memory_revisions(fact["id"])
    preview = manager.preview(receiver, old_blob, PASSWORD)
    assert preview["blocked"] == 1
    assert manager.apply(receiver, preview["ticket"])["added"] == 0


def test_cross_scope_conflict_and_changes_after_preview_are_safe(tmp_path):
    receiver = Store(tmp_path)
    spaces = Spaces(receiver)
    project = spaces.create_project("Другая область")
    foreign = receiver.for_chat(spaces.create_chat(project_id=project["id"])["id"])
    blob = encrypt(VECTOR["payload"], PASSWORD)
    manager = MemoryTransfer()
    project_preview = manager.preview(foreign, blob, PASSWORD)
    with pytest.raises(ValueError, match="пространств"):
        manager.apply(receiver, project_preview["ticket"])
    manager.apply(foreign, manager.preview(foreign, blob, PASSWORD)["ticket"])
    preview = manager.preview(receiver, blob, PASSWORD)
    assert preview["conflicts"] == 1
    assert manager.apply(receiver, preview["ticket"])["added"] == 0
    latest = receiver.add_memory("Отдельный факт")
    payload = {"records": [], "deleted": [str(uuid.UUID(latest["id"]))]}
    preview = manager.preview(receiver, encrypt(payload, PASSWORD), PASSWORD)
    receiver.edit_memory(latest["id"], "Изменение после просмотра", None, False)
    with pytest.raises(ValueError, match="изменились"):
        manager.apply(receiver, preview["ticket"], apply_deletions=True)
    assert receiver.memories()[0]["content"] == "Изменение после просмотра"


def test_failed_apply_rolls_back_records_and_concurrent_tombstones(tmp_path):
    store = Store(tmp_path)
    manager = MemoryTransfer()
    with store.db() as db:
        db.execute("CREATE TRIGGER simulate_full_disk BEFORE INSERT ON memory_revisions BEGIN SELECT raise(ABORT, 'disk full'); END")
    preview = manager.preview(store, encrypt(VECTOR["payload"], PASSWORD), PASSWORD)
    with pytest.raises(sqlite3.DatabaseError):
        manager.apply(store, preview["ticket"])
    assert not store.memories(status="all")
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM memory_tombstones").fetchone()


def test_cancel_is_idempotent_and_cannot_clear_a_different_ticket(tmp_path):
    store = Store(tmp_path)
    manager = MemoryTransfer()
    blob = json.dumps(VECTOR["envelope"]).encode("utf-8")
    first = manager.preview(store, blob, PASSWORD)
    second = manager.preview(store, blob, PASSWORD)
    manager.cancel(first["ticket"])
    assert manager.apply(store, second["ticket"])["added"] == 1
    third = manager.preview(store, blob, PASSWORD)
    manager.cancel(third["ticket"])
    manager.cancel(third["ticket"])
    with pytest.raises(ValueError, match="устарел"):
        manager.apply(store, third["ticket"])
