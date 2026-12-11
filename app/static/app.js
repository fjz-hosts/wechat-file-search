/* ChatSeek · 微信 / QQ 双平台前端（原生 JS，无依赖） */
'use strict'

const state = {
  view: 'overview',
  q: '',
  category: '',
  from: '',
  to: '',
  sort: 'relevance',
  page: 1,
  size: 30,
  total: 0,
  pages: 1,
  items: [],
  selected: new Set(),
  detailId: null,
  stats: null,
  roots: [],
  settings: {},
  progress: null,
  version: '2.0.0',
  platform: 'wechat',
  platforms: {},
  scanning: false,
  chatLoaded: false,
  chatSessions: [],
  chatCurrent: '',
  chatAccount: '',
  chatPlatform: '',
  engine: '',
  conv: '',
  favOnly: false,
  groupConv: false,
  facets: [],
  parsed: null,
  cloud: null,
  scanStartedAt: 0,
  scanMode: '',
  update: { stage: 'idle', percent: 0 },
  updateHidden: false,
  changelog: null,
  agent: null,
  agentTab: 'quick',
  assistant: {
    loaded: false,
    busy: false,
    pending: false,
    messages: [],
    summary: '',
    summaryUpTo: 0,
    compactNote: '',
    config: null,
    models: [],
    store: null,
    menuId: '',
  },
  justUpdated: false,
  previousVersion: '',
  asrConfig: null,
}

const $ = (sel, root = document) => root.querySelector(sel)
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel))

const ICONS = {
  文档: 'i-doc',
  图片: 'i-image',
  视频: 'i-video',
  语音: 'i-mic',
  其他: 'i-files',
}

function icon(name, cls = '') {
  return `<svg class="${cls}"><use href="#${name}"/></svg>`
}

function esc(text) {
  return String(text ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

const reEsc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

function highlight(text, query) {
  let html = esc(text)
  const raw = (query || '').trim()
  if (!raw) return html
  const terms = new Set()
  if (/[\u4e00-\u9fff]/.test(raw)) {
    if (raw.length <= 12) terms.add(raw)
    const parts = raw.split(/[^\u4e00-\u9fffA-Za-z0-9]+/).filter(Boolean)
    parts.forEach((part) => {
      terms.add(part)
      if (part.length > 2 && /[\u4e00-\u9fff]/.test(part)) {
        for (let i = 0; i < part.length - 1; i += 1) terms.add(part.slice(i, i + 2))
      }
    })
  } else {
    terms.add(raw)
  }
  const list = [...terms].filter((t) => t.length >= 1 && !/^[a-z]{1,2}$/i.test(t))
  if (!list.length) return html
  list.sort((a, b) => b.length - a.length)
  try {
    const re = new RegExp(`(${list.map(reEsc).join('|')})`, 'gi')
    return html.replace(re, '<mark>$1</mark>')
  } catch {
    return html
  }
}

function fmtSize(bytes) {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(0)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(n < 10 * 1024 ** 2 ? 1 : 0)} MB`
  return `${(n / 1024 ** 3).toFixed(2)} GB`
}

function fmtNum(n) {
  return (Number(n) || 0).toLocaleString('zh-CN')
}

function fmtChatTime(value) {
  if (!value) return ''
  let stamp = Number(value)
  if (!Number.isFinite(stamp) || stamp <= 0) return String(value)
  if (stamp < 1e12) stamp *= 1000
  const date = new Date(stamp)
  if (Number.isNaN(date.getTime())) return String(value)
  const pad = (n) => String(n).padStart(2, '0')
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`
  const now = new Date()
  if (date.toDateString() === now.toDateString()) return hm
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}-${date.getDate()} ${hm}`
  return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`
}

function accountLabel(account) {
  if (!account) return '未知账号'
  const short = account.replace(/_[0-9a-f]{4}$/i, '')
  return short.length > 18 ? `${short.slice(0, 12)}…${short.slice(-4)}` : short
}

function shortDir(dir) {
  const parts = String(dir || '').split(/[\\/]/).filter(Boolean)
  if (parts.length <= 4) return dir
  return `…\\${parts.slice(-3).join('\\')}`
}

// 本机接口只认本进程的 token：页面带 ?token= 打开后，服务端会换成同站 cookie。
// 这里同时支持 header 方式，便于浏览器直连或调试。
const WXS_TOKEN = new URLSearchParams(location.search).get('token') || ''

async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) }
  if (WXS_TOKEN) headers['X-ChatSeek-Token'] = WXS_TOKEN
  const response = await fetch(path, { ...options, headers })
  let data = null
  try {
    data = await response.json()
  } catch {
    data = {}
  }
  if (response.status === 401) {
    data.message =
      data.message || '本机接口拒绝了这次请求。请从桌面端打开 ChatSeek，或用带 token 的地址访问。'
  }
  if (!response.ok && !data.message) data.message = `请求失败（${response.status}）`
  return data
}

function toast(message, type = 'ok') {
  const box = $('#toasts')
  const node = document.createElement('div')
  node.className = `toast ${type === 'error' ? 'error' : ''}`
  node.innerHTML = `${icon(type === 'error' ? 'i-alert' : 'i-check')}<span>${esc(message)}</span>`
  box.appendChild(node)
  setTimeout(() => {
    node.style.transition = 'opacity .25s ease, transform .25s ease'
    node.style.opacity = '0'
    node.style.transform = 'translateY(6px)'
    setTimeout(() => node.remove(), 260)
  }, 3200)
}

/* ------------------------------------------------------------------ 账号与反馈 */
const cloudBridge = () => (window.wxs && window.wxs.cloud) || null

// 匿名统计：只上报枚举字段，绝不带文件名、搜索词或路径
function track(event, data = {}) {
  const bridge = cloudBridge()
  if (!bridge) return
  bridge.track({ event, data }).catch(() => {})
}

function cloudSetMessage(text, type = '') {
  const box = $('#cloudMessage')
  if (!box) return
  box.textContent = text || ''
  box.className = `cloud-msg${type ? ` ${type}` : ''}`
}

async function loadCloud() {
  const bridge = cloudBridge()
  if (!bridge) {
    state.cloud = { configured: false }
    $('#cloudUnconfigured').hidden = false
    $('#cloudLoggedOut').hidden = true
    $('#cloudLoggedIn').hidden = true
    $('#cloudBadge').textContent = '仅桌面端'
    $('#telemetryBadge').textContent = '仅桌面端'
    const telemetry = $('#telemetryEnabled')
    if (telemetry) {
      telemetry.checked = false
      telemetry.disabled = true
    }
    return
  }
  try {
    state.cloud = await bridge.status()
  } catch {
    state.cloud = { configured: false }
  }
  renderCloud()
  if (state.cloud?.loggedIn) loadMyFeedback()
}

function renderCloud() {
  const status = state.cloud || {}
  const configured = !!status.configured
  const loggedIn = !!(configured && status.loggedIn)
  const badge = $('#cloudBadge')
  if (!badge) return
  $('#cloudUnconfigured').hidden = configured
  $('#cloudLoggedOut').hidden = !configured || loggedIn
  $('#cloudLoggedIn').hidden = !configured || !loggedIn
  badge.textContent = !configured ? '未配置' : loggedIn ? '已登录' : '未登录'
  if (loggedIn && status.user) {
    $('#cloudUserName').textContent = status.user.username || status.user.email || '已登录'
    const meta = [status.user.email, status.user.role === 'admin' ? '管理员' : '普通用户'].filter(Boolean)
    $('#cloudUserMeta').textContent = meta.join(' · ')
  }
  const telemetry = $('#telemetryEnabled')
  if (telemetry) {
    telemetry.checked = configured && status.telemetryEnabled !== false
    telemetry.disabled = !configured
  }
  $('#telemetryBadge').textContent = !configured ? '未配置' : status.telemetryEnabled !== false ? '已开启' : '已关闭'
}

function feedbackStatusTag(status) {
  const map = { 0: ['', '待处理'], 1: ['', '处理中'], 2: ['replied', '已回复'], 3: ['', '已关闭'] }
  const [cls, text] = map[status] || ['', '未知']
  return `<span class="feedback-status ${cls}">${text}</span>`
}

async function loadMyFeedback() {
  const bridge = cloudBridge()
  if (!bridge || !state.cloud?.loggedIn) return
  const box = $('#feedbackList')
  if (!box) return
  const result = await bridge.myFeedback()
  if (!result || result.ok === false) {
    box.innerHTML = `<div class="empty" style="padding:20px"><p>${esc(result?.message || '反馈加载失败')}</p></div>`
    return
  }
  const items = result.items || []
  if (!items.length) {
    box.innerHTML = '<div class="empty" style="padding:20px"><p>还没有提交过反馈</p></div>'
    return
  }
  const typeLabel = { bug: '故障 / BUG', feature: '功能建议', experience: '体验问题', other: '其他' }
  box.innerHTML = items
    .map((item) => {
      const replies = (item.replies || [])
        .map((reply) => `<div class="reply">${reply.author === 'admin' ? '管理员' : '我'}：${esc(reply.content)}</div>`)
        .join('')
      const created = item.created_at ? String(item.created_at).slice(0, 16).replace('T', ' ') : ''
      return `<div class="feedback-item">
        <header>
          ${feedbackStatusTag(item.status)}
          <span class="tag">${esc(typeLabel[item.type] || item.type || '其他')}</span>
          ${item.rating ? `<span>★ ${item.rating}</span>` : ''}
          <span>${esc(created)}</span>
        </header>
        <div class="content">${esc(item.content || '')}</div>
        ${replies}
      </div>`
    })
    .join('')
  const unread = items.filter((item) => (item.replies || []).some((reply) => reply.author === 'admin' && !reply.seen))
  if (unread.length) bridge.markSeen({ ids: unread.map((item) => item.id) }).catch(() => {})
}

async function cloudLogin() {
  const bridge = cloudBridge()
  if (!bridge) return
  const account = $('#cloudAccount').value.trim()
  const password = $('#cloudPassword').value
  if (!account || !password) {
    cloudSetMessage('请输入账号和密码', 'error')
    return
  }
  const btn = $('#cloudLoginBtn')
  btn.disabled = true
  btn.textContent = '登录中…'
  const result = await bridge.login({ account, password })
  btn.disabled = false
  btn.textContent = '登录'
  if (!result || result.ok === false) {
    cloudSetMessage(result?.message || '登录失败', 'error')
    return
  }
  state.cloud = result
  $('#cloudPassword').value = ''
  cloudSetMessage('登录成功', 'ok')
  renderCloud()
  loadMyFeedback()
}

async function cloudLogout() {
  const bridge = cloudBridge()
  if (!bridge) return
  const result = await bridge.logout()
  if (result && result.ok !== false) state.cloud = result
  cloudSetMessage('已退出登录')
  renderCloud()
}

async function cloudSendCode(purpose) {
  const bridge = cloudBridge()
  if (!bridge) return
  const config = {
    register: ['#regEmail', '#regSendCode'],
    reset: ['#resetEmail', '#resetSendCode'],
  }[purpose]
  if (!config) return
  const email = $(config[0]).value.trim()
  if (!email) {
    cloudSetMessage('请先填写邮箱', 'error')
    return
  }
  const btn = $(config[1])
  btn.disabled = true
  btn.textContent = '发送中…'
  const result = await bridge.sendCode({ purpose, email })
  btn.disabled = false
  btn.textContent = '发送验证码'
  cloudSetMessage(
    result?.ok !== false ? '验证码已发送，请查收邮箱（含垃圾箱）' : result?.message || '发送失败',
    result?.ok !== false ? 'ok' : 'error',
  )
}

async function cloudRegister() {
  const bridge = cloudBridge()
  if (!bridge) return
  const payload = {
    email: $('#regEmail').value.trim(),
    code: $('#regCode').value.trim(),
    username: $('#regUsername').value.trim(),
    password: $('#regPassword').value,
  }
  if (!payload.email || !payload.code || !payload.username || !payload.password) {
    cloudSetMessage('请把邮箱、验证码、用户名和密码填完整', 'error')
    return
  }
  const btn = $('#regSubmit')
  btn.disabled = true
  btn.textContent = '注册中…'
  const result = await bridge.register(payload)
  btn.disabled = false
  btn.textContent = '注册并登录'
  if (!result || result.ok === false) {
    cloudSetMessage(result?.message || '注册失败', 'error')
    return
  }
  state.cloud = result
  $('#cloudRegisterForm').hidden = true
  $('#regCode').value = ''
  $('#regPassword').value = ''
  cloudSetMessage('注册成功，已自动登录', 'ok')
  renderCloud()
  loadMyFeedback()
}

async function cloudResetPassword() {
  const bridge = cloudBridge()
  if (!bridge) return
  const payload = {
    email: $('#resetEmail').value.trim(),
    code: $('#resetCode').value.trim(),
    password: $('#resetPassword').value,
  }
  if (!payload.email || !payload.code || !payload.password) {
    cloudSetMessage('请填写邮箱、验证码和新密码', 'error')
    return
  }
  const btn = $('#resetSubmit')
  btn.disabled = true
  btn.textContent = '重置中…'
  const result = await bridge.resetPassword(payload)
  btn.disabled = false
  btn.textContent = '重置密码'
  if (!result || result.ok === false) {
    cloudSetMessage(result?.message || '重置失败', 'error')
    return
  }
  $('#cloudResetForm').hidden = true
  $('#resetCode').value = ''
  $('#resetPassword').value = ''
  cloudSetMessage('密码已重置，请用新密码登录', 'ok')
}

let changePwdCd = 0
let changePwdTimer = null

function changePwdEmail() {
  return String(state.cloud?.user?.email || '').trim()
}

function startChangePwdCountdown() {
  const btn = $('#changePwdSendCode')
  changePwdCd = 60
  btn.disabled = true
  btn.textContent = changePwdCd + 's'
  clearInterval(changePwdTimer)
  changePwdTimer = setInterval(() => {
    changePwdCd -= 1
    btn.textContent = changePwdCd > 0 ? changePwdCd + 's' : '发送验证码'
    if (changePwdCd <= 0) {
      clearInterval(changePwdTimer)
      btn.disabled = false
    }
  }, 1000)
}

async function cloudSendChangePwdCode() {
  const bridge = cloudBridge()
  if (!bridge) return
  const email = changePwdEmail()
  if (!email) {
    toast('当前账号没有可用邮箱，请重新登录后再试', 'error')
    return
  }
  if (changePwdCd > 0) return
  const btn = $('#changePwdSendCode')
  btn.disabled = true
  btn.textContent = '发送中…'
  const result = await bridge.sendCode({ purpose: 'reset', email })
  if (!result || result.ok === false) {
    btn.disabled = false
    btn.textContent = '发送验证码'
    toast(result?.message || '验证码发送失败', 'error')
    return
  }
  toast('验证码已发送，请查收注册邮箱')
  startChangePwdCountdown()
}

async function cloudChangePassword() {
  const bridge = cloudBridge()
  if (!bridge) return
  const email = changePwdEmail()
  const code = $('#changePwdCode').value.trim()
  const newPassword = $('#newPassword').value
  if (!email) {
    toast('当前账号没有可用邮箱，请重新登录后再试', 'error')
    return
  }
  if (!code) {
    toast('请填写邮箱验证码', 'error')
    return
  }
  if (newPassword.length < 6) {
    toast('新密码至少 6 位', 'error')
    return
  }
  if (newPassword !== $('#newPassword2').value) {
    toast('两次输入的新密码不一致', 'error')
    return
  }
  const btn = $('#changePwdSubmit')
  btn.disabled = true
  btn.textContent = '保存中…'
  const result = await bridge.resetPassword({ email, code, password: newPassword })
  btn.disabled = false
  btn.textContent = '保存新密码'
  if (!result || result.ok === false) {
    toast(result?.message || '修改失败', 'error')
    return
  }
  $('#changePwdCode').value = ''
  $('#newPassword').value = ''
  $('#newPassword2').value = ''
  $('#cloudChangePwdForm').hidden = true
  toast('密码已修改，下次登录请使用新密码')
}

async function submitFeedback() {
  const bridge = cloudBridge()
  if (!bridge) return
  const content = $('#feedbackContent').value.trim()
  if (content.length < 5) {
    toast('反馈内容至少 5 个字', 'error')
    return
  }
  const btn = $('#feedbackSubmit')
  btn.disabled = true
  btn.textContent = '提交中…'
  const result = await bridge.submitFeedback({
    type: $('#feedbackType').value,
    rating: Number($('#feedbackRating').value) || 0,
    content,
    contact: $('#feedbackContact').value.trim(),
  })
  btn.disabled = false
  btn.textContent = '提交反馈'
  if (!result || result.ok === false) {
    toast(result?.message || '提交失败', 'error')
    return
  }
  $('#feedbackContent').value = ''
  $('#feedbackContact').value = ''
  toast('反馈已提交，回复会显示在下方')
  loadMyFeedback()
}

/* ------------------------------------------------------------------ 路由 */
function platformName(platform = state.platform) {
  const meta = state.platforms[platform]
  if (meta && meta.name) return meta.name
  if (platform === 'qq') return 'QQ'
  if (platform === 'wecom') return '企业微信'
  return '微信'
}

function renderPlatform() {
  $$('#platformSwitch button').forEach((btn) => {
    const active = btn.dataset.platform === state.platform
    btn.classList.toggle('active', active)
    btn.setAttribute('aria-selected', active ? 'true' : 'false')
  })
  const name = platformName()
  const rootFoot = $('#statRootsFoot')
  if (rootFoot) rootFoot.textContent = `个${name}数据根目录`
  const rootHelp = $('#rootHelp')
  if (rootHelp) {
    rootHelp.textContent =
      state.platform === 'qq'
        ? '按「手动添加 → 文档目录 → 各盘符」自动探测 Tencent Files，可添加多个 QQ 数据目录、多个账号。'
        : state.platform === 'wecom'
          ? '按「手动添加 → 文档目录 → 企业微信配置 → 各盘符」自动探测 WXWork，其下按企业 ID 分目录，可添加多个企业。'
          : '按「手动添加 → 微信配置 → 文档目录 → 各盘符」的顺序自动探测，可添加多个目录、多个账号。'
  }
  const keyRows = [$('#wechatKeyRow1'), $('#wechatKeyRow2')]
  keyRows.forEach((row) => {
    if (row) row.hidden = state.platform === 'qq' || state.platform === 'wecom'
  })
  const qqPanel = $('#qqChatPanel')
  if (qqPanel) qqPanel.hidden = state.platform !== 'qq'
  const mediaDesc = $('#enrichStatus')
  if (mediaDesc && !mediaDesc.dataset.busy) {
    if (state.platform === 'qq') mediaDesc.textContent = '生成 QQ 图片缩略图与 OCR 文字；QQ 图片无需解密'
    if (state.platform === 'wecom') mediaDesc.textContent = '生成企业微信图片缩略图与 OCR 文字；图片按普通格式读取'
  }
  const placeholder = $('#globalSearch')
  if (placeholder) {
    placeholder.placeholder =
      state.platform === 'qq'
        ? '搜索 QQ 文件名或文件正文，例如：实验报告、成绩单'
        : state.platform === 'wecom'
          ? '搜索企业微信文件名或文件正文，例如：周报、报价单'
          : '搜索文件名或文件正文，例如：座位表、闭环控制'
  }
}

function resetPlatformCaches() {
  state.items = []
  state.total = 0
  state.pages = 1
  state.page = 1
  state.selected.clear()
  state.stats = null
  state.roots = []
  state.engine = ''
  state.facets = []
  state.parsed = null
  state.conv = ''
  state.dupes = null
  state.chatLoaded = false
  state.chatSessions = []
  state.chatCurrent = ''
  state.chatAccount = ''
  state.chatPlatform = ''
  // «重复文件» 的角标是上一个平台的数字，先藏起来，进入页面时按新平台重算
  const badge = $('#dupeBadge')
  if (badge) {
    badge.hidden = true
    badge.textContent = '0'
  }
}

/** 当前视图的数据全部依赖平台：切换后按视图重新拉取，不能只清缓存不重渲染 */
async function refreshPlatformView() {
  if (state.view === 'search') {
    await runSearch(true)
    return
  }
  if (state.view === 'chat') {
    await loadChat(true)
    return
  }
  if (state.view === 'dupes') {
    await Promise.all([loadDuplicates(), loadSimilarGroups(), loadCleanupLog()])
    return
  }
  if (state.view === 'settings') {
    renderSettings()
    await Promise.all([loadCleanup(), loadCloud()])
  }
  // 概览已由 loadStats 刷新；其他视图进入时会因为缓存已清空而自动重拉
}

let platformSwitching = false

async function switchPlatform(platform) {
  if (!platform || platform === state.platform || platformSwitching) return
  platformSwitching = true
  try {
    const data = await api('/api/platform', { method: 'POST', body: JSON.stringify({ platform }) })
    if (!data || data.ok === false) {
      toast((data && data.message) || '切换平台失败', 'error')
      return
    }
    const next = data.platform || platform
    if (next === state.platform) return
    // 先把正在进行的 AI 回答停掉，避免旧平台的回复写进新平台的对话
    resetAssistantForPlatform(next)
    state.platform = next
    resetPlatformCaches()
    closeDetail()
    closeSimilarPanel()
    renderPlatform()
    await Promise.all([loadRoots(), loadStats(), loadSettings()])
    await refreshPlatformView()
    toast(`已切换到 ${platformName()}，索引与设置各自独立`)
    if (state.stats && !state.stats.total) {
      toast(`还没有 ${platformName()} 索引，正在扫描…`, 'info')
      startScan(false, true)
    }
  } finally {
    platformSwitching = false
  }
}

function setView(view, push = true) {
  state.view = view
  $$('.view').forEach((node) => node.classList.toggle('active', node.id === `view-${view}`))
  $$('.nav-item').forEach((node) => node.classList.toggle('active', node.dataset.view === view))
  if (push && location.hash !== `#/${view}`) history.replaceState(null, '', `#/${view}`)
  if (view === 'overview') loadStats()
  if (view === 'dupes') {
    loadDuplicates()
    loadSimilarGroups()
    loadDocSim()
    loadCleanupLog()
  }
  if (view === 'chat' && !state.chatLoaded) loadChat()
  if (view === 'checkup') loadCheckup()
  if (view === 'assistant') initAssistant()
  if (view === 'settings') loadCleanup()
  if (view === 'settings') {
    renderSettings()
    loadCloud()
  }
  if (view === 'search') {
    $('#globalSearch').focus()
    if (!state.items.length) runSearch(true)
  }
}

/* ------------------------------------------------------------------ 概览 */
async function loadStats() {
  const requestPlatform = state.platform
  const data = await api('/api/stats')
  if (!data || data.ok === false) return
  // 平台已经切走：旧请求晚到也不能覆盖新平台的统计
  if (requestPlatform !== state.platform) return
  state.stats = data
  state.version = data.version || state.version
  // 平台只由左上角切换按钮决定：旧的「在途」stats 响应不能把界面拉回上一个平台
  if (data.platforms) {
    state.platforms = Object.fromEntries(data.platforms.map((item) => [item.key, item]))
  }
  $('#versionText').textContent = `v${state.version}`
  $('#aboutVersion').textContent = `v${state.version}`
  renderPlatform()

  if (data.just_updated && !state.justUpdated) {
    state.justUpdated = true
    state.previousVersion = data.previous_version || ''
    openChangelog({ version: state.version, updated: true })
  }

  $('#statTotal').textContent = fmtNum(data.total)
  $('#statSize').textContent = fmtSize(data.total_size)
  $('#statText').textContent = fmtNum(data.text_indexed)
  $('#statRoots').textContent = fmtNum((data.by_root || []).length)
  $('#statTotalFoot').textContent = `个附件已入库 · ${(data.by_category || []).length} 类`
  $('#statSizeFoot').textContent = `平均 ${fmtSize(data.total ? data.total_size / data.total : 0)} / 份`
  $('#overviewSub').textContent = data.last_scan_text
    ? `最近一次索引：${data.last_scan_text}${data.by_account && data.by_account[0] ? ` · 账号 ${accountLabel(data.by_account[0].account)}` : ''}`
    : '还没有索引，点击右上角「扫描索引」开始'

  renderTypeBars(data.by_category || [])
  renderTimeline(data.timeline || [])
  renderRoots(data.by_root || [])
  renderMediaStatus(data)
  const missing = Number(data.missing || 0)
  const badge = $('#checkupBadge')
  if (badge) {
    badge.hidden = !missing
    badge.textContent = missing
  }
  loadRecent()
  updateStatus()
}

function renderTypeBars(categories) {
  const box = $('#typeBars')
  const max = Math.max(1, ...categories.map((c) => c.count))
  if (!categories.length) {
    box.innerHTML = `<div class="empty" style="padding:26px"><strong>还没有数据</strong><p>扫描后这里会显示文档、图片、视频的分布</p></div>`
    return
  }
  box.innerHTML = categories
    .map(
      (cat) => `
      <div class="type-row">
        <span class="type-name"><i></i>${esc(cat.category)}</span>
        <div class="type-track"><b style="width:${Math.max(4, (cat.count / max) * 100)}%"></b></div>
        <span class="type-num">${fmtNum(cat.count)} · ${fmtSize(cat.size)}</span>
      </div>`,
    )
    .join('')
  $('#typeHint').textContent = `共 ${fmtNum(categories.reduce((sum, c) => sum + c.count, 0))} 个`
}

function renderTimeline(timeline) {
  const box = $('#timeline')
  const map = new Map((timeline || []).map((row) => [row.ym, row]))
  const now = new Date()
  const rows = []
  for (let i = 11; i >= 0; i -= 1) {
    const date = new Date(now.getFullYear(), now.getMonth() - i, 1)
    const ym = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
    rows.push({ ym, count: (map.get(ym) || {}).count || 0 })
  }
  const max = Math.max(1, ...rows.map((r) => r.count))
  box.innerHTML = rows
    .map(
      (row) => `
      <div class="tl-col ${row.count ? '' : 'is-empty'}" title="${esc(row.ym)} · ${fmtNum(row.count)} 个">
        <i style="height:${row.count ? Math.max(8, (row.count / max) * 96) : 4}px"></i>
        <span>${esc(row.ym.slice(5))}月</span>
      </div>`,
    )
    .join('')
}

function renderRoots(roots) {
  const box = $('#rootList')
  if (!roots.length) {
    box.innerHTML = `<div class="empty" style="padding:24px"><strong>未发现数据目录</strong><p>请在设置里手动添加${platformName()}数据目录</p></div>`
    return
  }
  box.innerHTML = roots
    .map(
      (root) => `
      <div class="root-item">
        <div class="root-path">${esc(root.root)}</div>
        <div class="root-tags">
          <span class="tag green">${fmtNum(root.count)} 个文件</span>
          <span class="tag">${fmtSize(root.size)}</span>
        </div>
      </div>`,
    )
    .join('')
}

async function loadRecent() {
  const requestPlatform = state.platform
  const data = await api('/api/search?size=7&sort=mtime_desc&page=1')
  if (requestPlatform !== state.platform) return
  const box = $('#recentList')
  if (!data.items || !data.items.length) {
    box.innerHTML = `<div class="empty" style="padding:24px"><strong>暂无文件</strong><p>扫描${platformName()}数据目录后显示</p></div>`
    return
  }
  box.innerHTML = data.items
    .map(
      (item) => `
      <div class="recent-item" data-id="${item.id}">
        <span class="type-icon ${esc(item.category)}" style="width:32px;height:32px;border-radius:9px">${icon(ICONS[item.category] || 'i-files')}</span>
        <span class="recent-name">${esc(item.display_name || item.name)}</span>
        <span class="recent-meta">${esc(item.mtime_text)}</span>
      </div>`,
    )
    .join('')
  $$('.recent-item', box).forEach((node) => {
    node.addEventListener('click', () => openDetail(Number(node.dataset.id)))
  })
}

/* ------------------------------------------------------------------ 检索 */
let searchTimer = null
let lastSearchTrack = 0

function scheduleSearch() {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => runSearch(true), 220)
}

async function runSearch(resetPage = true) {
  const startedAt = Date.now()
  if (resetPage) state.page = 1
  const params = new URLSearchParams({
    q: state.q,
    category: state.category,
    from: state.from,
    to: state.to,
    sort: state.sort,
    page: String(state.page),
    size: String(state.size),
  })
  if (state.favOnly) params.set('fav', '1')
  if (state.groupConv) params.set('group', 'conv')
  if (state.conv) params.set('conv', state.conv)
  const requestPlatform = state.platform
  const data = await api(`/api/search?${params.toString()}`)
  // 平台已经切走：旧结果不能写进新平台的列表
  if (requestPlatform !== state.platform) return
  if (!data || data.ok === false) {
    toast(data.message || '检索失败', 'error')
    return
  }
  // 输入时会连续触发，5 秒内只上报一次，避免刷爆统计
  if (state.q.trim() && Date.now() - lastSearchTrack > 5000) {
    lastSearchTrack = Date.now()
    track('search', { platform: state.category || '全部', result: 'ok', durationMs: Date.now() - startedAt })
  }
  state.items = data.items || []
  state.total = data.total || 0
  state.pages = data.pages || 1
  state.engine = data.engine || ''
  state.facets = data.facets || []
  state.parsed = data.parsed || null
  renderResults()
}

function renderResults() {
  const list = $('#resultList')
  const q = state.q
  const selected = state.selected

  $('#searchTitle').textContent = q ? `“${q}”` : '文件检索'
  $('#searchSub').textContent = q
    ? `同时匹配文件名与文档正文${state.category ? ` · 仅看${state.category}` : ''}`
    : '输入关键词，同时搜索文件名与文档正文'
  $('#resultCount').textContent = q
    ? `${fmtNum(state.total)} 个结果`
    : `共 ${fmtNum(state.total)} 个文件`
  $('#searchEngine').textContent =
    q && state.total
      ? state.engine === 'fts'
        ? '全文索引命中'
        : state.engine === 'fts_loose'
          ? '模糊匹配（二元组扩展）'
          : '包含匹配'
      : ''

  $('#selectionBar').hidden = selected.size === 0
  $('#selectionText').textContent = `已选择 ${selected.size} 个文件`
  $('#pager').hidden = state.pages <= 1
  $('#pageInfo').textContent = `${state.page} / ${state.pages}`
  $('#prevPage').disabled = state.page <= 1
  $('#nextPage').disabled = state.page >= state.pages

  // 按会话聚合：顶部给出「哪个会话命中最多」，点一下只看这个会话
  const facets = $('#convFacets')
  if (facets) {
    const rows = state.facets || []
    const show = state.groupConv && rows.length
    facets.hidden = !show
    if (show) {
      const active = state.conv || ''
      facets.innerHTML =
        `<button class="chip ${active ? '' : 'active'}" data-conv="">全部会话</button>` +
        rows
          .map(
            (row) =>
              `<button class="chip ${active === row.conv ? 'active' : ''}" data-conv="${esc(row.conv)}">${esc(row.label)}<b>${fmtNum(row.count)}</b></button>`,
          )
          .join('')
      $$('[data-conv]', facets).forEach((btn) =>
        btn.addEventListener('click', () => {
          state.conv = btn.dataset.conv || ''
          runSearch(true)
        }),
      )
    }
  }

  if (!state.items.length) {
    list.innerHTML = `
      <div class="empty">
        <div class="empty-icon">${icon(q ? 'i-search' : 'i-files')}</div>
        <strong>${q ? '没有找到匹配的文件' : '索引里还没有文件'}</strong>
        <p>${q ? '试试更短的关键词，或放宽类型与时间筛选' : '点击右上角「扫描索引」开始建立本地索引'}</p>
      </div>`
    return
  }

  list.innerHTML = state.items
    .map((item) => {
      const isSelected = selected.has(item.id)
      const badges = []
      if (item.has_text) badges.push('<span class="tag green">正文已索引</span>')
      if (item.pinyin_hit) badges.push('<span class="tag muted-tag">拼音命中</span>')
      if (item.semantic_score) badges.push(`<span class="tag green">语义相关 ${Math.round(item.semantic_score * 100)}%</span>`)
      if (item.archive_count) badges.push(`<span class="tag muted-tag">压缩包 ${fmtNum(item.archive_count)} 个文件</span>`)
      if (item.sender) badges.push(`<span class="tag muted-tag">${esc(item.sender)} 发的</span>`)
      if (item.category === '图片') {
        if (item.thumb) badges.push('<span class="tag green">已解密</span>')
        else badges.push('<span class="tag muted-tag">待识别</span>')
      }
      if (item.category === '视频' && item.cover) badges.push('<span class="tag muted-tag">封面可预览</span>')
      const meta = [
        `<span class="tag">${esc(item.category)}</span>`,
        ...badges,
        item.conv_label ? `<span class="tag muted-tag">${esc(item.conv_label)}</span>` : '',
        item.tags ? `<span class="tag green">${esc(item.tags)}</span>` : '',
        `<span>${fmtSize(item.size)}</span>`,
        '<span class="dot-sep"></span>',
        `<span>${esc(item.mtime_text || '未知时间')}</span>`,
        '<span class="dot-sep"></span>',
        `<span>${esc(accountLabel(item.account))}</span>`,
      ]
        .filter(Boolean)
        .join('')
      const snippet = item.snippet
        ? `<div class="result-snippet">${highlight(item.snippet, q)}</div>`
        : item.category === '图片' && !item.thumb
          ? `<div class="result-snippet">图片已加密，识别后可预览并搜索图片文字</div>`
          : item.archive_count && q
            ? `<div class="result-snippet">命中压缩包内文件名，点开可看清单</div>`
            : ''
      const cover = item.thumb
        ? `<img src="/api/preview?id=${item.id}" alt="" loading="lazy" style="width:44px;height:44px;object-fit:cover;border-radius:10px" />`
        : item.cover
          ? `<img src="/api/preview?id=${item.id}" alt="" loading="lazy" style="width:44px;height:44px;object-fit:cover;border-radius:10px" />`
          : ''
      const similarBtn =
        item.category === '图片'
          ? `<button class="icon-btn" data-act="similar" data-id="${item.id}" title="找相似图片">${icon('i-image')}</button>`
          : ''
      const remote = Boolean(item.remote)
      const actions = remote
        ? `<span class="tag amber">${esc(item.device || '其他设备')} · 只读</span>`
        : `<button class="icon-btn ${item.fav ? 'fav-on' : ''}" data-act="fav" data-id="${item.id}" title="${item.fav ? '取消收藏' : '收藏'}">${icon('i-star')}</button>
            ${similarBtn}
            <button class="icon-btn" data-act="open" data-id="${item.id}" title="打开">${icon('i-open')}</button>
            <button class="icon-btn" data-act="reveal" data-id="${item.id}" title="在资源管理器中定位">${icon('i-folder')}</button>
            <button class="icon-btn" data-act="copy" data-id="${item.id}" title="复制路径">${icon('i-copy')}</button>`
      return `
        <div class="result-card ${isSelected ? 'selected' : ''} ${remote ? 'is-remote' : ''}" data-id="${item.id}" data-remote="${remote ? '1' : '0'}">
          ${remote ? '<span class="check placeholder"></span>' : `<button class="check" data-check="${item.id}" aria-label="选择">${icon('i-check')}</button>`}
          ${remote ? `<span class="type-icon ${esc(item.category)}">${icon(ICONS[item.category] || 'i-files')}</span>` : cover || `<span class="type-icon ${esc(item.category)}">${icon(ICONS[item.category] || 'i-files')}</span>`}
          <div class="result-main">
            <div class="result-title"><span class="result-name">${highlight(item.display_name || item.name, q)}</span></div>
            ${snippet}
            <div class="result-meta">${meta}</div>
          </div>
          <div class="result-actions">${actions}</div>
        </div>`
    })
    .join('')

  $$('.result-card', list).forEach((card) => {
    const id = Number(card.dataset.id)
    card.addEventListener('click', (event) => {
      if (event.target.closest('[data-check]') || event.target.closest('[data-act]')) return
      if (card.dataset.remote === '1') {
        toast('这是其他设备的文件，本机没有原文件')
        return
      }
      openDetail(id)
    })
    const check = $('[data-check]', card)
    if (check) {
      check.addEventListener('click', (event) => {
        event.stopPropagation()
        toggleSelect(id)
      })
    }
  })
  $$('.result-actions [data-act]', list).forEach((btn) => {
    btn.addEventListener('click', (event) => {
      event.stopPropagation()
      const id = Number(btn.dataset.id)
      const act = btn.dataset.act
      if (act === 'open') openFile(id)
      if (act === 'reveal') revealFile(id)
      if (act === 'copy') copyPath(id)
      if (act === 'fav') toggleFav(id)
      if (act === 'similar') openSimilarPanel(id)
    })
  })
}

async function toggleFav(id) {
  const item = state.items.find((row) => row.id === id) || {}
  const next = !item.fav
  const data = await api('/api/marks', { method: 'POST', body: JSON.stringify({ id, fav: next }) })
  if (!data || data.ok === false) {
    toast((data && data.message) || '收藏失败', 'error')
    return
  }
  item.fav = Boolean(data.fav)
  if (state.detailId === id) {
    // 详情面板不改，回到列表即可
  }
  renderResults()
  toast(next ? '已收藏' : '已取消收藏')
}

async function openSimilarPanel(id) {
  const panel = $('#similarPanel')
  if (!panel) return
  const detail = $('#detailPanel')
  if (detail && !detail.hidden) {
    detail.hidden = true
    state.detailId = null
  }
  panel.hidden = false
  $('#overlay').hidden = false
  $('#similarName').textContent = '正在比对画面指纹…'
  $('#similarItems').innerHTML = ''
  const data = await api(`/api/similar?id=${id}`)
  if (!data || data.ok === false) {
    $('#similarName').textContent = '无法比对'
    $('#similarItems').innerHTML = `<div class="empty" style="padding:18px"><p>${esc((data && data.message) || '没有找到相似图片')}</p></div>`
    return
  }
  const source = data.source || {}
  $('#similarName').textContent = source.display_name || source.name || `文件 #${id}`
  $('#similarHint').textContent = `按画面指纹比对，距离越小越像；最多显示 ${data.items ? data.items.length : 0} 个`
  const items = data.items || []
  if (!items.length) {
    $('#similarItems').innerHTML = `<div class="empty" style="padding:18px"><p>没有找到画面相近的图片</p></div>`
    return
  }
  $('#similarItems').innerHTML = items
    .map(
      (item) => `<div class="mini-row">
        <img src="/api/preview?id=${item.id}" alt="" loading="lazy" class="mini-thumb" />
        <div class="mini-main"><strong>${esc(item.name)}</strong><span>${esc(item.mtime_text || '')} · ${fmtSize(item.size)} · 相似度距离 ${item.distance}</span></div>
        <button class="icon-btn" data-sim-open="${item.id}" title="打开">${icon('i-open')}</button>
        <button class="icon-btn" data-sim-reveal="${item.id}" title="定位">${icon('i-folder')}</button>
      </div>`,
    )
    .join('')
  $$('[data-sim-open]', $('#similarItems')).forEach((btn) =>
    btn.addEventListener('click', () => openFile(Number(btn.dataset.simOpen))),
  )
  $$('[data-sim-reveal]', $('#similarItems')).forEach((btn) =>
    btn.addEventListener('click', () => revealFile(Number(btn.dataset.simReveal))),
  )
}

function closeSimilarPanel() {
  $('#similarPanel').hidden = true
  $('#overlay').hidden = true
}

function toggleSelect(id) {
  if (state.selected.has(id)) state.selected.delete(id)
  else state.selected.add(id)
  renderResults()
}

async function openFile(id) {
  const item = state.items.find((row) => row.id === id)
  const data = await api('/api/open', { method: 'POST', body: JSON.stringify({ id }) })
  if (!data.ok) toast(data.message || '打开失败', 'error')
  else track('open_file', { platform: item ? item.category : '' })
}

async function revealFile(id) {
  const data = await api('/api/reveal', { method: 'POST', body: JSON.stringify({ id }) })
  if (!data.ok) toast(data.message || '定位失败', 'error')
}

async function copyPath(id) {
  const data = await api('/api/copy_path', { method: 'POST', body: JSON.stringify({ id }) })
  if (!data.ok) {
    toast(data.message || '读取路径失败', 'error')
    return
  }
  try {
    await navigator.clipboard.writeText(data.path)
    toast('路径已复制')
  } catch {
    toast('复制失败，请手动选择路径', 'error')
  }
}

/* ------------------------------------------------------------------ 详情 */
async function openDetail(id) {
  const requestPlatform = state.platform
  const data = await api(`/api/file?id=${id}`)
  if (requestPlatform !== state.platform) return
  if (!data.ok) {
    toast(data.message || '文件不存在', 'error')
    return
  }
  state.detailId = id
  const similar = $('#similarPanel')
  if (similar && !similar.hidden) closeSimilarPanel()
  const panel = $('#detailPanel')
  panel.hidden = false
  $('#overlay').hidden = false
  $('#detailKind').textContent = data.category
  $('#detailName').textContent = data.display_name || data.name

  const preview = $('#detailPreview')
  preview.style.display = ''
  if (data.cover) {
    preview.innerHTML = `<img src="/api/preview?id=${data.id}" alt="视频封面" />`
  } else if (data.category === '图片' && data.thumb) {
    preview.innerHTML = `<img src="/api/media/orig?id=${data.id}" alt="图片预览" />`
  } else if (data.category === '图片') {
    const needKey = data.media_state === 'need_key' || !data.media_state
    preview.innerHTML = `<div style="text-align:center;padding:18px">
      ${icon('i-image')}
      <div style="font-size:12.5px;margin-top:8px;color:#8a968f">${
        needKey ? '图片已加密，需要先提取微信图片密钥' : '这张图片暂时无法解密'
      }</div>
      <div class="key-steps">
        1. 打开微信，点开任意聊天里的两张图片，看到大图<br>
        2. 微信不要关，回到这里点下面按钮<br>
        3. 仍失败就手动粘贴 32 位密钥（设置 → 图片与视频）
      </div>
      <button class="btn ghost sm" style="margin-top:10px" id="detailExtractKey">提取密钥并识别</button>
    </div>`
  } else {
    preview.style.display = 'none'
    preview.innerHTML = ''
  }

  // 文档内嵌预览：PDF 用 Chromium 自带查看器，Office 用已抽取的正文
  const docBox = $('#detailDoc')
  if (docBox) {
    docBox.hidden = true
    docBox.innerHTML = ''
    const ext = String(data.ext || '').toLowerCase().replace('.', '')
    if (ext === 'pdf' && data.alive !== false) {
      const token = WXS_TOKEN ? `&token=${encodeURIComponent(WXS_TOKEN)}` : ''
      docBox.hidden = false
      docBox.innerHTML = `<iframe src="/api/file/raw?id=${data.id}&inline=1${token}#toolbar=1" title="PDF 预览"></iframe>`
    } else if (data.category === '文档' && data.alive !== false) {
      const extra = data.text_state === 'partial'
        ? '老版本二进制格式按正文流解析，文字可能有个别缺漏，建议核对原文件。'
        : data.text_state === 'conv'
          ? '这份正文由本机 Office 转换后抽取，排版可能与原文件不同。'
          : ''
      docBox.hidden = false
      docBox.innerHTML = `<div class="doc-fallback">${data.has_text ? `已抽取 ${fmtNum(data.body ? data.body.length : 0)} 字正文，可以在下方「正文摘录」点「查看全文」直接读，不用打开外部程序。${extra}` : '这份文档暂时没有可预览的正文，可以点「打开」用系统默认程序查看。'}</div>`
    }
  }
  state.detailBody = data.body || data.ocr_text || ''
  const fullBtnSlot = $('#detailFullText')
  if (fullBtnSlot) {
    fullBtnSlot.hidden = !state.detailBody || state.detailBody.length <= 900
    fullBtnSlot.textContent = '查看全文'
  }

  const textNote = data.text_state === 'partial'
    ? '（老版本格式，解析质量一般）'
    : data.text_state === 'conv'
      ? '（本机转换后抽取）'
      : ''
  const rows = [
    ['类型', `${data.category}${data.ext ? ` · ${data.ext.toUpperCase()}` : ''}`],
    ['大小', fmtSize(data.size)],
    ['时间', data.mtime_text || '未知'],
    ['归档', data.ym || '—'],
    ['账号', accountLabel(data.account)],
    ['正文', data.has_text ? `已索引 ${fmtNum(data.body ? data.body.length : 0)} 字${textNote}` : '未抽取正文'],
  ]
  if (data.category === '图片' && data.width && data.height) {
    rows.push(['尺寸', `${data.width} × ${data.height}`])
  }
  if (data.ocr_text) rows.push(['OCR', `识别到 ${fmtNum(data.ocr_text.length)} 字`])
  if (data.sender) rows.push(['发送者', data.sender])
  $('#detailMeta').innerHTML = rows.map(([k, v]) => `<span>${esc(k)}</span><span>${esc(v)}</span>`).join('')
  $('#detailPath').textContent = data.path

  const archiveSection = $('#detailArchiveSection')
  if (archiveSection) {
    const entries = data.archive || []
    if (!entries.length) {
      archiveSection.hidden = true
      $('#detailArchive').innerHTML = ''
    } else {
      archiveSection.hidden = false
      $('#detailArchiveCount').textContent = `共 ${fmtNum(data.archive_total || entries.length)} 个文件`
      $('#detailArchive').innerHTML = entries
        .map(
          (entry) => `<div class="check-row">
            <div class="name">${esc(entry.entry)}</div>
            <span class="muted">${entry.size ? fmtSize(entry.size) : ''}</span>
          </div>`,
        )
        .join('')
    }
  }

  const section = $('#detailTextSection')
  state.detailFull = false
  const excerptBox = $('#detailExcerpt')
  if (excerptBox) excerptBox.classList.remove('is-full')
  if (data.body && data.category === '文档') {
    section.hidden = false
    const q = state.q.trim()
    let start = 0
    const index = q ? data.body.toLowerCase().indexOf(q.toLowerCase()) : -1
    if (index > 120) start = index - 120
    const excerpt = data.body.slice(start, start + 900)
    $('#detailExcerpt').innerHTML = highlight((start > 0 ? '…' : '') + excerpt + (start + 900 < data.body.length ? '…' : ''), q)
  } else if (data.ocr_text) {
    section.hidden = false
    $('#detailExcerpt').innerHTML =
      `<span class="muted">图片 OCR 文字</span><br>${highlight(data.ocr_text.slice(0, 1200), state.q.trim())}`
  } else {
    section.hidden = true
  }

  // 来源消息：优先精确关联，其次「会话 + 时间窗」候选
  const msgSection = $('#detailMsgSection')
  const msgBox = $('#detailMsgs')
  const messages = data.messages || []
  if (msgSection && msgBox) {
    if (!messages.length) {
      msgSection.hidden = true
      msgBox.innerHTML = ''
    } else {
      msgSection.hidden = false
      msgBox.innerHTML = messages
        .map(
          (m) => `<div class="check-row">
            <span class="state-tag" style="background:${m.candidate ? '#fff4e2' : '#e8f9f0'};color:${m.candidate ? '#9a6b16' : '#0a7f47'}">${m.candidate ? '可能' : '来源'}</span>
            <div class="name"><strong>${esc(m.sender || '')}</strong> · ${esc((m.text || '').slice(0, 46))}</div>
            <span class="muted">${esc(m.ts_text)}</span>
            <button class="link-btn" data-goto-msg="${esc(m.uid)}" data-session="${esc(m.session)}" data-label="${esc(m.session_label)}">看上下文</button>
          </div>`,
        )
        .join('')
      $$('[data-goto-msg]', msgBox).forEach((btn) =>
        btn.addEventListener('click', () => {
          closeDetail()
          setView('chat')
          openChat(btn.dataset.session, btn.dataset.label, btn.dataset.gotoMsg)
        }),
      )
    }
  }

  const fullBtn = $('#detailFullText')
  if (fullBtn) {
    fullBtn.onclick = () => {
      state.detailFull = !state.detailFull
      if (state.detailFull) {
        $('#detailExcerpt').innerHTML = highlight(state.detailBody.slice(0, 30000), state.q.trim())
        excerptBox.classList.add('is-full')
        fullBtn.textContent = '收起'
      } else {
        fullBtn.textContent = '查看全文'
        openDetail(id)
      }
    }
  }

  const keyBtn = $('#detailExtractKey')
  if (keyBtn) {
    keyBtn.onclick = async () => {
      keyBtn.disabled = true
      keyBtn.textContent = '正在读取密钥…'
      const result = await api('/api/key/extract', { method: 'POST', body: '{}' })
      if (!result.ok) {
        alert(`没有读到密钥。\n\n正确操作：\n1. 打开微信，点开任意聊天里的两张图片，看到大图；\n2. 微信不要关；\n3. 回到这里再点「提取密钥」。\n\n仍然失败的话：设置 → 图片与视频 → 手动填写 32 位十六进制密钥。`)
        keyBtn.disabled = false
        keyBtn.textContent = '重试提取'
        return
      }
      toast('密钥已获取，正在解密并识别…')
      setTimeout(() => openDetail(id), 2500)
    }
  }

  $('#detailOpen').onclick = () => openFile(data.id)
  $('#detailReveal').onclick = () => revealFile(data.id)
  $('#detailCopy').onclick = () => copyPath(data.id)
  $('#detailExport').onclick = () => exportFiles([data.id])
}

function closeDetail() {
  $('#detailPanel').hidden = true
  $('#overlay').hidden = true
  state.detailId = null
}

/* ------------------------------------------------------------------ 导出 */
async function chooseFolder() {
  if (window.wxs && window.wxs.chooseFolder) {
    return window.wxs.chooseFolder()
  }
  const value = window.prompt('导出到哪个文件夹？请输入完整路径')
  return value || null
}

async function chooseFile(options) {
  if (window.wxs && window.wxs.chooseFile) {
    return window.wxs.chooseFile(options || {})
  }
  const value = window.prompt('请输入文件完整路径')
  return value || null
}

/* ------------------------------------------------------- 跨设备与收藏同步 */
async function loadDeviceList() {
  const box = $('#deviceList')
  if (!box) return
  const requestPlatform = state.platform
  const data = await api('/api/device/list')
  if (requestPlatform !== state.platform) return
  const devices = (data && data.items) || []
  box.innerHTML = devices.length
    ? devices
        .map(
          (item) => `<div class="mini-row"><span class="type-icon files">${icon('i-layer')}</span>
          <div class="mini-main"><strong>${esc(item.device)}</strong><span>${fmtNum(item.count)} 个文件 · ${fmtChatTime(item.imported_at)} 导入</span></div></div>`,
        )
        .join('')
    : ''
}

async function deviceExport() {
  const target = await chooseFolder()
  if (!target) return
  toast('正在生成索引快照…')
  const data = await api('/api/device/export', { method: 'POST', body: JSON.stringify({ target }) })
  toast(data && data.ok ? `已导出快照：${data.path}` : (data && data.message) || '导出失败', data && data.ok ? 'ok' : 'error')
  if (data && data.ok) loadDeviceList()
}

async function deviceImport() {
  const path = await chooseFile()
  if (!path) return
  toast('正在合并索引…')
  const data = await api('/api/device/import', { method: 'POST', body: JSON.stringify({ path }) })
  toast(data && data.ok ? `已导入 ${fmtNum(data.count || 0)} 条记录（来自 ${data.device || '其他设备'}）` : (data && data.message) || '导入失败', data && data.ok ? 'ok' : 'error')
  if (data && data.ok) loadDeviceList()
}

async function marksExport() {
  const data = await api('/api/marks')
  if (!data || data.ok === false) {
    toast('导出失败', 'error')
    return
  }
  const items = data.items || []
  if (!items.length) {
    toast('还没有收藏与标签')
    return
  }
  const blob = new Blob([JSON.stringify({ type: 'chatseek-marks', version: 1, items }, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `chatseek-marks-${new Date().toISOString().slice(0, 10)}.json`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
  toast(`已导出 ${items.length} 条收藏与标签`)
}

async function marksImport() {
  const path = await chooseFile({ title: '选择收藏与标签文件', filters: [{ name: 'JSON', extensions: ['json'] }] })
  if (!path) return
  toast('正在导入收藏与标签…')
  const data = await api('/api/marks/import', { method: 'POST', body: JSON.stringify({ path }) })
  toast(data && data.ok ? `已匹配 ${fmtNum(data.applied || 0)} 条，未匹配 ${fmtNum(data.missing || 0)} 条` : (data && data.message) || '导入失败', data && data.ok ? 'ok' : 'error')
  if (data && data.ok) runSearch(true)
}

async function exportFiles(ids) {
  if (!ids.length) {
    toast('请先选择文件', 'error')
    return
  }
  const target = await chooseFolder()
  if (!target) return
  const layout = ($('#exportLayout') || {}).value || 'flat'
  const zip = Boolean($('#exportZip') && $('#exportZip').checked)
  toast(zip ? `正在打包 ${ids.length} 个文件…` : `正在导出 ${ids.length} 个文件…`)
  const data = await api('/api/export', { method: 'POST', body: JSON.stringify({ ids, target, layout, zip }) })
  if (!data.ok) {
    toast(data.message || '导出失败', 'error')
    return
  }
  const failed = data.failed && data.failed.length ? `，${data.failed.length} 个失败` : ''
  toast(zip ? `已打包 ${data.copied} 个文件：${data.target}${failed}` : `已导出 ${data.copied} 个文件${failed}`)
  track('export', { result: 'ok' })
}

/* ------------------------------------------------------------------ 重复文件 */
async function loadDuplicates(verify = false) {
  const requestPlatform = state.platform
  const data = await api(verify ? '/api/dupes/exact' : '/api/duplicates')
  if (!data.ok) return
  // 平台已经切走：旧平台的重复文件不能写进新页面
  if (requestPlatform !== state.platform) return
  state.dupes = data
  const verified = !!data.verified
  $('#dupeBadge').hidden = !data.group_count
  $('#dupeBadge').textContent = data.group_count
  const cleanBtn = $('#cleanDupes')
  cleanBtn.disabled = !verified || !data.groups.length
  $('#dupeSummary').innerHTML = `
    <div><b>${fmtNum(data.group_count)}</b><span>组重复</span></div>
    <div><b>${fmtSize(data.wasted)}</b><span>可释放空间</span></div>
    <div class="grow" style="flex:1"></div>
    <span class="muted">${verified ? '已逐字节校验（SHA-256），清理时只删完全一致的文件' : '当前按大小 + 前 1MB 估算；点「逐字节校验」确认完全一致后才能清理'}</span>`
  const list = $('#dupeList')
  if (!data.groups.length) {
    list.innerHTML = `<div class="empty"><div class="empty-icon">${icon('i-layer')}</div><strong>没有发现重复文件</strong><p>同一个文件出现在多个会话或目录时会显示在这里</p></div>`
    return
  }
  list.innerHTML = data.groups
    .map((group, index) => {
      const files = group.items
        .map(
          (item, idx) => `
          <div class="dupe-file">
            ${verified && idx === 0 ? '<span class="tag green">保留</span>' : ''}
            <span class="type-icon ${esc(item.category)}" style="width:26px;height:26px;border-radius:7px">${icon(ICONS[item.category] || 'i-files')}</span>
            <span class="name" title="${esc(item.path)}">${esc(item.display_name || item.name)}</span>
            <span class="dir" title="${esc(item.dir)}">${esc(shortDir(item.dir))}</span>
            <span class="muted">${esc(item.mtime_text)}</span>
            <button class="icon-btn" data-open="${item.id}" title="打开">${icon('i-open')}</button>
          </div>`,
        )
        .join('')
      return `
        <div class="dupe-group">
          <div class="dupe-group-head">
            <strong>${fmtSize(group.size)} · ${group.count} 份</strong>
            <span class="tag ${verified ? 'green' : 'amber'}">${verified ? `SHA-256 ${group.sha256.slice(0, 10)}…` : `可省 ${fmtSize(group.wasted)}`}</span>
            <div class="grow"></div>
            ${verified ? `<button class="btn ghost sm" data-clean-group="${index}">保留第一份并清理其余</button>` : ''}
            <button class="btn ghost sm" data-export-group="${index}">导出这一组</button>
          </div>
          ${files}
        </div>`
    })
    .join('')

  $$('[data-open]', list).forEach((btn) =>
    btn.addEventListener('click', () => openFile(Number(btn.dataset.open))),
  )
  $$('[data-export-group]', list).forEach((btn) =>
    btn.addEventListener('click', () => exportFiles(data.groups[Number(btn.dataset.exportGroup)].items.map((i) => i.id))),
  )
  $$('[data-clean-group]', list).forEach((btn) =>
    btn.addEventListener('click', () => cleanDupeGroups([data.groups[Number(btn.dataset.cleanGroup)]]))
  )
}

async function cleanDupeGroups(groups) {
  const total = groups.reduce((sum, g) => sum + g.count - 1, 0)
  const size = groups.reduce((sum, g) => sum + g.wasted, 0)
  if (!total) return
  const ok = confirm(`将 ${total} 个重复文件移到回收站（每组保留最早收到的一份），释放约 ${fmtSize(size)}。\n回收站可以还原，确定继续？`)
  if (!ok) return
  const actions = groups.map((g) => ({ keep: g.items[0].id, remove: g.items.slice(1).map((i) => i.id) }))
  const data = await api('/api/cleanup/dupes', { method: 'POST', body: JSON.stringify({ actions }) })
  if (!data.ok) {
    toast(data.message || '清理失败', 'error')
    return
  }
  const skipped = data.skipped && data.skipped.length ? `，跳过 ${data.skipped.length} 个` : ''
  toast(`已清理 ${data.deleted} 个文件，释放 ${fmtSize(data.freed)}${skipped}`)
  track('cleanup', { platform: '重复文件' })
  await loadDuplicates(true)
  loadStats()
}

async function loadCleanup() {
  const requestPlatform = state.platform
  const data = await api('/api/cleanup/summary')
  if (!data.ok) return
  if (requestPlatform !== state.platform) return
  $('#zeroInfo').textContent = data.zero.count ? `${fmtNum(data.zero.count)} 个空文件，占不了空间但会让列表变乱` : '没有零字节文件'
  $('#oldInfo').textContent = data.old.count
    ? `${fmtNum(data.old.count)} 个，共 ${fmtSize(data.old.size)}（按修改时间判断）`
    : '没有符合条件的大文件'
  $('#cacheInfo').textContent = data.cache ? `缩略图与临时缓存共 ${fmtSize(data.cache)}，清理后会自动重建` : '暂无缓存'
  $('#cleanZeroBtn').disabled = !data.zero.count
  $('#cleanOldBtn').disabled = !data.old.count
  $('#cleanCacheBtn').disabled = !data.cache
  loadCleanupLog()
}

/* ------------------------------------------------------- 相似图片 / 清理记录 */
async function loadSimilarGroups() {
  const box = $('#similarList')
  if (!box) return
  box.innerHTML = `<p class="muted" style="padding:10px 0">正在比对画面指纹…</p>`
  const requestPlatform = state.platform
  const data = await api('/api/dupes/similar')
  if (requestPlatform !== state.platform) return
  if (!data || data.ok === false) {
    box.innerHTML = `<p class="muted">${esc((data && data.message) || '比对失败')}</p>`
    return
  }
  if (!data.indexed) {
    box.innerHTML = `<div class="mini-empty">还没有图片指纹。<button class="btn ghost sm" id="similarCompute">现在生成指纹</button></div>`
    bindSimilarCompute()
    return
  }
  const groups = data.groups || []
  if (!groups.length) {
    box.innerHTML = `<p class="muted" style="padding:6px 0">已比对 ${fmtNum(data.hashed || 0)} 张图片，没有发现画面高度相似的重复图</p>`
    return
  }
  const wasted = groups.reduce((sum, g) => sum + (g.count - 1) * (g.size || 0), 0)
  box.innerHTML =
    `<p class="muted" style="padding:4px 0">${groups.length} 组相似图片，清理其余副本可释放约 ${fmtSize(wasted)}</p>` +
    groups
      .map((group, index) => {
        const keep = group.items[0]
        const remove = group.items.slice(1)
        return `<div class="similar-group">
          <div class="similar-thumbs">
            ${group.items
              .map(
                (item, idx) => `<img src="/api/preview?id=${item.id}" alt="" loading="lazy" title="${esc(item.name)} · 距离 ${item.distance}" class="similar-thumb ${idx === 0 ? 'keep' : ''}" data-sim-item="${item.id}" />`,
              )
              .join('')}
          </div>
          <div class="similar-meta">
            <strong>${group.count} 张 · ${fmtSize(keep.size)}</strong>
            <span>保留最早的一张，其余 ${remove.length} 张可清理</span>
          </div>
          <div class="similar-actions">
            <button class="btn ghost sm" data-sim-keep="${keep.id}">查看</button>
            <button class="btn ghost sm" data-sim-clean="${index}">清理其余</button>
          </div>
        </div>`
      })
      .join('')
  $$('[data-sim-item]', box).forEach((img) =>
    img.addEventListener('click', () => openDetail(Number(img.dataset.simItem))),
  )
  $$('[data-sim-keep]', box).forEach((btn) =>
    btn.addEventListener('click', () => openFile(Number(btn.dataset.simKeep))),
  )
  $$('[data-sim-clean]', box).forEach((btn) =>
    btn.addEventListener('click', () => cleanSimilarGroup(groups[Number(btn.dataset.simClean)])),
  )
}

function bindSimilarCompute() {
  const btn = $('#similarCompute')
  if (!btn) return
  btn.addEventListener('click', async () => {
    btn.disabled = true
    btn.textContent = '生成中…'
    const data = await api('/api/phash/compute', { method: 'POST', body: '{}' })
    toast(data && data.ok ? `已生成 ${data.hashed || 0} 张图片指纹` : (data && data.message) || '生成失败', data && data.ok ? 'ok' : 'error')
    loadSimilarGroups()
  })
}

async function cleanSimilarGroup(group) {
  const remove = group.items.slice(1).map((item) => item.id)
  if (!remove.length) return
  const ok = confirm(`把 ${remove.length} 张画面相似的图片移到回收站（保留 ${group.items[0].name}）？\n清理记录里可以还原。`)
  if (!ok) return
  const data = await api('/api/cleanup/ids', { method: 'POST', body: JSON.stringify({ ids: remove, reason: '相似图片' }) })
  if (!data.ok) {
    toast(data.message || '清理失败', 'error')
    return
  }
  toast(`已清理 ${data.deleted} 张，释放 ${fmtSize(data.freed)}`)
  await loadSimilarGroups()
  loadCleanupLog()
  loadStats()
}

async function loadCleanupLog() {
  const box = $('#cleanupLog')
  if (!box) return
  const data = await api('/api/cleanup/log')
  if (!data || data.ok === false) {
    box.innerHTML = `<p class="muted">读取清理记录失败</p>`
    return
  }
  const runs = data.items || []
  if (!runs.length) {
    box.innerHTML = `<p class="muted" style="padding:6px 0">还没有清理记录。清理的文件会先进隔离区，30 天内可还原。</p>`
    return
  }
  box.innerHTML = runs
    .map((run) => {
      const restorable = Boolean(run.restorable)
      return `<div class="log-row">
        <div class="log-main">
          <strong>${esc(run.reason || '清理')} · ${fmtNum(run.count)} 个</strong>
          <span>${esc(run.time_text || '')} · ${fmtSize(run.size)}${restorable ? '' : ' · 已进回收站，无法在此还原'}</span>
        </div>
        ${restorable ? `<button class="btn ghost sm" data-restore="${esc(run.run_id)}">还原</button>` : ''}
        <button class="btn ghost sm danger" data-purge="${esc(run.run_id)}">彻底删除</button>
      </div>`
    })
    .join('')
  $$('[data-restore]', box).forEach((btn) =>
    btn.addEventListener('click', async () => {
      btn.disabled = true
      const data = await api('/api/cleanup/restore', { method: 'POST', body: JSON.stringify({ run: btn.dataset.restore }) })
      if (!data.ok) {
        toast(data.message || '还原失败', 'error')
        btn.disabled = false
        return
      }
      toast(`已还原 ${data.restored} 个文件`)
      loadCleanupLog()
      loadStats()
    }),
  )
  $$('[data-purge]', box).forEach((btn) =>
    btn.addEventListener('click', async () => {
      const ok = confirm('彻底删除后文件无法恢复，确定继续？')
      if (!ok) return
      const data = await api('/api/cleanup/purge', { method: 'POST', body: JSON.stringify({ run: btn.dataset.purge }) })
      toast(data && data.ok ? '已彻底删除' : (data && data.message) || '删除失败', data && data.ok ? 'ok' : 'error')
      loadCleanupLog()
    }),
  )
}

/* ------------------------------------------------------------------ 设置 */
async function loadRoots() {
  const requestPlatform = state.platform
  const data = await api('/api/roots')
  if (requestPlatform !== state.platform) return
  state.roots = data.roots || []
  renderSettings()
}

function renderSettings() {
  const box = $('#settingsRoots')
  if (!box) return
  if (!state.roots.length) {
    box.innerHTML = `<div class="empty" style="padding:24px"><strong>还没有${platformName()}数据目录</strong><p>可以手动添加，或让程序自动探测</p></div>`
    return
  }
  box.innerHTML = state.roots
    .map((root) => {
      const manual = root.source === '手动添加'
      return `
        <div class="settings-root">
          <span class="type-icon" style="width:34px;height:34px;border-radius:10px">${icon('i-folder')}</span>
          <div class="meta">
            <strong title="${esc(root.path)}">${esc(root.path)}</strong>
            <span>${esc(root.version)} · ${root.accounts.length} 个账号 · 已索引 ${fmtNum(root.indexed || 0)} 个</span>
          </div>
          <span class="tag ${root.manual ? 'green' : ''}">${esc(root.source)}</span>
          ${manual ? `<button class="btn ghost sm" data-remove="${esc(root.path)}">移除</button>` : ''}
        </div>`
    })
    .join('')
  $$('[data-remove]', box).forEach((btn) =>
    btn.addEventListener('click', async () => {
      const path = btn.dataset.remove
      const data = await api('/api/roots/remove', { method: 'POST', body: JSON.stringify({ path }) })
      if (data.ok) {
        state.roots = data.roots || []
        toast('已移除，重新扫描后生效')
        renderSettings()
        loadStats()
      }
    }),
  )
}

async function loadSettings() {
  const data = await api('/api/settings')
  state.settings = data.settings || {}
  $('#homePath').textContent = data.home || ''
  $('#scanOnStart').checked = !!state.settings.scan_on_start
  const autoIndex = $('#autoIndex')
  if (autoIndex) autoIndex.checked = state.settings.auto_index !== false
  loadDeviceList()
  const qqKeyInput = $('#qqKeyInput')
  if (qqKeyInput) {
    qqKeyInput.value = ''
    qqKeyInput.placeholder = state.settings.qq_key ? '密钥已保存（只存本机）' : '16 位密钥'
  }
  const ocr = $('#ocrEnabled')
  if (ocr) ocr.checked = state.settings.ocr_enabled !== false
  const semEnabled = $('#semanticEnabled')
  if (semEnabled) semEnabled.checked = state.settings.semantic !== false
  loadSemanticStatus()
}

let semanticTimer = 0

async function loadSemanticStatus() {
  const box = $('#semanticStatus')
  if (!box) return
  const data = await api('/api/semantic/status')
  if (!data) return
  const job = data.job || {}
  const badge = $('#semanticBadge')
  if (badge) {
    badge.textContent = !data.ready
      ? '未安装'
      : job.running
        ? '处理中'
        : data.indexed
          ? `已索引 ${fmtNum(data.indexed)}/${fmtNum(data.total)}`
          : '模型已就绪'
    badge.classList.toggle('warn', !data.ready)
  }
  const installBtn = $('#semanticInstallBtn')
  if (installBtn) {
    installBtn.disabled = Boolean(data.ready || job.running)
    installBtn.textContent = data.ready ? '模型已安装' : '下载并启用'
  }
  const buildBtn = $('#semanticBuildBtn')
  if (buildBtn) buildBtn.disabled = Boolean(!data.ready || job.running)
  box.textContent = job.running
    ? job.message || '处理中…'
    : data.ready
      ? `已索引 ${fmtNum(data.indexed)} / ${fmtNum(data.total)} 个文件 · 模型 ${data.model}`
      : `还没有下载模型；安装后会索引 ${fmtNum(data.total)} 个文件`
  const progress = $('#semanticProgress')
  if (job.running) {
    if (progress) {
      progress.hidden = false
      const bar = $('#semanticProgressBar')
      if (bar) bar.style.width = `${Math.max(2, job.percent || 0)}%`
    }
    if (!semanticTimer) {
      semanticTimer = setTimeout(() => {
        semanticTimer = 0
        loadSemanticStatus()
      }, 1200)
    }
  } else if (progress) {
    progress.hidden = true
  }
}

function renderMediaStatus(data) {
  const badge = $('#mediaBadge')
  if (!badge) return
  const images = (data.by_category || []).find((c) => c.category === '图片')
  const totalImages = images ? images.count : 0
  badge.textContent = totalImages ? `图片 ${fmtNum(data.media_done || 0)} / ${fmtNum(totalImages)} 已处理` : '暂无图片'
  const key = data.key || {}
  const keyStatus = $('#keyStatus')
  if (keyStatus) {
    keyStatus.textContent =
      state.platform === 'wecom'
        ? '企业微信的图片是普通图片，直接读取，不需要解密密钥'
        : state.platform === 'qq' || key.not_needed
          ? 'QQ 的图片是普通图片，直接读取，不需要解密密钥'
          : key.has_key
            ? `已获取密钥（${key.masked}），新图片会自动解密`
            : '程序已在后台自动尝试，你只要在微信里正常点开图片即可，不用点按钮；急用可点「立即重试」'
  }
  const enrich = data.enrich || {}
  const enrichStatus = $('#enrichStatus')
  if (enrichStatus) {
    enrichStatus.dataset.busy = enrich.running ? '1' : ''
    enrichStatus.textContent = enrich.running
      ? enrich.message || `正在识别 ${enrich.done || 0}/${enrich.total || 0}`
      : state.platform === 'qq'
        ? '生成 QQ 图片缩略图与 OCR 文字；QQ 图片无需解密'
        : state.platform === 'wecom'
          ? '生成企业微信图片缩略图与 OCR 文字；图片按普通格式读取'
          : enrich.message || '解密图片、生成缩略图与视频封面'
  }
}

/* ------------------------------------------------------------------ 进度状态 */
function updateStatus() {
  const progress = state.progress || {}
  const running = !!progress.running
  state.scanning = running
  const dot = $('#statusDot')
  const chip = $('#scanChip')
  const sideProgress = $('#sideProgress')
  const bar = $('#sideProgressBar')
  dot.className = 'dot'
  chip.hidden = !running
  sideProgress.hidden = !running

  if (running) {
    dot.classList.add('busy')
    const label =
      progress.stage === 'enumerate'
        ? `正在枚举目录 · 已发现 ${fmtNum(progress.total || 0)} 个`
        : `正在索引 ${fmtNum(progress.done || 0)} / ${fmtNum(progress.total || 0)}`
    $('#statusText').textContent = '建立索引中'
    const currentName = (progress.current || '').split(/[\\/]/).pop()
    $('#statusDetail').textContent =
      progress.stage === 'enumerate'
        ? label
        : `正在索引 ${fmtNum(progress.done)} / ${fmtNum(progress.total)}${currentName ? ` · ${currentName}` : ''}`
    $('#scanChipText').textContent = progress.stage === 'enumerate' ? '正在枚举目录…' : `索引 ${progress.percent || 0}%`
    bar.style.width = `${progress.percent || 0}%`
    $('#scanBtn').disabled = true
  } else {
    $('#scanBtn').disabled = false
    if (progress.stage === 'error') {
      dot.classList.add('error')
      $('#statusText').textContent = '索引失败'
      $('#statusDetail').textContent = progress.message || '请查看日志'
    } else if (progress.stage === 'cancelled') {
      $('#statusText').textContent = '已取消'
      $('#statusDetail').textContent = '可随时重新扫描'
    } else {
      $('#statusText').textContent = '索引就绪'
      $('#statusDetail').textContent = state.stats
        ? `${fmtNum(state.stats.total)} 个文件 · ${(state.stats.last_scan_text || '—').slice(5)}`
        : progress.message || '本地索引已加载'
    }
  }
}

async function pollProgress(first = false) {
  const data = await api('/api/progress')
  const wasRunning = state.progress && state.progress.running
  state.progress = data
  updateStatus()
  if (wasRunning && !data.running) {
    if (data.stage === 'done') toast(data.message || '索引完成')
    track('scan', {
      platform: state.scanMode || '',
      result: data.stage === 'error' ? 'fail' : 'ok',
      durationMs: state.scanStartedAt ? Date.now() - state.scanStartedAt : undefined,
    })
    state.scanStartedAt = 0
    loadStats()
    loadRoots()
    if (state.view === 'search' && state.q) runSearch(false)
  }
  if (first && !data.running && state.settings.scan_on_start) {
    const last = state.stats && state.stats.last_scan ? state.stats.last_scan : 0
    const stale = !state.stats || !state.stats.total || Date.now() / 1000 - last > 600
    if (stale) startScan(false, true)
  }
}

async function startScan(full = false, silent = false) {
  const data = await api('/api/scan/start', { method: 'POST', body: JSON.stringify({ full }) })
  if (!data.ok) {
    if (!silent) toast(data.message || '无法开始扫描', 'error')
    return
  }
  state.scanStartedAt = Date.now()
  state.scanMode = full ? '重建' : '增量'
  if (!silent) toast(`${platformName()}：${full ? '开始重建索引…' : '开始增量索引…'}`)
  setTimeout(() => pollProgress(), 300)
}

/* ------------------------------------------------------------------ 聊天记录 */
async function loadChat(force = false) {
  if (force) state.chatLoaded = false
  // 平台变了：右侧还留着上一个平台的会话内容，先彻底清空再连新平台
  if (state.chatPlatform !== state.platform) {
    state.chatCurrent = ''
    state.chatAccount = ''
    const head = $('#chatHead')
    if (head) head.textContent = '选择左侧会话查看消息'
    const msgs = $('#chatMsgs')
    if (msgs) msgs.innerHTML = ''
    const filter = $('#chatFilter')
    if (filter) filter.value = ''
  }
  $('#chatSub').textContent = '正在连接聊天库…'
  const requestPlatform = state.platform
  const data = await api(force ? '/api/chat/sessions?r=1' : '/api/chat/sessions')
  if (!data) return
  // 平台已经切走：旧会话不能覆盖新平台的列表
  if (requestPlatform !== state.platform) return
  state.chatLoaded = true
  state.chatPlatform = state.platform
  state.chatSessions = data.sessions || []
  state.chatAccount = data.account || ''
  fillChatExportSessions()
  pollChatIndex()
  const notice = $('#chatNotice')
  const layout = $('.chat-layout')
  if (state.platform === 'wecom') {
    $('#chatSub').textContent = '企业微信本期只读附件；聊天库不在本期范围'
    if (notice) {
      notice.hidden = false
      notice.innerHTML = `<span class="notice-icon">${icon('i-alert')}</span><div><strong>企业微信只做附件索引</strong>${esc(data.message || '')}${data.hint ? `<br>${esc(data.hint)}` : ''}<div class="notice-cond">文件、图片、视频与语音的检索、预览、清理照常可用；聊天记录留到后续版本。</div></div>`
    }
    if (layout) layout.classList.add('is-locked')
    renderChatSessions()
    return
  }
  if (state.platform === 'qq') {
    const account = data.account || ''
    if (data.ok) {
      if (notice) notice.hidden = true
      if (layout) layout.classList.remove('is-locked')
      $('#chatSub').textContent = `账号 ${data.account_name || account} · ${state.chatSessions.length} 个会话 · 只读，不上传`
      renderChatSessions()
      return
    }
    $('#chatSub').textContent = 'QQ 聊天记录只读；附件检索、图片、视频与语音不受影响'
    if (notice) {
      notice.hidden = false
      notice.innerHTML = `<span class="notice-icon">${icon('i-alert')}</span><div><strong>QQ 聊天记录未连接</strong>${esc(data.message || '')}${data.hint ? `<br>${esc(data.hint)}` : ''}${account ? `<br>账号：${esc(account)}` : ''}<div class="notice-cond">使用条件：首次提取密钥时 QQ 必须已登录并保持运行；密钥只存在 QQ 进程内存，QQ 关闭或未登录时只能检索附件。已保存密钥后可离线看历史。</div></div>`
    }
    if (layout) layout.classList.add('is-locked')
    renderChatSessions()
    return
  }
  if (notice) notice.hidden = true
  if (layout) layout.classList.remove('is-locked')
  const account = data.account_name || data.account || ''
  $('#chatSub').textContent = data.ok
    ? `账号 ${account} · ${state.chatSessions.length} 个会话 · 只读，不上传`
    : `未连接：${data.message || '请确认微信已登录并运行'}`
  renderChatSessions()
}

function renderChatSessions() {
  const box = $('#chatSessions')
  const kw = ($('#chatFilter').value || '').trim().toLowerCase()
  const list = state.chatSessions.filter((s) => {
    if (!kw) return true
    return [s.name, s.username, s.summary].some((value) => String(value || '').toLowerCase().includes(kw))
  })
  if (!list.length) {
    box.innerHTML = '<div class="chat-empty">没有匹配的会话</div>'
    return
  }
  box.innerHTML = list
    .map((s) => {
      const username = s.username || ''
      const name = s.name || username || '未知会话'
      const when = fmtChatTime(s.last_time)
      return `<button class="chat-item${state.chatCurrent === username ? ' active' : ''}" data-session="${esc(username)}" data-name="${esc(name)}">
        <div class="chat-item-top"><span class="chat-name" title="${esc(username ? `${name}（${username}）` : name)}">${esc(name)}</span><span class="chat-time">${esc(when)}</span></div>
        <div class="chat-item-sub">${esc(s.summary || '')}</div>
      </button>`
    })
    .join('')
  box.querySelectorAll('.chat-item').forEach((node) => {
    node.addEventListener('click', () => openChat(node.dataset.session, node.dataset.name))
  })
}

async function openChat(session, name = '', focusUid = '') {
  const requestPlatform = state.platform
  state.chatCurrent = session
  state.chatFocus = focusUid || ''
  renderChatSessions()
  const label = name || session
  $('#chatHead').innerHTML = `<span>${esc(label)}</span>${session && session !== label ? `<span class="chat-head-sub">${esc(session)}</span>` : ''}${focusUid ? '<span class="chat-head-sub">搜索命中 · 上下文</span>' : ''}`
  $('#chatMsgs').innerHTML = '<div class="chat-empty">正在读取消息…</div>'
  if (focusUid) {
    const data = await api(`/api/chat/context?uid=${encodeURIComponent(focusUid)}&before=8&after=8`)
    if (requestPlatform !== state.platform || state.chatCurrent !== session) return
    if (!data || data.ok === false) {
      $('#chatMsgs').innerHTML = `<div class="chat-empty">${esc((data && data.message) || '读不到这条消息')}</div>`
      return
    }
    renderChatMessages(data.messages || [], focusUid)
    return
  }
  const data = await api(`/api/chat/messages?session=${encodeURIComponent(session)}`)
  // 平台已经切走，或用户已经点了别的会话：旧消息不能落到当前窗口里
  if (requestPlatform !== state.platform || state.chatCurrent !== session) return
  track('chat_view', { result: data && data.ok !== false ? 'ok' : 'fail' })
  const rows = (data && data.messages) || []
  if (!rows.length) {
    $('#chatMsgs').innerHTML = `<div class="chat-empty">${
      session === 'brandsessionholder' ? '公众号聚合入口，暂不在这里展示消息' : '这个会话暂时读不到消息'
    }</div>`
    return
  }
  renderChatMessages(rows)
}

function renderChatMessages(rows, focusUid = '') {
  let lastDay = ''
  const html = rows
    .map((m) => {
      const text = m.preview ?? m.content ?? m.text ?? m.message ?? ''
      const self = Boolean(state.chatAccount) && m.sender_username === state.chatAccount
      const sender = self ? '我' : m.sender_name || m.sender || m.talker || ''
      const rawTime = m.create_time ?? m.time ?? m.ts ?? ''
      const time = fmtChatTime(rawTime)
      const day = time ? String(time).slice(0, 10) : ''
      const sep = day && day !== lastDay ? `<div class="chat-date-sep">${esc(day)}</div>` : ''
      lastDay = day || lastDay
      const kind = m.type && m.type !== '文本' ? `<span class="chat-type">${esc(m.type)}</span>` : ''
      const focus = m.uid && m.uid === focusUid ? ' focus' : ''
      const files = (m.files || [])
        .map((f) => `<button class="chat-attach" data-open-file="${f.id}" title="打开索引里的这个文件">${icon(ICONS[f.category] || 'i-files')}${esc(f.name)}</button>`)
        .join('')
      return `${sep}<div class="chat-row${self ? ' self' : ''}${focus}" data-uid="${esc(m.uid || '')}"><div class="chat-meta">${esc(String(sender))}${time ? ' · ' + esc(time) : ''}${kind}</div><div class="chat-text">${esc(String(text))}</div>${files ? `<div class="chat-msg-files">${files}</div>` : ''}</div>`
    })
    .join('')
  const box = $('#chatMsgs')
  box.innerHTML = html
  $$('[data-open-file]', box).forEach((btn) =>
    btn.addEventListener('click', () => openDetail(Number(btn.dataset.openFile))),
  )
  if (focusUid) {
    const target = box.querySelector('.chat-row.focus')
    if (target) target.scrollIntoView({ block: 'center' })
  } else {
    box.scrollTop = box.scrollHeight
  }
}

async function runChatSearch() {
  const q = ($('#chatSearchInput').value || '').trim()
  const results = $('#chatResults')
  const from = ($('#chatFrom').value || '').trim()
  const to = ($('#chatTo').value || '').trim()
  const hasFile = $('#chatHasFile').checked
  if (!q && !from && !to && !hasFile) {
    results.hidden = true
    return
  }
  results.hidden = false
  results.innerHTML = '<p class="muted" style="padding:8px">正在搜索聊天内容…</p>'
  const params = new URLSearchParams({ q, size: '50' })
  if (from) params.set('from', from)
  if (to) params.set('to', to)
  if (hasFile) params.set('has_file', '1')
  const data = await api(`/api/chat/search?${params.toString()}`)
  if (!data || data.ok === false) {
    results.innerHTML = `<p class="muted" style="padding:8px">${esc((data && data.message) || '搜索失败')}</p>`
    return
  }
  if (!data.total) {
    results.innerHTML = `<div class="chat-results-head"><strong>没有命中</strong><span>${data.engine === 'fts' ? '已搜全文索引' : '已搜消息文本'}${data.index && data.index.messages === 0 ? ' · 聊天尚未入库，点「更新聊天索引」' : ''}</span></div>`
    return
  }
  const items = (data.items || [])
    .map(
      (m) => `<button class="chat-hit" data-uid="${esc(m.uid)}" data-session="${esc(m.session)}" data-label="${esc(m.session_label)}">
        <div class="chat-hit-top"><span class="chat-hit-name">${esc(m.session_label || m.session)}</span><span>${esc(m.ts_text)}</span><span>${esc(m.sender || '')}</span></div>
        <div class="chat-hit-text">${highlight((m.text || '').slice(0, 160), q)}</div>
        ${(m.files || []).length ? `<div class="chat-hit-files">${m.files.map((f) => `<span class="chat-attach">${esc(f.name)}</span>`).join('')}</div>` : ''}
      </button>`,
    )
    .join('')
  results.innerHTML = `<div class="chat-results-head"><strong>${fmtNum(data.total)} 条命中</strong><span>${data.engine === 'fts' ? '全文索引' : '文本匹配'}</span><span>点一条查看上下文</span><span class="grow"></span><span class="muted">共 ${data.pages || 1} 页</span></div>${items}`
  $$('.chat-hit', results).forEach((btn) =>
    btn.addEventListener('click', () => {
      const row = (data.items || []).find((item) => item.uid === btn.dataset.uid)
      openChat(btn.dataset.session, row ? row.session_label : btn.dataset.label, btn.dataset.uid)
    }),
  )
}

async function indexChat(force = false) {
  const btn = $('#chatIndexBtn')
  if (btn) btn.disabled = true
  const data = await api('/api/chat/index', { method: 'POST', body: JSON.stringify({ force }) })
  if (btn) btn.disabled = false
  if (!data || data.ok === false) {
    toast((data && data.message) || '建立聊天索引失败', 'error')
    return
  }
  toast(data.message || '正在建立聊天索引')
  pollChatIndex()
}

let chatIndexTimer = null
async function pollChatIndex() {
  const data = await api('/api/chat/index')
  const hint = $('#chatIndexHint')
  if (!data || data.ok === false || !hint) return
  const job = data.job || {}
  const index = data.index || {}
  if (job.running) {
    hint.hidden = false
    hint.textContent = `正在建立聊天索引：${job.sessions || 0}/${job.total_sessions || 0} 个会话 · 新增 ${fmtNum(job.indexed || 0)} 条 · ${job.session || ''}`
    if (!chatIndexTimer) chatIndexTimer = setInterval(pollChatIndex, 2500)
    return
  }
  if (chatIndexTimer) {
    clearInterval(chatIndexTimer)
    chatIndexTimer = null
    if (state.view === 'chat') loadChat(true)
    toast(job.message || '聊天索引已更新')
  }
  if (!index.messages) {
    hint.hidden = false
    hint.innerHTML = '聊天内容还没入库。点右上角「更新聊天索引」后，就能像文件一样搜聊天记录。'
  } else {
    hint.hidden = false
    hint.textContent = `已索引 ${fmtNum(index.messages)} 条消息 · 覆盖 ${fmtNum(index.sessions || 0)} 个会话；默认最近 120 个会话 × 300 条，点「更新聊天索引」补新消息。`
  }
}

/* ------------------------------------------------------------------ 更新与日志 */
function updateRing(percent, indeterminate) {
  const ring = $('#updateRingBar')
  const wrap = $('.update-ring')
  const label = $('#updatePct')
  if (!ring || !wrap || !label) return
  const pct = Math.max(0, Math.min(100, Number(percent) || 0))
  wrap.classList.toggle('indeterminate', !!indeterminate)
  ring.style.strokeDashoffset = String(113.1 * (1 - pct / 100))
  label.textContent = indeterminate ? '…' : `${Math.round(pct)}%`
}

function renderUpdate(data) {
  if (!data) return
  const stage = data.stage || data.status || 'idle'
  state.update = { ...state.update, ...data, stage }
  const box = $('#updateFloat')
  const title = $('#updateTitle')
  const sub = $('#updateSub')
  if (!box) return
  if (stage === 'none' || stage === 'idle' || stage === 'error' || stage === 'downloaded') {
    box.hidden = true
    if (stage === 'downloaded') {
      toast(`更新 v${data.version || ''} 已下载完成，重启后生效`)
    } else if (stage === 'error' && data.message) {
      toast(data.message, 'error')
    }
    return
  }
  if (state.updateHidden) {
    box.hidden = true
    return
  }
  box.hidden = false
  if (stage === 'checking') {
    title.textContent = '正在检查更新'
    sub.textContent = '后台进行，不打扰你的操作'
    updateRing(0, true)
    return
  }
  if (stage === 'available') {
    title.textContent = `发现新版本${data.version ? ` v${data.version}` : ''}`
    sub.textContent = '正在后台下载，可以继续使用'
    updateRing(0, true)
    return
  }
  if (stage === 'downloading') {
    const pct = data.percent || 0
    title.textContent = `正在下载${data.version ? ` v${data.version}` : '更新'}`
    const total = Number(data.total) || 0
    const moved = Number(data.transferred) || 0
    sub.textContent =
      total > 0
        ? `${fmtSize(moved)} / ${fmtSize(total)} · 后台进行，可继续使用`
        : '后台下载中，可以继续使用'
    updateRing(pct, total <= 0 && pct <= 0)
  }
}

async function loadChangelog() {
  const data = await api('/api/changelog')
  if (!data || data.ok === false) return null
  state.changelog = data
  return data
}

function renderChangelog(data, opts = {}) {
  const box = $('#changelogList')
  if (!box) return
  const current = data.current || state.version
  const versions = data.versions || []
  $('#changelogSub').textContent = opts.updated
    ? `已更新到 v${current}${state.previousVersion ? `（原 v${state.previousVersion}）` : ''} · 下面是本次与历史更新`
    : `ChatSeek 从第一个版本到 v${current} 的全部更新`
  box.innerHTML = versions
    .map((item) => {
      const isCurrent = item.version === current
      const tag = isCurrent ? `<span class="cl-tag">${opts.updated ? '本次更新' : '当前版本'}</span>` : ''
      const bullets = (item.items || []).map((text) => `<li>${esc(text)}</li>`).join('')
      return `<section class="cl-item${isCurrent ? ' current' : ''}" data-version="${esc(item.version)}">
        <div class="cl-head">
          <span class="cl-ver">v${esc(item.version)}</span>
          ${tag}
          <span class="cl-title">${esc(item.title || '')}</span>
          <span class="cl-date">${esc(item.date || '')}</span>
        </div>
        <ul class="cl-list">${bullets}</ul>
      </section>`
    })
    .join('')
  const target = opts.version && versions.find((item) => item.version === opts.version)
  requestAnimationFrame(() => {
    const node = target ? box.querySelector(`[data-version="${CSS.escape(target.version)}"]`) : box.querySelector('.cl-item.current')
    if (node) node.scrollIntoView({ block: 'start' })
  })
}

async function openChangelog(opts = {}) {
  const data = state.changelog || (await loadChangelog())
  if (!data) {
    toast('更新日志加载失败', 'error')
    return
  }
  renderChangelog(data, opts)
  const modal = $('#changelogModal')
  if (modal) modal.hidden = false
}

function closeChangelog() {
  const modal = $('#changelogModal')
  if (modal) modal.hidden = true
}

/* ------------------------------------------------------------------ 内置 AI 助手 */
// v2：一个平台下可以有多段对话，各自有标题、置顶、重命名、删除
const ASSISTANT_STORE = 'chatseek.assistant.v2'
const ASSISTANT_LEGACY_STORE = 'chatseek.assistant.v1'
let assistantRun = 0
let assistantSeq = 0

/** 助手对话按平台分开存：微信聊微信的文件，QQ 聊 QQ 的，企微聊企微的，互不串线 */
function assistantStoreKey(platform = state.platform) {
  return `${ASSISTANT_STORE}.${platform || 'wechat'}`
}

function assistantLegacyKey(platform = state.platform) {
  return `${ASSISTANT_LEGACY_STORE}.${platform || 'wechat'}`
}

function assistantNewId() {
  assistantSeq += 1
  return `c${Date.now().toString(36)}${assistantSeq.toString(36)}`
}

/** 停掉正在生成的回答：作废这一轮，避免它写进刚切过去的另一段对话 */
function assistantStopRun() {
  assistantRun += 1
  if (state.assistant.abort) {
    try {
      state.assistant.abort.abort()
    } catch {
      /* 已经结束的请求不用处理 */
    }
    state.assistant.abort = null
  }
  state.assistant.busy = false
  state.assistant.pending = false
  state.assistant.current = null
  const btn = $('#assistantSend')
  if (btn) {
    btn.disabled = false
    btn.classList.remove('stop')
    btn.textContent = '发送'
  }
}

const ASSISTANT_UNTITLED = '新对话'

function assistantCleanMessage(item) {
  if (!item || (item.role !== 'user' && item.role !== 'assistant') || typeof item.content !== 'string') return null
  return {
    role: item.role,
    content: item.content,
    error: Boolean(item.error),
    trace: Array.isArray(item.trace) ? item.trace.slice(0, 12) : [],
    files: Array.isArray(item.files) ? item.files.slice(0, 20) : [],
  }
}

function assistantNewConversation(store, title = '', messages = []) {
  const now = Date.now()
  const conv = {
    id: assistantNewId(),
    title: title || ASSISTANT_UNTITLED,
    pinned: false,
    createdAt: now,
    updatedAt: now,
    summary: '',
    summaryUpTo: 0,
    messages: messages.map(assistantCleanMessage).filter(Boolean).slice(-30),
  }
  if (store) store.conversations.unshift(conv)
  return conv
}

function assistantEmptyStore() {
  return { version: 2, activeId: '', conversations: [] }
}

/** 旧版只存了一份对话（可能还带摘要），升级后归成一段「之前的对话」 */
function assistantMigrateLegacy(platform = state.platform) {
  try {
    let rawText = localStorage.getItem(assistantLegacyKey(platform)) || ''
    localStorage.removeItem(assistantLegacyKey(platform))
    // 最早的一版只有一份不带平台后缀的记录，默认归到微信
    if (!rawText && platform === 'wechat') {
      rawText = localStorage.getItem(ASSISTANT_LEGACY_STORE) || ''
      localStorage.removeItem(ASSISTANT_LEGACY_STORE)
    }
    const raw = JSON.parse(rawText || 'null')
    const list = Array.isArray(raw) ? raw : (raw && Array.isArray(raw.messages) ? raw.messages : [])
    if (!list.length) return null
    const first = list.find((item) => item && item.role === 'user' && typeof item.content === 'string')
    const title = first ? assistantLocalTitle(first.content) : '之前的对话'
    const store = assistantEmptyStore()
    const conv = assistantNewConversation(store, title, list)
    if (raw && !Array.isArray(raw)) {
      conv.summary = typeof raw.summary === 'string' ? raw.summary : ''
      conv.summaryUpTo = Math.max(0, Number(raw.summaryUpTo) || 0)
    }
    store.activeId = conv.id
    return store
  } catch {
    return null
  }
}

function assistantLoadStore(platform = state.platform) {
  let store = null
  try {
    const raw = localStorage.getItem(assistantStoreKey(platform))
    if (raw) store = JSON.parse(raw)
  } catch {
    store = null
  }
  if (!store || !Array.isArray(store.conversations)) store = assistantMigrateLegacy(platform)
  if (!store) store = assistantEmptyStore()
  store.conversations = store.conversations
    .filter((item) => item && typeof item.id === 'string')
    .map((item) => ({
      id: item.id,
      title: String(item.title || '').trim() || ASSISTANT_UNTITLED,
      pinned: Boolean(item.pinned),
      createdAt: Number(item.createdAt) || Date.now(),
      updatedAt: Number(item.updatedAt) || Number(item.createdAt) || Date.now(),
      summary: typeof item.summary === 'string' ? item.summary : '',
      summaryUpTo: Math.max(0, Number(item.summaryUpTo) || 0),
      messages: Array.isArray(item.messages) ? item.messages.map(assistantCleanMessage).filter(Boolean).slice(-30) : [],
    }))
  if (!store.conversations.some((item) => item.id === store.activeId)) {
    store.activeId = store.conversations[0] ? store.conversations[0].id : ''
  }
  return store
}

function assistantCurrentConversation() {
  const store = state.assistant.store
  if (!store) return null
  return store.conversations.find((item) => item.id === store.activeId) || null
}

function assistantPersist() {
  try {
    const store = state.assistant.store
    if (store) localStorage.setItem(assistantStoreKey(), JSON.stringify(store))
  } catch {
    /* 本地存储满了也不影响对话 */
  }
}

function assistantLocalTitle(text) {
  let line = String(text || '').replace(/\s+/g, ' ').trim()
  line = line.replace(/^(你好[，,。!！\s]*|请问[，,\s]*|帮我|帮忙|麻烦|能不能|可以|请)/, '')
  line = line.replace(/^[，,。.!！?？、\s]+|[，,。.!！?？、\s]+$/g, '')
  return (line || ASSISTANT_UNTITLED).slice(0, 16)
}

function assistantTimeLabel(ts) {
  const time = Number(ts) || 0
  if (!time) return ''
  const date = new Date(time)
  const now = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  const sameDay = date.toDateString() === now.toDateString()
  if (sameDay) return `${pad(date.getHours())}:${pad(date.getMinutes())}`
  const yesterday = new Date(now.getTime() - 86400000)
  if (date.toDateString() === yesterday.toDateString()) return '昨天'
  if (date.getFullYear() === now.getFullYear()) return `${date.getMonth() + 1}月${date.getDate()}日`
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())}`
}

function assistantSortedConversations() {
  const store = state.assistant.store
  if (!store) return []
  return [...store.conversations].sort((a, b) => {
    if (Boolean(a.pinned) !== Boolean(b.pinned)) return a.pinned ? -1 : 1
    return (b.updatedAt || 0) - (a.updatedAt || 0)
  })
}

function renderAssistantConversations() {
  const box = $('#assistantConvList')
  if (!box) return
  const store = state.assistant.store
  if (!store || !store.conversations.length) {
    box.innerHTML = '<div class="assistant-conv-empty">还没有对话</div>'
    box.dataset.sig = ''
    return
  }
  // 流式回答时 renderAssistant 会被频繁调用：内容没变就不重建列表，避免闪烁
  const signature = JSON.stringify([
    store.activeId,
    state.assistant.menuId || '',
    assistantSortedConversations().map((item) => [item.id, item.title, item.pinned, item.updatedAt, item.messages.length]),
  ])
  if (box.dataset.sig === signature) return
  box.dataset.sig = signature
  const menuId = state.assistant.menuId || ''
  box.innerHTML = assistantSortedConversations()
    .map((conv) => {
      const active = conv.id === store.activeId
      const menu = menuId === conv.id
      return `<article class="assistant-conv ${active ? 'active' : ''}${menu ? ' menu-open' : ''}" data-conv-id="${esc(conv.id)}">
        <button type="button" class="assistant-conv-open" data-conv-open="${esc(conv.id)}" title="${esc(conv.title)}">
          <span class="assistant-conv-title">${conv.pinned ? `<span class="assistant-conv-pin" title="已置顶">${convMenuIcon('pin')}</span>` : ''}${esc(conv.title)}</span>
        </button>
        <button type="button" class="assistant-conv-more" data-conv-menu="${esc(conv.id)}" title="更多操作" aria-label="更多操作">
          <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="3.2" cy="8" r="1.15"/><circle cx="8" cy="8" r="1.15"/><circle cx="12.8" cy="8" r="1.15"/></svg>
        </button>
      </article>`
    })
    .join('')
}

const CONV_MENU_ICONS = {
  rename: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  pin: '<path d="M12 17v5"/><path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.8l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1Z"/>',
  unpin: '<path d="M12 17v5"/><path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.8l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1Z"/><path d="M3 3l18 18"/>',
  trash: '<path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M6 6l1 14h10l1-14"/><path d="M10 11v6M14 11v6"/>',
}

function convMenuIcon(name) {
  return `<svg class="conv-menu-icon" viewBox="0 0 24 24" aria-hidden="true">${CONV_MENU_ICONS[name] || ''}</svg>`
}

function hideConvMenu() {
  const el = $('#assistantConvMenu')
  if (el) {
    el.hidden = true
    el.innerHTML = ''
  }
}

function assistantCloseConvMenu() {
  hideConvMenu()
  if (state.assistant.menuId) {
    state.assistant.menuId = ''
    renderAssistantConversations()
  }
}

function assistantOpenConvMenu(id, anchor) {
  const store = state.assistant.store
  const conv = store && store.conversations.find((item) => item.id === id)
  const el = $('#assistantConvMenu')
  if (!conv || !el || !anchor) return
  el.innerHTML = `
    <button type="button" role="menuitem" data-conv-rename="${esc(id)}">${convMenuIcon('rename')}<span>重命名</span></button>
    <button type="button" role="menuitem" data-conv-pin="${esc(id)}">${convMenuIcon(conv.pinned ? 'unpin' : 'pin')}<span>${conv.pinned ? '取消置顶' : '置顶'}</span></button>
    <button type="button" role="menuitem" class="danger" data-conv-delete="${esc(id)}">${convMenuIcon('trash')}<span>删除</span></button>`
  el.hidden = false
  el.style.visibility = 'hidden'
  const rect = anchor.getBoundingClientRect()
  const box = el.getBoundingClientRect()
  // 和 DeepSeek 一样从三点按钮的左下方向右下方展开，允许盖到聊天区上
  let left = rect.left - 4
  let top = rect.bottom + 5
  if (top + box.height > window.innerHeight - 8) top = Math.max(8, rect.top - box.height - 6)
  left = Math.max(8, Math.min(left, window.innerWidth - box.width - 8))
  el.style.left = `${Math.round(left)}px`
  el.style.top = `${Math.round(top)}px`
  el.style.visibility = ''
  state.assistant.menuId = id
  renderAssistantConversations()
}

function assistantActivateConversation(id) {
  const store = state.assistant.store
  if (!store) return
  const conv = store.conversations.find((item) => item.id === id)
  if (!conv) return
  // 正在生成的回答属于旧对话，切走就停掉，避免写进新对话
  if (store.activeId !== id && state.assistant.busy) assistantStopRun()
  store.activeId = id
  state.assistant.menuId = ''
  state.assistant.compactNote = ''
  state.assistant.summary = conv.summary || ''
  state.assistant.summaryUpTo = Math.min(conv.messages.length, Math.max(0, conv.summaryUpTo || 0))
  state.assistant.messages = conv.messages.slice(-30)
  assistantPersist()
  renderAssistant()
}

async function assistantAutoTitle(convId, text) {
  const store = state.assistant.store
  if (!store) return
  const conv = store.conversations.find((item) => item.id === convId)
  if (!conv) return
  const previous = conv.title
  const request = () => api('/api/agent/title', {
    method: 'POST',
    body: JSON.stringify({ text }),
  })
  try {
    // 刚结束正文生成时模型接口偶尔还在忙，先等半秒；失败再补一次
    await new Promise((resolve) => setTimeout(resolve, 600))
    let data = await request()
    if (data && data.local && data.reason && data.reason !== 'no_key') {
      await new Promise((resolve) => setTimeout(resolve, 3000))
      if (conv.title !== previous) return
      data = await request()
    }
    const title = data && data.ok !== false ? String(data.title || '').trim() : ''
    if (!title) return
    // 用户在等待期间自己改过名字，就不覆盖
    if (conv.title !== previous) return
    conv.title = title.slice(0, 24)
    conv.updatedAt = conv.updatedAt || Date.now()
    assistantPersist()
    renderAssistantConversations()
  } catch {
    /* 起名失败保留原标题，不影响对话 */
  }
}

function assistantRenameConversation(id) {
  const store = state.assistant.store
  const conv = store && store.conversations.find((item) => item.id === id)
  if (!conv) return
  const value = window.prompt('重命名这个对话', conv.title)
  if (value === null) return
  const title = String(value).trim().slice(0, 40)
  if (!title) {
    toast('标题不能为空', 'error')
    return
  }
  conv.title = title
  conv.updatedAt = Date.now()
  state.assistant.menuId = ''
  assistantPersist()
  renderAssistantConversations()
  toast('已重命名')
}

function assistantTogglePin(id) {
  const store = state.assistant.store
  const conv = store && store.conversations.find((item) => item.id === id)
  if (!conv) return
  conv.pinned = !conv.pinned
  state.assistant.menuId = ''
  assistantPersist()
  renderAssistantConversations()
  toast(conv.pinned ? '已置顶' : '已取消置顶')
}

function assistantDeleteConversation(id) {
  const store = state.assistant.store
  if (!store) return
  const conv = store.conversations.find((item) => item.id === id)
  if (!conv) return
  if (!window.confirm(`删除对话「${conv.title}」？\n只删除本机的对话记录，不会动微信 / QQ 里的文件。`)) return
  if (store.activeId === id && state.assistant.busy) assistantStopRun()
  store.conversations = store.conversations.filter((item) => item.id !== id)
  state.assistant.menuId = ''
  if (store.activeId === id) {
    const next = assistantSortedConversations()[0]
    if (next) {
      store.activeId = next.id
      state.assistant.summary = next.summary || ''
      state.assistant.summaryUpTo = Math.min(next.messages.length, Math.max(0, next.summaryUpTo || 0))
      state.assistant.messages = next.messages.slice(-30)
    } else {
      const blank = assistantNewConversation(store)
      store.activeId = blank.id
      state.assistant.summary = ''
      state.assistant.summaryUpTo = 0
      state.assistant.messages = []
    }
  }
  assistantPersist()
  renderAssistant()
  toast('对话已删除')
}

/** 切换平台：停掉正在生成的回答，把对话换成目标平台自己的那一份 */
function resetAssistantForPlatform(platform = state.platform) {
  assistantStopRun()
  state.assistant.compactNote = ''
  state.assistant.menuId = ''
  state.assistant.loaded = true
  state.assistant.messages = assistantLoadMessages(platform)
  renderAssistant()
  const sendBtn = $('#assistantSend')
  if (sendBtn) {
    sendBtn.disabled = false
    sendBtn.classList.remove('stop')
    sendBtn.textContent = '发送'
  }
  const sub = $('#assistantSub')
  if (sub) {
    const label = platformName(platform)
    sub.textContent = state.assistant.config && state.assistant.config.configured
      ? `内置 Agent · ${label} 索引 · 当前模型 ${state.assistant.config.model}`
      : `内置 Agent，直接用本机 ${label} 索引；只需要配置你自己的模型`
  }
}

const ASSISTANT_PRESETS = {
  deepseek: { base_url: 'https://api.deepseek.com', model: 'deepseek-chat' },
  siliconflow: { base_url: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-V3' },
  openai: { base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
  ollama: { base_url: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b' },
}

function assistantIsLocalBase(base) {
  try {
    const host = new URL(String(base || '').trim()).hostname.toLowerCase()
    if (!host) return false
    if (['localhost', '127.0.0.1', '::1', '[::1]'].includes(host) || host.endsWith('.local')) return true
    if (/^127\./.test(host) || /^10\./.test(host) || /^192\.168\./.test(host)) return true
    const match = host.match(/^172\.(\d+)\./)
    return Boolean(match && Number(match[1]) >= 16 && Number(match[1]) <= 31)
  } catch {
    return false
  }
}

function assistantUpdateKeyHint(data) {
  const base = ($('#assistantBaseUrl') || {}).value || ''
  const local = data ? Boolean(data.local) : assistantIsLocalBase(base)
  const hint = $('#assistantKeyHint')
  const optional = $('#assistantKeyOptional')
  if (hint) {
    if (data && data.has_key) hint.textContent = `已保存 Key：${data.key_masked}`
    else if (local) hint.textContent = '本机模型：API Key 可以留空'
    else hint.textContent = '远程模型：需要填写 API Key'
  }
  if (optional) optional.textContent = local ? '本机可留空' : '远程必填'
  const sideModel = $('#assistantSideModel')
  if (sideModel) {
    const current = (data && data.model) || (($('#assistantModel') || {}).value || '').trim()
    sideModel.textContent = current || '尚未选择模型'
  }
}

/* ---------------- 上下文预算 / 1M 开关 ---------------- */
function assistantContextText(info) {
  if (!info) return '按模型能力自动判断。'
  const size = (value) => {
    const n = Number(value) || 0
    if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n % 1_000_000 ? 1 : 0)}M`
    return `${Math.round(n / 1000)}K`
  }
  let text = `当前模型 ${info.label || info.model}：上限约 ${size(info.max_tokens)}，本次按 ${size(info.tokens)} 使用`
  if (info.prefer_big && info.supports_1m) text += '（1M 长上下文已开启）'
  else if (info.prefer_big && info.capped) text += '；这个模型不支持 1M，已按它自己的上限走'
  else text += '（长上下文关闭，按常规预算走）'
  return text
}

function assistantUpdateContextHint(info) {
  const hint = $('#assistantContextHint')
  if (hint) hint.textContent = assistantContextText(info)
}

let assistantContextTimer = null
function assistantWatchContext() {
  const refresh = () => {
    clearTimeout(assistantContextTimer)
    assistantContextTimer = setTimeout(async () => {
      const model = (($('#assistantModel') || {}).value || '').trim()
      const base = (($('#assistantBaseUrl') || {}).value || '').trim()
      const big = Boolean($('#assistantLongContext') && $('#assistantLongContext').checked)
      const data = await api(
        `/api/agent/context?model=${encodeURIComponent(model)}&base_url=${encodeURIComponent(base)}&big=${big ? '1' : '0'}`,
      )
      if (data && data.ok !== false) assistantUpdateContextHint(data)
    }, 260)
  }
  for (const id of ['assistantModel', 'assistantBaseUrl']) {
    const node = document.getElementById(id)
    if (node && !node.dataset.ctxBound) {
      node.dataset.ctxBound = '1'
      node.addEventListener('input', refresh)
      node.addEventListener('change', refresh)
    }
  }
  const toggle = $('#assistantLongContext')
  if (toggle && !toggle.dataset.ctxBound) {
    toggle.dataset.ctxBound = '1'
    toggle.addEventListener('change', refresh)
  }
}

function assistantFillModels(models) {
  const list = $('#assistantModelOptions')
  const select = $('#assistantModelSelect')
  const names = models || []
  if (list) list.innerHTML = names.map((name) => `<option value="${esc(name)}"></option>`).join('')
  if (select) {
    select.innerHTML = names.length
      ? `<option value="">已识别 ${names.length} 个模型，点这里选择…</option>${names.map((name) => `<option value="${esc(name)}">${esc(name)}</option>`).join('')}`
      : ''
    select.hidden = !names.length
    const current = (($('#assistantModel') || {}).value || '').trim()
    select.value = names.includes(current) ? current : ''
  }
}

async function loadAssistantModels(showToast = false) {
  if (state.assistant.loadingModels) return
  const btn = $('#assistantFetchModels')
  const base = (($('#assistantBaseUrl') || {}).value || '').trim()
  const model = ($('#assistantModel') || {}).value || ''
  const key = (($('#assistantApiKey') || {}).value || '').trim()
  if (!base) {
    if (showToast) toast('先填写 Base URL', 'error')
    return
  }
  state.assistant.loadingModels = true
  if (btn) {
    btn.disabled = true
    btn.textContent = '获取中…'
  }
  try {
    const body = { base_url: base }
    if (key) body.api_key = key
    const data = await api('/api/agent/models', { method: 'POST', body: JSON.stringify(body) })
    if (!data || data.ok === false || !Array.isArray(data.models)) {
      if (showToast) toast((data && data.message) || '没有读取到模型列表', 'error')
      return
    }
    state.assistant.models = data.models
    assistantFillModels(data.models)
    const current = $('#assistantModel')
    if (current && !current.value.trim() && data.models.length) current.value = data.models[0]
    const cfg = state.assistant.config || {}
    assistantUpdateKeyHint({ local: data.local, has_key: cfg.has_key, key_masked: cfg.key_masked, model: cfg.model })
    if (showToast) toast(`已识别 ${data.models.length} 个模型`)
  } catch (error) {
    if (showToast) toast(error.message || '读取模型列表失败', 'error')
  } finally {
    state.assistant.loadingModels = false
    if (btn) {
      btn.disabled = false
      btn.textContent = '获取'
    }
  }
}

function assistantLoadMessages(platform = state.platform) {
  const store = assistantLoadStore(platform)
  state.assistant.store = store
  let conv = store.conversations.find((item) => item.id === store.activeId)
  if (!conv) {
    conv = assistantNewConversation(store)
    store.activeId = conv.id
  }
  state.assistant.summary = conv.summary || ''
  state.assistant.summaryUpTo = Math.min(conv.messages.length, Math.max(0, conv.summaryUpTo || 0))
  assistantPersist()
  return conv.messages.slice(-30)
}

function assistantSaveMessages() {
  const conv = assistantCurrentConversation()
  if (!conv) return
  const all = state.assistant.messages
  const keep = all.slice(-30)
  const cut = Math.max(0, all.length - keep.length)
  conv.messages = keep
  conv.summary = state.assistant.summary || ''
  // 被截掉的部分已经在摘要里了，游标跟着前移
  conv.summaryUpTo = Math.max(0, Math.min(keep.length, (state.assistant.summaryUpTo || 0) - cut))
  conv.updatedAt = Date.now()
  if (!conv.title || conv.title === ASSISTANT_UNTITLED) {
    const first = keep.find((item) => item.role === 'user' && item.content)
    if (first) conv.title = assistantLocalTitle(first.content)
  }
  assistantPersist()
}

function assistantFileCards(files) {
  if (!files || !files.length) return ''
  const cards = files
    .map((item) => {
      const source = item.preview_url || (item.id ? `/api/preview?id=${item.id}` : '')
      const thumb = source
        ? `<img src="${esc(source)}" loading="lazy" alt="" />`
        : `<div class="file-icon">${icon(ICONS[item.category] || 'i-doc')}</div>`
      const actions = item.id
        ? `<button type="button" data-assistant-open="${esc(item.id)}">打开</button><button type="button" data-assistant-reveal="${esc(item.id)}">定位</button>`
        : `<button type="button" data-assistant-copy="${esc(item.path || '')}">复制路径</button>`
      return `<div class="assistant-file">${thumb}<div class="file-main"><strong>${esc(item.name || '')}</strong><span>${esc(item.size_text || '')}${item.path ? ` · ${esc(item.path)}` : ''}</span></div><div class="file-actions">${actions}</div></div>`
    })
    .join('')
  return `<div class="assistant-files">${cards}</div>`
}

/** 正文里的 [[file:12]] → 可点开的引用卡片 */
function assistantText(text) {
  return esc(text || '').replace(
    /\[\[file:(\d+)\]\]/g,
    (_, id) => `<button type="button" class="assistant-cite" data-assistant-open="${id}">${icon('i-doc')}文件 #${id}</button>`,
  )
}

/** 工具调用：默认收起，点开能看到参数与结果摘要 */
function assistantTools(trace) {
  if (!trace || !trace.length) return ''
  const rows = trace
    .map((item) => {
      const args = item.args
        ? Object.entries(item.args)
            .filter(([, value]) => value !== '' && value !== null && value !== undefined)
            .slice(0, 5)
            .map(([key, value]) => `${key}=${String(Array.isArray(value) ? value.join(',') : value).slice(0, 48)}`)
            .join(' ')
        : ''
      return `<li class="${item.ok === false ? 'err' : ''}"><b>${esc(item.name)}</b>${args ? `<code>${esc(args)}</code>` : ''}<span>${esc(item.summary || '')}</span></li>`
    })
    .join('')
  return `<details class="assistant-tools"><summary>${icon('i-search')}调用了 ${trace.length} 次工具</summary><ul>${rows}</ul></details>`
}

function assistantBubble(message) {
  return `<div class="assistant-msg ${message.role === 'user' ? 'user' : 'assistant'}">
    <div class="assistant-avatar">${message.role === 'user' ? '你' : icon('i-spark')}</div>
    <div class="assistant-bubble ${message.error ? 'error' : ''} ${message.streaming ? 'streaming' : ''}">${message.role === 'user' ? esc(message.content) : assistantText(message.content)}${assistantTools(message.trace)}${assistantFileCards(message.files)}</div>
  </div>`
}

function renderAssistant() {
  const wrap = $('#assistantMsgs')
  const empty = $('#assistantEmpty')
  if (!state.assistant.menuId) hideConvMenu()
  renderAssistantConversations()
  if (!wrap) return
  const messages = state.assistant.messages || []
  const current = state.assistant.current
  const pending = state.assistant.pending && !current
    ? `<div class="assistant-msg assistant"><div class="assistant-avatar">${icon('i-spark')}</div><div class="assistant-bubble pending">正在本机检索 <span class="assistant-dots"><i></i><i></i><i></i></span></div></div>`
    : ''
  const live = current
    ? `<div class="assistant-msg assistant"><div class="assistant-avatar">${icon('i-spark')}</div><div class="assistant-bubble streaming">${
        current.content ? assistantText(current.content) : '<span class="muted">正在理解你的问题…</span>'
      }${assistantTools(current.trace)}${assistantFileCards(current.files)}</div></div>`
    : ''
  if (empty) empty.hidden = Boolean(messages.length || pending || live)
  const summaryNote = state.assistant.summary
    ? `<details class="assistant-summary"><summary>${icon('i-layer')}较早的对话已压缩成摘要${state.assistant.compactNote ? ` · ${esc(state.assistant.compactNote)}` : ''}</summary><pre>${esc(state.assistant.summary)}</pre></details>`
    : ''
  wrap.innerHTML = summaryNote + messages.map(assistantBubble).join('') + live + pending
  const chat = $('#assistantChat')
  if (chat) {
    requestAnimationFrame(() => {
      chat.scrollTop = chat.scrollHeight
    })
  }
}

async function loadAssistantConfig() {
  const data = await api('/api/agent/config')
  if (!data || data.ok === false) return null
  state.assistant.config = data
  const base = $('#assistantBaseUrl')
  const model = $('#assistantModel')
  const key = $('#assistantApiKey')
  if (base) base.value = data.base_url || ''
  if (model) model.value = data.model || ''
  if (key) key.value = ''
  const longContext = $('#assistantLongContext')
  if (longContext) longContext.checked = Boolean(data.context_1m)
  assistantUpdateContextHint(data.context)
  assistantWatchContext()
  const hint = $('#assistantKeyHint')
  if (hint) hint.textContent = data.has_key ? `已保存 Key：${data.key_masked}` : data.local ? '本机模型：API Key 可以留空' : '远程模型：需要填写 API Key'
  const sub = $('#assistantSub')
  if (sub) sub.textContent = data.configured
    ? `内置 Agent · ${platformName()} 索引 · 当前模型 ${data.model}`
    : `内置 Agent，直接用本机 ${platformName()} 索引；只需要配置你自己的模型`
  const notice = $('#assistantNotice')
  if (notice) {
    notice.hidden = Boolean(data.configured)
    notice.innerHTML = `${icon('i-alert')}<span>还没有配置模型。填好 Base URL 和模型名后就能使用；远程服务需要 API Key，本机模型可以留空。不想用内置 AI 也没关系，左侧原有的检索、导出、清理功能不受影响。</span>`
  }
  assistantUpdateKeyHint(data)
  if (!data.configured) assistantShowConfig(true)
  return data
}

function assistantShowConfig(show) {
  const panel = $('#assistantConfig')
  if (!panel) return
  const visible = show === undefined ? panel.hidden : Boolean(show)
  panel.hidden = !visible
  const layout = panel.closest('.assistant-layout')
  if (layout) layout.classList.toggle('config-open', visible)
  const toggle = $('#assistantConfigBtn')
  if (toggle) toggle.classList.toggle('is-on', visible)
  if (visible) {
    if (state.assistant.config && !state.assistant.models.length) loadAssistantModels(false)
  }
}

function assistantSetSidebarCollapsed(collapsed, persist = true) {
  const layout = document.querySelector('#view-assistant .assistant-layout')
  if (!layout) return
  layout.classList.toggle('sidebar-collapsed', collapsed)
  const view = document.querySelector('#view-assistant')
  if (view) view.classList.toggle('assistant-sidebar-collapsed', collapsed)
  const btn = $('#assistantSidebarToggle')
  if (btn) {
    btn.title = collapsed ? '展开对话列表' : '收起对话列表'
    btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true')
  }
  if (persist) {
    try {
      localStorage.setItem('chatseek.assistant.sidebar', collapsed ? '1' : '0')
    } catch {
      /* 存储不可用时只影响记忆 */
    }
  }
}

async function saveAssistantConfig(showToast = true) {
  const base = (($('#assistantBaseUrl') || {}).value || '').trim()
  const model = (($('#assistantModel') || {}).value || '').trim()
  const key = ($('#assistantApiKey') || {}).value || ''
  if (!base || !model) {
    toast('请填写 Base URL 和模型名', 'error')
    return null
  }
  const local = assistantIsLocalBase(base)
  if (!key.trim() && !local && !(state.assistant.config && state.assistant.config.has_key)) {
    toast('远程模型需要 API Key；本机模型可以留空', 'error')
    return null
  }
  const body = {
    base_url: base,
    model,
    temperature: 0.3,
    max_steps: 8,
    context_1m: Boolean($('#assistantLongContext') && $('#assistantLongContext').checked),
  }
  if (key.trim()) body.api_key = key.trim()
  const data = await api('/api/agent/config', { method: 'POST', body: JSON.stringify(body) })
  if (!data || data.ok === false) {
    toast((data && data.message) || '保存失败', 'error')
    return null
  }
  state.assistant.config = data
  await loadAssistantConfig()
  if (data.configured) loadAssistantModels(false)
  assistantShowConfig(false)
  if (showToast) toast('模型配置已保存')
  return data
}

async function testAssistantConfig() {
  const btn = $('#assistantTestBtn')
  const hint = $('#assistantKeyHint')
  if (btn) {
    btn.disabled = true
    btn.textContent = '测试中…'
  }
  if (hint) hint.textContent = '正在连接模型…'
  try {
    const body = {
      base_url: ($('#assistantBaseUrl') || {}).value || '',
      model: ($('#assistantModel') || {}).value || '',
    }
    const key = ($('#assistantApiKey') || {}).value || ''
    if (key.trim()) body.api_key = key.trim()
    const data = await api('/api/agent/test', { method: 'POST', body: JSON.stringify(body) })
    if (!data || data.ok === false) {
      if (hint) hint.textContent = (data && data.message) || '连接失败'
      toast((data && data.message) || '连接失败', 'error')
    } else {
      if (hint) hint.textContent = `连接成功 · ${data.model} · ${data.latency_ms} ms`
      toast(`连接成功（${data.latency_ms} ms）`)
    }
  } catch (error) {
    if (hint) hint.textContent = error.message || '连接失败'
  } finally {
    if (btn) {
      btn.disabled = false
      btn.textContent = '测试连接'
    }
  }
}

async function initAssistant() {
  if (!state.assistant.loaded) {
    state.assistant.messages = assistantLoadMessages()
    state.assistant.loaded = true
    renderAssistant()
  }
  if (!state.assistant.config) await loadAssistantConfig()
}

async function sendAssistant(presetText) {
  // 正在回答时再点一次 = 停止
  if (state.assistant.busy) {
    if (state.assistant.abort) state.assistant.abort.abort()
    return
  }
  const input = $('#assistantInput')
  const text = String(presetText !== undefined ? presetText : (input && input.value) || '').trim()
  if (!text) return
  if (!state.assistant.config || !state.assistant.config.configured) {
    const saved = await saveAssistantConfig(false)
    if (!saved) {
      assistantShowConfig(true)
      toast('先配置模型再使用 AI 助手', 'error')
      return
    }
  }
  if (input) {
    input.value = ''
    input.style.height = ''
  }
  const runId = ++assistantRun
  if (!state.assistant.store) assistantLoadMessages()
  let conversation = assistantCurrentConversation()
  if (!conversation && state.assistant.store) {
    // 极端情况下（对话全被删掉）也要保证这一条能存下来
    conversation = assistantNewConversation(state.assistant.store)
    state.assistant.store.activeId = conversation.id
    state.assistant.summary = ''
    state.assistant.summaryUpTo = 0
  }
  const autoTitleId = conversation && conversation.title === ASSISTANT_UNTITLED ? conversation.id : ''
  state.assistant.messages.push({ role: 'user', content: text })
  state.assistant.busy = true
  state.assistant.pending = true
  state.assistant.current = { content: '', trace: [], files: [] }
  assistantSaveMessages()
  renderAssistant()
  const button = $('#assistantSend')
  if (button) {
    button.disabled = false
    button.classList.add('stop')
    button.textContent = '停止'
  }

  const covered = Math.min(state.assistant.summaryUpTo || 0, state.assistant.messages.length)
  const history = state.assistant.messages
    .slice(covered)
    .filter((item) => item.role === 'user' || item.role === 'assistant')
    .slice(-60)
    .map((item) => ({ role: item.role, content: item.content }))
  const summary = state.assistant.summary || ''

  const controller = new AbortController()
  state.assistant.abort = controller
  let paintPending = false
  const paint = () => {
    if (paintPending) return
    paintPending = true
    requestAnimationFrame(() => {
      paintPending = false
      renderAssistant()
    })
  }

  const finish = (message) => {
    if (runId !== assistantRun) return
    state.assistant.messages.push(message)
    state.assistant.current = null
  }

  try {
    const headers = { 'Content-Type': 'application/json' }
    if (WXS_TOKEN) headers['X-ChatSeek-Token'] = WXS_TOKEN
    const response = await fetch('/api/agent/chat/stream', {
      method: 'POST',
      headers,
      body: JSON.stringify({ messages: history, summary }),
      signal: controller.signal,
    })
    if (!response.ok || !response.body) {
      const detail = await response.json().catch(() => ({}))
      throw new Error(detail.message || `接口返回 ${response.status}`)
    }
    const reader = response.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let index = buffer.indexOf('\n\n')
      while (index >= 0) {
        const chunk = buffer.slice(0, index)
        buffer = buffer.slice(index + 2)
        const line = chunk.split('\n').find((row) => row.startsWith('data:'))
        if (line) {
          const payload = line.slice(5).trim()
          if (payload === '[DONE]') {
            index = -1
            buffer = ''
            break
          }
          try {
            handleAssistantEvent(JSON.parse(payload), finish, paint)
          } catch {
            /* 单条事件解析失败不影响后面的内容 */
          }
        }
        index = buffer.indexOf('\n\n')
      }
    }
  } catch (error) {
    if (runId !== assistantRun) return
    if (error && error.name === 'AbortError') {
      finish({
        role: 'assistant',
        content: (state.assistant.current && state.assistant.current.content) || '已停止。',
        trace: (state.assistant.current && state.assistant.current.trace) || [],
        files: (state.assistant.current && state.assistant.current.files) || [],
      })
    } else {
      if (state.assistant.config && state.assistant.config.code === 'need_config') assistantShowConfig(true)
      finish({ role: 'assistant', content: error.message || '网络请求失败，请检查模型配置或稍后重试', error: true })
    }
  } finally {
    // 切换平台会作废当前这轮回答，旧请求不再碰新平台的任何状态
    if (runId !== assistantRun) return
    state.assistant.abort = null
    state.assistant.busy = false
    state.assistant.pending = false
    if (state.assistant.current) {
      const leftover = state.assistant.current
      finish({
        role: 'assistant',
        content: leftover.content || '（没有收到模型回复）',
        trace: leftover.trace,
        files: leftover.files,
        error: !leftover.content,
      })
    }
    assistantSaveMessages()
    renderAssistant()
    // 像 DeepSeek 一样：等这轮回答结束再请模型起标题，避免和正文抢同一路接口
    if (autoTitleId) assistantAutoTitle(autoTitleId, text)
    if (button) {
      button.disabled = false
      button.classList.remove('stop')
      button.textContent = '发送'
    }
    if (input) input.focus()
  }
}

function handleAssistantEvent(event, finish, paint) {
  const current = state.assistant.current
  if (!current) return
  if (event.type === 'delta') {
    current.content += event.text || ''
    paint()
    return
  }
  if (event.type === 'tool_start') {
    current.trace.push({ name: event.name, args: event.args, ok: true, summary: '执行中…', running: true })
    paint()
    return
  }
  if (event.type === 'tool') {
    for (let index = current.trace.length - 1; index >= 0; index -= 1) {
      if (current.trace[index].running && current.trace[index].name === event.name) {
        current.trace[index] = { name: event.name, args: event.args, ok: event.ok, summary: event.summary }
        break
      }
    }
    if (event.files && event.files.length) {
      for (const item of event.files) {
        if (!current.files.some((row) => row.id === item.id)) current.files.push(item)
      }
    }
    paint()
    return
  }
  if (event.type === 'note') {
    toast(event.message || '上下文已压缩')
    return
  }
  if (event.type === 'compact') {
    applyAssistantCompact(event)
    paint()
    return
  }
  if (event.type === 'error') {
    if (event.code === 'need_config') assistantShowConfig(true)
    finish({ role: 'assistant', content: event.message || '对话失败', error: true })
    state.assistant.current = null
    return
  }
  if (event.type === 'done') {
    const content = event.message || current.content
    if (event.compact && event.compact.summary) applyAssistantCompact(event.compact)
    finish({
      role: 'assistant',
      content,
      trace: Array.isArray(event.trace) ? event.trace : current.trace,
      files: Array.isArray(event.files) && event.files.length ? event.files : current.files,
      citations: Array.isArray(event.citations) ? event.citations : [],
    })
    state.assistant.current = null
    paint()
  }
}

/** 后端把早期对话总结成摘要：记住摘要与「已覆盖到哪条」，下次只发改摘要之后的原文 */
function applyAssistantCompact(info) {
  if (!info || !info.summary) return
  const keep = Math.max(0, Number(info.keep_ua != null ? info.keep_ua : info.keep) || 0)
  state.assistant.summary = String(info.summary)
  state.assistant.summaryUpTo = Math.max(0, state.assistant.messages.length - Math.min(keep, state.assistant.messages.length))
  state.assistant.compactNote = info.dropped ? `已整理 ${info.dropped} 条` : '已整理较早内容'
  assistantSaveMessages()
}

/** 新对话：不删旧的，直接开一段新的；已经有空会话就复用它 */
function clearAssistant() {
  const store = state.assistant.store || assistantLoadStore()
  state.assistant.store = store
  if (state.assistant.busy) assistantStopRun()
  const blank = store.conversations.find(
    (item) => !item.messages.length && !item.pinned && item.title === ASSISTANT_UNTITLED,
  )
  if (blank) {
    store.activeId = blank.id
  } else {
    const conv = assistantNewConversation(store)
    store.activeId = conv.id
  }
  state.assistant.messages = []
  state.assistant.summary = ''
  state.assistant.summaryUpTo = 0
  state.assistant.compactNote = ''
  state.assistant.pending = false
  state.assistant.current = null
  state.assistant.menuId = ''
  assistantPersist()
  renderAssistant()
  const input = $('#assistantInput')
  if (input) input.focus()
  toast('已开始新对话')
}

/* ------------------------------------------------------------------ 接入 Agent */
function agentBadge(ok, okText = '已就绪', badText = '未就绪') {
  return `<span class="agent-badge ${ok ? 'ok' : 'warn'}">${esc(ok ? okText : badText)}</span>`
}

function agentCode(id, code) {
  return `<div class="code-wrap"><pre id="${id}">${esc(code)}</pre><button type="button" class="code-copy" data-copy="${id}">复制</button></div>`
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    try {
      const area = document.createElement('textarea')
      area.value = text
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      const ok = document.execCommand('copy')
      area.remove()
      return ok
    } catch {
      return false
    }
  }
}

function skillStatusLine(skills) {
  if (!skills || !skills.length) return '未检测到技能目录'
  return skills
    .map((item) => `${item.name}：${item.installed ? `v${item.version || '已装'}` : '未安装'}`)
    .join(' · ')
}

function renderAgentQuick(data) {
  const mcp = data.mcp || {}
  const clients = data.clients || []
  const clientRows = clients.length
    ? clients
        .map(
          (item) => `<tr><td>${esc(item.name)}</td><td>${agentBadge(item.registered, '已注册', '未注册')}</td><td><code>${esc(item.config)}</code></td></tr>`,
        )
        .join('')
    : '<tr><td colspan="3">没有检测到 Trae / DSH 的配置文件</td></tr>'
  return `
    <div class="agent-hero">
      <div class="agent-hero-icon">${icon('i-plug')}</div>
      <div>
        <strong>一次接入，之后直接用自然语言或 /chatseek</strong>
        <p>MCP 服务只在本机跑，检索、解密、原文件都在 127.0.0.1 内完成。接入后 AI 可以搜附件、读正文与 OCR、看聊天记录，也能把微信 / QQ 的原始文件直接发给你。</p>
      </div>
    </div>
    <div class="agent-grid">
      <div class="agent-meta"><span>MCP 服务</span><strong>v${esc(mcp.version || '—')} ${agentBadge(Boolean(mcp.ready))}</strong></div>
      <div class="agent-meta"><span>Python</span><strong>${esc(mcp.python || '未找到 python.exe')}</strong></div>
      <div class="agent-meta"><span>技能</span><strong>${esc(skillStatusLine(data.skills))}</strong></div>
      <div class="agent-meta"><span>发件箱</span><strong>${esc(data.outbox || '—')}</strong></div>
    </div>
    <h3 class="agent-h3">三步完成</h3>
    <ol class="agent-steps">
      <li>点下方 <strong>同步 MCP 与技能</strong>：把 <code>chatseek_mcp.py</code> 放到 <code>${esc(mcp.path || '数据目录\\mcp\\chatseek_mcp.py')}</code>，并把新版 <code>SKILL.md</code> 同步到已安装的技能目录。</li>
      <li>完全退出并重启 Trae / DeepSeek Harness，让 MCP 与技能重新加载。</li>
      <li>在对话框输入 <code>/chatseek 帮我查最近 30 天的图片</code>，或直接说“把上周的报价单原文件发我”。</li>
    </ol>
    <table class="agent-table">
      <thead><tr><th>已检测客户端</th><th>MCP</th><th>配置文件</th></tr></thead>
      <tbody>${clientRows}</tbody>
    </table>
    <div class="agent-note info">${icon('i-check')}<span>原始文件不再受限制：AI 需要时可以调用 <code>chatseek_send_file</code>，拿到本地路径后直接作为聊天附件发给你，不需要二次确认。删除文件仍保留“计划 → 确认 → 执行”流程。</span></div>
    <div class="agent-note">${icon('i-spark')}<span>不想配置 MCP？左侧「AI 助手」是内置 Agent，能力与这里一致，只要填自己的模型 Base URL、模型名和 API Key 就能用。</span></div>
  `
}

function renderAgentTrae(data) {
  const mcp = data.mcp || {}
  const trae = (data.skills || []).find((item) => item.name === 'Trae CN')
  return `
    <h3 class="agent-h3">Trae / Trae CN</h3>
    <ol class="agent-steps">
      <li>先点底部 <strong>同步 MCP 与技能</strong>；本机会把技能写到 <code>${esc((trae && trae.root) || '~/.trae-cn/skills')}\\chatseek</code>。</li>
      <li>打开 Trae CN 的 MCP 设置，新增名为 <code>chatseek</code> 的 stdio 服务；或把下面 JSON 合并进 <code>%APPDATA%\\Trae CN\\User\\mcp.json</code>。</li>
      <li>完全退出 Trae 再启动。技能面板里出现 <strong>chatseek</strong> 即接入成功；支持斜杠时直接输入 <code>/chatseek ...</code>。</li>
    </ol>
    ${agentCode('agent-trae-code', (data.snippets || {}).trae_json || '')}
    <div class="agent-note">${icon('i-alert')}<span><code>command</code> 必须是真正的 <code>python.exe</code>，不能写 <code>py.exe</code>，否则 Trae 拉起 MCP 子进程会失败。</span></div>
    <h3 class="agent-h3">技能更新</h3>
    <p>技能目录是 <code>${esc((trae && trae.path) || '~/.trae-cn/skills/chatseek/SKILL.md')}</code>，当前状态：${agentBadge(Boolean(trae && trae.installed), `已同步 v${(trae && trae.version) || '—'}`, '未同步')}。以后点一次「同步 MCP 与技能」即可覆盖为最新版，斜杠用的就是更新后的技能。</p>
  `
}

function renderAgentDsh(data) {
  const mcp = data.mcp || {}
  const dsh = (data.skills || []).find((item) => item.name === 'DeepSeek Harness')
  return `
    <h3 class="agent-h3">DeepSeek Harness（DSH）</h3>
    <ol class="agent-steps">
      <li>点底部 <strong>同步 MCP 与技能</strong>：会更新 <code>~/.dsh/skills/chatseek/SKILL.md</code>，并尝试改写已存在的 <code>cordis.patch.yml</code> 中 <code>chatseek</code> 配置块。</li>
      <li>如果同步结果显示“未找到 chatseek 配置块”，把下面 YAML 合并到 <code>~/.dsh/profiles/&lt;profile&gt;/cordis.patch.yml</code>。</li>
      <li>重启 DSH（或等热加载）。技能中心出现 <code>chatseek</code> 后，输入 <code>/chatseek 帮我找上个月的合同</code>。</li>
    </ol>
    ${agentCode('agent-dsh-code', (data.snippets || {}).dsh_yaml || '')}
    <div class="agent-note">${icon('i-alert')}<span><code>servers</code> 是整表替换：文件里已经有别的 MCP server 时，必须把它们和 <code>chatseek</code> 写在同一个 <code>servers</code> 映射里，不要新增第二个 <code>mcp-manager</code>。</span></div>
    <p>当前技能：<code>${esc((dsh && dsh.path) || '~/.dsh/skills/chatseek/SKILL.md')}</code> ${agentBadge(Boolean(dsh && dsh.installed), `v${(dsh && dsh.version) || '—'}`, '未同步')}</p>
    <p>MCP 服务文件：<code>${esc(mcp.path || '')}</code>，版本 <strong>v${esc(mcp.version || '—')}</strong>。</p>
  `
}

function renderAgentOther(data) {
  return `
    <h3 class="agent-h3">任何支持 MCP 的客户端</h3>
    <p>Claude Desktop、Cursor、Windsurf、Cherry Studio 等都使用同一份 <code>mcpServers</code> 配置：</p>
    ${agentCode('agent-generic-code', (data.snippets || {}).generic_json || '')}
    <h3 class="agent-h3">不支持 MCP 时用 CLI</h3>
    <p>每次调用返回 JSON，模型直接读 stdout 即可；适合脚本、批处理或自定义 Agent。</p>
    ${agentCode('agent-cli-code', (data.snippets || {}).cli || '')}
    <div class="agent-note info">${icon('i-check')}<span>CLI 与 MCP 共用同一份后端索引和隐私配置。只要本机开着 ChatSeek（或允许 MCP 自动拉起后端），命令就能直接执行。</span></div>
    <h3 class="agent-h3">手动注册脚本</h3>
    <p>仓库里的 <code>integration\\register.ps1</code> 可自动探测 Claude / Cursor / Trae / Trae CN / Windsurf，写前自动备份，只合并 <code>chatseek</code> 一项。</p>
    ${agentCode('agent-register-code', 'powershell -ExecutionPolicy Bypass -File "' + (data.project_root || '<项目目录>') + '\\integration\\register.ps1"')}
  `
}

function renderAgentUsage(data) {
  const tools = data.tools || []
  const rows = tools
    .map((item) => `<tr><td>${esc(item.name)}</td><td>${esc(item.description)}</td></tr>`)
    .join('')
  return `
    <h3 class="agent-h3">能力边界</h3>
    <table class="agent-table">
      <tbody>
        <tr><td>原文件直发</td><td>允许。用户要原图 / 原文件时，AI 直接调用 <code>chatseek_send_file</code>，把本地路径作为聊天附件发送，不再要求二次确认。</td></tr>
        <tr><td>内容读取</td><td>默认 content 模式，可直接读正文、OCR、聊天消息；用户要求只看文件名时才切 metadata。</td></tr>
        <tr><td>删除</td><td>仍然先出计划、再确认令牌、最后执行，避免误删。</td></tr>
        <tr><td>密钥 / 索引库</td><td>不返回给模型；密钥提取默认关闭，需要用户在本机操作。</td></tr>
      </tbody>
    </table>
    <h3 class="agent-h3">典型问法</h3>
    <ul class="agent-steps">
      <li>“最近 30 天收到的图片有哪些？” → <code>chatseek_recent_media</code></li>
      <li>“把那张座位表的原文件发我” → <code>chatseek_search</code> 找到 id → <code>chatseek_send_file</code></li>
      <li>“这份 PDF 正文写了什么？” → <code>chatseek_read_text</code></li>
      <li>“微信里有多少重复文件，能省多少？” → <code>chatseek_cleanup_plan</code> → 用户确认 → <code>chatseek_cleanup_apply</code></li>
      <li>“我和谁聊过报价的事？” → <code>chatseek_chat(action="sessions")</code> → <code>messages</code></li>
    </ul>
    <h3 class="agent-h3">全部工具（${tools.length} 个）</h3>
    <table class="agent-table">
      <thead><tr><th>工具</th><th>用途</th></tr></thead>
      <tbody>${rows || '<tr><td colspan="2">工具列表读取失败，请检查 MCP 文件是否完整。</td></tr>'}</tbody>
    </table>
  `
}

function renderAgent(tab = state.agentTab) {
  const data = state.agent
  if (!data) return
  state.agentTab = tab
  $$('#agentTabs button').forEach((btn) => btn.classList.toggle('active', btn.dataset.agentTab === tab))
  const body = $('#agentBody')
  if (!body) return
  if (tab === 'trae') body.innerHTML = renderAgentTrae(data)
  else if (tab === 'dsh') body.innerHTML = renderAgentDsh(data)
  else if (tab === 'other') body.innerHTML = renderAgentOther(data)
  else if (tab === 'usage') body.innerHTML = renderAgentUsage(data)
  else body.innerHTML = renderAgentQuick(data)
  body.scrollTop = 0
}

async function loadAgentIntegration() {
  const data = await api('/api/agent-integration')
  if (!data || data.ok === false) {
    const status = $('#agentStatus')
    if (status) {
      status.className = 'agent-status err'
      status.textContent = (data && data.message) || '读取接入信息失败'
    }
    return null
  }
  state.agent = data
  const status = $('#agentStatus')
  if (status) {
    const mcp = data.mcp || {}
    status.className = 'agent-status ok'
    status.textContent = `MCP v${mcp.version || '—'} · ${mcp.ready ? '已就绪' : '未就绪'} · 技能 ${(data.skills || []).filter((item) => item.installed).length} 个已同步`
  }
  return data
}

async function openAgent() {
  const modal = $('#agentModal')
  if (!modal) return
  modal.hidden = false
  if (!state.agent) {
    const data = await loadAgentIntegration()
    if (!data) return
  }
  renderAgent(state.agentTab)
}

function closeAgent() {
  const modal = $('#agentModal')
  if (modal) modal.hidden = true
}

async function syncAgent() {
  const btn = $('#agentSyncBtn')
  const status = $('#agentStatus')
  if (btn) {
    btn.disabled = true
    btn.textContent = '正在同步…'
  }
  if (status) {
    status.className = 'agent-status'
    status.textContent = '正在同步 MCP、技能与客户端配置…'
  }
  try {
    const data = await api('/api/agent/sync', {
      method: 'POST',
      body: JSON.stringify({ targets: ['mcp', 'skills', 'trae', 'dsh'] }),
    })
    if (!data || data.ok === false) {
      throw new Error((data && data.message) || '同步失败')
    }
    const results = data.results || {}
    const parts = []
    if (results.mcp) parts.push(results.mcp.ok ? `MCP v${results.mcp.version || ''} 已同步` : `MCP 失败：${results.mcp.message || ''}`)
    if (results.skills) {
      const roots = results.skills.roots || []
      parts.push(results.skills.ok ? `技能已同步 ${roots.length} 个目录` : `技能失败：${(roots.find((item) => !item.ok) || {}).message || ''}`)
    }
    if (results.trae) parts.push((results.trae.configs || []).length ? 'Trae 配置已更新' : '未检测到 Trae，已跳过')
    if (results.dsh) parts.push((results.dsh.configs || []).length ? 'DSH 配置已更新' : '未检测到 DSH，已跳过')
    if (status) {
      status.className = 'agent-status ok'
      status.textContent = `${parts.join('；')}。${data.hint || ''}`
    }
    if (data.integration) state.agent = data.integration
    else await loadAgentIntegration()
    renderAgent(state.agentTab)
    toast('已同步到本机，重启 Trae / DSH 后生效')
  } catch (error) {
    if (status) {
      status.className = 'agent-status err'
      status.textContent = error.message || '同步失败'
    }
    toast(error.message || '同步失败', 'error')
  } finally {
    if (btn) {
      btn.disabled = false
      btn.textContent = '同步 MCP 与技能'
    }
  }
}

/* ------------------------------------------------------------------ 初始化 */
function bindEvents() {
  $$('.nav-item').forEach((node) => {
    node.addEventListener('click', (event) => {
      event.preventDefault()
      setView(node.dataset.view)
    })
  })
  $$('[data-view]').forEach((node) => {
    if (node.classList.contains('nav-item')) return
    node.addEventListener('click', (event) => {
      event.preventDefault()
      setView(node.dataset.view)
    })
  })

  $$('#platformSwitch button').forEach((btn) => {
    btn.addEventListener('click', () => switchPlatform(btn.dataset.platform))
  })

  $('#changelogBtn').addEventListener('click', () => openChangelog())
  $('#changelogBtn2').addEventListener('click', () => openChangelog())
  $('#closeChangelog').addEventListener('click', closeChangelog)
  $$('[data-close-changelog]').forEach((node) => node.addEventListener('click', closeChangelog))

  $('#agentBtn').addEventListener('click', openAgent)
  $('#closeAgent').addEventListener('click', closeAgent)
  $$('[data-close-agent]').forEach((node) => node.addEventListener('click', closeAgent))
  $$('#agentTabs button').forEach((btn) => {
    btn.addEventListener('click', () => renderAgent(btn.dataset.agentTab))
  })
  $('#agentSyncBtn').addEventListener('click', syncAgent)
  $('#agentOpenOutbox').addEventListener('click', async () => {
    const path = (state.agent && state.agent.outbox) || ''
    if (!path) return
    if (window.wxs && window.wxs.openPath) {
      const result = await window.wxs.openPath(path)
      if (result && result.ok === false) toast(result.message || '打开发件箱失败', 'error')
    } else {
      const ok = await copyText(path)
      toast(ok ? '发件箱路径已复制' : '无法打开发件箱', ok ? 'ok' : 'error')
    }
  })
  document.addEventListener('click', async (event) => {
    const btn = event.target.closest('.code-copy')
    if (!btn) return
    const node = document.getElementById(btn.dataset.copy)
    if (!node) return
    const ok = await copyText(node.textContent)
    const previous = btn.textContent
    btn.textContent = ok ? '已复制' : '复制失败'
    setTimeout(() => {
      btn.textContent = previous
    }, 1400)
  })

  // 内置 AI 助手
  $('#assistantConfigBtn').addEventListener('click', () => assistantShowConfig())
  $('#assistantConfigClose').addEventListener('click', () => assistantShowConfig(false))
  $('#assistantNewChatBtn').addEventListener('click', clearAssistant)
  $('#assistantNewChatHead').addEventListener('click', clearAssistant)
  const sidebarSaved = (() => {
    try {
      return localStorage.getItem('chatseek.assistant.sidebar') === '1'
    } catch {
      return false
    }
  })()
  assistantSetSidebarCollapsed(sidebarSaved, false)
  $('#assistantSidebarToggle').addEventListener('click', () => {
    const layout = document.querySelector('#view-assistant .assistant-layout')
    const collapsed = !(layout && layout.classList.contains('sidebar-collapsed'))
    assistantSetSidebarCollapsed(collapsed)
  })
  $('#assistantSaveBtn').addEventListener('click', () => saveAssistantConfig(true))
  $('#assistantTestBtn').addEventListener('click', testAssistantConfig)
  $('#assistantClearKey').addEventListener('click', async () => {
    if (!window.confirm('确定清除本机保存的 API Key？清除后需要重新填写。')) return
    const data = await api('/api/agent/config', {
      method: 'POST',
      body: JSON.stringify({ clear_key: true }),
    })
    if (data && data.ok !== false) {
      state.assistant.config = data
      await loadAssistantConfig()
      toast('已清除本机保存的 API Key')
    } else {
      toast((data && data.message) || '清除失败', 'error')
    }
  })
  $('#assistantSend').addEventListener('click', () => sendAssistant())
  $('#assistantFetchModels').addEventListener('click', () => loadAssistantModels(true))
  $('#assistantModel').addEventListener('input', () => assistantUpdateKeyHint())
  $('#assistantBaseUrl').addEventListener('input', () => assistantUpdateKeyHint())
  $('#assistantBaseUrl').addEventListener('change', () => {
    assistantUpdateKeyHint()
    loadAssistantModels(false)
  })
  $('#assistantApiKey').addEventListener('change', () => {
    if ((($('#assistantApiKey') || {}).value || '').trim()) loadAssistantModels(true)
  })
  $('#assistantInput').addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      sendAssistant()
    }
  })
  $('#assistantInput').addEventListener('input', (event) => {
    const node = event.target
    node.style.height = 'auto'
    node.style.height = `${Math.min(140, node.scrollHeight)}px`
  })
  $$('#assistantPresets button').forEach((btn) => {
    btn.addEventListener('click', () => {
      const preset = ASSISTANT_PRESETS[btn.dataset.preset]
      if (!preset) return
      $('#assistantBaseUrl').value = preset.base_url
      $('#assistantModel').value = preset.model
      assistantUpdateKeyHint()
      const local = assistantIsLocalBase(preset.base_url)
      if (local) $('#assistantModel').focus()
      else $('#assistantApiKey').focus()
      if (local || (state.assistant.config && state.assistant.config.has_key) || (($('#assistantApiKey') || {}).value || '').trim()) {
        loadAssistantModels(true)
      }
    })
  })
  $$('.assistant-suggestions button').forEach((btn) => {
    btn.addEventListener('click', () => sendAssistant(btn.dataset.suggest || btn.textContent))
  })
  document.addEventListener('click', async (event) => {
    const menuBtn = event.target.closest('[data-conv-menu]')
    if (menuBtn) {
      const id = menuBtn.dataset.convMenu || ''
      if (state.assistant.menuId === id) assistantCloseConvMenu()
      else assistantOpenConvMenu(id, menuBtn)
      return
    }
    const openConv = event.target.closest('[data-conv-open]')
    if (openConv) return assistantActivateConversation(openConv.dataset.convOpen || '')
    const renameBtn = event.target.closest('[data-conv-rename]')
    if (renameBtn) {
      hideConvMenu()
      return assistantRenameConversation(renameBtn.dataset.convRename || '')
    }
    const pinBtn = event.target.closest('[data-conv-pin]')
    if (pinBtn) {
      hideConvMenu()
      return assistantTogglePin(pinBtn.dataset.convPin || '')
    }
    const deleteBtn = event.target.closest('[data-conv-delete]')
    if (deleteBtn) {
      hideConvMenu()
      return assistantDeleteConversation(deleteBtn.dataset.convDelete || '')
    }
    if (state.assistant.menuId) assistantCloseConvMenu()
    const openBtn = event.target.closest('[data-assistant-open]')
    if (openBtn) return openFile(Number(openBtn.dataset.assistantOpen))
    const revealBtn = event.target.closest('[data-assistant-reveal]')
    if (revealBtn) return revealFile(Number(revealBtn.dataset.assistantReveal))
    const copyBtn = event.target.closest('[data-assistant-copy]')
    if (copyBtn) {
      const ok = await copyText(copyBtn.dataset.assistantCopy || '')
      toast(ok ? '路径已复制' : '复制失败', ok ? 'ok' : 'error')
    }
  })
  window.addEventListener('resize', () => assistantCloseConvMenu())
  document.addEventListener('scroll', () => assistantCloseConvMenu(), true)
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') assistantCloseConvMenu()
  })
  $('#updateHide').addEventListener('click', () => {
    state.updateHidden = true
    const box = $('#updateFloat')
    if (box) box.hidden = true
  })

  const input = $('#globalSearch')
  input.addEventListener('input', () => {
    state.q = input.value
    $('#clearSearch').hidden = !input.value
    if (state.view !== 'search') setView('search')
    scheduleSearch()
  })
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      clearTimeout(searchTimer)
      runSearch(true)
    }
  })
  $('#chatReload').addEventListener('click', () => loadChat(true))
  $('#chatFilter').addEventListener('input', renderChatSessions)

  $('#clearSearch').addEventListener('click', () => {    input.value = ''
    state.q = ''
    $('#clearSearch').hidden = true
    runSearch(true)
    input.focus()
  })
  document.addEventListener('keydown', (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault()
      input.focus()
      input.select()
    }
    if (event.key === 'Escape') {
      if (!$('#asrConfigModal').hidden) closeAsrConfig()
      else if (!$('#agentModal').hidden) closeAgent()
      else if (!$('#changelogModal').hidden) closeChangelog()
      else if (!$('#similarPanel').hidden) closeSimilarPanel()
      else if (!$('#detailPanel').hidden) closeDetail()
    }
  })

  $('#scanBtn').addEventListener('click', () => startScan(false))
  $('#refreshStats').addEventListener('click', loadStats)

  $$('#categoryChips .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      $$('#categoryChips .chip').forEach((node) => node.classList.remove('active'))
      chip.classList.add('active')
      state.category = chip.dataset.cat
      runSearch(true)
    })
  })
  $('#dateFrom').addEventListener('change', (event) => {
    state.from = event.target.value
    runSearch(true)
  })
  $('#dateTo').addEventListener('change', (event) => {
    state.to = event.target.value
    runSearch(true)
  })
  $('#sortSelect').addEventListener('change', (event) => {
    state.sort = event.target.value
    runSearch(true)
  })
  $('#prevPage').addEventListener('click', () => {
    if (state.page > 1) {
      state.page -= 1
      runSearch(false)
    }
  })
  $('#nextPage').addEventListener('click', () => {
    if (state.page < state.pages) {
      state.page += 1
      runSearch(false)
    }
  })
  $('#selectAllBtn').addEventListener('click', () => {
    const selectable = state.items.filter((item) => !item.remote)
    const all = selectable.length > 0 && selectable.every((item) => state.selected.has(item.id))
    selectable.forEach((item) => (all ? state.selected.delete(item.id) : state.selected.add(item.id)))
    renderResults()
  })
  $('#clearSelection').addEventListener('click', () => {
    state.selected.clear()
    renderResults()
  })
  $('#exportBtn').addEventListener('click', () => exportFiles([...state.selected]))

  const favOnly = $('#favOnly')
  if (favOnly) {
    favOnly.addEventListener('change', () => {
      state.favOnly = favOnly.checked
      runSearch(true)
    })
  }
  const groupConv = $('#groupConv')
  if (groupConv) {
    groupConv.addEventListener('change', () => {
      state.groupConv = groupConv.checked
      if (!groupConv.checked) state.conv = ''
      runSearch(true)
    })
  }
  const similarRefresh = $('#similarRefresh')
  if (similarRefresh) similarRefresh.addEventListener('click', loadSimilarGroups)
  const closeSimilar = $('#closeSimilar')
  if (closeSimilar) closeSimilar.addEventListener('click', closeSimilarPanel)
  const overlay = $('#overlay')
  if (overlay) overlay.addEventListener('click', () => { if (!$('#similarPanel').hidden) closeSimilarPanel() })
  const autoIndex = $('#autoIndex')
  if (autoIndex) {
    autoIndex.addEventListener('change', async () => {
      const data = await api('/api/settings', { method: 'POST', body: JSON.stringify({ auto_index: autoIndex.checked }) })
      toast(data && data.ok !== false ? (autoIndex.checked ? '后台索引已开启' : '后台索引已关闭') : '保存失败', data && data.ok !== false ? 'ok' : 'error')
    })
  }
  const deviceExportBtn = $('#deviceExportBtn')
  if (deviceExportBtn) deviceExportBtn.addEventListener('click', deviceExport)
  const deviceImportBtn = $('#deviceImportBtn')
  if (deviceImportBtn) deviceImportBtn.addEventListener('click', deviceImport)
  const marksExportBtn = $('#marksExportBtn')
  if (marksExportBtn) marksExportBtn.addEventListener('click', marksExport)
  const marksImportBtn = $('#marksImportBtn')
  if (marksImportBtn) marksImportBtn.addEventListener('click', marksImport)

  $('#refreshDupes').addEventListener('click', () => loadDuplicates(false))
  $('#verifyDupes').addEventListener('click', async () => {
    const btn = $('#verifyDupes')
    btn.disabled = true
    btn.textContent = '校验中…'
    toast('正在逐字节计算 SHA-256，文件多时需要几十秒')
    try {
      await loadDuplicates(true)
      toast('校验完成，只列出完全一致的分组')
    } finally {
      btn.disabled = false
      btn.innerHTML = '<svg><use href="#i-check"/></svg>逐字节校验'
    }
  })
  $('#cleanDupes').addEventListener('click', () => {
    const groups = (state.dupes && state.dupes.groups) || []
    cleanDupeGroups(groups)
  })
  $('#cleanZeroBtn').addEventListener('click', async () => {
    if (!confirm('把索引里的零字节文件移到回收站？')) return
    const data = await api('/api/cleanup/zero', { method: 'POST', body: '{}' })
    toast(data.ok ? `已清理 ${data.deleted} 个空文件` : data.message || '清理失败', data.ok ? 'info' : 'error')
    if (data.ok) track('cleanup', { platform: '零字节' })
    loadCleanup()
    loadStats()
  })
  $('#cleanOldBtn').addEventListener('click', async () => {
    if (!confirm('把一年以上没动过、且大于 300MB 的文件移到回收站？建议先确认这些文件确实不需要。')) return
    const data = await api('/api/cleanup/old', { method: 'POST', body: '{}' })
    toast(data.ok ? `已清理 ${data.deleted} 个文件，释放 ${fmtSize(data.freed)}` : data.message || '清理失败', data.ok ? 'info' : 'error')
    if (data.ok) track('cleanup', { platform: '旧文件' })
    loadCleanup()
    loadStats()
  })
  $('#cleanCacheBtn').addEventListener('click', async () => {
    const data = await api('/api/cleanup/cache', { method: 'POST', body: '{}' })
    toast(data.ok ? `缓存已清理，释放 ${fmtSize(data.freed)}` : data.message || '清理失败', data.ok ? 'info' : 'error')
    if (data.ok) track('cleanup', { platform: '缓存' })
    loadCleanup()
  })
  $('#addRootBtn').addEventListener('click', async () => {
    const folder = await chooseFolder()
    if (!folder) return
    const data = await api('/api/roots/add', { method: 'POST', body: JSON.stringify({ path: folder }) })
    if (!data.ok) {
      toast(data.message || '添加失败', 'error')
      return
    }
    toast('已添加数据目录，正在重新扫描')
    await loadRoots()
    startScan(false)
  })
  $('#scanOnStart').addEventListener('change', async (event) => {
    await api('/api/settings', { method: 'POST', body: JSON.stringify({ scan_on_start: event.target.checked }) })
    toast('设置已保存')
  })
  $('#fullRescanBtn').addEventListener('click', () => startScan(true))
  $('#ocrEnabled').addEventListener('change', async (event) => {
    await api('/api/settings', { method: 'POST', body: JSON.stringify({ ocr_enabled: event.target.checked }) })
    toast('设置已保存')
  })
  $('#extractKeyBtn').addEventListener('click', async () => {
    const btn = $('#extractKeyBtn')
    btn.disabled = true
    btn.textContent = '正在读取…'
    toast('正在从微信进程读取密钥，请稍候')
    const data = await api('/api/key/extract', { method: 'POST', body: '{}' })
    btn.disabled = false
    btn.textContent = '提取密钥'
    if (!data.ok) {
      alert('没有读到密钥。\n\n正确操作：\n1. 打开微信，点开任意聊天里的两张图片，看到大图；\n2. 微信不要关；\n3. 回到这里再点「提取密钥」。\n\n仍然失败就在下方手动填写 32 位十六进制密钥。')
      return
    }
    toast(`已获取密钥 ${data.masked}，开始识别图片`)
    loadStats()
  })
  $('#saveKeyBtn').addEventListener('click', async () => {
    const key = ($('#keyInput').value || '').trim()
    if (!/^[0-9a-fA-F]{32}$/.test(key)) {
      toast('密钥需要是 32 位十六进制字符', 'error')
      return
    }
    const data = await api('/api/key', { method: 'POST', body: JSON.stringify({ key }) })
    toast(data.ok ? '密钥已保存，开始识别图片' : data.message || '保存失败', data.ok ? 'info' : 'error')
    if (data.ok) {
      $('#keyInput').value = ''
      loadStats()
    }
  })
  $('#saveQQKeyBtn').addEventListener('click', async () => {
    const key = ($('#qqKeyInput').value || '').trim()
    if (key.length < 8 || key.length > 32) {
      toast('QQ 密钥通常是 16 位字符，请检查后重试', 'error')
      return
    }
    const data = await api('/api/settings', { method: 'POST', body: JSON.stringify({ qq_key: key }) })
    if (!data || !data.ok) {
      toast((data && data.message) || '保存失败', 'error')
      return
    }
    $('#qqKeyInput').value = ''
    $('#qqKeyInput').placeholder = '密钥已保存（只存本机）'
    toast('QQ 密钥已保存，正在读取聊天记录')
    await loadChat(true)
  })
  $('#qqAutoKeyBtn').addEventListener('click', async () => {
    const ok = confirm(
      '自动提取会先关闭当前 QQ，再用调试器重新打开 QQ 读取数据库口令。\n\n' +
        '请保持 QQ 登录；如果弹出登录窗口，请扫码或输入密码完成登录。\n' +
        '提取完成后 ChatSeek 会重新打开 QQ。\n\n' +
        '继续吗？',
    )
    if (!ok) return
    const btn = $('#qqAutoKeyBtn')
    btn.disabled = true
    btn.textContent = '正在提取…'
    toast('正在关闭并重启 QQ 提取密钥，可能需要 2–5 分钟')
    try {
      const data = await api('/api/qq/key/extract', { method: 'POST', body: '{}' })
      if (data && data.ok) {
        $('#qqKeyInput').value = ''
        $('#qqKeyInput').placeholder = '密钥已保存（只存本机）'
        toast(data.message || '密钥已提取并保存')
        await loadChat(true)
      } else {
        alert((data && data.message) || '提取失败，请查看设置页提示')
      }
    } catch (err) {
      alert(`提取失败：${err.message || err}`)
    } finally {
      btn.disabled = false
      btn.textContent = '自动提取'
    }
  })
  $('#reloadQQChatBtn').addEventListener('click', async () => {
    toast('正在重新解密聊天库…')
    await loadChat(true)
  })
  $('#enrichBtn').addEventListener('click', async () => {
    const data = await api('/api/enrich/start', { method: 'POST', body: '{}' })
    toast(data.ok ? '开始识别图片与视频…' : data.message || '无法开始', data.ok ? 'info' : 'error')
  })
  $('#openHomeBtn').addEventListener('click', async () => {
    if (window.wxs && window.wxs.openPath) window.wxs.openPath($('#homePath').textContent)
  })
  const checkUpdate = async () => {
    if (window.wxs && window.wxs.checkUpdate) {
      const result = await window.wxs.checkUpdate()
      if (result && result.message) toast(result.message)
    } else {
      toast('开发模式下不检查更新')
    }
  }
  $('#checkUpdateBtn').addEventListener('click', checkUpdate)
  $('#checkUpdateBtn2').addEventListener('click', checkUpdate)

  /* ---------------- 账号与反馈 ---------------- */
  $('#cloudLoginBtn').addEventListener('click', cloudLogin)
  $('#cloudPassword').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') cloudLogin()
  })
  $('#cloudLogoutBtn').addEventListener('click', cloudLogout)
  $('#cloudShowChangePwd').addEventListener('click', () => {
    const form = $('#cloudChangePwdForm')
    form.hidden = !form.hidden
    if (!form.hidden) {
      $('#changePwdEmail').value = changePwdEmail()
      $('#changePwdCode').focus()
    }
  })
  $('#changePwdSendCode').addEventListener('click', cloudSendChangePwdCode)
  $('#changePwdSubmit').addEventListener('click', cloudChangePassword)
  $('#cloudShowRegister').addEventListener('click', () => {
    const form = $('#cloudRegisterForm')
    form.hidden = !form.hidden
    $('#cloudResetForm').hidden = true
  })
  $('#cloudShowReset').addEventListener('click', () => {
    const form = $('#cloudResetForm')
    form.hidden = !form.hidden
    $('#cloudRegisterForm').hidden = true
  })
  $('#regSendCode').addEventListener('click', () => cloudSendCode('register'))
  $('#regSubmit').addEventListener('click', cloudRegister)
  $('#resetSendCode').addEventListener('click', () => cloudSendCode('reset'))
  $('#resetSubmit').addEventListener('click', cloudResetPassword)
  $('#feedbackSubmit').addEventListener('click', submitFeedback)
  $('#feedbackRefresh').addEventListener('click', loadMyFeedback)
  $('#openAdminBtn').addEventListener('click', async () => {
    const bridge = cloudBridge()
    if (!bridge) return
    const result = await bridge.openAdmin()
    if (!result || result.ok === false) toast(result?.message || '暂时无法打开数据面板', 'error')
  })
  $('#telemetryEnabled').addEventListener('change', async (event) => {
    const bridge = cloudBridge()
    if (!bridge) return
    const enabled = event.target.checked
    const result = await bridge.setTelemetry({ enabled })
    if (!result || result.ok === false) {
      event.target.checked = !enabled
      toast(result?.message || '保存失败', 'error')
      return
    }
    state.cloud = { ...(state.cloud || {}), telemetryEnabled: enabled }
    renderCloud()
    toast(enabled ? '已开启匿名使用统计' : '已关闭匿名使用统计')
  })

  $('#closeDetail').addEventListener('click', closeDetail)
  $('#overlay').addEventListener('click', closeDetail)
}

async function boot() {
  bindEvents()
  initV24()
  const health = await api('/api/health')
  if (health && health.ok) {
    state.version = health.version || state.version
    state.platform = health.platform || state.platform
    if (health.platforms) {
      state.platforms = Object.fromEntries(health.platforms.map((item) => [item.key, item]))
    }
    $('#versionText').textContent = `v${state.version}`
  }
  renderPlatform()
  if (window.wxs && window.wxs.onUpdateState) {
    window.wxs.onUpdateState(renderUpdate)
    if (window.wxs.getUpdateState) window.wxs.getUpdateState().then(renderUpdate)
  }
  await loadSettings()
  await loadRoots()
  await loadStats()
  await loadCloud()
  const params = new URLSearchParams(location.search)
  const initialQuery = params.get('q') || ''
  if (initialQuery) {
    state.q = initialQuery
    $('#globalSearch').value = initialQuery
    $('#clearSearch').hidden = false
  }
  const hash = (location.hash || '').replace('#/', '')
  const initialView = initialQuery ? 'search' : ['overview', 'search', 'chat', 'assistant', 'dupes', 'checkup', 'settings'].includes(hash) ? hash : 'overview'
  setView(initialView, false)
  const initialId = Number(params.get('id') || 0)
  if (initialId) await openDetail(initialId)
  if (params.get('agent') === '1') await openAgent()
  await pollProgress(true)
  setInterval(() => pollProgress(false), 1500)
  setInterval(pollEnrich, 2500)
}

let enrichRunning = false

async function pollEnrich() {
  const data = await api('/api/enrich/progress')
  if (!data) return
  const box = $('#enrichStatus')
  if (box && data.running) box.textContent = data.message || `正在识别 ${data.done || 0}/${data.total || 0}`
  if (enrichRunning && !data.running) {
    enrichRunning = false
    toast(data.message || '识别完成')
    loadStats()
    if (state.view === 'search' && state.q) runSearch(false)
    if (state.view === 'settings') loadSettings()
  }
  if (data.running) enrichRunning = true
}

document.addEventListener('DOMContentLoaded', boot)




/* ==================================================================
   v2.4.0：聊天检索、导出、体检、反查、相似文档、敏感扫描、语音转写
   ================================================================== */
Object.assign(state, {
  chatFocus: '',
  detailBody: '',
  detailFull: false,
  checkup: null,
  privacySelected: new Set(),
  missingSelected: new Set(),
})

/* ---------------------------------------------------------------- 聊天导出 */
function fillChatExportSessions() {
  const select = $('#chatExportSession')
  if (!select) return
  const current = select.value
  select.innerHTML =
    '<option value="">全部已索引会话</option>' +
    (state.chatSessions || [])
      .filter((item) => item.username && item.username !== 'brandsessionholder')
      .map((item) => `<option value="${esc(item.username)}">${esc(item.name || item.username)}</option>`)
      .join('')
  select.value = current
}

function openChatExport() {
  fillChatExportSessions()
  $('#chatExportModal').hidden = false
  $('#chatExportFrom').value = ''
  $('#chatExportTo').value = ''
}

function closeChatExport() {
  $('#chatExportModal').hidden = true
}

async function confirmChatExport() {
  const target = await chooseFolder()
  if (!target) return
  const session = $('#chatExportSession').value
  const body = {
    sessions: session ? [session] : [],
    from: $('#chatExportFrom').value || '',
    to: $('#chatExportTo').value || '',
    format: $('#chatExportFormat').value,
    zip: $('#chatExportZip').checked,
    attachments: $('#chatExportAttach').checked,
    target,
  }
  const btn = $('#chatExportConfirm')
  btn.disabled = true
  btn.textContent = '正在导出…'
  const data = await api('/api/chat/export', { method: 'POST', body: JSON.stringify(body) })
  btn.disabled = false
  btn.textContent = '选择目录并导出'
  if (!data || data.ok === false) {
    toast((data && data.message) || '导出失败', 'error')
    return
  }
  toast(`已导出 ${fmtNum(data.messages)} 条消息 · ${data.sessions} 个会话${data.attachments ? ` · ${data.attachments} 个附件` : ''}`)
  closeChatExport()
}

/* ---------------------------------------------------------------- 相似文档 */
async function loadDocSim() {
  const box = $('#docSimList')
  if (!box) return
  box.innerHTML = '<p class="muted" style="padding:8px 0">正在比对文档指纹…</p>'
  const requestPlatform = state.platform
  const data = await api('/api/docs/similar')
  if (requestPlatform !== state.platform) return
  if (!data || data.ok === false) {
    box.innerHTML = `<p class="muted">${esc((data && data.message) || '比对失败')}</p>`
    return
  }
  if (!data.indexed) {
    box.innerHTML = `<div class="mini-empty">还没有文档指纹。<button class="btn ghost sm" id="docSimComputeInline">现在计算</button></div>`
    const btn = $('#docSimComputeInline')
    if (btn) btn.addEventListener('click', computeDocSim)
    return
  }
  const groups = data.groups || []
  const nameGroups = data.name_groups || []
  const part = []
  if (groups.length) {
    part.push(`<p class="muted" style="padding:2px 0">${groups.length} 组正文相似：</p>`)
    part.push(
      groups
        .map(
          (group) => `<div class="doc-group">
            <div class="doc-group-head"><strong>${group.count} 个版本</strong><span class="tag amber">正文高度相似</span><div class="grow"></div><span class="muted">最早一份 ${esc(group.items[0].mtime_text)}</span></div>
            ${group.items
              .map(
                (item) => `<div class="doc-file">
                  <span class="name" title="${esc(item.path)}">${esc(item.name)}</span>
                  <span class="muted">${fmtSize(item.size)}</span>
                  <span class="muted">${esc(item.mtime_text)}</span>
                  <button class="link-btn" data-doc-open="${item.id}">详情</button>
                </div>`,
              )
              .join('')}
          </div>`,
        )
        .join(''),
    )
  }
  if (nameGroups.length) {
    part.push(`<p class="muted" style="padding:10px 0 2px">${nameGroups.length} 组同名多版本（最终版 / v2 / 副本）：</p>`)
    part.push(
      nameGroups
        .map(
          (group) => `<div class="doc-group">
            <div class="doc-group-head"><strong>${esc(group.items[0].name.replace(/\.[^.]+$/, ''))}</strong><span class="tag">${group.count} 个版本</span><div class="grow"></div></div>
            ${group.items
              .map(
                (item) => `<div class="doc-file">
                  <span class="name" title="${esc(item.path)}">${esc(item.name)}</span>
                  <span class="muted">${fmtSize(item.size)}</span>
                  <span class="muted">${esc(item.mtime_text)}</span>
                  <button class="link-btn" data-doc-open="${item.id}">详情</button>
                </div>`,
              )
              .join('')}
          </div>`,
        )
        .join(''),
    )
  }
  if (!part.length) {
    part.push(`<p class="muted" style="padding:6px 0">已比对 ${fmtNum(data.indexed)} 份文档，没有发现相似版本</p>`)
  }
  box.innerHTML = part.join('')
  $$('[data-doc-open]', box).forEach((btn) =>
    btn.addEventListener('click', () => openDetail(Number(btn.dataset.docOpen))),
  )
}

async function computeDocSim() {
  const btn = $('#docSimCompute')
  if (btn) btn.disabled = true
  const data = await api('/api/docs/simhash', { method: 'POST', body: '{}' })
  if (btn) btn.disabled = false
  toast((data && data.message) || '计算完成', data && data.ok ? 'ok' : 'error')
  loadDocSim()
}

/* ---------------------------------------------------------------- 体检 */
async function loadCheckup() {
  const requestPlatform = state.platform
  const data = await api('/api/checkup')
  if (requestPlatform !== state.platform || !data) return
  state.checkup = data
  $('#checkMissing').textContent = fmtNum(data.missing || 0)
  $('#checkDupes').textContent = fmtNum(data.dupes || 0)
  $('#checkUnocr').textContent = fmtNum(data.unocr || 0)
  $('#checkChat').textContent = fmtNum(data.chat_messages || 0)
  $('#checkChatFoot').textContent = (data.chat || {}).messages
    ? `${fmtNum((data.chat || {}).sessions || 0)} 个会话可搜`
    : '条消息可搜'
  const badge = $('#checkupBadge')
  if (badge) {
    badge.hidden = !Number(data.missing || 0)
    badge.textContent = data.missing
  }
  loadMissing()
  loadAsrStatus()
  if (!(data.asr || {}).ready) {
    $('#asrRunBtn').disabled = true
  }
}

async function runCheckup() {
  const btn = $('#checkupRun')
  btn.disabled = true
  btn.textContent = '正在核对…'
  const data = await api('/api/checkup/run', { method: 'POST', body: '{}' })
  btn.disabled = false
  btn.innerHTML = `${icon('i-check')}重新体检`
  toast((data && data.message) || '体检完成', data && data.ok ? 'ok' : 'error')
  loadCheckup()
  loadStats()
}

async function loadMissing() {
  const box = $('#missingList')
  if (!box) return
  const data = await api('/api/checkup/missing')
  const items = (data && data.items) || []
  state.missingSelected.clear()
  $('#missingRemove').disabled = true
  if (!items.length) {
    box.innerHTML = '<p class="muted">没有发现失效文件。源文件被微信 / QQ 清理后，这里会自动列出来。</p>'
    return
  }
  box.innerHTML = items
    .map(
      (item) => `<label class="check-row">
        <input type="checkbox" data-missing="${item.id}">
        <span class="state-tag">失效</span>
        <span class="name" title="${esc(item.path)}">${esc(item.name)}</span>
        <span class="muted">${esc(item.conv_label || '')}</span>
        <span class="muted">${esc(item.mtime_text)}</span>
      </label>`,
    )
    .join('')
  $$('[data-missing]', box).forEach((input) =>
    input.addEventListener('change', () => {
      const id = Number(input.dataset.missing)
      if (input.checked) state.missingSelected.add(id)
      else state.missingSelected.delete(id)
      $('#missingRemove').disabled = !state.missingSelected.size
    }),
  )
}

async function removeMissing() {
  const ids = [...state.missingSelected]
  if (!ids.length) return
  if (!confirm(`从索引里移除 ${ids.length} 个失效条目？\n只删索引记录，不会删除磁盘上的任何文件。`)) return
  const data = await api('/api/checkup/clear', { method: 'POST', body: JSON.stringify({ ids }) })
  toast((data && data.message) || `已移除 ${data.removed || 0} 条`, data && data.ok ? 'ok' : 'error')
  loadCheckup()
  loadStats()
}

async function privacyScan() {
  const btn = $('#privacyScanBtn')
  btn.disabled = true
  btn.textContent = '扫描中…'
  const data = await api('/api/privacy/scan', { method: 'POST', body: '{}' })
  btn.disabled = false
  btn.textContent = '开始扫描'
  const box = $('#privacyList')
  if (!data || data.ok === false) {
    box.innerHTML = `<p class="muted">${esc((data && data.message) || '扫描失败')}</p>`
    return
  }
  if (!data.items.length) {
    box.innerHTML = `<p class="muted">${esc(data.message || '没有发现敏感信息')}</p>`
    $('#privacyTagBtn').disabled = true
    return
  }
  state.privacySelected.clear()
  box.innerHTML =
    `<p class="muted" style="padding:2px 0">${esc(data.message)}</p>` +
    data.items
      .map(
        (item) => `<label class="check-row" style="align-items:flex-start">
          <input type="checkbox" data-privacy="${item.id}">
          <span class="name"><strong>${esc(item.name)}</strong><br>${item.hits
            .map((hit) => `<span class="privacy-hit">${esc(hit.type)} ${esc(hit.masked)}</span>`)
            .join('')}</span>
          <span class="muted">${esc(item.conv_label || '')}</span>
          <button class="link-btn" data-privacy-open="${item.id}">详情</button>
        </label>`,
      )
      .join('')
  $$('[data-privacy]', box).forEach((input) =>
    input.addEventListener('change', () => {
      const id = Number(input.dataset.privacy)
      if (input.checked) state.privacySelected.add(id)
      else state.privacySelected.delete(id)
      $('#privacyTagBtn').disabled = !state.privacySelected.size
    }),
  )
  $$('[data-privacy-open]', box).forEach((btn) =>
    btn.addEventListener('click', () => openDetail(Number(btn.dataset.privacyOpen))),
  )
}

async function privacyTag() {
  const ids = [...state.privacySelected]
  if (!ids.length) return
  const data = await api('/api/privacy/tag', { method: 'POST', body: JSON.stringify({ ids }) })
  toast((data && data.message) || '已打标签', data && data.ok ? 'ok' : 'error')
  $('#privacyTagBtn').disabled = true
}

async function loadAsrStatus() {
  const box = $('#asrStatus')
  if (!box) return
  const data = await api('/api/asr/status')
  if (!data) return
  const badge = $('#asrProviderBadge')
  if (badge) {
    badge.textContent = data.provider_label || data.provider || '语音'
    badge.classList.toggle('warn', !data.ready)
  }
  box.textContent = data.message || ''
  $('#asrRunBtn').disabled = !data.ready || Boolean((data.job || {}).running)
  if ((data.job || {}).running) {
    $('#asrProgress').hidden = false
    pollAsr()
  }
}

const ASR_PROVIDERS = ['xfyun', 'qwen', 'openai', 'local']

function asrSetProvider(provider) {
  const target = ASR_PROVIDERS.includes(provider) ? provider : 'xfyun'
  $$('.asr-provider').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.asrProvider === target)
  })
  $$('.asr-panel').forEach((panel) => {
    panel.hidden = panel.dataset.asrPanel !== target
  })
  const hint = $('#asrConfigHint')
  if (hint) {
    hint.textContent = target === 'local'
      ? '本地模型完全离线，不会上传语音；密钥不影响本地模式。'
      : '密钥只存本机，保存后不会回显；留空表示保留原值。'
  }
  const result = $('#asrTestResult')
  if (result) {
    result.textContent = ''
    result.className = 'asr-test-result'
  }
  if (target === 'local') loadAsrLocalStatus()
}

function asrFillForm(data) {
  const cfg = (data && data.config) || {}
  const secrets = (data && data.secrets) || {}
  const setValue = (selector, value) => {
    const el = $(selector)
    if (el) el.value = value == null ? '' : String(value)
  }
  setValue('#asrXfyunAppId', (cfg.xfyun || {}).app_id)
  setValue('#asrXfyunEndpoint', (cfg.xfyun || {}).endpoint)
  setValue('#asrXfyunAccent', (cfg.xfyun || {}).accent || 'mandarin')
  setValue('#asrQwenBase', (cfg.qwen || {}).base_url)
  setValue('#asrQwenModel', (cfg.qwen || {}).model)
  setValue('#asrOpenaiBase', (cfg.openai || {}).base_url)
  setValue('#asrOpenaiModel', (cfg.openai || {}).model)
  setValue('#asrLocalDir', (cfg.local || {}).model_dir)
  setValue('#asrLocalDevice', (cfg.local || {}).device || 'cpu')
  setValue('#asrLocalCompute', (cfg.local || {}).compute_type || 'int8')
  setValue('#asrLocalSize', ((data && data.local_install) || {}).model_size || 'small')
  setValue('#asrLanguage', cfg.language || 'zh')
  ;['asrXfyunKey', 'asrXfyunSecret', 'asrQwenKey', 'asrOpenaiKey'].forEach((id) => setValue(`#${id}`, ''))
  const mark = (selector, present) => {
    const el = $(selector)
    if (el) el.textContent = present ? '已保存' : ''
  }
  mark('#asrXfyunKeySaved', (secrets.xfyun || {}).api_key)
  mark('#asrXfyunSecretSaved', (secrets.xfyun || {}).api_secret)
  mark('#asrQwenKeySaved', (secrets.qwen || {}).api_key)
  mark('#asrOpenaiKeySaved', (secrets.openai || {}).api_key)
  const result = $('#asrTestResult')
  if (result) {
    result.textContent = ''
    result.className = 'asr-test-result'
  }
  asrSetProvider(cfg.provider || 'xfyun')
}

async function loadAsrConfig(force = false) {
  if (state.asrConfig && !force) {
    asrFillForm(state.asrConfig)
    return state.asrConfig
  }
  const data = await api('/api/asr/config')
  if (!data) return null
  state.asrConfig = data
  asrFillForm(data)
  return data
}

async function openAsrConfig() {
  const modal = $('#asrConfigModal')
  if (!modal) return
  modal.hidden = false
  const hint = $('#asrConfigHint')
  if (hint) hint.textContent = '正在读取配置…'
  const data = await loadAsrConfig(true)
  if (hint) {
    hint.textContent = data && data.path
      ? `配置：${data.path}（升级保留）`
      : '密钥只存本机，保存后不会回显。'
  }
  loadAsrLocalStatus()
}

function closeAsrConfig() {
  const modal = $('#asrConfigModal')
  if (modal) modal.hidden = true
  stopAsrLocalPoll()
}

function asrCollect() {
  const active = $('.asr-provider.active')
  const config = {
    provider: active ? active.dataset.asrProvider : 'xfyun',
    language: $('#asrLanguage') ? $('#asrLanguage').value : 'zh',
    xfyun: {
      app_id: ($('#asrXfyunAppId') || {}).value || '',
      endpoint: ($('#asrXfyunEndpoint') || {}).value || 'wss://iat-api.xfyun.cn/v2/iat',
      accent: ($('#asrXfyunAccent') || {}).value || 'mandarin',
      domain: 'iat',
    },
    qwen: {
      base_url: ($('#asrQwenBase') || {}).value || '',
      model: ($('#asrQwenModel') || {}).value || 'qwen3-asr-flash',
    },
    openai: {
      base_url: ($('#asrOpenaiBase') || {}).value || '',
      model: ($('#asrOpenaiModel') || {}).value || 'whisper-1',
    },
    local: {
      model_dir: ($('#asrLocalDir') || {}).value || '',
      device: ($('#asrLocalDevice') || {}).value || 'cpu',
      compute_type: ($('#asrLocalCompute') || {}).value || 'int8',
    },
  }
  const secrets = { xfyun: {}, qwen: {}, openai: {} }
  const copy = (selector, provider, field) => {
    const value = (($(selector) || {}).value || '').trim()
    if (value) secrets[provider][field] = value
  }
  copy('#asrXfyunKey', 'xfyun', 'api_key')
  copy('#asrXfyunSecret', 'xfyun', 'api_secret')
  copy('#asrQwenKey', 'qwen', 'api_key')
  copy('#asrOpenaiKey', 'openai', 'api_key')
  return { config, secrets }
}

async function saveAsrConfig() {
  const btn = $('#asrSaveBtn')
  if (btn) {
    btn.disabled = true
    btn.textContent = '保存中…'
  }
  const payload = asrCollect()
  const data = await api('/api/asr/config', { method: 'POST', body: JSON.stringify(payload) })
  if (btn) {
    btn.disabled = false
    btn.textContent = '保存配置'
  }
  if (!data || data.ok === false) {
    toast((data && data.message) || '保存失败', 'error')
    return
  }
  state.asrConfig = data
  asrFillForm(data)
  toast('语音模型配置已保存，升级版本也会保留')
  await loadAsrStatus()
  loadCheckup()
}

async function testAsrConfig() {
  const box = $('#asrTestResult')
  const btn = $('#asrTestBtn')
  if (box) {
    box.textContent = '正在测试…'
    box.className = 'asr-test-result'
  }
  if (btn) btn.disabled = true
  const payload = asrCollect()
  if (payload.config.provider === 'local' && box) box.textContent = '正在加载本地模型，首次加载可能要十几秒…'
  const data = await api('/api/asr/config/test', { method: 'POST', body: JSON.stringify(payload) })
  if (btn) btn.disabled = false
  if (!data) {
    if (box) {
      box.textContent = '测试请求失败'
      box.className = 'asr-test-result bad'
    }
    return
  }
  if (box) {
    box.textContent = data.message || (data.ok ? '连接成功' : '连接失败')
    box.className = `asr-test-result ${data.ok ? 'ok' : 'bad'}`
  }
  if (!data.ok) toast(data.message || '连接失败', 'error')
}

async function clearAsrKeys() {
  if (!window.confirm('确定清除本机保存的讯飞、阿里云、OpenAI 语音密钥？配置项会保留。')) return
  const data = await api('/api/asr/config/clear', { method: 'POST', body: '{}' })
  if (!data) return
  state.asrConfig = data
  asrFillForm(data)
  toast(data.message || '已清除语音密钥')
  await loadAsrStatus()
}

let asrLocalPoll = null
let asrLocalWasRunning = false

function stopAsrLocalPoll() {
  if (asrLocalPoll) {
    window.clearInterval(asrLocalPoll)
    asrLocalPoll = null
  }
}

function asrLocalRender(data) {
  if (!data) return
  state.asrLocalStatus = data
  const job = data.job || data.state || {}
  const running = Boolean(job.running)
  const stateBox = $('#asrLocalState')
  const msg = $('#asrLocalMsg')
  const progress = $('#asrLocalProgress')
  const bar = $('#asrLocalBar')
  const btn = $('#asrLocalInstallBtn')
  const root = $('#asrLocalRoot')
  if (root && data.root) root.textContent = data.root
  if (msg) {
    msg.textContent = job.message || (data.ready
      ? '本地运行时和模型都已就绪，可以直接转写。'
      : '首次安装约 600MB，需要联网；下载支持断点续传，失败可直接重试。')
  }
  if (stateBox) {
    stateBox.className = 'local-state'
    if (running) {
      stateBox.textContent = `安装中 ${Math.max(0, Math.min(99, Number(job.percent) || 0))}%`
      stateBox.classList.add('busy')
    } else if (data.ready) {
      stateBox.textContent = '已就绪'
      stateBox.classList.add('ok')
    } else if (job.error || job.stage === 'error') {
      stateBox.textContent = '安装失败'
      stateBox.classList.add('bad')
    } else if (data.runtime_ready) {
      stateBox.textContent = '缺模型'
      stateBox.classList.add('bad')
    } else {
      stateBox.textContent = '未安装'
    }
  }
  if (progress && bar) {
    progress.hidden = !running
    const pct = Math.max(0, Math.min(100, Number(job.percent) || 0))
    bar.style.width = `${pct}%`
  }
  if (btn) {
    btn.disabled = running
    btn.textContent = running ? '正在安装…' : (data.ready ? '重新安装 / 修复' : '一键安装并部署')
  }
  if (running) {
    asrLocalWasRunning = true
    startAsrLocalPoll()
  }
}

async function loadAsrLocalStatus() {
  const data = await api('/api/asr/local/status')
  if (!data) return null
  asrLocalRender(data)
  return data
}

function startAsrLocalPoll() {
  if (asrLocalPoll) return
  asrLocalPoll = window.setInterval(async () => {
    const data = await loadAsrLocalStatus()
    if (!data) return
    const job = data.job || data.state || {}
    if (!job.running) {
      stopAsrLocalPoll()
      if (asrLocalWasRunning) {
        asrLocalWasRunning = false
        if (data.ready) {
          toast('本地 Whisper 已安装完成，可以直接转写')
          await loadAsrConfig(true)
          await loadAsrStatus()
          loadCheckup()
        } else {
          toast(job.message || '本地 Whisper 安装未完成，请重试', 'error')
        }
      }
    }
  }, 1500)
}

async function installLocalWhisper() {
  const btn = $('#asrLocalInstallBtn')
  const size = ($('#asrLocalSize') || {}).value || 'small'
  if (btn) {
    btn.disabled = true
    btn.textContent = '正在启动…'
  }
  const msg = $('#asrLocalMsg')
  if (msg) msg.textContent = `正在准备 ${size} 模型，安装过程可以停留在此页面查看进度…`
  const data = await api('/api/asr/local/install', {
    method: 'POST',
    body: JSON.stringify({ model_size: size }),
  })
  if (!data || data.ok === false) {
    if (btn) {
      btn.disabled = false
      btn.textContent = '一键安装并部署'
    }
    toast((data && data.message) || '启动安装失败', 'error')
    return
  }
  asrLocalWasRunning = true
  asrLocalRender(data.install || data)
  startAsrLocalPoll()
}


async function runAsr() {
  const data = await api('/api/asr/transcribe', { method: 'POST', body: '{}' })
  if (!data || data.ok === false) {
    toast((data && data.message) || '转写失败', 'error')
    return
  }
  toast(data.message || '已开始转写')
  $('#asrProgress').hidden = false
  pollAsr()
}

let asrPolling = false
async function pollAsr() {
  if (asrPolling) return
  asrPolling = true
  const box = $('#asrStatus')
  const progress = $('#asrProgress')
  try {
    while (true) {
      const data = await api('/api/asr/status')
      if (!data) break
      const job = data.job || {}
      if (box) box.textContent = job.message || data.message || ''
      if (progress) {
        progress.hidden = false
        progress.textContent = job.total
          ? `已处理 ${job.done || 0} / ${job.total} 条 · 成功 ${job.ok || 0} · 跳过 ${job.failed || 0}`
          : '正在准备语音识别…'
      }
      if (!job.running) break
      await new Promise((resolve) => setTimeout(resolve, 1500))
    }
  } finally {
    asrPolling = false
    if (progress) progress.hidden = true
    loadCheckup()
  }
}

/* ---------------------------------------------------------------- 反查 */
async function reverseLookupPath(path) {
  const modal = $('#reverseModal')
  const body = $('#reverseBody')
  modal.hidden = false
  body.innerHTML = '<p class="muted">正在按「大小 + 前 1MB 指纹 + SHA-256」比对本地索引…</p>'
  const data = await api('/api/reverse', { method: 'POST', body: JSON.stringify({ path }) })
  if (!data || data.ok === false) {
    body.innerHTML = `<p class="muted">${esc((data && data.message) || '比对失败')}</p>`
    return
  }
  if (!data.found) {
    body.innerHTML = `<div class="reverse-file"><div><strong>${esc(data.name || '')}</strong><br><span>${fmtSize(data.size || 0)}</span></div></div>
      <p class="muted">索引里没有这个文件。可能是没扫描到、已被清理，或者从来没发到微信 / QQ。</p>`
    return
  }
  const best = data.best || {}
  const matches = (data.matches || [])
    .map(
      (item) => `<div class="reverse-match">
        <span class="state-tag" style="background:${item.same_sha ? '#e8f9f0' : '#fff4e2'};color:${item.same_sha ? '#0a7f47' : '#9a6b16'}">${item.same_sha ? '完全一致' : '同前缀'}</span>
        <span class="name">${esc(item.conv_label || item.conv || '未归档会话')}</span>
        <span class="muted">${esc(item.mtime_text)}</span>
        <button class="link-btn" data-reverse-open="${item.id}">详情</button>
      </div>`,
    )
    .join('')
  const messages = (data.messages || [])
    .map(
      (m) => `<div class="reverse-msg"><div class="chat-hit-top"><span class="chat-hit-name">${esc(m.sender || '')}</span><span>${esc(m.ts_text)}</span></div><div class="chat-hit-text">${esc((m.text || '').slice(0, 120))}</div></div>`,
    )
    .join('')
  body.innerHTML = `
    <div class="reverse-file">
      <div><strong>${esc(data.name || '')}</strong><br><span>${fmtSize(data.size || 0)} · ${data.exact ? 'SHA-256 完全一致' : '只有前 1MB 指纹一致'}</span></div>
    </div>
    <p class="sub" style="margin:0 0 8px">${esc(data.message || '')}</p>
    ${matches}
    ${messages ? `<h3 style="font-size:13px;margin:16px 0 8px">可能的来源消息</h3>${messages}` : '<p class="muted">索引里没有与这份文件直接关联的消息；如果要按「谁发的」追溯，建议先把聊天索引建全。</p>'}`
  $$('[data-reverse-open]', body).forEach((btn) =>
    btn.addEventListener('click', () => {
      $('#reverseModal').hidden = true
      openDetail(Number(btn.dataset.reverseOpen))
    }),
  )
}

async function pickReverseFile() {
  const path = await chooseFile({ title: '选择要反查的文件' })
  if (!path) return
  reverseLookupPath(path)
}

function initDragDrop() {
  const overlay = $('#dropOverlay')
  let depth = 0
  window.addEventListener('dragenter', (event) => {
    if (!event.dataTransfer || !Array.from(event.dataTransfer.types || []).includes('Files')) return
    event.preventDefault()
    depth += 1
    overlay.hidden = false
  })
  window.addEventListener('dragover', (event) => {
    if (event.dataTransfer && Array.from(event.dataTransfer.types || []).includes('Files')) {
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
    }
  })
  window.addEventListener('dragleave', (event) => {
    event.preventDefault()
    depth = Math.max(0, depth - 1)
    if (!depth) overlay.hidden = true
  })
  window.addEventListener('drop', (event) => {
    event.preventDefault()
    depth = 0
    overlay.hidden = true
    const files = event.dataTransfer ? event.dataTransfer.files : null
    if (!files || !files.length) return
    const file = files[0]
    let path = ''
    try {
      if (window.wxs && window.wxs.pathForFile) path = window.wxs.pathForFile(file) || ''
    } catch {
      path = ''
    }
    if (!path) path = file.path || ''
    if (!path) {
      toast('拿不到文件路径：请用桌面端把文件拖进来，或点「反查文件来源」选择文件', 'error')
      return
    }
    reverseLookupPath(path)
  })
}

/* ---------------------------------------------------------------- 全局速查 */
function focusQuickSearch() {
  setView('search')
  const input = $('#globalSearch')
  if (input) {
    input.focus()
    input.select()
  }
}

function initQuickSearch() {
  if (window.wxs && window.wxs.onQuickSearch) {
    window.wxs.onQuickSearch(focusQuickSearch)
  }
}

function initChatControls() {
  const input = $('#chatSearchInput')
  if (input) {
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') runChatSearch()
    })
  }
  const btn = $('#chatSearchBtn')
  if (btn) btn.addEventListener('click', runChatSearch)
  const hasFile = $('#chatHasFile')
  if (hasFile) hasFile.addEventListener('change', runChatSearch)
  const indexBtn = $('#chatIndexBtn')
  if (indexBtn) indexBtn.addEventListener('click', () => indexChat(false))
  const exportBtn = $('#chatExportBtn')
  if (exportBtn) exportBtn.addEventListener('click', openChatExport)
  const confirmBtn = $('#chatExportConfirm')
  if (confirmBtn) confirmBtn.addEventListener('click', confirmChatExport)
  const cancelBtn = $('#chatExportCancel')
  if (cancelBtn) cancelBtn.addEventListener('click', closeChatExport)
  const closeBtn = $('#closeChatExport')
  if (closeBtn) closeBtn.addEventListener('click', closeChatExport)
  const backdrop = $('[data-close-chat-export]')
  if (backdrop) backdrop.addEventListener('click', closeChatExport)
  const closeReverse = $('#closeReverse')
  if (closeReverse) closeReverse.addEventListener('click', () => ($('#reverseModal').hidden = true))
  const reverseBackdrop = $('[data-close-reverse]')
  if (reverseBackdrop) reverseBackdrop.addEventListener('click', () => ($('#reverseModal').hidden = true))
}

function initCheckupControls() {
  const run = $('#checkupRun')
  if (run) run.addEventListener('click', runCheckup)
  const selectAll = $('#missingSelectAll')
  if (selectAll) {
    selectAll.addEventListener('click', () => {
      const boxes = $$('[data-missing]')
      const allChecked = boxes.every((box) => box.checked)
      boxes.forEach((box) => {
        box.checked = !allChecked
        const id = Number(box.dataset.missing)
        if (box.checked) state.missingSelected.add(id)
        else state.missingSelected.delete(id)
      })
      $('#missingRemove').disabled = !state.missingSelected.size
    })
  }
  const remove = $('#missingRemove')
  if (remove) remove.addEventListener('click', removeMissing)
  const scan = $('#privacyScanBtn')
  if (scan) scan.addEventListener('click', privacyScan)
  const tag = $('#privacyTagBtn')
  if (tag) tag.addEventListener('click', privacyTag)
  const asrBtn = $('#asrRunBtn')
  if (asrBtn) asrBtn.addEventListener('click', runAsr)
  const asrConfigBtn = $('#asrConfigBtn')
  if (asrConfigBtn) asrConfigBtn.addEventListener('click', openAsrConfig)
  const asrClose = $('#closeAsrConfig')
  if (asrClose) asrClose.addEventListener('click', closeAsrConfig)
  const asrBackdrop = $('[data-close-asr]')
  if (asrBackdrop) asrBackdrop.addEventListener('click', closeAsrConfig)
  const asrSave = $('#asrSaveBtn')
  if (asrSave) asrSave.addEventListener('click', saveAsrConfig)
  const asrTest = $('#asrTestBtn')
  if (asrTest) asrTest.addEventListener('click', testAsrConfig)
  const asrClear = $('#asrClearKeys')
  if (asrClear) asrClear.addEventListener('click', clearAsrKeys)
  const localInstall = $('#asrLocalInstallBtn')
  if (localInstall) localInstall.addEventListener('click', installLocalWhisper)
  $$('.asr-provider').forEach((btn) => {
    btn.addEventListener('click', () => asrSetProvider(btn.dataset.asrProvider))
  })
  const pick = $('#reversePick')
  if (pick) pick.addEventListener('click', pickReverseFile)
  const docCompute = $('#docSimCompute')
  if (docCompute) docCompute.addEventListener('click', computeDocSim)
  const semToggle = $('#semanticEnabled')
  if (semToggle)
    semToggle.addEventListener('change', async (event) => {
      const on = event.target.checked
      await api('/api/settings', { method: 'POST', body: JSON.stringify({ semantic: on }) })
      state.settings.semantic = on
      toast(on ? '语义召回已开启' : '语义召回已关闭')
    })
  const semInstall = $('#semanticInstallBtn')
  if (semInstall)
    semInstall.addEventListener('click', async () => {
      const data = await api('/api/semantic/install', { method: 'POST', body: '{}' })
      toast((data && data.message) || '已开始下载语义模型')
      loadSemanticStatus()
    })
  const semBuild = $('#semanticBuildBtn')
  if (semBuild)
    semBuild.addEventListener('click', async () => {
      const data = await api('/api/semantic/build', { method: 'POST', body: JSON.stringify({ force: true }) })
      toast((data && data.message) || '已开始重建语义索引')
      loadSemanticStatus()
    })
}

function initV24() {
  initChatControls()
  initCheckupControls()
  initDragDrop()
  initQuickSearch()
}
