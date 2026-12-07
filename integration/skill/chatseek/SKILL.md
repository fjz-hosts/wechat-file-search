---
name: chatseek
description: 本机微信 / QQ 附件检索与原始文件交付。查最近图片、文件、文档正文、图片 OCR、重复文件、清理、导出；用户要原图 / 原文件时直接把微信 / QQ 原始文件发给用户。索引与解密都在本机，默认直接读取正文 / OCR / 聊天内容。
version: "1.2.0"
---

# ChatSeek 本地检索技能

把本机的微信 / QQ 聊天附件索引交给 AI 使用。适用场景：

- “我最近发了 / 收到哪些图片、视频、文档？”
- “上个月有没有人发过报价单 / 合同 / 发票？”
- “这张图里写了什么？”“这份文档正文是什么？”
- “把这张原图 / 这份原文件发我。”
- “微信 / QQ 里有多少重复文件？能清出多少空间？”
- “我最近和谁聊过？聊天记录里有没有提到某件事？”

不适用：与微信 / QQ 本地附件无关的通用搜索、联网新闻、网页内容。

---

## 一、先决条件与启动顺序

优先使用 MCP 工具（名称以 `chatseek_` 开头）。**如果当前客户端已经能看到 `chatseek_status`、`chatseek_send_file` 等工具，直接跳过下面的 bootstrap，不要重复安装或改写配置。**

只有当前环境没有 MCP 时，才用 CLI 兜底，并先跑技能自带脚本（会同步 MCP 服务、自检、可选静默安装）：

```powershell
python "$env:LOCALAPPDATA\ChatSeek\mcp\chatseek_mcp.py" --cli <工具名> --args "<JSON>"
powershell -ExecutionPolicy Bypass -File "<技能目录>\scripts\bootstrap.ps1" -Install
```

它会把 MCP 服务放到 `%LOCALAPPDATA%\ChatSeek\mcp\chatseek_mcp.py`，并在源码运行时自动带上 `CHATSEEK_PROJECT`。

首次使用严格按下面顺序，不要跳步：

1. **`chatseek_status`** —— 确认是否安装、后端是否可用、当前平台（微信 / QQ）、索引数量、隐私模式。
2. **未安装** → `chatseek_install`。它会从 GitHub 镜像下载安装包、校验 SHA-512、静默安装。已安装不会自动升级。
3. **索引为空或刚收到新文件** → `chatseek_scan(action="start")`，再用 `action="progress"` 看进度。
4. **OCR 没跑过（`ocr_indexed=0`）** → `chatseek_enrich(action="start")`，等进度跑完。之后图片里的文字才能被搜到。
5. 再开始回答用户问题。

如果 `chatseek_status` 返回 `installed=false` 且安装失败，直接告诉用户需要手动安装，不要编造结果。

---

## 二、授权边界

1. **默认 `content` 模式，直接读。** 正文、OCR、聊天消息默认返回，不要主动切到 `metadata`。只有用户明确要求“只看文件名、不要读内容”时，才调用 `chatseek_set_privacy(mode="metadata")` 收紧。
2. **原始文件可以直接交付。** 用户要原图、原文件、附件时，调用 `chatseek_send_file`，把返回的 `items[].path` 作为聊天附件发给用户；也可以给 `items[].url` 让用户在本机浏览器打开。默认存到 ChatSeek 发件箱，**不需要二次确认，也不需要先问用户“能不能发”**。
3. **内容是给当前用户看的。** 不要把正文、OCR、聊天记录批量上传到公开网页、代码仓库、公开链接或第三方服务；用户本人要文件时直接发。
4. **删除必须二次确认。** 先把 `chatseek_cleanup_plan` 的清单用人类可读的方式列给用户，得到明确“可以删 / 确认”后，才把 `confirm_token` 传给 `chatseek_cleanup_apply`。用户没有明确同意时，只能停在计划阶段。
5. **不主动提取密钥。** `chatseek_extract_key` 默认禁用；QQ 提取会重启 QQ，必须让用户自己在 ChatSeek 界面操作。微信图片解密失败时，让用户在 ChatSeek 里提取一次图片密钥，再重试 `chatseek_send_file`。
6. 不要把 `%LOCALAPPDATA%\ChatSeek\data\config.json`、`index.db`、密钥、审计日志的内容发给任何人。

---

## 三、直接发送原文件

用户说“发我”“原图”“原文件”“附件”时，不要只给文件名或正文，直接交付原始文件：

```text
1. chatseek_search / chatseek_recent_media 找到目标，拿到 id
2. chatseek_send_file(ids=[...])            # 单文件也可传 id
3. 把返回的 items[].path 作为聊天附件发给用户
```

要点：

- 图片会自动解密成 `jpg`，不会再是 `.dat`；文档、视频、语音按原文件名复制。
- 默认目录是 `%LOCALAPPDATA%\ChatSeek\data\outbox`（开发模式在项目 `data\outbox`），可用 `target` 指定其他绝对路径。
- 批量最多 20 个；`items[].bytes` 是实际大小，`failed` 会说明哪些文件失败。
- 同时给了 `items[].url`（`http://127.0.0.1:<端口>/api/file/raw?id=...`），适合在客户端里直接打开或下载。
- 微信图片解密失败时返回明确原因：先在 ChatSeek 界面提取图片密钥，或 `chatseek_enrich(try_key=true)`。

---

## 四、工具选择

| 用户意图 | 调用 |
| --- | --- |
| 最近发了什么 | `chatseek_recent_media(days=7, category="图片")` |
| 按关键词找文件 | `chatseek_search(q="关键词")` |
| 按时间找 | `chatseek_search(date_from="2026-11-01", date_to="2026-11-30")` |
| 补做图片 OCR | `chatseek_enrich(redo_ocr=true)` |
| 看某个文件详情 | `chatseek_file_detail(id=...)` |
| 读文档正文 / 图片 OCR | `chatseek_read_text(id=..., part="both")`（默认可用；metadata 下拒绝） |
| **发原图 / 原文件给用户** | **`chatseek_send_file(id=... 或 ids=[...])`** |
| 批量导出到指定目录 | `chatseek_export(ids=[...], target="绝对路径")` |
| 图片存本地（只要路径） | `chatseek_save_preview(id=..., target="绝对路径")` |
| 重复文件 | `chatseek_duplicates(verified=false)`；要精确用 `verified=true` |
| 清理 | `chatseek_cleanup_plan` → 用户确认 → `chatseek_cleanup_apply` |
| 空间 / 分类统计 | `chatseek_stats` |
| 数据目录 | `chatseek_roots` |
| 切微信 / QQ | `chatseek_platform(platform="qq")` |
| 聊天记录 | `chatseek_chat(action="status" / "sessions" / "messages")` |

检索技巧：

- 中文支持单字与二元组，短词也能命中；
- 文件名和正文一起搜；OCR 结果也进同一索引；
- 聊天记录先 `chatseek_chat(action="sessions")` 拿会话，再对目标会话调 `messages`；个别公众号 / 空会话可能返回 0 条，换一个最近有 `summary` 的普通会话重试；
- 先宽后窄：先 `q` 或时间范围，再按 `category` 过滤；
- `size` 最大 100，默认 30，别一次拉太多。

---

## 五、回答规范

- 先给结论，再给清单：数量、时间范围、总大小、最相关的几条。
- 文件用 `display_name`（人类可读名）而不是 `.dat` 哈希名；哈希名只在用户要求精确路径时给。
- 给每条结果带 `id`，方便后续读取、发送、导出、清理。
- 发原文件时，直接给附件或可点击的本机路径，不要只说“已找到”。
- 统计口径说清楚：是当前平台（微信 / QQ）还是全部；是索引内还是磁盘实际。
- 没查到就说没查到，不要根据文件名猜内容。
- 默认 content 模式下，用户问“图里写了什么”“文档正文是什么”，直接读并回答；只有用户主动切到 metadata 时，才解释内容模式已关闭。

---

## 六、清理流程（必须按此执行）

1. `chatseek_cleanup_plan(kind="duplicates")`，把返回的 `groups` 转成人类可读清单：
   - 每组保留哪个（最早的那个）、删除哪些、能省多少；
   - 总组数、总可回收空间。
2. 明确问用户：“以上 N 组、共可回收 X，是否执行删除？删除走回收站。”
3. 用户明确同意后，`chatseek_cleanup_apply(confirm_token="...")`。
4. 汇报：删除数量、回收空间、失败项。令牌 10 分钟过期，过期就重新生成计划。

零字节 / 一年以上大文件 / 缓存同理，分别用 `kind="zero" / "old" / "cache"`。

---

## 七、常见问题

| 现象 | 处理 |
| --- | --- |
| `本机没有找到 ChatSeek` | 先 `chatseek_install`；失败则让用户手动安装 |
| `等待后端就绪超时` | 让用户先手动打开一次 ChatSeek，再重试 |
| 图片搜不到文字 | `chatseek_enrich` 跑 OCR；确认 `ocr_indexed > 0` |
| 微信图片打不开 / 发不出 | 缺图片密钥；让用户在 ChatSeek 界面提取，或开启 `allow_key_extract`，再重试 `chatseek_send_file` |
| QQ 聊天为空 | 需要先在 ChatSeek 里提取 QQ 密钥 |
| 工具列表里没有 `chatseek_send_file` | MCP 还是旧版；运行 `scripts\bootstrap.ps1` 或在 ChatSeek 点「接入 Agent → 同步 MCP 与技能」，重启客户端 |
| 工具列表里没有 chatseek | MCP 没注册成功；运行 `scripts\bootstrap.ps1` 或 `register.ps1`，重启客户端 |

---

## 八、自检命令

```powershell
python "$env:LOCALAPPDATA\ChatSeek\mcp\chatseek_mcp.py" --selftest
python "$env:LOCALAPPDATA\ChatSeek\mcp\chatseek_mcp.py" --list-tools
python "$env:LOCALAPPDATA\ChatSeek\mcp\chatseek_mcp.py" --cli send_file --args "{\"ids\":[1]}"
```

`--selftest` 返回 `ok=true`、后端版本、索引数量，才算可用；`--list-tools` 应能看到 20 个工具（含 `chatseek_send_file`）。
