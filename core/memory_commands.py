"""Local text commands shared by the Windows chat and voice entry points."""
from dataclasses import dataclass
import re
from time import monotonic

from .memory import contains_secret, normalized
from .memory_automation import project_summary_text


@dataclass(frozen=True)
class Reply:
    text: str
    stage: str | None = None
    changed: bool = False


@dataclass(frozen=True)
class Pending:
    action: str
    deadline: float
    text: str = ""
    source: str = ""
    rows: tuple = ()


class MemoryCommands:
    def __init__(self):
        self.pending = {}

    def offer(self, conversation, action, *, text="", source="", rows=()):
        if len(self.pending) >= 32:
            self.pending.pop(next(iter(self.pending)))
        self.pending[conversation] = Pending(action, monotonic() + 120, text, source, tuple(rows))

    def handle(self, store, text, source, *, paired=False):
        query = normalized(text).rstrip("?")
        request = re.sub(r"^[ву]айли[,! ]+", "", query)
        save = re.fullmatch(r"(?:[ву]айли[,! ]+)?запомни\s*(,\s*что\s+|:\s*)(.+)", text.strip(), re.I)
        forget = re.fullmatch(r"забудь(?:\s*[, :]\s*что\s+|\s+)(.+)", request)
        project = re.fullmatch(r"что ты знаешь о проекте (.{2,100})", request)
        summary = request in {"покажи сводку проекта", "сводка проекта", "расскажи о текущем проекте"}
        negative = re.fullmatch(r"не (?:запоминай|сохраняй|удаляй|забывай)\b.*", request)
        list_request = request in {"что ты обо мне помнишь", "покажи мои предпочтения", "покажи противоречивые воспоминания"}
        archive = request in {"это больше не актуально", "это больше неактуально"}
        known = save or forget or project or summary or negative or list_request or archive or request in {"запомни это", "обнови информацию"}
        if paired:
            return Reply("Эта команда памяти доступна на компьютере WileyAI.") if known else None
        conversation = store.conversation_id
        pending = self.pending.pop(conversation, None)

        if negative:
            if request == "не запоминай этот разговор":
                store.pause_memory_suggestions()
                return Reply("Автоматические предложения памяти для этого разговора выключены.")
            return Reply("Отменено. Память не изменилась.")
        if pending and monotonic() <= pending.deadline:
            if request in {"нет", "отмена", "не надо", "отмени"}:
                return Reply("Отменено. Память не изменилась.")
            if pending.action == "save" and request in {"да", "подтверждаю"}:
                store.add_memory(pending.text, source_message_id=pending.source)
                return Reply("Воспоминание сохранено.", changed=True)
            if pending.action.startswith("choose_") and re.fullmatch(r"[1-5]", request):
                index = int(request) - 1
                if index >= len(pending.rows):
                    self.pending[conversation] = pending
                    return Reply("Такого номера нет. Выберите запись из списка.", "confirm")
                action = pending.action.removeprefix("choose_")
                return self.confirm(store, action, (pending.rows[index],))
            if pending.action in {"delete", "archive"} and request in {"да", "подтверждаю"}:
                row = pending.rows[0]
                if pending.action == "delete":
                    store.remove_memory(row["id"], expected_revision=row["revision"])
                    return Reply("Воспоминание удалено.", changed=True)
                store.edit_memory(row["id"], row["content"], row["category"], bool(row["pinned"]),
                                  status="archived", expected_revision=row["revision"])
                return Reply("Воспоминание перемещено в архив.", changed=True)
            if request in {"да", "подтверждаю"}:
                self.pending[conversation] = pending
                return Reply("Сначала выберите номер записи из списка.", "confirm")

        if save and save.group(1).startswith(":"):
            store.add_memory(save.group(2).strip(), source_message_id=source)
            return Reply("Запомнил. Посмотреть и удалить запись можно в разделе «Память».", changed=True)
        if save or request == "запомни это":
            if save:
                content, origin = save.group(2).strip(), source
            else:
                recent = next((item for item in reversed(store.list("messages", 5)[:-1]) if item["role"] == "user"), None)
                if not recent:
                    return Reply("Назовите факт целиком. Запись не создана.")
                content, origin = recent["content"], recent["id"]
            if not 0 < len(content) <= 1200:
                return Reply("Укажите одно короткое воспоминание. Запись не создана.")
            if contains_secret(content):
                return Reply("Учётные данные в памяти не сохраняются.")
            self.offer(conversation, "save", text=content, source=origin)
            return Reply(f"Подтвердите сохранение: {content}", "confirm")
        if forget or archive:
            target = forget.group(1) if forget else ""
            if target in {"это", "этот факт", "это воспоминание", "воспоминание"}:
                target = ""
            rows = store.memories(target, limit=5)
            if not rows:
                return Reply("Подходящих воспоминаний нет.")
            return self.confirm(store, "archive" if archive else "delete", rows)
        if project or summary:
            return Reply(project_summary_text(store, project.group(1) if project else None))
        if list_request:
            status = "disputed" if "противоречивые" in request else "active"
            category = "preference" if "предпочтения" in request else None
            rows = store.memories(limit=5, status=status, category=category)
            return Reply("\n".join("• " + row["content"] for row in rows) or "Подходящих воспоминаний нет.")
        if request == "обнови информацию":
            return Reply("Назовите факт и новое значение или откройте «Память» и выберите запись.")
        return None

    def confirm(self, store, action, rows):
        if len(rows) == 1:
            self.offer(store.conversation_id, action, rows=rows)
            verb = "перенос в архив" if action == "archive" else "удаление"
            return Reply(f"Подтвердите {verb}: {rows[0]['content']}", "confirm")
        self.offer(store.conversation_id, "choose_" + action, rows=rows)
        choices = "\n".join(f"{index}. {row['content'][:300]}" for index, row in enumerate(rows, 1))
        return Reply("Выберите номер воспоминания:\n" + choices, "confirm")
