"""Summarize numeric TURN_* fields from a prefiltered, owner-approved excerpt only."""
import argparse
import json
from pathlib import Path
import re


def turns(path):
    events, links = {}, {}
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
    wakes = list(dict.fromkeys(links.values()))
    for index, (key, row) in enumerate(events.items()):
        def delta(stop, start="SPEECH_END_MS"):
            if start in row and stop in row and row[stop] >= row[start]:
                return row[stop] - row[start]
        yield dict(turn=index + 1, wake=wakes.index(links[key]) + 1 if key in links else None,
                   engine=row.get("STT_ENGINE"), handoff=row.get("PCM_HANDOFF"),
                   endpoint_ms=row.get("SPEECH_END_MS"), stt_ms=delta("STT_DONE_MS"),
                   end_reason=row.get("STT_END_REASON"), route=row.get("ROUTE"),
                   ttft_ms=delta("MODEL_FIRST_MS", "MODEL_BEGIN_MS"),
                   reply_ms=delta("REPLY_READY_MS"), submit_ms=delta("TTS_SUBMIT_MS"),
                   first_buffer_ms=delta("TTS_FIRST_AUDIO_MS"), player_ms=delta("TTS_PLAY_START_MS"),
                   outcome=row.get("ACTION_OUTCOME"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("excerpt", type=Path)
    args = cli.parse_args()
    print(json.dumps(list(turns(args.excerpt)), indent=2))
