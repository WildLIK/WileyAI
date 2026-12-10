"""Profile fresh and repeat launches of the real loopback core with disposable profiles."""
import argparse
import json
import os
from pathlib import Path
from queue import Queue
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

import psutil

ROOT = Path(__file__).resolve().parents[2]


def sample(process):
    ps = [process, *process.children(recursive=True)]
    out = {"processes": 0, "rss_mib": 0.0, "threads": 0, "cpu_seconds": 0.0,
           "read_mib": 0.0, "write_mib": 0.0}
    for task in ps:
        try:
            with task.oneshot():
                memory, cpu, io = task.memory_info(), task.cpu_times(), task.io_counters()
                out["threads"] += task.num_threads()
            out["processes"] += 1
            out["rss_mib"] += memory.rss / 2**20
            out["cpu_seconds"] += cpu.user + cpu.system
            out["read_mib"] += io.read_bytes / 2**20
            out["write_mib"] += io.write_bytes / 2**20
        except psutil.Error:
            continue
    return out


def launch(profile, idle_seconds):
    token = secrets.token_hex(24)
    env = dict(os.environ, WILEYAI_DATA_DIR=str(profile), WILEYAI_TEST="1", WILEYAI_TOKEN=token)
    started = time.perf_counter()
    proc = subprocess.Popen([sys.executable, "-m", "core"], cwd=ROOT, env=env, text=True,
                            encoding="utf8", errors="replace", stdout=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    tree = psutil.Process(proc.pid)
    announcements = Queue()

    def read():
        for line in proc.stdout:
            if line.startswith("WILEYAI_PORT="):
                announcements.put((line.strip().split("=", 1)[1], time.perf_counter()))
    threading.Thread(target=read, daemon=True).start()
    try:
        port, announced = announcements.get(timeout=20)
        headers = {"Authorization": "Bearer " + token}
        def get(path):
            with urlopen(Request(f"http://127.0.0.1:{port}{path}", headers=headers), timeout=1) as response:
                return json.load(response)
        deadline = time.monotonic() + 8
        while True:
            try:
                get("/health")
                ready = time.perf_counter()
                break
            except (OSError, URLError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(.02)
        startup = sample(tree)
        before = time.perf_counter()
        setup = get("/setup")
        setup_ms = (time.perf_counter()-before)*1000
        st = time.monotonic()
        first = sample(tree)
        time.sleep(idle_seconds)
        last = sample(tree)
        idle_cpu = 100 * (last["cpu_seconds"]-first["cpu_seconds"]) / (time.monotonic()-st)
        result = {"port_announced_ms": (announced-started)*1000,
                  "health_ready_ms": (ready-started)*1000, "setup_read_ms": setup_ms,
                  "setup_keys": sorted(setup) if isinstance(setup, dict) else None,
                  "startup": startup, "idle": last, "idle_cpu_percent_one_core": idle_cpu}
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
    result["exit_code"] = proc.returncode
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--pairs", type=int, default=3)
    cli.add_argument("--idle", type=float, default=3)
    args = cli.parse_args()
    rows = []
    for _ in range(args.pairs):
        with tempfile.TemporaryDirectory(prefix="wiley-perf-core-") as data:
            for profile in ("fresh", "repeat"):
                rows.append({"profile": profile, **launch(data, args.idle)})
    args.output.write_text(json.dumps(rows, indent=2), encoding="utf8")
