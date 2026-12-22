"""The installed backend exits when the desktop app that launched it is gone."""

import subprocess
import sys
import time


def test_backend_exits_when_the_app_is_gone():
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # stands in for the desktop app
    backend = subprocess.Popen([sys.executable, "-c", (
        "import time; from app.core.parent_watch import watch_parent; "
        f"watch_parent('{app.pid}'); time.sleep(60)")])
    try:
        time.sleep(1)
        assert backend.poll() is None  # keeps running while the app is open
        app.kill()
        app.wait()
        assert backend.wait(timeout=10) == 0
    finally:
        for p in (app, backend):
            if p.poll() is None:
                p.kill()


def test_no_watch_outside_the_desktop_app():
    from app.core.parent_watch import watch_parent
    watch_parent(None)
    watch_parent("not-a-pid")  # logged and ignored
