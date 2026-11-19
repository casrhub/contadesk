# Contadesk

Modular desktop software for an accounting firm, delivered release by release.
**R1: CFDI Sync** downloads every client's invoices from the SAT bulk-download service (Descarga Masiva) using each client's e.firma. It runs as one batch for all clients and resumes on its own if the SAT fails or the app is closed.

```
backend/   Python (FastAPI + SQLite). All business logic. Talks to SAT via satcfdi.
desktop/   Tauri 2 + React + TypeScript. Windows/macOS shell; bundles the backend as a sidecar.
```

## Run in development

```bash
# 1. Backend (demo mode: fake SAT data, no e.firma needed)
cd backend
uv run python -m app            # http://127.0.0.1:8765/docs

# 2a. UI in the browser
cd desktop && npm install && npm run dev     # http://localhost:1420

# 2b. or as the desktop app (requires Rust: https://rustup.rs)
cd desktop && npm run tauri dev
```

Use the real SAT with `CFDI_SAT_MODE=real`. All settings are documented in `backend/app/config.py`.

Tests: `cd backend && uv run pytest`

## Build the installer

Run this on the target OS. The Windows installer must be built on Windows.

```bash
cd desktop
npm run release     # PyInstaller backend -> src-tauri/binaries, then tauri build (NSIS/MSI or DMG)
```

The release app starts the backend itself in real SAT mode, with a per-launch API token. It uses port 8765, or a random free port if 8765 is taken (another program, a leftover instance, or another user on a shared server).

## Logs, ports and data

| | Development (`uv run python -m app`) | Installed app |
|---|---|---|
| Port | 8765 (`CFDI_PORT`) | 8765, or random if taken. Shown in **Soporte** |
| Data + DB | `~/Library/Application Support/Contadesk` · `%LOCALAPPDATA%\Contadesk\Contadesk` (`CFDI_DATA_DIR`) | app data folder `mx.contadesk.app`. Shown in **Soporte** |
| Logs | terminal + `<data>/logs/contadesk.log` | `<data>/logs/contadesk.log` (rotating, 5×5 MB) + `backend-console.log` (raw sidecar output, catches crashes before logging starts) |

`/health` reports the version, mode, port, data folder and log file. If the backend doesn't answer within 45 s, the app shows an error screen with a button to open the log folder.

## How R1 works

- **Clients**: RFC, name, regime, plus the e.firma (.cer, .key, password). The e.firma is validated before saving (it must match the RFC and be a FIEL, not a CSD), then encrypted with a master key kept in the OS keychain.
- **Sync**: each client × month creates 4 SAT jobs (emitidos/recibidos × XML/metadata). A background worker drives each job through `pendiente → solicitado → descargando → completado`. Every step is persisted, transient SAT errors retry with backoff, and expired requests are re-sent automatically.
- **Metadata** supplies vigente/cancelado status and shows CFDIs whose XML is missing. The SAT does not serve XML for cancelled received CFDIs.
- **Storage**: `<data dir>/cfdi/<RFC>/<año>/<mes>/<emitidos|recibidos>/<UUID>.xml`, plus a SQLite index. Money is stored as exact decimals.
- **Outputs**: monthly dashboard across all clients, CFDI browser, Excel export per client and month, and manual XML/ZIP import as a fallback.

## Demo

Feature list and user test cases (Spanish): [`docs/R1-guia-demo.md`](docs/R1-guia-demo.md)

## Adding a module (R2+)

Create `backend/app/modules/<name>/` with `models.py` and `router.py`, register the router in `app/main.py` and the models in `app/db.py:init_db`, then add a page in `desktop/src/pages/`. Modules share `Client` and `Cfdi` from the core.
