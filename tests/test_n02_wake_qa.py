"""Timing and numeric journal checks for the separately installed wake probe."""
from pathlib import Path
import runpy

import pytest

START = 1797078365000
ELAPSED = 1200000000000
summarize = runpy.run_path(str(Path(__file__).parents[1] /
                                  "scripts/performance/android-wake-qa/summarize.py"))["summarize"]


def marker(step, offset, result=0, trial=ELAPSED, wall_offset=0):
    lo = trial + offset * 1_000_000
    return f"N02_PROBE {trial} {step} {lo} {START + offset + wall_offset} {lo + 100000} {result}"


def row(at, name, value=0, session=17):
    return f"{START + at}|{session}|{name}|{value}"


def timed(reasons=(), *, frames=112000, outcome=2, stop=1):
    markers = [marker(1, 0), marker(2, 500), marker(4, 7501, outcome), marker(5, 7510, outcome)]
    logs = [row(3, "WAKE_START"), row(490, "WAKE_READY"), row(590, "WAKE_FIRST_PCM", 2048)]
    logs += [row(2000 + i * 120, "WAKE_FINAL_REJECTION", value) for i, value in enumerate(reasons)]
    logs += [row(7503, "WAKE_READ_SAMPLES", frames),
             row(7503, "WAKE_DECODER_FINALS", len(reasons)),
             row(7503, "WAKE_REJECTED_FINALS", len(reasons)),
             row(7507, "WAKE_STOP_REASON", stop)]
    return markers, logs


@pytest.mark.parametrize(("reasons", "label"), [
    ([], "no_final"), ([1], "empty_final"), ([2], "confidence"), ([3], "phrase"),
    ([2, 3], "mixed"), ([2, 2], "confidence"),
])
def test_wake_timeout_with_complete_coverage_classifies_observed_finals(reasons, label):
    markers, logs = timed(reasons)
    assert summarize(markers, logs)[ELAPSED]["status"] == label


def test_candidate_timestamp_must_be_on_the_same_monotonic_clock():
    markers, logs = timed(stop=2)
    marks = [*markers[:2], marker(3, 7499, ELAPSED // 1_000_000 + 7460), marker(5, 7510, 1)]
    logs[-3] = row(7503, "WAKE_DECODER_FINALS", 1)
    assert summarize(marks, logs)[ELAPSED]["status"] == "accepted"
    marks[2] = marker(3, 7499, ELAPSED // 1_000_000 - 1)
    assert summarize(marks, logs)[ELAPSED]["status"] == "incomplete"


def test_short_capture_mixed_sessions_unpaired_events_or_missing_footer_are_inconclusive():
    markers, logs = timed([2], frames=81920)
    assert summarize(markers, logs)[ELAPSED]["status"] == "coverage_inconclusive"
    assert summarize(markers[:-1], logs)[ELAPSED]["status"] == "incomplete"
    assert summarize(markers, logs[:-1])[ELAPSED]["status"] == "incomplete"
    wrong_session = [*logs[:-1], row(7507, "WAKE_STOP_REASON", 1, session=18)]
    assert summarize(markers, wrong_session)[ELAPSED]["status"] == "incomplete"
    assert summarize(markers, logs[:3] + logs[4:])[ELAPSED]["status"] == "incomplete"


def test_interrupted_trial_and_wall_clock_jump_are_not_counted_as_no_final():
    markers, logs = timed(outcome=5)
    assert summarize(markers, logs)[ELAPSED]["status"] == "capture_interrupted"
    markers[-1] = marker(5, 7510, 5, wall_offset=80)
    assert summarize(markers, logs)[ELAPSED]["status"] == "clock_unstable"


def test_contaminated_or_overlapping_inputs_fail_closed():
    markers, logs = timed()
    with pytest.raises(ValueError, match="Unexpected diagnostic"):
        summarize(markers, [*logs, "extra payload"])
    second = [marker(1, 1000, trial=ELAPSED + 100_000), marker(5, 2000, trial=ELAPSED + 100_000)]
    with pytest.raises(ValueError, match="Overlapping"):
        summarize(markers + second, logs)
