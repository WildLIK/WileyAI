from pathlib import Path
import shutil
import subprocess

import pytest


def test_universal_selection_and_confirmation(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK required")
    root = Path(__file__).resolve().parents[1]
    sources = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path),
                    str(sources / "MediaSelection.java"), str(root / "tests/android/MediaSelectionProbe.java")],
                   check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.MediaSelectionProbe"],
                   check=True, timeout=10)


def test_playback_sources_and_transition_deduplication(tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK required")
    root = Path(__file__).resolve().parents[1]
    sources = root / "android/app/src/main/java/ru/wildlik/wileyai/mobile"
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path),
                    str(sources / "MediaSelection.java"), str(sources / "MediaPlayback.java"),
                    str(root / "tests/android/MediaPlaybackProbe.java")], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.MediaPlaybackProbe"],
                   check=True, timeout=10)
