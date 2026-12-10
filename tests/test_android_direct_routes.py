"""Exercise Android HTTP fallback with disposable, offline Robolectric and in-memory connections."""

import os
from pathlib import Path
import runpy
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path("ru/wildlik/wileyai/mobile")


def test_direct_profile_fallback_destinations_and_delivery(tmp_path):
    variables = ("WILEY_ANDROID_HOST_CLASSES", "WILEY_ROBOLECTRIC_ANDROID", "WILEY_GRADLE_MODULES")
    if not all(os.environ.get(key) for key in variables):
        pytest.skip("Offline Robolectric, Gradle cache and compiled Android classes are required")
    classes, android, cache = [Path(os.environ[key]) for key in variables]
    jars = runpy.run_path(str(ROOT / "scripts/test-memory-peer-host.py"))["classpath"](cache, tmp_path)
    classpath = os.pathsep.join(map(str, [tmp_path, classes, android, *jars]))
    source = ROOT / "android/app/src/main/java" / PACKAGE
    names = ("CloudProfileRoutes", "DirectTextRoute", "CloudChat", "SettingsRepository", "OfficialAPIProvider",
             "DirectCloudProvider", "BrainProvider", "ModelManager", "BrainController", "CloudPanel")
    files = [source / f"{name}.java" for name in names] + [ROOT / "tests/android/DirectProfileRouteHostTest.java"]
    subprocess.run(["javac", "-J-Xmx195m", "-encoding", "UTF-8", "-d", str(tmp_path), "-cp", classpath,
                    *map(str, files)], check=True, timeout=100)
    subprocess.run(["java", "-Xmx384m", "-Djava.awt.headless=true", "-Drobolectric.offline=true",
                    f"-Drobolectric.dependency.dir={android.parent}", f"-Djava.io.tmpdir={tmp_path}",
                    "-cp", classpath, "org.junit.runner.JUnitCore", "ru.wildlik.wileyai.mobile.DirectProfileRouteHostTest"],
                   check=True, timeout=140)
