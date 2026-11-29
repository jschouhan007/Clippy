const { app, BrowserWindow, Tray, Menu, dialog, ipcMain, shell } = require("electron");
const path = require("path");
const { spawn } = require("child_process");
const http = require("http");

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const BACKEND_DIR = path.join(REPO_ROOT, "backend");
const WEB_DIR = path.join(REPO_ROOT, "apps", "web");

let mainWindow = null;
let tray = null;
let backendProc = null;
let webProc = null;
let isQuitting = false;

function waitForUrl(url, timeoutMs = 45000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const check = () => {
      const req = http.get(url, (res) => {
        res.resume();
        resolve();
      });
      req.on("error", () => {
        if (Date.now() - start > timeoutMs) {
          reject(new Error(`Timeout waiting for ${url}`));
        } else {
          setTimeout(check, 600);
        }
      });
    };
    check();
  });
}

function startServices() {
  const pythonExe =
    process.platform === "win32"
      ? path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
      : path.join(BACKEND_DIR, ".venv", "bin", "python");

  backendProc = spawn(pythonExe, ["-m", "uvicorn", "viralcut.api.app:app", "--host", "127.0.0.1", "--port", "8000"], {
    cwd: BACKEND_DIR,
    stdio: "pipe",
    windowsHide: true,
  });

  const pnpmCmd = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
  webProc = spawn(pnpmCmd, ["run", "start"], {
    cwd: WEB_DIR,
    stdio: "pipe",
    shell: process.platform === "win32",
    windowsHide: true,
  });

  backendProc.stderr?.on("data", (d) => console.log(`[backend] ${d.toString().trim()}`));
  webProc.stderr?.on("data", (d) => console.log(`[web] ${d.toString().trim()}`));
}

function stopServices() {
  for (const proc of [webProc, backendProc]) {
    if (!proc || proc.killed) continue;
    try {
      if (process.platform === "win32") {
        spawn("taskkill", ["/pid", String(proc.pid), "/f", "/t"], { windowsHide: true });
      } else {
        proc.kill("SIGTERM");
      }
    } catch {
      // ignore cleanup errors
    }
  }
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1024,
    minHeight: 700,
    title: "ClipCat AI — Local Creator Studio",
    backgroundColor: "#090e1a",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.on("close", (e) => {
    if (!isQuitting) {
      e.preventDefault();
      mainWindow.hide();
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: "deny" };
  });

  try {
    await waitForUrl("http://127.0.0.1:8000/api/v1/health");
  } catch {
    // Allow loading UI even if backend is still warming up
  }

  const targetUrl = process.env.CLIPCAT_URL || process.env.CLIPFORGE_URL || "http://127.0.0.1:3000";
  mainWindow.loadURL(targetUrl).catch(() => {
    mainWindow.loadURL(
      "data:text/html,<body style='background:#090e1a;color:#e2e8f0;font-family:sans-serif;padding:40px'><h2>Starting ClipCat AI...</h2><p>Ensure Next.js is running on port 3000 (<code>pnpm run build && pnpm run start</code>).</p></body>"
    );
  });
}

function createTray() {
  const menu = Menu.buildFromTemplate([
    { label: "Open ClipCat AI Studio", click: () => mainWindow?.show() },
    { type: "separator" },
    {
      label: "Quit ClipCat AI",
      click: () => {
        isQuitting = true;
        app.quit();
      },
    },
  ]);

  try {
    // Electron accepts an empty or SVG-free native icon fallback when packaged
    const { nativeImage } = require("electron");
    tray = new Tray(nativeImage.createEmpty());
    tray.setToolTip("ClipCat AI");
    tray.setContextMenu(menu);
    tray.on("double-click", () => mainWindow?.show());
  } catch {
    // Tray optional in headless Linux/Windows test environments
  }
}

ipcMain.handle("dialog:openVideo", async () => {
  const res = await dialog.showOpenDialog(mainWindow, {
    title: "Import Video into ClipCat AI",
    properties: ["openFile"],
    filters: [{ name: "Videos", extensions: ["mp4", "mkv", "mov", "webm", "avi"] }],
  });
  return res.canceled ? null : res.filePaths[0];
});

ipcMain.handle("shell:openPath", async (_event, targetPath) => {
  return shell.showItemInFolder(targetPath);
});

app.whenReady().then(() => {
  if (!process.env.CLIPCAT_EXTERNAL_SERVERS && !process.env.CLIPFORGE_EXTERNAL_SERVERS) {
    startServices();
  }
  createTray();
  createWindow();
});

app.on("before-quit", () => {
  isQuitting = true;
  stopServices();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    isQuitting = true;
    app.quit();
  }
});
