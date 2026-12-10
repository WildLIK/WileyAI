"""Profile the desktop GigaAM backend with verified local weights and a held archive clip."""
import argparse
import gc
import json
from pathlib import Path
import sys
import time

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from core import gigaam


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--model-root", type=Path, default=ROOT / "data")
    cli.add_argument("--pcm", type=Path, default=ROOT / "local/wakeword26b/next17/fixtures/time.pcm")
    args = cli.parse_args()
    if not gigaam.installed(args.model_root):
        cli.error("Verified Windows weights are required")
    if psutil.virtual_memory().available < 3 * 2**30:
        cli.error("Insufficient free RAM for this optional probe")
    audio = np.fromfile(args.pcm, dtype="<i2").astype(np.float32) / 32768
    proc = psutil.Process()
    rss = lambda: proc.memory_info().rss / 2**20
    before = rss()
    start = time.perf_counter()
    model = gigaam.GigaAM(args.model_root)
    opened = (time.perf_counter() - start)*1000
    loaded = rss()
    rows = []
    try:
        for _ in range(4):
            start = time.perf_counter()
            output = model.transcribe(None, audio=audio)
            elapsed = (time.perf_counter() - start)*1000
            rows.append({"ms": elapsed, "expected_words": "сколько" in output.casefold() and "врем" in output.casefold(),
                         "rss_mib": rss()})
    finally:
        del model
        gc.collect()
    print(json.dumps({"open_ms": opened, "audio_ms": len(audio)/16,
                      "rss_before_mib": before, "rss_loaded_mib": loaded,
                      "rss_after_mib": rss(), "turns": rows}, indent=2))


if __name__ == "__main__":
    main()
