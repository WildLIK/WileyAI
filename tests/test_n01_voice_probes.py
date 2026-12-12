"""Regression checks for the numeric-only N01 report tools. No hardware required."""
from pathlib import Path
import runpy

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "performance"
turns = runpy.run_path(str(SCRIPTS / "voice-android.py"))["turns"]
report = runpy.run_path(str(SCRIPTS / "voice-report.py"))


def excerpt(tmp_path, rows):
    path = tmp_path / "events.txt"
    path.write_text("".join(f"2026-01-01T10:00:00Z | 20 | {row}\n" for row in rows), encoding="utf-8")
    return path


@pytest.mark.parametrize("rows", [
    ["TURN_MODEL_BEGIN_MS | private | 4"],
    ["TURN_MODEL_BEGIN_MS | 3 | 4", "TURN_MODEL_BEGIN_MS | 5 | 4"],
    ["WAKE_TURN_LINK | 4 | 1", "WAKE_TURN_LINK | 4 | 2"],
])
def test_bad_event_never_overwrites_or_echoes_content(tmp_path, rows):
    with pytest.raises(ValueError) as error:
        list(turns(excerpt(tmp_path, rows)))
    assert "private" not in str(error.value)


def test_same_wake_distinct_turns_and_no_fabricated_timing(tmp_path):
    a, b = turns(excerpt(tmp_path, [
        "WAKE_TURN_LINK | 4 | 1", "WAKE_TURN_LINK | 5 | 1",
        "TURN_SPEECH_END_MS | 20 | 4", "TURN_SPEECH_END_MS | 40 | 5",
        "TURN_TTS_PLAY_START_MS | 44 | 4", "TURN_TTS_FIRST_AUDIO_MS | 48 | 4",
        "TURN_STT_DONE_MS | 35 | 5",
    ]))
    assert a["wake"] == b["wake"] == 1
    assert a["player_ms"] == 24 and a["first_buffer_ms"] == 28
    assert b["player_ms"] is None and b["stt_ms"] is None


def test_percentiles_respect_sample_sizes_and_unbounded_tail():
    stats = report["stats"]
    assert stats([None]) == {"n": 0}
    assert "p95" not in stats(range(29)) and stats(range(30))["p95"] == 28
    assert "p99" not in stats(range(199))
    assert stats(range(200))["p99"] == 197
    assert stats(range(200))["p99_iid_95"] == [194, None]
    assert stats(range(1000))["p99_iid_95"] == [982, 996]


def test_only_ordered_core_offsets_can_produce_confirmation():
    intervals = report["server_intervals"]
    assert intervals({"action_begin_ms": 4, "action_confirmed_ms": 1}) == {}
    assert intervals({"action_begin_ms": 1}) == {}
    assert intervals({"generator_offset_ms": 12, "interpretation_ms": 5, "action_begin_ms": 3,
                      "action_confirmed_ms": 7}) == {"intent_to_confirmation_ms": 14, "executor_ms": 4}
