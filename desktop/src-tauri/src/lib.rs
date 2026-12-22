//! Desktop shell.
//!
//! Release builds start the Python backend as a sidecar:
//! - bound to 127.0.0.1, on port 8765 when free, otherwise on any free port
//!   (another program, a leftover instance, or another user on a shared server may hold 8765);
//! - with a random per-launch API token, so other local programs cannot drive the API;
//! - with CFDI_DATA_DIR set to this app's data folder, so the shell knows where logs live
//!   even when the backend fails to start. Its console output goes to logs/backend-console.log.
//!
//! Debug builds expect the backend to be running already (`uv run python -m app`) on 8765.

use std::fs::OpenOptions;
use std::io::Write;
use std::path::PathBuf;
use std::sync::Mutex;

use serde::Serialize;
use tauri::{Manager, RunEvent};
use tauri_plugin_opener::OpenerExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const PREFERRED_PORT: u16 = 8765;

#[derive(Clone, Serialize)]
struct BackendConfig {
    url: String,
    port: u16,
    token: Option<String>,
    /// None in debug builds: the separately started backend decides its own data folder.
    log_dir: Option<String>,
    managed: bool,
}

struct Backend {
    config: BackendConfig,
    child: Mutex<Option<CommandChild>>,
}

#[tauri::command]
fn backend_config(state: tauri::State<'_, Backend>) -> BackendConfig {
    state.config.clone()
}

/// Opens the log folder from Rust, which works even when the backend is down.
#[tauri::command]
fn open_log_dir(app: tauri::AppHandle, state: tauri::State<'_, Backend>) -> Result<(), String> {
    let dir = state.config.log_dir.clone().ok_or("La carpeta de registros la define el backend en modo desarrollo")?;
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    app.opener().open_path(dir, None::<&str>).map_err(|e| e.to_string())
}

fn port_is_free(port: u16) -> bool {
    std::net::TcpListener::bind(("127.0.0.1", port)).is_ok()
}

fn choose_port() -> u16 {
    if port_is_free(PREFERRED_PORT) {
        return PREFERRED_PORT;
    }
    std::net::TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(PREFERRED_PORT)
}

fn spawn_backend(app: &tauri::App) -> Result<Backend, Box<dyn std::error::Error>> {
    let data_dir: PathBuf = app.path().app_local_data_dir()?;
    let log_dir = data_dir.join("logs");
    std::fs::create_dir_all(&log_dir)?;

    let port = choose_port();
    let token = uuid::Uuid::new_v4().simple().to_string();
    let (mut rx, child) = app
        .shell()
        .sidecar("contadesk-backend")?
        .env("CFDI_DATA_DIR", data_dir.to_string_lossy().to_string())
        .env("CFDI_PORT", port.to_string())
        .env("CFDI_API_TOKEN", &token)
        .env("CFDI_SAT_MODE", "real")
        // The sidecar is a PyInstaller launcher; killing it on exit leaves the real backend running.
        // The backend watches this pid and exits on its own when the app is gone.
        .env("CFDI_PARENT_PID", std::process::id().to_string())
        .spawn()?;

    let console_log = log_dir.join("backend-console.log");
    tauri::async_runtime::spawn(async move {
        let mut file = OpenOptions::new().create(true).append(true).open(&console_log).ok();
        let mut write = |line: String| {
            eprintln!("[backend] {line}");
            if let Some(f) = file.as_mut() {
                let _ = writeln!(f, "{line}");
            }
        };
        write(format!("--- launch: port {port} ---"));
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(bytes) | CommandEvent::Stderr(bytes) => {
                    write(String::from_utf8_lossy(&bytes).trim_end().to_string());
                }
                CommandEvent::Error(err) => write(format!("error: {err}")),
                CommandEvent::Terminated(status) => write(format!("terminated: code {:?}", status.code)),
                _ => {}
            }
        }
    });

    Ok(Backend {
        config: BackendConfig {
            url: format!("http://127.0.0.1:{port}"),
            port,
            token: Some(token),
            log_dir: Some(log_dir.to_string_lossy().to_string()),
            managed: true,
        },
        child: Mutex::new(Some(child)),
    })
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_shell::init())
        .setup(|app| {
            let backend = if cfg!(debug_assertions) {
                Backend {
                    config: BackendConfig {
                        url: format!("http://127.0.0.1:{PREFERRED_PORT}"),
                        port: PREFERRED_PORT,
                        token: None,
                        log_dir: None,
                        managed: false,
                    },
                    child: Mutex::new(None),
                }
            } else {
                spawn_backend(app)?
            };
            app.manage(backend);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![backend_config, open_log_dir])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(child) = handle.state::<Backend>().child.lock().unwrap().take() {
                let _ = child.kill();
            }
        }
    });
}
