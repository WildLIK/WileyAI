"""Paired Windows ASR/command/TTS bench. Synthetic PCM only, no OS actions or remote APIs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, ExitStack, nullcontext
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import secrets
from statistics import median
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import uuid
import wave

import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core import gigaam
from core.monitor import gpu_snapshot
from core.peer_memory import Exchange, configure, exchange
from core.voice import Voice

PROMPTS = {
    "music": "Следующий трек.", "time": "Который час?", "wake": "Вайли, который час?",
    "neg": "Не открывай браузер.", "local": "Объясни, что такое инерция.",
    "volume": "Сделай музыку потише.",
}


def fixtures(directory, speaker):
    import numpy as np
    # Persist only locally generated reference signals. The same bytes feed every arm.
    audio = {}
    for key, text in PROMPTS.items():
        wav = speaker.synthesize(text, "irina", engine="piper")
        samples = gigaam.decode_audio(wav)
        audio[key] = samples
    audio["long"] = np.tile(np.concatenate((audio["music"], np.zeros(16000, np.float32))), 13)
    audio["zero"] = np.zeros(32000, np.float32)
    result = {}
    for key, samples in audio.items():
        stream = io.BytesIO()
        with wave.open(stream, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        result[key] = stream.getvalue()
        (directory / (key + ".wav")).write_bytes(result[key])
    return result


@contextmanager
def background(store, mode):
    """Bound the write rate, use actual Store/FTS transactions or peer handler (no network)."""
    if mode == "quiet":
        yield [0]
        return
    stop, ready = threading.Event(), threading.Event()
    work = [0]
    peer = "0" * 31 + "1"
    if mode == "sync":
        configure(store, peer, ["fact"])
        request = Exchange(version=1, category="fact")

    def worker():
        nonlocal request
        while not stop.is_set():
            if mode == "index":
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for _ in range(8):
                        store._write_memory(db, f"Карточка стенда QA {work[0]}", "fact")
                        work[0] += 1
            elif mode == "sync":
                page = exchange(store, peer, request)
                request = Exchange(version=1, category="fact", cursor=page["cursor"], epoch=page["epoch"])
                work[0] += 1
            elif mode == "cpu":
                # Competing native CPU work releases the GIL. This is a stress case only.
                import hashlib
                hashlib.pbkdf2_hmac("sha256", b"fixture", b"background", 80000)
                work[0] += 1
            else:
                raise ValueError(mode)
            ready.set()
            stop.wait(0.02 if mode != "cpu" else 0)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker)
        try:
            if not ready.wait(5):
                raise RuntimeError("Workload could not start")
            yield work
        finally:
            stop.set()
            future.result(timeout=10)


def stats(values):
    seq = sorted(values)
    if not seq:
        return {"n": 0}
    out = {"n": len(seq), "min": seq[0], "p50": median(seq), "max": seq[-1]}
    for p, limit in ((95, 30), (99, 200)):
        if len(seq) >= limit:
            out[f"p{p}"] = seq[math.ceil(p / 100 * len(seq)) - 1]
    return out


def measure(args, directory):
    from fastapi.testclient import TestClient
    from core import api, providers
    import onnx_asr
    import onnxruntime as rt
    token = secrets.token_hex(24)
    app = api.create_app(directory / "qa", token)
    store = app.state.store
    store.patch_settings(dict(voice_diagnostics=True, stt_model=gigaam.MODEL_ID, tts_engine="piper",
                              tts_voice="irina", allow_app_open=False, task_understanding=False,
                              plan_understanding=False, intent_gate=False, music_player="auto"))
    voice = app.state.monitor.voice
    voice.piper.root = args.model_root / "models/piper"
    clips = fixtures(directory, Voice(args.model_root)) if not args.replay else {
        k: (args.replay / (k + ".wav")).read_bytes() for k in [*PROMPTS, "long", "zero"]}
    proc = psutil.Process()
    meta = {"audio_sha256": {k: sha256(v).hexdigest() for k, v in clips.items()},
            "gigaam": gigaam.REVISION, "vad": gigaam.VAD_REVISION, "onnxruntime": rt.__version__,
            "python": sys.version, "gpu_system": gpu_snapshot()["devices"]}
    t = time.perf_counter()
    with patch.object(onnx_asr, "load_vad", wraps=onnx_asr.load_vad) as loader:
        voice._load_stt(gigaam.MODEL_ID)
    meta["load_ms"] = (time.perf_counter() - t) * 1000
    model = voice.models[gigaam.MODEL_ID]
    # Reference the installed production VAD, and vary only the VAD session for the other arm.
    production = loader.call_args.kwargs["sess_options"].intra_op_num_threads
    if production not in (1, 8):
        raise RuntimeError("Unexpected baseline VAD thread count")
    vads = {production: model.vad}
    other = 1 if production == 8 else 8
    opts = rt.SessionOptions()
    opts.intra_op_num_threads = other
    opts.inter_op_num_threads = 1
    vads[other] = onnx_asr.load_vad("silero", gigaam.folder(args.model_root) / "vad",
                                   providers=["CPUExecutionProvider"], sess_options=opts)
    meta.update(production=production, rss=proc.memory_info().rss, uss=proc.memory_full_info().uss,
                threads=proc.num_threads(), cpu_count=os.cpu_count())
    (directory / "metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    calls = {"model": 0, "action": 0}

    def forbidden(*args, **kwargs):
        calls["model"] += 1
        raise AssertionError("Unexpected provider call")

    def execute(request, *args, **kwargs):
        if request.action != "next":
            raise AssertionError("Unexpected action")
        calls["action"] += 1
        return {"text": "Переключаю.", "status": "confirmed", "spoken": "Переключаю."}

    def run(client, arm, mode, i, counter, diagnostic=True):
        row = dict(turn_id=str(uuid.uuid4()), mode=mode, vad=arm, i=i, error=None, trace=diagnostic)
        before = calls.copy()
        model.vad = vads[arm]
        count = counter[0]
        start, cpu = time.perf_counter_ns(), time.process_time_ns()

        def elapsed():
            return (time.perf_counter_ns() - start) / 1e6

        try:
            trace = {"turn_id": row["turn_id"]} if diagnostic else {}
            stt = client.post("/voice/transcribe", files={"file": ("sample.wav", clips["music"])},
                              data={"trace": "true", **trace}).raise_for_status().json()
            row.update(stt_ms=elapsed(), stt_cpu_ms=(time.process_time_ns() - cpu) / 1e6)
            if diagnostic and stt["diagnostics"].get("turn_id") != row["turn_id"]:
                raise ValueError("STT lost turn identity")
            if stt["text"].lower().strip(".!? ") != "следующий трек":
                raise ValueError("Transcript mismatch")
            chat = client.post("/chat", json={"text": stt["text"], "mode": "conversation",
                               "request_id": row["turn_id"], "recognition_id": stt["recognition_id"]})
            events = [json.loads(line[6:]) for line in chat.raise_for_status().text.splitlines()
                      if line.startswith("data: ")]
            result = next(e["action"] for e in events if e["type"] == "speech_result")
            row["route_ms"] = elapsed() - row["stt_ms"]
            if result["status"] != "confirmed" or not result["spoken"]:
                raise RuntimeError("Unconfirmed fixture")
            row["timing"] = {k: v for e in events if e["type"] == "voice_timing"
                             for k, v in e.items() if k.endswith("_ms") and isinstance(v, (int, float))}
            began = elapsed()
            audio = client.post("/voice/synthesize", json={"text": result["spoken"], "engine": "piper",
                                "voice": "irina", **trace,
                                "request_id": str(uuid.uuid4())}).raise_for_status()
            row.update(wav_ms=elapsed(), cpu_ms=(time.process_time_ns() - cpu) / 1e6)
            row["tts_ms"] = row["wav_ms"] - began
            if "X-Wiley-First-PCM-Ms" in audio.headers:
                row["first_pcm_server_ms"] = float(audio.headers["X-Wiley-First-PCM-Ms"])
            if diagnostic != ("first_pcm_server_ms" in row) or diagnostic != bool(row["timing"]):
                raise RuntimeError("Missing or unexpected diagnostic metadata")
            if len(audio.content) <= 44 or audio.content[:4] != b"RIFF":
                raise RuntimeError("Invalid fixture TTS")
        except Exception as exc:
            row["error"] = type(exc).__name__
        row.update(calls={k: calls[k] - before[k] for k in calls}, work=counter[0] - count,
                   rss=proc.memory_info().rss, threads=proc.num_threads(), handles=proc.num_handles())
        return row

    rows = []
    with ExitStack() as stack:
        stack.enter_context(patch.object(app.state.media, "execute", execute))
        for name in ("chat", "structured"):
            stack.enter_context(patch.object(providers, name, forbidden))
        client = stack.enter_context(TestClient(app, headers={"Authorization": "Bearer " + token}))
        log = stack.enter_context((directory / "turns.jsonl").open("x", encoding="utf-8"))
        for arm in (8, 1):
            row = run(client, arm, "first", -1, [0])
            print(json.dumps(row), file=log, flush=True)
            print(row, flush=True)
            if row["error"]:
                raise RuntimeError("Warmup failed")
        for mode in args.workloads:
            if mode == "journal":
                for i in range(args.repeats):
                    for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                        # Same SQL schema and model, only the lifetime of the WAL handle changes.
                        manager = nullcontext() if enabled else patch.object(
                            type(store), "voice_command_window", lambda self: nullcontext())
                        with manager:
                            time.sleep(.08)
                            row = run(client, production, "journal-on" if enabled else "journal-off", i, [0])
                            rows.append(row)
                            print(json.dumps(row), file=log, flush=True)
                continue
            if mode == "trace":
                for i in range(args.repeats):
                    for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                        store.patch_settings({"voice_diagnostics": enabled})
                        time.sleep(.08)
                        row = run(client, production, "trace-on" if enabled else "trace-off", i, [0], enabled)
                        rows.append(row)
                        print(json.dumps(row), file=log, flush=True)
                store.patch_settings({"voice_diagnostics": True})
                continue
            with background(store, mode) as counter:
                for i in range(args.repeats):
                    for arm in ((8, 1) if i % 2 == 0 else (1, 8)):
                        time.sleep(.08)
                        row = run(client, arm, mode, i, counter)
                        rows.append(row)
                        print(json.dumps(row), file=log, flush=True)
            print(mode, counter[0], flush=True)
    quality = {}
    for key, wav in clips.items():
        quality[key] = {}
        for arm in (8, 1):
            model.vad = vads[arm]
            t = time.perf_counter()
            text = voice.transcribe(wav, gigaam.MODEL_ID)
            quality[key][arm] = {"ms": (time.perf_counter() - t) * 1000, "chars": len(text),
                                 "hash": sha256(text.encode()).hexdigest(),
                                 "exact": text.casefold().strip(".?! ") == PROMPTS.get(key, "").casefold().strip(".?! "),
                                 "next_count": text.casefold().count("следующ")}
    summary = {"quality": quality, "conditions": {}}
    for mode in sorted({row["mode"] for row in rows}):
        for arm in (8, 1):
            group = [r for r in rows if r["vad"] == arm and r["mode"] == mode]
            if not group:
                continue
            summary["conditions"][f"{mode}-{arm}"] = dict(
                attempts=len(group), errors=sum(bool(r["error"]) for r in group),
                model_calls=sum(r["calls"]["model"] for r in group),
                actions=sum(r["calls"]["action"] for r in group),
                **{k: stats([r[k] for r in group if k in r]) for k in
                   ("stt_ms", "route_ms", "tts_ms", "wav_ms", "cpu_ms", "stt_cpu_ms", "rss")})
    (directory / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if any(r["error"] or r["calls"] != {"action": 1, "model": 0} for r in rows):
        raise SystemExit("Some turns failed. See raw rows.")
    if any(v[8]["hash"] != v[1]["hash"] for v in quality.values()):
        raise SystemExit("Different recognition results")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--model-root", type=Path, default=ROOT / "data")
    cli.add_argument("--replay", type=Path, help="Reuse a previous synthetic WAV set")
    cli.add_argument("--workloads", nargs="+", choices=["quiet", "index", "sync", "cpu", "trace", "journal"],
                     default=["quiet", "index", "sync", "cpu"])
    cli.add_argument("--repeats", type=int, default=30)
    params = cli.parse_args()
    if not 1 <= params.repeats <= 500 or (psutil.cpu_count(logical=False) or 0) < 8:
        cli.error("Use 1–500 repeats on a host with at least eight physical cores")
    folder = Path(tempfile.mkdtemp(prefix="voice-", dir=params.output))
    print(folder, flush=True)
    os.environ.update(WILEYAI_DATA_DIR=str(folder / "qa"), WILEYAI_TEST="1",
                      WILEYAI_MODELS_DIR=str(params.model_root.resolve() / "models"), HF_HUB_OFFLINE="1")
    if not gigaam.installed(params.model_root) or not Voice(params.model_root).piper.installed("irina"):
        cli.error("Install GigaAM and Piper irina first. This probe cannot download models.")
    measure(params, folder)
