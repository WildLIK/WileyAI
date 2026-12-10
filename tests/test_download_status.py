import hashlib

import httpx

from core.download_status import transfer


def test_resumable_voice_transfer_uses_the_existing_prefix_on_next_source(tmp_path):
    prefix = b"a" * 1024**2
    payload = prefix + b"end"
    requests = []
    events = []
    primary = "https://primary.test/voice.onnx"
    mirror = "https://mirror.test/voice.onnx"

    class Body(httpx.SyncByteStream):
        def __iter__(self):
            yield prefix
            raise httpx.ReadError("lost connection")

    def stream(request):
        requested_range = request.headers.get("range")
        requests.append((str(request.url), requested_range))
        if str(request.url) == primary:
            return httpx.Response(200, stream=Body())
        return httpx.Response(
            206, headers={"content-range": f"bytes {len(prefix)}-{len(payload) - 1}/{len(payload)}"},
            content=b"end",
        )

    result = tmp_path / "voice.onnx"
    with httpx.Client(transport=httpx.MockTransport(stream)) as client:
        transfer(client, result, (primary, mirror), size=len(payload),
                 digest=hashlib.sha256(payload).hexdigest(), limit=len(payload),
                 report=lambda *event: events.append(event))
    assert requests == [(primary, None), (mirror, f"bytes={len(prefix)}-")]
    assert events[-1] == ("verifying", len(payload), len(payload), "mirror.test")
    assert result.read_bytes() == payload
    assert not result.with_suffix(".onnx.part").exists()
