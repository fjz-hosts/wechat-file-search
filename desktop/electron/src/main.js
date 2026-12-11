/**
 * ChatSeek · 桌面端主进程。
 *
 * Electron 只做壳：窗口、启动/关闭本机后端、选择目录、检查更新。
 * 真正的业务是本机 HTTP 服务（resources/backend/ChatSeek.exe），
 * 窗口加载 http://127.0.0.1:<port>，全程只绑 127.0.0.1。
 */
'use strict'

const { app, BrowserWindow, Menu, dialog, ipcMain, screen, shell, globalShortcut, Tray, nativeImage } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const { Backend } = require('./backend')
const { CloudService } = require('./cloud')
const { apiBase } = require('./api-config')
const { UpdateManager } = require('./updater')
const { repairShortcuts } = require('./shortcut-repair')

// appId 保持不变，安装包 GUID 才能沿用上次安装位置，静默更新不重新问目录
const APP_ID = 'com.fjz.weseek'
const APP_NAME = 'ChatSeek'
const ROOT_DIR = path.resolve(__dirname, '..', '..', '..')

app.setAppUserModelId(APP_ID)
app.setName(APP_NAME)

// 所有本地数据都放「用户选定的安装目录」下，不再默认写系统盘 C:。
// 安装版：<安装目录>\data（例如 D:\ChatSeek\data）
//   ├─ index.db / config.json / outbox / media / cache  ← 业务数据
//   ├─ desktop\  ← Electron 的 localStorage、缓存、登录态
//   ├─ logs\     ← desktop.log / server.log
//   └─ update-cache\ ← 自动更新下载的安装包
// 开发时仍放仓库 data/。
const INSTALL_DIR = app.isPackaged ? path.dirname(process.resourcesPath) : ROOT_DIR
const DATA_ROOT = process.env.WXS_DATA_ROOT || path.join(INSTALL_DIR, 'data')
const userDataDir = process.env.WXS_DESKTOP_USERDATA || path.join(DATA_ROOT, 'desktop')

function copyDirContents(from, to) {  fs.mkdirSync(to, { recursive: true })
  let entries = []
  try {
    entries = fs.readdirSync(from, { withFileTypes: true })
  } catch {
    return
  }
  for (const entry of entries) {
    const source = path.join(from, entry.name)
    const target = path.join(to, entry.name)
    if (fs.existsSync(target)) continue
    try {
      fs.renameSync(source, target)
    } catch {
      // 跨盘符时 rename 会失败，退回复制后删除
      try {
        fs.cpSync(source, target, { recursive: true, force: false, errorOnExist: false })
        fs.rmSync(source, { recursive: true, force: true })
      } catch {
        /* 占用中的文件先留在原地，下次启动再搬 */
      }
    }
  }
}

// 安装器升级时会先把 data 挪到同级目录（<安装目录>-data），避免旧卸载器
// RMDir /r $INSTDIR 把用户数据一起删掉；这里负责把它合并回来，也能兜住中断的升级。
const SIBLING_DATA = `${INSTALL_DIR}-data`
function restoreSiblingData() {
  for (const candidate of [SIBLING_DATA, `${SIBLING_DATA}-legacy`]) {
    if (!fs.existsSync(candidate)) continue
    if (!fs.existsSync(DATA_ROOT)) {
      try {
        fs.renameSync(candidate, DATA_ROOT)
        continue
      } catch {
        /* 跨盘或占用时退回复制 */
      }
    }
    copyDirContents(candidate, DATA_ROOT)
    try {
      fs.rmSync(candidate, { recursive: true, force: true })
    } catch {
      /* 下次再合并 */
    }
  }
}

// 旧版本把数据放在 %APPDATA%\ChatSeek（以及更早的 WeSeek / 微信附件检索）：
// 首次启动整体搬到安装目录，C 盘不再保留第二份。
function migrateLegacyHome() {
  const marker = path.join(DATA_ROOT, '.home-migrated')
  if (fs.existsSync(marker)) return
  const legacyRoots = []
  try {
    const appData = app.getPath('appData')
    for (const name of ['ChatSeek', 'WeSeek', '微信附件检索']) {
      legacyRoots.push(path.join(appData, name))
    }
  } catch {
    return
  }
  for (const legacyRoot of legacyRoots) {
    if (!fs.existsSync(legacyRoot)) continue
    if (path.resolve(legacyRoot).toLowerCase() === path.resolve(DATA_ROOT).toLowerCase()) continue
    try {
      const business = path.join(legacyRoot, 'data')
      if (fs.existsSync(business)) copyDirContents(business, DATA_ROOT)
      const legacyLogs = path.join(legacyRoot, 'logs')
      if (fs.existsSync(legacyLogs)) copyDirContents(legacyLogs, LOG_DIR)
      // 其余是 Electron 自己的状态：登录态、localStorage、窗口位置
      copyDirContents(legacyRoot, userDataDir)
      fs.rmSync(legacyRoot, { recursive: true, force: true })
      try {
        fs.writeFileSync(marker, legacyRoot, 'utf8')
      } catch {
        /* 标记写不了也不影响使用 */
      }
    } catch {
      /* 迁移失败就按现有数据继续，不影响启动 */
    }
    break
  }
}

const LOG_DIR = path.join(DATA_ROOT, 'logs')
const LOG_FILE = path.join(LOG_DIR, 'desktop.log')
const STATE_FILE = path.join(userDataDir, 'window.json')
const UPDATE_CACHE_DIR = path.join(DATA_ROOT, 'update-cache')
// 索引与缓存：安装版放 <安装目录>\data（升级、卸载都不影响），
// 开发时放仓库 data/，便于随项目清理。
const BUSINESS_HOME = DATA_ROOT

restoreSiblingData()
migrateLegacyHome()
app.setPath('userData', userDataDir)
try {
  fs.mkdirSync(userDataDir, { recursive: true })
} catch {
  /* 目录不可写时 Electron 会自行报错 */
}

function prepareLog() {
  try {
    fs.mkdirSync(LOG_DIR, { recursive: true })
    const stat = fs.statSync(LOG_FILE, { throwIfNoEntry: false })
    if (stat && stat.size > 5 * 1024 * 1024) fs.truncateSync(LOG_FILE, 0)
  } catch {
    /* 日志不可用不影响启动 */
  }
}

function log(...args) {
  const line = `[${new Date().toISOString()}] ${args.join(' ')}`
  try {
    fs.appendFileSync(LOG_FILE, `${line}\n`, 'utf8')
  } catch {
    /* ignore */
  }
  if (!app.isPackaged) console.log(line)
}

prepareLog()

let mainWindow = null
let authWindow = null
let splashWindow = null
let backend = null
let updater = null
let cloud = null
let quitting = false
let backendReady = false
let tray = null
let quickHotkey = ''

function loadWindowState() {
  let saved = null
  try {
    saved = JSON.parse(fs.readFileSync(STATE_FILE, 'utf8'))
  } catch {
    saved = null
  }
  const { workArea } = screen.getPrimaryDisplay()
  const width = Math.min(Math.max(1024, Number(saved?.width) || 1360), workArea.width - 40)
  const height = Math.min(Math.max(680, Number(saved?.height) || 880), workArea.height - 40)
  let x = Number(saved?.x)
  let y = Number(saved?.y)
  if (!Number.isFinite(x) || !Number.isFinite(y)) {
    x = workArea.x + Math.round((workArea.width - width) / 2)
    y = workArea.y + Math.round((workArea.height - height) / 2)
  }
  x = Math.min(Math.max(x, workArea.x), workArea.x + workArea.width - width)
  y = Math.min(Math.max(y, workArea.y), workArea.y + workArea.height - height)
  return { width, height, x, y }
}

function saveWindowState() {
  if (!mainWindow || mainWindow.isDestroyed()) return
  try {
    const bounds = mainWindow.getNormalBounds()
    fs.writeFileSync(STATE_FILE, JSON.stringify(bounds), 'utf8')
  } catch {
    /* ignore */
  }
}

function iconPath() {
  const candidates = [
    path.join(process.resourcesPath || '', 'icon.ico'),
    path.join(__dirname, '..', 'build', 'icon.ico'),
  ]
  return candidates.find((item) => item && fs.existsSync(item)) || undefined
}

// 全局速查：Alt+Space 唤起主窗口并聚焦搜索框
function showQuickSearch() {
  if (!mainWindow || mainWindow.isDestroyed()) return
  if (mainWindow.isMinimized()) mainWindow.restore()
  mainWindow.show()
  mainWindow.focus()
  mainWindow.webContents.send('quick:search')
}

function registerQuickSearch() {
  // Alt+Space 在中文 Windows 上可能被系统窗口菜单占用，失败就退到 Ctrl+Shift+Space
  for (const accel of ['Alt+Space', 'Control+Shift+Space']) {
    try {
      if (globalShortcut.register(accel, showQuickSearch)) {
        quickHotkey = accel
        log(`全局速查快捷键：${quickHotkey}`)
        return
      }
    } catch (error) {
      log(`注册全局速查失败（${accel}）：${error.message}`)
    }
  }
  quickHotkey = ''
  log('全局速查快捷键注册失败（可能被其他程序占用）')
}

function createTray() {
  if (tray) return
  const icon = iconPath()
  if (!icon) return
  try {
    tray = new Tray(nativeImage.createFromPath(icon))
    tray.setToolTip(`${APP_NAME} · 聊天附件检索`)
    const menu = Menu.buildFromTemplate([
      { label: '打开 ChatSeek', click: () => openMain().catch(() => {}) },
      { label: `查文件（${quickHotkey || '快捷键未注册'}）`, click: showQuickSearch },
      { type: 'separator' },
      { label: '退出', click: () => app.quit() },
    ])
    tray.setContextMenu(menu)
    tray.on('double-click', () => openMain().catch(() => {}))
  } catch (error) {
    log(`托盘创建失败：${error.message}`)
  }
}

function createSplash() {
  splashWindow = new BrowserWindow({
    width: 420,
    height: 300,
    frame: false,
    resizable: false,
    show: false,
    transparent: false,
    backgroundColor: '#f2f7f4',
    icon: iconPath(),
    webPreferences: { contextIsolation: true, nodeIntegration: false },
  })
  splashWindow.loadFile(path.join(__dirname, 'splash.html'))
  splashWindow.once('ready-to-show', () => splashWindow && splashWindow.show())
}

function createWindow() {
  const state = loadWindowState()
  mainWindow = new BrowserWindow({
    width: state.width,
    height: state.height,
    x: state.x,
    y: state.y,
    minWidth: 1024,
    minHeight: 680,
    show: false,
    title: APP_NAME,
    backgroundColor: '#f3f6f4',
    icon: iconPath(),
    autoHideMenuBar: true,
    titleBarStyle: 'default',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  })

  Menu.setApplicationMenu(null)

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:/i.test(url)) shell.openExternal(url)
    return { action: 'deny' }
  })
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const target = backend ? backend.url : ''
    if (target && url.startsWith(target)) return
    event.preventDefault()
    if (/^https?:/i.test(url)) shell.openExternal(url)
  })

  mainWindow.on('close', saveWindowState)
  mainWindow.once('ready-to-show', () => {
    mainWindow.show()
    if (splashWindow && !splashWindow.isDestroyed()) {
      setTimeout(() => {
        if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close()
        splashWindow = null
      }, 260)
    }
  })
}

function createAuthWindow() {
  if (authWindow && !authWindow.isDestroyed()) {
    authWindow.focus()
    return
  }
  authWindow = new BrowserWindow({
    width: 900,
    height: 600,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    show: false,
    title: `${APP_NAME} · 登录`,
    backgroundColor: '#f4f7f5',
    icon: iconPath(),
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      spellcheck: false,
    },
  })
  Menu.setApplicationMenu(null)
  authWindow.loadFile(path.join(__dirname, 'auth.html'))
  authWindow.once('ready-to-show', () => {
    if (authWindow && !authWindow.isDestroyed()) authWindow.show()
    if (splashWindow && !splashWindow.isDestroyed()) {
      splashWindow.close()
      splashWindow = null
    }
  })
  authWindow.on('closed', () => {
    authWindow = null
  })
}

async function openMain() {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.show()
    mainWindow.focus()
    return
  }
  createWindow()
  await mainWindow.loadURL(backend.windowUrl)
  log(`界面已加载 ${backend.url}`)
  if (authWindow && !authWindow.isDestroyed()) {
    authWindow.close()
    authWindow = null
  }
  initUpdater()
}

function initUpdater() {
  if (updater || !mainWindow) return
  updater = new UpdateManager({
    cacheDir: UPDATE_CACHE_DIR,
    onState: (state) => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send('update:state', state)
      }
    },
    log: (message) => log(message),
    getWindow: () => mainWindow,
    beforeInstall: () => {
      if (backend) backend.stop()
    },
  })
  updater.init()
}

async function boot() {
  createSplash()
  backend = new Backend({
    isPackaged: app.isPackaged,
    appName: APP_NAME,
    rootDir: ROOT_DIR,
    version: app.getVersion(),
    homeDir: BUSINESS_HOME,
    onLog: (line) => log(line),
    onExit: (code) => {
      if (quitting) return
      log(`后端意外退出 code=${code}`)
      const parent = mainWindow && !mainWindow.isDestroyed()
        ? mainWindow
        : (authWindow && !authWindow.isDestroyed() ? authWindow : null)
      if (parent) {
        dialog.showMessageBox(parent, {
          type: 'error',
          title: '本机服务已停止',
          message: '索引服务意外退出',
          detail: '可以重新启动程序；如果反复出现，请把日志目录里的 desktop.log 发给开发者。',
          buttons: ['退出', '打开日志目录'],
          noLink: true,
        }).then((result) => {
          if (result.response === 1) shell.openPath(LOG_DIR)
          app.quit()
        }).catch(() => app.quit())
      }
    },
  })

  try {
    await backend.start()
    backendReady = true
  } catch (error) {
    log(`启动后端失败：${error.message}`)
    if (splashWindow && !splashWindow.isDestroyed()) splashWindow.close()
    splashWindow = null
    const choice = await dialog.showMessageBox({
      type: 'error',
      title: '启动失败',
      message: '本机索引服务启动失败',
      detail: `${error.message}\n\n程序目录：${ROOT_DIR}\n日志目录：${LOG_DIR}`,
      buttons: ['退出', '打开日志目录'],
      noLink: true,
    })
    if (choice.response === 1) shell.openPath(LOG_DIR)
    app.quit()
    return
  }

  cloud = new CloudService({
    apiBase,
    dataDir: userDataDir,
    version: app.getVersion(),
    log: (line) => log(line),
  })
  try {
    await cloud.init()
  } catch (error) {
    log(`[账号] 初始化失败：${error.message}`)
  }

  // 强制登录：没有有效登录态就只显示登录/注册窗口，功能界面不加载
  if (cloud.status().loggedIn) {
    await openMain()
  } else {
    log('未登录：进入登录门禁')
    createAuthWindow()
  }
}

function registerIpc() {
  const handleCloud = (channel, fn) => {
    ipcMain.handle(channel, async (_event, payload) => {
      try {
        if (!cloud) throw new Error('数据后台未就绪')
        return { ok: true, ...(await fn(payload)) }
      } catch (error) {
        return { ok: false, message: error?.message || String(error) }
      }
    })
  }

  ipcMain.handle('dialog:chooseFolder', async () => {
    const result = await dialog.showOpenDialog(mainWindow, {
      title: '选择文件夹',
      properties: ['openDirectory', 'createDirectory'],
    })
    if (result.canceled || !result.filePaths.length) return null
    return result.filePaths[0]
  })

  ipcMain.handle('dialog:chooseFile', async (_event, options = {}) => {
    const filters = Array.isArray(options?.filters) && options.filters.length
      ? options.filters
      : [
          { name: '索引快照', extensions: ['gz', 'jsonl'] },
          { name: 'JSON', extensions: ['json'] },
          { name: '全部文件', extensions: ['*'] },
        ]
    const result = await dialog.showOpenDialog(mainWindow, {
      title: options?.title || '选择文件',
      properties: ['openFile'],
      filters,
    })
    if (result.canceled || !result.filePaths.length) return null
    return result.filePaths[0]
  })

  ipcMain.handle('shell:openPath', async (_event, target) => {
    if (typeof target !== 'string' || !target) return { ok: false }
    const error = await shell.openPath(target)
    return { ok: !error, message: error }
  })

  ipcMain.handle('app:version', () => app.getVersion())
  ipcMain.handle('app:quickSearchHotkey', () => quickHotkey)

  // 登录成功后由 auth.html 通知：关掉门禁窗，加载主界面
  ipcMain.on('auth:done', () => {
    openMain().catch((error) => log(`[账号] 打开主界面失败：${error.message}`))
  })

  ipcMain.handle('update:state', () => (updater ? updater.snapshot() : { status: 'idle', percent: 0 }))

  ipcMain.handle('update:check', async () => {
    if (!updater) return { status: 'idle', message: '更新模块未就绪' }
    const result = await updater.check({ manual: true })
    const state = updater.snapshot()
    const map = {
      checking: '正在检查更新…',
      available: `发现新版本 v${state.version}，正在后台下载`,
      downloading: `正在下载新版本 ${state.percent}%`,
      downloaded: `新版本 v${state.version} 已下载，重启后生效`,
      none: '已经是最新版本',
      error: '暂时连不上更新服务器，不影响使用',
    }
    return { ...state, ...result, message: map[state.status] || result?.message || state.message || '已检查' }
  })

  ipcMain.handle('cloud:status', () =>
    cloud
      ? cloud.status()
      : { configured: false, loggedIn: false, user: null, telemetryEnabled: false, apiBase: '' },
  )
  handleCloud('cloud:login', (payload) => cloud.login(payload?.account || '', payload?.password || ''))
  // 退出登录后立刻回到门禁，未登录不能用任何功能
  ipcMain.handle('cloud:logout', async () => {
    try {
      if (!cloud) throw new Error('数据后台未就绪')
      const status = cloud.logout()
      if (mainWindow && !mainWindow.isDestroyed()) mainWindow.close()
      createAuthWindow()
      return { ok: true, ...status }
    } catch (error) {
      return { ok: false, message: error?.message || String(error) }
    }
  })
  handleCloud('cloud:me', () => cloud.me())
  handleCloud('cloud:sendCode', (payload) => cloud.sendCode(payload?.purpose, payload?.email || ''))
  handleCloud('cloud:register', (payload) => cloud.register(payload || {}))
  handleCloud('cloud:resetPassword', (payload) => cloud.resetPassword(payload || {}))
  handleCloud('cloud:passwordChange', (payload) => cloud.changePassword(payload?.oldPassword || '', payload?.newPassword || ''))
  handleCloud('cloud:feedbackSubmit', (payload) => cloud.submitFeedback(payload || {}))
  handleCloud('cloud:feedbackList', async () => ({ items: await cloud.myFeedback() }))
  handleCloud('cloud:feedbackSeen', (payload) => cloud.markSeen(payload?.ids || []))
  handleCloud('cloud:telemetrySet', (payload) => cloud.setTelemetry(Boolean(payload?.enabled)))
  handleCloud('cloud:track', (payload) => {
    if (payload?.event) cloud.track(payload.event, payload.data || {})
    return {}
  })
  ipcMain.handle('cloud:openAdmin', async () => {
    if (!cloud?.configured) return { ok: false, message: '数据后台尚未配置' }
    await shell.openExternal(`${cloud.apiBase}/admin/`)
    return { ok: true }
  })
}

const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore()
      mainWindow.show()
      mainWindow.focus()
    }
  })

  app.whenReady().then(() => {
    // 上次升级若被打断，开始菜单链接可能仍指着旧路径，先修再启动
    try {
      repairShortcuts(log)
    } catch {
      /* 快捷方式修不了也不能挡住启动 */
    }
    registerIpc()
    registerQuickSearch()
    createTray()
    boot()
  })

  app.on('window-all-closed', () => {
    app.quit()
  })

  app.on('before-quit', () => {
    quitting = true
    globalShortcut.unregisterAll()
    if (updater) updater.dispose()
    if (cloud) cloud.dispose()
    if (backend) backend.stop()
  })
}
