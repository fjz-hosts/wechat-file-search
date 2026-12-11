# ChatSeek

ChatSeek 是一个**纯本地、只读**的聊天附件检索工具：同时支持 **微信** 与 **QQ**，自动发现本机数据目录，把聊天里收到的文档、图片、视频、语音建成索引，支持中文全文检索、重复文件识别、批量导出与清理。

[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-0a7ea4)
[![Latest Release](https://img.shields.io/github/v/release/fjz-hosts/wechat-file-search)](https://github.com/fjz-hosts/wechat-file-search/releases)

![ChatSeek 概览](docs/screenshots/overview.jpg)

- Windows 桌面端（Electron 壳 + 本机 Python 服务），双击即用
- 左侧一键切换「微信 / QQ」，两个平台各自独立的目录、索引、统计与重复文件视图
- 内置 AI 助手：填自己的 Base URL、模型名；远程服务填 API Key，本机模型可留空，不用配置 MCP；也可把能力接进 Trae / DeepSeek Harness
- 语音消息可选讯飞（首推，每日免费额度）、阿里云百炼、OpenAI 兼容 Whisper 或本地 faster-whisper；本地模型支持一键安装，配置独立存放，升级不丢
- AI 要原图 / 原文件时，直接把微信 / QQ 原始文件准备成本地副本发给用户，图片自动解密为 jpg
- 应用自身不上传文件、索引、搜索词或聊天内容；内置 AI 只在你配置模型后，把对话与工具结果发给你选择的模型服务商
- 安装包发布在 GitHub Releases，客户端经国内镜像自动检测更新；更新全程静默，只沿用上次安装位置
- 应用内可查看从 v1.0.0 到当前版本的全部更新日志

> 更名前叫 **WeSeek**（只支持微信）。2.0.0 起支持 QQ，因此更名为 ChatSeek；旧版索引与设置会自动迁移。

## 界面一览

> 截图用的是示例微信 / QQ 目录，文件名和正文都是演示数据，不涉及任何真实聊天记录。

| 文件检索 | 文件详情 |
| --- | --- |
| ![文件检索](docs/screenshots/search.jpg) | ![文件详情](docs/screenshots/detail.jpg) |
| 文件名与文档正文一起搜，命中处高亮；可按类型、时间、会话、发送者过滤，也能直接写 `type:pdf`、`size:>50M`、`人:李老师`；文件名还能打拼音或首字母（`hetong`、`zs`） | 点开就是详情：大小、时间、归档月份、发送者、正文摘录，可定位原目录、复制路径或导出 |

| 重复文件 | 图片与视频 |
| --- | --- |
| ![重复文件](docs/screenshots/duplicates.jpg) | ![图片检索](docs/screenshots/qq-media.jpg) |
| 先按大小 + 前 1MB 指纹粗筛，点「逐字节校验」确认完全一致后才允许清理 | 微信图片解密后可预览，QQ 图片、视频封面直接读；图片 OCR 结果一起进检索 |

## 能力总览

| 能力 | 微信 | QQ | 说明 |
| --- | --- | --- | --- |
| 自动探测数据目录 | ✅ | ✅ | 微信：xwechat_files / WeChat Files；QQ：Documents\Tencent Files |
| 多账号 / 多目录 | ✅ | ✅ | 可手动添加多个根目录 |
| 扫描入库 | ✅ | ✅ | 路径、文件名、类型、大小、时间、账号、归档年月 |
| 中文全文检索 | ✅ | ✅ | 文件名 + 文档正文；单字 + 二元组写入 FTS5 |
| 拼音 / 首字母检索 | ✅ | ✅ | `hetong`、`zhangsan`、`zs`、`yusuanbiao`；文件名与压缩包条目一起索引，老索引后台回填 |
| 本地语义检索 | ✅ | ✅ | `上次那个消防改造的方案` 这类描述也能找到；bge-small-zh ONNX 本机算向量，模型约 23 MB，可关闭 |
| 按发送者找文件 | ✅ | ✅ | `人:李老师`、`发送者:`；详情显示发送者，未回写的老数据按消息关联兜底 |
| 压缩包内检索 | ✅ | ✅ | zip 内文件名也建索引，详情可看清单；只读目录、不解压 |
| 图片预览 | ✅ 解密后 | ✅ 直接读 | 微信 .dat 需密钥；QQ 图片是普通 jpg/png |
| 图片 OCR | ✅ | ✅ | Windows 本地 OCR，中英文离线识别，结果可检索 |
| 视频封面 | ✅ | ✅ | QQ 优先用同目录 Thumb 封面，微信用系统缩略图 / ffmpeg |
| 语音文件索引 | — | ✅ | QQ 的 Ptt/amr 可索引、可定位；微信语音在加密聊天库中，暂不落地 |
| 重复文件 | ✅ | ✅ | 大小 + 前 1MB 指纹，可逐字节 SHA-256 复核 |
| 批量导出 | ✅ | ✅ | 导出到指定文件夹，不移动原文件 |
| 清理维护 | ✅ | ✅ | 重复文件 / 零字节 / 陈旧大文件 / 缓存，删除走回收站 |
| 聊天记录只读 | ✅ | ✅ | 微信通过内置组件读取；QQ 需先在本机提取一次密钥，之后可离线看历史 |
| 聊天全文检索 | ✅ | ✅ | 消息增量入库，按关键词 + 会话 + 日期 + 只看带附件搜；可导出带附件与清单 |
| 文件来源反查 | ✅ | ✅ | 拖文件进窗口，按指纹查「收没收到过、谁发的、几份副本」 |
| 索引体检 | ✅ | ✅ | 标出源文件已被清理的条目，只改索引状态，不动磁盘 |
| 相似文档 | ✅ | ✅ | 正文 simhash 找同一份合同 / 课件的多个版本，另列同名多版本 |
| 敏感信息扫描 | ✅ | ✅ | 本机扫身份证 / 手机号 / 疑似银行卡，只显示脱敏样例 |
| 语音转文字 | — | ✅ 可选 | 可选讯飞（首推，每日免费额度）、阿里云百炼、OpenAI 兼容 Whisper 或本地 faster-whisper |
| 文档内嵌预览 | ✅ | ✅ | PDF 直接看，Office 展示已抽取正文并可展开全文 |
| 全局速查 | ✅ | ✅ | Alt+Space 唤起窗口并聚焦搜索框，另有托盘入口 |
| 内置 AI 助手 | ✅ | ✅ | 填自己的模型 Key 即用，33 个工具与 MCP 一致；不想用可忽略 |
| 原文件直发 | ✅ | ✅ | AI 可调用 `chatseek_send_file` 把原图 / 原文件作为附件交付，不需要二次确认 |
| 自动更新 | ✅ | ✅ | 静默下载、环形进度、完成后只弹一次对话框 |

> 企业微信（v3.0 起）：扫描、检索、预览、去重、清理、OCR 与 MCP 全部可用，索引与微信 / QQ 相互隔离；**聊天库本期不读**，图片按普通格式直接读，不需要密钥。目录差异见下文「企业微信的目录覆盖」。

## 外部集成（MCP / Skill）

有两种方式，任选其一：

1. **软件内置 AI 助手**：左侧「AI 助手」，填 Base URL 和模型名即可；远程服务填 API Key，本机模型可留空，不需要安装 MCP；
2. **接进 Trae / DSH 等客户端**：用下面的 MCP + 技能，或点右上角「接入 Agent」按客户端配置。

ChatSeek 可以把本地索引能力交给支持 MCP 的 AI 客户端（Claude Desktop、Trae / Trae CN、DeepSeek Harness、Cursor、Windsurf 等）：

- MCP 服务：`integration/chatseek_mcp.py`（单文件、纯标准库、只连 `127.0.0.1`）
- 技能说明：`integration/skill/chatseek/SKILL.md`（不支持 MCP 时用 CLI 兜底）
- 一键注册：`integration/register.ps1`（自动探测客户端并合并 `mcpServers`，写前备份）
- 默认 `content` 模式：正文 / OCR / 聊天内容可直接返回给模型；可切 `metadata` 收紧为只回文件名、时间、大小、路径
- 原文件直发：`chatseek_send_file` 把图片解密、其他文件按原名复制到发件箱，返回可直接作为附件的路径，不需要确认令牌
- 注意：`content` 会把正文 / OCR / 聊天内容交给所选模型；云端模型等于内容离开本机
- 删除走“计划 → 确认令牌 → 执行”，不会静默删除

```powershell
cd integration
powershell -ExecutionPolicy Bypass -File .\register.ps1 -DryRun
powershell -ExecutionPolicy Bypass -File .\register.ps1
```

详细说明、工具清单与隐私边界见 [integration/README.md](integration/README.md)。

### QQ 的目录覆盖

- **QQ NT（9.9+）**：`nt_qq\nt_data\Pic`（图片）、`Ptt`（语音）、`Video`（视频 + Thumb 封面）、`File`（文档/压缩包）、`dataline`，以及账号根目录 `FileRecv`
- **旧版 QQ**：`Image\C2C`、`Image\Group2`、`FileRecv`、`Video`、`Audio`
- 自动跳过 Emoji、头像、日志、缓存、缩略图临时目录，避免把同一张图重复入库

### QQ 聊天记录怎么开

1. 打开 ChatSeek →「设置 → QQ 聊天记录」，点「自动提取」；
2. 软件会关闭并重新打开 QQ，用内置的 `QQBackup/qq-win-db-key` 脚本读取本机 16 位密钥；如果弹出 QQ 登录窗口，请先扫码或输入密码；
3. 取到密钥后会自动保存并重新打开 QQ，去「聊天记录」页即可看单聊/群聊；
4. 也可以手动粘贴外部工具提取的密钥。QQ 关闭后可看已解密的历史，新消息需要 QQ 运行后点「重新读取」。

### 企业微信的目录覆盖

- 根目录：`<用户目录>\Documents\WXWork`（默认）、`%APPDATA%\Tencent\WXWork`、`%LOCALAPPDATA%\Tencent\WXWork`、各盘符根下的 `WXWork`；也支持手动添加。
- 一个 `WXWork` 下按 `<企业 ID>`（corpid）分多家企业，切到「企微」后可在概览里看到每个企业的索引量。
- 只枚举 `Cache\File`（收到的文件，保留原文件名）、`Cache\Image`、`Cache\Video`、`Cache\Voice`；`Data`（加密聊天库）、`Emotion`（表情）、头像与日志目录一律不读。
- **合规提示**：企业设备上的聊天缓存可能属于企业资产。本工具只读本机缓存，不代表你有权查看或外发这些内容；需要收紧时把隐私模式切到 `metadata`，只回文件名与元数据。

### 老版本文档正文（v3.0 起）

- 除 `.docx/.xlsx/.pptx/.pdf` 外，现在能抽 `.doc`、`.xls`、`.ppt` 以及 WPS 的 `.wps/.et/.dps` 正文。
- 判定先看魔数：`PK..` 按 OOXML 处理（WPS 新版另存的 `.wps/.et/.dps` 实际就是 OOXML），`D0 CF 11 E0` 按 OLE 复合文档分派到 Word 分片表 / Excel BIFF / PowerPoint 记录流。
- 解析质量分三档：`ok`（原生解析）、`partial`（PPT 记录流或老 Word 兜底，文字可能有个别缺漏）、`conv`（本机装了 LibreOffice，转换后抽取）；详情页会直接标出来，方便判断要不要核对原文件。
- 依赖 `olefile` 与 `xlrd`（均为纯 Python，合计不到 1 MB）；没安装时对应格式自动跳过，不会影响扫描。

> 内置脚本来自 `QQBackup/qq-win-db-key`，按“非商用开源协议”原样分发，许可证与作者信息在 `app/tools/qqkey/`；仅限个人非商业使用，商用或对外分发前请先取得原作者书面许可。ChatSeek 只读解密到临时目录，不修改 QQ 数据库；密钥只存本机 `config.json`，不上传。QQ 大版本升级后旧密钥可能失效，需要重新提取。

## 更新行为（v2.0.1 起）

这是本次改动的重点，目标是「用户完全不用管安装向导」：

1. 每次启动软件 2 秒后静默检查，之后每 4 小时一次；没有新版本**不弹任何窗口**；
2. 有新版本时在后台自动下载，应用右下角显示**小圆环 + 百分比 + 已下载大小**，Windows 任务栏同步显示进度；
3. 下载完成后只弹**一次**对话框：「立即重启并完成更新 / 稍后」；
4. 点「立即重启」或下次退出程序时，安装器以 `/S --updated --force-run` 静默运行：
   - 不再出现「下一步」「选择安装目录」「创建快捷方式」等任何向导页；
   - 自动沿用上次安装目录、快捷方式与安装范围；
   - 安装完自动启动新版本；
5. 本地索引、设置、对话记录、登录状态都在安装目录下的 `data`（如 `D:\ChatSeek\data`），更新不会丢；
6. v2.0.1 起更新源按实测速度排序：优先 `gh-proxy.org`、`ghproxy.imciel.com`、`ghfast.top`，再回退 `hk.gh-proxy.com`、`gh.monlor.com`、GitHub 直连，最后才是 `gh-proxy.com`。

> 首次安装仍然允许选择安装目录；只有「更新」是完全静默的。

## 更新日志

- 应用内：左侧底部「更新日志」或「设置 → 关于 → 更新日志」
- 仓库：[CHANGELOG.md](CHANGELOG.md)（从 v1.0.0 到当前版本）
- 升级后首次启动会自动弹出「本次更新内容」

## 目录结构

```
app/                 后端（http.server + sqlite3）
  platforms.py       平台定义（微信 / QQ）
  detect.py          微信目录探测 + 平台分发
  qq.py              QQ NT / 旧版 QQ 目录探测与附件枚举
  scanner.py         扫描入库（后台线程、可取消、按平台隔离）
  text.py            正文抽取 + 中文单字/二元组切分 + zip 条目枚举
  pinyin.py          拼音 / 首字母 token（pypinyin 可选依赖）
  pinyin_index.py    历史索引的拼音后台回填
  semantic.py        本地语义检索（bge-small-zh ONNX 向量 + 余弦召回）
  db.py              SQLite 索引与 FTS5 检索（platform 字段隔离）
  enrich.py          图片缩略图 / OCR / 视频封面（自动区分微信与 QQ）
  chat.py            聊天记录统一入口（微信 / QQ 分派）
  chat_source.py     微信聊天记录只读适配
  qq_chat.py         QQ 聊天记录只读适配（会话 / 消息 / 状态）
  chatindex.py       聊天消息入库、全文检索、上下文、文件关联与聊天导出
  checkup.py         索引体检、文件来源反查、敏感信息扫描
  docsim.py          文档 simhash 与同名多版本归组
  asr.py             语音转写调度（讯飞 / 阿里云 / OpenAI 兼容 / 本地 faster-whisper）
  asr_cloud.py       云端语音接口适配（讯飞 WebSocket、Qwen-ASR、Whisper multipart）
  audio_transcode.py 语音统一解码为 16k PCM（PyAV，不依赖系统 ffmpeg）
  local_whisper.py   本地 Whisper 一键安装（嵌入式 Python + faster-whisper + 模型）
  voice_config.py    语音配置 voice.json（独立文件、原子写、跨版本保留）
  voice_secrets.py   语音密钥 voice.key（DPAPI 加密、.bak 备份）
  qq_crypto.py       QQ NT SQLCipher 页解密与 WAL 回放
  qq_proto.py        QQ 消息 protobuf 最小解码
  qq_keyextract.py   调用内置 QQBackup 脚本提取本机密钥
  tools/qqkey/       内置 QQBackup 脚本、LICENSE 与来源说明
  changelog.json     应用内更新日志数据
  server.py          本地 HTTP API（只绑 127.0.0.1）
  static/            单页前端
desktop/
  launcher.py        PyInstaller 入口
  electron/          Electron 壳（窗口 / 后端拉起 / 自动更新 / 账号反馈）
    build/installer.nsh  更新时强制静默、清理旧版快捷方式
  build.ps1          打包
  release.ps1        一键发版（自动升版本 + 提交 + 发布 + 校验镜像）
server/              可选数据后台（账号 / 反馈 / 匿名统计 / 管理面板）
docs/                开发与更新记录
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
powershell -ExecutionPolicy Bypass -File desktop\release.ps1 -Version 2.0.1
```

发布依赖 GitHub CLI：`winget install GitHub.cli`，然后 `gh auth login`。

> 发版前必须先在 `app/changelog.json` 与 `CHANGELOG.md` 写入新版本的更新内容，`release.ps1` 会校验，缺了会直接停止。

## 自动更新源

- 安装包与 `latest.yml` 放在 GitHub Releases；
- 客户端按 `gh-proxy.com` → `hk.gh-proxy.com` → `gh.monlor.com` → GitHub 直连 依次尝试；
- `latest.yml` 使用相对文件名，切换镜像不影响下载；
- 私有仓库无法匿名更新，请保持仓库公开。

## 隐私边界

- 只读访问微信 / QQ / 企业微信目录，不修改、不移动、不删除任何原始文件；
- 默认不上传任何本地内容。联网只发生在「检查更新」，以及可选的数据后台（账号/反馈/匿名统计）；
- 索引、缓存、发件箱、解密临时文件、日志都在安装目录的 `data/`（开发时是仓库 `data/`），不写系统盘；删掉后重建即可；
- 不上传原始文件、聊天库到应用服务器；微信图片解密只在内存/临时目录进行，不注入、不修改微信进程。AI 需要原文件时只在本机准备副本并交给当前用户。
- QQ 聊天密钥只存在数据目录的 `config.json`，解密与 OCR 的临时文件写 `data/temp/`；不修改 QQ 数据库，不上传密钥。
- 企业微信只读 `Cache` 下的文件 / 图片 / 视频 / 语音，不读 `Data` 聊天库、不读企业通讯录、不导出组织架构。
- 开发约定：新增任何本地文件（缓存、临时文件、导出、日志、状态）都必须用 `app/paths.py` 的 `home_dir()` / `temp_dir()` / `cache_dir()` 取路径，不要再写 `%APPDATA%`、`%LOCALAPPDATA%` 或 `%TEMP%`。

![设置](docs/screenshots/settings.jpg)

*设置页：扫描开关、索引与缓存位置、跨设备快照都集中在这里，路径可以自己打开核对。*

## 已知限制

- **QQ 聊天记录需要密钥与运行条件**：首次要在本机提取一次 16 位密钥，提取时 QQ 必须已登录并保持运行且会短暂重启 QQ；QQ 大版本升级后旧密钥可能失效。QQ 关闭或未登录时只能看已解密的历史，新消息需要 QQ 运行后重新读取。
- 微信图片解密依赖微信 4.x 账号配置里的密钥；wxgf 动画容器在 v1.4.3 起改为进程内 PyAV 解码；
- 微信聊天记录依赖随包内置的聊天组件和正在运行的微信；微信大版本升级后组件可能需要更新；
- 大于 40MB 的文档跳过正文抽取，大于 200MB 的文件只索引元数据；
- 微信 3.x 的 `FileStorage` 结构已兼容，但本机主要在 4.x 上实测。
- 聊天全文检索默认索引最近 120 个会话、每会话 300 条；更早消息需要在聊天页点「更新聊天索引」并调大上限（或 `force=true` 重扫）。
- 微信消息里的文件常只存「[文件/链接/卡片]」占位，没有文件名，这类文件与消息只能按「同一会话 + 相近时间」建立弱关联，详情里标为「可能」；QQ 与正文里带文件名的消息可精确匹配。
- 语音转写是可选能力：在「体检 → 语音消息转写 → 语音模型设置」里选服务。讯飞适合中文短语音（每日免费额度），阿里云 / OpenAI 兼容接口会上传音频，本地 faster-whisper 完全离线；本地模型点「一键安装本地 Whisper」即可自动装运行时和模型，位置在 `data\local-whisper`，升级 / 覆盖安装会保留。未配置好时只提示，不影响其它功能。语音配置存在 `data\voice.json` 与 `data\voice.key`。当前覆盖 QQ `Ptt/amr`，微信 4.x 语音不在附件目录。
- 相似文档是近似判断（simhash），只用于「找版本」，不用于判定两份文件字节相同；纯水印扫描件会被排除。
- 拼音检索按词组的首选读音建索引，多音字只保留全部单字读音；极少数「整词读法特殊」的情况可能需要改用汉字搜索。
- 压缩包只索引 zip 的文件名（最多 5000 条），不解压、不读包内正文；rar / 7z 暂不支持。
- 语义检索需要单独下载 `bge-small-zh-v1.5` 量化模型（约 23 MB，走 hf-mirror），模型不进安装包；首次启用时保持联网，失败可重试。向量只在本机计算，文档只取前 600 字，长报告尾部可能覆盖不到。
- `Alt+Space` 全局速查仅在 Electron 桌面端生效；若被系统或其它软件占用，会自动退到 `Ctrl+Shift+Space`，都失败时仍可从托盘「查文件」进入。
- 老版本 `.doc/.ppt` 是二进制格式：`.doc` 按 FIB + 分片表还原，正常文档很准；`.ppt` 从记录流取文字，母版提示语（「单击此处编辑母版标题样式」这类）、层级名与纯项目符号会自动过滤，只留正文。
- 企业微信聊天库（SQLCipher）本期不解析；图片是否加密随版本不同，加密时只索引元数据、不承诺预览。
- CAJ / OFD 正文仍未支持（v3.0 只做老版 Office / WPS 与企业微信），后续按真实样本统计再决定。

## 开源协议

- 本项目自身代码以 [MIT](LICENSE) 协议开源，可自由使用、修改、再分发，包括商业用途。
- `app/tools/qqkey/` 目录为第三方组件（`QQBackup/qq-win-db-key`），**不适用 MIT 协议**，遵循其原有的非商用开源协议，仅限个人非商业使用；商业使用或对外分发前须取得原作者书面许可。自己分发时请单独处理该目录的授权，或替换为自己的实现。
- 应用名称、图标（`brand/`）与界面设计不在代码协议范围内。二次分发请更换名称与图标，避免用户混淆来源。

## 开发文档

每次功能更新都要同步沉淀：

1. `CHANGELOG.md` + `app/changelog.json`：用户可见的更新内容；
2. `docs/开发与更新记录.md`：本次改了什么、为什么、涉及文件、验证方式、遗留问题。

这样下次继续更新或重开对话，可以直接从这两个文件恢复上下文。

