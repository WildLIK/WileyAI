"""Exercise the shared credential/activation policy without an external endpoint."""

from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_direct_cloud_profile_policy(tmp_path):
    java, javac = shutil.which("java"), shutil.which("javac")
    if not java or not javac:
        pytest.skip("JDK unavailable")
    source = ROOT / "android/app/src/main/java/ru/wildlik/wileyai/mobile/CloudProfilePolicy.java"
    probe = ROOT / "tests/android/CloudProfilePolicyProbe.java"
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), str(source), str(probe)], check=True, timeout=30)
    subprocess.run([java, "-cp", str(tmp_path), "ru.wildlik.wileyai.mobile.CloudProfilePolicyProbe"], check=True, timeout=10)
