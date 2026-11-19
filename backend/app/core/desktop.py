"""Open files and folders in the OS (Explorer / Finder) on the machine running the backend.

The backend always runs on the accountant's own computer (127.0.0.1 only), so it can open
files directly. Callers must pass only paths the backend produced itself, never user input.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def open_path(path: Path) -> None:
    """Open a file with its default app (Excel for .xlsx) or a folder in the file manager."""
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - path is backend-generated
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def reveal_path(path: Path) -> None:
    """Show a file selected inside its folder."""
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", str(path)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path.parent)])
