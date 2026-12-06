# ChatSeek 数据后台（账号 / 反馈 / 使用统计）

Node.js 20 + Express + Postgres 的独立服务，给 ChatSeek 桌面端提供：

- 邮箱账号体系（密码登录 / 邮箱验证码 / 找回密码 / 改密码），JWT 30 天；
- 反馈中心（提交、查看处理状态、管理员回复）；
- 匿名使用统计（设备心跳、事件批量上报、每日汇总、保留 180 天）；
- 管理员数据面板（`/admin/`，浏览器直接打开）。

数据库用 **Supabase 免费版 Postgres**（或 Neon），连接方式是标准 `DATABASE_URL`，
代码用 `pg` 连接池，Supabase / Neon 自动加 SSL（`rejectUnauthorized: false`）、
冷启动超时放宽到 20 秒。**不需要额外 SDK，也不绑定平台**。

## 1. 建数据库（Supabase，免费）

1. 打开 https://supabase.com 注册 → New project，区域选 Singapore（国内延迟较低）；
2. 项目建好后进 **Connect**（或 Project Settings → Database）→ 选 **Session pooler**；
3. 复制连接串，形如：
   `postgresql://postgres.<ref>:<password>@aws-1-ap-southeast-1.pooler.supabase.com:5432/postgres`
4. 填到 `server/.env` 的 `DATABASE_URL`。

> 表结构不用手工建：`AUTO_MIGRATE=true` 时服务启动会执行 `src/db.js` 里的 `SCHEMA`
> （users / email_codes / user_login_logs / devices / usage_events / daily_stats / feedback / feedback_replies），
> 并自动创建 / 升级管理员账号。

Neon 也可以：新建 project 复制 connection string 即可，代码里 `neon.tech` 也会自动开 SSL。

## 2. 配置 `.env`

```powershell
Copy-Item .env.example .env
# 然后填：DATABASE_URL / JWT_SECRET / ADMIN_EMAIL / ADMIN_PASSWORD / EMAIL_*
```

- `JWT_SECRET`：随机 32 位以上，生成一次就别换（换了所有人都要重新登录）。
- `EMAIL_PASSWORD`：QQ 邮箱的**授权码**（设置 → 账户 → 开启 SMTP 后生成），不是 QQ 密码。
- 腾讯/网易邮箱都行；`EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_USE_SSL` 按服务商文档改。
- 不想发验证码？把 `EMAIL_*` 留空服务能启动，但注册/验证码登录会返回「未配置发信邮箱」；
  可以先只用密码登录。

本地跑：

```powershell
npm install
npm start            # http://127.0.0.1:8000 ，后台在 /admin/
```

## 3. 部署（Trae 站点，一键建站）

用 DSH 的 **`trae-site-infra` 技能** 部署（不需要先去控制台建站）。项目根已经带好
`deploy.config.json`（siteId 留空、siteName 已填、accessPolicy=public）。

### 3.1 第一次：在 Trae 里鉴权一次

`trae-deploy` 依赖 Trae 会话注入的 `TRAE_*` 上下文和本机 `~\.trae-cn\trae-jwt-token`，
在 DSH / 普通终端直接调会报 `MISSING_RUNTIME_CONTEXT` / `SERVICE_401`。

在本机 **Trae** 终端里：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -AuthCheck
```

成功后生成 `.tmp\trae-deploy-session.json`，之后 DSH 里可直接部署（换机器 / token 过期约 7 天再跑一次）。

### 3.2 建站 + 部署

```powershell
powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 `
  -SiteName "我的应用 · 数据后台" -AccessPolicy public
```

脚本会：读 `deploy.config.json` + `server\.env` → 敏感变量改名 → 打包 `server/`（排除
`node_modules` / `.env*` / `dist`）→ 建站或复用 → 部署 → 检查 `/api/health` 和 `/admin/`，
并把 `siteId` / `baseUrl` 写回 `deploy.config.json`。

重新部署（改了代码或环境变量）：重复 3.2。回滚：

```powershell
trae-deploy deployments list --site-id <site-id>
trae-deploy deployments rollback --site-id <site-id> --deployment-id dep_xxx
```

### 3.3 平台约束

- 环境变量名**不能含 SECRET / PASSWORD**，部署时改名传：
  `JWT_SECRET → AUTH_KEY`、`ADMIN_PASSWORD → ADMIN_PASS`、`EMAIL_PASSWORD → MAIL_AUTH`；
  代码里已经做了别名兼容（见 `src/config.js`）；
- 站点 access policy 必须是 **public**，否则桌面客户端会拿到安全挑战页；
- `build.sh`：`npm ci --omit=dev` → 拷源码、`package.json`、`package-lock.json`、`run.sh`、
  `node_modules` 进 `dist/`；`run.sh`：`exec node src/index.js`，监听 8000；
- `package-lock.json` 必须带，且 `resolved` 指向 `registry.npmjs.org`；
- 部署必需的运行时变量只有 `DATABASE_URL` + `AUTH_KEY`（来自 `JWT_SECRET`）；
  `ADMIN_*` / `EMAIL_*` 不配也能启动，只是没有管理员/验证码；
- 数据库在 Supabase，重新部署不丢数据。

部署完验证：

```powershell
Invoke-RestMethod https://<你的站点>/api/health     # {"ok":true,...}
Invoke-WebRequest  https://<你的站点>/admin/ -UseBasicParsing | Select-Object StatusCode
```

非 Trae 的 Node 20 平台（Render / Railway / Fly）也能用同样的 `build.sh` / `run.sh` 契约。

## 4. 桌面端接入

1. 把地址填进 `desktop/electron/src/api-config.js`：
   ```js
   const API_BASE = 'https://<你的站点>'
   ```
2. 登录态：登录成功拿 `token`，用 Electron `safeStorage` 加密后存本地（别明文存）；
3. 请求头带 `Authorization: Bearer <token>`（没有登录态也可以上报匿名统计）；
4. 统计用 `desktop/electron/src/telemetry.js`：`installId` 持久化、离线排队、30 秒批量上报；
5. 用户关掉统计 → `telemetry.setEnabled(false)`，之后不再发任何事件。

事件名白名单在 `src/routes/telemetry.js` 的 `EVENTS`，加业务事件时两边一起改。

## 5. 隐私红线（写进应用设置页）

- 只上报：事件名（扫描/检索/打开/导出/清理等枚举）、类型/模式、成功失败、耗时、版本号、系统；
- **不上报**：文件名、搜索词、文件内容、文件路径、聊天内容、Cookie、账号密码；
- 后台只给管理员看；数据库访问只走服务端连接串，客户端不直连 Postgres。

## 6. 目录

```text
server/
├─ src/
│  ├─ index.js          # Express 入口、/api/health、每小时汇总、静态后台
│  ├─ config.js         # 环境变量（含部署平台改名兼容）
│  ├─ db.js             # pg 连接池 + 自动建表 + 管理员 seed
│  ├─ auth.js           # JWT / 限流 / 中间件
│  ├─ mail.js           # QQ SMTP 验证码邮件
│  └─ routes/           # auth / feedback / telemetry / admin
├─ public/admin/        # 管理员数据面板（纯静态）
├─ build.sh             # Trae 构建
├─ run.sh               # Trae 启动
└─ .env.example
```
