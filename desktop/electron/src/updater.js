/**
 * 自动更新：启动 5 秒后检查一次，之后每 4 小时一次；发现新版自动下载，
 * 下载完提示「立即重启安装」。
 *
 * 安装包托管在 GitHub Releases，国内直连不稳定，因此按顺序尝试多个
 * GitHub 加速镜像，任何一个可用即可；校验、签名仍由 electron-updater 完成。
 */
'use strict'

const { app, dialog } = require('electron')
const { autoUpdater } = require('electron-updater')

const CHECK_INTERVAL_MS = 4 * 60 * 60 * 1000
const STARTUP_DELAY_MS = 5000

const REPO = 'fjz-hosts/wechat-file-search'
const GH = `https://github.com/${REPO}/releases/latest/download/`
const UPDATE_FEEDS = [
  `https://gh.monlor.com/${GH}`,
  `https://gh-proxy.com/${GH}`,
  `https://hk.gh-proxy.com/${GH}`,
  `https://ghfile.geekertao.top/${GH}`,
  GH,
]

class UpdateManager {
  constructor(deps) {
    this.deps = deps
    this.timer = null
    this.manual = false
    this.feedIndex = 0
    this.switching = false
    this.state = { status: 'idle', version: null, percent: 0, message: '', at: null }
  }

  snapshot() {
    return { ...this.state }
  }

  setState(patch) {
    this.state = { ...this.state, ...patch, at: new Date().toISOString() }
    try {
      this.deps.onState(this.snapshot())
    } catch {
      /* 窗口可能已关闭 */
    }
  }

  init() {
    autoUpdater.autoDownload = true
    autoUpdater.autoInstallOnAppQuit = true
    autoUpdater.allowPrerelease = false
    autoUpdater.disableWebInstaller = true
    // 镜像对分段下载支持不稳定，统一走单连接整包下载
    autoUpdater.disableDifferentialDownload = true

    autoUpdater.logger = {
      info: (msg) => this.deps.log(`[更新] ${msg}`),
      warn: (msg) => this.deps.log(`[更新警告] ${msg}`),
      error: (msg) => this.deps.log(`[更新错误] ${msg}`),
      debug: () => {},
    }

    autoUpdater.on('checking-for-update', () => {
      this.setState({ status: 'checking', message: '正在检查更新…', percent: 0 })
    })

    autoUpdater.on('update-available', (info) => {
      const version = info?.version || ''
      this.setState({ status: 'available', version, percent: 0, message: `发现新版本 v${version}` })
      this._progress(0.01)
      this._lastLoggedPercent = -10
      if (this.manual) {
        this.manual = false
        this._dialog({
          type: 'info',
          title: '发现新版本',
          message: `发现新版本 v${version}，正在后台下载`,
          detail: '下载过程会显示在任务栏图标上；期间可以照常使用，完成后会提示重启安装。',
          buttons: ['好，后台下载'],
          noLink: true,
        })
      }
    })

    autoUpdater.on('update-not-available', () => {
      this.setState({ status: 'none', message: '已经是最新版本', percent: 0 })
      if (this.manual) {
        this.manual = false
        this._dialog({
          type: 'info',
          title: '检查更新',
          message: `已经是最新版本 v${app.getVersion()}`,
          buttons: ['好'],
          noLink: true,
        })
      }
    })

    autoUpdater.on('download-progress', (progress) => {
      const pct = Math.max(0, Math.min(100, Math.round(progress?.percent || 0)))
      const mb = ((progress?.transferred || 0) / 1048576).toFixed(1)
      this.setState({ status: 'downloading', percent: pct, message: `正在下载 ${pct}%` })
      this._progress(Math.max(0.01, pct / 100))
      this._title(`微信附件检索 · 正在下载更新 ${pct}%`)
      if (this._lastLoggedPercent === undefined || pct - this._lastLoggedPercent >= 10) {
        this._lastLoggedPercent = pct
        this.deps.log(`[更新] 下载进度 ${pct}%（${mb} MB）`)
      }
    })

    autoUpdater.on('update-downloaded', (info) => {
      this._progress(-1)
      this._title(null)
      this.setState({
        status: 'downloaded',
        version: info?.version || this.state.version,
        percent: 100,
        message: `新版本 v${info?.version || ''} 已下载，重启后生效`,
      })
      this._promptInstall(info)
    })

    autoUpdater.on('error', (error) => {
      const message = String(error?.message || error || '未知错误')
      this.deps.log(`[更新] 失败：${message}`)
      this._progress(-1)
      this._title(null)
      if (this.switching) return
      this.setState({ status: 'error', message })
      if (this.manual) {
        this.manual = false
        this._dialog({
          type: 'error',
          title: '检查更新失败',
          message: '暂时连不上更新服务器',
          detail: `${message}\n\n不影响正常使用；稍后可在「设置 → 检查更新」重试。`,
          buttons: ['好'],
          noLink: true,
        })
      }
    })

    setTimeout(() => this.check({ manual: false }), STARTUP_DELAY_MS)
    this.timer = setInterval(() => this.check({ manual: false }), CHECK_INTERVAL_MS)
  }

  async check({ manual = false } = {}) {
    this.manual = manual
    if (!app.isPackaged) {
      this.manual = false
      if (manual) {
        this._dialog({
          type: 'info',
          title: '检查更新',
          message: '开发模式下不检查更新',
          detail: '安装后的正式版本会在每次启动时自动检查。',
          buttons: ['好'],
          noLink: true,
        })
      }
      return
    }
    if (this.state.status === 'downloading') {
      this.manual = false
      if (manual) {
        this._dialog({
          type: 'info',
          title: '正在下载更新',
          message: `新版本 v${this.state.version || ''} 正在下载：${this.state.percent}%`,
          detail: '下载会显示在任务栏图标上，完成后会提示重启安装。',
          buttons: ['好'],
          noLink: true,
        })
      }
      return
    }
    if (this.state.status === 'downloaded') {
      this.manual = false
      if (manual) this._promptInstall({ version: this.state.version })
      return
    }
    try {
      this.setState({ status: 'checking', message: '正在检查更新…' })
      await this._checkWithFallback(0)
    } catch (error) {
      this.deps.log(`[更新] checkForUpdates 失败：${error?.message || error}`)
    }
  }

  _progress(value) {
    try {
      const win = this.deps.getWindow()
      if (!win || win.isDestroyed()) return
      win.setProgressBar(value)
    } catch {
      /* 忽略 */
    }
  }

  _title(text) {
    try {
      const win = this.deps.getWindow()
      if (!win || win.isDestroyed()) return
      if (!this._baseTitle) this._baseTitle = win.getTitle()
      win.setTitle(text === null ? this._baseTitle : text)
    } catch {
      /* 忽略 */
    }
  }

  async _checkWithFallback(index) {
    if (index >= UPDATE_FEEDS.length) throw new Error('所有更新源都不可用')
    const feed = UPDATE_FEEDS[index]
    this.feedIndex = index
    this.switching = index < UPDATE_FEEDS.length - 1
    this.deps.log(`[更新] 使用更新源 ${index + 1}/${UPDATE_FEEDS.length}：${feed}`)
    try {
      autoUpdater.setFeedURL({ provider: 'generic', url: feed, useMultipleRangeRequest: false })
      await autoUpdater.checkForUpdates()
      this.switching = false
    } catch (error) {
      if (!this.switching) {
        this.switching = false
        throw error
      }
      this.deps.log(`[更新] 该源不可用，换下一个：${error?.message || error}`)
      return this._checkWithFallback(index + 1)
    }
  }

  install() {
    try {
      this.deps.beforeInstall()
    } catch {
      /* 清理失败也继续安装 */
    }
    setImmediate(() => autoUpdater.quitAndInstall(true, true))
  }

  dispose() {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  }

  _promptInstall(info) {
    const version = info?.version || this.state.version || ''
    const options = {
      type: 'info',
      title: '发现新版本',
      message: `微信附件检索 v${version} 已下载完成`,
      detail: '重启程序即可完成更新，本地索引与设置不会丢失。选择「稍后」会在下次退出时自动安装。',
      buttons: ['立即重启安装', '稍后'],
      defaultId: 0,
      cancelId: 1,
      noLink: true,
    }
    const win = this.deps.getWindow()
    const show = win ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options)
    show.then((result) => {
      if (result.response === 0) this.install()
    }).catch(() => {})
  }

  _dialog(options) {
    const win = this.deps.getWindow()
    try {
      return win ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options)
    } catch {
      return Promise.resolve()
    }
  }
}

module.exports = { UpdateManager }
