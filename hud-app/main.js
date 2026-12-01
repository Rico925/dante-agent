// Dante HUD as a desktop app (VoiceOS-style Electron shell).
// Thin wrapper: waits for dante.server, opens the HUD in its own window —
// no URL bar, no tabs, own dock icon. Electron because the HUD uses
// mic/camera (getUserMedia), which WKWebView app shells don't support.
const { app, BrowserWindow } = require("electron");
const { spawn } = require("child_process");
const http = require("http");
const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const HUD = "http://localhost:8765/hud/";
const PY = path.join(ROOT, ".venv", "bin", "python");

function serverUp() {
  return new Promise((ok) => {
    http.get("http://localhost:8765/state", (r) => ok(r.statusCode === 200))
      .on("error", () => ok(false));
  });
}

async function ensureServer() {
  for (let i = 0; i < 30; i++) {          // ~15s budget
    if (await serverUp()) return;
    if (i === 0) {                        // not running: start it ourselves
      spawn(PY, ["-m", "dante.server"], { cwd: ROOT, detached: true,
                                          stdio: "ignore" }).unref();
    }
    await new Promise((r) => setTimeout(r, 500));
  }
}

async function createWindow() {
  await ensureServer();
  const win = new BrowserWindow({
    width: 1320, height: 800, minWidth: 960, minHeight: 560,
    title: "Dante — DMC OS",
    autoHideMenuBar: true,
    backgroundColor: "#0a0508",
  });
  win.loadURL(HUD);

  // self-check only: DANTE_HUD_SHOT=/tmp/x.png npm start -> screenshot + exit
  if (process.env.DANTE_HUD_SHOT) {
    win.webContents.once("did-finish-load", () =>
      setTimeout(async () => {
        fs.writeFileSync(process.env.DANTE_HUD_SHOT,
                         (await win.webContents.capturePage()).toPNG());
        app.quit();
      }, 4000));
  }
}

app.whenReady().then(createWindow);
app.on("window-all-closed", () => app.quit());
