"""Select the integrity-pinned worker shipped inside the signed Windows installer."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat

WORKER_NAME = "wiley-mcp-research.exe"
METADATA_NAME = "worker.json"
MAX_WORKER_BYTES = 8 * 1024**2
WORKER_VERSION = "0.1.0"


def _metadata(directory, protocol, app_version):
    with (directory / METADATA_NAME).open("rb") as source:
        payload = source.read(2049)
    if len(payload) > 2048:
        raise ValueError("Invalid MCP worker metadata size")
    info = json.loads(payload)
    if not isinstance(info, dict):
        raise ValueError("Invalid MCP worker metadata")
    size, digest = info.get("bytes"), info.get("sha256")
    if (type(info.get("schema")) is not int or info["schema"] != 1
            or info.get("worker") != WORKER_VERSION or info.get("platform") != "win32-x64"
            or info.get("protocol") != protocol or info.get("application") != app_version
            or type(size) is not int or not 1 <= size <= MAX_WORKER_BYTES
            or not isinstance(digest, str) or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)):
        raise ValueError("Invalid MCP worker metadata")
    return size, digest


def _open_worker(executable):
    import _winapi
    import msvcrt

    # Deny sharing for writers and deletion. Keep this handle through child
    # shutdown, so verified bytes stay fixed across CreateProcess.
    file_share_read = 0x1
    file_flag_open_reparse_point = 0x00200000
    handle = _winapi.CreateFile(str(executable), _winapi.GENERIC_READ, file_share_read,
                                0, _winapi.OPEN_EXISTING, file_flag_open_reparse_point, 0)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        _winapi.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


@contextmanager
def verified_worker(backend, protocol):
    directory = backend / "mcp-worker"
    executable = directory / WORKER_NAME
    source = None
    try:
        # The root is relative to the installed Core. The profile, PATH and
        # environment cannot specify an executable filename or its digest.
        if directory.resolve(strict=True) != directory:
            raise ValueError("Unexpected MCP worker directory")
        info = executable.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("Unexpected MCP worker file type")
        with (backend / "release-version.json").open("rb") as release:
            app_version = json.load(release)["version"]
        size, digest = _metadata(directory, protocol, app_version)
        source = _open_worker(executable)
        if os.fstat(source.fileno()).st_size != size or hashlib.file_digest(source, "sha256").hexdigest() != digest:
            raise ValueError("MCP worker checksum mismatch")
    except (OSError, RuntimeError, TypeError, ValueError, KeyError):
        if source is not None:
            source.close()
        yield None
        return
    with source:
        yield str(executable), []
