const { app, BrowserWindow, Tray, Menu, dialog, ipcMain, nativeImage, shell } = require("electron");
const path = require("path");
const fs = require("fs");
const net = require("net");
const { spawn } = require("child_process");
const http = require("http");

const REPO_ROOT = path.resolve(__dirname, "..", "..");
const BACKEND_DIR = app.isPackaged
  ? path.join(process.resourcesPath, "backend")
  : path.join(REPO_ROOT, "backend");
const WEB_DIR = app.isPackaged
  ? path.join(process.resourcesPath, "web")
  : path.join(REPO_ROOT, "apps", "web");
const ICON_PATH = path.join(__dirname, "assets", "icon.png");

let mainWindow = null;
let tray = null;
let backendProc = null;
let webProc = null;
let isQuitting = false;
let activeBackendPort = 8000;
let activeWebPort = 3000;
let serviceErrors = [];

function findFreePort(preferredPort = 0) {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", () => {
      if (preferredPort !== 0) {
        findFreePort(0).then(resolve, reject);
      } else {
        reject(new Error("Could not allocate a free TCP port"));
      }
    });
    srv.listen(preferredPort, "127.0.0.1", () => {
      const addr = srv.address();
      const port = typeof addr === "object" && addr ? addr.port : preferredPort;
      srv.close(() => resolve(port));
    });
  });
}

function waitForUrl(url, timeoutMs = 45000, procCheck = null) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const check = () => {
      if (procCheck) {
        const earlyErr = procCheck();
        if (earlyErr) {
          reject(new Error(earlyErr));
          return;
        }
      }
      const req = http.get(url, (res) => {
        res.resume();
        resolve();
      });
      req.on("error", () => {
        if (Date.now() - start > timeoutMs) {
          reject(new Error(`Timeout waiting for ${url}`));
        } else {
          setTimeout(check, 500);
        }
      });
    };
    check();
  });
}

function attachProcessLifecycle(proc, label, state) {
  proc.on("error", (err) => {
    state.exited = true;
    state.reason = `${label} failed to launch: ${err.message}`;
    serviceErrors.push(state.reason);
    console.error(`[desktop] ${state.reason}`);
  });
  proc.on("exit", (code, signal) => {
    if (!isQuitting) {
      state.exited = true;
      state.reason = `${label} exited unexpectedly (code=${code}, signal=${signal || "none"})`;
      serviceErrors.push(state.reason);
      console.error(`[desktop] ${state.reason}`);
    }
  });
  proc.stderr?.on("data", (d) => {
    const msg = d.toString().trim();
    if (msg) {
      state.lastStderr = msg.slice(-400);
      console.log(`[${label}] ${msg}`);
    }
  });
}

async function startServices() {
  serviceErrors = [];
  activeBackendPort = await findFreePort(Number(process.env.CLIPCAT_BACKEND_PORT || 0));
  activeWebPort = await findFreePort(Number(process.env.CLIPCAT_WEB_PORT || 0));

  const pythonExe =
    process.platform === "win32"
      ? path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe")
      : path.join(BACKEND_DIR, ".venv", "bin", "python");

  if (!fs.existsSync(pythonExe)) {
    throw new Error(`Python backend runtime missing at ${pythonExe}`);
  }

  const nextBin = path.join(WEB_DIR, "node_modules", "next", "dist", "bin", "next");
  if (!fs.existsSync(nextBin)) {
    throw new Error(`Next.js server binary missing at ${nextBin}`);
  }
  const nextBuildId = path.join(WEB_DIR, ".next", "BUILD_ID");
  if (!fs.existsSync(nextBuildId)) {
    throw new Error(`Built Next.js bundle (.next/BUILD_ID) missing at ${WEB_DIR}`);
  }

  const backendState = { exited: false, reason: null, lastStderr: "" };
  const webState = { exited: false, reason: null, lastStderr: "" };

  const backendEnv = {
    ...process.env,
    PYTHONPATH: path.join(BACKEND_DIR, "src"),
    VIRALCUT_PUBLIC_APP_URL: `http://127.0.0.1:${activeWebPort}`,
  };
  backendProc = spawn(
    pythonExe,
    ["-m", "uvicorn", "viralcut.api.app:app", "--host", "127.0.0.1", "--port", String(activeBackendPort)],
    { cwd: BACKEND_DIR, env: backendEnv, stdio: "pipe", windowsHide: true }
  );
  attachProcessLifecycle(backendProc, "backend", backendState);

  const webEnv = {
    ...process.env,
    NODE_ENV: "production",
    NEXT_PUBLIC_API_BASE_URL: `http://127.0.0.1:${activeBackendPort}`,
  };
  webProc = spawn(
    process.execPath,
    [nextBin, "start", "-p", String(activeWebPort), "-H", "127.0.0.1"],
    { cwd: WEB_DIR, env: { ...webEnv, ELECTRON_RUN_AS_NODE: "1" }, stdio: "pipe", windowsHide: true }
  );
  attachProcessLifecycle(webProc, "web", webState);

  await Promise.all([
    waitForUrl(
      `http://127.0.0.1:${activeBackendPort}/api/v1/health`,
      45000,
      () => (backendState.exited ? `${backendState.reason} ${backendState.lastStderr}`.trim() : null)
    ),
    waitForUrl(
      `http://127.0.0.1:${activeWebPort}/`,
      45000,
      () => (webState.exited ? `${webState.reason} ${webState.lastStderr}`.trim() : null)
    ),
  ]);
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

function loadAppIcon() {
  try {
    if (fs.existsSync(ICON_PATH)) {
      const img = nativeImage.createFromPath(ICON_PATH);
      if (!img.isEmpty()) return img;
    }
  } catch {
    // ignore missing icon
  }
  return nativeImage.createEmpty();
}

async function createWindow() {
  const icon = loadAppIcon();
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 920,
    minWidth: 1024,
    minHeight: 700,
    title: "ClipCat AI — Local Creator Studio",
    backgroundColor: "#090e1a",
    icon: icon.isEmpty() ? undefined : icon,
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

  const externalMode = Boolean(process.env.CLIPCAT_EXTERNAL_SERVERS || process.env.CLIPFORGE_EXTERNAL_SERVERS);
  const targetUrl =
    process.env.CLIPCAT_URL ||
    process.env.CLIPFORGE_URL ||
    `http://127.0.0.1:${activeWebPort}`;

  if (externalMode) {
    try {
      await Promise.all([
        waitForUrl("http://127.0.0.1:8000/api/v1/health", 25000),
        waitForUrl(targetUrl, 25000),
      ]);
    } catch (err) {
      serviceErrors.push(err.message);
    }
  }

  if (serviceErrors.length > 0) {
    const escaped = serviceErrors.join("\n").replace(/[<>&]/g, (ch) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[ch]));
    await mainWindow.loadURL(
      `data:text/html,<body style='background:#090e1a;color:#e2e8f0;font-family:sans-serif;padding:40px'><h2>ClipCat AI Failed to Start Services</h2><pre style='background:#111827;padding:16px;border-radius:8px;color:#fca5a5'>${escaped}</pre></body>`
    );
    return;
  }

  await mainWindow.loadURL(targetUrl).catch(async (err) => {
    await mainWindow.loadURL(
      `data:text/html,<body style='background:#090e1a;color:#e2e8f0;font-family:sans-serif;padding:40px'><h2>ClipCat AI UI Unreachable</h2><p>${String(err.message || err)}</p></body>`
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
    tray = new Tray(loadAppIcon());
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

app.whenReady().then(async () => {
  const externalMode = Boolean(process.env.CLIPCAT_EXTERNAL_SERVERS || process.env.CLIPFORGE_EXTERNAL_SERVERS);
  if (!externalMode) {
    try {
      await startServices();
    } catch (err) {
      serviceErrors.push(err.message || String(err));
      dialog.showErrorBox("ClipCat AI Startup Error", serviceErrors.join("\n"));
    }
  }
  createTray();
  await createWindow();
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
