'use strict'

/**
 * 匿名使用统计客户端（主进程）。配合 server/ 的 /api/telemetry 使用。
 *
 * 隐私边界：
 * - 只上报枚举字段：事件名、类型/模式、成功/失败、耗时、版本、系统；
 * - 绝不上报文件名、搜索词、文件路径、聊天内容、账号密码；
 * - installId 随机生成并持久化，不含硬件指纹；用户关掉统计后不再上报；
 * - 离线先排队（最多 200 条），恢复网络后补传；失败静默，不影响主流程。
 */

const fs = require('node:fs')
const path = require('node:path')
const { randomUUID } = require('node:crypto')

const MAX_QUEUE = 200
const MAX_BATCH = 20
const FLUSH_EVERY_MS = 30_000
const HEARTBEAT_EVERY_MS = 5 * 60_000
const EVENT_FIELDS = ['platform', 'subPlatform', 'lineKind', 'result', 'errorCode', 'durationMs']

class Telemetry {
  /**
   * @param {object} options
   * @param {string} options.apiBase 数据后台地址
   * @param {string} options.dataDir 持久化目录（app.getPath('userData')）
   * @param {string} options.version 客户端版本
   * @param {(line: string) => void} [options.log]
   */
  constructor(options) {
    this.apiBase = String(options.apiBase || '').replace(/\/+$/, '')
    this.dataDir = options.dataDir
    this.version = options.version || ''
    this.log = options.log || (() => {})
    this.token = null
    this.queue = []
    this.timer = null
    this.heartbeatTimer = null
    this.flushing = false
    this.state = this._load()
  }

  get installId() {
    return this.state.installId
  }

  get enabled() {
    return this.state.enabled !== false
  }

  _file() {
    return path.join(this.dataDir, 'telemetry.json')
  }

  _load() {
    let saved = {}
    try {
      saved = JSON.parse(fs.readFileSync(this._file(), 'utf8'))
    } catch {
      saved = {}
    }
    const state = {
      installId: typeof saved.installId === 'string' && saved.installId ? saved.installId : randomUUID(),
      enabled: saved.enabled !== false,
      queue: Array.isArray(saved.queue) ? saved.queue.slice(-MAX_QUEUE) : [],
    }
    this.queue = state.queue
    this._save(state)
    return state
  }

  _save(extra = {}) {
    try {
      fs.mkdirSync(this.dataDir, { recursive: true })
      fs.writeFileSync(
        this._file(),
        `${JSON.stringify({ ...this.state, queue: this.queue.slice(-MAX_QUEUE), ...extra }, null, 2)}\n`,
        'utf8',
      )
    } catch {
      /* 写不进去不影响运行 */
    }
  }

  setEnabled(enabled) {
    this.state.enabled = Boolean(enabled)
    this._save()
    this.log(`[统计] ${this.state.enabled ? '开启' : '关闭'}`)
  }

  setToken(token) {
    this.token = token || null
  }

  start() {
    if (this.timer || !this.apiBase) return
    this.timer = setInterval(() => this.flush(), FLUSH_EVERY_MS)
    this.heartbeatTimer = setInterval(() => this.heartbeat(), HEARTBEAT_EVERY_MS)
    this.log(`[统计] 已启用，installId=${this.installId}`)
    this.track('launch', { result: 'ok' })
    this.heartbeat()
  }

  stop() {
    if (this.timer) clearInterval(this.timer)
    if (this.heartbeatTimer) clearInterval(this.heartbeatTimer)
    this.timer = null
    this.heartbeatTimer = null
  }

  /**
   * 记录一个事件。字段全部可选，服务端只接受白名单事件名。
   * @param {string} event
   * @param {{platform?:string, subPlatform?:string, lineKind?:string, result?:'ok'|'fail',
   *          errorCode?:string, durationMs?:number}} [data]
   */
  track(event, data = {}) {
    if (!this.enabled || !this.apiBase) return
    const item = { event }
    for (const key of EVENT_FIELDS) {
      if (data[key] !== undefined && data[key] !== null && data[key] !== '') item[key] = data[key]
    }
    this.queue.push(item)
    if (this.queue.length > MAX_QUEUE) this.queue.splice(0, this.queue.length - MAX_QUEUE)
    this._save()
  }

  async flush() {
    if (!this.enabled || !this.apiBase || this.flushing || !this.queue.length) return
    this.flushing = true
    const batch = this.queue.slice(0, MAX_BATCH)
    try {
      const res = await fetch(`${this.apiBase}/api/telemetry/events`, {
        method: 'POST',
        headers: this._headers(),
        body: JSON.stringify({
          installId: this.installId,
          version: this.version,
          os: process.platform,
          events: batch,
        }),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      this.queue.splice(0, batch.length)
      this._save()
    } catch (error) {
      this.log(`[统计] 上报失败（下次重试）：${error?.message || error}`)
    } finally {
      this.flushing = false
    }
  }

  async heartbeat() {
    if (!this.enabled || !this.apiBase) return
    try {
      await fetch(`${this.apiBase}/api/telemetry/heartbeat`, {
        method: 'POST',
        headers: this._headers(),
        body: JSON.stringify({ installId: this.installId, version: this.version, os: process.platform }),
      })
    } catch {
      /* 心跳失败无所谓 */
    }
  }

  _headers() {
    const headers = { 'Content-Type': 'application/json' }
    if (this.token) headers.Authorization = `Bearer ${this.token}`
    return headers
  }
}

module.exports = { Telemetry }
