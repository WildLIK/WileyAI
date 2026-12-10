"""User-selected cloud accounts, isolated from the manual provider and its key."""

from __future__ import annotations

from collections.abc import Sequence
from urllib.parse import urlsplit
from uuid import uuid4

import keyring
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, SecretStr, UUID4, field_validator, model_validator

from .config import Settings
from .memory import contains_secret
from .provider_health import ProviderFailure


KEY_SERVICE = "WileyAI.ProviderGroups"
CONFIG_ROW = 2
MAX_CONFIG_BYTES = 256 * 1024
MAX_GROUP_ATTEMPTS = 3

TEMPLATES = (
    {"name": "Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai"},
    {"name": "DeepSeek", "base_url": "https://api.deepseek.com"},
    {"name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1"},
    {"name": "OpenAI", "base_url": "https://api.openai.com/v1"},
)


class StrictSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Account(StrictSpec):
    id: UUID4
    name: str = Field(min_length=1, max_length=70)
    base_url: str = Field(min_length=1, max_length=600)
    model: str = Field(min_length=1, max_length=200)

    @field_validator("base_url")
    @classmethod
    def endpoint(cls, value):
        try:
            parsed = urlsplit(value)
            valid = (parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
                     and not parsed.query and not parsed.fragment and "@" not in parsed.netloc and "%" not in parsed.netloc
                     and parsed.port != 0 and not any(ord(char) < 33 or ord(char) == 127 for char in value)
                     and not any(char in value for char in "\\?#")
                     and not any(piece in {".", ".."} for piece in parsed.path.lower().replace("%2e", ".").split("/")))
        except ValueError:
            valid = False
        if not valid or contains_secret(value):
            raise ValueError("Укажите HTTPS-адрес API без логина, пароля и параметров.")
        return value.rstrip("/")

    @field_validator("name", "model")
    @classmethod
    def label(cls, value):
        if contains_secret(value) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Недопустимое имя подключения или модели.")
        return value


class AccountUpdate(Account):
    key: SecretStr | None = Field(default=None, max_length=1024)

    @field_validator("key")
    @classmethod
    def bearer(cls, value):
        if value is not None and any(not 33 <= ord(char) <= 126 for char in value.get_secret_value()):
            raise ValueError("В ключе API допустимы только печатные символы ASCII без пробелов.")
        return value


class SavedAccount(Account):
    generation: UUID4
    credential_slot: UUID4 | None = None

    @property
    def route_id(self):
        return self.id, self.generation


class Group(StrictSpec):
    id: UUID4
    name: str = Field(min_length=1, max_length=70)

    @field_validator("name")
    @classmethod
    def label(cls, value):
        return Account.label(value)


class GroupUpdate(Group):
    accounts: list[AccountUpdate] = Field(min_length=1)


class SavedGroup(Group):
    accounts: list[SavedAccount] = Field(min_length=1)


class RoutingPreferences(StrictSpec):
    revision: int = Field(default=0, ge=0)
    active_group: UUID4 | None = None
    switch_accounts: bool = False
    fallback_groups: list[UUID4] = Field(default_factory=list)
    local_fallback_model: str = Field(default="", max_length=200)

    @field_validator("local_fallback_model")
    @classmethod
    def local_tag(cls, value):
        value = Account.label(value)
        if value.casefold().endswith((":cloud", "-cloud")):
            raise ValueError("Локальный резерв принимает только идентификатор локальной модели.")
        return value

    @model_validator(mode="after")
    def valid_order(self):
        group_ids = {group.id for group in self.groups}
        account_ids = [account.id for group in self.groups for account in group.accounts]
        if len(group_ids) != len(self.groups) or len(set(account_ids)) != len(account_ids):
            raise ValueError("Идентификаторы групп и подключений должны быть уникальны.")
        if self.active_group is not None and self.active_group not in group_ids:
            raise ValueError("Основная группа отсутствует.")
        if (len(set(self.fallback_groups)) != len(self.fallback_groups)
                or any(group_id not in group_ids or group_id == self.active_group for group_id in self.fallback_groups)):
            raise ValueError("Проверьте порядок резервных групп.")
        return self


class GroupsUpdate(RoutingPreferences):
    groups: list[GroupUpdate] = Field(default_factory=list)


class SavedGroups(RoutingPreferences):
    groups: list[SavedGroup] = Field(default_factory=list)


class GroupRevisionConflict(ValueError):
    pass


class GroupedSettings(Settings):
    """The selected account metadata never enters the ordinary settings or prompt."""

    _account: SavedAccount = PrivateAttr()
    _group: SavedGroup = PrivateAttr()

    @classmethod
    def from_account(cls, current, group, account):
        selected = cls.model_validate(current.model_dump() | {
            "provider": "compatible", "base_url": account.base_url, "model": account.model,
            "memory_share_categories": [], "memory_share_destination": "",
        })
        selected._account = account
        selected._group = group
        return selected

    @property
    def route_id(self):
        return self._account.route_id

    @property
    def route_label(self):
        return f"{self._group.name} · {self._account.name} · {self.model}"

    def key(self):
        slot = self._account.credential_slot
        if slot is None:
            return ""
        try:
            value = keyring.get_password(KEY_SERVICE, str(slot))
        except Exception as error:
            raise ProviderFailure("authorization") from error
        if not value:
            raise ProviderFailure("authorization")
        return value


class LocalGroupFallback(Settings):
    @classmethod
    def from_model(cls, current, model):
        return cls.model_validate(current.model_dump() | {
            "provider": "ollama", "base_url": "http://127.0.0.1:11434", "model": model,
            "memory_share_categories": [], "memory_share_destination": "",
        })

    @property
    def route_id(self):
        return "local-group-fallback", self.model

    @property
    def route_label(self):
        return "Локальный резерв · " + self.model


class GroupRoutes(Sequence):
    """Create full provider settings only for routes the caller examines."""

    def __init__(self, current, groups, preferences):
        self.current = current
        self.accounts = [(group, account) for group in groups
                         for account in (group.accounts if preferences.switch_accounts else group.accounts[:1])]
        self.local = (LocalGroupFallback.from_model(current, preferences.local_fallback_model)
                      if preferences.local_fallback_model else None)

    def __len__(self):
        return len(self.accounts) + int(self.local is not None)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        if index < 0:
            index += len(self)
        if index < 0:
            raise IndexError(index)
        if index == len(self.accounts) and self.local is not None:
            return self.local
        group, account = self.accounts[index]
        return GroupedSettings.from_account(self.current, group, account)


def _read(db):
    row = db.execute("SELECT value FROM config WHERE id=?", (CONFIG_ROW,)).fetchone()
    if row is None:
        return SavedGroups()
    try:
        return SavedGroups.model_validate_json(row[0])
    except ValueError as error:
        raise ValueError("Настройки облачных групп повреждены.") from error


def _forget_key(slot):
    try:
        keyring.delete_password(KEY_SERVICE, str(slot))
    except Exception:
        # A failed cleanup leaves an unreferenced credential in system storage.
        # The account and every route to that credential have already been removed.
        pass


class ProviderGroups:
    def __init__(self, store):
        self.store = store

    def get(self):
        with self.store.db() as db:
            return _read(db)

    def save(self, body: GroupsUpdate):
        created = set()
        discarded = set()
        try:
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                previous = _read(db)
                if body.revision != previous.revision:
                    raise GroupRevisionConflict("Группы уже изменены. Перечитайте настройки перед сохранением.")
                by_id = {account.id: account for group in previous.groups for account in group.accounts}
                discarded = {account.credential_slot for account in by_id.values() if account.credential_slot}
                groups = []
                for group in body.groups:
                    accounts = []
                    for account in group.accounts:
                        old = by_id.get(account.id)
                        slot = old.credential_slot if old and old.base_url == account.base_url else None
                        if account.key is not None:
                            key = account.key.get_secret_value()
                            slot = uuid4() if key else None
                            if slot is not None:
                                created.add(slot)
                                try:
                                    keyring.set_password(KEY_SERVICE, str(slot), key)
                                except Exception as error:
                                    raise ValueError("Не удалось сохранить ключ подключения в Windows.") from error
                        generation = (old.generation if old and (old.base_url, old.model, old.credential_slot)
                                      == (account.base_url, account.model, slot) else uuid4())
                        discarded.discard(slot)
                        accounts.append(SavedAccount(**account.model_dump(exclude={"key"}),
                                                     generation=generation, credential_slot=slot))
                    groups.append(SavedGroup(id=group.id, name=group.name, accounts=accounts))
                saved = SavedGroups(**body.model_dump(exclude={"groups", "revision"}),
                                    revision=previous.revision + 1, groups=groups)
                db.execute("INSERT OR REPLACE INTO config VALUES (?,?)", (CONFIG_ROW, saved.model_dump_json()))
        except Exception:
            for slot in created:
                _forget_key(slot)
            raise
        for slot in discarded:
            _forget_key(slot)
        return saved

    def routes(self, current: Settings):
        if current.provider != "compatible":
            return []
        config = self.get()
        if config.active_group is None:
            return []
        groups = {item.id: item for item in config.groups}
        allowed = [groups[item] for item in (config.active_group, *config.fallback_groups)]
        return GroupRoutes(current, allowed, config)

    def lookup(self, current, identifier):
        return next((GroupedSettings.from_account(current, group, account) for group in self.get().groups
                     for account in group.accounts if account.id == identifier), None)

    def public(self, current, status):
        config = self.get()
        result = config.model_dump(mode="json", exclude={"groups"})
        result["templates"] = TEMPLATES
        result["effective"] = current.provider == "compatible" and config.active_group is not None
        result["groups"] = [
            {"id": str(group.id), "name": group.name, "accounts": [
                account.model_dump(mode="json", exclude={"generation", "credential_slot"}) | {
                    "has_key": account.credential_slot is not None,
                    **status(account),
                }
                for account in group.accounts]}
            for group in config.groups
        ]
        return result
