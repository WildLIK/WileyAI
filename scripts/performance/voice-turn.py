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
import sqlite3
from statistics import median
import sys
import tempfile
import threading
import time
from unittest.mock import patch
import uuid
import wave
import weakref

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
def background(store, mode, *, monitor=None, policy=None, state=None):
    """Bound the write rate, use actual Store/FTS transactions or peer handler (no network)."""
    if mode == "quiet":
        yield [0]
        return
    stop, ready = threading.Event(), threading.Event()
    work = [0, 0]  # committed units, bounded yields
    delivered = set()
    peer = "0" * 31 + "1"
    if mode == "sync":
        configure(store, peer, ["fact"])
        request = Exchange(version=1, category="fact")

    def worker():
        nonlocal request
        if state is not None:
            state.role = mode
        while not stop.is_set():
            # Only between atomic batches. No lock or transaction during the wait.
            if policy is not None and policy.is_set():
                with monitor.lock:
                    busy = any(key.startswith("stt:") for key in monitor.active)
                if busy:
                    work[1] += 1
                    if stop.wait(.005):
                        break
            if mode == "index":
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for i in range(8):
                        store._write_memory(db, f"Карточка стенда QA {work[0] + i}", "fact")
                work[0] += 8
            elif mode == "sync":
                page = exchange(store, peer, request)
                if state is not None:
                    delivered.update(e["id"] for e in page["events"])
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
            if state is not None and mode == "sync":
                # The nested index worker has stopped. Drain to a stable cursor.
                while True:
                    page = exchange(store, peer, request)
                    delivered.update(e["id"] for e in page["events"])
                    if not page["more"]:
                        break
                    if page["cursor"] <= request.cursor:
                        raise RuntimeError("Peer cursor stalled")
                    request = Exchange(version=1, category="fact", cursor=page["cursor"], epoch=page["epoch"])
                with store.db() as db:
                    expected = {r[0] for r in db.execute("SELECT id FROM memories WHERE category='fact'")}
                    indexed = {r[0] for r in db.execute("SELECT id FROM memories_fts WHERE memories_fts MATCH 'QA'")}
                    if expected != delivered or expected != indexed:
                        raise RuntimeError("Memory, FTS and peer delivery differ")
                print("Verified FTS and peer IDs:", len(delivered), flush=True)


@contextmanager
def sql_timings(store, directory):
    """Observe the real connection context manager, including its implicit COMMIT.

    BEGIN IMMEDIATE includes SQLite execution time and is an upper bound on lock
    wait. Count concurrent acquisition attempts separately. Never record SQL.
    """
    connect = sqlite3.connect
    state = threading.local()
    gate = threading.Lock()
    waiting = 0
    records = []
    clock = time.perf_counter_ns

    class Observed(sqlite3.Connection):
        def __init__(self, *args, **kwargs):
            start = clock()
            super().__init__(*args, **kwargs)
            self.opened = clock()
            self.row = dict(role=getattr(state, "role", "request"), at=start,
                            open_ms=(self.opened - start) / 1e6)
            self.began = None

        def execute(self, sql, *args, **kwargs):
            nonlocal waiting
            begin = sql.strip().upper() == "BEGIN IMMEDIATE"
            if begin:
                with gate:
                    self.row["acquiring"] = waiting
                    waiting += 1
            start = clock()
            try:
                return super().execute(sql, *args, **kwargs)
            finally:
                end = clock()
                if begin:
                    with gate:
                        waiting -= 1
                    self.row["begin_ms"] = (end - start) / 1e6
                if "first_ms" not in self.row:
                    self.row.update(before_ms=(start - self.opened) / 1e6, first_ms=(end - start) / 1e6)
                if self.began is None and self.in_transaction:
                    self.began = end

        def __exit__(self, *args):
            writing = self.in_transaction
            start = clock()
            try:
                result = super().__exit__(*args)
            except BaseException:
                self.row["failed"] = True
                raise
            if writing:
                self.row["rollback_ms" if args[0] else "commit_ms"] = (clock() - start) / 1e6
                if self.began is not None:
                    self.row["transaction_ms"] = (clock() - self.began) / 1e6
            return result

        def close(self):
            start = clock()
            super().close()
            self.row.update(close_ms=(clock() - start) / 1e6, end=clock())
            records.append(self.row)

    def observe(path, *args, **kwargs):
        if path == store.path:
            kwargs["factory"] = Observed
        return connect(path, *args, **kwargs)

    try:
        with patch.object(sqlite3, "connect", observe):
            yield state
    finally:
        with (directory / "sql.jsonl").open("x", encoding="utf-8") as out:
            for entry in records:
                print(json.dumps(entry), file=out)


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
        row["start_ns"] = start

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
        row.update(end_ns=time.perf_counter_ns(), calls={k: calls[k] - before[k] for k in calls}, work=counter[0] - count,
                   rss=proc.memory_info().rss, threads=proc.num_threads(), handles=proc.num_handles())
        return row

    def piper_pairs(client):
        from core.voice_resources import release_idle
        store.patch_settings(dict(speak_answers=False, action_speech="brief", profile="balanced",
                                  conversation_smart_turn=False, conversation_wake_required=False,
                                  voice_idle_timeout="profile", stt_environment="normal"))

        def prefetch():
            started = time.perf_counter()
            prepared = client.post("/voice/prepare/piper").raise_for_status().json()["prepared"]
            return prepared, (time.perf_counter() - started) * 1000

        with ThreadPoolExecutor(max_workers=1) as pool:
            for i in range(args.repeats):
                for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                    # Model-cold, process-warm. Advance only Piper's idle age,
                    # then use the real R08 path, including GC and audit.
                    previous = weakref.ref(voice.piper.model)
                    voice.last_used["piper"] -= 901
                    released = client.portal.call(release_idle, store, voice)
                    # The normal 15 s sweep can win this race. Check actual
                    # residency instead of assuming which caller evicted it.
                    if (released not in ([], ["Piper"]) or voice.piper.model is not None
                            or voice.piper.selected or previous() is not None
                            or voice.models.get(gigaam.MODEL_ID) is not model):
                        raise RuntimeError("Piper idle eviction failed")
                    mode = "prefetch" if enabled else "demand"
                    start, cpu = time.perf_counter_ns(), time.process_time_ns()
                    client.post("/voice/prepare", json={"defer_piper": enabled}).raise_for_status()
                    ready = time.perf_counter_ns()
                    free = psutil.virtual_memory().available
                    job = pool.submit(prefetch) if enabled else None
                    # Fixed input window after simulated first PCM. No physical
                    # capture here. Its duration is identical for both arms.
                    time.sleep(args.lead_ms / 1000)
                    cold = run(client, production, mode, i, [0])
                    cold.update(prepare_ms=(ready - start) / 1e6, available=free,
                                total_ms=(cold["end_ns"] - start) / 1e6,
                                total_cpu_ms=(time.process_time_ns() - cpu) / 1e6)
                    if job:
                        cold["prepared"], cold["load_ms"] = job.result(timeout=30)
                    yield cold
                    selected = weakref.ref(voice.piper.model)
                    time.sleep(.08)
                    warm = run(client, production, mode + "-warm", i, [0])
                    if selected() is None or voice.piper.model is not selected():
                        raise RuntimeError("Second turn did not reuse Piper")
                    yield warm
                if (i + 1) % 5 == 0:
                    print("Piper pairs", i + 1, flush=True)
        with store.db() as db:
            evictions = db.execute("SELECT COUNT(*) FROM actions WHERE kind='voice.idle_unload' "
                                   "AND target='Piper' AND status='unloaded'").fetchone()[0]
        if evictions != 2 * args.repeats:
            raise RuntimeError("Unexpected number of audited Piper evictions")
        print("Verified idle evictions", evictions, flush=True)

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
            if mode == "piper":
                print("Piper input window, ms", args.lead_ms, flush=True)
                for row in piper_pairs(client):
                    rows.append(row)
                    print(json.dumps(row), file=log, flush=True)
                print("GPU after Piper", gpu_snapshot()["devices"], flush=True)
                continue
            if mode == "contention":
                policy = threading.Event()
                monitor = app.state.monitor
                with sql_timings(store, directory) as state, \
                        background(store, "sync", monitor=monitor, policy=policy, state=state) as sync, \
                        background(store, "index", monitor=monitor, policy=policy, state=state) as index:
                    for i in range(args.repeats):
                        for enabled in ((False, True) if i % 2 == 0 else (True, False)):
                            if enabled:
                                policy.set()
                            else:
                                policy.clear()
                            time.sleep(.08)
                            initial = (sync[0], sync[1] + index[1])
                            row = run(client, production, "yield" if enabled else "busy", i, index)
                            row.update(pages=sync[0] - initial[0], yields=sync[1] + index[1] - initial[1])
                            rows.append(row)
                            print(json.dumps(row), file=log, flush=True)
                    print("Committed cards / pages", index, sync, flush=True)
                with store.db() as db:
                    if db.execute("SELECT count(*) FROM memories WHERE category='fact'").fetchone()[0] != index[0]:
                        raise RuntimeError("Unexpected card count")
                print("GPU after contention", gpu_snapshot()["devices"], flush=True)
                continue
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
                   ("stt_ms", "route_ms", "tts_ms", "wav_ms", "cpu_ms", "stt_cpu_ms", "rss",
                    "prepare_ms", "total_ms", "total_cpu_ms", "load_ms", "work", "pages", "yields")})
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
    cli.add_argument("--workloads", nargs="+", choices=["quiet", "index", "sync", "cpu", "trace", "journal", "contention", "piper"],
                     default=["quiet", "index", "sync", "cpu"])
    cli.add_argument("--repeats", type=int, default=30)
    cli.add_argument("--lead-ms", type=int, default=1500, help="Fixed first-PCM to STT window for Piper pairs")
    params = cli.parse_args()
    if "contention" in params.workloads and params.workloads != ["contention"]:
        cli.error("Run contention alone so FTS and peer verification start from an empty fixture")
    if "piper" in params.workloads:
        if params.workloads != ["piper"]:
            cli.error("Run Piper alone so no other workload changes the model lifecycle")
        if not hasattr(Voice, "warm_piper"):
            cli.error("Piper prefetch is experimental. Apply scripts/performance/piper-prefetch.patch "
                      "in an isolated QA checkout before running these pairs.")
    if not 0 <= params.lead_ms <= 10000:
        cli.error("Use a 0..10000 ms input window")
    if not 1 <= params.repeats <= 500 or (psutil.cpu_count(logical=False) or 0) < 8:
        cli.error("Use 1–500 repeats on a host with at least eight physical cores")
    folder = Path(tempfile.mkdtemp(prefix="voice-", dir=params.output))
    print(folder, flush=True)
    os.environ.update(WILEYAI_DATA_DIR=str(folder / "qa"), WILEYAI_TEST="1",
                      WILEYAI_MODELS_DIR=str(params.model_root.resolve() / "models"), HF_HUB_OFFLINE="1")
    if not gigaam.installed(params.model_root) or not Voice(params.model_root).piper.installed("irina"):
        cli.error("Install GigaAM and Piper irina first. This probe cannot download models.")
    measure(params, folder)
