/**
 * 本机后端的启动、健康检查与关闭。
 *
 * 打包后后端是 resources/backend/ChatSeek.exe（PyInstaller onedir）；
 * 开发时直接跑仓库根目录下的 Python 包（python -m app.main）。
 */
'use strict'

const { spawn, execFile, execFileSync } = require('node:child_process')
const fs = require('node:fs')
const http = require('node:http')
const net = require('node:net')
const path = require('node:path')

const PORT_START = 8710
const PORT_COUNT = 30

function health(port, timeout = 800, token = '') {
  return new Promise((resolve) => {
    const headers = {}
    if (token) headers['X-ChatSeek-Token'] = token
    const req = http.get({ host: '127.0.0.1', port, path: '/api/health', timeout, headers }, (res) => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', (chunk) => { body += chunk })
      res.on('end', () => {
        try {
          const data = JSON.parse(body)
          resolve(data && data.ok ? data : null)
        } catch {
          resolve(null)
        }
      })
    })
    req.on('error', () => resolve(null))
    req.on('timeout', () => { req.destroy(); resolve(null) })
  })
}

function readToken(homeDir) {
  if (!homeDir) return ''
  try {
    return String(fs.readFileSync(path.join(homeDir, 'api.token'), 'utf8')).trim()
  } catch {
    return ''
  }
}

function portFree(port) {
  return new Promise((resolve) => {
    const server = net.createServer()
    server.once('error', () => resolve(false))
    server.once('listening', () => server.close(() => resolve(true)))
    server.listen({ port, host: '127.0.0.1', exclusive: true })
  })
}

async function pickPort() {
  for (let i = 0; i < PORT_COUNT; i += 1) {
    const port = PORT_START + i
    if (await portFree(port)) return port
  }
  throw new Error(`本机 ${PORT_START}-${PORT_START + PORT_COUNT - 1} 端口都被占用`)
}

function waitUntilReady(port, timeoutMs, isAlive, tokenFn) {
  const started = Date.now()
  return new Promise((resolve, reject) => {
    const tick = async () => {
      if (!isAlive()) {
        reject(new Error('本机服务进程已退出，启动失败'))
        return
      }
      const data = await health(port, 800, tokenFn())
      if (data) { resolve(data); return }
      if (Date.now() - started > timeoutMs) {
        reject(new Error(`等待本机服务超时（${Math.round(timeoutMs / 1000)} 秒）`))
        return
      }
      setTimeout(tick, 300)
    }
    tick()
  })
}

class Backend {
  constructor(options) {
    this.options = options
    this.child = null
    this.port = null
    this.token = ''
    this.attached = false
    this.stopping = false
    this.lastLogLines = []
  }

  get url() {
    return this.port ? `http://127.0.0.1:${this.port}` : null
  }

  /** 带 token 的地址：只有本进程拼得出来，页面据此换到同站 cookie。 */
  get windowUrl() {
    if (!this.url) return null
    if (!this.token) return this.url
    return `${this.url}/?token=${encodeURIComponent(this.token)}`
  }

  readToken() {
    this.token = readToken(this.options.homeDir)
    return this.token
  }

  _compatible(info) {
    const name = this.options.appName || 'ChatSeek'
    if (info.name && info.name !== name) return false
    if (this.options.version && info.version && info.version !== this.options.version) return false
    // 同一个版本也可能是另一个入口（MCP / 预览版）拉起的后端，数据目录不同，
    // 直接接管会让界面读到另一份索引和设置（典型症状：AI 助手里的 Key 不见了）
    if (this.options.homeDir && info.home) {
      const norm = (value) => String(value || '').replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase()
      if (norm(info.home) !== norm(this.options.homeDir)) return false
    }
    return true
  }

  command() {
    if (this.options.isPackaged) {
      const exe = path.join(process.resourcesPath, 'backend', 'ChatSeek.exe')
      return { command: exe, args: [], cwd: path.dirname(exe), label: exe }
    }
    const root = this.options.rootDir
    const venv = path.join(root, '.venv', 'Scripts', 'python.exe')
    if (process.env.WXS_PYTHON) {
      return { command: process.env.WXS_PYTHON, args: ['-m', 'app.main'], cwd: root, label: process.env.WXS_PYTHON }
    }
    if (fs.existsSync(venv)) {
      return { command: venv, args: ['-m', 'app.main'], cwd: root, label: venv }
    }
    // 开发模式：py 启动器可能默认指向别的版本，优先锁定 3.13
    for (const candidate of [
      { command: 'py', args: ['-3.13', '-m', 'app.main'] },
      { command: 'python', args: ['-m', 'app.main'] },
    ]) {
      try {
        execFileSync(candidate.command, [candidate.args[0] === '-3.13' ? '-3.13' : '--version', '--version'], {
          timeout: 4000,
          windowsHide: true,
          stdio: 'ignore',
        })
        return { ...candidate, cwd: root, label: candidate.command }
      } catch {
        /* 试下一个 */
      }
    }
    return { command: 'py', args: ['-3.13', '-m', 'app.main'], cwd: root, label: 'py' }
  }

  async start() {
    // 已有本机服务在跑（比如上次没退干净）：确认是同一版本才接管。
    // 否则可能是旧版程序/开发服务残留，必须自己拉起后端，避免界面连到旧接口
    //（典型症状：左下角版本号不对、聊天记录显示「未知接口」）。
    for (let i = 0; i < 6; i += 1) {
      const port = PORT_START + i
      const info = await health(port, 800, this.readToken())
      if (!info) continue
      if (this._compatible(info)) {
        this.port = port
        this.attached = true
        this.options.onLog(`发现已在运行的本机服务 ${this.url}（v${info.version || '?'}），直接连接`)
        return { port, attached: true }
      }
      this.options.onLog(
        `跳过不兼容的本机服务 ${this.url}：${info.name || '?'} v${info.version || '?'}，期望 v${this.options.version}`,
      )
    }

    const port = await pickPort()
    this.port = port
    this.stopping = false

    const { command, args, cwd, label } = this.command()
    if (!fs.existsSync(command) && !command.endsWith('py') && !command.endsWith('python')) {
      throw new Error(`找不到后端程序：${command}`)
    }

    const env = {
      ...process.env,
      WXS_EMBEDDED: '1',
      WXS_PORT: String(port),
      PYTHONUTF8: '1',
      PYTHONIOENCODING: 'utf-8',
    }
    if (this.options.homeDir) env.WXS_HOME = this.options.homeDir

    this.options.onLog(`启动后端：${label} ${args.join(' ')} (port=${port})`)
    this.child = spawn(command, [...args, '--port', String(port), '--no-browser'], {
      cwd,
      env,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })

    const collect = (stream, prefix) => {
      stream.setEncoding('utf8')
      let buffer = ''
      stream.on('data', (chunk) => {
        buffer += chunk
        const lines = buffer.split(/\r?\n/)
        buffer = lines.pop() || ''
        for (const line of lines) {
          if (!line.trim()) continue
          this.lastLogLines.push(`${prefix} ${line}`)
          if (this.lastLogLines.length > 80) this.lastLogLines.shift()
          this.options.onLog(`${prefix} ${line}`)
        }
      })
    }
    collect(this.child.stdout, '[后端]')
    collect(this.child.stderr, '[后端错误]')

    this.child.on('exit', (code, signal) => {
      this.options.onLog(`后端进程退出 code=${code} signal=${signal}`)
      if (!this.stopping) this.options.onExit?.(code, signal)
    })

    try {
      await waitUntilReady(port, 60_000, () => Boolean(this.child) && !this.stopping, () => this.readToken())
    } catch (error) {
      const tail = this.lastLogLines.slice(-12).join('\n')
      throw new Error(`${error.message}${tail ? `\n\n最近日志：\n${tail}` : ''}`)
    }
    this.readToken()
    if (!this.token) this.options.onLog('[警告] 后端没有写出 api.token，界面可能无法调用接口')
    this.options.onLog(`本机服务已就绪：${this.url}`)
    return { port, attached: false }
  }

  stop() {
    this.stopping = true
    if (!this.child || this.attached) return
    const { pid } = this.child
    this.child = null
    if (!pid) return
    try {
      execFile('taskkill', ['/PID', String(pid), '/T', '/F'], { windowsHide: true }, () => {})
    } catch {
      /* 进程可能已经退出 */
    }
  }
}

module.exports = { Backend, health, pickPort, PORT_START }
