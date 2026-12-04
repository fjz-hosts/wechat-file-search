# WeSeek

WeSeek（微信 + Seek）：纯本地、只读、默认不联网的微信附件检索工具。自动发现本机微信数据目录，把聊天里收到的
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
| 图片解密 | 已实现，需密钥 | 支持微信 4.x V2 / V1 / 旧版单字节 XOR 三种 .dat；密钥只在微信实际显示过图片后驻留内存，可在设置页一键提取，也可手动填 32 位十六进制 |
| 图片 OCR | 已实现 | 走 Windows 系统 OCR（winrt），中英文离线识别，识别文字并入全文索引，可搜图片里的字 |
| 图片预览 | 已实现 | 结果列表缩略图、详情大图（`/api/media/orig`），只在本地内存与临时目录流转 |
| 视频封面 | 已实现 | 优先用 ffmpeg（若本机有），没有则用 Windows 自带缩略图接口，**不需要用户另外安装任何程序** |
| 语音转写 | 未开放 | 本机附件库没有音频文件（微信语音在聊天库里，需要先解密聊天库）；接入离线 ASR 需另装模型，暂不打包 |
| 聊天记录检索 | 未开放 | 微信 4.x 聊天库是 SQLCipher 加密，密钥与库结构随版本变化，无法保证稳定只读；不做猜测性实现，避免给出“看着能用、实际搜不全”的结果 |

设置页「图片与视频」面板可查看密钥状态、提取密钥、开关 OCR、手动开始识别；
扫描完成后会自动跑一次识别（不主动扫描微信进程内存，避免拖慢启动）。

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
  electron/          Electron 壳（窗口 / 后端拉起 / 自动更新）
  build.ps1          打包
  release.ps1        一键发版（自动升版本 + 提交 + 发布 + 校验镜像）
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
- 默认不联网。只有「检查更新」会访问 GitHub（或其镜像）；
- 索引与缓存放在程序目录 `data/`（不可写时放 `%LOCALAPPDATA%\WeSeek\data`），删掉后
  重建即可，不影响微信里的原始数据；
- 不上传原始文件、聊天库，不注入微信进程。

## 已知限制

- 图片（`msg\attach\*.dat`）是加密容器，一期只索引元数据，界面标注「图片内容不可读」；
- 视频一期只索引文件名、大小、时间，封面可预览，不做抽帧与转写；
- 大于 40MB 的文档跳过正文抽取，大于 200MB 的文件只索引元数据；
- 微信 3.x 的 `FileStorage` 目录结构已兼容，但本机只在 4.x 上实测。
