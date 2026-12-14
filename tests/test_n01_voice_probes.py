"""Regression checks for the numeric-only N01 report tools. No hardware required."""
from pathlib import Path
import json
import runpy

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts" / "performance"
android = runpy.run_path(str(SCRIPTS / "voice-android.py"))
turns = android["turns"]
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


def test_annotated_episode_uses_actual_starts_and_excludes_empty_turns(tmp_path):
    log = excerpt(tmp_path, [
        "WAKE_TURN_LINK | 4 | 1", "TURN_BEGIN_MS | 0 | 4", "TURN_STT_HYPOTHESIS | 2 | 4",
        "TURN_MODEL_BEGIN_MS | 500 | 4", "TURN_MODEL_FIRST_MS | 1200 | 4",
        "WAKE_TURN_LINK | 5 | 1", "TURN_BEGIN_MS | 0 | 5", "TURN_STT_HYPOTHESIS | 0 | 5",
        "WAKE_TURN_LINK | 6 | 1", "TURN_BEGIN_MS | 0 | 6", "TURN_STT_HYPOTHESIS | 3 | 6",
        "TURN_ROUTE | 1 | 6", "TURN_ACTION_OUTCOME | 1 | 6", "TURN_SPEECH_END_MS | 200 | 6",
        "TURN_TTS_PLAY_START_MS | 350 | 6",
    ])
    log.write_text("".join(line.replace("00:00Z", f"00:{i:02}Z")
                           for i, line in enumerate(log.read_text().splitlines(True))))
    rows = list(turns(log))
    assert rows[-1]["player_ms"] == 150
    assert android["episode"](rows, 1, 3) == dict(nonempty_turns=2, empty_turns=1,
                                                prior_generations=1, begin_to_success_player_ms=13000)
    for field, value in [("route", 4), ("outcome", None), ("wake", 2), ("words", None),
                         ("player_offset_ms", 0), ("begin_offset_ms", -1)]:
        with pytest.raises(ValueError):
            android["episode"]([*rows[:2], {**rows[-1], field: value}], 1, 3)
    with pytest.raises(ValueError):
        android["episode"](rows, 0, 3)


def test_only_ordered_core_offsets_can_produce_confirmation():
    intervals = report["server_intervals"]
    assert intervals({"action_begin_ms": 4, "action_confirmed_ms": 1}) == {}
    assert intervals({"action_begin_ms": 1}) == {}
    assert intervals({"generator_offset_ms": 12, "interpretation_ms": 5, "action_begin_ms": 3,
                      "action_confirmed_ms": 7}) == {"intent_to_confirmation_ms": 14, "executor_ms": 4}


def test_cadence_ignores_window_labels_and_excludes_cold_from_slow_count():
    turns = [dict(phase=phase, valid=True, row=[]) for phase in ["cold", "avatar", "hidden"]]
    points = [dict(visibility="visible", focused=True, toSubmit=ms) for ms in (910, 855, 580)]
    data = report["session"](dict(turns=turns, count=3, sent=3, cadence=points, blocked=0, error=None))
    assert data["slow_submissions"] == 1
    assert set(data["cadence"]) == {"toSubmit"}
    assert data["phases"]["avatar"]["toSubmit"]["p50"] == 855
    assert data["phases"]["hidden"]["toSubmit"]["p50"] == 580


def test_piper_report_matches_reversed_pairs_and_keeps_skips_in_policy_totals(tmp_path):
    rows = [dict(mode=mode, vad=1, i=i, total_ms=ms, **flags) for i, mode, ms, flags in [
        (0, "demand", 900, {}), (0, "prefetch", 460, {"prepared": True}),
        (1, "prefetch", 920, {"prepared": False}), (1, "demand", 890, {}),
        (2, "prefetch", 0, {"prepared": True, "error": "failed"}), (2, "demand", 780, {}),
        (3, "demand", 700, {}),
    ]]
    (tmp_path / "turns.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    result = report["report"](tmp_path)
    assert result["turns"]["prefetch-1"]["attempts"] == 3
    assert result["turns"]["prefetch-1"]["errors"] == ["failed"]
    pairs = result["piper_pairs"]
    assert pairs["loaded"]["demand"]["total_ms"]["p50"] == 900
    assert pairs["skipped"]["demand"]["total_ms"]["p50"] == 890
    assert "p95" not in pairs["skipped"]["prefetch"]["total_ms"]


def test_sql_observer_keeps_actual_commit_rollback_and_never_logs_bindings(tmp_path):
    from core.storage import Store
    observe = runpy.run_path(str(SCRIPTS / "voice-turn.py"))["sql_timings"]
    store = Store(tmp_path / "qa")
    with observe(store, tmp_path):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE qa(name TEXT)")
            db.execute("INSERT INTO qa VALUES (?)", ("private-marker",))
        with pytest.raises(RuntimeError):
            with store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM qa")
                raise RuntimeError("Rollback")
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM qa").fetchone()[0] == 1
    raw = (tmp_path / "sql.jsonl").read_text()
    assert "private-marker" not in raw and "DELETE" not in raw
    saved, rolled_back = map(json.loads, raw.splitlines())
    assert saved["begin_ms"] >= 0 and saved["transaction_ms"] >= saved["commit_ms"] >= 0
    assert rolled_back["rollback_ms"] >= 0 and "commit_ms" not in rolled_back
    assert report["report"](tmp_path)["sql_failures"] == 1
