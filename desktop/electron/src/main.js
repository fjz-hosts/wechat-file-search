/**
 * ChatSeek · 桌面端主进程。
 *
 * Electron 只做壳：窗口、启动/关闭本机后端、选择目录、检查更新。
 * 真正的业务是本机 HTTP 服务（resources/backend/ChatSeek.exe），
 * 窗口加载 http://127.0.0.1:<port>，全程只绑 127.0.0.1。
 */
'use strict'

const { app, BrowserWindow, Menu, dialog, ipcMain, screen, shell } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const { Backend } = require('./backend')
const { CloudService } = require('./cloud')
const { apiBase } = require('./api-config')
const { UpdateManager } = require('./updater')

// appId 保持不变，安装包 GUID 才能沿用上次安装位置，静默更新不重新问目录
const APP_ID = 'com.fjz.weseek'
const APP_NAME = 'ChatSeek'
const ROOT_DIR = path.resolve(__dirname, '..', '..', '..')

app.setAppUserModelId(APP_ID)
app.setName(APP_NAME)
// 桌面端日志 / 更新缓存放 %APPDATA%\ChatSeek；业务索引放 %APPDATA%\ChatSeek\data（开发时放仓库 data）
const userDataDir = process.env.WXS_DESKTOP_USERDATA || path.join(app.getPath('appData'), APP_NAME)
// 旧版叫 WeSeek / 微信附件检索：首次启动时把旧目录整体搬过来，索引、设置、登录状态都不丢
try {
  const appData = app.getPath('appData')
  for (const legacyName of ['WeSeek', '微信附件检索']) {
    const legacy = path.join(appData, legacyName)
    if (!fs.existsSync(userDataDir) && fs.existsSync(legacy)) {
      fs.renameSync(legacy, userDataDir)
      break
    }
  }
} catch {
  /* 迁移失败就按全新安装继续，不影响启动 */
}
app.setPath('userData', userDataDir)

const LOG_DIR = path.join(userDataDir, 'logs')
const LOG_FILE = path.join(LOG_DIR, 'desktop.log')
const STATE_FILE = path.join(userDataDir, 'window.json')
// 索引与缓存：安装版放 %APPDATA%\ChatSeek\data（升级、卸载都不影响），
// 开发时放仓库 data/，便于随项目清理。
const BUSINESS_HOME = app.isPackaged ? path.join(userDataDir, 'data') : path.join(ROOT_DIR, 'data')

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
    registerIpc()
    boot()
  })

  app.on('window-all-closed', () => {
    app.quit()
  })

  app.on('before-quit', () => {
    quitting = true
    if (updater) updater.dispose()
    if (cloud) cloud.dispose()
    if (backend) backend.stop()
  })
}
