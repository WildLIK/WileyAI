"""Windows-only integration checks for the optional bundled MCP experiment."""

import asyncio
import hashlib
import os
from pathlib import Path
import random

import psutil
import pytest

from core import mcp_host


@pytest.fixture
def native(monkeypatch):
    path = mcp_host._RUST_WORKER
    if os.name != "nt" or not path.is_file():
        pytest.skip("Requires the release binary of the Windows MCP experiment")
    with path.open("rb") as stream:
        monkeypatch.setenv(mcp_host._EXPERIMENT_FLAG, hashlib.file_digest(stream, "sha256").hexdigest())
    monkeypatch.setenv("WILEYAI_TEST", "1")
    monkeypatch.delenv("WILEYAI_PACKAGED", raising=False)
    assert mcp_host._experimental_command() == (str(path), [])
    return path


async def allowed():
    pass


async def compare(scratch, rows, authorize=allowed):
    return await mcp_host.call(
        mcp_host.TOOL_NAME, {"rows": rows}, mcp_host.worker_fingerprint(), authorize, scratch,
    )


def child(path):
    for proc in psutil.Process().children(recursive=True):
        try:
            if Path(proc.exe()).resolve() == path.resolve():
                return proc
        except psutil.NoSuchProcess:
            continue
    pytest.fail("Native MCP child was not observed")


def unexpected_python():
    pytest.fail("Python fallback must not run here")


def test_flag_requires_test_mode_digest_and_unpacked_app(monkeypatch, native, tmp_path):
    with monkeypatch.context() as override:
        override.setenv("WILEYAI_PACKAGED", "1")
        assert mcp_host._experimental_command() is None
    with monkeypatch.context() as override:
        override.delenv("WILEYAI_TEST")
        assert mcp_host._experimental_command() is None
    with monkeypatch.context() as override:
        override.setattr(mcp_host, "_RUST_WORKER", tmp_path / native.name)
        assert mcp_host._experimental_command() is None
    monkeypatch.setenv(mcp_host._EXPERIMENT_FLAG, "0" * 64)
    assert mcp_host._experimental_command() is None
    assert asyncio.run(compare(tmp_path, [[0, 1], [1]])) == {"order": [0, 1], "shared": [1]}


def test_python_native_equivalence_over_real_stdio(monkeypatch, native, tmp_path):
    rng = random.Random(7)
    cases = [[[0] * 12], [list(range(12))] * 5, [[0], [1], [11], [10], [4]], [[1, 1, 1], [1, 2]]]
    for _ in range(24):
        cases.append([[rng.randrange(12) for _ in range(rng.randint(1, 12))]
                      for _ in range(rng.randint(1, 5))])

    async def scenario():
        with monkeypatch.context() as baseline:
            baseline.delenv(mcp_host._EXPERIMENT_FLAG)
            reference = [await compare(tmp_path, rows) for rows in cases[:4]]
        monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)
        for index, rows in enumerate(cases):
            sets = [set(row) for row in rows]
            expected = {"order": sorted(range(len(rows)), key=lambda n: (-len(sets[n]), n)),
                        "shared": sorted(set.intersection(*sets))}
            assert await compare(tmp_path, rows) == expected
            if index < len(reference):
                assert reference[index] == expected
        with pytest.raises(mcp_host.McpFailure, match="mcp_invalid_arguments"):
            await compare(tmp_path, [[12]])

    asyncio.run(scenario())


def test_disconnected_worker_is_reaped_then_falls_back_once(monkeypatch, native, tmp_path):
    checks = 0
    python_calls = 0
    original = mcp_host.worker_command

    def python_worker():
        nonlocal python_calls
        python_calls += 1
        return original()

    async def stop_worker():
        nonlocal checks
        checks += 1
        if checks == 2:
            proc = child(native)
            proc.kill()
            await asyncio.to_thread(proc.wait, 5)
            assert not proc.is_running()
        if checks == 3:
            assert not any(Path(p.name()).name == native.name for p in psutil.Process().children())

    monkeypatch.setattr(mcp_host, "worker_command", python_worker)
    assert asyncio.run(compare(tmp_path, [[4], [4, 5]], stop_worker)) == {
        "order": [1, 0], "shared": [4],
    }
    assert python_calls == 1
    assert checks >= 5
    assert asyncio.run(compare(tmp_path, [[11]])) == {"order": [0], "shared": [11]}
    assert python_calls == 1  # A new request chose a new Rust process.


def test_cancellation_reaps_native_process_without_fallback(monkeypatch, native, tmp_path):
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)

    async def scenario():
        checks = 0
        ready = asyncio.Event()
        proc = None

        async def hold():
            nonlocal checks, proc
            checks += 1
            if checks == 2:
                proc = child(native)
                ready.set()
                await asyncio.Future()

        task = asyncio.create_task(compare(tmp_path, [[0]], hold))
        try:
            await asyncio.wait_for(ready.wait(), 10)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not proc.is_running()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_native_ipc_timeout_reaps_process_without_retry(monkeypatch, native, tmp_path):
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)
    checks = 0
    proc = None

    async def stall():
        nonlocal checks, proc
        checks += 1
        if checks == 2:
            proc = child(native)
            proc.suspend()

    try:
        with pytest.raises(mcp_host.McpFailure, match="mcp_timeout"):
            asyncio.run(compare(tmp_path, [[0]], stall))
        assert proc is not None and not proc.is_running()
    finally:
        if proc is not None and proc.is_running():
            proc.kill()
            proc.wait(5)


def test_native_authorization_failure_does_not_fall_back(monkeypatch, native, tmp_path):
    monkeypatch.setattr(mcp_host, "worker_command", unexpected_python)
    checks = 0
    proc = None

    async def revoke():
        nonlocal checks, proc
        checks += 1
        if checks == 2:
            proc = child(native)
            raise mcp_host.McpFailure("permission_revoked")

    with pytest.raises(mcp_host.McpFailure, match="permission_revoked"):
        asyncio.run(compare(tmp_path, [[0]], revoke))
    assert proc is not None and not proc.is_running()
