"""Byte-accurate, resumable transfers for pinned voice assets."""
import hashlib
import re

import httpx


def verified(path, size, digest, limit):
    if not path.is_file() or not 0 < path.stat().st_size <= limit:
        return False
    if size is not None and path.stat().st_size != size:
        return False
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest() == digest


def transfer(http, target, sources, *, size, digest, limit, report):
    """Retry the same pinned bytes, preserving a safe prefix after network failure."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if verified(target, size, digest, limit):
        return
    partial = target.with_suffix(target.suffix + ".part")
    failure = None
    for url in sources:
        offset = partial.stat().st_size if partial.exists() else 0
        if offset > limit or (size is not None and offset >= size):
            if verified(partial, size, digest, limit):
                partial.replace(target)
                return
            partial.unlink()
            offset = 0
        http_headers = {"Accept-Encoding": "identity"}
        if offset:
            http_headers["Range"] = f"bytes={offset}-"
        host = httpx.URL(url).host
        try:
            report("connecting", offset, size, host)
            with http.stream("GET", url, headers=http_headers) as response:
                if offset and response.status_code == 416:
                    if verified(partial, size, digest, limit):
                        partial.replace(target)
                        return
                    partial.unlink(missing_ok=True)
                response.raise_for_status()
                if any(hop.url.scheme != "https" for hop in (*response.history, response)):
                    raise ValueError("Источник перенаправил загрузку на небезопасный адрес")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise ValueError("Источник изменил кодировку файла")
                total = size
                if response.status_code == 206:
                    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", response.headers.get("content-range", ""))
                    if not match:
                        raise ValueError("Неверный диапазон загрузки")
                    start, end, total = map(int, match.groups())
                    if start != offset or end != total - 1:
                        raise ValueError("Источник вернул неполный диапазон")
                elif response.status_code == 200:
                    offset = 0
                    if response.headers.get("content-length", "").isdigit():
                        total = int(response.headers["content-length"])
                else:
                    raise ValueError("Неожиданный ответ источника")
                if total is not None and (total > limit or (size is not None and total != size)):
                    raise ValueError("Размер файла не соответствует манифесту")
                done = offset
                with partial.open("ab" if offset else "wb") as output:
                    for block in response.iter_bytes(1024 * 1024):
                        done += len(block)
                        if done > limit or (total is not None and done > total):
                            raise ValueError("Источник вернул лишние данные")
                        output.write(block)
                        report("downloading", done, total, host)
                if total is not None and done != total:
                    raise httpx.ReadError("Передача файла прервана")
            report("verifying", done, total, host)
            if not verified(partial, total, digest, limit):
                raise ValueError("Контрольная сумма файла не совпала")
            partial.replace(target)
            return
        except httpx.HTTPError as error:
            failure = error
        except ValueError as error:
            partial.unlink(missing_ok=True)
            failure = error
    raise failure or ValueError("Нет доступных источников")
