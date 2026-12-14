"""Classify complete, isolated numeric Wake QA trials."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

MARKER = re.compile(r"N02_PROBE (\d{1,20}) ([1-5]) (\d{1,20}) (\d{13}) (\d{1,20}) (\d{1,20})")
ROW = re.compile(r"(\d{13})\|(\d{1,20})\|([A-Z_]+)\|(-?\d{1,20})(?:\|\d{1,20})?")
TOTALS = ("WAKE_READ_SAMPLES", "WAKE_DECODER_FINALS", "WAKE_REJECTED_FINALS")


def records(lines, schema):
    result = []
    for line in lines:
        match = schema.fullmatch(line)
        if not match:
            raise ValueError("Unexpected diagnostic line format")
        result.append(tuple(int(s) if i != 2 or schema is MARKER else s
                            for i, s in enumerate(match.groups())))
    return result


def summarize(markers, rows):
    grouped = {}
    for trial, stage, lo, wall, hi, value in records(markers, MARKER):
        grouped.setdefault(trial, []).append((stage, lo, wall, hi, value))
    if not grouped:
        raise ValueError("No QA trials")
    journal = records(rows, ROW)
    ends = {}
    last_id, last_end = 0, 0
    for trial, marks in grouped.items():
        stages = tuple(m[0] for m in marks)
        first, last = marks[0], marks[-1]
        part = [(ts, session, event, value) for ts, session, event, value in journal
                if first[2] <= ts <= last[2]]
        counts = Counter(event for _, _, event, _ in part)
        result = ends[trial] = {"status": "incomplete", "stages": list(stages)}
        if (trial <= last_id or first[2] <= last_end or first[1] < trial or stages[0] != 1
                or any(hi < lo or hi - lo > 10_000_000 for _, lo, _, hi, _ in marks)
                or any(b[1] < a[3] or b[2] < a[2] for a, b in zip(marks, marks[1:]))):
            raise ValueError("Overlapping or inconsistent marker sequence")
        last_id, last_end = trial, last[2]
        if stages not in ((1, 2, 3, 5), (1, 2, 4, 5), (1, 4, 5), (1, 5)):
            continue
        offsets = [wall - (lo + hi) / 2_000_000 for _, lo, wall, hi, _ in marks]
        if max(offsets) - min(offsets) > 20:
            result["status"] = "clock_unstable"
            continue
        if len({session for _, session, _, _ in part}) != 1 or any(
                counts[key] != 1 for key in ("WAKE_START", "WAKE_STOP_REASON")):
            continue
        names = [e for _, _, e, _ in part]
        if any(b[0] < a[0] for a, b in zip(part, part[1:])):
            result["status"] = "clock_unstable"
            continue
        begin, stop = names.index("WAKE_START"), names.index("WAKE_STOP_REASON")
        if stop <= begin or any(e in (*TOTALS, "WAKE_FINAL_REJECTION") for e in names[:begin] + names[stop+1:]):
            continue
        summary = [(e, x) for _, _, e, x in part if e in TOTALS]
        if tuple(e for e, _ in summary) != TOTALS * (len(summary) // 3):
            continue
        totals = [sum(x for _, x in summary[i::3]) for i in range(3)]
        samples, finals, rejected = totals
        reasons = Counter(x for _, _, e, x in part if e == "WAKE_FINAL_REJECTION")
        reason = part[stop][3]
        outcome = last[4]
        result.update(samples=samples, finals=finals, rejected=rejected, codes=dict(reasons), stop=reason)
        if (not set(reasons) <= {1, 2, 3} or sum(reasons.values()) != rejected
                or any(x < 0 for _, x in summary)
                or finals != rejected + int(outcome == 1)):
            continue
        if stages == (1, 2, 3, 5) and outcome == 1 and reason == 2:
            candidate = marks[2]
            detected = candidate[4]
            if marks[1][1] // 1_000_000 <= detected <= candidate[3] // 1_000_000 and counts["WAKE_FIRST_PCM"] == 1:
                result["status"] = "accepted"
            continue
        if outcome != 2 or stages != (1, 2, 4, 5) or reason != 1:
            result["status"] = "capture_interrupted"
            continue
        duration_ms = (marks[2][1] - marks[1][3]) / 1e6
        # The recorder is 16 kHz; require a full, timed window with reasonable
        # wall-vs-PCM agreement. This does not prove that the input was audible.
        if (not 6800 <= duration_ms <= 8000 or
                abs(samples / 16 - duration_ms) > 600 or counts["WAKE_FIRST_PCM"] != 1):
            result["status"] = "coverage_inconclusive"
            continue
        result["status"] = ("no_final" if not finals else "mixed" if len(reasons) != 1
                            else {1: "empty_final", 2: "confidence", 3: "phrase"}[next(iter(reasons))])
    return ends


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("markers", type=Path)
    cli.add_argument("journal", type=Path)
    args = cli.parse_args()
    print(json.dumps(summarize(args.markers.read_text().splitlines(), args.journal.read_text().splitlines()),
                     indent=2))
