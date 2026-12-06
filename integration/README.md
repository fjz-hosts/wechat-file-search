# ChatSeek 外部集成接口（MCP + Skill）

把 ChatSeek 的本地索引能力交给 AI：搜索微信 / QQ 附件、看最近图片、读文档正文与图片 OCR、找重复文件、清理、导出、只读聊天记录。

**一句话架构**：MCP 服务只做本地薄封装，所有检索、解密、清理仍然由 ChatSeek 自己的后端执行，不重写、不复制数据。

```
AI 客户端
   │  stdio (JSON-RPC)
   ▼
chatseek_mcp.py  ── 只连 127.0.0.1 ──▶  ChatSeek 后端 (app/server.py)
   │                                      │
   │ 隐私闸门 / 审计日志                    ▼
   └──────────────────────────────▶  index.db + 原始附件
```

---

## 一、隐私边界（先看这一节）

| 事实 | 说明 |
| --- | --- |
| MCP 进程不联网 | 除 `chatseek_install` 下载安装包外，不发出任何网络请求；本地请求显式禁用系统代理 |
| 解密只在本机 | 微信 `.dat`、QQ 库解密仍由 ChatSeek 后端完成，MCP 只拿结果 |
| 默认不回内容 | `privacy=metadata`：只回文件名、时间、大小、路径、正文/OCR 长度，不回正文、不回 OCR、不回聊天内容 |
| 内容模式要显式解锁 | `privacy=content` 才会回正文 / OCR / 聊天全文；必须由用户在本机执行 `--allow-content` 授权，并提交确认语，模型无法自行开启 |
| 删除可控 | 先出计划 → 拿 `confirm_token` → 再执行；删除走回收站，重复文件执行前会再次逐字节校验 |
| 本地审计 | 每次工具调用写 `%LOCALAPPDATA%\ChatSeek\data\mcp-audit.log`，只记工具名与数量，不记内容 |

**必须说清楚的一点**：MCP 本身不上传，但工具返回的内容会进入 AI 的上下文。如果模型在云端（豆包、Claude、GPT 等），`content` 模式等于把正文/OCR/聊天记录交给模型厂商。

所以：

- 云端模型 → 保持 `metadata`，只让 AI 做“找文件、列清单、算空间、给建议”；
- 本机模型（Ollama / LM Studio）→ 可以开 `content`，问答和总结都在本机完成；
- 需要给用户看图片 → 用 `chatseek_save_preview` 存到本地目录，只把路径给 AI，画面不进上下文。

---

## 二、接入方式

### 方式 A：一键写配置（推荐）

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
.\register.ps1 -Client claude
.\register.ps1 -ConfigPath "D:\Apps\SomeAI\mcp.json"
.\register.ps1 -Python "C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe"
```

### 方式 B：手动填 JSON

```json
{
  "mcpServers": {
    "chatseek": {
      "command": "C:\\Users\\Administrator\\AppData\\Local\\Programs\\Python\\Python313\\python.exe",
      "args": ["F:\\Desktop\\微信附件与聊天记录本地检索工具\\integration\\chatseek_mcp.py"],
      "env": { "CHATSEEK_MCP_PRIVACY": "metadata" }
    }
  }
}
```

> `command` 必须是真正的 `python.exe`，不能是 `py.exe` 启动器，否则部分客户端拉起子进程会失败。

### 方式 C：客户端不支持 MCP 时用 CLI

```powershell
# 列出工具
py integration\chatseek_mcp.py --list-tools

# 调用任意工具
py integration\chatseek_mcp.py --cli recent_media --args "{\"days\":7,\"category\":\"图片\"}"
py integration\chatseek_mcp.py --cli search --args "{\"q\":\"合同\",\"category\":\"文档\"}"
```

返回都是 JSON，AI 直接读 stdout 即可。

---

## 三、工具清单

| 工具 | 用途 | 是否碰内容 |
| --- | --- | --- |
| `chatseek_status` | 安装状态、版本、后端、平台、索引规模、隐私模式 | 否 |
| `chatseek_install` | 未安装时从镜像下载并静默安装 | 否 |
| `chatseek_scan` | 扫描 / 取消 / 进度 | 否 |
| `chatseek_enrich` | 生成缩略图与封面、本地 OCR | 否 |
| `chatseek_search` | 文件名 + 正文 + OCR 全文检索 | metadata 下只回元数据 |
| `chatseek_recent_media` | 最近 N 天图片 / 视频 / 文档 | 同上 |
| `chatseek_file_detail` | 单文件完整元数据 | 同上 |
| `chatseek_read_text` | 读正文 / OCR 全文 | 仅 content 模式 |
| `chatseek_duplicates` | 重复文件分组（快速 / SHA-256 精确） | 元数据 |
| `chatseek_cleanup_plan` | 生成清理计划，返回确认令牌 | 元数据 |
| `chatseek_cleanup_apply` | 凭令牌执行清理 | 否 |
| `chatseek_export` | 复制到指定目录 | 否 |
| `chatseek_save_preview` | 图片解密后存本地，只回路径 | 否（画面不进上下文） |
| `chatseek_stats` | 分类 / 账号 / 年月 / 进度统计 | 否 |
| `chatseek_roots` | 已探测的数据目录 | 否 |
| `chatseek_platform` | 切换微信 / QQ | 否 |
| `chatseek_chat` | 只读聊天记录 status / sessions / messages | metadata 只回数量 |
| `chatseek_extract_key` | 提取微信 / QQ 密钥 | 默认禁用 |
| `chatseek_set_privacy` | 切换 metadata / content | 否 |

### 典型问法对应

- “我最近发了哪些图片？” → `chatseek_recent_media(days=7, category="图片")`
- “上个月有没有收到过报价单？” → `chatseek_search(q="报价单", date_from=..., date_to=...)`
- “这张图里写了什么？” → 先 `chatseek_search` 定位，再 `chatseek_read_text(part="ocr")`（需 content）
- “帮我清一下重复文件，能省多少？” → `chatseek_cleanup_plan(kind="duplicates")`，用户确认后 `chatseek_cleanup_apply`
- “把这几份文档导出到桌面” → `chatseek_export(ids=[...], target="C:\\Users\\...\\Desktop\\导出")`

---

## 四、自动安装与版本

- 只在本机**未安装**时自动安装；
- 安装包地址：`https://github.com/fjz-hosts/wechat-file-search/releases/latest/download/latest.yml`，按 `gh-proxy.org → ghproxy.imciel.com → ghfast.top → hk.gh-proxy.com → gh.monlor.com → gh-proxy.com → GitHub` 依次尝试；
- 下载后校验 `sha512`，不一致直接丢弃；
- 静默安装 `/S`，安装到当前用户目录，不需要管理员权限；
- 检测到 `ChatSeek.exe` 正在运行会拒绝安装，避免文件占用；
- **已安装不自动升级**（按约定更新由用户手动做），需要时可手动运行新版安装包。

---

## 五、配置项

配置文件：`%LOCALAPPDATA%\ChatSeek\mcp-config.json`（可用 `CHATSEEK_MCP_CONFIG` 覆盖）

```json
{
  "privacy": "metadata",
  "allow_content_switch": false,
  "allow_cleanup": true,
  "allow_export": true,
  "allow_install": true,
  "allow_key_extract": false,
  "expose_paths": true,
  "audit": true,
  "max_items": 30
}
```

| 键 | 说明 |
| --- | --- |
| `privacy` | `metadata` / `content` |
| `allow_content_switch` | 是否允许切到 content；默认 false，**只能由用户在本机执行 `--allow-content` 打开**，模型无法自行解锁 |
| `allow_cleanup` | 是否允许清理（仍需确认令牌） |
| `allow_export` | 是否允许导出 |
| `allow_install` | 是否允许自动下载安装 |
| `allow_key_extract` | 是否允许 AI 触发密钥提取（QQ 会重启 QQ，默认关） |
| `expose_paths` | 是否把本地绝对路径返回给模型 |
| `audit` | 是否写本地审计日志 |

环境变量覆盖：`CHATSEEK_MCP_PRIVACY`、`CHATSEEK_MCP_CONFIG`、`CHATSEEK_BACKEND_URL`、`CHATSEEK_PROJECT`、`CHATSEEK_DATA`、`CHATSEEK_PYTHON`。

---

## 六、排错

| 现象 | 处理 |
| --- | --- |
| `本机没有找到 ChatSeek` | 调 `chatseek_install`，或手动安装后重启客户端 |
| `等待后端就绪超时` | 先手动打开一次 ChatSeek；或把 `CHATSEEK_BACKEND_URL` 指向正在运行的端口 |
| 图片搜不到文字 | 先 `chatseek_enrich(action="start")`，等 OCR 跑完再搜 |
| 微信图片打不开 | 需要图片密钥：在 ChatSeek 界面里提取一次，或把 `allow_key_extract` 设为 `true` |
| QQ 聊天记录为空 | 先在 ChatSeek 里提取 QQ 密钥；QQ 大版本升级后旧密钥会失效 |
| 客户端看不到工具 | 完全退出客户端再启动；确认 `command` 是 `python.exe` 而不是 `py.exe` |
| 端口冲突 | MCP 会自动挑空闲端口；也可用 `CHATSEEK_BACKEND_URL` 指定 |

---

## 七、已验证

在 v2.0.2 索引（477 个文件 / 268 张图片 / 180 份文档）上实测：

- 自检、后端拉起、`/api/health`、`/api/stats` 正常；
- 图片 / 文档检索、最近文件、重复分组（50 组 / 32.7 MB）、清理计划与令牌校验正常；
- metadata 模式下 `snippet`、`body`、`ocr_text` 均被移除，`chatseek_read_text` 被拒绝并返回原因；
- 补 OCR 实测：158 张待处理图片，100 张识别出文字，索引 `ocr_indexed` 从 0 增至 210；OCR 文本可被 FTS 检索命中；
- 文档正文读取成功（2,929 字）；导出副本、微信图片解密落地均正常；
- MCP `initialize` / `tools/list`（19 个工具）/ `tools/call` 握手正常；
- 两个 MCP 实例同时启动时，通过 `%LOCALAPPDATA%\ChatSeek\mcp-runtime.json` 复用同一后端。

> OCR 与微信图片解密依赖本机环境；首次使用请先跑一次 `chatseek_enrich`。
