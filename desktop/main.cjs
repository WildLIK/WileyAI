const {
  app,
  BrowserWindow,
  ipcMain,
  dialog,
  protocol,
  net,
  Tray,
  Menu,
  nativeImage,
  globalShortcut,
  session,
  Notification,
  shell,
  screen,
  powerMonitor,
} = require("electron");
const { spawn } = require("node:child_process");
const { randomBytes } = require("node:crypto");
const offlineRuntimeOwner = randomBytes(32).toString("hex");
const syncFs = require("node:fs");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { ConversationLease } = require("./conversation.cjs");
const { liveContents, sendToWindow } = require("./window-messages.cjs");
const { installBackups } = require("./backups.cjs");
const { StorageLocation } = require("./storage-location.cjs");
const { createNotificationDelivery } = require("./notifications.cjs");
const { APP_ID } = require("./identity.cjs");
const { CoreConnection, portFromOutput } = require("./core-connection.cjs");
const { startupPreferences } = require("./startup.cjs");
const { installAvatar } = require("./avatar.cjs");
const { avatarFile } = require("./avatar-file.cjs");
const { installAvatarLayout } = require("./avatar-layout.cjs");
const {
  avatarTrayItems,
  installAvatarControls,
} = require("./avatar-controls.cjs");

const root = path.resolve(__dirname, "..");
const backend = app.isPackaged
  ? path.join(process.resourcesPath, "backend")
  : root;
// Developer overrides never apply to an installed build. WILEYAI_DATA_DIR stays
// available there: the packaged smoke test runs against an isolated profile.
const dev = !app.isPackaged && process.env.WILEYAI_DEV === "1";
const test = process.env.WILEYAI_TEST === "1";
const startup = startupPreferences(app, { test });
if (test && (process.env.WILEYAI_TEST_PROFILE_DIR || process.env.WILEYAI_DATA_DIR))
  app.setPath("userData", process.env.WILEYAI_TEST_PROFILE_DIR || path.join(process.env.WILEYAI_DATA_DIR, "electron"));
const storage = new StorageLocation({
  profile: app.getPath("userData"),
  install: path.dirname(app.getPath("exe")),
  override: (test && process.env.WILEYAI_DATA_DIR) || (!app.isPackaged && (process.env.WILEYAI_DATA_DIR || path.join(root, "data"))),
});
const dataRoot = storage.root;
let moveStorage = false;
const python = app.isPackaged
  ? path.join(process.resourcesPath, "runtime", "python", "python.exe")
  : process.env.WILEYAI_PYTHON ||
    path.join(root, ".venv", "Scripts", "python.exe");
// The bundled runtime ignores PYTHON* variables and the user site directory;
// -E also drops PYTHONIOENCODING/PYTHONUNBUFFERED, hence -X utf8 -u.
const pythonFlags = app.isPackaged ? ["-E", "-s", "-X", "utf8", "-u"] : [];
const serviceEnvBase = {
  ...Object.fromEntries(
    Object.entries(process.env).filter(
      ([key]) => !app.isPackaged || !/^PYTHON/i.test(key),
    ),
  ),
  WILEYAI_DATA_DIR: dataRoot,
};
// Rebuilt on every spawn so category relocations take effect after restart
// without re-creating the module state.
function serviceEnvironment() {
  return {
    ...serviceEnvBase,
    ...storage.workerEnvironment(),
    ...(app.isPackaged
      ? {
          PYTHONNOUSERSITE: "1",
          WILEYAI_PACKAGED: "1",
          WILEYAI_UV: path.join(
            process.resourcesPath,
            "runtime",
            "tools",
            "uv.exe",
          ),
          WILEYAI_OPENVOICE_CACHE: path.join(dataRoot, "runtimes", "openvoice"),
        }
      : {}),
  };
}
// Attachment types that run code or macros when opened.
const RISKY_EXTENSIONS = new Set(
  (
    "exe scr bat cmd com pif ps1 psm1 vbs vbe js jse wsf wsh hta lnk url msi " +
    "msp reg cpl jar dll sys inf scf application appref-ms gadget msc iso img " +
    "vhd vhdx docm dotm xlsm xltm xlam pptm potm ppam sldm"
  ).split(" "),
);
const windows = new Map();
let avatarDesktop;
let avatarLayout;
let avatarControls;
let core;
let pendingInstaller;
let faultWrites = Promise.resolve();

function recordProcessFault(component, reason, code) {
  if (!["crashed", "oom", "launch-failed", "abnormal-exit"].includes(reason))
    return;
  faultWrites = faultWrites
    .then(async () => {
      const file = path.join(dataRoot, "process-faults.json");
      const load = (name, fallback) =>
        fs
          .readFile(path.join(dataRoot, name), "utf8")
          .then(JSON.parse)
          .catch(() => fallback);
      const saved = await load("process-faults.json", []);
      const settings = await load("updates.json", {});
      const days = [1, 7, 30].includes(settings.retention_days)
        ? settings.retention_days
        : 7;
      const now = Math.floor(Date.now() / 1000);
      const recent = Array.isArray(saved)
        ? saved.filter((item) => item?.at >= now - days * 86400).slice(-99)
        : [];
      recent.push({
        at: now,
        component,
        reason,
        code: Number.isInteger(code) ? code : null,
      });
      await fs.mkdir(dataRoot, { recursive: true });
      const temporary = file + ".part";
      await fs.writeFile(temporary, JSON.stringify(recent));
      await fs.rename(temporary, file);
    })
    .catch(() => {});
}
let connection;
let coreConnection = new CoreConnection();
let restartingCore;
let retiringCore;
let tray;
let quitting = false;
let ollamaProcess;
let notificationTimer;
let updateTimer;
let backups;
// Windows drops click handlers of garbage-collected notifications.
const notifications = new Set();
function showNotification(options, click) {
  const notification = new Notification(options);
  notifications.add(notification);
  const forget = () => notifications.delete(notification);
  notification.on("click", () => {
    forget();
    click();
  });
  notification.on("close", forget);
  notification.on("failed", forget);
  notification.show();
}
function spawnService(executable, args, options) {
  if (process.platform !== "win32") return spawn(executable, args, options);
  return spawn(
    python,
    [
      ...pythonFlags,
      "-m",
      "core.process_guard",
      String(process.pid),
      executable,
      ...args,
    ],
    options,
  );
}
const conversation = new ConversationLease(() => {
  if (quitting) return;
  for (const window of windows.values()) {
    const contents = liveContents(window);
    if (contents)
      contents.send("conversation-state", conversation.state(contents.id));
  }
  if (tray && !tray.isDestroyed())
    tray.setToolTip(
      conversation.lease ? "WileyAI · разговор включён" : "WileyAI",
    );
});

const deliverNotifications = createNotificationDelivery({
  connection: () => connection,
  enabled: () => !backups?.restoring && !quitting,
  display: (item) => {
    try {
      if (Notification.isSupported())
        showNotification(
          {
            title:
              item.kind === "calendar"
                ? "WileyAI · Встреча"
                : "WileyAI · Напоминание",
            body: item.title,
            icon: path.join(__dirname, "icon.png"),
          },
          () => showWindow("chat"),
        );
    } catch {
      /* In-app notices remain available if Windows notifications fail. */
    }
    for (const window of windows.values())
      sendToWindow(window, "reminder", item.title);
  },
});

// Startup and the settings button share one attempt; a live child is reused.
let ollamaStarting;
function startManagedOllama(allowExternal = true) {
  if (quitting) return Promise.reject(new Error("WileyAI завершает работу"));
  ollamaStarting ||= launchOllama(allowExternal).finally(() => {
    ollamaStarting = undefined;
  });
  return ollamaStarting;
}
async function ollamaResponds() {
  try {
    const response = await fetch("http://127.0.0.1:11434/api/version", {
      signal: AbortSignal.timeout(1200),
    });
    return response.ok && typeof (await response.json()).version === "string";
  } catch {
    return false;
  }
}
function readEnginePreference() {
  // The core mirrors prefer_system_ollama into a marker file, so the engine
  // choice works even before the core has started.
  try {
    return (
      JSON.parse(
        syncFs.readFileSync(
          path.join(dataRoot, "preferences", "ollama.json"),
          "utf8",
        ),
      ).prefer_system === true
    );
  } catch {
    return false;
  }
}
async function findSystemOllama() {
  const paths = [
    path.join(process.env.LOCALAPPDATA || root, "Programs", "Ollama"),
    ...(process.env.PATH || "").split(path.delimiter),
  ].filter((dir) => path.isAbsolute(dir));
  for (const directory of paths) {
    const candidate = path.join(directory, "ollama.exe");
    try {
      await fs.access(candidate);
      return candidate;
    } catch {}
  }
  return "";
}
async function startOllamaChild(executable, managed) {
  if (quitting) return;
  const child =
    ollamaProcess ||
    spawnService(executable, ["serve"], {
      cwd: backend,
      windowsHide: true,
      env: {
        ...serviceEnvironment(),
        OLLAMA_HOST: "127.0.0.1:11434",
        ...(managed || test
          ? { OLLAMA_MODELS: path.join(storage.categoryRoot("models"), "ollama") }
          : {}),
        ...(managed ? storage.workerEnvironment() : {}),
        OLLAMA_NO_CLOUD: "1",
        WILEYAI_OFFLINE_OWNER: offlineRuntimeOwner,
        OLLAMA_MAX_LOADED_MODELS: "1",
        OLLAMA_NUM_PARALLEL: "1",
      },
      stdio: "ignore",
    });
  if (!ollamaProcess) {
    ollamaProcess = child;
    const forget = () => {
      if (ollamaProcess === child) ollamaProcess = undefined;
    };
    child.once("error", forget);
    child.once("exit", forget);
  }
  const deadline = Date.now() + 20000;
  while (!quitting && Date.now() < deadline) {
    if (await ollamaResponds()) return;
    if (ollamaProcess !== child)
      throw new Error(
        "Ollama завершился до запуска. Проверьте порт 11434 и повторите.",
      );
    await new Promise((done) => setTimeout(done, 350));
  }
  throw new Error("Ollama не ответил на порту 11434 за 20 секунд");
}
async function launchOllama(allowExternal) {
  if (await ollamaResponds()) return;
  const preferSystem = readEnginePreference();
  if (preferSystem) {
    // An explicit user choice overrides the startup-only restriction: the
    // system engine is launched even at boot, while the bundled runtime stays
    // untouched and is used again when the preference is turned off. A system
    // engine keeps its own model store, so OLLAMA_MODELS is not redirected.
    const system = await findSystemOllama();
    if (system) return startOllamaChild(system, false);
  }
  let executable = path.join(root, "local", "ollama", "ollama.exe");
  const components = storage.categoryRoot("components");
  try {
    const marker = JSON.parse(
      await fs.readFile(
        path.join(components, "ollama", "ready.json"),
        "utf8",
      ),
    );
    if (/^[a-f0-9]{16}$/.test(marker.directory))
      executable = path.join(
        components,
        "ollama",
        marker.directory,
        "ollama.exe",
      );
  } catch {
    /* Source checkout may have the legacy portable engine. */
  }
  let managed = true;
  try {
    await fs.access(executable);
  } catch {
    if (!allowExternal) return;
    managed = false;
    executable = await findSystemOllama();
    if (!executable) throw new Error("Не найден исполняемый файл Ollama");
  }
  return startOllamaChild(executable, managed);
}

protocol.registerSchemesAsPrivileged([
  {
    scheme: "app",
    privileges: {
      standard: true,
      secure: true,
      supportFetchAPI: true,
      corsEnabled: true,
      stream: true,
    },
  },
]);
const primary = app.requestSingleInstanceLock();
if (!primary) {
  app.quit();
}

function isAppUrl(value) {
  try {
    const url = new URL(value);
    return (
      (url.protocol === "app:" && url.host === "wileyai") ||
      (dev && url.origin === "http://127.0.0.1:5173")
    );
  } catch {
    return false;
  }
}

function trusted(event) {
  if (isAppUrl(event.senderFrame?.url)) return;
  throw new Error("Недопустимый источник запроса");
}

async function startCore() {
  const token = randomBytes(32).toString("hex");
  const child = spawnService(
    python,
    [...pythonFlags, "-m", "core", "--parent-stdin"],
    {
      cwd: backend,
      windowsHide: true,
      env: {
        ...serviceEnvironment(),
        WILEYAI_TOKEN: token,
        WILEYAI_DESKTOP_PID: String(process.pid),
        WILEYAI_OFFLINE_OWNER: offlineRuntimeOwner,
        PYTHONIOENCODING: "utf-8",
        PYTHONUNBUFFERED: "1",
      },
      stdio: ["pipe", "pipe", "pipe"],
    },
  );
  core = child;
  child.stderr.on("data", (data) => process.stderr.write(data));
  return new Promise((resolve, reject) => {
    // First launch can be slow while Windows Defender scans the bundled runtime.
    const timer = setTimeout(
      () => reject(new Error("Ядро не запустилось за 120 секунд")),
      120000,
    );
    let output = "";
    let probing = false;
    child.stdout.setEncoding("utf8");
    child.on("error", (error) => {
      clearTimeout(timer);
      reject(error);
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      if (!quitting && retiringCore !== child) {
        recordProcessFault("core", "abnormal-exit", code);
        const error = new Error(
          `Ядро завершилось с кодом ${code}. Перезапустите WileyAI.`,
        );
        connection = undefined;
        coreConnection.fail(error);
        reject(error);
        for (const window of windows.values())
          sendToWindow(window, "core-offline");
      }
    });
    child.stdout.on("data", async (text) => {
      // Keep draining stdout, but only buffer the unfinished line before the port.
      if (probing) return;
      const lines = (output + text).split("\n");
      output = lines.pop().slice(-4096);
      const port = lines
        .map((line) => portFromOutput(line + "\n"))
        .find(Boolean);
      if (!port || connection || quitting) return;
      probing = true;
      const info = { url: `http://127.0.0.1:${port}`, token };
      for (let attempt = 0; attempt < 80; attempt++) {
        try {
          const response = await fetch(info.url + "/health", {
            headers: { Authorization: "Bearer " + token },
            signal: AbortSignal.timeout(1000),
          });
          if (response.ok) {
            if (quitting || !coreConnection.ready(info)) return;
            connection = info;
            clearTimeout(timer);
            resolve(info);
            return;
          }
        } catch {
          /* Wait for the listener; startup output is emitted before uvicorn binds. */
        }
        await new Promise((done) => setTimeout(done, 100));
      }
      clearTimeout(timer);
      reject(new Error("Ядро не отвечает после запуска"));
    });
  });
}

async function requireIdleBackend() {
  if (quitting || backups?.restoring || conversation.lease)
    throw new Error("Завершите разговор или восстановление перед установкой");
  const info = await coreConnection.wait();
  const response = await fetch(info.url + "/setup/restart-check", {
    method: "POST",
    headers: { Authorization: "Bearer " + info.token },
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok)
    throw new Error(
      "Дождитесь завершения активных операций и повторите установку",
    );
}

async function restartSetupBackend() {
  const old = core;
  await requireIdleBackend();
  if (!old?.pid || old.exitCode !== null || old.stdin.destroyed)
    throw new Error("Ядро недоступно");
  retiringCore = old;
  try {
    await new Promise((resolve, reject) => {
      function finish() {
        clearTimeout(timer);
        old.removeListener("exit", finish);
        resolve();
      }
      const timer = setTimeout(() => {
        old.removeListener("exit", finish);
        reject(
          new Error(
            "Ядро не завершилось вовремя. Откройте WileyAI заново, чтобы продолжить установку.",
          ),
        );
      }, 12000);
      old.once("exit", finish);
      old.stdin.end();
    });
    if (quitting) throw new Error("WileyAI завершает работу");
    connection = undefined;
    coreConnection = new CoreConnection();
    const ready = await startCore();
    for (const window of windows.values())
      sendToWindow(window, "core-ready", ready);
    return ready;
  } catch (error) {
    coreConnection.fail(error);
    throw error;
  } finally {
    retiringCore = undefined;
  }
}

// Quitting mid-restore would leave the profile half replaced.
function requestQuit(window) {
  if (!backups?.restoring) return app.quit();
  const options = {
    type: "info",
    title: "WileyAI",
    message:
      "Идёт восстановление из резервной копии. Выйти можно после его завершения.",
  };
  void (window && !window.isDestroyed()
    ? dialog.showMessageBox(window, options)
    : dialog.showMessageBox(options));
}

// The session is ending: let windows close and Electron exit without waiting.
// The process guard ends core and Ollama together with this process.
function endSession() {
  if (quitting) return;
  quitting = true;
  coreConnection.fail(new Error("WileyAI завершает работу"));
  clearInterval(notificationTimer);
  clearInterval(updateTimer);
  globalShortcut.unregisterAll();
  app.quit();
}

function refreshTrayMenu() {
  if (!tray || tray.isDestroyed()) return;
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: "Чат", click: () => showWindow("chat") },
      { label: "Настройки", click: () => showWindow("settings") },
      ...avatarTrayItems(avatarControls, () => showWindow("avatar")),
      { type: "separator" },
      { label: "Выйти", click: () => requestQuit() },
    ]),
  );
}

function showWindow(view = "chat") {
  if (!["chat", "settings", "avatar", "avatar-test"].includes(view))
    throw new Error("Неизвестное окно");
  if (view === "avatar-test") showWindow("avatar");
  if (view === "avatar") avatarControls?.setClickThrough(false);
  const existing = windows.get(view);
  if (existing && !existing.isDestroyed()) {
    if (existing.isMinimized()) existing.restore();
    existing.show();
    existing.focus();
    if (view === "avatar-test") avatarLayout.arrange();
    return;
  }
  const avatar = view === "avatar";
  const tool = view === "avatar-test";
  const workArea = screen.getDisplayNearestPoint(
    screen.getCursorScreenPoint(),
  ).workArea;
  const width = Math.min(1220, workArea.width);
  const height = Math.min(820, workArea.height);
  const window = new BrowserWindow({
    title: avatar
      ? "WileyAI · Аватар"
      : tool
        ? "WileyAI · Эмоции и позы"
        : view === "settings"
          ? "WileyAI · Настройки"
          : "WileyAI",
    width: avatar ? 480 : tool ? 340 : width,
    height: avatar ? 740 : tool ? 540 : height,
    ...(!avatar && !tool
      ? {
          x: Math.round(workArea.x + (workArea.width - width) / 2),
          y: Math.round(workArea.y + (workArea.height - height) / 2),
        }
      : {}),
    ...(avatar ? avatarLayout.initial() : {}),
    minWidth: avatar || tool ? 300 : Math.min(460, workArea.width),
    minHeight: avatar || tool ? 420 : Math.min(280, workArea.height),
    resizable: true,
    backgroundColor: avatar ? "#00000000" : "#101218",
    transparent: avatar,
    frame: !avatar,
    alwaysOnTop: avatar || tool,
    autoHideMenuBar: true,
    show: false,
    icon: path.join(__dirname, "icon.png"),
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      autoplayPolicy: "no-user-gesture-required",
      devTools: !app.isPackaged,
    },
  });
  windows.set(view, window);
  if (!avatar && !tool) {
    const fit = () => {
      if (window.isDestroyed() || window.isMaximized() || window.isFullScreen())
        return;
      const current = window.getBounds();
      const area = screen.getDisplayMatching(current).workArea;
      const width = Math.min(current.width, area.width);
      const height = Math.min(current.height, area.height);
      const x = Math.min(
        Math.max(current.x, area.x),
        area.x + area.width - width,
      );
      const y = Math.min(
        Math.max(current.y, area.y),
        area.y + area.height - height,
      );
      window.setMinimumSize(
        Math.min(460, area.width),
        Math.min(280, area.height),
      );
      if (
        x !== current.x ||
        y !== current.y ||
        width !== current.width ||
        height !== current.height
      )
        window.setBounds({ x, y, width, height });
    };
    screen.on("display-metrics-changed", fit);
    window.on("moved", fit);
    window.once("ready-to-show", fit);
    window.once("closed", () =>
      screen.removeListener("display-metrics-changed", fit),
    );
  }
  if (avatar) {
    // The transparent avatar has no visible zoom state to undo; keep it at 100%.
    window.webContents.setVisualZoomLevelLimits(1, 1).catch(() => {});
    window.webContents.on("before-input-event", (event, input) => {
      if (
        input.type === "keyDown" &&
        (input.control || input.meta) &&
        ["+", "=", "-", "_", "0"].includes(input.key)
      )
        event.preventDefault();
    });
    window.webContents.on("zoom-changed", () =>
      window.webContents.setZoomLevel(0),
    );
  } else if (app.isPackaged) {
    // Without the default menu its zoom accelerators are gone; keep them for reading.
    window.webContents.on("before-input-event", (event, input) => {
      if (input.type !== "keyDown" || !(input.control || input.meta)) return;
      const step = { "+": 0.5, "=": 0.5, "-": -0.5, _: -0.5 }[input.key];
      if (step === undefined && input.key !== "0") return;
      event.preventDefault();
      const level =
        step === undefined ? 0 : window.webContents.getZoomLevel() + step;
      window.webContents.setZoomLevel(Math.max(-3, Math.min(3, level)));
    });
  }
  // Windows shutdown/logoff closes windows; never turn that into "hide to tray".
  window.on("session-end", endSession);
  avatarDesktop?.watch(window);
  avatarLayout.watch(window, view);
  avatarControls.watch(window, view);
  const reportActivity = () =>
    sendToWindow(window, "window-activity", windowActivity(window));
  for (const event of ["show", "hide", "minimize", "restore", "focus", "blur"])
    window.on(event, reportActivity);
  const contentsId = window.webContents.id;
  window.webContents.on("render-process-gone", () =>
    conversation.releaseSender(contentsId),
  );
  window.webContents.on("did-navigate", () =>
    conversation.releaseSender(contentsId),
  );
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  window.on("close", (event) => {
    if (!quitting && !test && !tool) {
      event.preventDefault();
      if (avatar) avatarControls.hide();
      else window.hide();
    }
  });
  window.on("closed", () => {
    conversation.releaseSender(contentsId);
    windows.delete(view);
    const toolWindow = windows.get("avatar-test");
    if (avatar && toolWindow && !toolWindow.isDestroyed()) toolWindow.close();
  });
  window.once("ready-to-show", () => {
    if (tool) avatarLayout.arrange();
    window.show();
  });
  window.loadURL(
    (dev ? "http://127.0.0.1:5173/" : "app://wileyai/") + "?view=" + view,
  );
}

app.on("second-instance", () => showWindow("chat"));
function windowActivity(window) {
  return {
    visible: Boolean(
      window &&
      !avatarDesktop?.paused &&
      !window.isDestroyed() &&
      window.isVisible() &&
      !window.isMinimized(),
    ),
    focused: Boolean(window && !window.isDestroyed() && window.isFocused()),
  };
}
app.whenReady().then(async () => {
  if (primary && app.isPackaged && !test && !storage.state.root)
    await storage.save({ root: dataRoot });
  if (!primary) return;
  // Before any window or notification, so Windows groups them under this app.
  if (!test) app.setAppUserModelId(app.isPackaged ? APP_ID : "WileyAI");
  // The default menu exposes DevTools, reload and zoom accelerators.
  if (app.isPackaged) Menu.setApplicationMenu(null);
  avatarControls = installAvatarControls({
    ipcMain,
    BrowserWindow,
    windows,
    screen,
    trusted,
    sendToWindow,
    changed: refreshTrayMenu,
    paused: () => Boolean(avatarDesktop?.paused),
    dataRoot,
  });
  avatarLayout = installAvatarLayout({
    ipcMain,
    BrowserWindow,
    screen,
    windows,
    trusted,
    sendToWindow,
    dataRoot,
  });
  avatarDesktop = installAvatar({
    ipcMain,
    BrowserWindow,
    windows,
    trusted,
    sendToWindow,
    screen,
    powerMonitor,
    activity: (window) =>
      sendToWindow(window, "window-activity", windowActivity(window)),
    stop: () => {
      conversation.stop();
      for (const window of windows.values()) sendToWindow(window, "stop-all");
    },
  });
  protocol.handle("app", (request) => {
    const url = new URL(request.url);
    if (url.host !== "wileyai")
      return new Response("Forbidden", { status: 403 });
    const relative = decodeURIComponent(
      url.pathname === "/" ? "/index.html" : url.pathname,
    );
    const target = path.resolve(root, "dist", "." + relative);
    if (!target.startsWith(path.join(root, "dist") + path.sep))
      return new Response("Forbidden", { status: 403 });
    return net.fetch(pathToFileURL(target).href);
  });
  session.defaultSession.setPermissionRequestHandler(
    (contents, permission, callback, details) => {
      callback(
        isAppUrl(contents.getURL()) &&
          (permission === "speaker-selection" ||
            (permission === "media" &&
              details.mediaTypes?.length > 0 &&
              details.mediaTypes.every((type) => type === "audio"))),
      );
    },
  );
  session.defaultSession.setPermissionCheckHandler(
    (contents, permission, origin, details) =>
      Boolean(
        contents &&
        isAppUrl(contents.getURL()) &&
        isAppUrl(details.securityOrigin || origin) &&
        (permission === "speaker-selection" ||
          (permission === "media" && details.mediaType === "audio")),
      ),
  );
  ipcMain.handle("connection", (event) => {
    trusted(event);
    return coreConnection.wait();
  });
  ipcMain.handle("storage-info", (event) => {
    trusted(event);
    return storage.info();
  });
  ipcMain.handle("storage-open", async (event, subfolder = "") => {
    trusted(event);
    // models and components may live on their own drives via category overrides.
    const segment = path.resolve(dataRoot, subfolder)
      .slice(path.resolve(dataRoot).length + 1)
      .split(path.sep)[0];
    const roots = {
      models: storage.categoryRoot("models"),
      components: storage.categoryRoot("components"),
      downloads: dataRoot,
      "updates-cache": dataRoot,
    };
    const base = roots[segment];
    if (!base) throw new Error("Недопустимый каталог");
    const candidate = path.resolve(base, subfolder);
    const relative = path.relative(base, candidate);
    if (relative && !["models", "components", "downloads", "updates-cache"].includes(relative.split(path.sep)[0]))
      throw new Error("Недопустимый каталог");
    const folder = await fs.realpath(candidate).catch(() => base);
    const resolved = path.relative(await fs.realpath(base), folder);
    if (resolved && !["models", "components", "downloads", "updates-cache"].includes(resolved.split(path.sep)[0]))
      throw new Error("Каталог перенаправлен за пределы хранилища");
    const failure = await shell.openPath(folder);
    if (failure) throw new Error("Не удалось открыть папку хранилища");
  });
  ipcMain.handle("storage-clear-cache", async (event) => {
    trusted(event);
    await requireIdleBackend();
    await storage.clearPackageCache();
    return storage.info();
  });
  ipcMain.handle("storage-move", async (event, resume = false) => {
    trusted(event);
    const owner = BrowserWindow.fromWebContents(event.sender);
    if (!resume) {
      const selected = await dialog.showOpenDialog(owner, {
        title: "Пустой каталог для данных WileyAI",
        properties: ["openDirectory", "createDirectory", "dontAddToRecent"],
      });
      if (selected.canceled) return false;
      const answer = await dialog.showMessageBox(owner, {
        type: "question", title: "Перенести хранилище",
        message: "WileyAI перезапустится после проверки новой копии. Исходные файлы останутся.",
        buttons: ["Перенести", "Отмена"], defaultId: 0, cancelId: 1,
      });
      if (answer.response !== 0) return false;
      await requireIdleBackend();
      await storage.schedule(selected.filePaths[0]);
    } else await requireIdleBackend();
    if (!storage.state.pending) return false;
    moveStorage = true;
    setImmediate(() => app.quit());
    return true;
  });
  ipcMain.handle("storage-category-move", async (event, name) => {
    trusted(event);
    if (!["models", "components", "cache"].includes(name))
      throw new Error("Неизвестная категория");
    const owner = BrowserWindow.fromWebContents(event.sender);
    const titles = {
      models: "моделей WileyAI",
      components: "компонентов WileyAI",
      cache: "кеша и загрузок WileyAI",
    };
    const selected = await dialog.showOpenDialog(owner, {
      title: "Новый пустой каталог для " + titles[name],
      properties: ["openDirectory", "createDirectory", "dontAddToRecent"],
    });
    if (selected.canceled) return false;
    const answer = await dialog.showMessageBox(owner, {
      type: "question",
      title: "Перенести данные",
      message:
        "Файлы будут скопированы с проверкой контрольных сумм, затем исходная копия будет удалена. WileyAI перезапустится.",
      buttons: ["Перенести", "Отмена"],
      defaultId: 0,
      cancelId: 1,
    });
    if (answer.response !== 0) return false;
    await requireIdleBackend();
    const sender = event.sender;
    const reportMove = (active) => {
      if (!sender.isDestroyed()) sender.send("storage-move-state", active);
    };
    reportMove(true);
    try {
      await storage.setCategory(name, selected.filePaths[0]);
    } finally {
      reportMove(false);
    }
    app.relaunch();
    app.quit();
    return true;
  });
  ipcMain.handle("window-activity", (event) => {
    trusted(event);
    return windowActivity(BrowserWindow.fromWebContents(event.sender));
  });
  ipcMain.handle("restart", (event) => {
    trusted(event);
    if (backups?.restoring || conversation.lease)
      throw new Error(
        "Завершите разговор или восстановление перед перезапуском",
      );
    app.relaunch();
    app.quit();
  });
  ipcMain.handle("startup-get", (event) => {
    trusted(event);
    return startup.get();
  });
  ipcMain.handle("startup-set", (event, enabled) => {
    trusted(event);
    return startup.set(enabled);
  });
  ipcMain.handle("start-ollama", async (event) => {
    trusted(event);
    await startManagedOllama();
  });
  ipcMain.handle("restart-setup-backend", (event) => {
    trusted(event);
    restartingCore ||= restartSetupBackend().finally(() => {
      restartingCore = undefined;
    });
    return restartingCore;
  });
  ipcMain.handle("sound-settings", (event) => {
    trusted(event);
    return shell.openExternal("ms-settings:sound");
  });
  ipcMain.handle("microphone-settings", async (event) => {
    trusted(event);
    await shell.openExternal("ms-settings:privacy-microphone");
  });
  ipcMain.handle("open-update", async (event) => {
    trusted(event);
    // Only a fixed repository page can be opened, never a renderer-supplied URL.
    await shell.openExternal("https://github.com/WildLIK/WileyAI/releases");
  });
  ipcMain.handle("install-update", async (event) => {
    trusted(event);
    if (
      !app.isPackaged ||
      process.platform !== "win32" ||
      quitting ||
      pendingInstaller
    )
      throw new Error("Установка доступна из установленной WileyAI.");
    const active = await coreConnection.wait();
    const response = await fetch(active.url + "/updates/verify-installer", {
      method: "POST",
      headers: { Authorization: "Bearer " + active.token },
      redirect: "error",
      signal: AbortSignal.timeout(120000),
    });
    if (!response.ok)
      throw new Error("Повторно скачайте проверенное обновление.");
    const { sha256 } = await response.json();
    if (!/^[0-9a-f]{64}$/.test(sha256))
      throw new Error("Некорректная контрольная сумма.");
    const result = await dialog.showMessageBox(
      BrowserWindow.fromWebContents(event.sender),
      {
        type: "question",
        buttons: ["Отмена", "Закрыть и обновить"],
        cancelId: 0,
        defaultId: 0,
        message: "Закрыть WileyAI и запустить проверенный установщик?",
        detail:
          "Повторный запуск можно выбрать на последней странице установщика.",
      },
    );
    if (result.response === 1 && !quitting && !pendingInstaller) {
      pendingInstaller = sha256;
      app.quit();
    }
  });
  ipcMain.handle("save-feedback", async (event, description) => {
    trusted(event);
    if (typeof description !== "string" || description.length > 4000)
      throw new Error("Сократите описание до 4000 символов.");
    const active = await coreConnection.wait();
    const result = await dialog.showSaveDialog(
      BrowserWindow.fromWebContents(event.sender),
      {
        defaultPath: "WileyAI-feedback.zip",
        filters: [{ name: "Архив ZIP", extensions: ["zip"] }],
      },
    );
    if (result.canceled || !result.filePath) return false;
    const response = await fetch(active.url + "/feedback/zip", {
      method: "POST",
      headers: {
        Authorization: "Bearer " + active.token,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ description }),
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw new Error("Не удалось подготовить отчёт.");
    await fs.writeFile(
      result.filePath,
      Buffer.from(await response.arrayBuffer()),
    );
    return true;
  });
  async function googleLogin(event, endpoint) {
    trusted(event);
    const connection = await coreConnection.wait();
    const response = await fetch(connection.url + endpoint, {
      method: "POST",
      headers: { Authorization: "Bearer " + connection.token },
      signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    const data = await response.json();
    if (!response.ok)
      throw new Error(data.detail || "Не удалось начать вход Google");
    const url = new URL(data.url);
    if (
      url.origin !== "https://accounts.google.com" ||
      url.pathname !== "/o/oauth2/v2/auth" ||
      url.username ||
      url.password
    )
      throw new Error("Недопустимый адрес входа Google");
    await shell.openExternal(url.href);
  }
  ipcMain.handle("google-calendar-login", (event) =>
    googleLogin(event, "/calendar/google/login"),
  );
  ipcMain.handle("chatgpt-login", async (event, newAccount = false) => {
    trusted(event);
    if (typeof newAccount !== "boolean")
      throw new Error("Некорректный вариант входа ChatGPT");
    const current = await coreConnection.wait();
    const response = await fetch(
      current.url + "/chatgpt/login?new_account=" + newAccount,
      {
        method: "POST",
        headers: { Authorization: "Bearer " + current.token },
        signal: AbortSignal.timeout(45000),
        redirect: "error",
      },
    );
    const data = await response.json();
    if (!response.ok)
      throw new Error(data.detail || "Не удалось начать вход ChatGPT");
    const url = new URL(data.url);
    if (
      url.origin !== "https://auth.openai.com" ||
      url.pathname !== "/api/accounts/authorize" ||
      url.username ||
      url.password ||
      url.hash
    )
      throw new Error("Недопустимый адрес входа ChatGPT");
    try {
      await shell.openExternal(url.href);
    } catch {
      // Launch errors can contain the URL's sensitive ID-token hint.
      await fetch(current.url + "/chatgpt/cancel", {
        method: "POST",
        headers: { Authorization: "Bearer " + current.token },
        signal: AbortSignal.timeout(5000),
      }).catch(() => {});
      throw new Error(
        "Не удалось открыть браузер для входа ChatGPT. Повторите вход.",
      );
    }
  });
  ipcMain.handle("chatgpt-usage", async (event) => {
    trusted(event);
    await shell.openExternal("https://chatgpt.com/settings/usage");
  });
  ipcMain.handle("gmail-login", (event) =>
    googleLogin(event, "/mail/gmail/login"),
  );
  ipcMain.handle("gmail-send-login", (event) =>
    googleLogin(event, "/mail/gmail/send-login"),
  );
  ipcMain.handle("gmail-drafts-login", (event) =>
    googleLogin(event, "/mail/gmail/drafts-login"),
  );
  ipcMain.handle("mail-export", async (event, options) => {
    trusted(event);
    if (
      !options ||
      typeof options.id !== "string" ||
      typeof options.conversationId !== "string" ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(options.id) ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(options.conversationId) ||
      typeof options.updated !== "string" ||
      options.updated.length > 100
    )
      throw new Error("Некорректный черновик для сохранения");
    const connection = await coreConnection.wait();
    const query = new URLSearchParams({
      conversation_id: options.conversationId,
      expected_updated: options.updated,
    });
    const response = await fetch(
      connection.url + "/mail/drafts/" + options.id + "/eml?" + query,
      {
        headers: { Authorization: "Bearer " + connection.token },
        signal: AbortSignal.timeout(15000),
        redirect: "error",
      },
    );
    if (!response.ok) {
      const result = await response.json().catch(() => ({}));
      throw new Error(
        typeof result.detail === "string"
          ? result.detail
          : "Не удалось подготовить файл письма",
      );
    }
    const bytes = Buffer.from(await response.arrayBuffer());
    if (bytes.length > 16 * 1024 * 1024)
      throw new Error("Письмо превышает 16 МБ");
    const result = await dialog.showSaveDialog(
      BrowserWindow.fromWebContents(event.sender),
      {
        title: "Сохранить неотправленный черновик",
        defaultPath: "WileyAI-draft.eml",
        filters: [{ name: "Черновик письма", extensions: ["eml"] }],
      },
    );
    if (result.canceled || !result.filePath) return null;
    if (!result.filePath.toLowerCase().endsWith(".eml"))
      throw new Error("Выберите имя файла с расширением .eml");
    const temporary =
      result.filePath + "." + randomBytes(8).toString("hex") + ".tmp";
    const handle = await fs.open(temporary, "wx", 0o600);
    try {
      try {
        await handle.writeFile(bytes);
        await handle.sync();
      } finally {
        await handle.close();
      }
      // The native dialog confirms replacing an existing destination. Rename
      // only a completed, flushed file, so a failed write preserves that file.
      await fs.rename(temporary, result.filePath);
    } finally {
      await fs.unlink(temporary).catch((error) => {
        if (error.code !== "ENOENT") throw error;
      });
    }
    return { path: result.filePath };
  });
  ipcMain.handle("conversation-state", (event) => {
    trusted(event);
    return conversation.state(event.sender.id);
  });
  ipcMain.handle("mail-attachment-export", async (event, options) => {
    trusted(event);
    if (
      !options ||
      !/^[a-f0-9]{48}$/.test(options.ticket) ||
      !/^[A-Za-z0-9_-]{1,64}$/.test(options.conversationId)
    )
      throw new Error("Некорректное вложение");
    const info = await coreConnection.wait();
    const response = await fetch(
      info.url +
        "/mail/attachments/" +
        options.ticket +
        "?conversation_id=" +
        encodeURIComponent(options.conversationId),
      {
        headers: { Authorization: "Bearer " + info.token },
        signal: AbortSignal.timeout(30000),
        redirect: "error",
      },
    );
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(
        typeof error.detail === "string"
          ? error.detail
          : "Не удалось скачать вложение",
      );
    }
    const bytes = Buffer.from(await response.arrayBuffer());
    if (bytes.length > 5 * 1024 * 1024)
      throw new Error("Вложение превышает 5 МБ");
    const name = String(options.name || "attachment.bin")
      .split(/[\\/]/)
      .pop()
      .replace(/[<>:"|?*\x00-\x1f]/g, "_")
      .slice(0, 180)
      .replace(/[. ]+$/, ""); // Windows drops these, which would hide ".exe."
    const owner = BrowserWindow.fromWebContents(event.sender);
    const extension = path.extname(name).slice(1).toLowerCase();
    if (
      RISKY_EXTENSIONS.has(extension) &&
      (
        await dialog.showMessageBox(owner, {
          type: "warning",
          title: "Опасное вложение",
          message: `Файл «${name}» может запустить программу или макрос.`,
          detail:
            "Сохраняйте и открывайте его, только если доверяете отправителю. Windows пометит файл как скачанный из интернета.",
          buttons: ["Сохранить", "Отмена"],
          defaultId: 1,
          cancelId: 1,
          noLink: true,
        })
      ).response !== 0
    )
      return null;
    const result = await dialog.showSaveDialog(owner, {
      title: "Сохранить вложение",
      defaultPath: "WileyAI-" + name,
      ...(extension
        ? { filters: [{ name: "." + extension, extensions: [extension] }] }
        : {}),
    });
    if (result.canceled || !result.filePath) return null;
    // The warning above was about the original type; renaming cannot bypass it.
    const chosen = path.extname(result.filePath).slice(1).toLowerCase();
    if (extension ? chosen !== extension : RISKY_EXTENSIONS.has(chosen))
      throw new Error(
        extension
          ? "Сохраните вложение с исходным расширением ." + extension
          : "Выберите имя файла без исполняемого расширения",
      );
    const temporary =
      result.filePath + "." + randomBytes(8).toString("hex") + ".tmp";
    const handle = await fs.open(temporary, "wx", 0o600);
    try {
      try {
        await handle.writeFile(bytes);
        await handle.sync();
      } finally {
        await handle.close();
      }
      await fs.rename(temporary, result.filePath);
    } finally {
      await fs.unlink(temporary).catch((error) => {
        if (error.code !== "ENOENT") throw error;
      });
    }
    // Mark of the Web: SmartScreen and Office treat the file as downloaded.
    await fs
      .writeFile(
        result.filePath + ":Zone.Identifier",
        "[ZoneTransfer]\r\nZoneId=3\r\n",
      )
      .catch(() => {
        /* FAT/exFAT and network shares may not support alternate streams. */
      });
    return { path: result.filePath };
  });
  ipcMain.handle("conversation-acquire", (event) => {
    trusted(event);
    if (backups?.restoring)
      throw new Error("Дождитесь окончания восстановления");
    return conversation.acquire(event.sender.id);
  });
  ipcMain.handle("conversation-update", (event, id, phase) => {
    trusted(event);
    conversation.update(event.sender.id, id, phase);
  });
  ipcMain.handle("conversation-release", (event, id) => {
    trusted(event);
    conversation.release(event.sender.id, id);
  });
  ipcMain.handle("conversation-stop", (event) => {
    trusted(event);
    const owner = conversation.stop();
    for (const window of windows.values())
      if (liveContents(window)?.id === owner) sendToWindow(window, "stop-all");
  });
  ipcMain.handle("show-window", (event, view) => {
    trusted(event);
    showWindow(view);
  });
  ipcMain.handle("pick-file", async (event, kind) => {
    trusted(event);
    const filters = {
      avatar: [{ name: "VRM", extensions: ["vrm"] }],
      model: [{ name: "GGUF", extensions: ["gguf"] }],
      app: [{ name: "Приложение", extensions: ["exe", "lnk"] }],
    };
    if (!["avatar", "model", "app", "folder", "file"].includes(kind))
      throw new Error("Неизвестный тип файла");
    const result = await dialog.showOpenDialog(
      BrowserWindow.fromWebContents(event.sender),
      {
        properties: [kind === "folder" ? "openDirectory" : "openFile"],
        filters: filters[kind],
      },
    );
    return result.canceled ? null : result.filePaths[0];
  });
  ipcMain.handle("avatar-bytes", async (event) => {
    trusted(event);
    const current = await coreConnection.wait();
    const response = await fetch(current.url + "/settings", {
      headers: { Authorization: "Bearer " + current.token },
      signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    if (!response.ok) throw new Error("Не удалось получить настройки аватара");
    const settings = await response.json();
    const file = avatarFile(
      settings.avatar_path,
      app.isPackaged ? process.resourcesPath : path.join(root, "assets"),
    );
    if (!file) return null;
    const stat = await fs.stat(file);
    if (!stat.isFile()) throw new Error("Выберите файл модели VRM");
    if (stat.size > 64 * 1024 * 1024)
      throw new Error("Для первого прототипа выберите VRM до 64 МБ");
    return new Uint8Array(await fs.readFile(file));
  });
  ipcMain.handle("quit", (event) => {
    trusted(event);
    requestQuit(BrowserWindow.fromWebContents(event.sender));
  });
  backups = installBackups({
    ipcMain,
    dialog,
    BrowserWindow,
    trusted,
    getConnection: () => connection,
    isBusy: () => Boolean(conversation.lease || deliverNotifications.active),
    restored: () => {
      for (const window of windows.values())
        sendToWindow(window, "data-restored");
    },
  });
  try {
    const coreReady = startCore();
    // The loading view can paint while Python starts. Its IPC calls share
    // CoreConnection's readiness gate and cannot reach a half-started core.
    void coreReady.catch(() => {});
    if (!app.isPackaged || !process.argv.includes("--autostart") || test)
      showWindow("chat");
    await coreReady;
    if (!test) {
      tray = new Tray(
        nativeImage.createFromPath(path.join(__dirname, "icon.png")),
      );
      tray.setToolTip("WileyAI");
      refreshTrayMenu();
      tray.on("double-click", () => showWindow("chat"));
    }
    // Windows do not need the optional engine; the core reaches it per request.
    if (!test)
      void startManagedOllama(false).catch((error) =>
        process.stderr.write("Ollama: " + error.message + "\n"),
      );
    if (!test) {
      notificationTimer = setInterval(deliverNotifications, 2500);
      let updatePolling = false;
      updateTimer = setInterval(async () => {
        if (updatePolling || quitting || backups?.restoring) return;
        updatePolling = true;
        try {
          const response = await fetch(connection.url + "/updates/claim", {
            method: "POST",
            headers: { Authorization: "Bearer " + connection.token },
            signal: AbortSignal.timeout(3000),
          });
          const item = response.ok ? await response.json() : null;
          if (item && Notification.isSupported())
            showNotification(
              {
                title: "Новая версия WileyAI",
                body:
                  "Доступна версия " +
                  item.version +
                  (item.signed
                    ? ". Откройте WileyAI для установки."
                    : ". Откройте выпуск на GitHub."),
                icon: path.join(__dirname, "icon.png"),
              },
              () => {
                if (item.signed) showWindow("chat");
                else
                  void shell.openExternal(
                    "https://github.com/WildLIK/WileyAI/releases",
                  );
              },
            );
        } catch {
          /* Update errors are shown in settings; the assistant stays usable. */
        } finally {
          updatePolling = false;
        }
      }, 60000);
      const shortcuts = {
        "CommandOrControl+Shift+Space": () => showWindow("chat"),
        // Ctrl+Shift+Esc belongs to Task Manager and cannot be registered.
        "CommandOrControl+Alt+Escape": () => {
          conversation.stop();
          for (const window of windows.values())
            sendToWindow(window, "stop-all");
          avatarControls.setClickThrough(false);
        },
        "CommandOrControl+Alt+A": () =>
          avatarControls.setClickThrough(!avatarControls.state().clickThrough),
        "CommandOrControl+Alt+H": () =>
          avatarControls.setMinimal(!avatarControls.state().minimal),
      };
      for (const [accelerator, action] of Object.entries(shortcuts))
        if (!globalShortcut.register(accelerator, action))
          console.warn(
            "WileyAI: global shortcut is taken by another app:",
            accelerator,
          );
    }
  } catch (error) {
    coreConnection.fail(error);
    if (quitting) return;
    dialog.showErrorBox(
      "WileyAI не запустился",
      error.message +
        (app.isPackaged
          ? "\nПереустановите WileyAI из готового установщика. Личные данные сохраняются отдельно."
          : "\nПодготовка: uv sync --extra dev, npm install, npm run build"),
    );
    app.quit();
  }
});
app.on("window-all-closed", () => {
  if (test) app.quit();
});
app.on("render-process-gone", (_event, _contents, details) =>
  recordProcessFault("renderer", details.reason, details.exitCode),
);
app.on("child-process-gone", (_event, details) =>
  recordProcessFault(
    details.type === "GPU" ? "gpu" : "electron-child",
    details.reason,
    details.exitCode,
  ),
);
app.on("before-quit", (event) => {
  if (quitting) return;
  event.preventDefault();
  quitting = true;
  coreConnection.fail(new Error("WileyAI завершает работу"));
  conversation.stop();
  for (const window of windows.values()) sendToWindow(window, "stop-all");
  clearInterval(notificationTimer);
  clearInterval(updateTimer);
  globalShortcut.unregisterAll();
  const stopSpeech = connection
    ? fetch(connection.url + "/voice/stop", {
        method: "POST",
        headers: { Authorization: "Bearer " + connection.token },
        signal: AbortSignal.timeout(1500),
      }).catch(() => {})
    : Promise.resolve();
  stopSpeech.finally(async () => {
    if (core?.pid && core.exitCode === null && !core.stdin.destroyed) {
      await new Promise((resolve) => {
        const finish = () => {
          clearTimeout(deadline);
          core.removeListener("exit", finish);
          core.stdin.removeListener("error", finish);
          resolve();
        };
        const deadline = setTimeout(finish, 3000);
        core.once("exit", finish);
        core.stdin.once("error", finish);
        core.stdin.end();
      });
    }
    if (process.platform === "win32") {
      // Only kill process trees created and owned by this application.
      if (core?.pid && core.exitCode === null)
        spawn("taskkill.exe", ["/PID", String(core.pid), "/T", "/F"], {
          windowsHide: true,
          stdio: "ignore",
        });
      if (ollamaProcess?.pid && ollamaProcess.exitCode === null) {
        const stopper = spawn("taskkill.exe", ["/PID", String(ollamaProcess.pid), "/T", "/F"], {
          windowsHide: true,
          stdio: "ignore",
        });
        if (moveStorage) await new Promise((resolve) => {
          const timeout = setTimeout(resolve, 5000);
          const finish = () => { clearTimeout(timeout); resolve(); };
          stopper.once("close", finish);
          stopper.once("error", finish);
        });
      }
    } else {
      core?.kill();
      ollamaProcess?.kill();
    }
    if (pendingInstaller) {
      // Wait for the old application and its backend before invoking NSIS. Rehash after
      // the confirmation dialog so a changed or interrupted download is never launched.
      const builtinPowerShell = path.join(
        process.env.SystemRoot,
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
      );
      // PowerShell 7 can put its incompatible built-in modules first in the environment.
      const launchEnv = Object.fromEntries(
        Object.entries(process.env).filter(
          ([key]) => key.toLowerCase() !== "psmodulepath",
        ),
      );
      const launcher = spawn(
        builtinPowerShell,
        [
          "-NoLogo",
          "-NoProfile",
          "-NonInteractive",
          "-Command",
          "$ErrorActionPreference='Stop'; try { foreach ($processId in @($env:WILEY_UPDATE_PARENT,$env:WILEY_UPDATE_CORE)) { if ($processId) { $existing=Get-Process -Id $processId -ErrorAction SilentlyContinue; if ($existing -and !$existing.WaitForExit(30000)) { throw 'Busy' } } }; if ((Get-FileHash -LiteralPath $env:WILEY_UPDATE_FILE -Algorithm SHA256).Hash -ne $env:WILEY_UPDATE_HASH) { throw 'Hash' }; Start-Process -FilePath $env:WILEY_UPDATE_FILE } catch { Add-Type -AssemblyName PresentationFramework; [void][System.Windows.MessageBox]::Show('Не удалось запустить обновление. Откройте WileyAI и повторите проверку.', 'WileyAI') }",
        ],
        {
          env: {
            ...launchEnv,
            WILEY_UPDATE_PARENT: String(process.pid),
            WILEY_UPDATE_CORE:
              core?.pid && core.exitCode === null ? String(core.pid) : "",
            WILEY_UPDATE_FILE: path.join(
              dataRoot,
              "updates-cache",
              "WileyAI-Update.exe",
            ),
            WILEY_UPDATE_HASH: pendingInstaller,
          },
          detached: true,
          windowsHide: true,
          stdio: "ignore",
        },
      );
      launcher.on("error", () => {});
      launcher.unref();
    }
    if (moveStorage) {
      try {
        if (core?.pid && core.exitCode === null)
          throw new Error("Ядро ещё останавливается. Возобновите перенос из раздела «Хранилище».");
        if (ollamaProcess?.pid && ollamaProcess.exitCode === null)
          throw new Error("Дождитесь остановки встроенной Ollama и возобновите перенос.");
        await storage.finishPending();
      } catch (error) {
        await storage.save({ ...storage.state, error: error.message }).catch(() => {});
      }
      app.relaunch();
    }
    app.quit();
  });
});
