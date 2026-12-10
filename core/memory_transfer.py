"""Password-protected, scoped memory-only packages shared by Windows and Android."""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
import threading
import time
import unicodedata
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import memory
from .storage import now

FORMAT = "wileyai-memory"
VERSION = 1
AAD = b"wileyai-memory:1"
ITERATIONS = 600_000
MAX_ENVELOPE_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 1000
MAX_TIMESTAMP = 253402300799999  # 9999-12-31T23:59:59.999Z
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
PORTABLE_CATEGORIES = memory.CATEGORIES - {"profile"}
RECORD_FIELDS = {"id", "text", "category", "created_at", "updated_at", "priority"}


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Повторяющееся поле в пакете памяти")
        obj[key] = value
    return obj


def _json(raw):
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, RecursionError, ValueError):
        raise ValueError("Не удалось прочитать пакет памяти") from None


def _key(password, salt):
    if not isinstance(password, str) or len(password) > 1024:
        raise ValueError("Нужен пароль от 8 символов и не более 1024 байт UTF-8")
    normalized = unicodedata.normalize("NFKC", password)
    data = normalized.encode("utf-8")
    if len(normalized) < 8 or len(data) > 1024:
        raise ValueError("Нужен пароль от 8 символов и не более 1024 байт UTF-8")
    return hashlib.pbkdf2_hmac("sha256", data, salt, ITERATIONS, dklen=32)


def _uuid(value):
    try:
        return uuid.UUID(value)
    except (AttributeError, TypeError, ValueError):
        return None


def _check_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"records", "deleted"}:
        raise ValueError("Неверная структура пакета памяти")
    records, deleted = payload["records"], payload["deleted"]
    if not isinstance(records, list) or not isinstance(deleted, list) or len(records) + len(deleted) > MAX_ITEMS:
        raise ValueError("Пакет должен содержать не более 1000 записей и отметок удаления")
    identifiers = set()

    def check_id(value):
        parsed = _uuid(value)
        if parsed is None or value != str(parsed) or value in identifiers:
            raise ValueError("Неверный или повторный идентификатор памяти")
        identifiers.add(value)

    for row in records:
        if not isinstance(row, dict) or set(row) != RECORD_FIELDS:
            raise ValueError("Недопустимые поля записи памяти")
        check_id(row["id"])
        text, category = row["text"], row["category"]
        if (not isinstance(text, str) or not 1 <= len(text) <= 400 or not text.strip()
                or not isinstance(category, str) or category not in PORTABLE_CATEGORIES):
            raise ValueError("Текст или категория не подходят для переносимого пакета")
        if memory.contains_secret(text):
            raise ValueError("Секреты нельзя переносить в пакете памяти")
        if any(type(row[name]) is not int for name in ("created_at", "updated_at", "priority")) or not (
                0 <= row["created_at"] <= row["updated_at"] <= MAX_TIMESTAMP and row["priority"] in {0, 1}):
            raise ValueError("Неверный срок или приоритет записи памяти")
    for item in deleted:
        check_id(item)
    return payload


def _base64(value):
    return base64.b64encode(value).decode("ascii")


def _bytes(value):
    if not isinstance(value, str):
        raise ValueError("Неверный формат зашифрованного пакета")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, UnicodeError):
        raise ValueError("Неверный формат зашифрованного пакета") from None
    if _base64(raw) != value:
        raise ValueError("Неверный формат зашифрованного пакета")
    return raw


def encrypt(payload, password):
    clear = _encoded(_check_payload(payload))
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_key(password, salt)).encrypt(nonce, clear, AAD)
    envelope = _encoded({"format": FORMAT, "version": VERSION, "salt": _base64(salt),
                         "nonce": _base64(nonce), "ciphertext": _base64(ciphertext)})
    if len(envelope) > MAX_ENVELOPE_BYTES:
        raise ValueError("Зашифрованный пакет превышает 4 МиБ")
    return envelope


def decrypt(blob, password):
    if not isinstance(blob, bytes) or len(blob) > MAX_ENVELOPE_BYTES:
        raise ValueError("Зашифрованный пакет превышает 4 МиБ")
    envelope = _json(blob)
    if not isinstance(envelope, dict) or set(envelope) != {"format", "version", "salt", "nonce", "ciphertext"}:
        raise ValueError("Неверный формат зашифрованного пакета")
    if envelope["format"] != FORMAT or type(envelope["version"]) is not int or envelope["version"] != VERSION:
        raise ValueError("Версия пакета памяти не поддерживается")
    salt, nonce, ciphertext = (_bytes(envelope[name]) for name in ("salt", "nonce", "ciphertext"))
    if len(salt) != 16 or len(nonce) != 12 or len(ciphertext) < 16:
        raise ValueError("Неверный формат зашифрованного пакета")
    try:
        clear = AESGCM(_key(password, salt)).decrypt(nonce, ciphertext, AAD)
    except InvalidTag:
        raise ValueError("Неверный пароль или пакет памяти повреждён") from None
    return _check_payload(_json(clear))


def _timestamp_ms(value):
    elapsed = datetime.fromisoformat(value) - EPOCH
    return (elapsed.days * 86400 + elapsed.seconds) * 1000 + elapsed.microseconds // 1000


def _iso_ms(value):
    return (EPOCH + timedelta(milliseconds=value)).isoformat()


def _prepare(db, scope_id, payload):
    """Classify a bounded set of IDs and detect edits between preview and commit."""
    records, deleted = payload["records"], payload["deleted"]
    wanted = [row["id"] for row in records] + deleted
    variants = json.dumps(wanted + [value.replace("-", "") for value in wanted])
    rows = db.execute("""SELECT id,scope_id,content,category,status,expires_at,entity,pinned,revision,updated FROM memories
                         WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id""", (variants,)).fetchall()
    tombstones = db.execute("SELECT id,scope_id,deleted_at FROM memory_tombstones WHERE id IN (SELECT value FROM json_each(?)) ORDER BY id", (variants,)).fetchall()
    found = {}
    for row in rows:
        found.setdefault(str(_uuid(row["id"])), []).append(row)
    blocked = {str(_uuid(row["id"])) for row in tombstones}
    fingerprints = {row[1] for row in db.execute("""SELECT id,fingerprint FROM memories WHERE scope_id=?
        AND fingerprint IN (SELECT value FROM json_each(?))""", (scope_id, json.dumps([memory.fingerprint(row["text"]) for row in records])))}
    duplicates = fingerprints.copy()
    additions, deletions, new_tombstones = [], [], []
    info = {"records": len(records), "tombstones": len(deleted), "duplicates": 0, "conflicts": 0, "blocked": 0}
    for row in records:
        item_id = row["id"]
        digest = memory.fingerprint(row["text"])
        existing = found.get(item_id, [])
        if item_id in blocked:
            info["blocked"] += 1
        elif existing:
            current = existing[0]
            duplicate = (len(existing) == 1 and current["scope_id"] == scope_id and current["status"] == "active"
                         and current["expires_at"] is None and current["content"] == row["text"].strip()
                         and current["category"] == row["category"] and current["pinned"] == row["priority"])
            info["duplicates" if duplicate else "conflicts"] += 1
        elif digest in duplicates:
            info["duplicates"] += 1
        else:
            additions.append(row)
            duplicates.add(digest)
    for item_id in deleted:
        existing = found.get(item_id, [])
        if existing and (len(existing) != 1 or existing[0]["scope_id"] != scope_id):
            info["conflicts"] += 1
        elif existing:
            deletions.append(existing[0]["id"])
        elif item_id in blocked:
            info["duplicates"] += 1
        else:
            new_tombstones.append(item_id.replace("-", ""))
    info.update(additions=len(additions), deletions=len(deletions), new_tombstones=len(new_tombstones))
    stamp = hashlib.sha256(_encoded([list(map(list, rows)), list(map(list, tombstones)), sorted(fingerprints)])).digest()
    return info, stamp, additions, deletions, new_tombstones


class MemoryTransfer:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = None

    @staticmethod
    def export(scoped, password, categories=None):
        if categories is None:
            chosen = PORTABLE_CATEGORIES
        elif not isinstance(categories, (list, tuple)) or any(not isinstance(item, str) or item not in PORTABLE_CATEGORIES for item in categories):
            raise ValueError("Недопустимый список категорий для переноса памяти")
        else:
            chosen = frozenset(categories)
        records, deleted, skipped = [], [], 0
        with scoped.db() as db:
            db.execute("BEGIN")
            scoped._check_scope(db)
            for row in db.execute("SELECT * FROM memories WHERE scope_id=? ORDER BY id", (scoped.scope_id,)):
                portable_id = _uuid(row["id"])
                compatible = (portable_id and row["status"] == "active" and row["expires_at"] is None
                              and row["category"] in chosen and 1 <= len(row["content"]) <= 400
                              and not memory.contains_secret(row["content"]))
                if not compatible:
                    skipped += 1
                    continue
                records.append({"id": str(portable_id), "text": row["content"], "category": row["category"],
                                "created_at": _timestamp_ms(row["created"]), "updated_at": _timestamp_ms(row["updated"] or row["created"]),
                                "priority": row["pinned"]})
                if len(records) > MAX_ITEMS:
                    raise ValueError("Выберите меньше категорий. Пакет памяти ограничен 1000 записями")
            # Tombstones have no category. Omit them from a category-limited package.
            if categories is None:
                for row in db.execute("SELECT id FROM memory_tombstones WHERE scope_id=? ORDER BY id", (scoped.scope_id,)):
                    if portable_id := _uuid(row["id"]):
                        deleted.append(str(portable_id))
                    else:
                        skipped += 1
                    if len(records) + len(deleted) > MAX_ITEMS:
                        raise ValueError("Пакет памяти ограничен 1000 записями и отметками удаления")
        payload = {"records": records, "deleted": deleted}
        return encrypt(payload, password), {"records": len(records), "deleted": len(deleted), "skipped": skipped}

    def preview(self, scoped, blob, password):
        payload = decrypt(blob, password)
        with scoped.db() as db:
            db.execute("BEGIN")
            scoped._check_scope(db)
            info, stamp, *_ = _prepare(db, scoped.scope_id, payload)
        ticket = uuid.uuid4().hex
        with self.lock:
            self.pending = (ticket, time.monotonic() + 300, scoped.path.resolve(), scoped.scope_id, stamp, payload)
        return info | {"ticket": ticket}

    def apply(self, scoped, ticket, *, apply_deletions=False):
        with self.lock:
            pending = self.pending
            if pending and pending[1] < time.monotonic():
                self.pending = pending = None
            if not pending or pending[0] != ticket:
                raise ValueError("Предпросмотр устарел. Проверьте пакет заново")
            if (scoped.path.resolve(), scoped.scope_id) != pending[2:4]:
                raise ValueError("Предпросмотр открыт в другом пространстве памяти")
            self.pending = None
        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            scoped._check_scope(db)
            info, actual, additions, deletions, new_tombstones = _prepare(db, scoped.scope_id, pending[5])
            if actual != pending[4]:
                raise ValueError("Записи изменились после предпросмотра. Проверьте пакет заново")
            timestamp = now()
            if apply_deletions:
                for item_id in deletions:
                    memory.forget(db, scoped.scope_id, timestamp, item_id)
            db.executemany("INSERT INTO memory_tombstones VALUES (?,?,?)",
                           [(item_id, timestamp, scoped.scope_id) for item_id in new_tombstones])
            for row in additions:
                scoped._write_memory(db, row["text"], row["category"], bool(row["priority"]), source_kind="imported",
                                     new_id=row["id"].replace("-", ""), created_at=_iso_ms(row["created_at"]),
                                     updated_at=_iso_ms(row["updated_at"]))
        if apply_deletions and deletions:
            scoped.purge_memory_vectors()
        return info | {"added": len(additions), "deleted": len(deletions) if apply_deletions else 0,
                       "saved_tombstones": len(new_tombstones)}

    def cancel(self, ticket):
        with self.lock:
            if self.pending and self.pending[0] == ticket:
                self.pending = None
