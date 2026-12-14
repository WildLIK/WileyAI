"""Summarize N01 numeric JSONL probes. No reading QA databases or user profiles."""
import argparse
from collections import defaultdict
from functools import lru_cache
import json
from math import ceil, exp, lgamma, log
from pathlib import Path
from statistics import median


@lru_cache(maxsize=256)
def p99_bounds(n):
    """Zero-based order statistics for a nominal 95% interval, assuming IID.

    The number above the population p99 is Binomial(n, .01). For small
    samples even the maximum cannot supply the upper confidence limit.
    """
    cdf, low = 0.0, 0
    for high in range(n + 1):
        cdf += exp(lgamma(n + 1) - lgamma(high + 1) - lgamma(n - high + 1)
                   + high * log(.01) + (n - high) * log(.99))
        if cdf <= .025:
            low = high + 1
        if cdf >= .975:
            return n - 1 - high, n - low if low else None
    raise ArithmeticError("Could not estimate the percentile bounds")


def stats(values):
    samples = sorted(v for v in values if v is not None)
    if not samples:
        return {"n": 0}
    count = len(samples)
    result = dict(n=count, min=samples[0], p50=median(samples), max=samples[-1])
    for percentile, minimum in ((95, 30), (99, 200)):
        if count >= minimum:
            result[f"p{percentile}"] = samples[ceil(count * percentile / 100) - 1]
    if count >= 200:
        lower, upper = p99_bounds(count)
        result["p99_iid_95"] = [samples[lower], samples[upper] if upper is not None else None]
    return result


def metrics(rows):
    return {key: stats(row.get(key) for row in rows) for key in sorted(set().union(*rows))}


def turn_metrics(row):
    return {k: v for k, v in row.items() if k.endswith("_ms") or k in
            {"rss", "threads", "chunks", "handles", "work", "pages", "yields", "available"}}


def piper_pairs(rows):
    """Keep unconditional totals in turns. Split complete cold pairs by R08 decision."""
    pairs = defaultdict(dict)
    for row in rows:
        if row["mode"] in ("demand", "prefetch"):
            pairs[row["vad"], row["i"]][row["mode"]] = row
    result = {}
    for decision, name in ((True, "loaded"), (False, "skipped")):
        matched = [pair for pair in pairs.values() if "demand" in pair
                   and pair.get("prefetch", {}).get("prepared") is decision
                   and not any(r.get("error") for r in pair.values())]
        if matched:
            result[name] = {mode: metrics([turn_metrics(pair[mode]) for pair in matched])
                            for mode in ("demand", "prefetch")}
    return result


def server_intervals(timing):
    """Generator offsets and the pre-generator interval are both measured by the core."""
    out = {}
    for label, start, end in (("ttft_ms", "model_begin_ms", "model_first_ms"),
                              ("executor_ms", "action_begin_ms", "action_confirmed_ms")):
        if start in timing and end in timing and timing[end] >= timing[start]:
            out[label] = timing[end] - timing[start]
    if "executor_ms" in out and "interpretation_ms" in timing and "generator_offset_ms" in timing:
        wait = timing["generator_offset_ms"] - timing["interpretation_ms"]
        if wait >= 0:
            out["intent_to_confirmation_ms"] = wait + timing["action_confirmed_ms"]
    return out


def resources(points):
    by_pid = defaultdict(list)
    tree = []
    for point in points:
        whole = {}
        procs = point["processes"]
        for p in procs:
            by_pid[(p["pid"], p["created"])].append(p)
        for key in ("ram", "private", "uss", "threads", "handles", "cpu"):
            if procs and all(p.get(key) is not None for p in procs):
                whole[key] = sum(p[key] for p in procs)
        if point.get("gpu_system"):
            card = point["gpu_system"][0]
            whole.update(system_gpu_pct=card["percent"], system_vram=card["used"])
        if point.get("gpu_tree_bytes"):
            whole["reported_tree_vram"] = sum(point["gpu_tree_bytes"].values())
        tree.append(dict(whole, processes=len(procs), available=point["available"]))
    span = points[-1]["monotonic"] - points[0]["monotonic"]
    by_process = {}
    for (pid, born), group in by_pid.items():
        changes = {key: group[-1][key] - group[0][key]
                   for key in ("cpu_s", "read_bytes", "write_bytes", "switches")}
        by_process[f"{pid}@{born}"] = dict(changes, n=len(group), rss=stats(p["ram"] for p in group),
                                            cpu=stats(p["cpu"] for p in group))
    return dict(span_s=span, **metrics(tree), by_process=by_process,
                deltas={key: sum(p[key] for p in by_process.values())
                        for key in ("cpu_s", "read_bytes", "write_bytes", "switches")})


def session(data):
    groups = defaultdict(list)
    broken = []
    cadence = data.get("cadence", [])
    numeric = [{k: v for k, v in (point or {}).items() if type(v) in (float, int)} for point in cadence]
    for i, turn in enumerate(data["turns"]):
        events = {}
        for event in turn["row"]:
            events.setdefault(event["name"], event)
        if not turn["valid"]:
            broken.append(i)
        row = dict(frames=turn.get("frames"))
        row.update(server_intervals(events.get("core_timing", {}).get("core") or {}))
        if "utterance_finalized" in events:
            final = events["utterance_finalized"]
            if final.get("endLagMs") is not None:
                row["endpoint_ms"] = final["endLagMs"]
                for key in ("request_dispatched", "action_confirmed", "tts_received", "tts_playing", "turn_completed"):
                    if key in events:
                        row[key + "_ms"] = events[key]["atMs"] - final["atMs"] + final["endLagMs"]
        if "tts_received" in events:
            row["first_buffer_server_ms"] = events["tts_received"].get("firstPcmMs")
        for key, start, end in (("stt_ms", "stt_started", "stt_completed"),
                                ("route_ms", "request_dispatched", "core_timing"),
                                ("tts_request_ms", "tts_requested", "tts_received"),
                                ("player_ms", "play_requested", "tts_playing")):
            if start in events and end in events:
                row[key] = events[end]["atMs"] - events[start]["atMs"]
        if i < len(numeric):
            row.update(numeric[i])
        groups[turn.get("phase", "pilot")].append(row)
    return dict(attempts=data["count"], finished=len(data["turns"]), invalid=broken,
                cadence=metrics(numeric[1:]),
                slow_submissions=sum(v.get("toSubmit", 0) > 650 for v in numeric[1:]),
                blocked=data["blocked"], error=data["error"], sent=data["sent"],
                phases={k: metrics(v) for k, v in groups.items()})


def report(directory):
    result = {}
    for path in directory.glob("test_local_action_profile*/actions.jsonl"):
        buckets = result.setdefault("actions", {})
        groups = defaultdict(list)
        for line in path.read_text().splitlines():
            row = json.loads(line)
            key = ("cold-" if row["i"] < 0 else "") + row["kind"]
            groups[key].append(dict(route_ms=row["route_ms"], llm=row["llm"], calls=row["calls"],
                                    **server_intervals(row["timing"])))
        buckets.update({key: metrics(values) for key, values in groups.items()})
    if (directory / "pcm.json").is_file():
        pcm = json.loads((directory / "pcm.json").read_text())
        result["pcm"] = {f'{r["seconds"]}s-{r["key"]}': {
            key: stats(r[key]) for key in ("legacy_ms", "current_ms")} for r in pcm["results"]}
    if (directory / "trace.json").is_file():
        result["trace_ms"] = stats(json.loads((directory / "trace.json").read_text())["milliseconds"])
    if (directory / "audit.jsonl").is_file():
        result["audit"] = {}
        for line in (directory / "audit.jsonl").read_text().splitlines():
            row = json.loads(line)
            result["audit"][f'{row["case"]}-{row["records"]}'] = {
                key: stats(row[key]) for key in ("wall_ms", "cpu_ms")}
    if (directory / "session.json").exists():
        result["session"] = session(json.loads((directory / "session.json").read_text()))
    for name in ("http", "local", "resources", "idle", "visible", "hidden", "resumed", "turns", "sql"):
        path = directory / (name + ".jsonl")
        if not path.exists():
            continue
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        if not rows:
            continue
        if name == "sql":
            groups = defaultdict(list)
            for entry in rows:
                groups[entry["role"]].append({k: v for k, v in entry.items() if k.endswith("_ms") or k == "acquiring"})
            result[name] = {k: metrics(group) for k, group in groups.items()}
            result["sql_failures"] = sum(bool(r.get("failed")) or "rollback_ms" in r for r in rows)
        elif name in {"turns", "local", "http"}:
            groups, issues = defaultdict(list), defaultdict(list)
            for row in rows:
                key = f'{row["mode"]}-{row["vad"]}' if name == "turns" else row["kind"]
                if row["i"] < 0:
                    key = "cold-" + key
                if row.get("error"):
                    issues[key].append(row["error"])
                numeric = turn_metrics(row)
                numeric.update(row.get("timing", {}))
                numeric.update(server_intervals(row.get("timing", {})))
                groups[key].append(numeric)
            result[name] = {k: dict(attempts=len(g), errors=issues[k], **metrics(g)) for k, g in groups.items()}
            if name == "turns":
                result["prefetch_completed"] = sum(r.get("prepared") is True for r in rows)
                if any(r["mode"] == "prefetch" for r in rows):
                    result["piper_pairs"] = piper_pairs(rows)
            if name == "local":
                result["resources"] = resources([r["resources"] for r in rows])
        else:
            result[name] = resources(rows)
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folders", nargs="+", type=Path)
    args = cli.parse_args()
    print(json.dumps({d.name: report(d) for d in args.folders}, indent=2, allow_nan=False))
