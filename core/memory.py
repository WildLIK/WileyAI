"""Local suggestions and lexical retrieval. These functions never call an LLM."""
import re
import unicodedata
import hashlib
import json
import sqlite3
import uuid
from contextlib import closing


CATEGORIES = {"fact", "preference", "profile", "project", "event", "person_relation"}
AUTO_CATEGORIES = {"preference", "project"}
STATES = {"active", "archived", "disputed"}
LINK_KINDS = {"about", "applies_to", "decision_for", "refers_to", "supersedes"}
MAX_LINKS_PER_RECORD = 32
CURRENT = "m.status='active' AND (m.expires_at IS NULL OR julianday(m.expires_at)>julianday('now'))"
EXPIRED = "m.status='active' AND julianday(m.expires_at)<=julianday('now')"
CANDIDATE_CURRENT = "(expires_at IS NULL OR julianday(expires_at)>julianday('now'))"
STOP_WORDS = set("какой какая какие как что где когда почему зачем это этот эта эти меня мне мой моя мои твой твоя ваши ваш для про или есть буду будет было были чтобы можно нужно надо хочу скажи расскажи помоги пожалуйста ответ ответь ответы вопрос вопросы the and what how this that with from have about".split())
SECRET = re.compile(
    r"\b(?:парол[ьяюе]|пароль\s+от\b|(?:api[ _-]?)?(?:access[ _-]?token|api[ _-]?key)|"
    r"api[ _-]?ключ|токен|секрет|password|token)\s*[:=]\s*\S|"
    r"\bbearer\s+\S|\bsk-[a-z0-9_-]+|\b(?:gh[pousr]_|github_pat_)[a-z0-9_]+|\bAIza[a-z0-9_-]{20,}|"
    r"\beyJ[a-z0-9_-]{9,}\.[a-z0-9_-]{8,}\.[a-z0-9_-]{8,}\b|"
    r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----|https?://[^\s/@]+:[^\s/@]+@",
    re.IGNORECASE,
)
PROJECT_FIELDS = {
    "цель": "goal", "технология": "technology", "состояние": "status", "статус": "status",
    "решение": "decision", "версия": "version", "проблема": "issue", "задача": "task", "этап": "milestone",
}
PROJECT_FACT = re.compile(
    rf"^(?P<label>{'|'.join(PROJECT_FIELDS)})\s+проекта(?:\s+(?P<name>[^:\r\n]+?))?"
    r"(?:\s+для\s+(?P<platform>Windows|Android))?\s*:\s*(?P<value>[^\r\n]{1,450})$", re.IGNORECASE,
)
LEGACY_PROJECT_FACT = re.compile(
    r"^проект\s+(?P<name>[^\r\n]+?)\s+(?:использует|поддерживает)\s+(?P<value>\S[^\r\n]{0,399})$",
    re.IGNORECASE,
)
UNSAFE_ORIGIN = re.compile(
    r"\b(?:если|бы|например|допустим|представь|представим|возможно|наверное|вероятно|кажется|вроде|"
    r"предполож\w*|гипотез\w*|цитир\w*|цитат\w*|сказал[аи]?|написал[аи]?|фильм\w*|роман\w*|персонаж\w*|"
    r"выдум\w*|вымыш\w*|сегодня|вчера|завтра|временно|парол\w*|токен\w*|секрет\w*|api[ _-]?(?:key|ключ)|password|token)\b",
    re.IGNORECASE,
)
SENSITIVE_AUTOMATION = re.compile(
    r"\b(?:паспорт\w*|снилс|инн|диагноз\w*|психотерап\w*|адрес\w*|номер телефона|банковск\w*|сексуаль\w*)\b",
    re.IGNORECASE,
)


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")).strip(" .!\n\t")


def fingerprint(text: str) -> str:
    return hashlib.sha256(normalized(text).encode("utf-8")).hexdigest()


def contains_secret(text: str) -> bool:
    return bool(SECRET.search(unicodedata.normalize("NFKC", text)))


def canonical_identity(value: str) -> str:
    try:
        return uuid.UUID(value).hex
    except (ValueError, AttributeError, TypeError):
        return value


def search_expression(text: str) -> str:
    tokens = re.findall(r"[^\W_]+", normalized(text[:1000]), re.UNICODE)
    terms = []
    for token in tokens:
        if len(token) < 3 or token in STOP_WORDS or token.isdigit():
            continue
        if re.fullmatch(r"[а-я]+", token):
            # Russian prefixes tolerate declension. Latin names remain exact;
            # otherwise e.g. a short product name matches unrelated brands.
            prefix = "ответ" if token.startswith("отвеч") else token[:6]
            expression = f'"{prefix}"*'
        else:
            expression = f'"{token}"'
        if expression not in terms:
            terms.append(expression)
    return " OR ".join(terms[:12])


def infer_category(text: str) -> str:
    value = normalized(text)
    if re.match(r"(?:я )?(?:предпочитаю|люблю|не люблю)|мне (?:удобнее|нравится|не нравится)", value):
        return "preference"
    if re.match(r"я (?:работаю|учусь|занимаюсь)|мой проект", value):
        return "profile"
    return "fact"


def index_text(content: str, entity: str | None) -> str:
    return normalized(entity + " " + content if entity else content)


def project_fact(content: str, project_name: str | None):
    if not project_name:
        return None
    found = PROJECT_FACT.fullmatch(content.strip())
    if found:
        if found["name"] and normalized(found["name"]) != normalized(project_name):
            return None
        value = found["value"].strip()
        return ({"field": PROJECT_FIELDS[found["label"].casefold()], "platform": (found["platform"] or "").casefold(), "value": value}
                if value else None)
    legacy = LEGACY_PROJECT_FACT.fullmatch(content.strip())
    if legacy and normalized(legacy["name"]) == normalized(project_name):
        return {"field": "technology", "platform": "", "value": legacy["value"]}
    direct = re.fullmatch(rf"в проекте {re.escape(project_name)} (?:мы )?(используем|выбрали|решили) (\S[^\r\n]{{0,399}})",
                          content.strip(), re.IGNORECASE)
    if direct:
        return {"field": "decision" if direct[1].casefold() == "решили" else "technology", "platform": "", "value": direct[2]}
    return None


def automatic_eligible(content, category, project_name):
    if len(content) > 240 or SENSITIVE_AUTOMATION.search(content):
        return False
    if category == "project":
        fact = project_fact(content, project_name)
        return bool(fact and fact["field"] in {"goal", "technology", "decision"})
    return category == "preference" and bool(re.match(r"(?:я предпочитаю|мне удобнее)\s+", normalized(content)))


def migrate_automation(db):
    for table in ("memories", "memory_revisions"):
        if "automatic" not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0 CHECK(automatic IN (0,1))")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_auto_policy (
        category TEXT PRIMARY KEY CHECK(category IN ('preference','project')), granted_at TEXT NOT NULL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_evidence (
        scope_id TEXT NOT NULL, category TEXT NOT NULL, fingerprint TEXT NOT NULL, day TEXT NOT NULL,
        conversation_id TEXT NOT NULL, source_id TEXT NOT NULL, observed_at TEXT NOT NULL,
        PRIMARY KEY(scope_id,category,fingerprint,day,conversation_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS memory_evidence_source ON memory_evidence(source_id)")
    db.execute("CREATE INDEX IF NOT EXISTS memory_evidence_age ON memory_evidence(observed_at)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS memory_evidence_source_delete AFTER DELETE ON messages BEGIN
        DELETE FROM memory_evidence WHERE source_id=OLD.id;
    END""")
    db.execute("UPDATE memory_schema SET version=2 WHERE id=1")


def migrate(db):
    """Versioned additive migration. Store holds the write transaction."""
    db.execute("CREATE TABLE IF NOT EXISTS memory_schema (id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL)")
    version = db.execute("SELECT version FROM memory_schema WHERE id=1").fetchone()
    if version:
        if version[0] == 1:
            migrate_automation(db)
        elif version[0] != 2:
            raise ValueError("Эта версия WileyAI не поддерживает схему памяти")
        return
    columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
    for column, definition in {
        "status": "TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','archived','disputed'))",
        "expires_at": "TEXT", "entity": "TEXT", "entity_key": "TEXT",
        "source_kind": "TEXT NOT NULL DEFAULT 'legacy' CHECK(source_kind IN ('legacy','manual','explicit','candidate','imported'))",
    }.items():
        if column not in columns:
            db.execute(f"ALTER TABLE memories ADD COLUMN {column} {definition}")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_revisions (
        id TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0), content TEXT NOT NULL,
        category TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('active','archived','disputed')),
        pinned INTEGER NOT NULL CHECK(pinned IN (0,1)), expires_at TEXT, entity TEXT,
        source_message_id TEXT, source_kind TEXT NOT NULL, updated TEXT NOT NULL,
        PRIMARY KEY(id,revision)
    )""")
    db.execute("CREATE TABLE IF NOT EXISTS memory_tombstones (id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL, scope_id TEXT)")
    if "expires_at" not in {row[1] for row in db.execute("PRAGMA table_info(memory_candidates)")}:
        db.execute("ALTER TABLE memory_candidates ADD COLUMN expires_at TEXT")
    db.execute("CREATE TABLE IF NOT EXISTS memory_suppressed_sources (id TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS memory_vector_purges (hash TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS memory_search_ids (seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE)")
    db.execute("""CREATE TABLE IF NOT EXISTS memory_links (
        from_id TEXT NOT NULL, to_id TEXT NOT NULL CHECK(from_id<>to_id), kind TEXT NOT NULL,
        PRIMARY KEY(from_id,to_id,kind)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS memory_target_links ON memory_links(to_id)")
    db.execute("CREATE INDEX IF NOT EXISTS memories_scope_status ON memories(scope_id,status,category,entity_key,pinned,updated)")
    rows = db.execute("SELECT * FROM memories")
    allowed = (row for row in rows if not contains_secret(row["content"]) and not contains_secret(row["entity"] or ""))
    for row in allowed:
        db.execute("INSERT OR IGNORE INTO memory_revisions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (row["id"], row["revision"], row["content"], row["category"], row["status"], row["pinned"],
                    row["expires_at"], row["entity"], row["source_message_id"], row["source_kind"], row["updated"] or row["created"]))
    rebuild_index(db)
    db.execute("INSERT INTO memory_schema VALUES (1,1)")
    migrate_automation(db)


def write_index(db, item_id, content, entity):
    db.execute("INSERT OR IGNORE INTO memory_search_ids(id) VALUES (?)", (item_id,))
    row_id = db.execute("SELECT seq FROM memory_search_ids WHERE id=?", (item_id,)).fetchone()[0]
    db.execute("DELETE FROM memories_fts WHERE rowid=?", (row_id,))
    if not contains_secret(content) and not contains_secret(entity or ""):
        db.execute("INSERT INTO memories_fts(rowid,id,text) VALUES (?,?,?)", (row_id, item_id, index_text(content, entity)))


def rebuild_index(db):
    db.execute("DELETE FROM memories_fts")
    db.execute("DELETE FROM memory_search_ids")
    db.execute("INSERT INTO memory_search_ids(id) SELECT id FROM memories ORDER BY rowid")
    rows = db.execute("SELECT x.seq,m.id,m.content,m.entity FROM memory_search_ids x JOIN memories m ON m.id=x.id")
    db.executemany("INSERT INTO memories_fts(rowid,id,text) VALUES (?,?,?)", (
        (row["seq"], row["id"], index_text(row["content"], row["entity"])) for row in rows
        if not contains_secret(row["content"]) and not contains_secret(row["entity"] or "")
    ))


def forget(db, scope_id, deleted_at, item_id=None):
    """Forget only live rows in this scope and retain a content-free receipt."""
    predicate = "scope_id=?" if item_id is None else "scope_id=? AND id=?"
    args = (scope_id,) if item_id is None else (scope_id, item_id)
    ids = f"SELECT id FROM memories WHERE {predicate}"
    sources = set()

    def suppress(query, values):
        rows = db.execute("INSERT OR IGNORE INTO memory_suppressed_sources " + query + " RETURNING id", values)
        sources.update(row[0] for row in rows)

    db.execute(f"INSERT OR IGNORE INTO memory_tombstones SELECT id,?,scope_id FROM memories WHERE {predicate}", (deleted_at, *args))
    suppress(f"SELECT source_message_id FROM memory_revisions WHERE id IN ({ids}) AND source_message_id IS NOT NULL", args)
    suppress(f"SELECT message_id FROM message_memories WHERE memory_id IN ({ids})", args)
    if item_id is not None:
        historical = [fingerprint(row[0]) for row in db.execute(f"SELECT content FROM memory_revisions WHERE id IN ({ids})", args)]
        for digest in set(historical):
            suppress("SELECT source_message_id FROM memory_candidates WHERE scope_id=? AND fingerprint=?", (scope_id, digest))
            db.execute("DELETE FROM memory_candidates WHERE scope_id=? AND fingerprint=?", (scope_id, digest))
            suppress("SELECT source_id FROM memory_evidence WHERE scope_id=? AND fingerprint=?", (scope_id, digest))
            db.execute("DELETE FROM memory_evidence WHERE scope_id=? AND fingerprint=?", (scope_id, digest))
    else:
        suppress("SELECT source_id FROM memory_evidence WHERE scope_id=?", (scope_id,))
        db.execute("DELETE FROM memory_evidence WHERE scope_id=?", (scope_id,))
    suppress(f"""SELECT source_message_id FROM memory_candidates WHERE memory_id IN ({ids})
        OR (scope_id=? AND fingerprint IN (SELECT fingerprint FROM memories WHERE {predicate}))""", (*args, scope_id, *args))
    # Later replies in those chats may quote earlier replies without a direct memory reference.
    # Keep the transcript visible, excluding existing dependent answers from future prompts.
    if sources:
        db.execute("""WITH affected AS (
              SELECT conversation_id, MIN(rowid) AS start FROM messages
              WHERE id IN (SELECT value FROM json_each(?)) GROUP BY conversation_id)
            INSERT OR IGNORE INTO memory_suppressed_sources
            SELECT m.id FROM messages m JOIN affected a ON m.conversation_id=a.conversation_id
            WHERE m.role='assistant' AND m.rowid>=a.start""", (json.dumps(list(sources)),))
    retired = db.execute(f"SELECT content FROM memory_revisions WHERE id IN ({ids})", args)
    db.executemany("INSERT OR IGNORE INTO memory_vector_purges VALUES (?)", (
        (hashlib.sha256(row[0].encode("utf-8")).hexdigest(),) for row in retired
    ))
    db.execute(f"DELETE FROM memory_candidates WHERE memory_id IN ({ids}) OR (scope_id=? AND fingerprint IN (SELECT fingerprint FROM memories WHERE {predicate}))", (*args, scope_id, *args))
    db.execute(f"DELETE FROM memory_links WHERE from_id IN ({ids}) OR to_id IN ({ids})", (*args, *args))
    db.execute(f"DELETE FROM memories_fts WHERE rowid IN (SELECT seq FROM memory_search_ids WHERE id IN ({ids}))", args)
    for table, field in (("message_memories", "memory_id"), ("memory_revisions", "id"), ("memory_search_ids", "id")):
        db.execute(f"DELETE FROM {table} WHERE {field} IN ({ids})", args)
    db.execute(f"DELETE FROM memories WHERE {predicate}", args)


def purge_vectors(db, path):
    """Apply queued deletes before ranking or writing any cache batch."""
    pending = db.execute("SELECT hash FROM memory_vector_purges").fetchall()
    if not pending:
        return
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=1)) as cache, cache:
            if cache.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='vectors'").fetchone():
                cache.executemany("DELETE FROM vectors WHERE hash=?", pending)
    db.execute("DELETE FROM memory_vector_purges")


def suggestions(text: str, project_name: str | None = None) -> list[dict]:
    # Only direct first-person statements. Documents, assistant output, examples and
    # quoted statements are never mined. Credentials are not useful suggestions.
    if len(text) > 1500 or any(mark in text for mark in ('"', '«', '»', '“', '”', '`')):
        return []
    if contains_secret(text) or UNSAFE_ORIGIN.search(text) or re.search(r"(?m)^\s*>|https?://", text, re.I):
        return []
    result = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text.strip()):
        content = sentence.strip(" .!\t")
        if "?" in content or not 8 <= len(content) <= 500:
            continue
        value = normalized(content)
        if project_fact(content, project_name):
            result.append({"content": content, "category": "project"})
        elif re.match(r"(?:я (?:предпочитаю|люблю|не люблю|обычно|работаю|учусь|занимаюсь)|мне (?:удобнее|нравится|не нравится)|мой проект называется)\s+\S", value):
            result.append({"content": content, "category": infer_category(content)})
    return result[:3]
