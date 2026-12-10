"""Pinned GGUF sources for the models offered by the Windows setup wizard."""
import asyncio
from dataclasses import dataclass
import hashlib
import re

import httpx

from .components import require_space
from .config import models_dir


@dataclass(frozen=True)
class Source:
    file: str
    size: int
    sha256: str
    locations: tuple[str, ...]


def source(repo, revision, file, size, sha256):
    suffix = f"/{repo}/resolve/{revision}/{file}"
    return Source(file, size, sha256, tuple(host + suffix for host in
                  ("https://huggingface.co", "https://hf-mirror.com")))


MODELS = {
    "qwen3:0.6b": source("Qwen/Qwen3-0.6B-GGUF", "23749fe", "Qwen3-0.6B-Q8_0.gguf",
                        639446688, "9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031"),
    "qwen3.5:4b": source("unsloth/Qwen3.5-4B-GGUF", "e87f176479d0855a907a41277aca2f8ee7a09523",
                        "Qwen3.5-4B-Q4_K_M.gguf", 2740937888,
                        "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4"),
}


def verified(path, spec):
    if not path.is_file() or path.stat().st_size != spec.size:
        return False
    with path.open("rb") as stream:
        return stream.read(4) == b"GGUF" and (
            stream.seek(0) == 0 and hashlib.file_digest(stream, "sha256").hexdigest() == spec.sha256
        )


async def transfer(http, url, partial, spec, progress):
    offset = partial.stat().st_size if partial.exists() else 0
    if offset == spec.size:
        return
    headers = {"Accept-Encoding": "identity", **({"Range": f"bytes={offset}-"} if offset else {})}
    async with http.stream("GET", url, headers=headers) as response:
        response.raise_for_status()
        if any(hop.url.scheme != "https" for hop in (*response.history, response)):
            raise ValueError("Источник использовал небезопасное перенаправление")
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            raise ValueError("Источник изменил кодировку файла")
        if response.status_code == 200:
            offset = 0
        elif response.status_code == 206:
            expected = f"bytes {offset}-{spec.size - 1}/{spec.size}"
            if response.headers.get("content-range") != expected:
                raise ValueError("Источник вернул неверный диапазон")
        else:
            raise ValueError("Источник вернул неожиданный ответ")
        remaining = spec.size - offset
        length = response.headers.get("content-length")
        if length is not None and length != str(remaining):
            raise ValueError("Размер файла источника изменился")
        with partial.open("ab" if offset else "wb") as output:
            async for block in response.aiter_raw():
                if len(block) > remaining:
                    raise ValueError("Источник вернул лишние данные")
                output.write(block)
                remaining -= len(block)
                progress(spec.size - remaining, spec.size)
        if remaining:
            raise ValueError("Передача файла прервана")


async def download(root, spec, progress, *, transport=None):
    folder = models_dir(root) / "gguf-cache" / spec.sha256
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / spec.file
    if await asyncio.to_thread(verified, target, spec):
        return target
    partial = target.with_suffix(".part")
    if partial.exists() and partial.stat().st_size > spec.size:
        partial.unlink()
    require_space(folder, max(1, (spec.size - (partial.stat().st_size if partial.exists() else 0)) // (1024**2) + 16))
    async with httpx.AsyncClient(transport=transport, follow_redirects=True, max_redirects=5, timeout=30) as http:
        for url in spec.locations:
            try:
                await transfer(http, url, partial, spec, progress)
                if await asyncio.to_thread(verified, partial, spec):
                    partial.replace(target)
                    return target
                partial.unlink(missing_ok=True)
            except (httpx.HTTPError, ValueError):
                continue
    raise ValueError("Проверенные источники GGUF не завершили загрузку. Повторите попытку.")
