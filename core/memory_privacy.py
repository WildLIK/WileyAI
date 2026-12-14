"""Boundary for sending memory-derived data to a model process."""
import asyncio
from collections import OrderedDict
import hashlib
import hmac
import json
import os
import secrets
from urllib.parse import urlsplit

import httpx
import psutil

from . import providers
from .memory import contains_secret
from .ollama_status import executable_kind
from .provider_groups import GroupedSettings


def destination(settings):
    """The grant is for a specific HTTPS endpoint/model, never an address prefix."""
    try:
        url = urlsplit(settings.base_url)
        if (isinstance(settings, GroupedSettings) or settings.provider == "chatgpt" or url.scheme != "https" or not url.hostname
                or url.username or url.password or url.query or url.fragment
                or "\\" in settings.base_url or any(ord(char) < 33 for char in settings.base_url)):
            return ""
        key = (settings.provider, settings.base_url, settings.model, settings.chatgpt_connection)
        return "\n".join(key)
    except ValueError:
        return ""


def _credential_identity(marker, settings, bearer=None):
    target = destination(settings)
    if not target:
        return None
    try:
        key = providers.get_key(settings) if bearer is None else bearer
    except Exception:
        return None
    if not isinstance(key, str):
        return None
    message = json.dumps([target, key], ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hmac.digest(marker, message, hashlib.sha256)


class MemoryGrants:
    """Local account-bound permissions survive restarts. Backup tables exclude this key."""

    def __init__(self, store):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS memory_grant_secret (
                id INTEGER PRIMARY KEY CHECK(id=1), material BLOB NOT NULL CHECK(length(material)=32))""")
            row = db.execute("SELECT material FROM memory_grant_secret WHERE id=1").fetchone()
            if row and isinstance(row[0], bytes) and len(row[0]) == 32:
                self._marker = row[0]
            else:
                self._marker = secrets.token_bytes(32)
                db.execute("INSERT OR REPLACE INTO memory_grant_secret VALUES(1, ?)", (self._marker,))

    def binding(self, settings, bearer=None):
        digest = _credential_identity(self._marker, settings, bearer)
        return "v1:" + digest.hex() if digest is not None else ""

    def allowed_categories(self, source, current, bearer=None):
        if not current.memory_share_categories or not current.memory_share_destination.startswith("v1:"):
            return frozenset()
        target = destination(source)
        if not target or target != destination(current):
            return frozenset()
        binding = self.binding(source, bearer)
        if not binding or not hmac.compare_digest(binding.encode(), current.memory_share_destination.encode()):
            return frozenset()
        return frozenset(current.memory_share_categories)


class RemoteHistory:
    """Only reuse contiguous, proven remote turns of this process and account."""

    def __init__(self, grants):
        self.grants = grants
        self.marker = secrets.token_bytes(32)
        self.turns = OrderedDict()

    def credential_identity(self, settings, bearer=None):
        return _credential_identity(self.marker, settings, bearer)

    def identity(self, settings):
        return self.credential_identity(settings) if settings.provider == "compatible" else None

    def message_fingerprint(self, message):
        value = json.dumps([message["id"], message["role"], message["content"]], ensure_ascii=False)
        return hmac.digest(self.marker, value.encode("utf-8"), hashlib.sha256)

    def turn_identity(self, user, reply, identity):
        return (identity, self.message_fingerprint(user), self.message_fingerprint(reply))

    def send_check(self, scoped, identity, memories, messages):
        """Bind the final outbound bytes to the grant and credential used to prepare them."""
        def verify(source, bearer=None):
            current = scoped.settings()
            if (identity is None or not current.llm_enabled
                    or self.credential_identity(source, bearer) != identity
                    or self.credential_identity(current) != identity):
                raise ValueError("Подключение изменилось. Повторите запрос с выбранной моделью.")
            if memories and (not {m["category"] for m in memories} <= self.grants.allowed_categories(source, current, bearer)
                    or len(scoped.current_memories(memories)) != len(memories)):
                raise ValueError("Память или разрешение изменились. Подготовьте запрос заново.")
            if messages and not scoped.history_allowed(messages):
                raise ValueError("История для запроса изменилась. Повторите запрос.")
        return verify

    def select(self, prior, identity):
        if identity is None:
            return []
        first = len(prior)
        while first >= 2:
            user, reply = prior[first - 2:first]
            if self.turns.get(reply["id"]) != self.turn_identity(user, reply, identity):
                break
            first -= 2
        return prior[first:]

    def record(self, user, reply, identity):
        if identity is not None and not contains_secret(reply["content"]):
            self.turns[reply["id"]] = self.turn_identity(user, reply, identity)
            if len(self.turns) > 1024:
                self.turns.popitem(last=False)


def owned_listener(base_url, root):
    """Only a loopback listener launched into this WileyAI session can be trusted."""
    marker = os.environ.get("WILEYAI_OFFLINE_OWNER")
    if not marker:
        return False
    try:
        url = urlsplit(base_url)
        if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
                or url.path not in {"", "/"} or url.username or url.password or url.query or url.fragment):
            return False
        port = url.port or 80
        listeners = {entry.pid for entry in psutil.net_connections(kind="tcp")
                     if entry.status == psutil.CONN_LISTEN and entry.laddr
                     and entry.laddr.port == port and entry.laddr.ip == url.hostname}
        if len(listeners) != 1 or None in listeners:
            return False
        process = psutil.Process(listeners.pop())
        environment = process.environ()
        return (environment.get("WILEYAI_OFFLINE_OWNER") == marker
                and environment.get("OLLAMA_NO_CLOUD") == "1"
                and executable_kind(process.exe(), root) in {"managed", "system"})
    except (OSError, ValueError, psutil.Error):
        return False


async def verified_local(settings, root):
    if settings.provider != "ollama" or settings.model.casefold().endswith((":cloud", "-cloud")):
        return False
    try:
        async with asyncio.timeout(1.2):
            if not await asyncio.to_thread(owned_listener, settings.base_url, root):
                return False
            catalog = await providers.list_models(settings)
            name = settings.model
            if ":" not in name.rsplit("/", 1)[-1]:
                name += ":latest"
            return any(row.get("id") in {name, settings.model}
                       and type(row.get("size")) is int and row["size"] > 0
                       and not row.get("remote") for row in catalog)
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, OSError):
        return False
