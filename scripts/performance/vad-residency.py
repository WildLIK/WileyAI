"""Price warm vs recreated ONNX sessions on a kept PCM fragment. No model or threshold changes."""
import argparse
import json
from pathlib import Path
import statistics
import sys
import time

import onnxruntime as ort
import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "local/wakeword26b/next18"))
import evaluate18 as replay


def measure(reuse):
    process = psutil.Process()
    clip = replay.pad(replay.prepare()[0][1])
    options = ort.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    model = ROOT / "assets/voice/silero_vad_v5.onnx"

    def create():
        return ort.InferenceSession(str(model), sess_options=options, providers=["CPUExecutionProvider"])

    initial = process.memory_info().rss
    session = None
    runtimes = []
    endpoints = []
    for _ in range(20):
        start = time.perf_counter()
        if session is None:
            session = create()
        onset, last, begin, end, _ = replay.endpoint(replay.silero_events(session, clip), len(clip))
        runtimes.append((time.perf_counter()-start)*1000)
        endpoints.append((onset, last, begin, end))
        if not reuse:
            session = None
    assert len(set(endpoints)) == 1 and endpoints[0][0] is not None
    return {"cache": reuse, "first_ms": runtimes[0], "median_followup_ms": statistics.median(runtimes[1:]),
            "rss_delta_mib": (process.memory_info().rss-initial)/2**20, "endpoint_samples": endpoints[0]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reuse", action="store_true")
    print(json.dumps(measure(parser.parse_args().reuse)))
