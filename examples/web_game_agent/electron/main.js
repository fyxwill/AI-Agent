// main.js —— Electron 主进程
// 职责：
//   1. 打开游戏窗口（自带 Chromium，开 CDP 端口给 Python 自动化用）
//   2. 拉起 Python 后端（webui 控制台服务），附着模式（不自己启动 Chrome）
//   3. 打开控制台窗口，加载 http://127.0.0.1:8765/
//
// 开发运行：npm start
// 打包：npm run build
const { app, BrowserWindow, Menu, shell, dialog } = require('electron');
const { spawn } = require('child_process');
const path = require('path');
const fs = require('fs');
const http = require('http');

const GAME_URL = 'https://game.7li.cn/#/play/179/572';
const CONSOLE_URL = 'http://127.0.0.1:8765/';
const CDP_PORT = process.env.WGB_CDP_PORT || '9222';

let gameWin = null;
let consoleWin = null;
let pyProc = null;

// ---------- Chromium 参数（游戏专用） ----------
app.commandLine.appendSwitch('remote-debugging-port', CDP_PORT);   // 给 Python 自动化用
app.commandLine.appendSwitch('disable-renderer-backgrounding');
app.commandLine.appendSwitch('disable-background-timer-throttling');
app.commandLine.appendSwitch('disable-frame-rate-limit');
app.commandLine.appendSwitch('force-device-scale-factor', '1');
app.commandLine.appendSwitch('mute-audio');
app.commandLine.appendSwitch('disable-crash-reporter');
app.commandLine.appendSwitch('disable-breakpad');

// ---------- Python 后端 ----------
function pythonCmd() {
  // 打包后：resources/python/WebAgent.exe；开发：用系统 python 跑 webui/server.py
  const packaged = path.join(process.resourcesPath || '', 'python', 'WebAgent.exe');
  if (fs.existsSync(packaged)) {
    return { cmd: packaged, args: [], cwd: path.dirname(packaged) };
  }
  const serverPy = path.join(__dirname, '..', 'webui', 'server.py');
  const py = process.env.WGB_PYTHON || 'python';
  return { cmd: py, args: [serverPy, '--port', '8765'], cwd: path.join(__dirname, '..') };
}

function startPython() {
  const { cmd, args, cwd } = pythonCmd();
  const env = {
    ...process.env,
    WGB_CDP_PORT: CDP_PORT,
    WGB_ATTACH_ONLY: '1',       // 关键：让 Python 附着到本窗口，而不是自己启动 Chrome
    PYTHONIOENCODING: 'utf-8',
    PYTHONUNBUFFERED: '1',
  };
  console.log('[py]', cmd, args.join(' '));
  pyProc = spawn(cmd, args, { cwd, env, stdio: ['ignore', 'pipe', 'pipe'] });
  pyProc.stdout.on('data', (d) => process.stdout.write('[py] ' + d.toString()));
  pyProc.stderr.on('data', (d) => process.stderr.write('[py!] ' + d.toString()));
  pyProc.on('exit', (code) => {
    console.log('[py] 退出码', code);
    pyProc = null;
  });
}

function stopPython() {
  if (pyProc) {
    try { pyProc.kill(); } catch (_) {}
    pyProc = null;
  }
}

function waitServer(retries = 40) {
  return new Promise((resolve) => {
    let n = 0;
    const tick = () => {
      n += 1;
      http.get('http://127.0.0.1:8765/api/status', (res) => {
        res.resume();
        resolve(true);
      }).on('error', () => {
        if (n >= retries) return resolve(false);
        setTimeout(tick, 500);
      });
    };
    tick();
  });
}

// ---------- 窗口 ----------
function createGameWindow() {
  gameWin = new BrowserWindow({
    width: 1280,
    height: 860,
    title: '斗罗大陆 H5 · 加速版',
    backgroundColor: '#0f1115',
    webPreferences: {
      partition: 'persist:game',       // 独立登录态，持久保存
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  // 新窗口（游戏内链接）用系统浏览器打开，避免弹一堆 Electron 窗口
  gameWin.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });
  gameWin.loadURL(GAME_URL);
  gameWin.on('closed', () => { gameWin = null; });
}

async function createConsoleWindow() {
  await waitServer();
  consoleWin = new BrowserWindow({
    width: 1120,
    height: 820,
    title: '控制台',
    webPreferences: { partition: 'persist:console', contextIsolation: true, nodeIntegration: false },
  });
  consoleWin.loadURL(CONSOLE_URL);
  consoleWin.on('closed', () => { consoleWin = null; });
}

function buildMenu() {
  const template = [
    {
      label: '游戏',
      submenu: [
        { label: '重新加载', accelerator: 'CmdOrCtrl+R', click: () => gameWin && gameWin.reload() },
        { label: '打开游戏窗口', click: () => { if (!gameWin) createGameWindow(); else gameWin.focus(); } },
        { label: '打开控制台', click: () => { if (!consoleWin) createConsoleWindow(); else consoleWin.focus(); } },
        { type: 'separator' },
        { label: '退出', role: 'quit' },
      ],
    },
    {
      label: '调试',
      submenu: [
        { label: '开发者工具（游戏）', accelerator: 'F12', click: () => gameWin && gameWin.webContents.openDevTools({ mode: 'detach' }) },
        { label: '开发者工具（控制台）', click: () => consoleWin && consoleWin.webContents.openDevTools({ mode: 'detach' }) },
        { label: '显示 CDP 端口', click: () => dialog.showMessageBox({ message: `CDP 端口：${CDP_PORT}`, detail: `Python 通过该端口控制游戏窗口\nhttp://127.0.0.1:${CDP_PORT}/json/list` }) },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// ---------- 启动 ----------
app.whenReady().then(async () => {
  buildMenu();
  createGameWindow();
  startPython();
  createConsoleWindow();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createGameWindow();
  });
});

app.on('window-all-closed', () => {
  stopPython();
  app.quit();
});

app.on('before-quit', () => stopPython());
