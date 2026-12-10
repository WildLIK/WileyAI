"""
Release-QA emulator harness.

Runs the QA Android emulator with every writable artefact outside the system
drive: the AVD home (where emulator.exe stores the writable copy of the AVD,
including the ram.img RAM backing) is created under a configurable scratch
root, not under %TEMP%.

Only marked runs under a canonical scratch path are eligible for cleanup.
Ambiguous paths, active emulators and legacy runs are left for manual review.

Usage:
    python scripts/release-qa-emulator.py [--port 5570] [--boot-timeout 300]
Environment:
    WILEYAI_QA_SDK       SDK root        (default local/release-qa/sdk)
    WILEYAI_QA_AVD       master AVD dir  (default local/release-qa/avd)
    WILEYAI_QA_SCRATCH   run root        (default local/release-qa/runs;
                                         point it at any non-system drive)
    WILEYAI_QA_TEMP_GC=1 also reap stale %TEMP%\\WileyAI-Release-QA-* leftovers
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
STALE_AFTER_SECONDS = 3600
MARKER = ".wileyai-qa-run.json"


def scratch_root() -> Path:
    override = os.environ.get("WILEYAI_QA_SCRATCH")
    root = Path(override) if override else PROJECT / "local" / "release-qa" / "runs"
    root.mkdir(parents=True, exist_ok=True)
    return root


def alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: PID absent
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        try:
            return kernel.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


def active_emulator() -> bool:
    # On Windows the launcher can exit before its QEMU child. If we cannot
    # rule out an orphan from this run, defer cleanup until the emulators exit.
    if os.name != "nt":
        return False
    try:
        tasks = subprocess.run(["tasklist.exe", "/fo", "csv", "/nh"], check=True,
                               capture_output=True, text=True, errors="replace", timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW)
        return any(row and (row[0].casefold() == "emulator.exe" or
                            row[0].casefold().startswith("qemu-system"))
                   for row in csv.reader(io.StringIO(tasks.stdout)))
    except (OSError, subprocess.SubprocessError):
        return True


def redirected(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def canonical(path: Path) -> bool:
    return path.resolve(strict=True) == path and not any(
        redirected(part.lstat()) for part in (path, *path.parents)
    )


def plain_tree(directory: Path) -> bool:
    with os.scandir(directory) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            if redirected(info) or (stat.S_ISDIR(info.st_mode) and not plain_tree(Path(entry.path))):
                return False
    return True


def reap(root: Path, directory: Path, prefix: str, *, owner=None) -> bool:
    try:
        if (directory.parent != root or not directory.name.startswith(prefix) or
                not canonical(directory) or not directory.is_dir()):
            return False
        marker_path = directory / MARKER
        marker_info = marker_path.lstat()
        if redirected(marker_info) or not stat.S_ISREG(marker_info.st_mode) or marker_info.st_size > 4096:
            return False
        marker = json.loads(marker_path.read_text("utf-8"))
        if (not isinstance(marker, dict) or type(marker.get("version")) is not int or marker["version"] != 1 or
                not isinstance(marker.get("id"), str) or not re.fullmatch(r"[a-f0-9]{32}", marker["id"]) or
                marker.get("directory") != str(directory)):
            return False
        pid, emulator_pid, started = (marker.get(key) for key in ("pid", "emulator_pid", "started"))
        if (type(pid) is not int or not 0 < pid <= 0xffffffff or type(emulator_pid) is not int or
                not 0 <= emulator_pid <= 0xffffffff or type(started) not in (int, float) or
                not 0 < started <= time.time() or not math.isfinite(started)):
            return False
        if owner is None:
            if time.time() - max(started, marker_info.st_mtime, directory.stat().st_mtime) < STALE_AFTER_SECONDS:
                return False
            if alive(pid):
                return False
        elif pid != os.getpid() or marker["id"] != owner:
            return False
        if emulator_pid and alive(emulator_pid):
            return False
        if not plain_tree(directory) or not canonical(directory):
            return False
        current = marker_path.lstat()
        if redirected(current) or (current.st_ino, current.st_dev, current.st_size, current.st_mtime_ns) != (
                marker_info.st_ino, marker_info.st_dev, marker_info.st_size, marker_info.st_mtime_ns):
            return False
        shutil.rmtree(directory)
        return True
    except (OSError, ValueError, RuntimeError, RecursionError):
        return False


def collect_garbage() -> list[str]:
    if active_emulator():
        return []
    removed = []
    locations = [(scratch_root().absolute(), "run-")]
    if os.environ.get("WILEYAI_QA_TEMP_GC") == "1":
        locations.append((Path(tempfile.gettempdir()).absolute(), "WileyAI-Release-QA-"))
    for root, prefix in locations:
        for directory in root.glob(prefix + "*"):
            if reap(root, directory, prefix):
                removed.append(str(directory))
    return removed


def free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", preferred))
        except OSError:
            return 0  # let the emulator pick its own port
    return preferred


def prepare_avd_home(master: Path, home: Path) -> Path:
    """Copies the master AVD (ini + config) into the run-local AVD home, which
    lives inside the scratch run: the emulator writes its writable copy (the
    ram.img RAM backing) next to the .ini, so it dies with the run."""
    home.mkdir(parents=True, exist_ok=True)
    ini = master / "wiley_release_qa.ini"
    if not ini.is_file():
        raise SystemExit(f"Master AVD descriptor not found: {ini}")
    content = ini.read_text("utf-8")
    lines = []
    for line in content.splitlines():
        if line.startswith("path="):
            # The master tree stays read-only; emulator -read-only writes its
            # working copy next to the .ini, which is why the AVD home itself
            # must live on the scratch drive.
            lines.append(f"path={home / 'wiley_release_qa.avd'}")
        else:
            lines.append(line)
    (home / "wiley_release_qa.ini").write_text("\n".join(lines) + "\n", encoding="utf-8")
    source_avd = master / "wiley_release_qa.avd"
    target_avd = home / "wiley_release_qa.avd"
    shutil.copytree(source_avd, target_avd)
    return home


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=5570)
    parser.add_argument("--boot-timeout", type=int, default=300)
    parser.add_argument("--cleanup-only", action="store_true", help="check for owned stale runs without starting an emulator")
    args = parser.parse_args()

    for directory in collect_garbage():
        print(f"Reaped stale QA run: {directory}")
    if args.cleanup_only:
        return 0

    sdk = Path(os.environ.get("WILEYAI_QA_SDK") or PROJECT / "local" / "release-qa" / "sdk")
    master = Path(os.environ.get("WILEYAI_QA_AVD") or PROJECT / "local" / "release-qa" / "avd")
    emulator = sdk / "emulator" / "emulator.exe"
    adb = sdk / "platform-tools" / "adb.exe"
    if not emulator.is_file():
        raise SystemExit(f"Emulator not found: {emulator}")

    port = free_port(args.port)
    if not port:
        raise SystemExit(f"QA emulator port {args.port} is already in use")
    scratch = scratch_root().absolute()
    if not canonical(scratch):
        raise SystemExit("QA scratch directory is redirected")
    run = Path(tempfile.mkdtemp(prefix="run-", dir=scratch))
    owner = uuid.uuid4().hex
    marker = {"version": 1, "id": owner, "directory": str(run), "pid": os.getpid(),
              "emulator_pid": 0, "started": time.time()}
    (run / MARKER).write_text(json.dumps(marker), encoding="utf-8")
    home = prepare_avd_home(master, run / "avd-home")
    emulator_home = run / "emulator-home"
    emulator_home.mkdir()
    temporary = run / "temp"
    temporary.mkdir()
    print(f"QA run directory (outside the system drive): {run}")
    print(f"AVD home: {home}")

    env = {
        **os.environ,
        "ANDROID_SDK_ROOT": str(sdk),
        "ANDROID_SDK_HOME": str(run),
        "ANDROID_AVD_HOME": str(home),
        "ANDROID_USER_HOME": str(home),
        "ANDROID_EMULATOR_HOME": str(emulator_home),
        "TEMP": str(temporary), "TMP": str(temporary),
    }
    command = [
        str(emulator), "-avd", "wiley_release_qa", "-read-only", "-no-snapshot",
        "-no-window", "-no-audio", "-gpu", "swiftshader_indirect", "-port", str(port),
    ]
    print("Launch:", " ".join(command))
    process = subprocess.Popen(command, cwd=str(PROJECT), env=env)
    status = 0
    try:
        marker["emulator_pid"] = process.pid
        (run / MARKER).write_text(json.dumps(marker), encoding="utf-8")
        deadline = time.time() + args.boot_timeout
        booted = False
        while time.time() < deadline:
            if process.poll() is not None:
                break
            probe = subprocess.run(
                [str(adb), "-s", f"emulator-{port}", "shell", "getprop", "sys.boot_completed"],
                capture_output=True, text=True, timeout=20,
            )
            if probe.returncode == 0 and probe.stdout.strip() == "1":
                booted = True
                break
            time.sleep(5)
        if not booted:
            print("Emulator did not finish booting in time", file=sys.stderr)
            status = 1
        else:
            print(f"Emulator booted: emulator-{port}")
            process.wait()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if not active_emulator():
            reap(scratch, run, "run-", owner=owner)
    return status


if __name__ == "__main__":
    sys.exit(main())
