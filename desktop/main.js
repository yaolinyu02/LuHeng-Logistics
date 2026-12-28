"use strict";

/**
 * 物流调度管理系统桌面壳。
 * 主机模式：启动随安装包分发的嵌入式 Python 服务（SQLite WAL，数据只保存在主机）。
 * 客户端模式：不启动本地服务、不复制数据，直接连接机构主机上的同一套服务。
 */
const {
  app, BrowserWindow, ipcMain, Tray, Menu, nativeImage, nativeTheme, dialog, shell,
  clipboard, session
} = require("electron");
const path = require("node:path");
const fs = require("node:fs");
const http = require("node:http");
const https = require("node:https");
const net = require("node:net");
const os = require("node:os");
const { spawn, execFile } = require("node:child_process");
const { fileURLToPath } = require("node:url");

const APP_NAME = "物流调度管理系统";
const APP_ID = "com.logisticsdispatch.desktop";
const APP_VERSION = require("./package.json").version;
const ALLOW_MULTI = process.env.LOGISTICS_ALLOW_MULTI === "1";
const QUIT_ON_CLOSE = process.env.LOGISTICS_QUIT_ON_CLOSE === "1";
const DISABLE_AUTOSTART = process.env.LOGISTICS_DISABLE_AUTOSTART === "1";
const START_BACKGROUND = process.argv.includes("--host-autostart") || process.argv.includes("--background");

app.setName(APP_NAME);
// Isolated desktop tests and local-only deployments must not expose the demo database.
const LISTEN_ADDRESS = process.env.LOGISTICS_LOCAL_ONLY === "1" ? "127.0.0.1" : "0.0.0.0";

const exeDir = path.dirname(app.getPath("exe"));
const IS_PORTABLE = app.isPackaged && fs.existsSync(path.join(exeDir, "portable.flag"));
const USER_DATA = process.env.LOGISTICS_USER_DATA_DIR
  ? path.resolve(process.env.LOGISTICS_USER_DATA_DIR)
  : IS_PORTABLE
    ? path.join(exeDir, "user-data")
    : path.join(app.getPath("appData"), app.isPackaged ? APP_NAME : `${APP_NAME}-dev`);

fs.mkdirSync(USER_DATA, { recursive: true });
app.setPath("userData", USER_DATA);

const CONFIG_PATH = path.join(USER_DATA, "config.json");
const DATA_DIR = path.join(USER_DATA, "data");
const LOG_DIR = path.join(USER_DATA, "logs");
const MAIN_LOG = path.join(LOG_DIR, "main.log");
const SERVER_LOG = path.join(LOG_DIR, "server.log");
const APP_ROOT = app.isPackaged ? path.join(process.resourcesPath, "server") : path.resolve(__dirname, "..");
const PYTHON_EXE = app.isPackaged
  ? path.join(process.resourcesPath, "runtime", "python", "python.exe")
  : path.join(__dirname, "runtime", "python", "python.exe");

let mainWindow = null;
let tray = null;
let trayHintShown = false;
let serverChild = null;
let serverReady = false;
let stoppingServer = false;
let serverPort = null;
let mode = null;
let baseUrl = null;
let lastError = "";
let lastDetail = "";
let showingOffline = false;
let isQuitting = false;
let forceShowWindow = false;
let connectInFlight = null;
let wizardOpen = false;
let autostartTimer = null;

// ---------------------------------------------------------------------------
// 日志、配置与路径
// ---------------------------------------------------------------------------
function ensureDirs() {
  fs.mkdirSync(USER_DATA, { recursive: true });
  fs.mkdirSync(LOG_DIR, { recursive: true });
  fs.mkdirSync(DATA_DIR, { recursive: true });
}

function logMain(message) {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true });
    fs.appendFileSync(MAIN_LOG, `[${new Date().toISOString()}] ${message}\n`, "utf8");
  } catch (_) { /* 日志不得中断应用 */ }
}

function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

function makeUserError(message, detail) {
  const err = new Error(message);
  err.isUserError = true;
  err.detail = detail || "";
  return err;
}

function readConfig() {
  try {
    const raw = fs.readFileSync(CONFIG_PATH, "utf8").replace(/^\uFEFF/, "");
    const cfg = JSON.parse(raw);
    return cfg && typeof cfg === "object" ? cfg : {};
  } catch (_) {
    return {};
  }
}

function writeConfig(cfg) {
  ensureDirs();
  const tmp = `${CONFIG_PATH}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2), "utf8");
  fs.renameSync(tmp, CONFIG_PATH);
}

function isConfigured(cfg) {
  return !!cfg && (cfg.mode === "host" || cfg.mode === "client");
}

function validPort(value) {
  const port = Number(value);
  return Number.isInteger(port) && port >= 1024 && port <= 65535;
}

function normalizeUrl(raw) {
  let value = String(raw == null ? "" : raw).trim();
  if (!value) return "";
  if (!/^https?:\/\//i.test(value)) {
    if (!/^[^/:]+:\d+(\/|$)/.test(value)) value += ":8765";
    value = `http://${value}`;
  }
  try {
    const u = new URL(value);
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    if (!u.hostname) return "";
    if (u.pathname && u.pathname !== "/") return "";
    if (u.username || u.password) return "";
    return u.origin;
  } catch (_) {
    return "";
  }
}

// ---------------------------------------------------------------------------
// 开机自启动：由安装目录中的 PowerShell 脚本在当前用户“启动”文件夹维护快捷方式。
// 只有主机模式开启；切换为客户端会移除快捷方式。数据目录与安装目录无关。
// ---------------------------------------------------------------------------
function applyAutoStart(cfg) {
  if (process.platform !== "win32" || DISABLE_AUTOSTART) return;
  if (!app.isPackaged && process.env.LOGISTICS_AUTOSTART_TEST !== "1") return;
  const helper = app.isPackaged
    ? path.join(exeDir, "ManageAutoStart.ps1")
    : path.join(__dirname, "portable", "ManageAutoStart.ps1");
  if (!fs.existsSync(helper)) {
    logMain("设置开机自启动跳过：缺少 ManageAutoStart.ps1");
    return;
  }
  const enabled = cfg && cfg.mode === "host" && cfg.auto_start !== false;
  const ps = path.join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  if (autostartTimer) clearTimeout(autostartTimer);
  autostartTimer = setTimeout(() => {
    try {
      const child = execFile(ps, [
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", helper,
        "-Mode", cfg && cfg.mode === "client" ? "client" : "host", "-Enabled", enabled ? "1" : "0"
      ], { windowsHide: true, timeout: 15000 }, err => {
        if (err) logMain(`设置开机自启动失败: ${err.message}`);
        else logMain(`开机自启动已${enabled ? "开启" : "关闭"}`);
      });
      if (child && child.unref) child.unref();
    } catch (err) {
      logMain(`设置开机自启动异常: ${err.message}`);
    }
  }, 120);
}

// ---------------------------------------------------------------------------
// 健康检查与端口
// ---------------------------------------------------------------------------
function checkHealth(target, timeoutMs = 3000) {
  return new Promise(resolve => {
    let done = false;
    let timer = null;
    let req = null;
    const finish = (ok, detail) => {
      if (done) return;
      done = true;
      if (timer) clearTimeout(timer);
      resolve({ ok, detail: detail || "" });
    };
    try {
      const u = new URL("/api/health", target);
      const mod = u.protocol === "https:" ? https : http;
      req = mod.get(u, { headers: { Accept: "application/json" } }, res => {
        let body = "";
        res.setEncoding("utf8");
        res.on("data", chunk => {
          body += chunk;
          if (body.length > 100000) {
            finish(false, "响应内容过大");
            try { req.destroy(); } catch (_) {}
          }
        });
        res.on("end", () => {
          if (res.statusCode !== 200) return finish(false, `HTTP ${res.statusCode}`);
          try {
            const data = JSON.parse(body);
            if (data && data.status === "ok" && data.app === APP_NAME) return finish(true, "");
            finish(false, "该地址不是物流调度管理系统主机");
          } catch (_) {
            finish(false, "响应内容无法解析");
          }
        });
      });
      req.on("error", err => finish(false, err.code || err.message));
      req.setTimeout(timeoutMs, () => {
        try { req.destroy(); } catch (_) {}
        finish(false, "连接超时");
      });
      timer = setTimeout(() => {
        try { req.destroy(); } catch (_) {}
        finish(false, "连接超时");
      }, timeoutMs + 350);
    } catch (err) {
      finish(false, err.message || "地址无效");
    }
  });
}

function canListen(port) {
  return new Promise(resolve => {
    const probe = net.createServer();
    probe.once("error", () => resolve(false));
    probe.listen(port, LISTEN_ADDRESS, () => probe.close(() => resolve(true)));
  });
}

function ephemeralPort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.once("error", reject);
    probe.listen(0, LISTEN_ADDRESS, () => {
      const port = probe.address().port;
      probe.close(() => resolve(port));
    });
  });
}

async function findFreePort(preferred) {
  const start = validPort(preferred) ? Number(preferred) : 8765;
  for (let i = 0; i < 60; i++) {
    const port = start + i;
    if (port > 65535) break;
    if (await canListen(port)) return port;
  }
  return ephemeralPort();
}

// ---------------------------------------------------------------------------
// 主机服务生命周期
// ---------------------------------------------------------------------------
function logTail(limit = 3500) {
  let fd = null;
  try {
    fd = fs.openSync(SERVER_LOG, "r");
    const size = fs.fstatSync(fd).size;
    const len = Math.min(size, limit);
    if (len <= 0) return "";
    const buf = Buffer.alloc(len);
    fs.readSync(fd, buf, 0, len, size - len);
    return buf.toString("utf8").replace(/\r/g, "").trim();
  } catch (_) {
    return "";
  } finally {
    if (fd !== null) {
      try { fs.closeSync(fd); } catch (_) {}
    }
  }
}

function rotateServerLog() {
  try {
    if (fs.existsSync(SERVER_LOG) && fs.statSync(SERVER_LOG).size > 5 * 1024 * 1024) {
      const old = `${SERVER_LOG}.old`;
      if (fs.existsSync(old)) fs.unlinkSync(old);
      fs.renameSync(SERVER_LOG, old);
    }
  } catch (err) {
    logMain(`日志轮转失败: ${err.message}`);
  }
}

function stopServer() {
  return new Promise(resolve => {
    const child = serverChild;
    serverReady = false;
    serverChild = null;
    if (!child) return resolve();
    stoppingServer = true;
    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      stoppingServer = false;
      resolve();
    };
    child.once("exit", finish);
    const timer = setTimeout(() => {
      try { child.kill("SIGKILL"); } catch (_) {}
      finish();
    }, 2500);
    try { child.kill(); } catch (_) {
      clearTimeout(timer);
      finish();
    }
  });
}

function stopServerSync() {
  serverReady = false;
  const child = serverChild;
  serverChild = null;
  if (child) {
    stoppingServer = true;
    try { child.kill(); } catch (_) {}
  }
}

async function spawnServer(port) {
  await stopServer();
  if (!fs.existsSync(PYTHON_EXE)) {
    throw makeUserError("安装不完整：找不到内置 Python 运行环境，请重新安装。", `缺少文件：${PYTHON_EXE}`);
  }
  const serverFile = path.join(APP_ROOT, "server.py");
  if (!fs.existsSync(serverFile)) {
    throw makeUserError("安装不完整：找不到服务程序，请重新安装。", `缺少文件：${serverFile}`);
  }
  rotateServerLog();
  let logStream;
  try {
    logStream = fs.createWriteStream(SERVER_LOG, { flags: "a" });
    logStream.on("error", err => logMain(`写入服务日志失败: ${err.message}`));
    logStream.write(`\n===== [${new Date().toISOString()}] 启动主机服务；端口 ${port}；数据目录 ${DATA_DIR} =====\n`);
  } catch (err) {
    throw makeUserError("无法写入主机日志，请检查磁盘空间或权限。", err.message);
  }
  const env = {
    ...process.env,
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
    PYTHONUNBUFFERED: "1",
    LOGISTICS_DATA_DIR: DATA_DIR
  };
  delete env.LOGISTICS_DISABLE_AUTO_BACKUP;
  delete env.ELECTRON_RUN_AS_NODE;
  let child;
  try {
    child = spawn(PYTHON_EXE, [
      "-X", "utf8", serverFile, "--host", LISTEN_ADDRESS, "--port", String(port), "--data-dir", DATA_DIR
    ], { cwd: APP_ROOT, env, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  } catch (err) {
    try { logStream.end(); } catch (_) {}
    throw makeUserError("无法启动主机服务，请重试或重新安装。", err.message);
  }
  serverChild = child;
  serverReady = false;
  let exitInfo = null;
  child.stdout.on("data", chunk => { try { logStream.write(chunk); } catch (_) {} });
  child.stderr.on("data", chunk => { try { logStream.write(chunk); } catch (_) {} });
  child.on("error", err => {
    exitInfo = exitInfo || { message: "无法启动主机服务", detail: err.message };
    logMain(`主机服务进程错误: ${err.message}`);
  });
  child.on("exit", (code, signal) => {
    try {
      logStream.end(`\n===== [${new Date().toISOString()}] 主机服务退出，退出码 ${code == null ? "无" : code} =====\n`);
    } catch (_) {}
    const detail = logTail();
    exitInfo = exitInfo || { message: `主机服务退出（退出码 ${code == null ? "无" : code}${signal ? "，信号 " + signal : ""}）`, detail };
    if (serverChild !== child) return;
    serverChild = null;
    const wasRunning = serverReady;
    serverReady = false;
    if (wasRunning && !isQuitting && !stoppingServer && !showingOffline && !wizardOpen) {
      lastError = "主机服务意外停止，请点击重试连接。";
      lastDetail = detail;
      logMain(`主机服务意外退出: ${exitInfo.message}`);
      showOffline();
    }
  });

  const target = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 45000;
  while (Date.now() < deadline) {
    if (exitInfo) {
      try { logStream.end(); } catch (_) {}
      await stopServer();
      throw makeUserError("主机服务启动失败，请查看日志或重试。", exitInfo.detail || exitInfo.message);
    }
    if (serverChild !== child) throw makeUserError("主机服务启动失败，请查看日志或重试。", logTail());
    if ((await checkHealth(target, 1000)).ok) {
      serverReady = true;
      return target;
    }
    await delay(350);
  }
  const detail = logTail();
  await stopServer();
  throw makeUserError("主机服务启动超时，请查看日志或重试。", detail);
}

// ---------------------------------------------------------------------------
// 局域网地址与窗口
// ---------------------------------------------------------------------------
function effectivePort() {
  if (serverPort) return serverPort;
  const p = Number(readConfig().port);
  return validPort(p) ? p : 8765;
}

function isPrivateV4(address) {
  return /^192\.168\./.test(address) || /^10\./.test(address) || /^172\.(1[6-9]|2\d|3[01])\./.test(address);
}

function lanAddresses() {
  const seen = new Set();
  const list = [];
  try {
    for (const [name, addrs] of Object.entries(os.networkInterfaces())) {
      for (const addr of addrs || []) {
        const family = typeof addr.family === "number" ? `IPv${addr.family}` : addr.family;
        if (family !== "IPv4" || addr.internal || !addr.address || addr.address.startsWith("169.254.")) continue;
        if (seen.has(addr.address)) continue;
        seen.add(addr.address);
        list.push({ name, address: addr.address });
      }
    }
  } catch (err) {
    logMain(`读取网络地址失败: ${err.message}`);
  }
  const virtual = /^vEthernet|VMware|VirtualBox|Hyper-V|WSL|Loopback|Tailscale|ZeroTier/i;
  list.sort((a, b) => {
    const p = Number(isPrivateV4(b.address)) - Number(isPrivateV4(a.address));
    if (p !== 0) return p;
    const v = Number(virtual.test(a.name)) - Number(virtual.test(b.name));
    if (v !== 0) return v;
    return a.name.localeCompare(b.name);
  });
  return list;
}

function iconPath() {
  const candidates = app.isPackaged
    ? [path.join(process.resourcesPath, "icon.ico"), path.join(process.resourcesPath, "icon.png")]
    : [path.join(__dirname, "build", "icon.ico"), path.join(__dirname, "build", "icon.png")];
  return candidates.find(p => fs.existsSync(p)) || candidates[0];
}

function isLocalFile(url) {
  if (!url || !url.startsWith("file:")) return false;
  try {
    const target = path.resolve(fileURLToPath(url));
    const relative = path.relative(path.resolve(__dirname), target);
    return relative === "" || (!relative.startsWith("..") && !path.isAbsolute(relative));
  } catch (_) {
    return false;
  }
}

function sameOrigin(url, target) {
  try { return new URL(url).origin === new URL(target).origin; } catch (_) { return false; }
}

function hardenWindow(win) {
  win.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  win.webContents.on("will-navigate", (event, url) => {
    if (isLocalFile(url)) return;
    if (baseUrl && sameOrigin(url, baseUrl) && !showingOffline && !wizardOpen) return;
    event.preventDefault();
  });
  win.webContents.on("will-attach-webview", event => event.preventDefault());
}

function createMainWindow() {
  if (mainWindow && !mainWindow.isDestroyed()) return mainWindow;
  mainWindow = new BrowserWindow({
    width: 1360, height: 880, minWidth: 1100, minHeight: 700,
    show: false, title: APP_NAME, icon: iconPath(), backgroundColor: "#f2f5fa",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true, nodeIntegration: false, sandbox: true, spellcheck: false
    }
  });
  mainWindow.setMenuBarVisibility(false);
  mainWindow.once("ready-to-show", () => {
    if (mainWindow && !mainWindow.isDestroyed() && (!START_BACKGROUND || forceShowWindow || wizardOpen)) mainWindow.show();
  });
  mainWindow.on("close", event => {
    if (isQuitting || QUIT_ON_CLOSE || !tray) return;
    event.preventDefault();
    mainWindow.hide();
    if (!trayHintShown) {
      trayHintShown = true;
      try {
        tray.displayBalloon({
          iconType: "info", title: `${APP_NAME}仍在运行`,
          content: mode === "client"
            ? "已最小化到系统托盘，点击托盘图标可重新打开。"
            : "主机服务继续运行，其他电脑可以正常连接。需要完全退出时，请右键托盘图标并选择“退出系统”。"
        });
      } catch (_) {}
    }
  });
  mainWindow.on("closed", () => { mainWindow = null; });
  hardenWindow(mainWindow);
  mainWindow.webContents.on("did-fail-load", (event, code, desc, url, isMainFrame) => {
    if (!isMainFrame || code === -3 || isQuitting || showingOffline || wizardOpen) return;
    if (baseUrl && sameOrigin(url, baseUrl)) {
      lastError = mode === "client"
        ? "暂时无法连接机构主机，请检查主机是否已启动、网络是否正常。"
        : "主机服务暂时没有响应，请点击重试连接。";
      lastDetail = `页面加载失败（错误 ${code}：${desc}）`;
      showOffline();
    }
  });
  return mainWindow;
}

function showOffline() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (!isConfigured(readConfig())) return;
  showingOffline = true;
  wizardOpen = false;
  mainWindow.loadFile(path.join(__dirname, "offline.html")).catch(err => logMain(`打开离线页失败: ${err.message}`));
}

function openWizard() {
  if (!mainWindow || mainWindow.isDestroyed()) createMainWindow();
  wizardOpen = true;
  showingOffline = false;
  if (mainWindow.isMinimized()) mainWindow.restore();
  if (!mainWindow.isVisible()) mainWindow.show();
  mainWindow.focus();
  mainWindow.loadFile(path.join(__dirname, "wizard.html")).catch(err => logMain(`打开连接设置失败: ${err.message}`));
}

// ---------------------------------------------------------------------------
// 托盘与信息窗口
// ---------------------------------------------------------------------------
function createTray() {
  if (tray) return;
  try {
    tray = new Tray(nativeImage.createFromPath(iconPath()));
    tray.setToolTip(APP_NAME);
    tray.on("click", showMainWindow);
    tray.on("double-click", showMainWindow);
    rebuildTrayMenu();
  } catch (err) {
    logMain(`创建系统托盘失败: ${err.message}`);
    tray = null;
  }
}

function rebuildTrayMenu() {
  if (!tray) return;
  const cfg = readConfig();
  const currentMode = mode || (cfg.mode === "client" ? "client" : "host");
  const items = [
    { label: `打开${APP_NAME}`, click: () => showMainWindow() },
    { label: "连接设置…", click: () => openWizard() },
    { type: "separator" }
  ];
  if (currentMode === "host") {
    items.push({
      label: "开机自动启动主机", type: "checkbox", checked: cfg.auto_start !== false,
      click: item => {
        const next = readConfig();
        if (next.mode !== "host") return;
        next.auto_start = !!item.checked;
        try { writeConfig(next); } catch (err) { logMain(`保存开机自启动失败: ${err.message}`); return; }
        applyAutoStart(next);
        updateTray();
      }
    });
    items.push({ label: "复制主机地址", click: () => copyHostAddress(true) });
    items.push({ label: "主机信息与局域网地址", click: () => showHostInfo() });
    items.push({ label: "打开数据目录", click: () => openFolder(DATA_DIR) });
  } else {
    items.push({ label: `当前主机：${baseUrl || normalizeUrl(cfg.client_url) || "未连接"}`, enabled: false });
  }
  items.push({ label: "打开日志目录", click: () => openFolder(LOG_DIR) });
  items.push({ type: "separator" }, { label: "退出系统", click: () => quitApp() });
  tray.setContextMenu(Menu.buildFromTemplate(items));
  const statusText = currentMode === "client"
    ? (baseUrl ? "客户端" : "正在连接")
    : (serverReady ? `主机运行中 · 端口 ${effectivePort()}` : "正在启动主机");
  tray.setToolTip(`${APP_NAME} · ${statusText}`);
}

function updateTray() {
  try { rebuildTrayMenu(); } catch (err) { logMain(`更新托盘失败: ${err.message}`); }
}

function showMainWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) {
    if (!isConfigured(readConfig())) { openWizard(); return; }
    forceShowWindow = true;
    startConfiguredApp().catch(err => logMain(`重新打开主窗口失败: ${err.message}`));
    return;
  }
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function focusExistingWindow() {
  if (!mainWindow || mainWindow.isDestroyed()) return;
  if (mainWindow.isMinimized()) mainWindow.restore();
  mainWindow.show();
  mainWindow.focus();
}

function copyHostAddress(notify = false) {
  const cfg = readConfig();
  const currentMode = mode || (cfg.mode === "client" ? "client" : "host");
  let address = "";
  if (currentMode === "client") address = baseUrl || normalizeUrl(cfg.client_url) || "";
  else {
    const port = effectivePort();
    const first = lanAddresses()[0];
    address = first ? `http://${first.address}:${port}` : "";
  }
  if (!address) {
    if (notify && currentMode !== "client") {
      dialog.showMessageBox({
        type: "info", title: "未找到主机地址", message: "当前没有检测到可用的局域网地址。",
        detail: "请先连接机构 Wi-Fi 或有线网络，再查看主机信息。", buttons: ["知道了"], noLink: true
      }).catch(() => {});
    }
    return "";
  }
  clipboard.writeText(address);
  if (notify) {
    try { tray.displayBalloon({ iconType: "info", title: "已复制主机地址", content: address }); }
    catch (_) { dialog.showMessageBox({ type: "info", title: "已复制", message: address, buttons: ["好的"] }).catch(() => {}); }
  }
  return address;
}

function showHostInfo() {
  const cfg = readConfig();
  const currentMode = mode || (cfg.mode === "client" ? "client" : "host");
  if (currentMode === "client") {
    dialog.showMessageBox({
      type: "info", title: APP_NAME, message: "当前为客户端模式",
      detail: `当前连接的机构主机：${baseUrl || normalizeUrl(cfg.client_url) || "未连接"}\n\n如需更换主机，请打开“连接设置…”。`,
      buttons: ["知道了"], noLink: true
    }).catch(() => {});
    return;
  }
  const port = effectivePort();
  const list = lanAddresses();
  const lines = list.length ? ["把下面任一地址告诉其他电脑的调度员："] : ["当前没有检测到可用的局域网地址，请先连接机构网络。"];
  for (const item of list) lines.push(`http://${item.address}:${port}    （${item.name}）`);
  lines.push("", `本机打开地址：http://127.0.0.1:${port}`, `集中数据目录：${DATA_DIR}`, `日志目录：${LOG_DIR}`, `数据库：${path.join(DATA_DIR, "logistics.db")}（WAL 模式，所有客户端共用）`);
  lines.push("", "请保持主机开机、联网并运行系统。首次启动若 Windows 防火墙询问是否允许 Python 访问网络，请选择允许“专用网络”。");
  const options = {
    type: "info", title: `${APP_NAME} · 主机信息`, message: "其他电脑如何连接到这台主机",
    detail: lines.join("\n"), buttons: ["复制第一个地址", "关闭"], defaultId: 0, cancelId: 1, noLink: true
  };
  const promise = mainWindow && !mainWindow.isDestroyed() && mainWindow.isVisible()
    ? dialog.showMessageBox(mainWindow, options) : dialog.showMessageBox(options);
  promise.then(result => { if (result.response === 0) copyHostAddress(); }).catch(() => {});
}

function openFolder(folder) {
  try {
    fs.mkdirSync(folder, { recursive: true });
    shell.openPath(folder).catch(err => logMain(`打开目录失败: ${err.message}`));
  } catch (err) { logMain(`打开目录失败: ${err.message}`); }
}

function quitApp() {
  isQuitting = true;
  app.quit();
}

// ---------------------------------------------------------------------------
// 连接主窗口
// ---------------------------------------------------------------------------
function getStatus() {
  const cfg = readConfig();
  const currentMode = mode || (cfg.mode === "client" ? "client" : "host");
  const port = effectivePort();
  const hostUrls = lanAddresses().map(item => `http://${item.address}:${port}`);
  return {
    mode: currentMode, baseUrl: baseUrl || "", localUrl: currentMode === "host" ? `http://127.0.0.1:${port}` : "",
    displayAddress: currentMode === "client" ? (baseUrl || normalizeUrl(cfg.client_url) || "") : (hostUrls[0] || ""),
    hostUrls, error: lastError || "", detail: lastDetail || "", logPath: LOG_DIR, dataPath: DATA_DIR,
    version: APP_VERSION, autoStart: cfg.mode === "host" ? cfg.auto_start !== false : false,
    connecting: !!connectInFlight, ready: serverReady || (mode === "client" && !!baseUrl && !showingOffline),
    portable: IS_PORTABLE, packaged: app.isPackaged
  };
}

function startConfiguredApp() {
  ensureDirs();
  if (!tray) createTray();
  if (!mainWindow || mainWindow.isDestroyed()) createMainWindow();
  updateTray();
  return connectMain();
}

async function startHost() {
  const cfg = readConfig();
  const preferred = validPort(cfg.port) ? Number(cfg.port) : 8765;
  const port = await findFreePort(preferred);
  if (port !== preferred) {
    logMain(`端口 ${preferred} 不可用，改用 ${port}`);
    cfg.port = port;
    writeConfig(cfg);
  }
  const target = await spawnServer(port);
  serverPort = port;
  mode = "host";
  baseUrl = target;
  return target;
}

function connectMain() {
  if (connectInFlight) return connectInFlight;
  connectInFlight = (async () => {
    showingOffline = false;
    wizardOpen = false;
    lastError = "";
    lastDetail = "";
    const cfg = readConfig();
    mode = cfg.mode === "client" ? "client" : "host";
    baseUrl = null;
    serverPort = null;
    try {
      if (serverChild) await stopServer();
      if (!mainWindow || mainWindow.isDestroyed()) createMainWindow();
      try { await mainWindow.loadFile(path.join(__dirname, "loading.html")); }
      catch (err) { logMain(`加载启动页失败: ${err.message}`); }
      if (mode === "host") {
        const target = await startHost();
        try { await mainWindow.loadURL(target); }
        catch (err) { throw makeUserError("主机服务已启动，但界面加载失败，请重试。", err.message); }
      } else {
        const url = normalizeUrl(cfg.client_url);
        if (!url) throw makeUserError("主机地址设置无效，请打开连接设置重新填写。", "配置的 client_url 无法解析。");
        baseUrl = url;
        const health = await checkHealth(url, 4500);
        if (!health.ok) {
          throw makeUserError("暂时无法连接机构主机，请检查主机是否已启动、两台电脑是否在同一局域网。", `健康检查失败：${health.detail || "无法连接"}`);
        }
        try { await mainWindow.loadURL(url); }
        catch (err) { throw makeUserError("已经找到主机，但页面加载失败，请重试。", err.message); }
      }
      showingOffline = false;
      lastError = "";
      lastDetail = "";
    } catch (err) {
      lastError = err.isUserError ? err.message : (err.message || `${APP_NAME}暂时无法启动，请重试。`);
      lastDetail = err.detail || logTail();
      logMain(`连接失败: ${lastError}${err.stack ? "\n" + err.stack : ""}`);
      showOffline();
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.show();
    } finally {
      updateTray();
    }
  })().finally(() => { connectInFlight = null; });
  return connectInFlight;
}

// ---------------------------------------------------------------------------
// IPC
// ---------------------------------------------------------------------------
function scheduleRelaunch() {
  setTimeout(() => {
    isQuitting = true;
    app.relaunch();
    app.quit();
  }, 160);
}

function registerIpc() {
  ipcMain.handle("logistics:bootstrap", () => {
    const cfg = readConfig();
    return {
      firstRun: !isConfigured(cfg), mode: cfg.mode || "host", port: validPort(cfg.port) ? Number(cfg.port) : 8765,
      clientUrl: cfg.client_url || "", autoStart: cfg.auto_start !== false, version: APP_VERSION
    };
  });
  ipcMain.handle("logistics:wizard-save", async (event, data) => {
    const input = data && typeof data === "object" ? data : {};
    const cfg = readConfig();
    if (input.mode === "host") {
      const port = Number(input.port);
      if (!validPort(port)) return { error: "端口应为 1024–65535 之间的整数，推荐使用 8765。" };
      cfg.mode = "host";
      cfg.port = port;
      cfg.auto_start = input.auto_start !== false;
      try { writeConfig(cfg); } catch (err) { return { error: `保存设置失败：${err.message}` }; }
      applyAutoStart(cfg);
      scheduleRelaunch();
      return { ok: true };
    }
    if (input.mode === "client") {
      const url = normalizeUrl(input.client_url);
      if (!url) return { error: "请输入正确的主机地址，例如 192.168.1.10:8765。" };
      const health = await checkHealth(url, 4500);
      if (!health.ok) return { error: "无法连接该主机。请确认主机已启动系统、地址端口正确，且两台电脑连接在同一局域网内。" };
      cfg.mode = "client";
      cfg.client_url = url;
      cfg.auto_start = false;
      try { writeConfig(cfg); } catch (err) { return { error: `保存设置失败：${err.message}` }; }
      applyAutoStart(cfg);
      scheduleRelaunch();
      return { ok: true };
    }
    return { error: "请选择“作为主机”或“连接机构主机”。" };
  });
  ipcMain.handle("logistics:test-server", async (event, rawUrl) => {
    const url = normalizeUrl(rawUrl);
    if (!url) return { ok: false, message: "地址格式不正确，请输入例如 192.168.1.10:8765 的地址。" };
    const health = await checkHealth(url, 4500);
    return health.ok
      ? { ok: true, url }
      : { ok: false, message: "无法连接到该主机，请检查地址、主机是否已启动以及是否在同一局域网。", detail: health.detail };
  });
  ipcMain.on("logistics:wizard-cancel", () => {
    const cfg = readConfig();
    if (!isConfigured(cfg)) { quitApp(); return; }
    wizardOpen = false;
    if (mode === "host" && baseUrl) mainWindow.loadURL(baseUrl).catch(() => showOffline());
    else if (mode === "client" && baseUrl) mainWindow.loadURL(baseUrl).catch(() => {});
    else connectMain();
  });
  ipcMain.handle("logistics:retry", async () => {
    if (connectInFlight) await connectInFlight;
    else await connectMain();
    return { ok: !showingOffline && !lastError, error: lastError || "" };
  });
  ipcMain.on("logistics:open-settings", () => openWizard());
  ipcMain.handle("logistics:status", () => getStatus());
  ipcMain.on("logistics:open-logs", () => openFolder(LOG_DIR));
  ipcMain.on("logistics:open-data", () => openFolder(DATA_DIR));
  ipcMain.handle("logistics:copy-host", () => copyHostAddress(false));
  ipcMain.on("logistics:quit", () => quitApp());
  ipcMain.on("logistics:show-main", () => showMainWindow());
}

// ---------------------------------------------------------------------------
// 应用生命周期
// ---------------------------------------------------------------------------
async function onReady() {
  try {
    nativeTheme.themeSource = "light";
    if (app.setAppUserModelId) app.setAppUserModelId(APP_ID);
    Menu.setApplicationMenu(null);
    try { session.defaultSession.setPermissionRequestHandler((_wc, _permission, callback) => callback(false)); }
    catch (err) { logMain(`设置权限策略失败: ${err.message}`); }
    ensureDirs();
    logMain(`启动 v${APP_VERSION}；userData=${USER_DATA}；portable=${IS_PORTABLE}；packaged=${app.isPackaged}`);
    registerIpc();
    const cfg = readConfig();
    if (!isConfigured(cfg)) { createMainWindow(); openWizard(); return; }
    applyAutoStart(cfg);
    await startConfiguredApp();
  } catch (err) {
    logMain(`初始化失败: ${err.stack || err.message}`);
    if (mainWindow && !mainWindow.isDestroyed()) {
      lastError = "系统初始化失败，请查看日志。";
      lastDetail = err.stack || err.message;
      showOffline();
    } else {
      dialog.showErrorBox(APP_NAME, `启动失败：${err.message}`);
      app.quit();
    }
  }
}

const gotLock = ALLOW_MULTI || app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => focusExistingWindow());
  app.on("before-quit", () => { isQuitting = true; stopServerSync(); });
  app.on("will-quit", () => { stopServerSync(); });
  app.on("window-all-closed", () => { if (QUIT_ON_CLOSE || (process.platform !== "darwin" && !tray)) app.quit(); });
  app.on("activate", () => showMainWindow());
  app.whenReady().then(onReady).catch(err => {
    logMain(`whenReady 失败: ${err.stack || err.message}`);
    dialog.showErrorBox(APP_NAME, `启动失败：${err.message}`);
    app.quit();
  });
}
