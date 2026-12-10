from contextlib import contextmanager
import sqlite3

import pytest

from core.storage import Store


def test_corrupt_database_is_retained_for_recovery(tmp_path):
    database = tmp_path / "wileyai.db"
    original = b"synthetic invalid SQLite file\n" * 512
    database.write_bytes(original)
    with pytest.raises(sqlite3.DatabaseError):
        Store(tmp_path)
    assert database.read_bytes() == original


def test_sqlite_full_leaves_no_partial_memory_projection(tmp_path, monkeypatch):
    store = Store(tmp_path)
    seed = store.add_memory("Фикстура Исходная Орбита")
    open_db = store.db
    with open_db() as db:
        capacity = db.execute("PRAGMA page_count").fetchone()[0]

    @contextmanager
    def bounded_db():
        with open_db() as db:
            db.execute(f"PRAGMA max_page_count={capacity}")
            yield db

    monkeypatch.setattr(store, "db", bounded_db)
    for number in range(100):
        marker = f"Контрольнаяметка{number}"
        text = marker + " " + ("абв где жзи клм нопрст уфх цчшщэюя " * 30)
        try:
            store.add_memory(text)
        except sqlite3.OperationalError as error:
            assert error.sqlite_errorcode == sqlite3.SQLITE_FULL
            assert store.memories(marker) == []
            break
    else:
        pytest.fail("The fixture did not reach SQLite's page limit")

    assert store.memories("Исходная")[0]["id"] == seed["id"]
    with open_db() as db:
        assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        assert db.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0] == db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
