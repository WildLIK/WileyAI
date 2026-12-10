"""Report the configured Ollama endpoint separately from the launch preference."""
import asyncio
from ipaddress import ip_address
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import httpx
import psutil

from .components import PROJECT, component_directory


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ip_address(host or "").is_loopback
    except ValueError:
        return False


def local_listener(url):
    port = url.port or (443 if url.scheme == "https" else 80)
    host = url.hostname
    addresses = ({"127.0.0.1", "::1", "0.0.0.0", "::"} if host == "localhost"
                 else {host, "::"} if ":" in host else {host, "0.0.0.0", "::"})
    try:
        matches = {row.pid for row in psutil.net_connections(kind="tcp")
                   if row.status == psutil.CONN_LISTEN and row.laddr and
                   row.laddr.port == port and row.laddr.ip in addresses}
        if len(matches) != 1 or None in matches:
            return None
        return Path(psutil.Process(matches.pop()).exe())
    except (psutil.Error, OSError):
        return None


def system_executables():
    local = os.environ.get("LOCALAPPDATA")
    folders = ([Path(local, "Programs", "Ollama")] if local else [])
    folders += [Path(directory) for directory in os.get_exec_path() if Path(directory).is_absolute()]
    return [folder / "ollama.exe" for folder in folders]


def executable_kind(executable, root):
    if executable is None:
        return "local_unknown"
    active = os.path.normcase(os.path.realpath(executable))
    managed = component_directory(root, "ollama")
    candidates = [PROJECT / "local/ollama/ollama.exe"]
    if managed:
        candidates.append(managed / "ollama.exe")
    if any(os.path.normcase(os.path.realpath(candidate)) == active for candidate in candidates):
        return "managed"
    if any(os.path.normcase(os.path.realpath(candidate)) == active for candidate in system_executables()):
        return "system"
    return "local_external"


async def describe(config, root, *, transport=None):
    if config.provider != "ollama":
        return {"kind": "inactive", "version": None, "endpoint": None, "deferred": None}
    url = urlsplit(config.base_url)
    endpoint = url._replace(netloc=url.netloc.rsplit("@", 1)[-1], query="", fragment="").geturl()
    unavailable = {"kind": "unavailable", "version": None, "endpoint": endpoint, "deferred": None}
    try:
        async with asyncio.timeout(3):
            async with httpx.AsyncClient(timeout=2, trust_env=False, transport=transport) as client:
                async with client.stream("GET", endpoint.rstrip("/") + "/api/version") as reply:
                    reply.raise_for_status()
                    content = bytearray()
                    async for chunk in reply.aiter_bytes():
                        if len(content) + len(chunk) > 4096:
                            return unavailable
                        content.extend(chunk)
                    result = json.loads(content)
        version = result.get("version") if isinstance(result, dict) else None
        if not isinstance(version, str) or not re.fullmatch(r"[0-9][A-Za-z0-9.+-]{0,63}", version):
            return unavailable
    except (httpx.HTTPError, ValueError, TimeoutError):
        return unavailable
    kind = "remote"
    deferred = None
    if loopback(url.hostname):
        kind = await asyncio.to_thread(lambda: executable_kind(local_listener(url), root))
        if url.port == 11434 and url.path in ("", "/"):
            if kind in ("managed", "system"):
                deferred = (kind == "system") != config.prefer_system_ollama
            elif kind == "local_external":
                deferred = True
    return {"kind": kind, "version": version, "endpoint": endpoint, "deferred": deferred}
