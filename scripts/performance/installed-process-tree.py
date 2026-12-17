"""Measure an installed Electron process tree. Accept a PID, never a command."""

import json
import sys
import threading
import time

import psutil


def measure(pid):
    app = psutil.Process(pid)
    stop = threading.Event()
    threading.Thread(target=lambda: (sys.stdin.read(1), stop.set()), daemon=True).start()
    observed = {}
    peak = samples = 0
    rust_images = set()
    started = time.monotonic()
    print("ready", flush=True)
    while not stop.is_set():
        rss = 0
        for process in [app, *app.children(recursive=True)]:
            try:
                with process.oneshot():
                    identity = (process.pid, process.create_time())
                    stats = process.cpu_times()
                    observed[identity] = stats.user + stats.system
                    rss += process.memory_info().rss
                    if process.name().lower() == "wiley-mcp-research.exe":
                        rust_images.add(process.exe().lower())
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        peak = max(peak, rss)
        samples += 1
        stop.wait(0.008)
    print(json.dumps({"peak_rss_bytes": peak, "cpu_seconds": sum(observed.values()),
                      "processes": len(observed), "samples": samples,
                      "rust_images": sorted(rust_images), "window_seconds": time.monotonic() - started}))


if __name__ == "__main__":
    measure(int(sys.argv[1]))
