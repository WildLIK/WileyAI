"""Paired Windows benchmark for loopback research and the bundled MCP wire."""
import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import secrets
import statistics
import subprocess
import sys
import tempfile
import threading
import time

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from core import mcp_host

ROUTE = "/plans/research"
ROWS = [[1, 2], [2, 3], [1, 2, 3]]
RESULT = {"order": [2, 0, 1], "shared": [2]}
DOCUMENTS = {
    "roof.txt": b"Solar panels on the roof produced 24 kWh.",
    "yard.txt": b"Solar panels in the yard produced 18 kWh.",
    "lab.txt": b"The lab measured 20 kWh for the solar panels.",
}
WORKER_SIGNAL = "N07_WORKER="


def serve_fixture():
    python_command = mcp_host.worker_command
    experimental_command = mcp_host._experimental_command

    def choose_python():
        command = python_command()
        print(WORKER_SIGNAL + "python", flush=True)
        return command

    def choose_experiment():
        command = experimental_command()
        if command is not None:
            print(WORKER_SIGNAL + "rust", flush=True)
        return command

    mcp_host.worker_command = choose_python
    mcp_host._experimental_command = choose_experiment

    def audit(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple):
            if not ipaddress.ip_address(args[1][0]).is_loopback:
                raise PermissionError("Non-loopback transport disabled in benchmark")
        if event == "socket.getaddrinfo" and args[0] not in (None, "localhost", "127.0.0.1", "::1"):
            raise PermissionError("Nonlocal resolution disabled in benchmark")

    sys.addaudithook(audit)
    sys.argv = [sys.argv[0], "--parent-stdin"]
    from core.__main__ import main
    main()


def tree_sample(root):
    rss = 0
    cpu = {}
    for proc in [root, *root.children(recursive=True)]:
        try:
            with proc.oneshot():
                times = proc.cpu_times()
                rss += proc.memory_info().rss
                cpu[proc.pid] = times.user + times.system
        except psutil.NoSuchProcess:
            continue
    return rss, cpu


def request(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response.json()


def complete(client, chat, ids):
    begin = time.perf_counter()
    scope = {"conversation_id": chat}
    goal = {"id": secrets.token_hex(16), "topic": "solar panels",
            "document_ids": ids, "allow_comparison": True}
    created = request(client, "POST", ROUTE, json=goal, params=scope)
    assert created["status"] == "ready"
    advance = time.perf_counter()
    path = f"{ROUTE}/{goal['id']}"
    review = request(client, "POST", f"{path}/run", params=scope)
    ready = time.perf_counter()
    assert review["status"] == "confirmation", review["reason"]
    assert all(value in review["preview"]["text"] for value in ("24 kWh", "18 kWh", "20 kWh"))
    approval = {"digest": review["preview"]["digest"]}
    confirmation = request(client, "POST", f"{path}/confirm", params=scope, json=approval)
    done = time.perf_counter()
    assert confirmation["status"] == "completed"
    assert request(client, "POST", f"{path}/confirm", params=scope, json=approval) == confirmation
    return {"review_ms": (ready - begin) * 1000, "advance_ms": (ready - advance) * 1000,
            "receipt_ms": (done - begin) * 1000}


def http_trial(variant, digest, scratch, warm_count, idle_seconds):
    token = secrets.token_hex(24)
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith("WILEYAI_")}
    environment.update(WILEYAI_TEST="1", WILEYAI_DATA_DIR=str(scratch), WILEYAI_TOKEN=token,
                       PYTHONDONTWRITEBYTECODE="1")
    if variant == "rust":
        environment[mcp_host._EXPERIMENT_FLAG] = digest
    begin = time.perf_counter()
    child = subprocess.Popen([sys.executable, __file__, "--server"], env=environment,
                             cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, encoding="utf-8")
    root = psutil.Process(child.pid)
    ports = queue.Queue()
    workers = []
    peak_rss = 0
    observed_cpu = {}
    stop = threading.Event()

    def observe():
        for line in child.stdout:
            if line.startswith("WILEYAI_PORT="):
                ports.put(int(line.strip().partition("=")[2]))
            if line.startswith(WORKER_SIGNAL):
                workers.append(line.strip()[len(WORKER_SIGNAL):])

    def sample():
        nonlocal peak_rss
        while not stop.wait(0.008):
            rss, cpu = tree_sample(root)
            peak_rss = max(peak_rss, rss)
            observed_cpu.update(cpu)

    reader = threading.Thread(target=observe, daemon=True)
    sampler = threading.Thread(target=sample, daemon=True)
    reader.start()
    sampler.start()
    try:
        port = ports.get(timeout=25)
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=15,
                          headers={"Authorization": f"Bearer {token}"}) as client:
            deadline = time.monotonic() + 10
            while True:
                try:
                    request(client, "GET", "/health")
                    break
                except httpx.ConnectError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.015)
            core_ready_ms = (time.perf_counter() - begin) * 1000
            startup_rss = tree_sample(root)[0]
            idle_start = time.perf_counter()
            _, idle_cpu_start = tree_sample(root)
            time.sleep(idle_seconds)
            idle_rss, idle_cpu_end = tree_sample(root)
            idle_cpu_percent = 100 * (sum(idle_cpu_end.values()) - sum(idle_cpu_start.values())) / (
                time.perf_counter() - idle_start
            )
            chat = request(client, "POST", "/conversations", json={"title": "Synthetic comparison"})["id"]
            ids = [request(client, "POST", "/documents", params={"conversation_id": chat},
                           files={"file": (name, body, "text/plain")})["id"]
                   for name, body in DOCUMENTS.items()]
            before = time.perf_counter()
            turns = [complete(client, chat, ids) for _ in range(warm_count + 1)]
            elapsed = time.perf_counter() - before
            assert len(request(client, "GET", "/notes", params={"conversation_id": chat})) == len(turns)
            _, core_cpu = tree_sample(root)
    finally:
        stop.set()
        sampler.join()
        child.stdin.close()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
        reader.join(timeout=3)
        child.stdout.close()

    assert child.returncode == 0
    assert workers == [variant] * len(turns), (variant, workers)
    worker_cpu = sum(value for pid, value in observed_cpu.items() if pid not in core_cpu)
    return {
        "core_ready_ms": core_ready_ms, "startup_rss_bytes": startup_rss,
        "idle_rss_bytes": idle_rss, "idle_cpu_percent_one_core": idle_cpu_percent,
        "sampled_peak_rss_bytes": peak_rss, "observed_worker_cpu_s": worker_cpu,
        "observed_tree_cpu_s": sum(core_cpu.values()) + worker_cpu,
        "turns_per_second_including_idempotency_probe": len(turns) / elapsed,
        "first": turns[0], "warm": turns[1:], "confirmed_writes": len(turns),
        "worker_selections": len(workers),
    }


def wire_trial(command, args, count):
    meta = {"io.modelcontextprotocol/protocolVersion": mcp_host.PROTOCOL,
            "io.modelcontextprotocol/clientCapabilities": {}}
    started = time.perf_counter()
    with subprocess.Popen([command, *args], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          text=True, encoding="utf-8") as child:
        responses = queue.Queue()

        def read_responses():
            for line in child.stdout:
                responses.put(line)

        reader = threading.Thread(target=read_responses, daemon=True)
        reader.start()

        def exchange(request_id, method, **params):
            packet = {"jsonrpc": "2.0", "id": request_id, "method": method,
                      "params": {"_meta": meta, **params}}
            before = time.perf_counter()
            child.stdin.write(json.dumps(packet) + "\n")
            child.stdin.flush()
            value = json.loads(responses.get(timeout=10))
            assert value["id"] == request_id
            return value["result"], (time.perf_counter() - before) * 1000

        try:
            found, _ = exchange(0, "server/discover", supportedProtocolVersions=[mcp_host.PROTOCOL])
            ready = (time.perf_counter() - started) * 1000
            assert found["supportedVersions"] == [mcp_host.PROTOCOL]
            offered, listing = exchange(1, "tools/list")
            assert [tool["name"] for tool in offered["tools"]] == [mcp_host.TOOL_NAME]
            samples = []
            for i in range(count):
                result, elapsed = exchange(i + 2, "tools/call", name=mcp_host.TOOL_NAME, arguments={"rows": ROWS})
                assert result["structuredContent"] == RESULT
                samples.append(elapsed)
        finally:
            child.stdin.close()
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
            reader.join(timeout=3)
        assert child.returncode == 0
    return {"spawn_and_discover_ms": ready, "list_ms": listing, "calls_ms": samples}


def report(values):
    return {"p50": statistics.median(values), "p95": statistics.quantiles(values, n=20, method="inclusive")[-1]}


def summarize(rows, wire):
    return {
        variant: {
            **{name: report([run[name] for run in trials]) for name in trials[0] if name not in ("first", "warm")},
            "first": {field: report([run["first"][field] for run in trials]) for field in trials[0]["first"]},
            "warm": {field: report([row[field] for run in trials for row in run["warm"]]) for field in trials[0]["first"]},
            "wire_cold_ms": report([row["spawn_and_discover_ms"] for row in wire[variant]]),
            "wire_list_ms": report([row["list_ms"] for row in wire[variant]]),
            "wire_steady_call_ms": report([value for row in wire[variant] for value in row["calls_ms"]]),
        }
        for variant, trials in rows.items()
    }


def benchmark():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=8)
    parser.add_argument("--warm-count", type=int, default=4)
    parser.add_argument("--idle", type=float, default=2)
    args = parser.parse_args()
    if args.pairs < 2 or args.warm_count < 1 or args.idle <= 0:
        parser.error("Use at least two pairs, one warm call and a positive idle period")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    native = mcp_host._RUST_WORKER
    with native.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    commands = {"python": mcp_host.worker_command(), "rust": (str(native), [])}
    rows = {key: [] for key in commands}
    wire = {key: [] for key in commands}
    for index in range(args.pairs):
        order = ["python", "rust"] if index % 2 == 0 else ["rust", "python"]
        for variant in order:
            with tempfile.TemporaryDirectory(prefix="wiley-n07-", dir=args.output.parent) as scratch:
                rows[variant].append(http_trial(variant, digest, Path(scratch), args.warm_count, args.idle))
            wire[variant].append(wire_trial(*commands[variant], 40))
        print(f"Pair {index + 1}/{args.pairs} complete", flush=True)
    summary = summarize(rows, wire)
    args.output.write_text(json.dumps({"summary": summary, "http": rows, "wire": wire,
                                       "sha256": digest}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    if sys.argv[1:] == ["--server"]:
        serve_fixture()
    else:
        benchmark()
