/**
 * 更新包校验：不信任镜像，只信任私钥。
 *
 * 背景：electron-updater 的 latest.yml 和安装包都来自同一批第三方加速镜像，
 * 镜像被劫持时可以把「版本号 + sha512」一起换掉。这里在下载前后各加一道：
 *   1. 下载前：自己拉 latest.yml + latest.yml.sig，用内置 Ed25519 公钥验签，
 *      验不过就换源；拿到的版号作为「唯一可信版本」；
 *   2. 下载后：把实际下载到的安装包算 sha512，与已验签清单里的 sha512 比对；
 *      不一致（或版本对不上）就拒绝安装并清掉缓存。
 */
'use strict'

const crypto = require('crypto')
const fs = require('fs')
const https = require('https')
const http = require('http')
const path = require('path')
const { URL } = require('url')

let PUBLIC_KEY = ''
try {
  PUBLIC_KEY = require('./update-pubkey.json').publicKey || ''
} catch {
  PUBLIC_KEY = ''
}

function fetchText(url, timeout = 8000, redirects = 3) {
  return new Promise((resolve, reject) => {
    let settled = false
    const done = (fn, value) => {
      if (settled) return
      settled = true
      fn(value)
    }
    let parsed
    try {
      parsed = new URL(url)
    } catch (error) {
      return reject(error)
    }
    const client = parsed.protocol === 'http:' ? http : https
    const req = client.get(
      {
        hostname: parsed.hostname,
        port: parsed.port || undefined,
        path: parsed.pathname + parsed.search,
        timeout,
        headers: { 'User-Agent': 'ChatSeek-Updater', 'Cache-Control': 'no-cache' },
      },
      (res) => {
        if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location && redirects > 0) {
          res.resume()
          const next = new URL(res.headers.location, url).toString()
          return fetchText(next, timeout, redirects - 1).then(
            (value) => done(resolve, value),
            (error) => done(reject, error)
          )
        }
        if (res.statusCode !== 200) {
          res.resume()
          return done(reject, new Error(`HTTP ${res.statusCode}`))
        }
        let body = ''
        res.setEncoding('utf8')
        res.on('data', (chunk) => {
          body += chunk
        })
        res.on('end', () => done(resolve, body))
        res.on('error', (error) => done(reject, error))
      }
    )
    req.on('timeout', () => {
      req.destroy()
      done(reject, new Error('超时'))
    })
    req.on('error', (error) => done(reject, error))
  })
}

function verifySignature(text, signatureB64) {
  if (!PUBLIC_KEY) return { ok: true, skipped: true }
  try {
    const key = crypto.createPublicKey({
      key: Buffer.from(PUBLIC_KEY, 'base64'),
      format: 'der',
      type: 'spki',
    })
    const ok = crypto.verify(null, Buffer.from(text, 'utf8'), key, Buffer.from(String(signatureB64).trim(), 'base64'))
    return { ok, skipped: false }
  } catch (error) {
    return { ok: false, error: String(error.message || error) }
  }
}

function parseManifest(text) {
  const pick = (name) => {
    const match = new RegExp(`^${name}:\\s*(.+)$`, 'm').exec(text)
    return match ? match[1].trim().replace(/^['"]|['"]$/g, '') : ''
  }
  const sha = pick('sha512')
  const version = pick('version')
  const file = pick('path')
  return { version, sha512: sha, path: file }
}

/**
 * 从某个源取到「已验签」的清单。
 * @returns {Promise<{ok: boolean, manifest?: object, reason?: string}>}
 */
async function loadManifest(feed) {
  const base = feed.endsWith('/') ? feed : `${feed}/`
  let text = ''
  let signature = ''
  try {
    text = await fetchText(`${base}latest.yml?t=${Date.now()}`)
  } catch (error) {
    return { ok: false, reason: `取不到 latest.yml：${error.message || error}` }
  }
  try {
    signature = await fetchText(`${base}latest.yml.sig?t=${Date.now()}`)
  } catch (error) {
    if (!PUBLIC_KEY) {
      return { ok: true, skipped: true, manifest: parseManifest(text) }
    }
    return { ok: false, reason: '更新源没有签名文件（latest.yml.sig），已拒绝' }
  }
  const checked = verifySignature(text, signature)
  if (!checked.ok) {
    return { ok: false, reason: checked.skipped ? '未配置公钥' : `签名校验失败：${checked.error || '签名不匹配'}` }
  }
  const manifest = parseManifest(text)
  if (!manifest.version) return { ok: false, reason: 'latest.yml 里没有版本号' }
  return { ok: true, manifest, skipped: Boolean(checked.skipped) }
}

/** 下载完成后校验：安装包实际 sha512 必须等于已验签清单里的值。 */
function verifyInstaller(file, manifest) {
  if (!manifest || !manifest.sha512) return { ok: true, skipped: true }
  if (!file || !fs.existsSync(file)) return { ok: false, reason: '找不到已下载的安装包' }
  const hash = crypto.createHash('sha512')
  hash.update(fs.readFileSync(file))
  const actual = hash.digest('base64')
  if (actual !== manifest.sha512) {
    return { ok: false, reason: '安装包 sha512 与签名清单不一致，已阻止安装' }
  }
  return { ok: true, actual }
}

/** 在各种可能的位置找 electron-updater 下载下来的安装包。 */
function locateInstaller(app, info, cacheDir) {
  const candidates = []
  try {
    const helper = require('electron-updater').autoUpdater.downloadedUpdateHelper
    if (helper && helper.file) candidates.push(helper.file)
  } catch {
    /* ignore */
  }
  const roots = []
  if (cacheDir) roots.push(cacheDir)
  roots.push(path.join(app.getPath('userData'), '..', `${app.getName()}-updater`))
  for (const root of roots) {
    const folders = [root]
    try {
      for (const name of fs.readdirSync(root, { withFileTypes: true })) {
        if (name.isDirectory()) folders.push(path.join(root, name.name))
      }
    } catch {
      /* 目录还不存在 */
    }
    for (const folder of folders) {
      try {
        const pending = path.join(folder, 'pending')
        if (!fs.existsSync(pending)) continue
        for (const name of fs.readdirSync(pending)) {
          if (/\.exe$/i.test(name)) candidates.push(path.join(pending, name))
        }
      } catch {
        /* ignore */
      }
    }
  }
  if (info && info.path) candidates.push(info.path)
  return candidates.find((file) => file && fs.existsSync(file)) || ''
}

module.exports = { loadManifest, verifyInstaller, locateInstaller, hasPublicKey: () => Boolean(PUBLIC_KEY) }
