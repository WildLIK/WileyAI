"""Synthetic numeric tests for the physical Android measurement. No audio fixtures."""
from pathlib import Path
import runpy

import pytest

tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/performance/voice-android.py"))
locate = tool["acoustic_turn"]


def signals():
    ticks = [(i * 10, i * 480, 0, 480) for i in range(300)]
    levels = [-80] * len(ticks)
    levels[30:80] = [-51] * 50
    levels[192:252] = [-60] * 60
    return ticks, levels


def test_physical_edges_are_independent_of_android_callbacks():
    ticks, levels = signals()
    for player in (1450, 1700):
        edge = locate(ticks, levels, (200, 860), player)
        assert edge["command_end_ms"] == 800
        assert edge["audible_ms"] == 1920
        assert edge["response_ms"] == 1120
        assert edge["player_to_sound_ms"] == 1920 - player


def test_no_physical_onset_for_callback_noise_or_missing_command():
    ticks, levels = signals()
    levels[192:] = [-80] * 108
    levels[200] = -20
    assert locate(ticks, levels, (200, 860), 1700) is None
    ticks, levels = signals()
    levels[:100] = [-80] * 100
    assert locate(ticks, levels, (200, 860), 1700) is None
    levels[35:80] = [-51] * 45
    levels[120:165] = [-50] * 45
    assert locate(ticks, levels, (200, 860), 1700) is None


@pytest.mark.parametrize("packet", [(990, 48000, 0, 480), (1000, 48000, 1, 480),
                                    (1000, 48000, 0, 240), (1000, 47520, 0, 480)])
def test_bad_sensor_clock_or_gap_invalidates_measurement(packet):
    ticks, levels = signals()
    ticks[100] = packet
    with pytest.raises(ValueError):
        locate(ticks, levels, (200, 860), 1700)


def test_clock_intersection_accounts_for_uptime_quantisation():
    offset, error = tool["clock_range"]([(1000, 1020, 900), (1108, 1114, 1000)])
    assert (offset, error) == (106, 8)
    with pytest.raises(ValueError):
        tool["clock_range"]([(1000, 1020, 900), (1108, 1114, 500)])


def test_envelope_match_rejects_click_and_accepts_small_offset():
    ref = [i % 7 for i in range(55)]
    check = tool["envelope_match"]
    assert check([1] * 5 + ref + [1] * 6, 6, ref) == pytest.approx(1.0)
    assert check([0] * 9 + [1] + [0] * 56, 6, ref) < .6


def test_no_small_sample_tail():
    dist = tool["distribution"]
    assert dist([]) == dict(n=0, median=None, p95=None, p99=None)
    assert dist(range(29))["p95"] is None
    assert dist(range(1, 31)) == dict(n=30, median=15.5, p95=29, p99=None)
    assert dist(range(1, 101))["p99"] == 99


def fixture(number):
    ticks, levels = signals()
    levels[192:252] = [-55 - i % 11 for i in range(60)]
    return dict(device_clock=1, series="single", number=number, state={"bt": 0}, routed=2,
                sync1=[[100, 110, 100]], sync2=[[2600, 2610, 2600]],
                cb=ticks, db=levels, playback=[200, 860],
                events=[[1700, 51, "TURN_TTS_PLAY_START_MS", 1700]])


def test_device_measurement_rejects_mixed_turns_bluetooth_and_self_reference():
    check = tool["device_measurement"]
    ref, trial = fixture(1), fixture(2)
    result = check(trial, ref)
    assert result["turn"] == 51 and result["response_ms"] == 1120
    assert result["sync_error_ms"] == 10
    assert result["correlation"] == pytest.approx(1)
    with pytest.raises(ValueError):
        check(ref, ref)
    with pytest.raises(ValueError):
        check(dict(trial, routed=8), ref)
    with pytest.raises(ValueError):
        check(dict(trial, events=trial["events"] + [[2500, 52, "PLAY_DONE", 1]]), ref)
    trial["db"][192:252] = [-60] * 60
    assert check(trial, ref) is None


def test_invalid_clock_is_never_reported_as_latency():
    with pytest.raises(ValueError):
        tool["clock_range"]([(1000, 1002, float("nan"))])
    with pytest.raises(ValueError):
        tool["clock_range"]([(1000, float("inf"), 900)])


def test_click_before_reply_is_not_validated_by_onstart():
    ref, trial = fixture(1), fixture(2)
    trial["db"][170:176] = [-45] * 6
    assert tool["device_measurement"](trial, ref) is None
