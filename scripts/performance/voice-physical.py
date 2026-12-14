"""Reduce a --physical session and RAW WASAPI QPC packet levels. Never read or write audio."""
import argparse
import json
import math
import statistics
from pathlib import Path

import numpy as np


def onset(mic, playing, reference):
    """Match the reply envelope, then locate actual sustained sound, in 10 ms packets."""
    j = np.searchsorted(mic[:, 0], playing)
    if j < 70 or j + 225 > len(mic):
        raise ValueError("coverage")
    window = mic[j - 70:j + 225]
    if (not np.isfinite(window).all() or np.any(window[:, 2] != 480) or np.any(window[:, 3])
            or np.any(np.diff(window[:, 1]) != 480) or np.any(abs(np.diff(window[:, 0]) - 10) > 1)):
        raise ValueError("packets")
    level = window[:, 4:6].mean(axis=1)
    floor = np.median(level[:50])
    ref = np.asarray(reference, dtype=float)
    if len(ref) < 170 or not np.isfinite(ref).all() or np.ptp(ref) < 15:
        raise ValueError("reference")
    # Ignore the very quiet tail of each syllable and below-floor fluctuations.
    template = np.maximum(0, ref[:170] - np.percentile(ref, 94) + 18)
    squares = np.maximum(0, level - floor - 3)
    candidates = np.lib.stride_tricks.sliding_window_view(squares, len(template))[70:121]
    centered = candidates - candidates.mean(axis=1, keepdims=True)
    target = template - template.mean()
    norms = np.linalg.norm(centered, axis=1) * np.linalg.norm(target)
    correlation = np.divide(centered @ target, norms, out=np.zeros_like(norms), where=norms > 0)
    lag = int(np.argmax(correlation))
    peak = float(correlation[lag])
    if peak < .40 or peak - max(correlation[abs(np.arange(len(correlation)) - lag) > 8]) < .05:
        raise ValueError("ambiguous")
    strong = np.flatnonzero(template > 4)
    if not len(strong):
        raise ValueError("reference")
    expected = 70 + lag + int(strong[0])

    def edge(db):
        for k in range(max(70, expected - 4), min(expected + 34, len(level) - 40)):
            if (level[k] >= floor + db and np.count_nonzero(level[k:k+8] >= floor + db) >= 5
                    and level[k:k+40].max() >= floor + 12):
                return float(window[k, 0] - playing)
        return None

    delay = edge(6)
    if delay is None:
        raise ValueError("weak")
    return dict(player_sound=delay, threshold5=edge(5), threshold7=edge(7), correlation=peak,
                template_lag=lag * 10, floor=float(floor))


def quantiles(values):
    if len(values) < 30:
        return {"n": len(values)}
    return {"n": len(values), "p50": round(statistics.median(values), 2),
            "p95": round(sorted(values)[math.ceil(.95 * len(values)) - 1], 2)}


def sustained_gpu(samples, start, end):
    """Five consecutive >=90% readings bracketing the measured interval."""
    for i in range(len(samples) - 4):
        run = samples[i:i+5]
        if (all(percent is not None and percent >= 90 for _, percent in run)
                and all(0 < b[0] - a[0] <= 4500 for a, b in zip(run, run[1:]))
                and run[0][0] <= start <= run[-1][0]
                and end <= run[-1][0]):
            return True
    return False


def analyze(directory):
    folders = list(directory.glob("session-*/session.json"))
    if len(folders) != 1:
        raise ValueError("Expected one session")
    folder = folders[0].parent
    data = json.loads(folders[0].read_text())
    synth = [json.loads(line) for line in (folder / "synthesis.jsonl").read_text().splitlines() if line]
    resources = [json.loads(line) for line in (folder / "resources.jsonl").read_text().splitlines() if line]
    gpu = [(r["monotonic"] * 1000, r["gpu_system"][0]["percent"])
           for r in resources if r.get("gpu_system")]
    mic = np.loadtxt(directory / "mic.txt")
    if mic.ndim != 2 or mic.shape[1] != 6 or not np.all(np.diff(mic[:, 0]) > 0):
        raise ValueError("Invalid packet file")
    mic[:, 0] /= 10000
    clocks = data["clocks"]
    n = data["count"]
    if (data["error"] or data["blocked"] or n != data["sent"] or len(clocks) != n + 1
            or any(len(rows) != n for rows in (data["player"], data["cadence"], data["turns"], synth))):
        raise ValueError("Incomplete series")
    rows = []
    for i, turn in enumerate(data["turns"]):
        events = {e["name"]: e for e in turn["row"]}
        at = {name: e["atMs"] for name, e in events.items()}
        player = data["player"][i]
        pre, post = clocks[i:i+2]
        error = (abs(pre["offset"] - post["offset"]) + max(pre["rtt"], post["rtt"])) / 2 + .1
        playing = player["playing"] + (pre["offset"] + post["offset"]) / 2
        if not turn["valid"] or abs((player["playing"] - player["request"]) -
                                    (at["tts_playing"] - at["play_requested"])) > 3:
            raise ValueError("Player timeline mismatch")
        tts = synth[i]
        load = (tts["synthesizing"] - tts["loading_weights"]) / 1e6
        generation = (tts["first_pcm"] - tts["synthesizing"]) / 1e6
        if not 0 < playing - tts["first_pcm"] / 1e6 < 2000:
            raise ValueError("Host and renderer clocks disagree")
        end = at["utterance_finalized"] - events["utterance_finalized"]["endLagMs"]
        cadence = data["cadence"][i]
        graph = turn.get("graph", data["readiness"])
        last = player["playing"] - (at["tts_playing"] - end)
        drift = graph.get("driftAt", math.inf)
        # A previous clock alarm alone does not establish lag in this turn.
        delta = cadence["captured"] - cadence["rendered"]
        if graph.get("detachedAt", math.inf) <= last:
            state = "detached"
        elif last <= drift <= player["playing"]:
            state = "transition"
        elif abs(delta) <= 60:
            state = "normal"
        elif last > drift and delta > 120:
            state = "lag"
        else:
            state = "transition"
        nearby = [v for stamp, v in gpu if v is not None and abs(stamp - playing) <= 1500]
        row = dict(index=i, phase=turn["phase"], graph=state, frames=turn.get("frames"),
                   gpu=max(nearby, default=None), clock_error=error, delivery=cadence["toSubmit"],
                   rendered=cadence["rendered"], captured=cadence["captured"],
                   stt=at["stt_completed"] - at["stt_started"],
                   route=at["core_timing"] - at["request_dispatched"],
                   request_delay=at["tts_requested"] - at["core_timing"],
                   pre_load=(tts["loading_weights"] - tts["enter"]) / 1e6, load=load,
                   generation=generation, first=events["tts_received"]["firstPcmMs"],
                   tts=at["tts_received"] - at["tts_requested"],
                   device=at["play_requested"] - at["tts_received"],
                   player=at["tts_playing"] - at["play_requested"], internal=at["tts_playing"] - end)
        try:
            if error > 5:
                raise ValueError("clock")
            row.update(onset(mic, playing, tts["reference_db"]))
            row["physical"] = row["internal"] + row["player_sound"]
            for key in ("threshold5", "threshold7"):
                if row[key] is not None:
                    row[key] += row["internal"]
        except ValueError as exc:
            row["excluded"] = str(exc)
        sound_or_player = playing + row.get("player_sound", 0)
        vad_end = playing - row["internal"]
        row["sustained_high_gpu"] = sustained_gpu(gpu, vad_end, sound_or_player)
        nearby_ram = [r["available"] for r in resources if r.get("available") is not None and
                      vad_end - 1000 <= r["monotonic"] * 1000 <= sound_or_player + 1000]
        row["ram_available_mib"] = min(nearby_ram) / 2**20 if nearby_ram else None
        try:
            onset(mic, playing - 2700, tts["reference_db"])
            row["control"] = 1
        except ValueError as exc:
            row["control"] = None if str(exc) in ("coverage", "packets") else 0
        rows.append(row)
    result = {"rows": rows, "groups": {}}
    for graph in ("all", "normal", "lag", "detached", "transition", "gpu_low", "gpu_high", "gpu_sustained"):
        for phase in ("all", "avatar", "hidden", "legacy", "capture"):
            group = [r for r in rows[1:] if phase in ("all", r["phase"]) and
                     (graph in ("all", r["graph"]) or
                      (graph == "gpu_low" and r["gpu"] is not None and r["gpu"] < 90) or
                      (graph == "gpu_high" and r["gpu"] is not None and r["gpu"] >= 90) or
                      (graph == "gpu_sustained" and r["sustained_high_gpu"]))]
            if not group:
                continue
            keys = {k for r in group for k in r if k not in
                    ("phase", "graph", "excluded", "index", "control", "sustained_high_gpu")}
            result["groups"][graph + "-" + phase] = {
                k: quantiles([r[k] for r in group if r.get(k) is not None]) for k in sorted(keys)}
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("directory", type=Path)
    folder = cli.parse_args().directory
    reduced = analyze(folder)
    (folder / "physical.json").write_text(json.dumps(reduced, indent=2, allow_nan=False))
    for label, group in reduced["groups"].items():
        print(label, group["delivery"], group.get("physical"))
