"""Executable opening tools shared by direct commands, sources and routines."""
from dataclasses import dataclass
from typing import Literal

from . import commands, action_dispatch


@dataclass(frozen=True)
class OpenTool:
    id: str
    kind: str
    name: str
    scope: str
    setting: str


TOOLS = (
    OpenTool("windows.folder.open", "folder", "Открыть папку", "files.open", "allow_file_open"),
    OpenTool("windows.file.open", "file", "Открыть файл", "files.open", "allow_file_open"),
    OpenTool("windows.app.open", "app", "Открыть приложение", "apps.open", "allow_app_open"),
    OpenTool("browser.open", "url", "Открыть сайт", "web.open", "allow_web_open"),
)
ACCESS_FIELDS = ("allow_file_open", "allow_app_open", "allow_web_open", "allow_audio_control")


@dataclass(frozen=True)
class AgentTool:
    id: str
    scope: str
    effect: Literal["read", "write", "external", "irreversible"]
    confirmation: bool


AGENT_TOOLS = {tool.id: tool for tool in (
    AgentTool("documents.search", "documents.selected", "read", False),
    AgentTool("mcp.compare_document_matches", "mcp.bundled_document_comparison", "read", False),
    AgentTool("documents.compose", "documents.selected", "read", False),
    AgentTool("notes.create", "notes.current_space", "write", True),
    AgentTool("windows.window.activate", "screen.confirmed_window", "write", True),
)}


class ToolDisabled(ValueError):
    pass


class OpenTools:
    def __init__(self, store, scanner=None):
        self.store = store
        self.scanner = scanner

    def catalog(self):
        settings = self.store.settings()
        return [{"id": tool.id, "kind": tool.kind, "name": tool.name, "scope": tool.scope, "enabled": getattr(settings, tool.setting)} for tool in TOOLS]

    def choices(self):
        aliases = self.store.list("aliases", 1000)
        items = [commands.Command(item["kind"], item["target"], item["name"]) for item in aliases]
        items += [commands.Command("folder", target, name) for name, target in commands.folders().items()]
        items += [commands.resolve("запусти " + name, []) for name in commands.APP_NAMES]
        items += [commands.Command("url", target, name) for name, target in commands.SITES.items()]
        if self.scanner:
            for valid in self.scanner.valid_items():
                items.append(commands.Command("app", valid["target"], self.scanner.choice_label(valid)))
        result, seen = [], set()
        for item in items:
            key = (item.kind, item.target, item.label)
            if key not in seen:
                result.append({"kind": item.kind, "target": item.target, "label": item.label})
                seen.add(key)
        return result

    def validate(self, command):
        tool = next((item for item in TOOLS if item.kind == command.kind), None)
        if tool is None:
            raise ValueError("Неизвестный инструмент открытия")
        if not getattr(self.store.settings(), tool.setting):
            raise ToolDisabled(f"Действие «{tool.name}» отключено. Измените доступ в разделе «Команды».")
        commands.validate(command)
        return tool

    def execute(self, command, dry_run=False, on_dispatch=None, request_id=None):
        try:
            self.validate(command)
            if request_id:
                self.store.audit("command.permission", command.label, "allowed", {"request_id": request_id, "tool": command.kind})
                self.store.audit("command.tool", command.label, "called", {"request_id": request_id, "tool": command.kind})
            with action_dispatch.notify_with(on_dispatch):
                result = commands.execute(command, dry_run=dry_run)
        except Exception as error:
            if request_id and isinstance(error, ToolDisabled):
                self.store.audit("command.permission", command.label, "denied", {"request_id": request_id, "tool": command.kind})
            self.store.audit(command.kind, command.target, "error", {"text": str(error), "label": command.label, **({"request_id": request_id} if request_id else {})})
            raise
        evidence = getattr(result, "evidence", None)
        details = evidence or {"text": str(result), "label": command.label}
        self.store.audit(command.kind, command.target, "preview" if dry_run else evidence["status"] if evidence else "dispatched", {**details, **({"request_id": request_id} if request_id else {})})
        return result
