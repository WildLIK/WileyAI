"""Offline Tesseract for one PNG explicitly selected by the desktop user."""
import asyncio
import os
from pathlib import Path
import struct
import subprocess

from .memory import contains_secret

MAX_IMAGE = 4 * 1024 * 1024
MAX_OUTPUT = 128 * 1024
LANGUAGES = {"ru": "rus", "en": "eng"}


def png_size(data):
    if (len(data) < 33 or not data.startswith(b"\x89PNG\r\n\x1a\n")
            or data[8:16] != b"\x00\x00\x00\rIHDR"):
        raise ValueError("Для OCR нужен снимок PNG.")
    width, height = struct.unpack_from(">II", data, 16)
    if not (1 <= width <= 2400 and 1 <= height <= 2400 and width * height <= 2_500_000):
        raise ValueError("Выберите область PNG до 2400 пикселей по стороне и до 2,5 Мп.")
    return width, height


def parse_tsv(raw, width, height):
    words = []
    lines = {}
    remaining = 4000
    for row in raw.decode("utf-8-sig").splitlines()[1:]:
        cells = row.split("\t", 11)
        if len(cells) != 12 or cells[0] != "5":
            continue
        try:
            x, y, w, h = map(int, cells[6:10])
        except ValueError:
            continue
        text = cells[11].strip()
        if not text or not (0 <= x < x+w <= width and 0 <= y < y+h <= height):
            continue
        if not remaining or len(words) >= 160:
            break
        text = text[:min(remaining, 120)]
        remaining = max(0, remaining - len(text) - 1)
        lines.setdefault(tuple(cells[1:5]), []).append(text)
        words.append({"text": text, "x": x, "y": y, "width": w, "height": h})
    plain = "\n".join(" ".join(line) for line in lines.values())
    if contains_secret(plain):
        raise ValueError("Результат OCR скрыт из-за возможных учётных данных.")
    return {"text": plain, "words": words}


async def recognize(data, language, *, executable=None):
    if language not in LANGUAGES or len(data) > MAX_IMAGE:
        raise ValueError("Выберите русский или английский язык и PNG до 4 МиБ.")
    width, height = png_size(data)
    if executable is None:
        if os.name != "nt":
            raise ValueError("Этот путь OCR доступен в Windows.")
        executable = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tesseract-OCR/tesseract.exe"
    dictionary = executable.parent / "tessdata"
    model = LANGUAGES[language]
    if not executable.is_file() or not (dictionary / (model + ".traineddata")).is_file():
        raise ValueError("Установите Tesseract и выбранный языковой пакет в стандартный каталог Windows.")
    flags = (subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == "nt" else 0
    process = None
    try:
        # Windows runtime gets only a bounded PNG on stdin. The request never
        # supplies paths, CLI switches, environment variables, or shell source.
        process = await asyncio.create_subprocess_exec(
            str(executable), "stdin", "stdout", "--tessdata-dir", str(dictionary), "-l", model,
            "--psm", "6", "-c", "tessedit_create_tsv=1",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, creationflags=flags, cwd=executable.parent,
            env={
                **{name: os.environ[name] for name in ("SystemRoot", "SystemDrive", "WINDIR", "TEMP", "TMP", "LANG")
                   if name in os.environ},
                "PATH": os.pathsep.join((str(executable.parent), str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"))),
                "OMP_THREAD_LIMIT": "1", "OMP_NUM_THREADS": "1",
            },
        )
        async with asyncio.timeout(6):
            process.stdin.write(data)
            await process.stdin.drain()
            process.stdin.close()
            output = bytearray()
            while block := await process.stdout.read(4096):
                if len(output) + len(block) > MAX_OUTPUT:
                    raise ValueError("OCR вернул слишком много текста.")
                output.extend(block)
            if await process.wait():
                raise ValueError("Tesseract не распознал снимок.")
            return parse_tsv(output, width, height)
    except (OSError, TimeoutError, UnicodeError):
        raise ValueError("Локальный OCR недоступен или превысил лимит времени.") from None
    finally:
        if process and process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
