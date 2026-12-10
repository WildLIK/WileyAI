from pathlib import Path
import asyncio
import hashlib
import json
import re
import shutil
import time
import uuid
from urllib.parse import urlsplit

from .config import Settings, models_dir
from .providers import client, describe_error
from . import gguf_download


MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./:-]{0,199}$")
KEEP_FINISHED = 30


class ModelJobs:
    def __init__(self, root: Path):
        self.root = root
        self.history_file = root / "downloads" / "ollama.json"
        try:
            self.jobs = {item["id"]: item for item in json.loads(self.history_file.read_text(encoding="utf-8"))}
        except (ValueError, OSError, TypeError, KeyError):
            self.jobs = {}
        for item in self.jobs.values():
            if item["status"] in {"queued", "running"}:
                item.update(status="interrupted", detail="Прервано при закрытии WileyAI")
        self.tasks: dict[str, asyncio.Task] = {}
        self.lock = asyncio.Lock()

    def remember(self):
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        partial = self.history_file.with_suffix(".part")
        partial.write_text(json.dumps(list(self.jobs.values())[-KEEP_FINISHED:], ensure_ascii=False), encoding="utf-8")
        partial.replace(self.history_file)

    def start(self, settings: Settings, model: str, path: str | None = None, *, trusted_gguf=False) -> dict:
        if settings.provider != "ollama":
            raise ValueError("Скачивание и импорт доступны через выбранный сервер Ollama")
        if not MODEL_ID.fullmatch(model) or ".." in model:
            raise ValueError("Некорректный идентификатор модели")
        if trusted_gguf and (path or model not in gguf_download.MODELS or urlsplit(settings.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}):
            raise ValueError("Для этого движка или модели резервный GGUF недоступен")
        if path and (not Path(path).is_file() or Path(path).suffix.casefold() != ".gguf"):
            raise ValueError("Выберите существующий файл GGUF")
        if path:
            with Path(path).open("rb") as file:
                if file.read(4) != b"GGUF":
                    raise ValueError("Файл не содержит заголовок GGUF")
        for job in self.jobs.values():
            if job["model"] == model and job["status"] in {"queued", "running"}:
                return job
        if sum(not task.done() for task in self.tasks.values()) >= 3:
            raise ValueError("Очередь загрузок заполнена")
        item = dict(id=uuid.uuid4().hex, model=model, status="queued", detail="В очереди",
                    completed=0, total=0, started=int(time.time() * 1000))
        if trusted_gguf:
            item.update(trusted_gguf=True, destination=str(models_dir(self.root) / "gguf-cache" / gguf_download.MODELS[model].sha256))
        # Keep active jobs and the latest finished ones; the UI shows at most 30.
        finished = [key for key in self.jobs if key not in self.tasks or self.tasks[key].done()]
        for key in finished[:max(0, len(finished) - KEEP_FINISHED)]:
            self.jobs.pop(key)
            self.tasks.pop(key, None)
        self.jobs[item["id"]] = item
        self.remember()
        self.tasks[item["id"]] = asyncio.create_task(self.run(settings.model_copy(deep=True), item, path))
        return item

    async def run(self, settings: Settings, item: dict, path: str | None):
        try:
            async with self.lock:
                item.update(status="running", detail="Подключение к Ollama")
                if item.get("trusted_gguf"):
                    def update(completed, total):
                        item.update(detail="Скачивание проверенного GGUF", completed=completed, total=total)
                    path = str(await gguf_download.download(self.root, gguf_download.MODELS[item["model"]], update))
                async with client(settings) as http:
                    body = {"model": item["model"], "stream": True}
                    endpoint = "api/pull"
                    if path:
                        item["detail"] = "Проверка локального файла"
                        def digest_file():
                            with Path(path).open("rb") as source:
                                return "sha256:" + hashlib.file_digest(source, "sha256").hexdigest()
                        digest = await asyncio.to_thread(digest_file)
                        head = await http.head(f"api/blobs/{digest}")
                        if head.status_code == 404:
                            item["detail"] = "Передача файла движку"
                            async def chunks():
                                with Path(path).open("rb") as source:
                                    while chunk := source.read(1024 * 1024):
                                        yield chunk
                            upload = await http.post(f"api/blobs/{digest}", content=chunks())
                            upload.raise_for_status()
                        else:
                            head.raise_for_status()
                        endpoint = "api/create"
                        body["files"] = {Path(path).name: digest}
                    async with http.stream("POST", endpoint, json=body) as response:
                        if response.is_error:
                            detail = bytearray()
                            async for part in response.aiter_bytes(chunk_size=1024):
                                detail.extend(part)
                                if len(detail) >= 8192:
                                    break
                            if b"resolves to non-public" in detail:
                                raise ValueError("Ollama отклонил перенаправление на непубличный IP-адрес хранилища. Можно установить проверенный GGUF.")
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line:
                                continue
                            update = json.loads(line)
                            if update.get("error"):
                                raise ValueError(update["error"])
                            item.update(detail=update.get("status", "Загрузка"), completed=update.get("completed", 0), total=update.get("total", 0))
                    item.update(status="done", detail="Установлена в Ollama. Выберите модель для общения.")
                    if path and item.get("trusted_gguf") and not settings.keep_gguf_cache:
                        # The engine keeps its own blob (verified above by the
                        # create call); keeping the source copy would store the
                        # same bytes twice. A repeat install re-downloads the
                        # pinned, hash-verified GGUF, so nothing is lost.
                        head = await http.head(f"api/blobs/{digest}")
                        if head.is_success:
                            await asyncio.to_thread(shutil.rmtree, Path(path).parent, True)
                            item["detail"] = ("Установлена в Ollama. Исходный GGUF удалён из кэша — "
                                              "повторная установка скачает его заново по проверенному источнику.")
                        else:
                            item["detail"] = ("Установлена в Ollama. Кэш GGUF сохранён: движок не подтвердил "
                                              "наличие собственной копии.")
        except asyncio.CancelledError:
            cache = "проверенный источник GGUF" if item.get("trusted_gguf") else "Ollama"
            if item.pop("pause_requested", False):
                item.update(status="paused", detail=f"На паузе. При возобновлении используется кеш ({cache}).")
            else:
                item.update(status="cancelled", detail=f"Загрузка остановлена. Повторный запуск использует кеш ({cache}).")
        except Exception as error:
            item.update(status="error", detail=describe_error(error))
        finally:
            item["ended"] = int(time.time() * 1000)
            self.remember()

    async def cancel(self, job_id: str, pause: bool = False):
        task = self.tasks.get(job_id)
        if task and not task.done() and not task.cancelling():
            item = self.jobs[job_id]
            if pause:
                item["pause_requested"] = True
            task.cancel()
            await asyncio.shield(asyncio.gather(task, return_exceptions=True))
            if item["status"] == "queued":
                item.pop("pause_requested", None)
                item.update(status="paused" if pause else "cancelled",
                            detail="На паузе" if pause else "Загрузка остановлена")
                self.remember()

    async def close(self):
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
