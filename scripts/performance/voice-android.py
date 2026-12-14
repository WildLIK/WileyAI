"""Summarize numeric TURN_* fields from a prefiltered, owner-approved excerpt only."""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import statistics


def turns(path):
    events, links, players = {}, {}, {}
    first_begin = None
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        # Reject the entire input on any non-metadata row. Never echo log contents.
        match = re.fullmatch(r"[0-9T:.\-]+Z \| \d+ \| (TURN_[A-Z0-9_]+|WAKE_TURN_LINK|"
                             r"WAKE_DETECTION_LAG_MS|AUDIO_RECORD_COUNT) \| (-?\d+)(?: \| (\d+))?", line)
        if not match:
            raise ValueError("Expected numeric, prefiltered journal")
        name, value, key = match.groups()
        if name == "WAKE_TURN_LINK" and key:
            if value in links:
                raise ValueError("Duplicate wake link, split the clip or inspect manually")
            links[value] = key
        elif key and name.startswith("TURN_"):
            row = events.setdefault(key, {})
            field = name.removeprefix("TURN_")
            if field in row:
                raise ValueError("Duplicate event in turn, split the clip or inspect manually")
            row[field] = int(value)
            if field in {"BEGIN_MS", "TTS_PLAY_START_MS"}:
                # Per-turn counters reset. Use journal UTC only across turns.
                try:
                    stamp = datetime.fromisoformat(line.split(" | ", 1)[0].replace("Z", "+00:00"))
                except ValueError:
                    raise ValueError("Invalid event time") from None
                if field == "BEGIN_MS":
                    first_begin = first_begin or stamp
                    row["begin_offset_ms"] = round((stamp - first_begin).total_seconds() * 1000)
                elif first_begin:
                    players[key] = round((stamp - first_begin).total_seconds() * 1000)
    wakes = list(dict.fromkeys(links.values()))
    for index, (key, row) in enumerate(events.items()):
        def delta(stop, start="SPEECH_END_MS"):
            if start in row and stop in row and row[stop] >= row[start]:
                return row[stop] - row[start]
        yield dict(turn=index + 1, wake=wakes.index(links[key]) + 1 if key in links else None,
                   begin_offset_ms=row.get("begin_offset_ms"), player_offset_ms=players.get(key),
                   words=row.get("STT_HYPOTHESIS"), pcm_first_ms=row.get("PCM_FIRST_MS"),
                   samples=row.get("PCM_SAMPLES"), first_word_ms=row.get("STT_FIRST_WORD_MS"),
                   route_ms=delta("ROUTE_MS"), model_started="MODEL_BEGIN_MS" in row,
                   model_begin_ms=delta("MODEL_BEGIN_MS"),
                   engine=row.get("STT_ENGINE"), handoff=row.get("PCM_HANDOFF"),
                   endpoint_ms=row.get("SPEECH_END_MS"), stt_ms=delta("STT_DONE_MS"),
                   end_reason=row.get("STT_END_REASON"), route=row.get("ROUTE"),
                   ttft_ms=delta("MODEL_FIRST_MS", "MODEL_BEGIN_MS"),
                   reply_ms=delta("REPLY_READY_MS"), submit_ms=delta("TTS_SUBMIT_MS"),
                   first_buffer_ms=delta("TTS_FIRST_AUDIO_MS"), player_ms=delta("TTS_PLAY_START_MS"),
                   outcome=row.get("ACTION_OUTCOME"))


def episode(rows, first, success):
    """Caller supplies an independently annotated span for ONE local command."""
    if not 1 <= first <= success <= len(rows):
        raise ValueError("Invalid annotated range")
    group = rows[first - 1:success]
    start, last = group[0], group[-1]
    if (start["wake"] is None or any(t["wake"] != start["wake"] or t["words"] is None
                                    or t["words"] < 0 or t["begin_offset_ms"] is None for t in group)
            or not last["words"] or last["route"] != 1 or last["outcome"] != 1
            or last["player_ms"] is None or last["player_offset_ms"] is None):
        raise ValueError("Incomplete wake or unconfirmed final local action")
    if (any(b["begin_offset_ms"] < a["begin_offset_ms"] for a, b in zip(group, group[1:]))
            or last["player_offset_ms"] < last["begin_offset_ms"]):
        raise ValueError("Unordered journal clock")
    return dict(nonempty_turns=sum(t["words"] > 0 for t in group),
                empty_turns=sum(t["words"] == 0 for t in group),
                prior_generations=sum(t["model_started"] for t in group[:-1]),
                begin_to_success_player_ms=last["player_offset_ms"] - start["begin_offset_ms"])


def clock_range(samples):
    """Bound PC minus elapsedRealtime in ms. /proc/uptime truncates to 10 ms."""
    if not samples or any(not (0 <= t <= e < math.inf and 0 <= a < math.inf) for t, e, a in samples):
        raise ValueError("Invalid clock probe")
    low = max(t - a - 10 for t, e, a in samples)
    high = min(e - a for t, e, a in samples)
    if low > high:
        raise ValueError("Inconsistent clocks")
    return (low + high) / 2, (high - low) / 2


def acoustic_turn(ticks, levels, stimulus, player, margin=6):
    """Locate two acoustic edges. All inputs are PC ms, 480-frame/48 kHz packets.

    A playback callback only bounds the search. No result for an ambiguous gap,
    a click or an output below the local noise floor.
    """
    if len(ticks) != len(levels) or len(ticks) < 70 or not all(map(math.isfinite, levels)):
        raise ValueError("Invalid sensor series")
    if any(n != 480 or flags or not math.isfinite(t) or type(pos) is not int or pos < 0
           for t, pos, flags, n in ticks):
        raise ValueError("Unreliable microphone packet")
    if any(b[1] - a[1] != 480 or abs(b[0] - a[0] - 10) > 1 for a, b in zip(ticks, ticks[1:])):
        raise ValueError("Discontinuous microphone clock")
    start, stop = stimulus
    if not ticks[0][0] <= start < stop < player <= ticks[-1][0]:
        raise ValueError("Unordered measurement")
    quiet = [v for (t, *_), v in zip(ticks, levels) if stop + 200 <= t < player - 120]
    if len(quiet) < 25:
        return None
    floor = statistics.median(quiet)
    high = [v >= floor + margin for v in levels]

    def clusters(left, right):
        return [i for i, (t, *_) in enumerate(ticks) if left <= t <= right
                and high[i] and sum(high[i:i + 8]) >= 5]

    command = clusters(start, stop + 100)
    if not command or ticks[command[-1]][0] < stop - 350:
        return None
    last = max(i for i in range(command[-1], min(len(ticks), command[-1] + 8)) if high[i])
    end = ticks[last][0] + 10
    for i in clusters(end + 200, player + 1100):
        # A sustained reply must follow the first short burst.
        if sum(high[i + 8:i + 48]) < 10 or max(levels[i:i + 48]) < floor + 12:
            continue
        onset = ticks[i][0]
        if onset < player - 80:
            return None
        return dict(command_end_ms=end, audible_ms=onset, response_ms=onset - end,
                    player_to_sound_ms=onset - player, floor_db=floor)
    return None


def envelope_match(levels, index, reference):
    """Compare the first 550 ms with a separate calibration run of the same speaker."""
    if len(reference) != 55 or not all(map(math.isfinite, reference)):
        raise ValueError("Invalid reference levels")
    scores = []
    for pos in range(index - 4, index + 5):
        if pos < 0 or pos + len(reference) > len(levels):
            continue
        try:
            scores.append(statistics.correlation(reference, levels[pos:pos + len(reference)]))
        except statistics.StatisticsError:
            pass
    return max(scores, default=0.0)


def distribution(values):
    """Nearest-rank tails only for sufficiently large homogeneous samples."""
    ordered = sorted(values)
    n = len(ordered)
    return dict(n=n, median=statistics.median(ordered) if n else None,
                p95=ordered[math.ceil(.95 * n) - 1] if n >= 30 else None,
                p99=ordered[math.ceil(.99 * n) - 1] if n >= 100 else None)


def device_edges(data, margin=6):
    """Use only the single speaker turn associated with a continuous external series."""
    if data["device_clock"] != 1 or data["routed"] != 2 or data["state"]["bt"]:
        raise ValueError("Expected QPC capture on the speaker")
    events = data["events"]
    players = [(key, value) for _, key, code, value in events if code == "TURN_TTS_PLAY_START_MS"]
    if len(players) != 1 or {key for _, key, _, _ in events if key} != {players[0][0]}:
        raise ValueError("Ambiguous player or turn")
    key, player = players[0]
    if type(key) is not int or key <= 0 or type(player) is not int or player <= 0:
        raise ValueError("Invalid turn marker")
    before, after = clock_range(data["sync1"]), clock_range(data["sync2"])
    offset = (before[0] + after[0]) / 2
    error = max(before[1], after[1]) + abs(after[0] - before[0]) / 2
    edges = acoustic_turn(data["cb"], data["db"], data["playback"], player + offset, margin)
    if edges:
        edges.update(turn=key, offset_ms=offset, sync_error_ms=error)
    return edges


def device_measurement(data, calibration):
    """Require independent acoustic corroboration before counting a physical onset."""
    if (data["series"], data["number"]) == (calibration["series"], calibration["number"]):
        raise ValueError("Separate calibration required")
    ref = device_edges(calibration)
    if not ref:
        raise ValueError("Missing acoustic reference")
    times = [tick[0] for tick in calibration["cb"]]
    j = times.index(ref["audible_ms"])
    edges = device_edges(data)
    if not edges:
        return None
    i = [tick[0] for tick in data["cb"]].index(edges["audible_ms"])
    score = envelope_match(data["db"], i, calibration["db"][j:j + 55])
    if score < .60:
        return None
    alternatives = [device_edges(data, m) for m in (5, 7)]
    edges["correlation"] = score
    edges["sensitivity_ms"] = [alt["response_ms"] if alt else None for alt in alternatives]
    return edges


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("excerpt", type=Path)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--episode", nargs=2, type=int, metavar=("FIRST", "SUCCESS"),
                       help="1-based owner-labelled attempts through the correct local response")
    group.add_argument("--device-reference", type=Path,
                       help="Measure one numeric QPC speaker trial against a separate calibration")
    args = cli.parse_args()
    if args.device_reference:
        try:
            trial = json.loads(args.excerpt.read_text(encoding="utf-8-sig"))
            reference = json.loads(args.device_reference.read_text(encoding="utf-8-sig"))
            print(json.dumps(device_measurement(trial, reference), allow_nan=False, indent=2))
        except (ValueError, KeyError, TypeError, IndexError, OverflowError):
            cli.error("Invalid numeric device evidence")
        raise SystemExit
    rows = list(turns(args.excerpt))
    print(json.dumps(dict(turns=rows, episode=episode(rows, *args.episode)) if args.episode else rows, indent=2))
