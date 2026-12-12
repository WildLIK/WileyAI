"""Exercise the actual local provider with an independent, caller-owned Ollama QA cache."""
import argparse
import asyncio
from contextlib import contextmanager, aclosing
from pathlib import Path
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import httpx
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import providers
from core.config import Settings
from voice_resources_probe import snapshot

MODEL = "qwen3:0.6b"


@contextmanager
def isolated_server(binary, cache, directory):
    # Copy only this one synthetic QA manifest and its blobs. No existing server is contacted.
    rel = Path("manifests-v2/ollama.com/library/qwen3/0.6b")
    dest = directory / "models"
    manifest = json.loads((cache / rel).read_text(encoding="utf-8"))
    (dest / rel).parent.mkdir(parents=True)
    (dest / "blobs").mkdir()
    shutil.copyfile(cache / rel, dest / rel)
    import hashlib
    import re
    for part in [manifest["config"], *manifest["layers"]]:
        if not re.fullmatch("sha256:[a-f0-9]{64}", part["digest"]):
            raise ValueError("Invalid local blob id")
        blob = Path("blobs") / part["digest"].replace(":", "-")
        shutil.copyfile(cache / blob, dest / blob)
        with (dest / blob).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != part["digest"][7:]:
                raise RuntimeError("Blob verification failed")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    addr = f"127.0.0.1:{port}"
    env = dict(os.environ, OLLAMA_HOST=addr, OLLAMA_MODELS=str(dest), OLLAMA_NO_CLOUD="1",
               OLLAMA_NOPRUNE="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1",
               CUDA_VISIBLE_DEVICES="-1")
    child = subprocess.Popen([str(binary), "serve"], env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        owner = psutil.Process(child.pid)
        with httpx.Client(base_url="http://" + addr, trust_env=False, timeout=5) as client:
            for _ in range(120):
                if child.poll() is not None:
                    raise RuntimeError("QA service exited")
                if any(c.laddr.port == port and c.status == "LISTEN" for c in owner.net_connections("tcp")):
                    break
                time.sleep(.25)
            else:
                raise TimeoutError("QA listener unavailable")
            version = client.get("/api/version").raise_for_status().json()["version"]
            tags = client.get("/api/tags").raise_for_status().json()["models"]
            tag = next(t for t in tags if t["name"] == MODEL and t["size"] and not t.get("remote_model"))
            print(version, tag["digest"], flush=True)
            yield owner, client, {"version": version, "digest": tag["digest"], "model": MODEL}
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=10)


async def measure(client, owner, directory, meta, repeats, long_tokens, paragraph):
    settings = Settings(model=MODEL, base_url=str(client.base_url).rstrip("/"),
                        provider="ollama", context_tokens=2048, temperature=0)
    queries = {
        "short": ("Что такое инерция? Дай короткое определение одним предложением.", 32),
        "long": ("Напиши один абзац из пяти предложений о том, что такое инерция и почему в автобусе есть поручни. Без списков."
                 if paragraph else "Объясни инерцию на трёх примерах из повседневной жизни.", long_tokens),
        "cancel": ("Перечисли числа от одного до ста через запятую.", 128),
    }
    meta["paragraph"] = paragraph
    prior = {}
    errors = 0
    with (directory / "local.jsonl").open("x", encoding="utf-8") as log:
        for i in range(-1, repeats):
            kinds = ["short"] if i == -1 else ["short", "long", "cancel"]
            for key in kinds:
                prompt, budget = queries[key]
                row = dict(kind=key, i=i, chunks=0, error=None, budget=budget)
                t = time.perf_counter_ns()
                def ms():
                    return (time.perf_counter_ns() - t) / 1e6
                try:
                    output = providers.chat(settings, [{"role": "user", "content": prompt}], max_tokens=budget)
                    async with asyncio.timeout(45), aclosing(output):
                        async for text in output:
                            if not text:
                                continue
                            if not row["chunks"]:
                                row["ttft_ms"] = ms()
                            row["chunks"] += 1
                            if key == "cancel" and row["chunks"] == 2:
                                row["cancel_at_ms"] = ms()
                                break
                    row["end_ms"] = ms()
                    if "cancel_at_ms" in row:
                        row["stream_close_ms"] = row["end_ms"] - row["cancel_at_ms"]
                    if not row["chunks"] or (key == "cancel" and "cancel_at_ms" not in row):
                        raise RuntimeError("No requested output")
                except Exception as exc:
                    row["error"] = type(exc).__name__
                    row["end_ms"] = ms()
                    errors += 1
                row["resources"], prior = snapshot(owner, prior, i == -1 or i % 10 == 0 and key == "short")
                print(json.dumps(row), file=log, flush=True)
                if i == -1:
                    if row["error"]:
                        raise RuntimeError("Local model failed")
                    models = client.get("/api/ps").raise_for_status().json()["models"]
                    meta["vram"] = next(m["size_vram"] for m in models if m["name"] == MODEL)
                    (directory / "model.json").write_text(json.dumps(meta))
                    print("Cold", row["ttft_ms"], meta["vram"], flush=True)
                if key == "cancel":
                    await asyncio.sleep(.2)
    if errors:
        raise RuntimeError(f"{errors} failed local attempts, see local.jsonl")


async def compare_clips(client, owner, directory, clips, repeats):
    """Same synthetic GigaAM input and Qwen query with and without Store/FTS writes."""
    import runpy
    from core import gigaam
    from core.storage import Store
    from core.voice import Voice

    suite = runpy.run_path(str(Path(__file__).with_name("voice-turn.py")))
    store = Store(directory / "index-qa")
    voice = Voice(directory / "speech-qa")
    weights = Path(__file__).resolve().parents[2] / "data/models"
    os.environ["WILEYAI_MODELS_DIR"] = str(weights)
    voice.piper.root = weights / "piper"
    voice.prepare(gigaam.MODEL_ID, "piper", "irina")
    settings = Settings(model=MODEL, base_url=str(client.base_url).rstrip("/"),
                        provider="ollama", context_tokens=2048, temperature=0)
    fixtures = {key: (clips / (key + ".wav")).read_bytes() for key in ("time", "local")}
    if any(len(wav) > 160000 for wav in fixtures.values()):
        raise ValueError("Expected short synthetic fixtures")
    prior = {}
    errors = 0
    with (directory / "local.jsonl").open("x", encoding="utf-8") as log:
        for i in range(-1, repeats):
            modes = ("quiet",) if i == -1 else (("quiet", "index") if i % 2 == 0 else ("index", "quiet"))
            for mode in modes:
                with suite["background"](store, mode) as counter:
                    for key, wav in fixtures.items():
                        await asyncio.sleep(.08)
                        row = dict(kind=key + "-" + mode, i=i, error=None)
                        count = counter[0]
                        t = time.perf_counter_ns()
                        try:
                            text = voice.transcribe(wav, gigaam.MODEL_ID)
                            row["stt_ms"] = (time.perf_counter_ns() - t) / 1e6
                            if text.lower().strip(".?! ") != suite["PROMPTS"][key].lower().strip(".?! "):
                                raise ValueError("Unexpected transcript")
                            if key == "local":
                                # Fixed short prompt matches the isolated transport probe. No tools or history.
                                question = "Что такое инерция? Дай короткое определение одним предложением."
                                output = providers.chat(settings, [{"role": "user", "content": question}], max_tokens=32)
                                chunks = []
                                begin = time.perf_counter_ns()
                                async with asyncio.timeout(45), aclosing(output):
                                    async for part in output:
                                        if not part:
                                            continue
                                        if not chunks:
                                            row["ttft_ms"] = (time.perf_counter_ns() - begin) / 1e6
                                        chunks.append(part)
                                row.update(chunks=len(chunks), generation_ms=(time.perf_counter_ns() - begin) / 1e6)
                                reply = "".join(chunks)
                            else:
                                # Fixed reply to keep PCM length comparable. No claim of an OS time action.
                                reply = "Сейчас девять часов тридцать минут."
                            started = time.perf_counter_ns()
                            audio = voice.synthesize(reply, "irina", engine="piper")
                            row.update(tts_ms=(time.perf_counter_ns() - started) / 1e6,
                                       end_ms=(time.perf_counter_ns() - t) / 1e6)
                            if not audio.startswith(b"RIFF") or len(audio) < 46:
                                raise ValueError("Empty TTS")
                        except Exception as exc:
                            row["error"] = type(exc).__name__
                            errors += 1
                        row["work"] = counter[0] - count
                        row["resources"], prior = snapshot(owner, prior, False)
                        print(json.dumps(row), file=log, flush=True)
            if i == -1 and errors:
                break
    if errors:
        raise RuntimeError(f"{errors} failed local attempts, see local.jsonl")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("cache", type=Path)
    cli.add_argument("--ollama", type=Path, default=Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe")
    cli.add_argument("--repeats", type=int, default=30)
    cli.add_argument("--long-tokens", type=int, default=768)
    cli.add_argument("--paragraph", action="store_true")
    clips = cli.add_mutually_exclusive_group()
    clips.add_argument("--voice-clips", type=Path, help="Run the real Electron dialog and interrupt the second reply")
    clips.add_argument("--compare-clips", type=Path, help="Paired ASR, local Qwen and TTS with and without memory indexing")
    args = cli.parse_args()
    base = Path(tempfile.mkdtemp(prefix="local-", dir=args.output))
    print(base, flush=True)
    with isolated_server(args.ollama, args.cache, base) as (proc, api, details), patch.object(providers, "get_key", return_value=""):
        if args.compare_clips:
            (base / "model.json").write_text(json.dumps(details))
            asyncio.run(compare_clips(api, proc, base, args.compare_clips, args.repeats))
        elif args.voice_clips:
            (base / "model.json").write_text(json.dumps(details))
            subprocess.run(["node", "scripts/performance/voice-session.mjs", str(args.output),
                            str(args.voice_clips), str(args.repeats), "--dialog"], check=True,
                           env=dict(os.environ, WILEYAI_QA_LOCAL_PORT=str(api.base_url.port)))
        else:
            asyncio.run(measure(api, proc, base, details, args.repeats, args.long_tokens, args.paragraph))
