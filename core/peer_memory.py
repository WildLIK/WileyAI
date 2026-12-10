"""Owner-initiated personal memory exchange on the certificate-pinned mobile gateway."""
from copy import copy
import hashlib
import re
import uuid

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import memory
from .storage import now


CATEGORIES = {"fact", "preference"}
PAGE = 64
TOKEN = r"^[0-9a-f]{32}$"


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    categories: list[str] = Field(max_length=2)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=TOKEN)
    base: str = Field(pattern=r"^(?:[0-9a-f]{32})?$")
    text: str | None = Field(default=None, min_length=1, max_length=400)
    pinned: bool = False


class Exchange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int
    category: str = Field(max_length=20)
    epoch: str = Field(default="", pattern=r"^(?:[0-9a-f]{32})?$")
    cursor: int = Field(default=0, ge=0, le=2**63-1)
    changes: list[Change] = Field(default_factory=list, max_length=64)


def _install(db):
    """Run once, in the same transaction as the first grant. Keep only the latest head per ID."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_memory_grants'").fetchone():
        if not any(row[1] == "epoch" for row in db.execute("PRAGMA table_info(peer_memory_seen)")):
            db.execute("ALTER TABLE peer_memory_seen ADD COLUMN epoch TEXT NOT NULL DEFAULT ''")
            db.execute("""UPDATE peer_memory_seen SET epoch=coalesce((
                SELECT g.epoch FROM peer_memory_grants g WHERE g.peer=peer_memory_seen.peer
                AND g.category=peer_memory_seen.category), '')""")
        return
    db.execute("CREATE TABLE peer_memory_grants(peer TEXT,category TEXT,epoch TEXT NOT NULL,PRIMARY KEY(peer,category))")
    db.execute("""CREATE TABLE peer_memory_heads(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT NOT NULL UNIQUE,
                  head TEXT NOT NULL)""")
    db.execute("CREATE TABLE peer_memory_seen(peer TEXT,category TEXT,id TEXT,epoch TEXT NOT NULL,PRIMARY KEY(peer,category,id))")
    db.execute("""CREATE TABLE peer_memory_receipts(peer TEXT,category TEXT,id TEXT,operation TEXT,head TEXT,
                  PRIMARY KEY(peer,category,id))""")
    for event, ref in (("INSERT", "NEW"), ("UPDATE", "NEW"), ("DELETE", "OLD")):
        db.execute(f"""CREATE TRIGGER peer_memory_{event} AFTER {event} ON memories
            WHEN {ref}.scope_id='' BEGIN
            INSERT OR REPLACE INTO peer_memory_heads(id,head) VALUES({ref}.id,lower(hex(randomblob(16)))); END""")
    db.execute("""INSERT INTO peer_memory_heads(id,head) SELECT id,lower(hex(randomblob(16)))
                  FROM memories WHERE scope_id=''""")


def revoke_all(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_memory_grants'").fetchone():
        db.execute("DELETE FROM peer_memory_grants")
        db.execute("DELETE FROM peer_memory_receipts")


def grants(store, peer):
    with store.db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_memory_grants'").fetchone():
            return []
        return [r[0] for r in db.execute("SELECT category FROM peer_memory_grants WHERE peer=? ORDER BY category", (peer,))]


def unpair(store,peer):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_memory_grants'").fetchone():
            for table in ("peer_memory_grants","peer_memory_seen","peer_memory_receipts"):
                db.execute(f"DELETE FROM {table} WHERE peer=?",(peer,))


def configure(store, peer, categories):
    if not set(categories) <= CATEGORIES or not re.fullmatch(TOKEN, peer):
        raise ValueError("Неподдерживаемая категория или устройство")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _install(db)
        for category in CATEGORIES:
            if category in categories:
                db.execute("INSERT OR IGNORE INTO peer_memory_grants VALUES(?,?,?)", (peer, category, uuid.uuid4().hex))
            else:
                db.execute("DELETE FROM peer_memory_grants WHERE peer=? AND category=?", (peer, category))
                db.execute("DELETE FROM peer_memory_receipts WHERE peer=? AND category=?", (peer, category))


def _visible(row, category):
    return (row is not None and row["scope_id"] == "" and row["category"] == category
            and row["status"] == "active" and row["expires_at"] is None and not row["entity"]
            and 0 < len(row["content"]) <= 400 and not memory.contains_secret(row["content"]))


def _remember_delivery(db, peer, category, item_id, epoch):
    # Keep only IDs previously shared with this pair and category. They may receive
    # a deletion after regrant. Updating a live record requires the current epoch.
    db.execute("""INSERT INTO peer_memory_seen(peer,category,id,epoch) VALUES(?,?,?,?)
        ON CONFLICT(peer,category,id) DO UPDATE SET epoch=excluded.epoch WHERE epoch!=excluded.epoch""",
        (peer, category, item_id, epoch))


def _change(db, store, peer, category, epoch, item):
    # CAS and a new random head on every edit protect against ABA and clock skew.
    # Portable imports use hex UUIDs; never alias legacy IDs in another scope.
    row = db.execute("SELECT * FROM memories WHERE id IN (?,?)", (item.id, str(uuid.UUID(item.id)))).fetchone()
    dead = db.execute("SELECT 1 FROM memory_tombstones WHERE id IN (?,?)", (item.id, str(uuid.UUID(item.id)))).fetchone()
    if dead or (row and (row["id"] != item.id or not _visible(row, category))):
        return "conflict"
    if row:
        head = db.execute("SELECT head FROM peer_memory_heads WHERE id=?", (item.id,)).fetchone()
        seen = db.execute("SELECT 1 FROM peer_memory_seen WHERE peer=? AND category=? AND id=? AND epoch=?",
                          (peer, category, item.id, epoch)).fetchone()
        if not seen or not head or item.base != head[0]:
            return "conflict"
    elif item.base or item.text is None:
        return "conflict"
    if item.text is None:
        memory.forget(db, "", now(), item.id)
    else:
        if not item.text.strip() or item.text != item.text.strip() or memory.contains_secret(item.text):
            raise HTTPException(422, "Недопустимое содержание записи памяти")
        duplicate = db.execute("SELECT 1 FROM memories WHERE scope_id='' AND fingerprint=? AND id!=?",
                               (memory.fingerprint(item.text), item.id)).fetchone()
        if duplicate:
            return "conflict"
        store._write_memory(db, item.text, category, item.pinned, item_id=item.id if row else None,
                            new_id=None if row else item.id, source_kind="imported")
        _remember_delivery(db, peer, category, item.id, epoch)
    return "applied"


def exchange(store, peer, request):
    if request.version != 1:
        raise HTTPException(409, "Версия протокола не поддерживается")
    if len({c.id for c in request.changes}) != len(request.changes):
        raise HTTPException(422, "Повтор идентификатора в пакете")
    store = copy(store)
    store.scope_id = ""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        installed = db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_memory_grants'").fetchone()
        grant = installed and db.execute("SELECT epoch FROM peer_memory_grants WHERE peer=? AND category=?",
                                         (peer, request.category)).fetchone()
        if not grant:
            raise HTTPException(403, "Владелец не разрешил обмен этой категорией")
        _install(db)
        if (request.epoch and request.epoch != grant[0]) or (not request.epoch and (request.cursor or request.changes)):
            raise HTTPException(409, "Разрешение изменилось. Начните новый обмен после проверки данных")
        if request.cursor > db.execute("SELECT coalesce(max(seq),0) FROM peer_memory_heads").fetchone()[0]:
            raise HTTPException(409, "Курсор принадлежит другой версии базы")
        status, heads = {}, {}
        for item in request.changes:
            digest = hashlib.sha256(item.model_dump_json().encode()).hexdigest()
            receipt = db.execute("""SELECT r.head FROM peer_memory_receipts r JOIN peer_memory_heads h
                ON r.id=h.id AND r.head=h.head WHERE r.peer=? AND r.category=? AND r.id=? AND r.operation=?""",
                (peer, request.category, item.id, digest)).fetchone()
            if receipt:
                status[item.id], heads[item.id] = "applied", receipt[0]
                continue
            status[item.id] = _change(db, store, peer, request.category, grant[0], item)
            if status[item.id] == "applied":
                head = db.execute("SELECT head FROM peer_memory_heads WHERE id=?", (item.id,)).fetchone()[0]
                db.execute("INSERT OR REPLACE INTO peer_memory_receipts VALUES(?,?,?,?,?)",
                           (peer, request.category, item.id, digest, head))
                heads[item.id] = head
        page = db.execute("""SELECT h.seq,h.id AS wire_id,h.head,m.*,s.id AS shared,t.id AS dead
            FROM peer_memory_heads h LEFT JOIN memories m ON m.id=h.id
            LEFT JOIN peer_memory_seen s ON s.id=h.id AND s.peer=? AND s.category=?
            LEFT JOIN memory_tombstones t ON t.id=h.id
            WHERE h.seq>? ORDER BY h.seq LIMIT ?""", (peer, request.category, request.cursor, PAGE+1)).fetchall()
        events = []
        for row in page[:PAGE]:
            item_id = row["wire_id"]
            if not re.fullmatch(TOKEN, item_id):
                continue
            if row["id"] and _visible(row, request.category):
                _remember_delivery(db, peer, request.category, item_id, grant[0])
                events.append(dict(id=item_id, head=row["head"], text=row["content"], pinned=bool(row["pinned"])))
            elif row["shared"]:
                events.append(dict(id=item_id, head=row["head"], state="deleted" if row["dead"] else "withdrawn"))
        changed = any(v == "applied" for v in status.values())
        cursor = page[min(len(page),PAGE)-1]["seq"] if page else request.cursor
    if changed:
        store.purge_memory_vectors()
    return dict(version=1, epoch=grant[0], cursor=cursor, more=len(page)>PAGE, events=events, results=status, heads=heads)


def attach(app, gateway, store):
    def paired(peer):
        if not any(d["id"] == peer for d in gateway.devices):
            raise HTTPException(404, "Устройство не сопряжено")

    @app.get("/mobile/devices/{peer}/memory")
    def get_policy(peer: str):
        paired(peer)
        return {"categories": grants(store, peer)}

    @app.put("/mobile/devices/{peer}/memory")
    def set_policy(peer: str, body: Grant):
        paired(peer)
        configure(store, peer, body.categories)
        return {"categories": grants(store, peer)}

    @gateway.app.post("/memory/exchange")
    def transfer(body: Exchange, request: Request):
        peer = request.state.peer_id
        paired(peer)
        return exchange(store, peer, body)

    @gateway.app.exception_handler(RequestValidationError)
    async def invalid_packet(request, failure):
        if request.url.path == "/memory/exchange":
            return JSONResponse({"detail":"Повреждён пакет обмена памятью"},status_code=422)
        return await request_validation_exception_handler(request,failure)
