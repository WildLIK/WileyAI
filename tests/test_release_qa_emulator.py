import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


spec = importlib.util.spec_from_file_location(
    "release_qa", Path(__file__).resolve().parents[1] / "scripts/release-qa-emulator.py"
)
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)


def age(path):
    old = time.time() - 7200
    os.utime(path, (old, old))


def mark(run, **changes):
    data = dict(version=1, id="a" * 32, directory=str(run), pid=123,
                emulator_pid=456, started=time.time() - 7200) | changes
    marker = run / ".wileyai-qa-run.json"
    marker.write_text(json.dumps(data), encoding="utf-8")
    age(marker)
    age(run)
    return marker


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    root = tmp_path / "scratch"
    root.mkdir()
    monkeypatch.setenv("WILEYAI_QA_SCRATCH", str(root))
    monkeypatch.delenv("WILEYAI_QA_TEMP_GC", raising=False)
    monkeypatch.setattr(qa, "alive", lambda pid: False)
    monkeypatch.setattr(qa, "active_emulator", lambda: False)
    return root


def test_only_old_valid_idle_run_is_collected(scratch):
    valid = scratch / "run-owned"
    valid.mkdir()
    mark(valid)
    for name in ("unmarked", "malformed", "copied", "invalid-pid", "recent", "legacy"):
        run = scratch / ("run-" + name)
        run.mkdir()
        if name == "malformed":
            (run / ".wileyai-qa-run.json").write_text("{", encoding="utf-8")
        if name == "copied":
            mark(run, directory=str(valid))
        if name == "invalid-pid":
            mark(run, pid=True)
        if name == "recent":
            mark(run)
            run.touch()
        if name == "legacy":
            mark(run, version=None, directory=None)
    assert qa.collect_garbage() == [str(valid)]
    assert {p.name for p in scratch.iterdir()} == {
        "run-unmarked", "run-malformed", "run-copied", "run-invalid-pid", "run-recent", "run-legacy"
    }


def test_controller_or_emulator_alive_blocks_cleanup(scratch, monkeypatch):
    run = scratch / "run-active"
    run.mkdir()
    mark(run)
    for running in (123, 456):
        monkeypatch.setattr(qa, "alive", lambda pid: pid == running)
        assert qa.collect_garbage() == []
        assert run.exists()


def test_opt_in_system_temp_has_same_ownership_requirement(scratch, tmp_path, monkeypatch):
    monkeypatch.setenv("WILEYAI_QA_TEMP_GC", "1")
    monkeypatch.setattr(qa.tempfile, "gettempdir", lambda: str(tmp_path))
    unrelated = tmp_path / "WileyAI-Release-QA-other"
    unrelated.mkdir()
    age(unrelated)
    assert qa.collect_garbage() == []
    assert unrelated.exists()


def make_link(link, target, directory=False):
    if os.name == "nt" and directory:
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       check=True, capture_output=True)
    else:
        try:
            link.symlink_to(target, target_is_directory=directory)
        except OSError as error:
            pytest.skip(f"symbolic-link creation unavailable: {error}")


def test_junctions_and_redirected_scratch_are_rejected(scratch, tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    real = outside / "run-owned"
    real.mkdir()
    mark(real)
    make_link(scratch / "run-redirected", real, directory=True)
    valid = scratch / "run-nested-link"
    valid.mkdir()
    make_link(valid / "redirected", real, directory=True)
    mark(valid)
    assert qa.collect_garbage() == []
    alias = tmp_path / "scratch-alias"
    make_link(alias, outside, directory=True)
    monkeypatch.setenv("WILEYAI_QA_SCRATCH", str(alias))
    assert qa.collect_garbage() == []
    assert real.exists() and valid.exists()


def test_a_marker_symlink_does_not_authorize_cleanup(scratch, tmp_path):
    run = scratch / "run-owned"
    run.mkdir()
    marker = mark(run)
    elsewhere = tmp_path / "outside-marker"
    marker.rename(elsewhere)
    make_link(marker, elsewhere)
    age(run)
    assert qa.collect_garbage() == []
    assert run.exists() and elsewhere.exists()


def test_liveness_does_not_signal_a_process():
    child = subprocess.Popen([sys._base_executable, '-c', 'import time; time.sleep(30)'])
    try:
        assert qa.alive(child.pid)
        time.sleep(.3)
        assert child.poll() is None
    finally:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
    assert not qa.alive(child.pid)
