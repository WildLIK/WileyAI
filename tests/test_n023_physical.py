"""Synthetic numeric packet traces. No browser, device, model or audio file is needed."""
from pathlib import Path
import runpy

import numpy as np
import pytest


probe = runpy.run_path(str(Path(__file__).parents[1] / "scripts/performance/voice-physical.py"))


def trace():
    ref = np.full(200, -78.)
    for start, n in [(6, 12), (24, 6), (50, 23), (95, 4), (121, 21), (158, 10)]:
        ref[start:start+n] = -12
    mic = np.zeros((400, 6))
    mic[:, 0] = np.arange(len(mic)) * 10
    mic[:, 1] = np.arange(len(mic)) * 480
    mic[:, 2] = 480
    mic[:, 4:] = -82
    mic[110:310, 4:] = np.maximum(-82, ref[:, None] - 42)
    return mic, ref


def test_onset_measures_sound_not_playing_or_one_spike():
    mic, ref = trace()
    mic[101, 4:] = -30
    result = probe["onset"](mic, 1000, ref)
    assert result["template_lag"] == 100
    assert result["player_sound"] == result["threshold5"] == result["threshold7"] == 160
    assert result["correlation"] > .99


@pytest.mark.parametrize("column,damage", [(0, 3), (1, 480), (2, -1), (3, 4), (4, np.nan)])
def test_bad_sensor_window_cannot_prove_playback(column, damage):
    mic, ref = trace()
    mic[117, column] += damage
    with pytest.raises(ValueError, match="packets"):
        probe["onset"](mic, 1000, ref)


def test_silence_repeated_tones_and_short_windows_are_inconclusive():
    mic, ref = trace()
    detect = probe["onset"]
    with pytest.raises(ValueError, match="coverage"):
        detect(mic, 40, ref)
    with pytest.raises(ValueError, match="reference"):
        detect(mic, 1000, ref[:20])
    mic[:, 4:] = -81
    with pytest.raises(ValueError, match="ambiguous"):
        detect(mic, 1000, ref)
    periodic = np.tile([-70.] * 10 + [-12.] * 10, 10)
    mic[100:340, 4:] = np.tile(periodic[:20], 12)[:, None] - 32
    with pytest.raises(ValueError, match="ambiguous"):
        detect(mic, 1000, periodic)


def test_no_small_sample_percentiles():
    assert probe["quantiles"](list(range(29))) == {"n": 29}
    assert probe["quantiles"](list(range(30))) == {"n": 30, "p50": 14.5, "p95": 28}


def test_sustained_gpu_requires_consecutive_readings_on_both_sides():
    classify = probe["sustained_gpu"]
    series = [(i * 3000, load) for i, load in enumerate([90, 93, 98, 95, 92, 0])]
    assert classify(series, 5000, 9000)
    assert not classify(series, 9000, 12500)
    assert not classify(series[1:], 5000, 9000)
    assert not classify([(0, 90), (3000, 91), (6000, 30), (9000, 95), (12000, 92)], 5000, 9000)
    assert not classify([(0, 90), (3000, 91), (6000, 92), (15000, 95), (18000, 92)], 5000, 9000)
