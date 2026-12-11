/**
 * 快捷方式自愈。
 *
 * 为什么需要：升级是「旧卸载器先把 $INSTDIR 整体搬走，再装新版」，
 * 只要中途被打断（安装包没下全、进程被杀、杀软拦截、数据目录被占用），
 * 磁盘上就只剩一个指向 $INSTDIR\ChatSeek.exe 的开始菜单链接 —— 点开报错。
 *
 * 这里在每次启动时做一次极便宜的校验：链接存在但目标不是当前 exe，就改回来。
 * 不存在的链接不主动创建（那是用户自己删的，不该偷偷长回来）。
 */
'use strict'

const { app, shell } = require('electron')
const fs = require('node:fs')
const path = require('node:path')

const EXE_NAME = 'ChatSeek.exe'
const LINK_NAME = 'ChatSeek.lnk'
const DESCRIPTION = 'ChatSeek · 微信 / QQ / 企微 聊天附件本地检索'
const APP_USER_MODEL_ID = 'com.fjz.weseek'

function shortcutPaths() {
  const roaming = process.env.APPDATA || path.join(app.getPath('home'), 'AppData', 'Roaming')
  const paths = [path.join(roaming, 'Microsoft', 'Windows', 'Start Menu', 'Programs', LINK_NAME)]
  try {
    paths.push(path.join(app.getPath('desktop'), LINK_NAME))
  } catch {
    /* 拿不到桌面目录就只管开始菜单 */
  }
  return paths
}

function samePath(a, b) {
  if (!a || !b) return false
  return path.resolve(a).toLowerCase() === path.resolve(b).toLowerCase()
}

/**
 * 校验并修复开始菜单 / 桌面快捷方式。
 * @param {(msg: string) => void} [log]
 * @returns {{ checked: number, repaired: string[] }}
 */
function repairShortcuts(log = () => {}) {
  const result = { checked: 0, repaired: [] }
  if (process.platform !== 'win32' || !app.isPackaged) return result

  const exe = process.execPath
  if (path.basename(exe).toLowerCase() !== EXE_NAME.toLowerCase()) return result
  const workdir = path.dirname(exe)

  for (const link of shortcutPaths()) {
    if (!fs.existsSync(link)) continue
    result.checked += 1

    let info = null
    try {
      info = shell.readShortcutLink(link)
    } catch (error) {
      log(`[快捷方式] 读取失败，重建：${link}（${error.message}）`)
    }
    if (info && samePath(info.target, exe)) continue

    try {
      shell.writeShortcutLink(link, {
        target: exe,
        cwd: workdir,
        icon: exe,
        iconIndex: 0,
        description: DESCRIPTION,
        appUserModelId: APP_USER_MODEL_ID,
      })
      result.repaired.push(link)
      log(`[快捷方式] 已校正 ${link} → ${exe}（原目标：${info?.target || '无法读取'}）`)
    } catch (error) {
      log(`[快捷方式] 校正失败：${link}（${error.message}）`)
    }
  }
  return result
}

module.exports = { repairShortcuts }
