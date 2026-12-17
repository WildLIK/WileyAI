"""Measure an installed Electron process tree. Accept a PID, never a command."""

import json
from pathlib import Path
import sys
import threading
import time

import psutil


def measure(pid):
    app = psutil.Process(pid)
    stop = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(1), stop.set()), daemon=True).start()
    observed = {}
    baseline = {}
    peak = samples = 0
    rust_images = set()
    started = time.monotonic()
    while not stop.is_set():
        rss = 0
        for process in [app, *app.children(recursive=True)]:
            try:
                with process.oneshot():
                    identity = (process.pid, process.create_time())
                    stats = process.cpu_times()
                    observed[identity] = stats.user + stats.system
                    if samples == 0:
                        baseline[identity] = observed[identity]
                    rss += process.memory_info().rss
                    if process.name().lower() == "wiley-mcp-research.exe":
                        rust_images.add(process.exe().lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        peak = max(peak, rss)
        samples += 1
        if samples == 1:
            print("ready", flush=True)
        stop.wait(0.008)
    cpu = sum(value - baseline.get(identity, 0) for identity, value in observed.items())
    print(json.dumps({"peak_rss_bytes": peak, "cpu_seconds": cpu,
                      "processes": len(observed), "samples": samples,
                      "rust_images": sorted(rust_images), "window_seconds": time.monotonic() - started}))


def hold_worker(pid, expected_image):
    app = psutil.Process(pid)
    expected = Path(expected_image)
    expires = time.monotonic() + 8
    worker = None
    print("ready", flush=True)
    try:
        while worker is None and time.monotonic() < expires:
            for process in app.children(recursive=True):
                try:
                    if process.name().lower() == expected.name.lower() and Path(process.exe()) == expected:
                        process.suspend()
                        worker = process
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if worker is None:
                time.sleep(0.001)
        print("held" if worker else "not observed", flush=True)
        if worker is None:
            return
        sys.stdin.read(1)
        print(json.dumps({"worker_gone": not worker.is_running()}), flush=True)
    finally:
        if worker is not None and worker.is_running():
            worker.resume()


if __name__ == "__main__":
    pid = int(sys.argv[1])
    if len(sys.argv) == 3:
        hold_worker(pid, sys.argv[2])
    else:
        measure(pid)
