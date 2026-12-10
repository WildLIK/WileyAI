"""Single-use approval for a private payload and its exact model account."""
from collections import OrderedDict
from contextlib import contextmanager
import hashlib
import hmac
import json
import secrets
import threading
import time
from urllib.parse import urlsplit

from . import chatgpt, memory_privacy, providers
from .private_generation import checked_route, local_processing


class RouteChanged(RuntimeError):
    def __init__(self):
        super().__init__("Подключение модели изменилось. Подтвердите назначение заново.")


class DocumentConsent:
    def __init__(self):
        self.marker = secrets.token_bytes(32)
        self.pending = OrderedDict()
        self.lock = threading.Lock()

    def identity(self, settings, bearer=None):
        if settings.provider == "chatgpt" and settings.chatgpt_connection:
            value = chatgpt.connection(settings.chatgpt_connection).read()
            token = value.get("access_token")
            if not token or not value.get("subject") or (bearer is not None and not hmac.compare_digest(token, bearer)):
                raise ValueError("Проверьте выбранное подключение ChatGPT.")
            label = chatgpt.RESOURCE + "/responses"
            account = value.get("email") or "ChatGPT · " + settings.chatgpt_connection[:8]
            target = ("chatgpt", label, settings.chatgpt_connection, settings.model, value["subject"], value.get("host_id"), value.get("client_id"))
        elif settings.provider == "compatible":
            try:
                url = urlsplit(settings.base_url)
                secure = (url.scheme == "https" and url.hostname and url.username is None and url.password is None
                          and not any(ch in settings.base_url for ch in "\\?#")
                          and not any(ord(ch) < 33 for ch in settings.base_url))
            except ValueError:
                secure = False
            if not secure:
                raise ValueError("Для передачи данных внешней модели нужен HTTPS-адрес без учётных данных в URL.")
            label = settings.base_url + "/" + providers.compatible_path(settings, "chat/completions")
            key = providers.get_key(settings) if bearer is None else bearer
            target = ("compatible", label, settings.model, key)
            tag = hmac.new(self.marker, key.encode(), "sha256").hexdigest()[:8] if key else ""
            account = "Ключ API · " + tag if key else "Подключение без ключа"
        else:
            raise ValueError("Выберите локальную модель WileyAI или явное HTTPS-подключение.")
        return hmac.digest(self.marker, json.dumps(target, ensure_ascii=False).encode(), "sha256"), label, account

    @staticmethod
    def document_ids(rows):
        return tuple((row["id"], row["name"], hashlib.sha256(row["content"].encode()).digest()) for row in rows)

    async def preview(self, settings, scope, rows, root):
        if not settings.llm_enabled or not settings.model:
            raise ValueError("Сначала включите и выберите модель общения.")
        if settings.provider == "ollama":
            if not await memory_privacy.verified_local(settings, root):
                raise ValueError("Для обработки на ПК нужен проверенный локальный Ollama, запущенный WileyAI.")
            return {"location": "local", "model": settings.model}
        identity, destination, account = self.identity(settings)
        ticket = secrets.token_urlsafe(24)
        binding = (identity, scope, self.document_ids(rows), time.monotonic() + 120)
        with self.lock:
            self.pending[ticket] = binding
            while len(self.pending) > 32:
                self.pending.popitem(last=False)
        return {"location": "cloud", "ticket": ticket, "destination": destination, "account": account, "model": settings.model}

    def authorization(self, ticket, settings, scope, rows, current, root):
        if not ticket and settings.provider == "ollama":
            identity = None
        else:
            with self.lock:
                entry = self.pending.pop(ticket, None)
            if not entry or entry[3] < time.monotonic():
                raise ValueError("Подтвердите передачу выбранных данных на внешний сервер модели.")
            identity = self.identity(settings)[0]
            if entry[:3] != (identity, scope, self.document_ids(rows)):
                raise ValueError("Выбранные данные или подключение изменились. Подтвердите передачу заново.")

        def verify(candidate, bearer=None):
            try:
                active = current()
                if not active.llm_enabled:
                    raise RouteChanged()
                if identity is None:
                    if any((value.provider, value.base_url, value.model) != ("ollama", settings.base_url, settings.model)
                           for value in (candidate, active)):
                        raise RouteChanged()
                elif any(not hmac.compare_digest(self.identity(value, key)[0], identity)
                         for value, key in ((candidate, bearer), (active, None))):
                    raise RouteChanged()
            except Exception:
                raise RouteChanged() from None

        @contextmanager
        def processing():
            with checked_route(verify), local_processing(root if identity is None else None):
                yield

        return processing
