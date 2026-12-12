"""N01 transport control. Real compatible SSE client, loopback fixture, local Piper, no playback."""
import argparse
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core import providers
from core.config import Settings
from core.voice import Voice

PROMPT = [{"role": "user", "content": "Контрольная фраза."}]
REPLY = "Проверка завершена."


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        size = int(self.headers.get("Content-Length", "0"))
        if self.path != "/v1/chat/completions" or self.headers.get("Authorization") or not 0 < size < 2048:
            return self.send_error(400)
        request = json.loads(self.rfile.read(size))
        if request.get("messages") != PROMPT or not request.get("stream") or request.get("model") != "fixture":
            return self.send_error(400)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        if self.server.delay:
            time.sleep(self.server.delay / 1000)
        data = json.dumps({"choices": [{"delta": {"content": REPLY}}]})
        self.wfile.write(f"data: {data}\n\ndata: [DONE]\n\n".encode("ascii"))


async def run(folder, server):
    voice = Voice(ROOT / "data")
    if not voice.piper.installed("irina"):
        raise RuntimeError("Requires locally installed Piper irina")
    failures = 0
    with (folder / "http.jsonl").open("x", encoding="utf-8") as file:
        for i in range(-1, 30):
            for delay in ([0] if i < 0 else (0, 25) if i % 2 == 0 else (25, 0)):
                server.delay = delay
                row = {"i": i, "kind": f"http-{delay}", "error": None}
                start = time.perf_counter_ns()
                token = providers.transport_metrics.set(row)
                try:
                    settings = Settings(provider="compatible", model="fixture",
                                        base_url=f"http://127.0.0.1:{server.server_port}/v1")
                    before = time.perf_counter_ns()
                    text = "".join([piece async for piece in providers.chat(settings, PROMPT)])
                    received = time.perf_counter_ns()
                    if text != REPLY:
                        raise ValueError("Mismatched fixture response")
                    audio = voice.synthesize(text, "irina", engine="piper")
                    end = time.perf_counter_ns()
                    if audio[:4] != b"RIFF" or len(audio) <= 44:
                        raise ValueError("Invalid WAV")
                    row.update(settings_ms=(before - start) / 1e6,
                               provider_ms=(received - before) / 1e6,
                               tts_ms=(end - received) / 1e6, wav_ms=(end - start) / 1e6)
                except Exception as exc:
                    row["error"] = type(exc).__name__
                    failures += 1
                finally:
                    providers.transport_metrics.reset(token)
                    print(json.dumps(row), file=file, flush=True)
    if failures:
        raise RuntimeError(f"{failures} errors, see http.jsonl")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    folder = Path(tempfile.mkdtemp(prefix="http-", dir=cli.parse_args().output))
    print(folder, flush=True)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server, patch.object(providers, "get_key", return_value=""):
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            asyncio.run(run(folder, server))
        finally:
            server.shutdown()
            thread.join()
