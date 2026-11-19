// Freezes the Python backend into a single executable with PyInstaller and places it where
// Tauri expects sidecars: src-tauri/binaries/contadesk-backend-<target-triple>[.exe].
// Run on each target OS (Windows build on Windows, macOS build on macOS).
import { execSync } from "node:child_process";
import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const backend = join(root, "..", "backend");
const run = (cmd, cwd) => execSync(cmd, { cwd, stdio: "inherit" });

const triple = execSync("rustc --print host-tuple").toString().trim();
const ext = process.platform === "win32" ? ".exe" : "";

run(
  "uv run --with pyinstaller pyinstaller --onefile --name contadesk-backend " +
    "--collect-data satcfdi --collect-submodules satcfdi --noconfirm --clean app/__main__.py",
  backend,
);

const out = join(root, "src-tauri", "binaries");
mkdirSync(out, { recursive: true });
copyFileSync(join(backend, "dist", `contadesk-backend${ext}`), join(out, `contadesk-backend-${triple}${ext}`));
console.log(`sidecar ready: contadesk-backend-${triple}${ext}`);
