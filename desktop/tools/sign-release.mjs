/**
 * 给 release/latest.yml 生成 detached 签名（latest.yml.sig，base64）。
 *
 *   node desktop/tools/sign-release.mjs [release 目录]
 *
 * 客户端会用内置公钥验签，再比对下载下来的安装包 sha512。
 * 私钥默认取 desktop/.signing/ed25519-private.pem，可用 CHATSEEK_SIGN_KEY 指定。
 */
import { createPrivateKey, sign } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const root = path.resolve(here, '..')
const target = path.resolve(process.argv[2] || path.join(root, 'release'))
const manifest = path.join(target, 'latest.yml')
const keyPath = process.env.CHATSEEK_SIGN_KEY || path.join(root, '.signing', 'ed25519-private.pem')

if (!fs.existsSync(manifest)) {
  console.error(`找不到更新清单：${manifest}`)
  process.exit(2)
}
if (!fs.existsSync(keyPath)) {
  console.error(
    `找不到签名私钥：${keyPath}\n` +
      '如果没有私钥，客户端会拒绝安装未签名的更新。先运行：\n' +
      '  node desktop/tools/make-signing-key.mjs'
  )
  process.exit(3)
}

const data = fs.readFileSync(manifest)
const key = createPrivateKey(fs.readFileSync(keyPath))
const signature = sign(null, data, key).toString('base64')
fs.writeFileSync(`${manifest}.sig`, signature + '\n', 'utf8')
console.log(`已签名：${manifest}.sig`)
