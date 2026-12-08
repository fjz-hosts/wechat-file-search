/**
 * 自动更新：每次启动 2 秒后检查一次，之后每 4 小时一次；发现新版自动下载，
 * 下载完提示「立即重启安装」。
 *
 * 安装包托管在 GitHub Releases，国内直连不稳定，因此按顺序尝试多个
 * GitHub 加速镜像，任何一个可用即可。
 *
 * 但镜像并不可信：latest.yml 与安装包可能来自同一台被劫持的镜像。所以这里
 * 不直接相信 electron-updater 的校验，而是：
 *   1. 自己拉 latest.yml + latest.yml.sig，用内置 Ed25519 公钥验签；
 *   2. 只下载与已验签清单版本一致的包；
 *   3. 下载完成后核对安装包 sha512，安装前再核对一次。
 * 验不过就换源；所有源都验不过，本次不更新，绝不放行。
 */
'use strict'

const { app, dialog } = require('electron')
const { autoUpdater } = require('electron-updater')
const verify = require('./update-verify')

const CHECK_INTERVAL_MS = 4 * 60 * 60 * 1000
const STARTUP_DELAY_MS = 2000

const REPO = 'fjz-hosts/wechat-file-search'
const GH = `https://github.com/${REPO}/releases/latest/download/`
const UPDATE_FEEDS = [
  // 实测国内可用且较快的源放前面；gh-proxy.com 经常“能连上但几乎不走流量”，放最后兜底
  `https://gh-proxy.org/${GH}`,
  `https://ghproxy.imciel.com/${GH}`,
  `https://ghfast.top/${GH}`,
  `https://hk.gh-proxy.com/${GH}`,
  `https://gh.monlor.com/${GH}`,
  GH,
  `https://gh-proxy.com/${GH}`,
]

class UpdateManager {
  constructor(deps) {
    this.deps = deps
    this.timer = null
    this.manual = false
    this.feedIndex = 0
    this.switching = false
    this.prompted = false
    this.manifest = null
    this.installerFile = ''
    this.state = {
      status: 'idle',
      version: null,
      percent: 0,
      transferred: 0,
      total: 0,
      message: '',
      at: null,
    }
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
    // 更新包默认会下到 %LOCALAPPDATA%\ChatSeek-updater（C 盘），改成安装目录下的
    // data\update-cache，避免系统盘被几百 MB 的安装包占满。
    try {
      if (this.deps.cacheDir) {
        Object.defineProperty(autoUpdater.app, 'baseCachePath', {
          value: this.deps.cacheDir,
          configurable: true,
        })
        this.deps.log(`[更新] 下载缓存目录：${this.deps.cacheDir}`)
      }
    } catch {
      /* 改不了就按 electron-updater 默认走 */
    }
    // 关闭自动下载：先验签、确认版本一致，再手动触发下载（见 update-available）
    autoUpdater.autoDownload = false
    // 有新版自动下载，下载完成后提示重启；退出程序时也会静默安装
    autoUpdater.autoInstallOnAppQuit = true
    // 安装完成后自动启动新版本（静默安装不会留下向导）
    try {
      autoUpdater.autoRunAppAfterInstall = true
    } catch {
      /* 旧版本 electron-updater 没有这个开关 */
    }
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
      const expected = this.manifest?.version || ''
      if (expected && version !== expected) {
        // 镜像给的版本和已验签清单对不上：宁可这次不更新，也不装来路不明的包
        const message = `更新源版本不一致（清单 v${expected}，实际 v${version}），已拒绝`
        this.deps.log(`[更新] ${message}`)
        this.setState({ status: 'error', message })
        this._nextFeed()
        return
      }
      this.prompted = false
      this.setState({ status: 'available', version, percent: 0, transferred: 0, total: 0, message: `发现新版本 v${version}` })
      this._progress(0.01)
      this._lastLoggedPercent = -10
      this.deps.log(`[更新] 发现新版本 v${version}，开始后台下载（无弹窗）`)
      autoUpdater.downloadUpdate().catch((error) => {
        this.deps.log(`[更新] 下载失败：${error?.message || error}`)
        this.setState({ status: 'error', message: `下载失败：${error?.message || error}` })
      })
    })

    autoUpdater.on('update-not-available', () => {
      this.setState({ status: 'none', message: '已经是最新版本', percent: 0 })
      this._progress(-1)
      // 没有新版本时保持安静：只在设置页显示状态，不弹任何窗口
      this.manual = false
    })

    autoUpdater.on('download-progress', (progress) => {
      const pct = Math.max(0, Math.min(100, Math.round(progress?.percent || 0)))
      const mb = ((progress?.transferred || 0) / 1048576).toFixed(1)
      this.setState({
        status: 'downloading',
        percent: pct,
        transferred: Number(progress?.transferred) || 0,
        total: Number(progress?.total) || 0,
        message: `正在下载 ${pct}%`,
      })
      this._progress(Math.max(0.01, pct / 100))
      if (this._lastLoggedPercent === undefined || pct - this._lastLoggedPercent >= 10) {
        this._lastLoggedPercent = pct
        this.deps.log(`[更新] 下载进度 ${pct}%（${mb} MB）`)
      }
    })

    autoUpdater.on('update-downloaded', (info) => {
      this._progress(-1)
      this._title(null)
      // 下载完成后必须再对一次 sha512：镜像可以换掉安装包，但换不掉签名
      this.installerFile = verify.locateInstaller(app, info, this.deps.cacheDir)
      const checked = verify.verifyInstaller(this.installerFile, this.manifest)
      if (!checked.ok) {
        this.deps.log(`[更新] ${checked.reason}`)
        try {
          if (this.installerFile) require('fs').unlinkSync(this.installerFile)
        } catch {
          /* 删不掉也不影响：install() 里还有一次校验 */
        }
        this.setState({ status: 'error', message: checked.reason || '安装包校验失败，已阻止更新' })
        if (this.manual) {
          this.manual = false
          this._dialog({
            type: 'error',
            title: '更新校验未通过',
            message: '已阻止安装这次更新',
            detail: `${checked.reason || '安装包与签名清单不一致'}。\n\n这不影响当前版本使用；可以稍后重试，或到设置里手动下载安装包。`,
            buttons: ['好'],
            noLink: true,
          })
        }
        return
      }
      this.setState({
        status: 'downloaded',
        version: info?.version || this.state.version,
        percent: 100,
        message: `新版本 v${info?.version || ''} 已下载，重启后生效`,
      })
      // 整个更新过程只在这里弹一次对话框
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
      return { ok: false, message: '开发模式下不检查更新' }
    }
    if (this.state.status === 'downloading' || this.state.status === 'available') {
      this.manual = false
      return {
        ok: true,
        status: 'downloading',
        message: `正在后台下载${this.state.version ? ` v${this.state.version}` : '更新'}：${this.state.percent || 0}%`,
      }
    }
    if (this.state.status === 'downloaded') {
      this.manual = false
      return { ok: true, status: 'downloaded', message: '更新已下载完成，等待重启安装' }
    }
    try {
      this.setState({ status: 'checking', message: '正在检查更新…' })
      await this._checkWithFallback(0)
      return { ok: true, status: this.state.status, message: this.state.message }
    } catch (error) {
      this.deps.log(`[更新] checkForUpdates 失败：${error?.message || error}`)
      return { ok: false, message: `检查更新失败：${error?.message || error}` }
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
    this.deps.log(`[更新] 使用更新源 ${index + 1}/${UPDATE_FEEDS.length}：${feed}`)
    // 先自己取 latest.yml 并验签；验不过的源直接跳过，不交给 electron-updater
    const verified = await verify.loadManifest(feed)
    if (!verified.ok) {
      this.deps.log(`[更新] 该源未通过校验：${verified.reason || '未知原因'}，换下一个`)
      return this._checkWithFallback(index + 1)
    }
    if (verified.skipped) {
      this.deps.log('[更新] 警告：没有配置公钥，本次跳过了签名校验（仅开发构建应出现）')
    }
    this.manifest = verified.manifest
    this.switching = index < UPDATE_FEEDS.length - 1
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

  _nextFeed() {
    const next = this.feedIndex + 1
    if (next >= UPDATE_FEEDS.length) return
    this._checkWithFallback(next).catch((error) => {
      this.deps.log(`[更新] 换源失败：${error?.message || error}`)
    })
  }

  install() {
    if (this._installing) return
    // 最后一道闸：真正调用安装程序前再校验一次
    const checked = verify.verifyInstaller(this.installerFile, this.manifest)
    if (!checked.ok) {
      this.deps.log(`[更新] 安装前校验失败：${checked.reason}`)
      this.setState({ status: 'error', message: checked.reason || '安装包校验失败' })
      this._dialog({
        type: 'error',
        title: '更新校验未通过',
        message: '已阻止安装',
        detail: `${checked.reason || '安装包与签名清单不一致'}`,
        buttons: ['好'],
        noLink: true,
      })
      return
    }
    this._installing = true
    try {
      this.deps.beforeInstall()
    } catch {
      /* 清理失败也继续安装 */
    }
    // 关键：isSilent=true + isForceRunAfter=true。
    // electron-updater 会以 `/S --updated --force-run` 调起 NSIS，
    // 沿用上次安装目录与设置，不显示任何安装向导。
    this.deps.log('[更新] 静默安装并重启（/S --updated --force-run）')
    setImmediate(() => autoUpdater.quitAndInstall(true, true))
  }

  dispose() {
    if (this.timer) clearInterval(this.timer)
    this.timer = null
  }

  _promptInstall(info) {
    // 整个下载周期只弹一次：用户点「稍后」后不再重复打扰，
    // 下次退出程序时由 autoInstallOnAppQuit 静默安装。
    if (this.prompted) return
    this.prompted = true
    const version = info?.version || this.state.version || ''
    const options = {
      type: 'info',
      title: '更新已下载完成',
      message: `ChatSeek v${version} 已准备好`,
      detail:
        '整个更新已在后台完成，现在只差重启这一步。\n本地索引、设置与登录状态都不会丢失。\n\n' +
        '选择「稍后」也不会再打扰你：下次退出程序时会静默安装，下次打开就是新版本。',
      buttons: ['立即重启并完成更新', '稍后'],
      defaultId: 0,
      cancelId: 1,
      noLink: true,
    }
    const win = this.deps.getWindow()
    const show = win ? dialog.showMessageBox(win, options) : dialog.showMessageBox(options)
    show
      .then((result) => {
        if (result.response === 0) this.install()
      })
      .catch(() => {})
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
