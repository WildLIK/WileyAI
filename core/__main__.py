import argparse
import os
import socket
import sys
import threading

import uvicorn

from .api import create_app


def wait_for_parent():
    if os.name != "nt":
        sys.stdin.buffer.read()
        return
    # A blocking CRT read holds the stdin fd lock. Native NumPy/OpenBLAS
    # initialization also inspects that descriptor and can deadlock.
    import ctypes
    import msvcrt
    import time
    from ctypes import wintypes

    pipe = wintypes.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
    peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
    peek.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                     wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD]
    peek.restype = wintypes.BOOL
    while peek(pipe, None, 0, None, None, None):
        time.sleep(0.2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--parent-stdin", action="store_true")
    args = parser.parse_args()
    app = create_app()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", args.port))
    app.state.local_port = sock.getsockname()[1]
    print(f"WILEYAI_PORT={sock.getsockname()[1]}", flush=True)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
    if args.parent_stdin:
        def stop_after_parent():
            wait_for_parent()
            server.should_exit = True
        threading.Thread(target=stop_after_parent, name="desktop-lifecycle", daemon=True).start()
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
