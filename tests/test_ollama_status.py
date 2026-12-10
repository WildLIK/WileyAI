import asyncio
from types import SimpleNamespace

import httpx
import pytest

from core.config import Settings
from core import ollama_status


@pytest.mark.parametrize(("location", "prefer_system", "kind", "deferred"), [
    ("managed", True, "managed", True),
    ("managed", False, "managed", False),
    ("system", False, "system", True),
    ("system", True, "system", False),
    ("other", True, "local_external", True),
    ("unknown", True, "local_unknown", None),
])
def test_same_server_is_reported_independently_of_preference(
    tmp_path, monkeypatch, location, prefer_system, kind, deferred
):
    root = tmp_path / "owner"
    managed = root / "components" / "ollama" / "a123456789012345"
    managed.mkdir(parents=True)
    (managed.parent / "ready.json").write_text('{"directory":"a123456789012345"}')
    monkeypatch.delenv("WILEYAI_COMPONENTS_DIR", raising=False)
    system = tmp_path / "system" / "ollama.exe"
    monkeypatch.setattr(ollama_status, "system_executables", lambda: [system])
    exe = {"managed": managed/"ollama.exe", "system": system,
           "other": tmp_path/"elsewhere"/"ollama.exe", "unknown": None}[location]
    monkeypatch.setattr(ollama_status, "local_listener", lambda url: exe)
    config = Settings(prefer_system_ollama=prefer_system)
    async def response(request):
        assert request.url.path == "/api/version"
        return httpx.Response(200, json={"version": "0.40.17"})
    status = asyncio.run(ollama_status.describe(config, root, transport=httpx.MockTransport(response)))
    assert status["kind"] == kind
    assert status["deferred"] is deferred
    assert status["version"] == "0.40.17"
    assert status["endpoint"] == "http://127.0.0.1:11434"


def test_remote_status_does_not_guess_local_process_or_follow_redirect(tmp_path, monkeypatch):
    monkeypatch.setattr(ollama_status, "local_listener", lambda url: pytest.fail("remote PID guessed"))
    requests = []
    def redirected(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://other.invalid/api/version"})
    config = Settings(base_url="https://ollama.example.invalid/proxy")
    result = asyncio.run(ollama_status.describe(config, tmp_path, transport=httpx.MockTransport(redirected)))
    assert requests == ["https://ollama.example.invalid/proxy/api/version"]
    assert result == {"kind": "unavailable", "version": None, "endpoint": config.base_url, "deferred": None}


def test_ambiguous_pids_or_denied_executable_are_unknown(monkeypatch):
    import psutil
    from urllib.parse import urlsplit

    def conn(ip, pid):
        return SimpleNamespace(status=psutil.CONN_LISTEN, laddr=SimpleNamespace(ip=ip, port=11434), pid=pid)
    endpoint = urlsplit("http://localhost:11434")
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [conn("127.0.0.1", 10), conn("::1", 20)])
    assert ollama_status.local_listener(endpoint) is None
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [conn("0.0.0.0", 10)])
    def denied(pid):
        raise psutil.AccessDenied(pid)
    monkeypatch.setattr(psutil, "Process", denied)
    assert ollama_status.local_listener(endpoint) is None
