import hashlib

import httpx
import pytest

from core.gguf_download import Source, download


PAYLOAD = b"GGUF" + bytes(range(64))
URLS = ("https://primary.test/model.gguf", "https://mirror.test/model.gguf")
MODEL = Source("model.gguf", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest(), URLS)


class Body(httpx.AsyncByteStream):
    def __init__(self, content, broken=False):
        self.content = content
        self.broken = broken

    async def __aiter__(self):
        yield self.content
        if self.broken:
            raise httpx.ReadError("connection interrupted")


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_interrupted_download_resumes_on_mirror_and_reuses_verified_cache(tmp_path):
    requests = []
    progress = []
    offset = 13

    def handler(request):
        requests.append((str(request.url), request.headers.get("range")))
        if str(request.url) == URLS[0]:
            return httpx.Response(200, stream=Body(PAYLOAD[:offset], broken=True))
        return httpx.Response(206, headers={"content-range": f"bytes {offset}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}"},
                              stream=Body(PAYLOAD[offset:]))

    transport = httpx.MockTransport(handler)
    path = await download(tmp_path, MODEL, lambda done, total: progress.append((done, total)), transport=transport)
    assert path.read_bytes() == PAYLOAD
    assert requests == [(URLS[0], None), (URLS[1], f"bytes={offset}-")]
    assert progress == [(offset, len(PAYLOAD)), (len(PAYLOAD), len(PAYLOAD))]
    assert await download(tmp_path, MODEL, lambda *_: pytest.fail("file downloaded twice"),
                          transport=transport) == path
    assert len(requests) == 2


@pytest.mark.anyio
async def test_hash_mismatch_is_discarded_before_mirror_and_never_becomes_a_model(tmp_path):
    requests = []

    def handler(request):
        requests.append((str(request.url), request.headers.get("range")))
        return httpx.Response(200, stream=Body(PAYLOAD[:-1] + b"!"))

    with pytest.raises(ValueError, match="Проверенные источники"):
        await download(tmp_path, MODEL, lambda *_: None, transport=httpx.MockTransport(handler))
    assert requests == [(URLS[0], None), (URLS[1], None)]
    assert not list(tmp_path.rglob("*.gguf"))
    assert not list(tmp_path.rglob("*.part"))
