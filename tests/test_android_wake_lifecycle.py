from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "android/app/src/main/java/ru/wildlik/wileyai/mobile"


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    classes = tmp_path_factory.mktemp("wake-lifecycle")
    subprocess.run([
        javac, "-encoding", "UTF-8", "-d", str(classes),
        str(SOURCE / "WakeLifecycle.java"), str(SOURCE / "VoiceTelemetry.java"),
        str(SOURCE / "VisLifecycle.java"),
        str(ROOT / "tests/android/WakeLifecycleProbe.java"),
    ], check=True, capture_output=True, text=True, timeout=30)
    return java, classes


@pytest.mark.parametrize("case", [
    "shutdown", "rebind", "launch-denied", "stop", "role-lost", "permission-lost",
    "stale", "duplicate", "retry-budget", "status", "silent-input", "resume-without-pcm",
    "external-owner", "vis-callbacks",
])
def test_wake_lifecycle(probe, case):
    java, classes = probe
    subprocess.run([java, "-cp", str(classes), "ru.wildlik.wileyai.mobile.WakeLifecycleProbe", case],
                   check=True, timeout=10)


def test_only_user_actions_write_wake_preference():
    writers = [
        file.name for file in SOURCE.glob("*.java")
        if 'putBoolean("handsfree_enabled"' in file.read_text(encoding="utf-8-sig")
    ]
    assert writers == ["HandsFreeService.java"]
    code = (SOURCE / writers[0]).read_text(encoding="utf-8-sig")
    assert code.count('putBoolean("handsfree_enabled"') == 1
    assert 'setDesired(this, false)' in code  # notification stop
