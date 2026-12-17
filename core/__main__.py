import argparse
import asyncio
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


class DesktopServer(uvicorn.Server):
    async def serve(self, sockets=None):
        loop = asyncio.get_running_loop()

        def request_shutdown():
            # Release read-only research leases before Uvicorn drains requests
            # and before Electron's timeout can kill the entire process.
            self.config.app.state.research.stop_active()
            self.should_exit = True

        def stop_after_parent():
            wait_for_parent()
            try:
                loop.call_soon_threadsafe(request_shutdown)
            except RuntimeError:
                # The event loop may already have stopped after another signal.
                pass

        threading.Thread(target=stop_after_parent, name="desktop-lifecycle", daemon=True).start()
        await super().serve(sockets=sockets)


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
    server = DesktopServer if args.parent_stdin else uvicorn.Server
    server(uvicorn.Config(app, log_level="warning", access_log=False)).run(sockets=[sock])


if __name__ == "__main__":
    main()
