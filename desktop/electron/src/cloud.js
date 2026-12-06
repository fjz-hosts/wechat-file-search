'use strict'

/**
 * 数据后台客户端：账号登录态（safeStorage 加密）、反馈、匿名统计。
 *
 * 只和配置的 API_BASE 通信，不做任何本地文件上传；原始索引、聊天记录始终留在本机。
 * 未配置 API_BASE 时所有方法都会返回「未配置」，本地功能不受影响。
 */

const fs = require('node:fs')
const path = require('node:path')
const { safeStorage } = require('electron')

const { Telemetry } = require('./telemetry')

class CloudService {
  constructor({ apiBase, dataDir, version, log }) {
    this.apiBase = String(apiBase || '').replace(/\/+$/, '')
    this.dataDir = dataDir
    this.version = version || ''
    this.log = log || (() => {})
    this.token = ''
    this.user = null
    this.telemetry = new Telemetry({ apiBase: this.apiBase, dataDir, version, log })
  }

  get configured() {
    return Boolean(this.apiBase)
  }

  _tokenFile() {
    return path.join(this.dataDir, 'auth.bin')
  }

  _userFile() {
    return path.join(this.dataDir, 'auth.user.json')
  }

  _loadUser() {
    try {
      return JSON.parse(fs.readFileSync(this._userFile(), 'utf8')) || null
    } catch {
      return null
    }
  }

  _saveUser(user) {
    try {
      if (!user) {
        fs.rmSync(this._userFile(), { force: true })
        return
      }
      fs.mkdirSync(this.dataDir, { recursive: true })
      fs.writeFileSync(this._userFile(), JSON.stringify(user), 'utf8')
    } catch (error) {
      this.log(`[账号] 保存账号信息失败：${error.message}`)
    }
  }

  // 网络暂时不可用时，用 JWT 里已签发的公开信息兜底，避免把老用户误踢回登录页
  _decodeTokenUser(token) {
    try {
      const payload = JSON.parse(Buffer.from(String(token).split('.')[1] || '', 'base64url').toString('utf8'))
      if (!payload || !payload.email) return null
      return { id: payload.sub, email: payload.email, role: payload.role || 'user', username: payload.email }
    } catch {
      return null
    }
  }

  _loadToken() {
    try {
      if (!this.configured || !safeStorage.isEncryptionAvailable()) return ''
      const buffer = fs.readFileSync(this._tokenFile())
      return safeStorage.decryptString(buffer)
    } catch {
      return ''
    }
  }

  _setToken(token) {
    this.token = token || ''
    try {
      if (!this.token) {
        fs.rmSync(this._tokenFile(), { force: true })
        return
      }
      if (safeStorage.isEncryptionAvailable()) {
        fs.mkdirSync(this.dataDir, { recursive: true })
        fs.writeFileSync(this._tokenFile(), safeStorage.encryptString(this.token))
      } else {
        this.log('[账号] 系统加密不可用，登录态只在本次运行内有效')
      }
    } catch (error) {
      this.log(`[账号] 保存登录态失败：${error.message}`)
    }
  }

  async request(pathname, { method = 'GET', body, auth = true } = {}) {
    if (!this.configured) throw new Error('数据后台尚未配置，请先在设置页了解说明')
    const headers = { 'Content-Type': 'application/json' }
    if (auth && this.token) headers.Authorization = `Bearer ${this.token}`
    let response
    try {
      response = await fetch(`${this.apiBase}${pathname}`, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: AbortSignal.timeout(20_000),
      })
    } catch {
      const error = new Error('连不上数据后台，请检查网络后重试；本地功能不受影响')
      error.code = 'NETWORK'
      throw error
    }
    let data = {}
    try {
      data = await response.json()
    } catch {
      data = {}
    }
    if (response.status === 401 && auth) {
      this._setToken('')
      this.user = null
      this._saveUser(null)
    }
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || data.message || `请求失败（${response.status}）`)
      error.status = response.status
      throw error
    }
    return data
  }

  async init() {
    this.token = this._loadToken()
    this.user = this._loadUser()
    if (this.token) {
      try {
        const data = await this.request('/api/auth/me')
        this.user = data.user || this._decodeTokenUser(this.token)
        this._saveUser(this.user)
        this.telemetry.setToken(this.token)
      } catch (error) {
        if (error.status === 401) {
          this.token = ''
          this.user = null
          this._saveUser(null)
          this.log(`[账号] 登录态已失效：${error.message}`)
        } else {
          // 网络超时 / 服务端暂时不可用时保留本地登录态，避免更新后误要求重新登录
          this.user = this.user || this._decodeTokenUser(this.token)
          this.log(`[账号] 暂时无法验证登录态，使用本机缓存：${error.message}`)
        }
      }
    }
    this.telemetry.start()
  }

  status() {
    return {
      configured: this.configured,
      loggedIn: Boolean(this.token && this.user),
      user: this.user,
      telemetryEnabled: this.telemetry.enabled,
      apiBase: this.apiBase,
    }
  }

  async sendCode(purpose, email) {
    const routes = {
      register: '/api/auth/register/send-code',
      login: '/api/auth/login/send-code',
      reset: '/api/auth/password/send-code',
    }
    const route = routes[purpose]
    if (!route) throw new Error('不支持的验证码类型')
    return this.request(route, { method: 'POST', auth: false, body: { email } })
  }

  async login(account, password) {
    const data = await this.request('/api/auth/login', {
      method: 'POST',
      auth: false,
      body: { account, password, version: this.version, os: process.platform },
    })
    this._setToken(data.token)
    this.user = data.user || null
    this._saveUser(this.user)
    this.telemetry.setToken(data.token)
    return this.status()
  }

  async register({ email, code, username, password }) {
    const data = await this.request('/api/auth/register', {
      method: 'POST',
      auth: false,
      body: { email, code, username, password, version: this.version, os: process.platform },
    })
    this._setToken(data.token)
    this.user = data.user || null
    this._saveUser(this.user)
    this.telemetry.setToken(data.token)
    return this.status()
  }

  async resetPassword({ email, code, password }) {
    return this.request('/api/auth/password/reset', {
      method: 'POST',
      auth: false,
      body: { email, code, password },
    })
  }

  async changePassword(oldPassword, newPassword) {
    return this.request('/api/auth/password/change', {
      method: 'POST',
      body: { oldPassword, newPassword },
    })
  }

  async me() {
    const data = await this.request('/api/auth/me')
    this.user = data.user || null
    this._saveUser(this.user)
    return { ...this.status(), unread: data.unread || 0 }
  }

  logout() {
    this._setToken('')
    this.user = null
    this._saveUser(null)
    this.telemetry.setToken(null)
    return this.status()
  }

  async submitFeedback({ type, rating, content, contact }) {
    return this.request('/api/feedback', {
      method: 'POST',
      body: {
        type,
        rating,
        content,
        contact,
        version: this.version,
        os: process.platform,
      },
    })
  }

  async myFeedback() {
    const data = await this.request('/api/feedback/mine')
    return data.items || []
  }

  async markSeen(ids) {
    if (!Array.isArray(ids) || !ids.length) return { ok: true }
    return this.request('/api/feedback/seen', { method: 'POST', body: { ids } })
  }

  setTelemetry(enabled) {
    this.telemetry.setEnabled(enabled)
    return this.status()
  }

  track(event, data) {
    this.telemetry.track(event, data)
  }

  dispose() {
    this.telemetry.stop()
  }
}

module.exports = { CloudService }
