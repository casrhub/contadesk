"""Runtime settings, read from environment variables.

CFDI_DATA_DIR      where the database, XML files, exports and logs/ live (default: OS app-data dir,
                   with demo data in its "demo" subfolder; the desktop app passes its own app-data folder)
CFDI_SAT_MODE      "real" talks to the SAT web service, "fake" generates sample CFDIs (default: fake)
CFDI_VAULT_KEY     Fernet key for the e.firma vault; if unset, it is kept in the OS keychain
CFDI_API_TOKEN     if set, every request must send it in the X-Api-Token header (set by the desktop shell)
CFDI_HOST/PORT     bind address (default 127.0.0.1:8765, never expose this on the network)
CFDI_PARENT_PID    the desktop app's process id; the backend exits when that process is gone
CFDI_WORKER_INTERVAL  seconds between worker ticks (default 5)
CFDI_STATUS_BATCH     CFDIs verified against SAT per batch (default 20)
CFDI_STATUS_INTERVAL  seconds between periodic verification batches (default 60; urgent checks run at once)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir

APP_NAME = "Contadesk"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sat_mode: str = "fake"
    api_token: str | None = None
    vault_key: str | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    worker_interval: float = 5.0
    status_batch: int = 20
    status_interval: float = 60.0
    start_worker: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "contadesk.db"

    @property
    def cfdi_dir(self) -> Path:
        return self.data_dir / "cfdi"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def log_file(self) -> Path:
        return self.log_dir / "contadesk.log"


def load_settings() -> Settings:
    sat_mode = os.environ.get("CFDI_SAT_MODE", "fake").lower()
    if sat_mode not in ("real", "fake"):
        raise ValueError("CFDI_SAT_MODE must be 'real' or 'fake'")
    default_dir = Path(user_data_dir(APP_NAME, APP_NAME))
    data_dir = Path(os.environ.get("CFDI_DATA_DIR") or (default_dir if sat_mode == "real" else default_dir / "demo"))
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        data_dir=data_dir,
        sat_mode=sat_mode,
        api_token=os.environ.get("CFDI_API_TOKEN") or None,
        vault_key=os.environ.get("CFDI_VAULT_KEY") or None,
        host=os.environ.get("CFDI_HOST", "127.0.0.1"),
        port=int(os.environ.get("CFDI_PORT", "8765")),
        worker_interval=float(os.environ.get("CFDI_WORKER_INTERVAL", "5")),
        status_batch=int(os.environ.get("CFDI_STATUS_BATCH", "20")),
        status_interval=float(os.environ.get("CFDI_STATUS_INTERVAL", "60")),
    )


MODE_MARKER = "sat_mode.txt"


def claim_data_dir(settings: Settings) -> None:
    """Refuse to mix demo CFDIs and real ones in the same database.

    The first start writes the mode into the data folder; starting later in the other mode fails with
    a message that says which folder to use instead.
    """
    marker = settings.data_dir / MODE_MARKER
    if not marker.exists():
        marker.write_text(settings.sat_mode)
        return
    saved = marker.read_text().strip()
    if saved != settings.sat_mode:
        raise RuntimeError(
            f"{settings.data_dir} contiene datos en modo '{saved}' y se intentó abrir en modo "
            f"'{settings.sat_mode}'. Use otra carpeta con CFDI_DATA_DIR para no mezclar datos de "
            f"demostración con datos reales."
        )
