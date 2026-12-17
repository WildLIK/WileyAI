"""Tests for Windows packaged MCP selection, integrity and the Python fallback."""

import asyncio
import hashlib
import json
import shutil

import pytest

from core import mcp_host, mcp_packaged
from test_rust_research_worker import native, allowed, child, unexpected_python


@pytest.fixture
def installed(native, monkeypatch, tmp_path):
    backend = tmp_path / "Установка Уайли" / "resources" / "backend"
    source = backend / "core" / mcp_host.WORKER.name
    source.parent.mkdir(parents=True)
    shutil.copyfile(mcp_host.WORKER, source)
    monkeypatch.setattr(mcp_host, "WORKER", source)
    monkeypatch.setenv("WILEYAI_PACKAGED", "1")
    monkeypatch.setenv(mcp_host._INSTALLED_TRIAL_FLAG, "1")
    (backend / "release-version.json").write_text('{"version":"0.14.60"}', encoding="utf-8")
    bundle = backend / "mcp-worker"
    bundle.mkdir()
    worker = bundle / mcp_packaged.WORKER_NAME
    shutil.copyfile(native, worker)
    descriptor = bundle / mcp_packaged.METADATA_NAME
    write_descriptor(descriptor, worker.read_bytes())
    return backend, descriptor, worker


def write_descriptor(path, image, **overrides):
    info = {"schema": 1, "worker": mcp_packaged.WORKER_VERSION, "application": "0.14.60",
            "platform": "win32-x64", "protocol": mcp_host.PROTOCOL, "bytes": len(image),
            "sha256": hashlib.sha256(image).hexdigest()}
    path.write_text(json.dumps({**info, **overrides}), encoding="utf-8")


async def call(path, authorize=allowed):
    output = await mcp_host.call(mcp_host.TOOL_NAME, {"rows": [[7], [7, 9]]},
                                mcp_host.worker_fingerprint(), authorize, path)
    assert output == {"order": [1, 0], "shared": [7]}


def test_packaged_verified_binary_runs_from_unicode_path(installed, monkeypatch, tmp_path):
    _, _, worker = installed
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)
    pids = []

    async def verified():
        if len(pids) == 1:
            pids.append(child(worker))
            with pytest.raises(OSError):
                with worker.open("ab"):
                    pytest.fail("A writer can modify verified bytes during launch")
        elif not pids:
            pids.append(None)

    asyncio.run(call(tmp_path, verified))
    assert len(pids) == 2 and not pids[1].is_running()


@pytest.mark.parametrize("reason", [
    "missing", "corrupt", "wrong_protocol", "wrong_version", "broken_descriptor",
    "launch_error", "manual_disable", "default_packaged",
])
def test_packaged_failures_select_python_once(installed, monkeypatch, tmp_path, reason):
    _, descriptor, worker = installed
    if reason == "missing":
        worker.unlink()
    elif reason == "corrupt":
        worker.write_bytes(b"unexpected image")
    elif reason == "wrong_protocol":
        write_descriptor(descriptor, worker.read_bytes(), protocol="2025-11-25")
    elif reason == "wrong_version":
        write_descriptor(descriptor, worker.read_bytes(), worker="9.9.9")
    elif reason == "broken_descriptor":
        descriptor.write_bytes(b"x" * 2049)
    elif reason == "launch_error":
        image = b"not an executable"
        worker.write_bytes(image)
        write_descriptor(descriptor, image)
    elif reason == "manual_disable":
        monkeypatch.setenv(mcp_host._INSTALLED_TRIAL_FLAG, "0")
    elif reason == "default_packaged":
        monkeypatch.delenv("WILEYAI_TEST")
    original = mcp_host.worker_command
    calls = []

    def python_worker():
        calls.append(True)
        return original()

    monkeypatch.setattr(mcp_host, "worker_command", python_worker)
    asyncio.run(call(tmp_path))
    assert calls == [True]


def test_packaged_authorization_revoked_after_ipc_failure(installed, monkeypatch, tmp_path):
    _, _, worker = installed
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)
    checks = 0

    async def stop():
        nonlocal checks
        checks += 1
        if checks == 3:
            proc = child(worker)
            proc.kill()
            await asyncio.to_thread(proc.wait, 5)
        if checks == 4:
            raise mcp_host.McpFailure("permission_revoked")

    with pytest.raises(mcp_host.McpFailure, match="permission_revoked"):
        asyncio.run(call(tmp_path, stop))
    assert checks == 4


@pytest.mark.parametrize("reason", ["timeout", "cancel"])
def test_packaged_stalled_worker_is_reaped_without_fallback(installed, monkeypatch, tmp_path, reason):
    _, _, worker = installed
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)

    async def exercise():
        checks = 0
        ready = asyncio.Event()
        proc = None

        async def hold():
            nonlocal checks, proc
            checks += 1
            if checks == 3:
                proc = child(worker)
                proc.suspend()
                ready.set()
                if reason == "cancel":
                    await asyncio.Future()

        task = asyncio.create_task(call(tmp_path, hold))
        try:
            await asyncio.wait_for(ready.wait(), 10)
            if reason == "cancel":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                with pytest.raises(mcp_host.McpFailure, match="mcp_timeout"):
                    await task
            assert not proc.is_running()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if proc is not None and proc.is_running():
                proc.kill()
                proc.wait(5)

    asyncio.run(exercise())


def test_incompatible_live_tool_switches_to_python_before_call(installed, monkeypatch, tmp_path):
    import mcp

    _, _, worker = installed
    original = mcp.Client.list_tools
    listing = []
    calls = []

    async def schema(client, *args, **kwargs):
        result = await original(client, *args, **kwargs)
        listing.append(result)
        if len(listing) == 1:
            child(worker)
            changed = result.tools[0].model_copy(update={"name": "another_tool"})
            return result.model_copy(update={"tools": [changed]})
        return result

    original_call = mcp.Client.call_tool

    async def call_tool(client, tool, *args, **kwargs):
        calls.append(tool)
        return await original_call(client, tool, *args, **kwargs)

    monkeypatch.setattr(mcp.Client, "list_tools", schema)
    monkeypatch.setattr(mcp.Client, "call_tool", call_tool)
    asyncio.run(call(tmp_path))
    assert len(listing) == 2
    assert calls == [mcp_host.TOOL_NAME]
