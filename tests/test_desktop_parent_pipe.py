import os
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(os.name != "nt", reason="Windows CRT stdin lock")
def test_parent_monitor_does_not_lock_stdin_descriptor(tmp_path):
    check = tmp_path / "checked"
    code = """
import msvcrt, sys, threading, time
from pathlib import Path
from core.__main__ import wait_for_parent
w = threading.Thread(target=wait_for_parent, daemon=True)
w.start()
time.sleep(0.2)
msvcrt.get_osfhandle(sys.stdin.fileno())
Path(sys.argv[1]).touch()
w.join()
"""
    process = subprocess.Popen([sys.executable, "-c", code, str(check)], stdin=subprocess.PIPE)
    try:
        for _ in range(60):
            if check.exists() or process.poll() is not None:
                break
            time.sleep(0.1)
        assert check.exists() and process.poll() is None
        process.stdin.close()
        assert process.wait(5) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
