from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import os
import sqlite3
import uuid
from copy import copy

from .config import Settings
from . import memory
from .memory_automation import filter_project_conflicts, observe
from .memory import CATEGORIES, fingerprint, infer_category, normalized, search_expression, suggestions
from .chatspaces import migrate as migrate_chats, LEGACY_CHAT
from . import notifications
from . import quiet
from . import repeats
from .document_library import migrate as migrate_documents
from .document_context import DocumentFragment
from .history import migrate as migrate_history
from .mail_drafts import migrate as migrate_mail
from .contacts import migrate as migrate_contacts


class TaskConflict(ValueError):
    """The task changed after the caller received its snapshot."""


def migrate_research(db):
    db.execute("""CREATE TABLE IF NOT EXISTS research_runs(
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, scope_id TEXT NOT NULL,
        topic TEXT NOT NULL, sources TEXT NOT NULL, worker TEXT NOT NULL, instance TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'ready', reason TEXT,
        done INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
        hits TEXT, comparison TEXT, approval TEXT,
        lease TEXT, lease_until REAL NOT NULL DEFAULT 0,
        created REAL NOT NULL, updated REAL NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS research_runs_chat ON research_runs(conversation_id, updated DESC)""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS research_runs_delete_chat
        AFTER DELETE ON conversations BEGIN
            DELETE FROM research_runs WHERE conversation_id=OLD.id;
        END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS research_runs_move_chat
        AFTER UPDATE OF project_id ON conversations WHEN OLD.project_id IS NOT NEW.project_id BEGIN
            DELETE FROM research_runs WHERE conversation_id=OLD.id;
        END""")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# The memory's source message, only while it stays in the memory's own space (alias m = memories).
SOURCE_TEXT = "(SELECT s.content FROM messages s JOIN conversations c ON c.id=s.conversation_id WHERE s.id=m.source_message_id AND COALESCE(c.project_id,'')=m.scope_id) AS source_text"
UNSET = object()


def _expiry(value):
    if value is None:
        return None
    try:
        instant = datetime.fromisoformat(value)
        if instant.utcoffset() is None:
            raise ValueError
        return instant.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Укажите срок актуальности с часовым поясом") from None


def _visible_memory(row):
    item = dict(row)
    item.pop("entity_key", None)
    if item.pop("automatic", False):
        item["source_kind"] = "automatic"
    if item.pop("expired", False):
        item["status"] = "expired"
    return item


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.peer_id: str | None = None
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "wileyai.db"
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS config (id INTEGER PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, role TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS message_peers (message_id TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, peer_id TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS message_peer_access ON message_peers(peer_id,message_id);
                CREATE TRIGGER IF NOT EXISTS message_peer_delete AFTER DELETE ON messages BEGIN
                    DELETE FROM message_peers WHERE message_id=OLD.id;
                END;
                CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, content TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS aliases (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, target TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, name TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, kind TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, due TEXT, done INTEGER NOT NULL DEFAULT 0, notified INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL, recurrence TEXT);
                CREATE TABLE IF NOT EXISTS notifications (id TEXT PRIMARY KEY, task_id TEXT NOT NULL, title TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS dialogue_state (id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memory_candidates (id TEXT PRIMARY KEY, content TEXT NOT NULL, category TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, source_message_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', memory_id TEXT, created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS message_memories (message_id TEXT NOT NULL, memory_id TEXT NOT NULL, revision INTEGER NOT NULL, PRIMARY KEY(message_id,memory_id));
                CREATE TABLE IF NOT EXISTS web_searches (message_id TEXT PRIMARY KEY, query TEXT NOT NULL, provider TEXT NOT NULL, checked_at TEXT NOT NULL, results TEXT NOT NULL, partial INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS routines (id TEXT PRIMARY KEY,name TEXT NOT NULL,name_key TEXT NOT NULL,steps TEXT NOT NULL,scope_id TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(scope_id,name_key));
                CREATE TABLE IF NOT EXISTS calendar_events (id TEXT PRIMARY KEY,title TEXT NOT NULL,starts_at TEXT NOT NULL,ends_at TEXT NOT NULL,timezone TEXT NOT NULL,location TEXT NOT NULL,description TEXT NOT NULL,scope_id TEXT NOT NULL DEFAULT '',created TEXT NOT NULL,updated TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS calendar_scope_time ON calendar_events(scope_id,starts_at,ends_at);
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(id UNINDEXED, text);
            """)
            # Migrate recurrence column if absent (old databases)
            task_cols = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "recurrence" not in task_cols:
                db.execute("ALTER TABLE tasks ADD COLUMN recurrence TEXT")
            if "revision" not in task_cols:
                db.execute("ALTER TABLE tasks ADD COLUMN revision INTEGER NOT NULL DEFAULT 1")
            if "scheduled_for" not in {row["name"] for row in db.execute("PRAGMA table_info(notifications)")}:
                db.execute("ALTER TABLE notifications ADD COLUMN scheduled_for TEXT")
                if "due" in task_cols:
                    db.execute("UPDATE notifications SET scheduled_for=(SELECT due FROM tasks WHERE tasks.id=notifications.task_id)")
            db.execute("DELETE FROM notifications WHERE delivered=0 AND rowid NOT IN (SELECT MIN(rowid) FROM notifications WHERE delivered=0 GROUP BY task_id)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS task_alert_pending ON notifications(task_id) WHERE delivered=0")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(memories)")}
            for column, definition in {"category": "TEXT NOT NULL DEFAULT 'fact'", "pinned": "INTEGER NOT NULL DEFAULT 0", "source_message_id": "TEXT", "updated": "TEXT", "revision": "INTEGER NOT NULL DEFAULT 1", "fingerprint": "TEXT"}.items():
                if column not in columns:
                    db.execute(f"ALTER TABLE memories ADD COLUMN {column} {definition}")
            for row in db.execute("SELECT * FROM memories WHERE fingerprint IS NULL").fetchall():
                db.execute("UPDATE memories SET fingerprint=?,updated=?,category=? WHERE id=?", (fingerprint(row["content"]), row["created"], infer_category(row["content"]), row["id"]))
            migrate_chats(db)
            db.execute("""CREATE TABLE IF NOT EXISTS peer_dialogue (conversation_id TEXT NOT NULL,
                peer_id TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(conversation_id,peer_id))""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS peer_dialogue_delete AFTER DELETE ON conversations BEGIN
                DELETE FROM peer_dialogue WHERE conversation_id=OLD.id;
            END""")
            memory.migrate(db)
            notifications.migrate(db)
            migrate_documents(db)
            migrate_research(db)
            if "document_context" not in {row["name"] for row in db.execute("PRAGMA table_info(messages)")}:
                db.execute("ALTER TABLE messages ADD COLUMN document_context TEXT NOT NULL DEFAULT '[]'")
            migrate_history(db)
            migrate_mail(db)
            migrate_contacts(db)
            if "details" not in {row["name"] for row in db.execute("PRAGMA table_info(actions)")}:
                db.execute("ALTER TABLE actions ADD COLUMN details TEXT NOT NULL DEFAULT '{}'")
            # Plan history per space; the audit table only grows.
            db.execute("CREATE INDEX IF NOT EXISTS actions_plan_scope ON actions(json_extract(details,'$.scope_id'),created) WHERE kind='plan'")
            # Reverse scan gives created DESC, rowid DESC even at equal timestamps.
            db.execute("CREATE INDEX IF NOT EXISTS actions_recent ON actions(created)")
            initial = db.execute("SELECT id,project_id FROM conversations ORDER BY id=? DESC,updated DESC LIMIT 1", (LEGACY_CHAT,)).fetchone()
            self.conversation_id = initial["id"]
            self.scope_id = initial["project_id"] or ""

    def for_chat(self, conversation_id: str | None = None):
        with self.db() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id or self.conversation_id,)).fetchone()
            if row is None and conversation_id is None:
                row = db.execute("SELECT * FROM conversations ORDER BY updated DESC LIMIT 1").fetchone()
        if row is None:
            raise ValueError("Чат уже удалён. Выберите другой чат")
        scoped = copy(self)
        scoped.conversation_id = row["id"]
        scoped.scope_id = row["project_id"] or ""
        return scoped

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    @contextmanager
    def voice_command_window(self):
        # A connection opened but never used has not joined the WAL yet. Finish
        # this read before yielding, so no snapshot or write lock spans the tool.
        # Individual writes still commit on their own connections.
        with self.db() as anchor:
            anchor.execute("SELECT id FROM config WHERE id=1").fetchall()
            yield anchor

    def settings(self) -> Settings:
        with self.db() as db:
            row = db.execute("SELECT value FROM config WHERE id=1").fetchone()
        return Settings.model_validate_json(row[0]) if row else Settings()

    def save_settings(self, settings: Settings):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO config VALUES (1, ?)", (settings.model_dump_json(),))

    def update_settings(self, change) -> Settings:
        """Atomic read-modify-write: `change(current)` returns the new settings; raising rolls back."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM config WHERE id=1").fetchone()
            updated = change(Settings.model_validate_json(row[0]) if row else Settings())
            db.execute("INSERT OR REPLACE INTO config VALUES (1, ?)", (updated.model_dump_json(),))
            return updated

    def patch_settings(self, changes: dict) -> Settings:
        return self.update_settings(lambda current: Settings.model_validate({**current.model_dump(), **changes}))

    def list(self, table: str, limit: int = 100, *, for_generation: bool = False) -> list[dict]:
        if table not in {"messages", "memories", "aliases", "documents", "actions", "tasks", "notes", "notifications"}:
            raise ValueError("Unknown table")
        ordering = "name" if table == "aliases" else "created"
        where, args = ("WHERE conversation_id=?", (self.conversation_id,)) if table in {"messages", "documents"} else ("WHERE scope_id=?", (self.scope_id,)) if table in {"memories", "tasks", "notes"} else ("", ())
        if table == "messages" and self.peer_id is not None:
            where += " AND id IN (SELECT message_id FROM message_peers WHERE peer_id=?)"
            args += (self.peer_id,)
        if table == "messages" and for_generation:
            where += " AND NOT EXISTS (SELECT 1 FROM memory_suppressed_sources s WHERE s.id=messages.id)"
        with self.db() as db:
            rows = db.execute(f"SELECT * FROM {table} {where} ORDER BY {ordering} DESC,rowid DESC LIMIT ?", (*args, limit)).fetchall()
        # Windows can assign the same timestamp to consecutive messages. Preserve
        # insertion order for ties, including when choosing the last dialogue turn.
        return [dict(row) for row in reversed(rows)]

    def recent_action_steps(self, request_id: str) -> list[dict]:
        # Keep the original window (including traces) before filtering. Do not
        # materialize or decode the previous turns' large command.trace payloads.
        with self.db() as db:
            rows = db.execute("""
                SELECT kind, status, details FROM actions
                WHERE rowid IN (SELECT rowid FROM actions ORDER BY created DESC, rowid DESC LIMIT 100)
                  AND kind != 'command.trace'
                ORDER BY created, rowid
            """).fetchall()
        steps = []
        for row in rows:
            details = json.loads(row["details"])
            if details.get("request_id") == request_id:
                steps.append({"phase": row["kind"], "status": row["status"], "details": details})
        return steps

    def generation_history(self, limit: int) -> list[dict]:
        return self.list("messages", limit, for_generation=True)

    def history_allowed(self, messages):
        expected = {item["id"]: (item["role"], item["content"]) for item in messages}
        with self.db() as db:
            rows = db.execute("""SELECT m.id,m.role,m.content FROM messages m WHERE m.conversation_id=?
                AND m.id IN (SELECT value FROM json_each(?))
                AND NOT EXISTS (SELECT 1 FROM memory_suppressed_sources s WHERE s.id=m.id)""",
                (self.conversation_id, json.dumps(list(expected)))).fetchall()
        return {row["id"]: (row["role"], row["content"]) for row in rows} == expected

    def add_message(self, role: str, content: str, memory_context: list[dict] | None = None, web_search: dict | None = None, document_context: list[dict] | None = None) -> dict:
        item = dict(id=uuid.uuid4().hex, role=role, content=content, created=now())
        fragments = [DocumentFragment.model_validate(row).model_dump(exclude_defaults=True) for row in document_context or []]
        if len(fragments) > 20 or (fragments and role != "assistant"):
            raise ValueError("Фрагменты документов сохраняются только для ответа, не более 20")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM conversations WHERE id=?", (self.conversation_id,)).fetchone():
                raise ValueError("Чат уже удалён")
            item["conversation_id"] = self.conversation_id
            first = not db.execute("SELECT 1 FROM messages WHERE conversation_id=?", (self.conversation_id,)).fetchone()
            db.execute("INSERT INTO messages (id,role,content,created,conversation_id) VALUES (:id,:role,:content,:created,:conversation_id)", item)
            if self.peer_id:
                db.execute("INSERT INTO message_peers VALUES (?,?)", (item["id"], self.peer_id))
            if fragments:
                db.execute("UPDATE messages SET document_context=? WHERE id=?", (json.dumps(fragments, ensure_ascii=False), item["id"]))
                item["document_context"] = fragments
            db.execute("UPDATE conversations SET updated=?,title=CASE WHEN title='Новый чат' AND ? AND ?='user' THEN ? ELSE title END WHERE id=?", (now(), int(first), role, " ".join(content.split())[:70] or "Новый чат", self.conversation_id))
            for memory in memory_context or []:
                linked = db.execute("INSERT OR IGNORE INTO message_memories SELECT ?,id,revision FROM memories WHERE id=? AND revision=? AND scope_id=?", (item["id"], memory["id"], memory["revision"], self.scope_id))
                if not linked.rowcount:
                    db.execute("INSERT OR IGNORE INTO memory_suppressed_sources VALUES(?)", (item["id"],))
            item["memory_context"] = [dict(row) for row in db.execute("SELECT m.id,m.content,m.revision FROM memories m JOIN message_memories mm ON mm.memory_id=m.id AND mm.revision=m.revision WHERE mm.message_id=?", (item["id"],))]
            if web_search is not None:
                db.execute("INSERT INTO web_searches VALUES (?,?,?,?,?,?)", (item["id"], web_search["query"], web_search["provider"], web_search["checked_at"], json.dumps(web_search["results"], ensure_ascii=False), int(web_search["partial"])))
                item["web_search"] = web_search
        return item

    def messages(self, limit: int = 250, around: str | None = None) -> list[dict]:
        if self.peer_id is not None:
            if around:
                raise ValueError("Просмотр локального контекста недоступен с сопряжённого устройства.")
            return self.list("messages", limit)
        with self.db() as db:
            db.execute("BEGIN")
            if around:
                target = db.execute("SELECT rowid,created FROM messages WHERE id=? AND conversation_id=?", (around, self.conversation_id)).fetchone()
                if target is None:
                    raise ValueError("Сообщение удалено или недоступно в этом чате")
                before = db.execute("SELECT * FROM messages WHERE conversation_id=? AND (created<? OR (created=? AND rowid<=?)) ORDER BY created DESC,rowid DESC LIMIT 41", (self.conversation_id, target["created"], target["created"], target["rowid"])).fetchall()
                after = db.execute("SELECT * FROM messages WHERE conversation_id=? AND (created>? OR (created=? AND rowid>?)) ORDER BY created,rowid LIMIT 40", (self.conversation_id, target["created"], target["created"], target["rowid"])).fetchall()
                items = [dict(row) for row in [*reversed(before), *after]]
            else:
                items = [dict(row) for row in reversed(db.execute("SELECT * FROM messages WHERE conversation_id=? ORDER BY created DESC,rowid DESC LIMIT ?", (self.conversation_id, limit)).fetchall())]
            return self._message_references(db, items)

    def _message_references(self, db, items):
        for item in items:
            fragments = json.loads(item.pop("document_context", "[]"))
            if fragments:
                item["document_context"] = fragments
        if items:
            by_id = {item["id"]: item for item in items}
            for item in items:
                item["memory_context"] = []
            rows = db.execute(f"SELECT mm.message_id,m.id,m.content,m.revision FROM message_memories mm JOIN memories m ON m.id=mm.memory_id AND m.revision=mm.revision WHERE m.scope_id=? AND mm.message_id IN ({','.join('?' for _ in items)})", (self.scope_id, *by_id)).fetchall()
            searches = db.execute(f"SELECT * FROM web_searches WHERE message_id IN ({','.join('?' for _ in items)})", tuple(by_id)).fetchall()
            for row in rows:
                by_id[row["message_id"]]["memory_context"].append({"id": row["id"], "content": row["content"], "revision": row["revision"]})
            for row in searches:
                by_id[row["message_id"]]["web_search"] = {"query": row["query"], "provider": row["provider"], "checked_at": row["checked_at"], "results": json.loads(row["results"]), "partial": bool(row["partial"])}
        return items

    def web_source(self, message_id: str, index: int) -> dict | None:
        with self.db() as db:
            row = db.execute("SELECT w.results FROM web_searches w JOIN messages m ON m.id=w.message_id WHERE w.message_id=? AND m.conversation_id=?", (message_id, self.conversation_id)).fetchone()
        results = json.loads(row[0]) if row else []
        return results[index] if 0 <= index < len(results) else None

    def _write_memory(self, db, content, category, pinned=False, source_message_id=None, item_id=None,
                      *, status=None, expires_at=UNSET, entity=UNSET, expected_revision=None, source_kind=None,
                      new_id=None, created_at=None, updated_at=None):
        self._check_scope(db)
        if source_message_id and not db.execute("SELECT 1 FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE m.id=? AND m.role='user' AND COALESCE(c.project_id,'')=?", (source_message_id, self.scope_id)).fetchone():
            raise ValueError("Источник памяти не принадлежит этому пространству")
        if source_message_id and db.execute("SELECT 1 FROM memory_suppressed_sources WHERE id=?", (source_message_id,)).fetchone():
            raise ValueError("Источник был исключён из памяти. Назовите факт заново.")
        content = content.strip()
        if not 1 <= len(content) <= 1200 or category not in CATEGORIES:
            raise ValueError("Запись памяти должна содержать от 1 до 1200 символов и допустимую категорию")
        previous = db.execute("SELECT * FROM memories WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone() if item_id else None
        if item_id and previous is None:
            raise ValueError("Запись памяти уже удалена")
        if expected_revision is not None and (not previous or expected_revision != previous["revision"]):
            raise ValueError("Запись памяти изменилась. Откройте её заново")
        status = status if status is not None else previous["status"] if previous else "active"
        if status not in memory.STATES:
            raise ValueError("Недопустимый статус записи памяти")
        expires_at = _expiry(expires_at) if expires_at is not UNSET else previous["expires_at"] if previous else None
        if entity is UNSET:
            entity = previous["entity"] if previous else None
        elif entity is not None:
            entity = entity.strip() or None
        if len(entity or "") > 120:
            raise ValueError("Название сущности должно содержать не более 120 символов")
        if memory.contains_secret(content) or memory.contains_secret(entity or ""):
            raise ValueError("Пароли, токены и другие секреты нельзя сохранять в памяти")
        digest = fingerprint(content)
        existing = db.execute("SELECT * FROM memories WHERE fingerprint=? AND id!=? AND scope_id=?", (digest, item_id or "", self.scope_id)).fetchone()
        if existing and (not previous or digest != previous["fingerprint"]):
            if item_id:
                raise ValueError("Такая запись памяти уже существует")
            return _visible_memory(existing)
        timestamp = updated_at or now()
        automatic = int(source_kind == "automatic")
        if automatic:
            source_kind = "candidate"
        if previous:
            own_edit = source_kind is None
            source_message_id = source_message_id or previous["source_message_id"]
            source_kind = source_kind or previous["source_kind"]
            if content == previous["content"] and category == previous["category"]:
                automatic = max(automatic, previous["automatic"])
            elif own_edit and previous["source_kind"] in {"candidate", "explicit"}:
                source_kind = "manual"
                source_message_id = None
            fields = (content, category, status, expires_at, entity, source_message_id, source_kind, automatic)
            original = tuple(previous[name] for name in ("content", "category", "status", "expires_at", "entity", "source_message_id", "source_kind", "automatic"))
            revision = previous["revision"] + int(fields != original)
            db.execute("""UPDATE memories SET content=?,category=?,pinned=?,fingerprint=?,updated=?,revision=?,
                status=?,expires_at=?,entity=?,entity_key=?,source_message_id=?,source_kind=?,automatic=? WHERE id=?""",
                (content, category, int(pinned), digest, timestamp, revision, status, expires_at, entity,
                 normalized(entity) if entity else None, source_message_id, source_kind, automatic, item_id))
        else:
            item_id = new_id or uuid.uuid4().hex
            revision = 1
            source_kind = source_kind or ("explicit" if source_message_id else "manual")
            db.execute("""INSERT INTO memories (id,content,created,category,pinned,source_message_id,updated,fingerprint,scope_id,
                status,expires_at,entity,entity_key,source_kind,automatic) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, content, created_at or timestamp, category, int(pinned), source_message_id, timestamp, digest, self.scope_id,
                 status, expires_at, entity, normalized(entity) if entity else None, source_kind, automatic))
        if not previous or revision != previous["revision"]:
            db.execute("""INSERT INTO memory_revisions
                (id,revision,content,category,status,pinned,expires_at,entity,source_message_id,source_kind,updated,automatic)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (item_id, revision, content, category, status, int(pinned), expires_at, entity, source_message_id, source_kind, timestamp, automatic))
        else:
            db.execute("UPDATE memory_revisions SET pinned=? WHERE id=? AND revision=?", (int(pinned), item_id, revision))
        if not previous or content != previous["content"] or entity != previous["entity"]:
            memory.write_index(db, item_id, content, entity)
        return _visible_memory(db.execute(f"SELECT m.*,({memory.EXPIRED}) AS expired FROM memories m WHERE id=?", (item_id,)).fetchone())

    def _check_scope(self, db):
        if self.scope_id and not db.execute("SELECT 1 FROM projects WHERE id=?", (self.scope_id,)).fetchone():
            raise ValueError("Проект уже удалён")

    def add_memory(self, content: str, category: str | None = None, pinned: bool = False, source_message_id: str | None = None,
                   *, expires_at: str | None = None, entity: str | None = None) -> dict:
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._write_memory(db, content, category or infer_category(content), pinned, source_message_id, expires_at=expires_at, entity=entity)

    def edit_memory(self, item_id: str, content: str, category: str | None, pinned: bool,
                    *, status=None, expires_at=UNSET, entity=UNSET, expected_revision=None) -> dict:
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT category FROM memories WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
            return self._write_memory(db, content, category or (previous[0] if previous else "fact"), pinned, item_id=item_id,
                                      status=status, expires_at=expires_at, entity=entity, expected_revision=expected_revision)

    def memories(self, query: str = "", limit: int = 500, *, status="active", category=None, entity=None) -> list[dict]:
        if status not in memory.STATES | {"all", "expired"}:
            raise ValueError("Недопустимый статус памяти")
        if category is not None and category not in CATEGORIES:
            raise ValueError("Недопустимая категория памяти")
        expression = search_expression(query)
        if query.strip() and not expression:
            return []
        where, values = ["m.scope_id=?"], [self.scope_id]
        if status == "expired":
            where.append(memory.EXPIRED)
        elif status == "active":
            where.append(memory.CURRENT)
        elif status != "all":
            where.append("m.status=?")
            values.append(status)
        if category is not None:
            where.append("m.category=?")
            values.append(category)
        if entity is not None:
            where.append("m.entity_key=?")
            values.append(normalized(entity))
        tables = "memories m"
        order = "m.pinned DESC,m.updated DESC,m.id"
        if expression:
            tables = "memories_fts f JOIN memory_search_ids x ON x.seq=f.rowid JOIN memories m ON m.id=x.id AND m.id=f.id"
            where.append("memories_fts MATCH ?")
            values.append(expression)
            order = "m.pinned DESC,bm25(memories_fts),m.updated DESC,m.id"
        with self.db() as db:
            rows = db.execute(f"SELECT m.*,{SOURCE_TEXT},({memory.EXPIRED}) AS expired FROM {tables} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?", (*values, limit))
            return [_visible_memory(row) for row in rows]

    def memory_revisions(self, item_id: str) -> list[dict]:
        with self.db() as db:
            return [_visible_memory(row) for row in db.execute("""SELECT r.* FROM memory_revisions r
                JOIN memories m ON m.id=r.id WHERE m.scope_id=? AND m.id=? ORDER BY r.revision DESC""", (self.scope_id, item_id))]

    def current_memories(self, selected: list[dict]) -> list[dict]:
        """Recheck ranked results immediately before composing any prompt."""
        wanted = {item["id"]: item for item in selected[:16]}
        if not wanted:
            return []
        with self.db() as db:
            rows = db.execute(f"SELECT m.* FROM json_each(?) j CROSS JOIN memories m ON m.id=j.value "
                              f"WHERE m.scope_id=? AND {memory.CURRENT}", (json.dumps(list(wanted)), self.scope_id))
            admitted = []
            for row in rows:
                snapshot = wanted[row["id"]]
                if (row["revision"] == snapshot["revision"]
                        and all(field not in snapshot or row[field] == snapshot[field] for field in ("content", "category"))
                        and not memory.contains_secret(row["content"])
                        and not memory.contains_secret(row["entity"] or "")):
                    admitted.append(row)
            valid = {row["id"]: _visible_memory(row) for row in filter_project_conflicts(db, self.scope_id, admitted)}
        return [valid[item_id] for item_id in wanted if item_id in valid]

    def link_memories(self, source_id: str, target_id: str, kind: str) -> None:
        if kind not in memory.LINK_KINDS or source_id == target_id:
            raise ValueError("Недопустимая связь памяти")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            count, = db.execute("SELECT count(*) FROM memories WHERE id IN (?,?) AND scope_id=?", (source_id, target_id, self.scope_id)).fetchone()
            if count != 2:
                raise ValueError("Одна из записей памяти удалена или недоступна")
            if db.execute("SELECT 1 FROM memory_links WHERE from_id=? AND to_id=? AND kind=?", (source_id, target_id, kind)).fetchone():
                return
            if db.execute("SELECT count(*) FROM memory_links WHERE from_id=?", (source_id,)).fetchone()[0] >= memory.MAX_LINKS_PER_RECORD:
                raise ValueError("Достигнут предел связей этой записи памяти")
            db.execute("INSERT OR IGNORE INTO memory_links VALUES (?,?,?)", (source_id, target_id, kind))

    def _linked_memories(self, selected: list[dict]) -> list[dict]:
        if not selected:
            return []
        ids = json.dumps([item["id"] for item in selected])
        with self.db() as db:
            rows = db.execute(f"""SELECT m.id,m.revision FROM json_each(?) j
                CROSS JOIN memory_links link ON link.from_id=j.value
                CROSS JOIN memories source ON source.id=j.value CROSS JOIN memories m ON m.id=link.to_id
                WHERE source.scope_id=? AND m.scope_id=? AND {memory.CURRENT}
                AND link.to_id NOT IN (SELECT value FROM json_each(?))
                GROUP BY m.id ORDER BY m.pinned DESC,m.updated DESC,m.id LIMIT 4""", (ids, self.scope_id, self.scope_id, ids))
            return [dict(row) for row in rows]

    def memory_context(self, text: str, budget: int = 1600, ranked: list[dict] | None = None) -> list[dict]:
        if not text.strip():
            return []
        primary = ranked if ranked is not None else self.memories(text, 8)
        candidates = self.current_memories(primary)
        linked = self._linked_memories(candidates)
        if linked:
            candidates.extend(self.current_memories(linked))
        selected, seen, used = [], set(), 2
        for item in candidates:
            cost = len(json.dumps({"id": item["id"], "content": item["content"], "category": item["category"]}, ensure_ascii=False)) + (2 if selected else 0)
            if item["fingerprint"] in seen or used + cost > budget:
                continue
            selected.append(item)
            seen.add(item["fingerprint"])
            used += cost
            if len(selected) == 8:
                break
        return selected

    def suggest_memories(self, source_message_id: str) -> list[dict]:
        if self.peer_id:
            return []
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            source = db.execute("""SELECT m.id,m.content,m.created,m.conversation_id,p.name AS project_name
                FROM messages m JOIN conversations c ON c.id=m.conversation_id LEFT JOIN projects p ON p.id=c.project_id
                WHERE m.id=? AND m.role='user' AND c.id=? AND COALESCE(c.project_id,'')=?
                AND NOT EXISTS (SELECT 1 FROM message_peers WHERE message_id=m.id)
                AND NOT EXISTS (SELECT 1 FROM chat_dialogue d WHERE d.conversation_id=c.id AND json_extract(d.value,'$.memory_suggestions_paused')=1)
                AND NOT EXISTS (SELECT 1 FROM memory_suppressed_sources WHERE id=m.id)""",
                (source_message_id, self.conversation_id, self.scope_id)).fetchone()
            if not source:
                return []
            db.execute(f"DELETE FROM memory_candidates WHERE scope_id=? AND status='pending' AND NOT {memory.CANDIDATE_CURRENT}", (self.scope_id,))
            expires_at = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()
            for candidate in suggestions(source["content"], source["project_name"]):
                digest = fingerprint(candidate["content"])
                if db.execute("SELECT 1 FROM memories WHERE fingerprint=? AND scope_id=?", (digest, self.scope_id)).fetchone():
                    continue
                prior = db.execute("SELECT id,status FROM memory_candidates WHERE scope_id=? AND fingerprint=?", (self.scope_id, digest)).fetchone()
                if prior is not None and prior["status"] != "pending":
                    continue
                if prior is None:
                    if db.execute("SELECT COUNT(*) FROM memory_candidates WHERE status='pending' AND scope_id=?", (self.scope_id,)).fetchone()[0] >= 50:
                        continue
                    candidate_id = uuid.uuid4().hex
                    db.execute("INSERT INTO memory_candidates (id,content,category,fingerprint,source_message_id,created,scope_id,expires_at) VALUES (?,?,?,?,?,?,?,?)",
                               (candidate_id, candidate["content"], candidate["category"], digest, source_message_id, now(), self.scope_id, expires_at))
                else:
                    candidate_id = prior["id"]
                if observe(db, self.scope_id, candidate, digest, source, source["project_name"]):
                    entity = source["project_name"] if candidate["category"] == "project" else None
                    entry = self._write_memory(db, candidate["content"], candidate["category"], source_message_id=source_message_id,
                                               entity=entity, source_kind="automatic")
                    db.execute("UPDATE memory_candidates SET status='accepted',memory_id=?,content='' WHERE id=?", (entry["id"], candidate_id))
                    db.execute("DELETE FROM memory_evidence WHERE scope_id=? AND category=? AND fingerprint=?", (self.scope_id, candidate["category"], digest))
        return self.memory_candidates()

    def memory_candidates(self) -> list[dict]:
        with self.db() as db:
            return [dict(row) for row in db.execute(f"SELECT c.*,m.content AS source_text FROM memory_candidates c JOIN messages m ON m.id=c.source_message_id WHERE c.status='pending' AND c.scope_id=? AND {memory.CANDIDATE_CURRENT} ORDER BY c.created DESC,c.id LIMIT 50", (self.scope_id,))]

    def accept_memory(self, candidate_id: str, content: str, category: str | None, pinned: bool | None = None, replace_id: str | None = None) -> dict:
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute(f"SELECT *,{memory.CANDIDATE_CURRENT} AS current FROM memory_candidates WHERE id=? AND scope_id=?", (candidate_id, self.scope_id)).fetchone()
            if not candidate or candidate["status"] == "dismissed":
                raise ValueError("Предложение уже отклонено или удалено")
            if candidate["status"] == "accepted":
                existing = db.execute("SELECT * FROM memories WHERE id=? AND scope_id=?", (candidate["memory_id"], self.scope_id)).fetchone()
                if not existing:
                    raise ValueError("Принятая запись уже удалена")
                return _visible_memory(existing)
            if not candidate["current"]:
                raise ValueError("Предложение устарело")
            if pinned is None and replace_id:
                previous = db.execute("SELECT pinned FROM memories WHERE id=? AND scope_id=?", (replace_id, self.scope_id)).fetchone()
                pinned = bool(previous[0]) if previous else False
            assigned_category = category or candidate["category"]
            entity = UNSET
            if assigned_category == "project" and self.scope_id:
                name = db.execute("SELECT name FROM projects WHERE id=?", (self.scope_id,)).fetchone()
                if name and memory.project_fact(content, name[0]):
                    entity = name[0]
            item = self._write_memory(db, content, assigned_category, bool(pinned), candidate["source_message_id"], replace_id,
                                      source_kind="candidate", entity=entity)
            db.execute("UPDATE memory_candidates SET status='accepted',memory_id=?,content='' WHERE id=?", (item["id"], candidate_id))
            return item

    def dismiss_memory(self, candidate_id: str):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""DELETE FROM memory_evidence WHERE scope_id=? AND fingerprint IN
                (SELECT fingerprint FROM memory_candidates WHERE scope_id=? AND id=? AND status='pending')""",
                       (self.scope_id, self.scope_id, candidate_id))
            db.execute("UPDATE memory_candidates SET status='dismissed',content='' WHERE id=? AND status='pending' AND scope_id=?", (candidate_id, self.scope_id))

    def pause_memory_suggestions(self):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.peer_id or not db.execute("SELECT 1 FROM conversations WHERE id=? AND COALESCE(project_id,'')=?", (self.conversation_id, self.scope_id)).fetchone():
                raise ValueError("Разговор изменился. Откройте его заново")
            row = db.execute("SELECT value FROM chat_dialogue WHERE conversation_id=?", (self.conversation_id,)).fetchone()
            dialogue = json.loads(row[0]) if row else {}
            dialogue["memory_suggestions_paused"] = True
            db.execute("INSERT OR REPLACE INTO chat_dialogue VALUES (?,?)", (self.conversation_id, json.dumps(dialogue, ensure_ascii=False)))
            db.execute("DELETE FROM memory_evidence WHERE conversation_id=?", (self.conversation_id,))

    def purge_memory_vectors(self):
        try:
            with self.db() as db:
                if db.execute("SELECT 1 FROM memory_vector_purges LIMIT 1").fetchone():
                    db.execute("BEGIN IMMEDIATE")
                    memory.purge_vectors(db, self.root / "semantic.db")
        except sqlite3.Error:
            # A locked cache is never a source of facts. Retry on the next search.
            pass

    def remove_memory(self, item_id: str, *, expected_revision: int | None = None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if expected_revision is not None:
                entry = db.execute("SELECT revision FROM memories WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
                if not entry or entry[0] != expected_revision:
                    raise ValueError("Запись памяти изменилась или уже удалена. Откройте её заново")
            memory.forget(db, self.scope_id, now(), item_id)
        self.purge_memory_vectors()

    def remove(self, table: str, item_id: str, *, expected: dict | None = None, expected_revision: int | None = None):
        if table not in {"memories", "aliases", "documents", "tasks", "notes"}:
            raise ValueError("Unknown table")
        if expected_revision is not None:
            if table != "tasks":
                raise ValueError("Проверка редакции доступна только для задач")
            expected = {**(expected or {}), "revision": expected_revision}
        if table == "memories":
            if expected is not None:
                raise ValueError("Проверка состояния доступна только для задач")
            self.remove_memory(item_id)
            return
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if expected is not None:
                if table != "tasks":
                    raise ValueError("Проверка состояния доступна только для задач")
                self._check_task_snapshot(db, item_id, expected)
            where, value = ("conversation_id", self.conversation_id) if table == "documents" else ("scope_id", self.scope_id) if table in {"tasks", "notes"} else (None, None)
            deleted = db.execute(f"DELETE FROM {table} WHERE id=?" + (f" AND {where}=?" if where else ""), (item_id, value) if where else (item_id,)).rowcount
            if not deleted:
                return
            if table == "tasks":
                db.execute("DELETE FROM notifications WHERE task_id=? AND delivered=0", (item_id,))

    def _check_task_snapshot(self, db, item_id, expected):
        if not db.execute("SELECT 1 FROM conversations WHERE id=? AND COALESCE(project_id,'')=?", (self.conversation_id, self.scope_id)).fetchone():
            raise ValueError("Чат уже удалён или перемещён. Повторите поиск в текущем пространстве.")
        row = db.execute("SELECT * FROM tasks WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
        if not row or any(row[key] != value for key, value in expected.items()):
            raise TaskConflict("Запись изменилась или удалена после выбора. Повторите поиск: ничего не изменено.")

    def audit(self, kind: str, target: str, status: str, details=None):
        with self.db() as db:
            db.execute("INSERT INTO actions (id,kind,target,status,created,details) VALUES (?,?,?,?,?,?)", (uuid.uuid4().hex, kind, target, status, now(), json.dumps(details or {}, ensure_ascii=False)))

    def add_alias(self, name: str, kind: str, target: str, *, replace: bool = True) -> dict:
        item = dict(id=uuid.uuid4().hex, name=name.casefold().strip(), kind=kind, target=target)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not replace:
                key = " ".join(item["name"].replace("ё", "е").split())
                for row in db.execute("SELECT * FROM aliases"):
                    if " ".join(row["name"].casefold().replace("ё", "е").split()) == key:
                        if row["kind"] == kind and os.path.normcase(row["target"]) == os.path.normcase(target):
                            return dict(row)
                        raise ValueError("Название уже используется другой командой. Добавьте приложение под другим именем.")
            db.execute("INSERT INTO aliases VALUES (:id,:name,:kind,:target) ON CONFLICT(name) DO UPDATE SET kind=excluded.kind,target=excluded.target", item)
        return item

    def add_document(self, name: str, content: str) -> dict:
        item = dict(id=uuid.uuid4().hex, name=name, content=content, created=now(), conversation_id=self.conversation_id)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM conversations WHERE id=?", (self.conversation_id,)).fetchone():
                raise ValueError("Чат уже удалён")
            db.execute("INSERT INTO documents (id,name,content,created,conversation_id) VALUES (:id,:name,:content,:created,:conversation_id)", item)
        return item

    def save_note(self, title: str, content: str, item_id: str | None = None) -> dict:
        item = dict(id=item_id or uuid.uuid4().hex, title=title, content=content, created=now())
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._check_scope(db)
            if item_id and not db.execute("SELECT 1 FROM notes WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone():
                raise ValueError("Заметка уже удалена или принадлежит другому проекту")
            db.execute("INSERT INTO notes (id,title,content,created,scope_id) VALUES (:id,:title,:content,:created,:scope_id) ON CONFLICT(id) DO UPDATE SET title=excluded.title,content=excluded.content", {**item, "scope_id": self.scope_id})
        return item

    def save_task(self, title: str, kind: str, due: str | None, done: bool = False, item_id: str | None = None, recurrence: str | None = None, *, check_conversation: bool = False, expected_revision: int | None = None) -> dict:
        item = dict(id=item_id or uuid.uuid4().hex, title=title, kind=kind, due=due, done=int(done), created=now(), recurrence=recurrence)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._check_scope(db)
            if check_conversation and not db.execute("SELECT 1 FROM conversations WHERE id=? AND COALESCE(project_id,'')=?", (self.conversation_id, self.scope_id)).fetchone():
                raise ValueError("Чат перемещён или удалён. Повторите просьбу в текущем пространстве.")
            if item_id and expected_revision is not None:
                self._check_task_snapshot(db, item_id, {"revision": expected_revision})
            if item_id and not db.execute("SELECT 1 FROM tasks WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone():
                raise ValueError("Задача уже удалена или принадлежит другому проекту")
            self._write_task(db, item)
            item = dict(db.execute("SELECT * FROM tasks WHERE id=?", (item["id"],)).fetchone())
        return item

    def _write_task(self, db, item):
        repeats.validate(item.get("recurrence"), item["kind"], item["due"])
        previous = db.execute("SELECT due,recurrence,kind FROM tasks WHERE id=?", (item["id"],)).fetchone()
        if previous and any(previous[key] != item[key] for key in ("due", "recurrence", "kind")):
            db.execute("DELETE FROM notifications WHERE task_id=? AND delivered=0", (item["id"],))
        db.execute(
            "INSERT INTO tasks (id,title,kind,due,done,created,scope_id,recurrence) VALUES (:id,:title,:kind,:due,:done,:created,:scope_id,:recurrence)"
            " ON CONFLICT(id) DO UPDATE SET title=excluded.title,kind=excluded.kind,due=excluded.due,done=excluded.done,"
            "notified=CASE WHEN tasks.due IS excluded.due AND tasks.recurrence IS excluded.recurrence AND tasks.kind=excluded.kind THEN tasks.notified ELSE 0 END,"
            "recurrence=excluded.recurrence,revision=tasks.revision+1",
            {**item, "scope_id": self.scope_id}
        )
        if item["done"]:
            db.execute("UPDATE notifications SET delivered=1 WHERE task_id=?", (item["id"],))

    def note(self, item_id: str) -> dict | None:
        with self.db() as db:
            row = db.execute("SELECT * FROM notes WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
        return dict(row) if row else None

    def task(self, item_id: str) -> dict | None:
        with self.db() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
        return dict(row) if row else None

    def revise_task(self, item_id: str, *, expected: dict | None = None, **changes) -> dict | None:
        if changes.keys() - {"title", "due", "done", "recurrence"}:
            raise ValueError("Недопустимое изменение задачи")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if expected is not None:
                self._check_task_snapshot(db, item_id, expected)
            row = db.execute("SELECT * FROM tasks WHERE id=? AND scope_id=?", (item_id, self.scope_id)).fetchone()
            if not row:
                return None
            item = {**dict(row), **changes}
            self._write_task(db, item)
            return dict(db.execute("SELECT * FROM tasks WHERE id=?", (item_id,)).fetchone())

    def dialogue(self) -> dict:
        with self.db() as db:
            if self.peer_id:
                row = db.execute("SELECT value FROM peer_dialogue WHERE conversation_id=? AND peer_id=?",
                                 (self.conversation_id, self.peer_id)).fetchone()
            else:
                row = db.execute("SELECT value FROM chat_dialogue WHERE conversation_id=?", (self.conversation_id,)).fetchone()
        return json.loads(row[0]) if row else {}

    def save_dialogue(self, value: dict):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM conversations WHERE id=? AND COALESCE(project_id,'')=?", (self.conversation_id, self.scope_id)).fetchone():
                raise ValueError("Чат уже удалён или перемещён")
            encoded = json.dumps(value, ensure_ascii=False)
            if self.peer_id:
                db.execute("INSERT OR REPLACE INTO peer_dialogue VALUES (?,?,?)", (self.conversation_id, self.peer_id, encoded))
            else:
                db.execute("INSERT OR REPLACE INTO chat_dialogue VALUES (?,?)", (self.conversation_id, encoded))

    def queue_due_notifications(self) -> list[dict]:
        pending = []
        with self.db() as db:
            # A cheap read first: most ticks have nothing due and need no write lock.
            current = now()
            if not db.execute("SELECT 1 FROM tasks WHERE done=0 AND notified=0 AND due IS NOT NULL AND due<=? LIMIT 1", (current,)).fetchone() \
                    and not notifications.calendar_due(db, current, quiet.database_active(db, datetime.fromisoformat(current))):
                return pending
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = now()
            for task in db.execute("SELECT * FROM tasks WHERE done=0 AND notified=0 AND due IS NOT NULL AND due<=? ORDER BY due,id LIMIT 1000", (current,)).fetchall():
                # Keep at most one missed alert per series. Its snapshot remains
                # claimable even though the task already shows its NEXT due time.
                if not db.execute("SELECT 1 FROM notifications WHERE task_id=? AND delivered=0", (task["id"],)).fetchone():
                    item = dict(id=uuid.uuid4().hex, task_id=task["id"], title=task["title"], created=current, scheduled_for=task["due"])
                    db.execute("INSERT INTO notifications (id,task_id,title,created,scheduled_for) VALUES (:id,:task_id,:title,:created,:scheduled_for)", item)
                    pending.append(item)
                if task["recurrence"]:
                    rule = repeats.RepeatRule.model_validate_json(task["recurrence"])
                    next_dt = repeats.next_due(datetime.fromisoformat(task["due"]), rule, datetime.fromisoformat(current))
                    db.execute("UPDATE tasks SET due=?,notified=0,revision=revision+1 WHERE id=?", (next_dt.astimezone(timezone.utc).isoformat(), task["id"]))
                else:
                    db.execute("UPDATE tasks SET notified=1 WHERE id=?", (task["id"],))
            pending.extend(notifications.queue_calendar(db, current, quiet.database_active(db, datetime.fromisoformat(current))))
        return pending

    def prune_delivered(self, days: int = 30) -> int:
        """Delivered alerts are history only; keep the queue and backups bounded."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.db() as db:
            removed = db.execute("DELETE FROM notifications WHERE delivered=1 AND created<?", (cutoff,)).rowcount
            return removed + db.execute("DELETE FROM calendar_alerts WHERE delivered=1 AND created<?", (cutoff,)).rowcount

    def pending_notifications(self):
        with self.db() as db:
            db.execute("BEGIN")
            current = now()
            return [] if quiet.database_active(db, datetime.fromisoformat(current)) else notifications.pending(db, current)

    def claim_notification(self, item_id):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = now()
            return None if quiet.database_active(db, datetime.fromisoformat(current)) else notifications.claim(db, item_id, current)

    def acknowledge_notification(self, item_id: str):
        with self.db() as db:
            db.execute("UPDATE notifications SET delivered=1 WHERE id=?", (item_id,))
            db.execute("UPDATE calendar_alerts SET delivered=1 WHERE id=?", (item_id,))
