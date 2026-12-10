"""Measure real local volume intent parsing and the same parser behind a persistent sidecar."""
import json
from pathlib import Path
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core.device_audio import resolve

CASES = ("Уайли, сделай потише", "Уайли, сделай погромче", "не меняй громкость")


def classify(text):
    intent = resolve(text)
    return None if intent is None else str(intent)


def run():
    rows = {}
    if "--worker" in sys.argv:
        for line in sys.stdin:
            print(json.dumps(classify(json.loads(line)), ensure_ascii=True), flush=True)
        return
    expected = [classify(s) for s in CASES]
    assert expected[0] and expected[1] and expected[2] is None
    child = subprocess.Popen([sys.executable, __file__, "--worker"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8")
    try:
        def rpc(text):
            child.stdin.write(json.dumps(text) + "\n")
            child.stdin.flush()
            return json.loads(child.stdout.readline())
        for mode, fn in (("in_process", classify), ("pipe_sidecar", rpc)):
            timing = []
            for i in range(660):
                pos = i % len(CASES)
                start = time.perf_counter_ns()
                actual = fn(CASES[pos])
                elapsed = time.perf_counter_ns()-start
                assert actual == expected[pos]
                if i >= 60:
                    timing.append(elapsed / 1000)
            rows[mode] = {"calls": len(timing), "p50_us": statistics.median(timing),
                          "p95_us": statistics.quantiles(timing, n=100, method="inclusive")[94]}
    finally:
        child.stdin.close()
        child.wait(timeout=8)
        assert child.returncode == 0
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    run()
