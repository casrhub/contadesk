"""Exit when the desktop app that started us is gone.

The installed backend is a PyInstaller one-file executable: a small launcher that unpacks Python and
runs the real backend as its child. When the desktop app closes it stops the launcher, not the child,
so without this every open and close of Contadesk would leave a backend running in the background.
The app passes its own process id in CFDI_PARENT_PID; this also covers the app crashing.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time

log = logging.getLogger("contadesk")


def _wait_windows(pid: int) -> bool:
    """Block until the process exits. False if it can't be watched (already gone or no access)."""
    import ctypes

    synchronize, infinite = 0x00100000, 0xFFFFFFFF
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(synchronize, False, pid)
    if not handle:
        return False
    try:
        kernel32.WaitForSingleObject(handle, infinite)
    finally:
        kernel32.CloseHandle(handle)
    return True


def _alive_posix(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _watch(pid: int) -> None:
    if sys.platform == "win32":
        _wait_windows(pid)
    else:
        while _alive_posix(pid):
            time.sleep(2)
    log.info("desktop app (pid %s) closed: stopping the backend", pid)
    logging.shutdown()
    os._exit(0)


def watch_parent(pid_text: str | None) -> None:
    """Start watching in the background; does nothing outside the desktop app."""
    if not pid_text:
        return
    try:
        pid = int(pid_text)
    except ValueError:
        log.warning("CFDI_PARENT_PID inválido: %r", pid_text)
        return
    threading.Thread(target=_watch, args=(pid,), name="parent-watch", daemon=True).start()
