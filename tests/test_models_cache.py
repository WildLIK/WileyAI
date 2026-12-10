"""After a verified import the cached GGUF copy must not sit next to the blob."""
import shutil

import httpx
import pytest

from core import gguf_download
from core.config import Settings
from core.models import ModelJobs

PAYLOAD = b"GGUF" + b"0" * 4096
MODEL = "qwen3:0.6b"


def settings(**updates):
    return Settings(provider="ollama", base_url="http://127.0.0.1:11434", **updates)


def engine(handler):
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://127.0.0.1:11434"
    )


def cache_root(root):
    return root / "models" / "gguf-cache" / gguf_download.MODELS[MODEL].sha256


def fake_download(monkeypatch, root, payload=PAYLOAD):
    from core.config import models_dir

    async def download(models_root, spec, progress, *, transport=None):
        folder = models_dir(models_root) / "gguf-cache" / spec.sha256
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / spec.file
        target.write_bytes(payload)
        return target

    monkeypatch.setattr(gguf_download, "download", download)


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("WILEYAI_MODELS_DIR", raising=False)


@pytest.mark.anyio
async def test_cache_is_removed_once_the_engine_confirms_the_blob(tmp_path, monkeypatch):
    fake_download(monkeypatch, tmp_path)

    def handler(request):
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.method == "POST" and "/api/blobs/" in request.url.path:
            return httpx.Response(201)
        return httpx.Response(200, content=b'{"status": "complete"}\n')

    jobs = ModelJobs(tmp_path)
    monkeypatch.setattr("core.models.client", lambda settings: engine(handler))
    async def run():
        jobs.start(settings(), MODEL, trusted_gguf=True)
        await jobs.tasks[next(iter(jobs.tasks))]

    await run()
    item = next(iter(jobs.jobs.values()))
    assert item["status"] == "done"
    assert not cache_root(tmp_path).exists()
    assert "удалён" in item["detail"]


@pytest.mark.anyio
async def test_cache_is_kept_when_the_setting_or_the_engine_requires_it(tmp_path, monkeypatch):
    fake_download(monkeypatch, tmp_path)

    def handler(request):
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.method == "POST" and "/api/blobs/" in request.url.path:
            return httpx.Response(201)
        return httpx.Response(200, content=b'{"status": "complete"}\n')

    kept = ModelJobs(tmp_path)
    monkeypatch.setattr("core.models.client", lambda settings: engine(handler))
    async def run(jobs, config):
        jobs.start(config, MODEL, trusted_gguf=True)
        await jobs.tasks[next(iter(jobs.tasks))]

    await run(kept, settings(keep_gguf_cache=True))
    item = next(iter(kept.jobs.values()))
    assert cache_root(tmp_path).exists()
    assert "удалён" not in item["detail"]

    # A second import against an engine that never accepted the blob keeps the
    # cache as the only verified copy instead of destroying it.
    shutil.rmtree(cache_root(tmp_path))
    fake_download(monkeypatch, tmp_path)

    def broken(request):
        if request.method == "HEAD":
            return httpx.Response(404)
        if request.method == "POST" and "/api/blobs/" in request.url.path:
            return httpx.Response(500)
        return httpx.Response(400, content=b'{"error": "blob missing"}\n')

    failing = ModelJobs(tmp_path)
    monkeypatch.setattr("core.models.client", lambda settings: engine(broken))
    async def run2():
        failing.start(settings(), MODEL, trusted_gguf=True)
        await failing.tasks[next(iter(failing.tasks))]

    await run2()
    errors = [item for item in failing.jobs.values() if item["status"] == "error"]
    assert len(errors) == 1
    assert cache_root(tmp_path).exists(), "the only verified copy must survive a failed import"


@pytest.mark.anyio
async def test_user_picked_file_is_never_deleted(tmp_path, monkeypatch):
    user_file = tmp_path / "external" / "custom.gguf"
    user_file.parent.mkdir(parents=True)
    user_file.write_bytes(PAYLOAD)

    def handler(request):
        if request.method == "HEAD":
            return httpx.Response(200)
        if request.method == "POST" and "/api/blobs/" in request.url.path:
            return httpx.Response(201)
        return httpx.Response(200, content=b'{"status": "complete"}\n')

    jobs = ModelJobs(tmp_path)
    monkeypatch.setattr("core.models.client", lambda settings: engine(handler))
    async def run():
        jobs.start(settings(), "custom-model", str(user_file))
        await jobs.tasks[next(iter(jobs.tasks))]

    await run()
    assert user_file.exists()
