"""Resumable Action Plan for a local, extractive research task."""

import asyncio
from collections import Counter
from datetime import datetime, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
import uuid

from fastapi import APIRouter, HTTPException, Path as PathParam, Query
from pydantic import BaseModel, ConfigDict, Field

from . import action_plans, documents, mcp_host, tools
from .document_library import Library, search_terms

ID = r"^[a-f0-9]{32}$"
DIGEST = r"^[a-f0-9]{64}$"
STEPS = ("documents.search", "mcp.compare_document_matches", "documents.compose", "notes.create")
TERMINAL = {"completed", "failed", "cancelled"}
LEASE_SECONDS = 30
RUN_SECONDS = 900
MAX_ATTEMPTS = 2


class Goal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=ID)
    topic: str = Field(min_length=2, max_length=160)
    document_ids: list[str] = Field(min_length=2, max_length=5)
    allow_comparison: bool


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    digest: str = Field(pattern=DIGEST)


class Stop(mcp_host.McpFailure):
    pass


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(packed(value).encode("utf-8")).hexdigest()


def source_stamp(row):
    return [row["id"], digest([row["name"], row["scope"], row["content"]])]


class Runtime:
    def __init__(self, *, host=None, clock=time.time):
        self.host = host or mcp_host.call
        self.clock = clock
        self.active = {}
        self.stopping = False

    def stop_active(self):
        self.stopping = True
        for worker in self.active.values():
            worker.cancel()

    def _view(self, row, preview=None):
        status = row["status"]
        if status == "running" and row["lease_until"] <= self.clock():
            status = "ready"
        results = (
            {"matched_documents": len(json.loads(row["hits"]))} if row["hits"] else None,
            {"shared_terms": len(json.loads(row["comparison"])["shared"])} if row["comparison"] else None,
            {"approval_bound": True} if row["done"] >= 3 else None,
            {"note_id": row["id"]} if status == "completed" else None,
        )
        return {
            "id": row["id"], "goal": row["topic"], "status": status, "reason": row["reason"],
            "steps": [
                {"tool": name, "status": "verified" if index < row["done"]
                 else status if index == row["done"] else "pending",
                 "result": results[index], "error": row["reason"] if index == row["done"] else None}
                for index, name in enumerate(STEPS)
            ],
            "preview": preview,
            "note_id": row["id"] if status == "completed" else None,
        }

    @staticmethod
    def _row(db, scoped, run_id):
        row = db.execute("SELECT * FROM research_runs WHERE id=? AND conversation_id=? AND scope_id=?",
                         (run_id, scoped.conversation_id, scoped.scope_id)).fetchone()
        if row is None:
            raise HTTPException(404, "Задача не найдена в этом чате")
        return dict(row)

    def _write(self, db, row, **fields):
        fields["updated"] = self.clock()
        db.execute(f"UPDATE research_runs SET {','.join(key+'=?' for key in fields)} WHERE id=?",
                   (*fields.values(), row["id"]))
        return row | fields

    def _stop(self, db, row, code, status="failed"):
        return self._write(db, row, status=status, reason=code, lease=None, lease_until=0, approval=None)

    def _check_budget(self, row):
        if self.clock() >= row["created"] + RUN_SECONDS:
            raise Stop("time_budget")

    @staticmethod
    def _sources(db, scoped, row):
        expected = json.loads(row["sources"])
        try:
            actual = Library(scoped).selected_in(db, [item[0] for item in expected])
        except ValueError:
            raise Stop("sources_changed") from None
        if [source_stamp(item) for item in actual] != expected:
            raise Stop("sources_changed")
        return actual

    def create(self, scoped, goal):
        topic = " ".join(goal.topic.split())
        if not goal.allow_comparison:
            raise HTTPException(403, "Для этой задачи разрешите локальное сравнение MCP")
        if not search_terms(topic):
            raise ValueError("Укажите тему поиска")
        if any(not re.fullmatch(r"(?:p_)?" + ID[1:], item) for item in goal.document_ids):
            raise ValueError("Недопустимый идентификатор документа")

        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT 1 FROM research_runs WHERE id=?", (goal.id,)).fetchone()
            if existing:
                row = self._row(db, scoped, goal.id)
                if topic != row["topic"] or goal.document_ids != [item[0] for item in json.loads(row["sources"])]:
                    raise HTTPException(409, "Идентификатор уже связан с другой задачей")
                return self._view(row)

            sources = Library(scoped).selected_in(db, goal.document_ids)
            if sum(len(item["content"]) for item in sources) > 500_000:
                raise ValueError("Для сводки выберите документы суммарно до 500 000 символов")
            clock = self.clock()
            count = db.execute("""SELECT count(*) FROM research_runs WHERE conversation_id=? AND created>?
                AND status IN ('ready','running','confirmation')""",
                               (scoped.conversation_id, clock - RUN_SECONDS)).fetchone()[0]
            if count >= 5:
                raise HTTPException(409, "В чате уже пять незавершённых задач")
            db.execute("""INSERT INTO research_runs(id,conversation_id,scope_id,topic,sources,worker,instance,created,updated)
                          VALUES (?,?,?,?,?,?,?,?,?)""",
                       (goal.id, scoped.conversation_id, scoped.scope_id, topic,
                        packed([source_stamp(item) for item in sources]), mcp_host.worker_fingerprint(),
                        uuid.uuid4().hex, clock, clock))
            return self._view(self._row(db, scoped, goal.id))

    @staticmethod
    def _draft(row, sources):
        if row["done"] < 2:
            raise Stop("invalid_checkpoint")
        hits = json.loads(row["hits"])
        comparison = json.loads(row["comparison"])
        by_id = {item["id"]: item for item in sources}
        terms = search_terms(row["topic"])
        counts = Counter(index for item in hits for index in item["terms"])
        shared = ", ".join(terms[index] for index in comparison["shared"])
        matched = "; ".join(f"{terms[index]} ({count}/{len(hits)})" for index, count in sorted(counts.items()))
        lead = f"Совпадения темы по найденным источникам: {matched}."
        if len(hits) == 1:
            lead += " Найден один источник. Сопоставление между документами недоступно."
        elif shared:
            lead += f" Общие совпадения: {shared}."
        excerpts = []
        for index in comparison["order"]:
            hit = hits[index]
            source = by_id[hit["id"]]
            excerpt = source["content"][hit["offset"]:hit["offset"] + hit["length"]].strip()
            excerpts.append(f'{source["name"][:120]} · символ {hit["offset"] + 1}\n«{excerpt}»')
        return {"title": "Сводка · " + row["topic"], "text": "\n\n".join([lead, *excerpts])}

    def _review(self, db, scoped, row):
        self._check_budget(row)
        draft = self._draft(row, self._sources(db, scoped, row))
        key = digest([row["id"], row["instance"], row["conversation_id"], row["scope_id"],
                      row["sources"], row["worker"], draft])
        return draft | {"digest": key}

    def get(self, scoped, run_id):
        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, scoped, run_id)
            if row["status"] in TERMINAL:
                return self._view(row)
            try:
                self._check_budget(row)
                preview = self._review(db, scoped, row) if row["status"] == "confirmation" else None
                if preview and not hmac.compare_digest(preview["digest"], row["approval"]):
                    raise Stop("approval_changed")
            except Stop as stop:
                return self._view(self._stop(db, row, str(stop)))
            return self._view(row, preview)

    def latest(self, scoped):
        with scoped.db() as db:
            row = db.execute("""SELECT id FROM research_runs WHERE conversation_id=? AND scope_id=?
                ORDER BY updated DESC,rowid DESC LIMIT 1""", (scoped.conversation_id, scoped.scope_id)).fetchone()
        return self.get(scoped, row["id"]) if row else None

    def cancel(self, scoped, run_id, *, revoke=False):
        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, scoped, run_id)
            if row["status"] not in TERMINAL:
                row = self._stop(db, row, "permission_revoked" if revoke else "user_cancelled", "cancelled")
        active = self.active.get(run_id)
        if active and row["status"] == "cancelled":
            active.cancel()
        return self._view(row)

    def _owned(self, db, scoped, run_id, lease):
        row = self._row(db, scoped, run_id)
        if row["status"] != "running" or row["lease"] != lease:
            raise Stop("stale_step")
        if row["lease_until"] <= self.clock():
            raise Stop("time_budget")
        self._check_budget(row)
        return row

    def _claim(self, scoped, run_id, lease):
        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, scoped, run_id)
            if row["status"] not in {"ready", "running"} or row["lease_until"] > self.clock():
                return False
            if db.execute("SELECT 1 FROM research_runs WHERE status='running' AND lease_until>?", (self.clock(),)).fetchone():
                raise HTTPException(409, "Дождитесь завершения текущего шага другой задачи")
            self._write(db, row, status="running", lease=lease, lease_until=self.clock() + LEASE_SECONDS)
            return True

    async def advance(self, scoped, run_id):
        if self.stopping:
            raise HTTPException(503, "WileyAI завершает работу")
        lease = uuid.uuid4().hex
        if run_id in self.active or not self._claim(scoped, run_id, lease):
            return self.get(scoped, run_id)
        worker = asyncio.create_task(self._run(scoped, run_id, lease))
        self.active[run_id] = worker
        try:
            await worker
        except asyncio.CancelledError:
            # A user cancellation is already committed to SQLite. If the HTTP
            # handler itself is cancelled, leave completed steps resumable.
            if asyncio.current_task().cancelling():
                raise
        finally:
            self.active.pop(run_id, None)
            with scoped.db() as db:
                db.execute("""UPDATE research_runs SET status='ready',lease=NULL,lease_until=0
                    WHERE id=? AND status='running' AND lease=?""", (run_id, lease))
        return self.get(scoped, run_id)

    async def _run(self, scoped, run_id, lease):
        async def authorize():
            with scoped.db() as db:
                db.execute("BEGIN")
                self._sources(db, scoped, self._owned(db, scoped, run_id, lease))

        try:
            for index in range(len(STEPS) - 1):
                with scoped.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    row = self._owned(db, scoped, run_id, lease)
                    if index < row["done"]:
                        continue
                    if row["attempts"] >= MAX_ATTEMPTS:
                        raise Stop("attempt_budget")
                    sources = self._sources(db, scoped, row)
                    row = self._write(db, row, attempts=row["attempts"] + 1)
                descriptor = tools.AGENT_TOOLS[STEPS[index]]
                if descriptor.effect != "read" or descriptor.confirmation:
                    raise Stop("tool_denied")
                if index == 0:
                    hits = local_search(row["topic"], sources)
                    if not hits:
                        raise Stop("no_matches")
                    result = {"hits": packed(hits)}
                elif index == 1:
                    hits = json.loads(row["hits"])
                    with TemporaryDirectory(prefix="wiley-mcp-") as scratch:
                        comparison = await self.host(mcp_host.TOOL_NAME, {"rows": [hit["terms"] for hit in hits]},
                                                     row["worker"], authorize, Path(scratch))
                    result = {"comparison": packed(comparison)}
                else:
                    result = {}
                with scoped.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    current = self._owned(db, scoped, run_id, lease)
                    self._sources(db, scoped, current)
                    if index == 2:
                        preview = self._review(db, scoped, current)
                        result.update(status="confirmation", approval=preview["digest"], lease=None, lease_until=0)
                    self._write(db, current, done=index + 1, attempts=0, **result)
        except mcp_host.McpFailure as error:
            with scoped.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT * FROM research_runs WHERE id=? AND lease=? AND status='running'",
                                 (run_id, lease)).fetchone()
                if row:
                    self._stop(db, dict(row), str(error))

    def confirm(self, scoped, run_id, approval):
        with scoped.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, scoped, run_id)
            if row["status"] == "completed" and hmac.compare_digest(approval, row["approval"]):
                return self._view(row)
            if row["status"] != "confirmation":
                raise HTTPException(409, "Задача не ожидает подтверждения")
            try:
                preview = self._review(db, scoped, row)
                if not hmac.compare_digest(preview["digest"], row["approval"]):
                    raise Stop("approval_changed")
            except Stop as stop:
                return self._view(self._stop(db, row, str(stop)))
            if not hmac.compare_digest(approval, preview["digest"]):
                raise HTTPException(409, "Подтверждение относится к другой версии сводки")
            descriptor = tools.AGENT_TOOLS[STEPS[-1]]
            if descriptor.effect != "write" or not descriptor.confirmation:
                raise HTTPException(409, "Запись сводки недоступна")
            # The verified Action Plan effect and the receipt commit together.
            # A retry returns this receipt and never recreates a deleted note.
            action_plans.create_note_step(db, scoped.scope_id, row["id"], preview["title"],
                                          preview["text"], datetime.now(timezone.utc).isoformat())
            return self._view(self._write(db, row, status="completed", done=len(STEPS)))


def local_search(topic, sources):
    terms = search_terms(topic)
    found = documents.selected_context(topic, sources, budget=3_000)["sources"]
    hits = {}
    for item in found:
        words = search_terms(item["text"], max_terms=None)
        matches = [index for index, term in enumerate(terms) if any(word.startswith(term) for word in words)]
        if matches and item["document_id"] not in hits:
            hits[item["document_id"]] = {"id": item["document_id"], "offset": item["offset"],
                                         "length": len(item["text"]), "terms": matches}
    return list(hits.values())


def attach(app, store):
    router = APIRouter(prefix="/plans/research")
    runtime = Runtime()
    app.state.research = runtime

    @router.post("")
    def create(goal: Goal, conversation_id: str = Query(max_length=80)):
        return runtime.create(store.for_chat(conversation_id), goal)

    @router.get("")
    def latest(conversation_id: str = Query(max_length=80)):
        return runtime.latest(store.for_chat(conversation_id))

    @router.get("/{run_id}")
    def get(run_id: str = PathParam(pattern=ID), conversation_id: str = Query(max_length=80)):
        return runtime.get(store.for_chat(conversation_id), run_id)

    @router.post("/{run_id}/run")
    async def advance(run_id: str = PathParam(pattern=ID), conversation_id: str = Query(max_length=80)):
        return await runtime.advance(store.for_chat(conversation_id), run_id)

    @router.post("/{run_id}/cancel")
    async def cancel(run_id: str = PathParam(pattern=ID), conversation_id: str = Query(max_length=80)):
        return runtime.cancel(store.for_chat(conversation_id), run_id)

    @router.post("/{run_id}/revoke")
    async def revoke(run_id: str = PathParam(pattern=ID), conversation_id: str = Query(max_length=80)):
        return runtime.cancel(store.for_chat(conversation_id), run_id, revoke=True)

    @router.post("/{run_id}/confirm")
    def confirm(approval: Approval, run_id: str = PathParam(pattern=ID), conversation_id: str = Query(max_length=80)):
        return runtime.confirm(store.for_chat(conversation_id), run_id, approval.digest)

    app.include_router(router)
