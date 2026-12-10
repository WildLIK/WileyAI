"""Garbage collection of superseded component versions and rollback."""
import asyncio
import hashlib
import io
import json
import os
import time
import zipfile

import httpx
import pytest

from core import components


@pytest.fixture(autouse=True)
def no_legacy_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(components, "PROJECT", tmp_path)
    monkeypatch.setattr(components.shutil, "which", lambda name: None)
    monkeypatch.setattr(components, "require_space", lambda path, minimum: None)


def archive(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as result:
        for name, content in files.items():
            result.writestr(name, content)
    return data.getvalue()


def manager(tmp_path, payload=b"engine"):
    data = archive({"ollama.exe": payload, "lib/a.dll": b"library"})
    digest = hashlib.sha256(data).hexdigest()

    def handler(request):
        if request.url.path.endswith("sha256sum.txt"):
            return httpx.Response(200, text=digest + "  ollama-windows-amd64.zip\n")
        return httpx.Response(200, content=data, headers={"Content-Length": str(len(data))})

    return components.Components(tmp_path, transport=httpx.MockTransport(handler))


def install_ollama(tmp_path):
    install = manager(tmp_path)
    async def run():
        install.start("ollama")
        await install.task
    asyncio.run(run())
    assert install.job["state"] == "done"
    return components.component_directory(tmp_path, "ollama")


def seed_version(base, name, payload):
    directory = base / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "ollama.exe").write_bytes(payload)
    return directory


def test_install_keeps_previous_version_for_rollback(tmp_path):
    first = install_ollama(tmp_path)
    # Only a manually removed pointer allows a second install today.
    (tmp_path / "components/ollama/ready.json").unlink()
    second = install_ollama(tmp_path)
    assert second != first
    kept = json.loads((tmp_path / "components/ollama/previous.json").read_text())
    assert kept == {"directory": first.name}
    rolled = components.previous_directory(tmp_path, "ollama")
    assert rolled == first
    assert (rolled / "ollama.exe").read_bytes() == b"engine"


def test_prune_keeps_active_previous_and_newest_extra(tmp_path):
    base = tmp_path / "components/ollama"
    active = seed_version(base, "a" * 16, b"active")
    previous = seed_version(base, "b" * 16, b"previous")
    newest = seed_version(base, "c" * 16, b"newest")
    oldest = seed_version(base, "d" * 16, b"oldest")
    old = time.time() - 7200
    for directory in (active, previous, newest, oldest):
        os.utime(directory, (old, old))
    os.utime(newest, (time.time(), time.time()))
    (base / "ready.json").write_text(json.dumps({"directory": active.name}))
    (base / "previous.json").write_text(json.dumps({"directory": previous.name}))

    components.prune_components(tmp_path)

    assert active.is_dir() and previous.is_dir() and newest.is_dir()
    assert not oldest.exists()


def test_prune_reaps_only_old_staging_dirs(tmp_path):
    base = tmp_path / "components/piper"
    base.mkdir(parents=True)
    fresh = base / ("e" * 16 + ".partial")
    fresh.mkdir()
    stale = base / ("f" * 16 + ".partial")
    stale.mkdir()
    old = time.time() - 90000
    os.utime(stale, (old, old))

    components.prune_components(tmp_path)

    assert fresh.exists()
    assert not stale.exists()


def test_rollback_swaps_pointers_and_refuses_without_previous(tmp_path):
    base = tmp_path / "components/ollama"
    active = seed_version(base, "a" * 16, b"current")
    previous = seed_version(base, "b" * 16, b"previous")
    (base / "ready.json").write_text(json.dumps({"directory": active.name}))
    (base / "previous.json").write_text(json.dumps({"directory": previous.name}))
    manager_ = components.Components(tmp_path)

    async def run():
        return await manager_.rollback("ollama")

    status = asyncio.run(run())
    assert components.component_directory(tmp_path, "ollama") == previous
    assert json.loads((base / "previous.json").read_text()) == {"directory": active.name}
    assert status["job"]["kind"] == "rollback"
    assert status["job"]["state"] == "done"

    # A component without a retained previous version cannot be rolled back.
    (base / "previous.json").unlink()
    with pytest.raises(ValueError, match="откат невозможен"):
        asyncio.run(manager_.rollback("ollama"))


def test_rollback_validates_the_retained_payload(tmp_path):
    base = tmp_path / "components/ollama"
    active = seed_version(base, "a" * 16, b"current")
    broken = base / ("b" * 16)
    broken.mkdir()  # no ollama.exe inside
    (base / "ready.json").write_text(json.dumps({"directory": active.name}))
    (base / "previous.json").write_text(json.dumps({"directory": broken.name}))
    manager_ = components.Components(tmp_path)

    with pytest.raises(ValueError, match="нет движка Ollama"):
        asyncio.run(manager_.rollback("ollama"))
    assert components.component_directory(tmp_path, "ollama") == active
