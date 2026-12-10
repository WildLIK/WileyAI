"""Category overrides: models and components may live on their own drives."""
import asyncio
import hashlib
import io
import zipfile

import httpx
import pytest

from core import components, gguf_download, gigaam
from core.config import components_dir, models_dir


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("WILEYAI_MODELS_DIR", "WILEYAI_COMPONENTS_DIR"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_match_the_data_root(tmp_path):
    assert models_dir(tmp_path) == tmp_path / "models"
    assert components_dir(tmp_path) == tmp_path / "components"


def test_overrides_route_models_and_components(monkeypatch, tmp_path):
    monkeypatch.setenv("WILEYAI_MODELS_DIR", str(tmp_path / "outside-models"))
    monkeypatch.setenv("WILEYAI_COMPONENTS_DIR", str(tmp_path / "outside-components"))
    assert models_dir(tmp_path) == tmp_path / "outside-models"
    assert components_dir(tmp_path) == tmp_path / "outside-components"


@pytest.fixture
def anyio_backend():
    return "asyncio"


PAYLOAD = b"GGUF" + bytes(range(64))
URLS = ("https://primary.test/model.gguf", "https://mirror.test/model.gguf")
MODEL = gguf_download.Source(
    "model.gguf", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest(), URLS
)


class Body(httpx.AsyncByteStream):
    def __init__(self, content):
        self.content = content

    async def __aiter__(self):
        yield self.content


@pytest.mark.anyio
async def test_gguf_cache_lands_in_the_overridden_models_dir(tmp_path, monkeypatch):
    override = tmp_path / "drive-models"
    monkeypatch.setenv("WILEYAI_MODELS_DIR", str(override))

    def handler(request):
        return httpx.Response(200, stream=Body(PAYLOAD))

    path = await gguf_download.download(
        tmp_path, MODEL, lambda *_: None, transport=httpx.MockTransport(handler)
    )
    assert path == override / "gguf-cache" / MODEL.sha256 / MODEL.file
    assert path.read_bytes() == PAYLOAD
    assert not (tmp_path / "models").exists()


def test_gigaam_folder_follows_the_override(tmp_path, monkeypatch):
    monkeypatch.setenv("WILEYAI_MODELS_DIR", str(tmp_path / "drive-models"))
    assert gigaam.folder(tmp_path) == tmp_path / "drive-models" / "gigaam" / "v3-e2e-rnnt"


def test_component_install_lands_in_the_overridden_components_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(components.shutil, "which", lambda name: None)
    monkeypatch.setattr(components, "PROJECT", tmp_path)
    monkeypatch.setattr(components, "require_space", lambda path, minimum: None)
    override = tmp_path / "drive-components"
    monkeypatch.setenv("WILEYAI_COMPONENTS_DIR", str(override))
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as result:
        result.writestr("ollama.exe", b"engine")
        result.writestr("lib/a.dll", b"library")
    payload = data.getvalue()
    digest = hashlib.sha256(payload).hexdigest()

    def handler(request):
        if request.url.path.endswith("sha256sum.txt"):
            return httpx.Response(200, text=digest + "  ollama-windows-amd64.zip\n")
        return httpx.Response(200, content=payload, headers={"Content-Length": str(len(payload))})

    install = components.Components(tmp_path, transport=httpx.MockTransport(handler))
    async def run():
        install.start("ollama")
        await install.task

    asyncio.run(run())
    assert install.job["state"] == "done"
    directory = components.component_directory(tmp_path, "ollama")
    assert directory == override / "ollama" / directory.name
    assert (directory / "ollama.exe").read_bytes() == b"engine"
    assert not (tmp_path / "components").exists()
