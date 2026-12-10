"""Optional runtimes, installed on demand outside the read-only application."""
import asyncio
import hashlib
import time
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import uuid
import zipfile

import httpx

from .config import components_dir, models_dir

PROJECT = Path(__file__).resolve().parents[1]
CATALOG = {
    "ollama": ("Ollama", "Мозг · запуск локальных языковых моделей", None, "около 1,5 ГБ загрузки; до 5 ГБ на диске"),
    "whisper": ("Whisper", "Распознавание голоса", "faster_whisper", "около 500 МБ на диске, без весов модели"),
    "gigaam": ("GigaAM ONNX", "Локальное распознавание русской речи на CPU; без Torch", "onnx_asr", "около 200 МБ на диске; веса около 854 МиБ отдельно"),
    "endpoint": ("Smart Turn CPU", "Необязательная локальная проверка завершённости фразы; веса загружаются отдельно", "onnxruntime", "около 100 МБ на диске"),
    "piper": ("Piper", "Быстрая локальная озвучка", "piper", "около 300 МБ на диске, без голосов"),
    "silero": ("Silero / Torch CPU", "Локальная озвучка и основа OpenVoice", "torch", "около 1,5 ГБ на диске, без голосов"),
    "qwen": ("Qwen3-TTS CPU", "Изолированный движок качественной озвучки; требует много ОЗУ", None, "несколько ГБ; веса скачиваются отдельно"),
}
OLLAMA_VERSION = "v0.40.4"
RUNTIME_SPACE_MIB = {"ollama": 5120, "whisper": 650, "gigaam": 280, "endpoint": 160,
                     "piper": 400, "silero": 1600, "qwen": 3100}
VOICE_SPACE_MIB = {"tiny": 100, "base": 180, "small": 530, "gigaam-v3": 920,
                   "silero-v5-ru": 180, "silero-v5.6-ru": 200, "qwen3-tts-0.6b": 2800}
IMPORT_PROBE = (
    "import faulthandler,os,sys; faulthandler.dump_traceback_later(60,exit=True); "
    "sys.path.insert(0,sys.argv[1]); __import__(sys.argv[2]); os._exit(0)"
)


def require_space(path, minimum_mib):
    path = Path(path)
    available = shutil.disk_usage(path).free // 1024**2
    if available < minimum_mib:
        raise ValueError(f"Недостаточно места. Нужно около {minimum_mib} МиБ, доступно {available} МиБ.")


async def blocking(function, *args):
    """Runs file work off the event loop; a cancel stops it at the next block before cleanup starts."""
    stop = threading.Event()
    task = asyncio.ensure_future(asyncio.to_thread(function, *args, stop))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        stop.set()
        await asyncio.gather(task, return_exceptions=True)
        raise


def write_block(digest, output, block, stop):
    if not stop.is_set():
        digest.update(block)
        output.write(block)


def extract_ollama(archive, staging, stop):
    with zipfile.ZipFile(archive) as source:
        if len(source.infolist()) > 20000 or sum(item.file_size for item in source.infolist()) > 32 * 1024**3:
            raise ValueError("Некорректный размер архива Ollama")
        for item in source.infolist():
            path = staging / item.filename
            if "\\" in item.filename or ":" in item.filename or not path.resolve().is_relative_to(staging.resolve()) or (item.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("Недопустимый путь в архиве Ollama")
            if item.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with source.open(item) as stream, path.open("wb") as output:
                    while block := stream.read(1024 * 1024):
                        if stop.is_set():
                            return
                        output.write(block)
    archive.unlink()


def component_directory(root, key):
    base = components_dir(root) / key
    try:
        marker = json.loads((base / "ready.json").read_text(encoding="utf-8"))
        directory = marker["directory"]
        if re.fullmatch(r"[a-f0-9]{16}", directory) and (base / directory).is_dir():
            return base / directory
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def previous_directory(root, key):
    """Directory kept for rollback; written before the pointer flip at install time."""
    base = components_dir(root) / key
    try:
        marker = json.loads((base / "previous.json").read_text(encoding="utf-8"))
        directory = marker["directory"]
        if directory and re.fullmatch(r"[a-f0-9]{16}", directory) and (base / directory).is_dir():
            return base / directory
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def write_previous_marker(base, previous):
    """Persists the pre-install active directory so the release can be rolled back."""
    temporary = base / "previous.part"
    temporary.write_text(json.dumps({"directory": previous.name if previous else None}), encoding="utf-8")
    temporary.replace(base / "previous.json")


def prune_components(root, keep_previous=1, *, staging_min_age_seconds=86400):
    """Deletes superseded component versions. The active directory and the last
    kept_previous candidates always survive; locked files simply stay behind
    (Windows keeps open runtimes alive), stale staging dirs are reaped too."""
    now = time.time()
    for key in CATALOG:
        base = components_dir(root) / key
        if not base.is_dir():
            continue
        protected = {component_directory(root, key), previous_directory(root, key)} - {None}
        versions = [entry for entry in base.iterdir() if entry.is_dir() and re.fullmatch(r"[a-f0-9]{16}", entry.name)]
        extras = sorted((entry for entry in versions if entry not in protected),
                        key=lambda entry: entry.stat().st_mtime, reverse=True)
        for directory in extras[max(0, keep_previous):]:
            shutil.rmtree(directory, True)
        for staging_dir in base.glob("*.partial"):
            try:
                if now - staging_dir.stat().st_mtime < staging_min_age_seconds:
                    continue
            except OSError:
                continue
            shutil.rmtree(staging_dir, True)


class Components:
    def __init__(self, root, *, transport=None):
        self.root = Path(root)
        self.loaded = {key for key in CATALOG if component_directory(root, key)}
        self.history_file = self.root / "downloads" / "components.json"
        try:
            self.history = json.loads(self.history_file.read_text(encoding="utf-8"))
            if not isinstance(self.history, list):
                self.history = []
        except (ValueError, OSError):
            self.history = []
        self.job = self.history[0] if self.history else None
        if self.job and self.job["state"] == "running":
            self.job.update(state="interrupted", stage="Прервано при закрытии WileyAI")
        self.task = None
        self.process = None
        self.transport = transport

    def status(self):
        items = []
        for key, (name, description, module, size) in CATALOG.items():
            directory = component_directory(self.root, key)
            available = bool(importlib.util.find_spec(module)) if module else False
            if key == "ollama":
                cli = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
                available = bool(directory and (directory / "ollama.exe").is_file()) or (PROJECT / "local/ollama/ollama.exe").is_file() or cli.is_file() or bool(shutil.which("ollama"))
            elif key == "qwen":
                environment = directory / "venv" if directory else PROJECT / "local/qwen-tts/.venv"
                available = (environment / "Scripts/python.exe").is_file() and (environment / "Lib/site-packages/qwen_tts/__init__.py").is_file()
            items.append({"id": key, "name": name, "description": description, "size": size,
                            "installed": bool(directory or available), "available": available,
                            "reserve_mib": RUNTIME_SPACE_MIB[key],
                            "rollback": bool(previous_directory(self.root, key)),
                          "restart": bool(directory and key not in self.loaded and module)})
        return {"items": items, "job": self.job, "history": self.history, "free_bytes": shutil.disk_usage(self.root).free,
                "busy": self.task is not None and not self.task.done()}

    def remember(self):
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.history_file.with_suffix(".part")
        temporary.write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.history_file)

    def begin(self, key, kind, destination, minimum):
        require_space(self.root, minimum)
        self.job = dict(id=uuid.uuid4().hex, component=key, kind=kind, state="running",
                        phase="preparing", stage="Подготовка установки", progress=None,
                        started=int(time.time() * 1000), destination=str(destination), minimum_mib=minimum)
        self.history = [self.job, *(item for item in self.history if item["component"] != key)][:24]
        self.remember()

    def start(self, key):
        if key not in CATALOG:
            raise ValueError("Неизвестный компонент")
        if self.task and not self.task.done():
            raise ValueError("Дождитесь установки текущего компонента или отмените её")
        if next(item for item in self.status()["items"] if item["id"] == key)["installed"]:
            raise ValueError("Компонент уже установлен")
        self.begin(key, "runtime", components_dir(self.root) / key, RUNTIME_SPACE_MIB[key])
        self.task = asyncio.create_task(self.install(key))
        return self.status()

    def start_voice(self, model):
        from .piper import VOICES
        minimum = VOICE_SPACE_MIB.get(model)
        if minimum is None and model.startswith("piper-") and model.removeprefix("piper-") in VOICES:
            minimum = 90
        if minimum is None:
            raise ValueError("Неизвестная голосовая модель")
        if self.task and not self.task.done():
            raise ValueError("Дождитесь окончания текущей загрузки или остановите её")
        folder = ("gigaam/v3-e2e-rnnt" if model == "gigaam-v3" else "silero" if model.startswith("silero-")
                  else "qwen3-tts" if model.startswith("qwen3") else "piper/" + model[6:]
                  if model.startswith("piper-") else "whisper/" + model)
        self.begin(model, "voice", models_dir(self.root) / folder, minimum)
        self.task = asyncio.create_task(self.install_voice(model))
        return self.status()

    async def install_voice(self, model):
        try:
            self.job.update(stage="Подключение к источнику", phase="connecting")
            await self.command(sys.executable, "-m", "core.voice_download", self.root, model, voice_progress=True)
            self.job.update(state="done", stage="Модель установлена", progress=100)
        except asyncio.CancelledError:
            # The child has released its files before another job can start.
            self.job.update(state="cancelled", stage="Загрузка остановлена", progress=None)
            raise
        except ValueError as error:
            self.job.update(state="error", stage=str(error), progress=None)
        except OSError:
            self.job.update(state="error", stage="Не удалось запустить загрузку модели", progress=None)
        finally:
            self.job["ended"] = int(time.time() * 1000)
            self.remember()

    async def cancel(self, pause=False):
        if self.task and not self.task.done():
            job = self.job
            if not self.task.cancelling():
                self.task.cancel()
            await asyncio.shield(asyncio.gather(self.task, return_exceptions=True))
            if pause:
                job.update(state="paused", stage="На паузе · можно возобновить", progress=None)
            elif job["state"] == "running":
                job.update(state="cancelled", stage="Установка отменена", progress=None)
            self.remember()
        return self.status()

    async def command(self, *args, voice_progress=False):
        self.process = await asyncio.create_subprocess_exec(*map(str, args),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if voice_progress else asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL if voice_progress else asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            cwd=PROJECT, env={**os.environ, "WILEYAI_DATA_DIR": str(self.root), "UV_NO_PROGRESS": "1", "UV_NO_CONFIG": "1"})
        try:
            # Drain a bounded tail so uv never blocks on a full pipe.
            tail = bytearray()
            if voice_progress:
                failure = b""
                while line := await self.process.stdout.readline():
                    if line.startswith(b"WILEY_PROGRESS "):
                        self.job["progress"] = int(line.split()[1])
                    elif line.startswith(b"WILEY_TRANSFER "):
                        update = json.loads(line.split(b" ", 1)[1])
                        self.job.update(update)
                        self.job["stage"] = {"connecting": "Подключение к источнику", "downloading": "Скачивание",
                                             "verifying": "Проверка SHA-256"}[update["phase"]]
                        self.job["progress"] = (update["completed"] * 100 // update["total"] if update["total"] else None)
                    elif line.startswith(b"WILEY_ERROR "):
                        failure = line.split()[1]
            else:
                while block := await self.process.stderr.read(4096):
                    tail.extend(block)
                    tail = tail[-16000:]
            if await self.process.wait() != 0:
                if voice_progress:
                    errors = {
                        b"network": "Не удалось скачать модель. Проверьте интернет и повторите загрузку.",
                        b"integrity": "Проверка файлов модели не пройдена. Повторите загрузку.",
                        b"disk": "Не удалось записать файлы. Проверьте доступность диска и свободное место.",
                    }
                    raise ValueError(errors.get(failure, "Модель не установлена. Проверьте движок и повторите загрузку."))
                raise ValueError("Установка не завершена. Проверьте интернет и свободное место, затем повторите. Диагностика сохранена в журнале компонентов.")
        finally:
            if self.process.returncode is None:
                if os.name == "nt":
                    killer = await asyncio.create_subprocess_exec("taskkill.exe", "/PID", str(self.process.pid), "/T", "/F",
                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    await killer.wait()
                else:
                    self.process.kill()
                await self.process.wait()
            # Only package-manager output; environment and service credentials are never logged.
            if tail:
                log = self.root / "logs/components.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_bytes(tail)
            self.process = None

    async def install(self, key):
        base = components_dir(self.root) / key
        directory = uuid.uuid4().hex[:16]
        staging = base / (directory + ".partial")
        target = base / directory
        staging.mkdir(parents=True, exist_ok=True)
        try:
            if key == "ollama":
                await self.ollama(staging)
            else:
                uv = os.environ.get("WILEYAI_UV") or shutil.which("uv")
                if not uv:
                    raise ValueError("Не найден встроенный установщик компонентов. Переустановите WileyAI из готового установщика.")
                self.job.update(stage="Установка зависимостей", phase="installing")
                if key == "qwen":
                    environment = staging / "venv"
                    await self.command(uv, "venv", environment, "--python", sys.executable, "--no-project")
                    await self.command(uv, "pip", "install", "--python", environment / "Scripts/python.exe", "--torch-backend", "cpu",
                                       "torch==2.9.1", "torchaudio==2.9.1", "qwen-tts==0.1.1", "huggingface-hub<1")
                    await self.command(environment / "Scripts/python.exe", "-c", "import qwen_tts, torch")
                else:
                    requirements = PROJECT / "requirements" / (key + ".txt")
                    if not requirements.is_file():
                        requirements = PROJECT / "local/packaging/requirements" / (key + ".txt")
                    if not requirements.is_file():
                        raise ValueError("Отсутствует список зависимостей. Для сборки из исходников выполните npm run prepare:runtime.")
                    await self.command(uv, "pip", "install", "--python", sys.executable, "--target", staging / "lib", "-r", requirements,
                                       *(["--torch-backend", "cpu"] if key == "silero" else []))
                    self.job.update(stage="Проверка установленного компонента", phase="initializing")
                    # Probe in an isolated child; the running core remains unchanged.
                    module = CATALOG[key][2]
                    # This disposable process probes loading only. Avoid waiting
                    # for native libraries to unwind interpreter shutdown hooks.
                    await self.command(sys.executable, "-c", IMPORT_PROBE, staging / "lib", module)
            previous = component_directory(self.root, key)
            if previous is None:
                # A removed pointer means a re-install over a damaged setup:
                # the newest surviving version becomes the rollback candidate.
                surviving = [entry for entry in base.iterdir()
                             if entry.is_dir() and re.fullmatch(r"[a-f0-9]{16}", entry.name)]
                previous = max(surviving, key=lambda entry: entry.stat().st_mtime, default=None)
            staging.replace(target)
            temporary = base / "ready.part"
            temporary.write_text(json.dumps({"directory": directory}), encoding="utf-8")
            temporary.replace(base / "ready.json")
            write_previous_marker(base, previous)
            self.job.update(state="done", stage="Установлено", progress=100)
        except asyncio.CancelledError:
            self.job.update(state="cancelled", stage="Установка отменена", progress=None)
            raise
        except Exception as error:
            self.job.update(state="error", stage=str(error) if isinstance(error, ValueError) else "Не удалось установить компонент. Проверьте интернет и свободное место.", progress=None)
        finally:
            self.job["ended"] = int(time.time() * 1000)
            self.remember()
            # Only remove this job's own, verified child path, never existing runtimes.
            if staging.parent == base and staging.name == directory + ".partial":
                await asyncio.to_thread(shutil.rmtree, staging, True)
            # Successful activation retires superseded versions; the active one
            # and the rollback candidate always survive.
            await asyncio.to_thread(prune_components, self.root)

    async def rollback(self, key):
        """Flips the pointer back to the retained previous version; takes effect
        after restart, because libraries are loaded once at startup."""
        if key not in CATALOG:
            raise ValueError("Неизвестный компонент")
        if self.task and not self.task.done():
            raise ValueError("Дождитесь окончания установки или отмените её")
        base = self.root / "components" / key
        active = component_directory(self.root, key)
        previous = previous_directory(self.root, key)
        if not previous:
            raise ValueError("Сохранённая предыдущая версия не найдена — откат невозможен")
        if key == "ollama" and not (previous / "ollama.exe").is_file():
            raise ValueError("В сохранённой версии нет движка Ollama")
        if key == "qwen" and not (previous / "venv/Scripts/python.exe").is_file():
            raise ValueError("В сохранённой версии нет окружения Qwen")
        if key not in {"ollama", "qwen"} and not (previous / "lib").is_dir():
            raise ValueError("В сохранённой версии нет библиотек компонента")
        temporary = base / "ready.part"
        temporary.write_text(json.dumps({"directory": previous.name}), encoding="utf-8")
        temporary.replace(base / "ready.json")
        write_previous_marker(base, active)
        self.job = dict(id=uuid.uuid4().hex, component=key, kind="rollback", state="done",
                        stage="Откат выполнен. Перезапустите WileyAI.", progress=None,
                        started=int(time.time() * 1000), ended=int(time.time() * 1000),
                        destination=str(previous))
        self.history = [self.job, *(item for item in self.history if item["component"] != key)][:24]
        self.remember()
        return self.status()

    async def ollama(self, staging):
        url = f"https://github.com/ollama/ollama/releases/download/{OLLAMA_VERSION}/"
        archive = staging / "runtime.zip"
        async with httpx.AsyncClient(transport=self.transport, timeout=90, follow_redirects=True) as client:
            sums = await client.get(url + "sha256sum.txt")
            sums.raise_for_status()
            match = re.search(r"(?m)^([a-fA-F0-9]{64})\s+\*?(?:\./)?ollama-windows-amd64\.zip\s*$", sums.text)
            if not match:
                raise ValueError("Не найдена официальная контрольная сумма Ollama")
            digest = hashlib.sha256()
            received = 0
            self.job["stage"] = "Загрузка Ollama " + OLLAMA_VERSION
            async with client.stream("GET", url + "ollama-windows-amd64.zip") as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", "0"))
                with archive.open("wb") as output:
                    async for block in response.aiter_bytes(1024 * 1024):
                        received += len(block)
                        if received > 8 * 1024**3:
                            raise ValueError("Архив Ollama превышает допустимый размер")
                        await blocking(write_block, digest, output, block)
                        self.job["progress"] = min(90, received / total * 90) if total else None
            if digest.hexdigest().lower() != match[1].lower():
                raise ValueError("Контрольная сумма Ollama не совпала. Повторите загрузку")
        self.job.update(stage="Распаковка Ollama", progress=92)
        await blocking(extract_ollama, archive, staging)
        if not (staging / "ollama.exe").is_file():
            raise ValueError("В архиве нет движка Ollama")
