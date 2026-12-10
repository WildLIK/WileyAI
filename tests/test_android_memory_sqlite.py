"""Run the Android memory DDL against isolated host SQLite, with both search paths."""

from pathlib import Path
import re
import sqlite3

import pytest


SOURCE = Path(__file__).resolve().parents[1] / "android/app/src/main/java/ru/wildlik/wileyai/mobile"


def ddl(source, name):
    text = (SOURCE / source).read_text(encoding="utf-8")
    return re.search(rf'static final String {name} = "([^"\n]+)";', text)[1]


@pytest.fixture
def memory_db(tmp_path):
    with sqlite3.connect(tmp_path / "isolated.db") as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        for action in ("CHATS", "MESSAGES", "INDEX", "RECOVERIES", "RECOVERY_MESSAGE", "RECOVERY_FINAL"):
            connection.execute(ddl("LocalChatRepository.java", action))
        connection.execute("INSERT INTO chats(id,title,draft,updated) VALUES('qa','Чат','Черновик',1)")
        connection.execute("INSERT INTO messages(chat_id,role,content,created) VALUES('qa','user','Реплика',1)")
        connection.commit()
        for action in ("MARKERS", "ITEMS", "SCOPE_INDEX", "REVISIONS", "TOMBSTONES", "BLOCK_REUSE"):
            connection.execute(ddl("MemorySchema.java", action))
        yield connection


def add_fact(db, fact_id, *, scope="personal", text="Локальные модели", expires_at=None):
    db.execute(
        "INSERT INTO memory_items(id,scope,category,source,text,search_text,created_at,updated_at,expires_at) "
        "VALUES(?,?,'fact','explicit',?, ?,1,1,?)",
        (fact_id, scope, text, f" {text.lower()} ", expires_at),
    )


def test_memory_schema_preserves_history_and_forgetting_prevents_reuse(memory_db):
    db = memory_db
    assert db.execute("SELECT title,draft FROM chats").fetchall() == [("Чат", "Черновик")]
    assert db.execute("SELECT content FROM messages").fetchall() == [("Реплика",)]
    add_fact(db, "A")
    db.execute(
        "INSERT INTO memory_revisions(memory_id,revision,text,category,status,priority,changed_at) "
        "VALUES('A',1,'Старая версия','fact','active',0,1)"
    )
    db.execute("INSERT INTO memory_tombstones(memory_id,deleted_at) VALUES('A',2)")
    db.execute("DELETE FROM memory_items WHERE id='A'")
    assert db.execute("SELECT text FROM memory_revisions").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError, match="memory_tombstoned"):
        add_fact(db, "A", text="Повтор старой версии")


def test_fts_triggers_and_active_scope_filter(memory_db):
    db = memory_db
    for action in ("FTS", "FTS_INSERT", "FTS_UPDATE", "FTS_DELETE"):
        db.execute(ddl("MemorySchema.java", action))
    add_fact(db, "A")
    add_fact(db, "B", scope="project-x")
    add_fact(db, "C", expires_at=1)
    db.execute("UPDATE memory_items SET status='archived' WHERE id='B'")
    query = (
        "SELECT item.id FROM memory_fts JOIN memory_items item ON item.rowid=memory_fts.docid "
        "WHERE memory_fts MATCH ? AND item.scope=? AND status='active' "
        "AND (expires_at IS NULL OR expires_at>?)"
    )
    assert db.execute(query, ('"модел*"', "personal", 2)).fetchall() == [("A",)]
    assert db.execute(query, ('"модел*"', "project-x", 2)).fetchall() == []
    db.execute("UPDATE memory_items SET text='другой факт', search_text=' другой факт ' WHERE id='A'")
    assert db.execute(query, ('"модел*"', "personal", 2)).fetchall() == []
    assert db.execute(query, ('"факт"', "personal", 2)).fetchall() == [("A",)]
    db.execute("DELETE FROM memory_items WHERE id='A'")
    assert db.execute("SELECT docid FROM memory_fts WHERE memory_fts MATCH 'факт'").fetchall() == []


def test_interrupted_legacy_batch_rolls_back_both_marker_and_rows(memory_db):
    db = memory_db
    db.commit()
    with pytest.raises(sqlite3.IntegrityError), db:
        add_fact(db, "legacy-id")
        db.execute("INSERT INTO memory_migration(name) VALUES('confirmed_memories_v1')")
        add_fact(db, "legacy-id")
    assert db.execute("SELECT id FROM memory_items").fetchall() == []
    assert db.execute("SELECT name FROM memory_migration").fetchall() == []
