# WeSeek

WeSeek（微信 + Seek）：纯本地、只读的微信附件检索工具。自动发现本机微信数据目录，把聊天里收到的
文档、图片、视频建成索引，支持中文全文检索、重复文件识别与批量导出。

- Windows 桌面端（Electron 壳 + 本机 Python 服务），双击即用
- 后端只依赖 Python 标准库，PDF 正文用 PyMuPDF（缺失自动跳过）
- 所有数据留在本机，不上传文件、不上传聊天库
- 安装包发布在 GitHub Releases，客户端经国内镜像自动检测更新

## 一期能力

| 能力 | 说明 |
| --- | --- |
| 数据目录 | 手动添加 → 微信配置 → 文档目录 → 各盘符，四级探测，支持多账号、多盘符 |
| 扫描入库 | 路径、文件名、类型、大小、修改时间、来源账号、归档年月 |
| 中文检索 | 文件名 + 文档正文（docx / pptx / xlsx / pdf / txt / md / html / py），单字 + 二元组切分写入 FTS5 |
| 筛选排序 | 按类型、时间段筛选；按相关度、时间、大小排序 |
| 重复识别 | 大小 + 前 1MB 的 MD5，显示可释放空间 |
| 文件操作 | 打开、资源管理器定位、复制路径、批量导出到指定文件夹 |
| 界面 | 单页原生 HTML/JS，全中文，卡片式结果，扫描进度可见 |

## 二期能力（v1.1）

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| 图片解密 | 已实现 | 支持微信 4.x V2 / V1 / 旧版单字节 XOR 三种 .dat；4.x 密钥由聊天组件从账号配置确定性派生，不需要先看图片；wxgf 动画容器在有 ffmpeg 时自动转码，也可手动填 32 位十六进制密钥 |
| 图片 OCR | 已实现 | 走 Windows 系统 OCR（winrt），中英文离线识别，识别文字并入全文索引，可搜图片里的字 |
| 图片预览 | 已实现 | 结果列表缩略图、详情大图（`/api/media/orig`），只在本地内存与临时目录流转 |
| 视频封面 | 已实现 | 优先用 ffmpeg（若本机有），没有则用 Windows 自带缩略图接口，**不需要用户另外安装任何程序** |
| 语音转写 | 未开放 | 本机附件库没有音频文件（微信语音在聊天库里，需要先解密聊天库）；接入离线 ASR 需另装模型，暂不打包 |
| 聊天记录检索 | 已实现（只读） | 通过随包内置的聊天组件读取本机聊天库，需要微信正在登录运行；公众号聚合入口暂不在这里展示消息，其他单聊/群聊正常 |

设置页「图片与视频」面板可查看密钥状态、提取密钥、开关 OCR、手动开始识别；
扫描完成后会自动跑一次识别。聊天记录页会显示昵称、时间、文本与图片/视频/文件等消息类型，
原始文件、聊天内容都只在本机读取，不上传。

## 数据后台（可选）

`server/` 是独立的 Node.js 20 + Express + Postgres 服务，提供账号、反馈与匿名使用统计，
管理面板在 `/admin/`。**不部署也不影响本地功能**：`desktop/electron/src/api-config.js`
的 `API_BASE` 留空时客户端完全离线，账号与反馈入口会显示「未配置」。

```powershell
cd server
Copy-Item .env.example .env    # 填 DATABASE_URL / JWT_SECRET / ADMIN_*
npm install
npm start                      # http://127.0.0.1:8000/admin/
```

部署到 Trae 站点（Supabase 免费 Postgres）：

```powershell
# 第一次必须在 Trae 终端里跑一次鉴权
powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -AuthCheck

# 建站 + 部署 + 健康检查，成功后把 baseUrl 写回 deploy.config.json
powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -SiteName "WeSeek · 数据后台"
```

部署完成后把 `deploy.config.json` 的 `baseUrl` 填进 `desktop/electron/src/api-config.js`
的 `API_BASE`，重新打包客户端即可启用登录/反馈/统计。当前站点：
`https://37nvewto5of46tzkij0.traesite.cn`（管理面板 `/admin/`）。

隐私边界：统计只上报事件名、类型、成功失败、耗时、版本与系统；**不上传文件名、搜索词、
文件路径、聊天内容或原始文件**。用户可在设置页随时关闭统计。

## 更新行为

- 启动后静默检查更新，**没有新版本不弹任何窗口**；
- 发现新版本自动后台下载，下载完成后提示「立即重启安装 / 稍后」；
- 退出时静默覆盖安装，不弹安装向导；
- 更新源顺序：`gh-proxy.com` → `hk.gh-proxy.com` → `gh.monlor.com` → GitHub 直连。

## 目录结构

```
app/                 后端（http.server + sqlite3）
  detect.py          微信目录探测（4.x / 3.x）
  scanner.py         扫描入库（后台线程、可取消）
  text.py            正文抽取 + 中文单字/二元组切分
  db.py              SQLite 索引与 FTS5 检索
  server.py          本地 HTTP API（只绑 127.0.0.1）
  static/            单页前端
desktop/
  launcher.py        PyInstaller 入口
  electron/          Electron 壳（窗口 / 后端拉起 / 自动更新 / 账号反馈）
  build.ps1          打包
  release.ps1        一键发版（自动升版本 + 提交 + 发布 + 校验镜像）
server/              可选数据后台（账号 / 反馈 / 匿名统计 / 管理面板）
deploy.config.json   数据后台部署配置
brand/               应用图标
```

## 开发运行

```powershell
# 只跑后端 + 浏览器
py -m app.main --port 8710

# 桌面端（需已安装 Node 依赖）
cd desktop\electron
npm start
```

## 打包与发布

```powershell
# 只打包（后端 + 安装包）
powershell -ExecutionPolicy Bypass -File desktop\build.ps1

# 一键发版（版本号自动 +1，构建后发布 GitHub Releases，并自动 git commit / tag / push）
powershell -ExecutionPolicy Bypass -File desktop\release.ps1

# 指定版本
powershell -ExecutionPolicy Bypass -File desktop\release.ps1 -Version 1.0.3
```

发布依赖 GitHub CLI：`winget install GitHub.cli`，然后 `gh auth login`。

## 自动更新

- 安装包与 `latest.yml` 放在 GitHub Releases；
- 客户端 `desktop/electron/src/updater.js` 按顺序尝试
  `gh-proxy.com` → `hk.gh-proxy.com` → `gh.monlor.com` → GitHub 直连，
  任何一个可用即可完成检查与下载（`latest.yml` 使用相对文件名，换镜像不影响下载）；
- 启动 5 秒后静默检查一次，之后每 4 小时一次；下载完提示重启安装；
- 私有仓库无法匿名更新，请保持仓库公开。

## 隐私边界

- 只读访问微信目录，不修改、不移动、不删除任何原始文件；
- 默认不上传任何本地内容。联网只发生在「检查更新」，以及可选的数据后台（账号/反馈/匿名统计）；
  未配置数据后台时客户端完全离线；
- 索引与缓存放在程序目录 `data/`（不可写时放 `%LOCALAPPDATA%\WeSeek\data`），删掉后
  重建即可，不影响微信里的原始数据；
- 不上传原始文件、聊天库；聊天库解密只在内存/临时目录进行，不注入、不修改微信进程。

## 已知限制

- 图片解密依赖微信 4.x 账号配置里的密钥；wxgf 动画容器需要 ffmpeg 才能转成静态图，没有 ffmpeg 时会标记为「暂不支持」；
- 聊天记录依赖随包内置的聊天组件和正在运行的微信；公众号聚合入口暂不展示消息，微信大版本升级后组件可能需要更新；
- 视频一期只索引文件名、大小、时间，封面可预览，不做抽帧与转写；
- 大于 40MB 的文档跳过正文抽取，大于 200MB 的文件只索引元数据；
- 微信 3.x 的 `FileStorage` 目录结构已兼容，但本机只在 4.x 上实测。
