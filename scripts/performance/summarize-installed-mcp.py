"""Calculate paired installed measurement percentiles from the CI artifact."""

import json
from pathlib import Path
from statistics import median, quantiles
import sys


def summary(values):
    if not values:
        return None
    return {"n": len(values), "p50": median(values),
            "p95": quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 else values[0]}


def summarize(data):
    blocks = data["pairs"]
    table = {}
    for mode in ("python", "rust"):
        runs = [block[mode] for block in blocks]
        table[mode] = {
            "first_receipt_ms": summary([run["rows"][0]["receiptMs"] for run in runs]),
            "warm_receipt_ms": summary([row["receiptMs"] for run in runs for row in run["rows"][1:]]),
            "startup_ms": summary([run["startupMs"] for run in runs]),
            "pre_trial_system_busy_percent": summary([100 * run["systemBusy"] for run in runs if "systemBusy" in run]),
            "tree_rss_mib": summary([run["tree"]["peak_rss_bytes"] / 2**20 for run in runs]),
            "tree_cpu_s": summary([run["tree"]["cpu_seconds"] for run in runs]),
            "turns_per_s": summary([5000 / run["elapsedMs"] for run in runs]),
            "speech_alone_ms": summary([voice["aloneMs"] for run in runs for voice in run["voiceRows"]]),
            "speech_concurrent_ms": summary([voice["concurrentMs"] for run in runs for voice in run["voiceRows"]]),
            "concurrent_receipt_ms": summary([voice["document"]["receiptMs"] for run in runs for voice in run["voiceRows"]]),
            "blocks_with_native_child": sum(bool(run["tree"]["rust_images"]) for run in runs),
            "blocks_without_speech": sum(run["voiceUnavailable"] for run in runs),
        }
    return {"revision": data.get("revision"), "pairs": len(blocks), "hardware": data["cpu"],
            "voice_engine": data.get("voiceEngine"), "voice_blocked": data.get("voiceBlocked"),
            "sapi_preflight_error": data.get("sapiError"), "measurements": table}


if __name__ == "__main__":
    path = Path(sys.argv[1])
    output = summarize(json.loads(path.read_text(encoding="utf-8")))
    print(json.dumps(output, indent=2))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
