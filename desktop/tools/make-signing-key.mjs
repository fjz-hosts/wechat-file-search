/**
 * 生成更新包的 Ed25519 签名密钥。
 *
 *   node desktop/tools/make-signing-key.mjs
 *
 * 私钥写到 desktop/.signing/ed25519-private.pem（已 gitignore，务必备份），
 * 公钥写到 desktop/electron/src/update-pubkey.json（随应用打包）。
 *
 * 一旦公钥进入了某个已发布的版本，就不要再换成新的密钥对，
 * 否则老客户端会因为验签失败拒绝更新。
 */
import { generateKeyPairSync } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..')
const keyDir = path.join(root, '.signing')
const privatePath = path.join(keyDir, 'ed25519-private.pem')
const publicPath = path.join(root, 'electron', 'src', 'update-pubkey.json')

if (fs.existsSync(privatePath) && !process.argv.includes('--force')) {
  console.error(`私钥已存在：${privatePath}\n如果确实要换密钥（会让老客户端无法验签），加 --force`)
  process.exit(1)
}

fs.mkdirSync(keyDir, { recursive: true })
const { publicKey, privateKey } = generateKeyPairSync('ed25519')
fs.writeFileSync(privatePath, privateKey.export({ type: 'pkcs8', format: 'pem' }), { mode: 0o600 })
const spki = publicKey.export({ type: 'spki', format: 'der' }).toString('base64')
fs.writeFileSync(
  publicPath,
  JSON.stringify({ algorithm: 'ed25519', publicKey: spki, createdAt: new Date().toISOString() }, null, 2) + '\n',
  'utf8'
)
console.log(`私钥：${privatePath}`)
console.log(`公钥：${publicPath}`)
