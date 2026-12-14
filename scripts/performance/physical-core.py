"""Copied as sitecustomize ONLY into a new isolated voice-session --physical profile."""
import json
import io
import os
import sqlite3
import sys
import time
import wave
from pathlib import Path


def install():
    root = Path(os.environ["WILEYAI_DATA_DIR"]).resolve()
    if (os.environ.get("WILEYAI_TEST") != "1" or Path(__file__).resolve().parent != root
            or not root.name.startswith("session-") or (root / "wileyai.db").exists()):
        raise RuntimeError("New QA directory required")

    # Retain shared in-memory databases across the core's short-lived connections.
    connect = sqlite3.connect
    names = {root / name: "file:qa-" + name + "?mode=memory&cache=shared"
             for name in ("wileyai.db", "semantic.db")}
    anchors = [connect(uri, uri=True) for uri in names.values()]

    def memory_db(path, *args, **kwargs):
        key = Path(path).resolve()
        if key not in names:
            raise RuntimeError("Unexpected database in offline measurement")
        return connect(names[key], *args, uri=True, **kwargs)

    sqlite3.connect = memory_db
    from core.voice import Voice
    import numpy as np
    synthesize = Voice.synthesize

    def measured(self, text, speaker, cancel=None, engine="silero", phase=None):
        stamps = {"enter": time.perf_counter_ns()}
        def progress(name):
            if name in ("loading_weights", "synthesizing", "first_pcm"):
                stamps.setdefault(name, time.perf_counter_ns())
            if phase:
                phase(name)
        audio = synthesize(self, text, speaker, cancel, engine, progress)
        stamps["return"] = time.perf_counter_ns()
        # A low-rate power envelope of the synthetic reply only. No PCM on disk.
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise ValueError("Expected mono s16le Piper reply")
            rate = wav.getframerate()
            x = np.frombuffer(wav.readframes(rate * 2), dtype="<i2").astype(float) / 32768
            indices = np.arange(0, len(x) * 100 // rate + 1) * rate // 100
            power = np.diff(np.r_[0., np.cumsum(x * x)][indices]) / np.diff(indices)
            stamps["reference_db"] = np.rint(10 * np.log10(np.maximum(power, 1e-10))).astype(int).tolist()
        with (root / "synthesis.jsonl").open("a", encoding="ascii") as stream:
            print(json.dumps(stamps), file=stream)
        return audio

    Voice.synthesize = measured
    (root / "memory.ready").write_text(str(len(anchors)), encoding="ascii")
    return anchors


if __name__ == "sitecustomize" and "--parent-stdin" in sys.argv:
    try:
        _anchors = install()
    except Exception:
        # Never let site.py swallow an error and fall back to a persistent chat.
        os._exit(78)
