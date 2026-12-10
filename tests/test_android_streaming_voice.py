"""Exercise the strict answer frame and the actual LocalVoice stream admission on the host."""

from pathlib import Path
import shutil
import subprocess

import pytest
from test_android_audio_arbitration import write_audio_focus_stubs


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/app/src/main/java/ru/wildlik/wileyai/mobile"


@pytest.mark.parametrize("probe", ["VerifiedVoiceTextProbe", "StreamingLocalVoiceProbe"])
def test_android_streaming_voice(probe, tmp_path):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    files = [ROOT / f"tests/android/{probe}.java"]
    if probe == "VerifiedVoiceTextProbe":
        files.append(SOURCE / "VerifiedVoiceText.java")
    else:
        files.extend(SOURCE / name for name in ("LocalVoice.java", "VoiceOutput.java", "VoiceTelemetry.java", "VoicePronunciation.java"))
        files.append(ROOT / "tests/android/LocalVoiceProbe.java")
        files.extend(path for path in (ROOT / "tests/android/tts_stubs").rglob("*.java")
                     if path.name not in {"Context.java", "Log.java"})
        files.extend(write_audio_focus_stubs(tmp_path))
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), *map(str, files)], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), f"ru.wildlik.wileyai.mobile.{probe}"], check=True, timeout=15)
