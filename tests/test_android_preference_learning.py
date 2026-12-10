"""Check the Android statement policy and real storage decisions using isolated host SQLite."""

import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path("ru/wildlik/wileyai/mobile")
SOURCE = ROOT / "android/app/src/main/java" / PACKAGE
FIXTURES = ROOT / "tests/android"


def run_java(tmp_path, sources, name, args=(), jars=()):
    javac, java = shutil.which("javac"), shutil.which("java")
    if not javac or not java:
        pytest.skip("JDK unavailable")
    cp = os.pathsep.join(map(str, (tmp_path, *jars)))
    subprocess.run([javac, "-encoding", "UTF-8", "-d", str(tmp_path), "-cp", cp, *map(str, sources)], check=True, timeout=60)
    subprocess.run([java, "-cp", cp, f"ru.wildlik.wileyai.mobile.{name}", *map(str, args)], check=True, timeout=60)


def test_android_preference_admission(tmp_path):
    run_java(tmp_path, [SOURCE / "ReplyPreference.java", FIXTURES / "ReplyPreferenceProbe.java"], "ReplyPreferenceProbe")


def test_android_preference_sqlite(tmp_path):
    configured = os.environ.get("WILEY_SQLITE_JDBC_JAR")
    jars = [Path(configured)] if configured else []
    for root in (Path(os.environ.get("GRADLE_USER_HOME", Path.home() / ".gradle")), ROOT / "local/android-gradle"):
        jars += sorted((root / "caches/modules-2/files-2.1/org.xerial/sqlite-jdbc").glob("3.41.*/*/*.jar"))
    jar = next((path for path in jars if path.is_file()), None)
    if not jar:
        pytest.skip("SQLite JDBC 3.41.x unavailable offline (WILEY_SQLITE_JDBC_JAR)")
    path = tmp_path / "phone.db"
    with sqlite3.connect(path) as db:
        for source, keys in [("LocalChatRepository.java", ["CHATS", "MESSAGES"]), ("MemorySchema.java", ["ITEMS"])]:
            java = (SOURCE / source).read_text(encoding="utf-8")
            for key in keys:
                db.execute(re.search(rf'static final String {key} = "([^"]+)"', java)[1])
    probe = ROOT / "android/app/src/androidTest/java" / PACKAGE / "PreferenceLearningProbe.java"
    run_java(tmp_path, [SOURCE / "ReplyPreference.java", SOURCE / "PreferenceLearning.java", probe,
                        *(FIXTURES / "preference_stubs").rglob("*.java")], "PreferenceSqliteHost", [path], [jar])
