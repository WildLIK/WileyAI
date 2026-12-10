"""Local memory policy, scoped project briefs and reversible consolidation."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import memory


EVIDENCE_TTL = 21
PROJECT_LIMIT = 500
CONSOLIDATION_LIMIT = 500


def now():
    return datetime.now(timezone.utc).isoformat()


def policy(store):
    with store.db() as db:
        return [row[0] for row in db.execute("SELECT category FROM memory_auto_policy ORDER BY category")]


def configure(store, categories):
    granted = set(categories)
    if granted - memory.AUTO_CATEGORIES:
        raise ValueError("Указана категория, для которой автосохранение недоступно")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = {row[0] for row in db.execute("SELECT category FROM memory_auto_policy")}
        for category in previous - granted:
            db.execute("DELETE FROM memory_auto_policy WHERE category=?", (category,))
            db.execute("DELETE FROM memory_evidence WHERE category=?", (category,))
        for category in granted - previous:
            db.execute("INSERT INTO memory_auto_policy VALUES (?,?)", (category, now()))
    return sorted(granted)


def observe(db, scope_id, candidate, digest, source, project_name):
    category, content = candidate["category"], candidate["content"]
    if memory.normalized(source["content"]) != memory.normalized(content) or not memory.automatic_eligible(content, category, project_name):
        return False
    granted = db.execute("SELECT granted_at FROM memory_auto_policy WHERE category=?", (category,)).fetchone()
    if not granted:
        return False
    try:
        timestamp = datetime.fromisoformat(now())
        recorded = datetime.fromisoformat(source["created"])
        cutoff = max(timestamp - timedelta(days=EVIDENCE_TTL), datetime.fromisoformat(granted[0]))
        if recorded.utcoffset() is None or cutoff.utcoffset() is None:
            return False
        recorded = recorded.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return False
    if not cutoff <= recorded <= timestamp:
        return False
    db.execute("DELETE FROM memory_evidence WHERE observed_at<?", ((timestamp - timedelta(days=EVIDENCE_TTL)).isoformat(),))
    db.execute("INSERT OR IGNORE INTO memory_evidence VALUES (?,?,?,?,?,?,?)",
               (scope_id, category, digest, recorded.date().isoformat(), source["conversation_id"], source["id"], recorded.isoformat()))
    count = db.execute("""SELECT COUNT(DISTINCT e.conversation_id),COUNT(DISTINCT e.day) FROM memory_evidence e
        JOIN messages m ON m.id=e.source_id JOIN conversations c ON c.id=e.conversation_id
        WHERE e.scope_id=? AND e.category=? AND e.fingerprint=? AND e.observed_at>=? AND e.observed_at<=?
        AND m.role='user' AND m.conversation_id=e.conversation_id AND COALESCE(c.project_id,'')=e.scope_id
        AND NOT EXISTS (SELECT 1 FROM memory_suppressed_sources WHERE id=e.source_id)
        AND NOT EXISTS (SELECT 1 FROM chat_dialogue d WHERE d.conversation_id=e.conversation_id
            AND json_extract(d.value,'$.memory_suggestions_paused')=1)
        AND NOT EXISTS (SELECT 1 FROM message_peers WHERE message_id=e.source_id)""",
        (scope_id, category, digest, cutoff.isoformat(), timestamp.isoformat())).fetchone()
    return count[0] >= 2 and count[1] >= 2


def _project(db, scope_id):
    return db.execute("SELECT id,name FROM projects WHERE id=?", (scope_id,)).fetchone() if scope_id else None


def _check_scope(db, store):
    if not db.execute("SELECT 1 FROM conversations WHERE id=? AND COALESCE(project_id,'')=?",
                      (store.conversation_id, store.scope_id)).fetchone():
        raise ValueError("Разговор перемещён или удалён. Откройте его заново")


def _entry(row):
    return {"id": row["id"], "revision": row["revision"], "content": row["content"], "category": row["category"],
            "updated": row["updated"], "source_kind": "automatic" if row["automatic"] else row["source_kind"],
            "source_message_id": row["source_message_id"], "confidence": "repeated" if row["automatic"] else "confirmed"}


def _structured(row, name):
    fact = memory.project_fact(row["content"], name)
    # Only automatic project records know their name was validated at capture.
    if fact is None and row["automatic"] and row["entity"]:
        fact = memory.project_fact(row["content"], row["entity"])
    return fact


def _project_fields(rows, name):
    sections = {field: [] for field in dict.fromkeys(memory.PROJECT_FIELDS.values())}
    sections["other"] = []
    singleton = defaultdict(list)
    for row in rows:
        if memory.contains_secret(row["content"]) or memory.contains_secret(row["entity"] or ""):
            continue
        fact = _structured(row, name)
        if fact is None:
            if not memory.PROJECT_FACT.fullmatch(row["content"]):
                sections["other"].append(_entry(row) | {"value": row["content"], "platform": ""})
            continue
        item = _entry(row) | {"value": fact["value"], "platform": fact["platform"]}
        if fact["field"] in {"status", "version"}:
            singleton[fact["field"], fact["platform"]].append(item)
        else:
            sections[fact["field"]].append(item)
    conflicts = []
    for (field, platform), items in singleton.items():
        values = {memory.normalized(item["value"]) for item in items}
        if len(values) > 1:
            conflicts.append({"field": field, "platform": platform, "items": items[:8]})
        else:
            sections[field].append(items[0])
    return sections, conflicts


def filter_project_conflicts(db, scope_id, selected_rows):
    """Never advertise a project status/version while scoped records disagree."""
    project_rows = [row for row in selected_rows if row["category"] == "project" and memory.PROJECT_FACT.fullmatch(row["content"])]
    if not project_rows or not scope_id:
        return selected_rows
    project = _project(db, scope_id)
    if not project:
        return [row for row in selected_rows if row["category"] != "project"]
    tagged = {}
    for row in project_rows:
        fact = _structured(row, project["name"])
        if not fact:
            tagged[row["id"]] = None
        elif fact["field"] in {"status", "version"}:
            tagged[row["id"]] = (fact["field"], fact["platform"])
    if not tagged:
        return selected_rows
    rows = db.execute(f"""SELECT m.* FROM memories m WHERE m.scope_id=? AND m.category='project' AND {memory.CURRENT}
        ORDER BY m.id LIMIT ?""", (scope_id, PROJECT_LIMIT + 1)).fetchall()
    if len(rows) > PROJECT_LIMIT:
        return [row for row in selected_rows if row["id"] not in tagged]
    _, conflicts = _project_fields(rows, project["name"])
    disputed = {(row["field"], row["platform"]) for row in conflicts} | {None}
    return [row for row in selected_rows if row["id"] not in tagged or tagged[row["id"]] not in disputed]


def project_summary(store):
    with store.db() as db:
        db.execute("BEGIN")
        _check_scope(db, store)
        project = _project(db, store.scope_id)
        if not project:
            return {"project": None, "sections": {}, "conflicts": [], "tasks": [], "limited": False}
        rows = db.execute(f"""SELECT m.* FROM memories m WHERE m.scope_id=? AND m.category='project' AND {memory.CURRENT}
            ORDER BY m.pinned DESC,m.updated DESC,m.id LIMIT ?""", (store.scope_id, PROJECT_LIMIT + 1)).fetchall()
        tasks = [dict(row) for row in db.execute("""SELECT id,title,kind,due,done FROM tasks WHERE scope_id=?
            ORDER BY done,due IS NULL,due,created DESC LIMIT 20""", (store.scope_id,)) if not memory.contains_secret(row["title"])]
    sections, conflicts = _project_fields(rows[:PROJECT_LIMIT], project["name"])
    limited = len(rows) > PROJECT_LIMIT
    if limited:
        # A partial scan cannot establish that a singleton field has no conflict.
        sections["status"], sections["version"] = [], []
    return {"project": dict(project), "sections": {key: items[:12] for key, items in sections.items()},
            "conflicts": conflicts[:20], "tasks": tasks, "limited": limited}


def project_summary_text(store, expected_name=None):
    summary = project_summary(store)
    project = summary["project"]
    expected_name = expected_name.strip('"«»') if expected_name else ""
    if not project and expected_name and not store.scope_id:
        legacy = [item["content"] for item in store.memories(expected_name, limit=30)
                  if (not memory.contains_secret(item["content"]) and memory.project_fact(item["content"], expected_name))][:5]
        if legacy:
            return "\n".join(["Личные записи о проекте", *legacy])
    if not project or expected_name and memory.normalized(project["name"]) != memory.normalized(expected_name):
        return "Откройте разговор нужного проекта, чтобы увидеть его сводку."
    names = {"goal": "Цели", "technology": "Технологии", "status": "Состояние", "decision": "Решения",
             "version": "Версии", "issue": "Проблемы", "task": "Задачи из памяти", "milestone": "Этапы", "other": "Другие сведения"}
    sections = []
    for field, items in summary["sections"].items():
        if items:
            values = [item["value"][:240] for item in items[:2]]
            sections.append(names[field] + " — " + ", ".join(values))
    open_tasks = [item["title"] for item in summary["tasks"] if not item["done"]][:3]
    if open_tasks:
        sections.append("Открытые задачи — " + ", ".join(open_tasks))
    if summary["conflicts"]:
        sections.append("Есть противоречивые записи. Их можно проверить в разделе «Память».")
    if summary["limited"]:
        sections.append("Показана часть записей. Состояние и версии проверьте в списке памяти.")
    return "\n".join([project["name"], *sections]) if sections else "В этом проекте пока нет актуальных сведений."


def _similar_key(row):
    return (memory.normalized(row["content"]), row["category"], memory.normalized(row["entity"] or ""), row["expires_at"])


def preview_consolidation(store):
    with store.db() as db:
        db.execute("BEGIN")
        _check_scope(db, store)
        rows = db.execute("""SELECT * FROM memories WHERE scope_id=? AND status='active'
            ORDER BY pinned DESC,created,id LIMIT ?""", (store.scope_id, CONSOLIDATION_LIMIT + 1)).fetchall()
        project = _project(db, store.scope_id)
    duplicates, expired, seen = [], [], {}
    timestamp = datetime.fromisoformat(now())
    fresh = []
    for row in rows[:CONSOLIDATION_LIMIT]:
        if memory.contains_secret(row["content"]):
            continue
        if row["expires_at"] is not None and datetime.fromisoformat(row["expires_at"]) <= timestamp:
            expired.append(_entry(row) | {"expires_at": row["expires_at"]})
            continue
        fresh.append(row)
        key = _similar_key(row)
        if key in seen:
            duplicates.append(_entry(row) | {"keep_id": seen[key]["id"], "keep_revision": seen[key]["revision"]})
        else:
            seen[key] = row
    conflicts = []
    if project:
        _, conflicts = _project_fields([row for row in fresh if row["category"] == "project"], project["name"])
    return {"duplicates": duplicates[:30], "expired": expired[:30], "conflicts": conflicts[:20],
            "limited": len(rows) > CONSOLIDATION_LIMIT}


def consolidate(store, item_id, action, revision, keep_id=None, keep_revision=None):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        _check_scope(db, store)
        row = db.execute("SELECT * FROM memories WHERE id=? AND scope_id=? AND status='active'", (item_id, store.scope_id)).fetchone()
        if not row or row["revision"] != revision:
            raise ValueError("Запись изменилась. Откройте проверку памяти ещё раз")
        timestamp = datetime.fromisoformat(now())
        if action in {"archive_duplicate", "mark_disputed"}:
            other = db.execute(f"SELECT m.* FROM memories m WHERE m.id=? AND m.scope_id=? AND {memory.CURRENT}", (keep_id, store.scope_id)).fetchone()
            if not other or other["id"] == item_id or (keep_revision is not None and keep_revision != other["revision"]):
                raise ValueError("Вторая запись изменилась. Ничего не изменено")
        if action == "archive_duplicate":
            if (_similar_key(row) != _similar_key(other)
                    or (-other["pinned"], other["created"], other["id"]) >= (-row["pinned"], row["created"], row["id"])
                    or row["expires_at"] and datetime.fromisoformat(row["expires_at"]) <= timestamp):
                raise ValueError("Подтверждённый дубликат изменился. Ничего не перемещено")
        elif action == "archive_expired":
            if not row["expires_at"] or datetime.fromisoformat(row["expires_at"]) > timestamp:
                raise ValueError("Срок записи ещё не истёк")
        elif action == "mark_disputed":
            project = _project(db, store.scope_id)
            facts = [_structured(item, project["name"]) if project and item["category"] == "project" else None for item in (row, other)]
            if (not all(facts) or facts[0]["field"] not in {"status", "version"}
                    or (facts[0]["field"], facts[0]["platform"]) != (facts[1]["field"], facts[1]["platform"])
                    or memory.normalized(facts[0]["value"]) == memory.normalized(facts[1]["value"])):
                raise ValueError("У записей больше нет проверенного противоречия")
        else:
            raise ValueError("Недопустимое действие консолидации")
        return store._write_memory(db, row["content"], row["category"], bool(row["pinned"]), item_id=item_id,
                                   status="disputed" if action == "mark_disputed" else "archived", expected_revision=revision)


class AutoPolicy(BaseModel):
    categories: list[Literal["preference", "project"]] = Field(max_length=2)


class ConsolidationChoice(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    revision: int = Field(ge=1)
    action: Literal["archive_duplicate", "archive_expired", "mark_disputed"]
    keep_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    keep_revision: int | None = Field(default=None, ge=1)


def install(app, store, paired_peer):
    def scoped(request, conversation_id=None):
        if paired_peer(request):
            raise HTTPException(403, "Эта настройка памяти доступна на компьютере WileyAI")
        return store.for_chat(conversation_id)

    def response(value):
        return JSONResponse(value, headers={"Cache-Control": "no-store"})

    @app.get("/memory-automation")
    def get_policy(request: Request):
        return response({"categories": policy(scoped(request))})

    @app.put("/memory-automation")
    def set_policy(body: AutoPolicy, request: Request):
        return response({"categories": configure(scoped(request), body.categories)})

    @app.get("/memory-project-summary")
    def get_summary(request: Request, conversation_id: str | None = None):
        return response(project_summary(scoped(request, conversation_id)))

    @app.get("/memory-consolidation")
    def get_consolidation(request: Request, conversation_id: str | None = None):
        return response(preview_consolidation(scoped(request, conversation_id)))

    @app.post("/memory-consolidation")
    def apply_consolidation(body: ConsolidationChoice, request: Request, conversation_id: str | None = None):
        if body.action != "archive_expired" and (body.keep_id is None or body.keep_revision is None):
            raise ValueError("Выберите обе редакции записи перед подтверждением")
        return response(consolidate(scoped(request, conversation_id), body.id, body.action, body.revision, body.keep_id, body.keep_revision))
