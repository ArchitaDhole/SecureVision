
const { app, BrowserWindow } = require("electron");
const { spawn } = require("child_process");
const path = require("path");

let mainWindow = null;
let backendProcess = null;

const BACKEND_URL = "http://127.0.0.1:8000";

function startBackend() {
  if (!app.isPackaged) {
    return Promise.resolve();
  }

  const backendPath = path.join(
    process.resourcesPath,
    "backend",
    "securevision_backend.exe"
  );

  backendProcess = spawn(backendPath, [], {
    windowsHide: true,
    stdio: "ignore",
  });

  backendProcess.on("error", (error) => {
    console.error("Backend launch error:", error);
  });

  return waitForBackend();
}

async function waitForBackend() {
  const timeout = Date.now() + 30000;

  while (Date.now() < timeout) {
    try {
      const response = await fetch(BACKEND_URL);

      if (response.ok) {
        return;
      }
    } catch {
      // Backend is still starting.
    }

    await new Promise((resolve) => setTimeout(resolve, 500));
  }

  throw new Error("SECUREVISION backend did not start in time.");
}

async function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1000,
    minHeight: 650,
    backgroundColor: "#080d16",
    title: "SECUREVISION",
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
    },
  });

  if (app.isPackaged) {
    await mainWindow.loadURL(BACKEND_URL);
  } else {
    await mainWindow.loadURL("http://localhost:5173");
  }

  mainWindow.on("closed", () => {
    mainWindow = null;
  });
}

app.whenReady().then(async () => {
  try {
    await startBackend();
    await createWindow();
  } catch (error) {
    console.error(error);
    app.quit();
  }
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") {
    app.quit();
  }
});

app.on("before-quit", () => {
  if (backendProcess && !backendProcess.killed) {
    backendProcess.kill();
  }
});
