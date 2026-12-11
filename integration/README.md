# ChatSeek 外部集成接口（MCP + Skill）

把 ChatSeek 的本地索引能力交给 AI：搜索微信 / QQ 附件、看最近图片、读文档正文与图片 OCR、找重复文件、清理、导出，**以及把微信 / QQ 的原始文件直接发给用户**。

**一句话架构**：MCP 服务只做本地薄封装，所有检索、解密、清理仍然由 ChatSeek 自己的后端执行，不重写、不复制数据。

```
AI 客户端（Trae / DSH / Claude / Cursor …）
   │  stdio (JSON-RPC)
   ▼
chatseek_mcp.py  ── 只连 127.0.0.1 ──▶  ChatSeek 后端 (app/server.py)
   │                                      │
   │ 隐私配置 / 审计日志                    ▼
   └──────────────────────────────▶  index.db + 原始附件
```

当前版本：MCP `1.8.0`，技能 `1.8.0`，33 个工具；客户端 `2.1.0` 起自带 AI 助手，`3.0.0` 起支持企业微信。

---

## 零、不想配置 MCP？用客户端内置 AI 助手

ChatSeek 2.1.0 左侧新增 **「AI 助手」**：内置 Agent，复用同一套 33 个工具，不需要安装 MCP、不需要改 `mcp.json` / `cordis.patch.yml`。

- 只需要在「模型设置」里填 Base URL、模型名；远程服务填 API Key，本机 Ollama / LM Studio 可留空。
- 模型名可点「获取」自动读取，下拉选择；也支持 DeepSeek、硅基流动、OpenAI、本机 Ollama。
- 内置助手会把同一份 `SKILL.md` 并进系统提示，行为和 Trae / DSH 里配置好 MCP + Skills 基本一致；工具仍是那 33 个。
- 要原文件时，助手会直接生成文件卡片，可打开或定位；和 `chatseek_send_file` 的能力一致。
- 配置只存本机，页面只显示掩码；不想用可以直接忽略，原有检索与外部 MCP 接入都不受影响。
- 如果团队统一用 Trae / DSH，仍建议按下面的方式接入 MCP，把能力带进日常 IDE。

---

## 一、客户端里的一键入口

ChatSeek 主界面右上角新增 **「接入 Agent」**：

| 页签 | 内容 |
| --- | --- |
| 快速接入 | 本机 MCP 版本、Python、技能状态、发件箱；一键同步；已检测客户端列表 |
| Trae | `mcp.json` 完整配置、技能目录、重启与斜杠用法 |
| DeepSeek Harness | `cordis.patch.yml` 配置、技能中心、`/chatseek` 用法 |
| 其他客户端 | 通用 `mcpServers` JSON、CLI 兜底、`register.ps1` |
| 用法与工具 | 授权边界、典型问法、33 个工具清单 |

底部 **「同步 MCP 与技能」** 会做四件事：

1. 把 `chatseek_mcp.py` 同步到 `<安装目录>\data\mcp\chatseek_mcp.py`；
2. 把新版 `SKILL.md` 同步到已存在的 `~/.dsh/skills/chatseek`、`~/.trae-cn/skills/chatseek`；
3. 合并 Trae 的 `mcp.json`（自动备份）；
4. 改写 DSH `cordis.patch.yml` 里已有的 `chatseek` 配置块（自动备份）。

同步后**完全退出并重启** Trae / DSH，斜杠调用的就是新版技能。

---

## 二、授权边界（先看这一节）

| 事实 | 说明 |
| --- | --- |
| MCP 进程不联网 | 除 `chatseek_install` 下载安装包外，不发出任何网络请求；本地请求显式禁用系统代理 |
| 解密只在本机 | 微信 `.dat`、QQ 库解密仍由 ChatSeek 后端完成，MCP 只拿结果 |
| 默认内容模式 | `privacy=content`：默认返回正文 / OCR / 聊天内容，AI 可直接回答“图里写了什么”“文档正文是什么” |
| 原始文件可直接发 | `chatseek_send_file` 把图片解密、其他文件按原名复制到发件箱，返回可直接作为聊天附件的路径；**不需要确认令牌** |
| 元数据可切回 | `privacy=metadata`：只回文件名、时间、大小、路径、正文/OCR 长度，不回正文、OCR、聊天内容 |
| 内容切换 | 默认 `allow_content_switch=true`；如要收紧，改成 `false`，模型就不能自己切回 content |
| 删除可控 | 先出计划 → 拿 `confirm_token` → 再执行；删除走回收站，重复文件执行前会再次逐字节校验 |
| 本地审计 | 每次工具调用写 `<安装目录>\data\mcp-audit.log`，只记工具名与数量，不记内容 |

**必须说清楚的一点**：MCP 本身不上传，但工具返回的内容会进入 AI 的上下文。默认 `content` 模式下，如果模型在云端（豆包、Claude、GPT 等），正文 / OCR / 聊天记录会交给模型厂商。要严格本地闭环，模型也必须在本机。

所以：

- 默认 `content`：AI 可直接读正文 / OCR / 聊天记录，也可把原文件作为附件发给用户；
- 只让 AI 找文件、不读内容 → 切 `metadata`；
- 只给用户看图片但不想让画面进上下文 → 用 `chatseek_save_preview` 存到本地目录，只把路径给 AI。

---

## 三、接入方式

### 方式 A：客户端按钮（推荐）

打开 ChatSeek → 右上角 **接入 Agent** → **同步 MCP 与技能** → 按页签核对配置 → 重启客户端。

### 方式 B：一键写配置

```powershell
cd F:\Desktop\微信附件与聊天记录本地检索工具\integration

# 先看会改哪个文件、改成什么（不落盘）
powershell -ExecutionPolicy Bypass -File .\register.ps1 -DryRun

# 自动探测 Claude Desktop / Cursor / Trae / Trae CN / Windsurf
powershell -ExecutionPolicy Bypass -File .\register.ps1
```

写入前会自动备份为 `*.bak-yyyyMMdd-HHmmss`；只合并 `mcpServers.chatseek`，不动其他配置。

指定客户端或路径：

```powershell
.\register.ps1 -Client trae-cn
.\register.ps1 -ConfigPath "D:\Apps\SomeAI\mcp.json"
.\register.ps1 -Python "C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe"
```

### 方式 C：手动填 JSON

```json
{
  "mcpServers": {
    "chatseek": {
      "command": "C:\\Users\\Administrator\\AppData\\Local\\Programs\\Python\\Python313\\python.exe",
      "args": ["D:\\ChatSeek\\data\\mcp\\chatseek_mcp.py"],
      "env": { "CHATSEEK_MCP_PRIVACY": "content" }
    }
  }
}
```

> `command` 必须是真正的 `python.exe`，不能是 `py.exe` 启动器，否则部分客户端拉起子进程会失败。

### 方式 D：客户端不支持 MCP 时用 CLI

```powershell
# 列出工具
python "<安装目录>\data\mcp\chatseek_mcp.py" --list-tools

# 调用任意工具
python "<安装目录>\data\mcp\chatseek_mcp.py" --cli recent_media --args "{\"days\":7,\"category\":\"图片\"}"
python "<安装目录>\data\mcp\chatseek_mcp.py" --cli send_file --args "{\"ids\":[1,2]}"
```

返回都是 JSON，AI 直接读 stdout 即可。

### 方式 E：Trae / Trae CN

1. 配置文件：`%APPDATA%\Trae CN\User\mcp.json`（国际版是 `%APPDATA%\Trae\User\mcp.json`），内容同上面的 `mcpServers`。
2. 技能目录：`%USERPROFILE%\.trae-cn\skills\chatseek\SKILL.md`。可用以下命令同步：

```powershell
Copy-Item -Recurse -Force integration\skill\chatseek "$env:USERPROFILE\.trae-cn\skills\chatseek"
```

3. 完全退出 Trae 再启动；技能面板出现 `chatseek` 即接入成功。支持斜杠时直接输入：

```text
/chatseek 帮我查最近 30 天的图片
```

4. 想要“发我原图”时，直接说：

```text
/chatseek 把上周那张座位表的原文件发我
```

### 方式 F：DeepSeek Harness（Cordis profile）

DSH 的 MCP 由 `@deepseek-ai/dsh-mcp-manager` 管理，不改 `mcp.json`，而是写 profile 的 `cordis.patch.yml`。在 `~/.dsh/profiles/<profile>/cordis.patch.yml` 追加或替换：

```yaml
- id: mcp-manager
  config:
    servers:
      chatseek:
        transport: stdio
        command: 'C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe'
        args:
          - 'D:\ChatSeek\data\mcp\chatseek_mcp.py'
        env:
          CHATSEEK_MCP_PRIVACY: content
          CHATSEEK_PROJECT: 'F:\Desktop\微信附件与聊天记录本地检索工具'
```

`servers` 是整表替换：如果已经有别的 MCP server，必须一起写进同一个 `servers` 映射，不要再插第二个 `mcp-manager`。改完重启 DSH（或等它热加载）。

#### 技能中心与 `/chatseek`

MCP 注册只提供工具，不会自动让技能出现在 DSH 技能中心。把技能目录复制到用户技能根：

```powershell
Copy-Item -Recurse -Force integration\skill\chatseek "$env:USERPROFILE\.dsh\skills\chatseek"
```

DSH 会监视技能根并热加载；技能中心出现 `chatseek` 后，在对话框输入：

```text
/chatseek 帮我查最近 30 天的图片
```

`/chatseek` 是 `dsh-tool-skill` 的用户显式技能手势，会把 `SKILL.md` 注入当前这一步，随后模型直接调用已注册的 `chatseek_*` MCP 工具。它不是另一套命令插件，也不需要再写命令注册代码。

---

## 四、工具清单（32 个）

| 工具 | 用途 | 是否碰内容 |
| --- | --- | --- |
| `chatseek_status` | 安装状态、版本、后端、平台、索引规模、隐私模式、发件箱 | 否 |
| `chatseek_install` | 未安装时从镜像下载并静默安装 | 否 |
| `chatseek_scan` | 扫描 / 取消 / 进度 | 否 |
| `chatseek_enrich` | 生成缩略图与封面、本地 OCR | 否 |
| `chatseek_search` | 文件名 + 正文 + OCR 全文检索 | 默认回正文 / OCR 命中；metadata 只回元数据 |
| `chatseek_recent_media` | 最近 N 天图片 / 视频 / 文档 | 元数据为主 |
| `chatseek_file_detail` | 单文件完整信息 | 默认回正文 / OCR |
| `chatseek_read_text` | 读正文 / OCR 全文 | 默认可用；metadata 下拒绝 |
| `chatseek_duplicates` | 重复文件分组（快速 / SHA-256 精确） | 元数据 |
| `chatseek_cleanup_plan` | 生成清理计划，返回确认令牌 | 元数据 |
| `chatseek_cleanup_apply` | 凭令牌执行清理 | 否 |
| **`chatseek_send_file`** | **把原始文件（图片解密为 jpg）放进发件箱，返回可直接发给用户的路径与下载链接** | **否（文件本身不进上下文）** |
| `chatseek_export` | 批量导出到指定目录，图片解密为 jpg | 否 |
| `chatseek_save_preview` | 图片 / 缩略图存本地，只回路径 | 否 |
| `chatseek_stats` | 分类 / 账号 / 年月 / 进度统计 | 否 |
| `chatseek_roots` | 已探测的数据目录 | 否 |
| `chatseek_platform` | 切换微信 / QQ | 否 |
| `chatseek_chat` | 只读聊天记录 status / sessions / messages | 默认回会话与消息正文；metadata 只回数量 |
| `chatseek_chat_search` | 跨会话搜聊天内容，支持会话 / 日期 / 只看带附件 | 默认回正文；metadata 只回会话与时间 |
| `chatseek_chat_index` | 建立 / 更新聊天索引，增量入库 | 不返回内容，只回进度 |
| `chatseek_chat_context` | 某条消息前后 N 条上下文 | 回聊天正文；metadata 拒绝 |
| `chatseek_chat_export` | 导出聊天为 txt / md / html，可带附件与清单 | 写文件到用户指定目录 |
| `chatseek_checkup` | 索引体检：失效文件 / 重复 / 未识别 | 只回元数据与状态 |
| `chatseek_reverse_lookup` | 给本机文件反查来源会话、时间与副本 | 回元数据与会话名 |
| `chatseek_similar_docs` | 正文相似与同名多版本归组 | 回文件名与相似组 |
| `chatseek_privacy_scan` | 身份证 / 手机号 / 疑似银行卡脱敏扫描 | 只回脱敏样例 |
| `chatseek_transcribe` | 语音消息转写（讯飞 / 阿里云 / OpenAI 兼容 / 本地 faster-whisper） | 文字写回本机索引 |
| `chatseek_asr_config` | 查看 / 切换 / 测试语音服务，查看 / 启动本地 Whisper 一键安装（不接收 API Key） | 否 |
| `chatseek_extract_key` | 提取微信 / QQ 密钥 | 默认禁用 |
| `chatseek_set_privacy` | 切换 metadata / content | 否 |

### 典型问法对应

- “我最近发了哪些图片？” → `chatseek_recent_media(days=7, category="图片")`
- “上个月有没有收到过报价单？” → `chatseek_search(q="报价单", date_from=..., date_to=...)`
- “这张图里写了什么？” → 先 `chatseek_search` 定位，再 `chatseek_read_text(part="ocr")`
- **“把这张原图 / 这份原文件发我。” → `chatseek_send_file(id=...)`，把 `items[].path` 作为附件发给用户**
- “帮我清一下重复文件，能省多少？” → `chatseek_cleanup_plan(kind="duplicates")`，用户确认后 `chatseek_cleanup_apply`
- “把这几份文档导出到桌面” → `chatseek_export(ids=[...], target="C:\\Users\\...\\Desktop\\导出")`

---

## 五、自动安装与版本

- 只在本机**未安装**时自动安装；
- 安装包地址：`https://github.com/fjz-hosts/wechat-file-search/releases/latest/download/latest.yml`，按 `gh-proxy.org → ghproxy.imciel.com → ghfast.top → hk.gh-proxy.com → gh.monlor.com → gh-proxy.com → GitHub` 依次尝试；
- 下载后校验 `sha512`，不一致直接丢弃；
- 静默安装 `/S`，安装到当前用户目录，不需要管理员权限；
- 检测到 `ChatSeek.exe` 正在运行会拒绝安装，避免文件占用；
- **已安装不自动升级**（按约定更新由用户手动做），需要时可手动运行新版安装包。

---

## 六、配置项

配置文件：`<安装目录>\data\mcp-config.json`（可用 `CHATSEEK_MCP_CONFIG` 覆盖）

```json
{
  "privacy": "content",
  "allow_content_switch": true,
  "allow_cleanup": true,
  "allow_export": true,
  "allow_send_file": true,
  "allow_install": true,
  "allow_key_extract": false,
  "expose_paths": true,
  "audit": true,
  "max_items": 30
}
```

| 键 | 说明 |
| --- | --- |
| `privacy` | `content`（默认）/ `metadata` |
| `allow_content_switch` | 默认 true；设为 false 后，只能由用户在本机执行 `--allow-content` 打开，模型无法自行解锁 |
| `allow_cleanup` | 是否允许清理（仍需确认令牌） |
| `allow_export` | 是否允许导出 |
| `allow_send_file` | 是否允许把原始文件直接交付给用户，默认 true |
| `allow_install` | 是否允许自动下载安装 |
| `allow_key_extract` | 是否允许 AI 触发密钥提取（QQ 会重启 QQ，默认关） |
| `expose_paths` | 是否把本地绝对路径返回给模型 |
| `audit` | 是否写本地审计日志 |

环境变量覆盖：`CHATSEEK_MCP_PRIVACY`、`CHATSEEK_MCP_CONFIG`、`CHATSEEK_BACKEND_URL`、`CHATSEEK_PROJECT`、`CHATSEEK_DATA`、`CHATSEEK_PYTHON`。

---

## 七、更新已装的 MCP 与技能

旧版只提供 19 个工具，且不允许直接发原文件。升级到 `1.2.0` 后，按下面顺序更新：

| 位置 | 文件 |
| --- | --- |
| MCP 服务（固定入口） | `<安装目录>\data\mcp\chatseek_mcp.py` |
| DSH 技能 | `%USERPROFILE%\.dsh\skills\chatseek\SKILL.md` |
| Trae 技能 | `%USERPROFILE%\.trae-cn\skills\chatseek\SKILL.md` |
| Trae MCP 配置 | `%APPDATA%\Trae CN\User\mcp.json` |
| DSH MCP 配置 | `%USERPROFILE%\.dsh\profiles\<profile>\cordis.patch.yml` |

最省事：ChatSeek → **接入 Agent → 同步 MCP 与技能**。

手工命令：

```powershell
# 1) MCP 服务
Copy-Item -Force integration\chatseek_mcp.py "<安装目录>\data\mcp\chatseek_mcp.py"

# 2) 两个技能目录
Copy-Item -Recurse -Force integration\skill\chatseek "$env:USERPROFILE\.dsh\skills\chatseek"
Copy-Item -Recurse -Force integration\skill\chatseek "$env:USERPROFILE\.trae-cn\skills\chatseek"

# 3) 让 Trae 重新注册（会备份）
powershell -ExecutionPolicy Bypass -File integration\register.ps1 -Client trae-cn
```

DSH 的 `cordis.patch.yml` 建议用按钮同步，或按上面的 YAML 手动替换 `chatseek` 块。改完**完全退出并重启**客户端。

验证：

```powershell
python "<安装目录>\data\mcp\chatseek_mcp.py" --list-tools   # 应看到 32 个，含 chatseek_send_file
python "<安装目录>\data\mcp\chatseek_mcp.py" --selftest
```

---

## 八、排错

| 现象 | 处理 |
| --- | --- |
| `本机没有找到 ChatSeek` | 调 `chatseek_install`，或手动安装后重启客户端 |
| `等待后端就绪超时` | 先手动打开一次 ChatSeek；或把 `CHATSEEK_BACKEND_URL` 指向正在运行的端口 |
| 图片搜不到文字 | 先 `chatseek_enrich(action="start")`，等 OCR 跑完再搜 |
| 微信图片打不开 / 发不出 | 需要图片密钥：在 ChatSeek 界面里提取一次，或把 `allow_key_extract` 设为 `true` |
| 工具列表里没有 `chatseek_send_file` | 还是旧版 MCP：按第七节同步 `chatseek_mcp.py`，完全退出客户端再启动 |
| 斜杠技能还是旧版 | 技能目录没同步：点「接入 Agent → 同步 MCP 与技能」，或手工复制 `SKILL.md`，重启客户端 |
| QQ 聊天记录为空 | 先在 ChatSeek 里提取 QQ 密钥；QQ 大版本升级后旧密钥会失效 |
| 客户端看不到工具 | 完全退出客户端再启动；确认 `command` 是 `python.exe` 而不是 `py.exe` |
| 端口冲突 | MCP 会自动挑空闲端口；也可用 `CHATSEEK_BACKEND_URL` 指定 |

---

## 九、已验证

在 v2.0.2 索引（477 个文件 / 268 张图片 / 180 份文档）上实测：

- 自检、后端拉起、`/api/health`、`/api/stats` 正常；
- 图片 / 文档检索、最近文件、重复分组（50 组 / 32.7 MB）、清理计划与令牌校验正常；
- content 模式下 `snippet`、`body`、`ocr_text`、聊天消息均可读；metadata 模式下这些字段被移除，`chatseek_read_text` 被拒绝并返回原因；
- content 实测：文档正文 2,929 字、OCR 索引 210、聊天 100 个会话、最近会话 500 条消息可读；
- 补 OCR 实测：158 张待处理图片，100 张识别出文字，索引 `ocr_indexed` 从 0 增至 210；OCR 文本可被 FTS 检索命中；
- **原文件直发实测：微信 `.dat` 图片解密为 1706×1280 JPEG，文档 SHA-256 与原文件一致；`/api/file/raw` 返回带 UTF-8 文件名的下载流；**
- MCP `initialize` / `tools/list`（33 个工具）/ `tools/call` 握手正常；
- 两个 MCP 实例同时启动时，通过 `<安装目录>\data\mcp-runtime.json` 复用同一后端。

> OCR 与微信图片解密依赖本机环境；首次使用请先跑一次 `chatseek_enrich`。

