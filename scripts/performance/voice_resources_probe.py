"""Out-of-process sampler for one QA process tree. Never enumerate user profiles."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.monitor import gpu_snapshot, process_metrics


def snapshot(root, previous, gpu=False):
    now = time.monotonic()
    current, rows = {}, []
    for process in [root, *root.children(recursive=True)]:
        try:
            identity, sample, row = process_metrics(process, previous, now, os.cpu_count() or 1)
            current[identity] = sample
            io = process.io_counters()
            row.update(pid=identity[0], created=identity[1], cpu_s=sample[1],
                       threads=process.num_threads(), handles=process.num_handles(),
                       read_bytes=io.read_bytes, write_bytes=io.write_bytes,
                       switches=sum(process.num_ctx_switches()))
            if gpu:
                row["uss"] = process.memory_full_info().uss
            rows.append(row)
        except psutil.Error:
            continue
    result = dict(monotonic=now, processes=rows, available=psutil.virtual_memory().available)
    if gpu:
        devices = gpu_snapshot()
        result["gpu_system"] = devices["devices"]
        result["gpu_tree_bytes"] = {p["pid"]: devices["processes"][p["pid"]]
                                    for p in rows if p["pid"] in devices["processes"]}
    return result, current


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pid", type=int)
    cli.add_argument("seconds", type=float)
    cli.add_argument("output", type=Path)
    cli.add_argument("--interval", type=float, default=5)
    args = cli.parse_args()
    root = psutil.Process(args.pid)
    start = time.monotonic()
    prior = {}
    with args.output.open("x", encoding="utf-8") as output:
        for i in range(1_000_000):
            if not root.is_running():
                break
            point, prior = snapshot(root, prior, i % 3 == 0)
            print(json.dumps(point), file=output, flush=True)
            if point["monotonic"] - start >= args.seconds:
                break
            time.sleep(max(0, start + (i + 1) * args.interval - time.monotonic()))
