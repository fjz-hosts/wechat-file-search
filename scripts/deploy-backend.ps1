<#
数据后台一键部署（Trae 站点）—— 对 trae-site-infra 技能 deploy.mjs 的薄封装。

为什么需要封装：
- deploy.mjs 默认拿「技能目录的上两级」当项目根，直接跑会把配置写到别处；
  这里固定传 --project <项目根> --config <项目根>\deploy.config.json；
- 统一处理「第一次必须在 Trae 里跑一次 --auth-check」的提示；
- 少记参数：-AuthCheck / -VerifyOnly / -SiteName / -AccessPolicy / -DryRun。

用法（在项目根或任意目录）：
  powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -AuthCheck
      # 第一次：必须在 Trae 里跑（Trae 会注入 TRAE_PROJECT_ID 等上下文）
      # 成功后生成 <项目>\.tmp\trae-deploy-session.json，之后 DSH / 普通终端就能部署

  powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1
      # 建站（按 deploy.config.json 的 siteName / --site-name）+ 部署 + 健康检查
      # 新建站点后 siteId / baseUrl 会写回 deploy.config.json

  powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -VerifyOnly
      # 只做健康检查（读 deploy.config.json 的 baseUrl）

  powershell -ExecutionPolicy Bypass -File scripts\deploy-backend.ps1 -DryRun
      # 只打印会做什么，不真的部署

前置：
- server\.env 至少有 DATABASE_URL 和 JWT_SECRET（部署时自动改名 AUTH_KEY）；
- 本机装了 Trae 的 deployment 插件（trae-deploy.exe），并登录过 Trae CN；
- trae-site-infra 技能可用（默认找 ~\.dsh\skills\trae-site-infra）。
#>
param(
    [string]$Project = "",
    [string]$Config = "",
    [string]$SiteName = "",
    [ValidateSet("public", "private")][string]$AccessPolicy = "public",
    [string]$SkillDir = "",
    [switch]$AuthCheck,
    [switch]$VerifyOnly,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

function Resolve-ProjectRoot {
    if ($Project) { return [System.IO.Path]::GetFullPath($Project) }
    $cwd = (Get-Location).Path
    if (Test-Path (Join-Path $cwd "deploy.config.json")) { return $cwd }
    $parent = Split-Path -Parent $PSScriptRoot
    if (Test-Path (Join-Path $parent "deploy.config.json")) { return $parent }
    throw "找不到项目根：请用 -Project 指定包含 deploy.config.json 的目录"
}

function Resolve-TraeSkill {
    if ($SkillDir) {
        $candidate = Join-Path $SkillDir "scripts\deploy.mjs"
        if (Test-Path $candidate) { return $candidate }
        throw "指定的 -SkillDir 里没有 scripts\deploy.mjs：$SkillDir"
    }
    if ($env:TRAE_SITE_SKILL) {
        $candidate = Join-Path $env:TRAE_SITE_SKILL "scripts\deploy.mjs"
        if (Test-Path $candidate) { return $candidate }
    }
    $root = Resolve-ProjectRoot
    foreach ($base in @(
            (Join-Path $root "skills\trae-site-infra"),
            (Join-Path $env:USERPROFILE ".dsh\skills\trae-site-infra")
        )) {
        $candidate = Join-Path $base "scripts\deploy.mjs"
        if (Test-Path $candidate) { return $candidate }
    }
    throw @"
找不到 trae-site-infra 的 deploy.mjs。
任选一种处理：
  1. 安装/复制技能到 $env:USERPROFILE\.dsh\skills\trae-site-infra；
  2. 把技能复制到 <项目>\skills\trae-site-infra；
  3. 设置环境变量 TRAE_SITE_SKILL=<技能目录>，或用 -SkillDir 指定。
"@
}

$root = Resolve-ProjectRoot
$configPath = if ($Config) { [System.IO.Path]::GetFullPath($Config) } else { Join-Path $root "deploy.config.json" }
if (-not (Test-Path $configPath)) {
    throw "找不到配置文件：$configPath（模板见技能的 assets\deploy.config.example.json）"
}

$deployScript = Resolve-TraeSkill
$sessionFile = Join-Path $root ".tmp\trae-deploy-session.json"

if (-not $AuthCheck -and -not $VerifyOnly -and -not (Test-Path $sessionFile) -and -not $env:TRAE_PROJECT_ID) {
    Write-Host "提示：还没找到运行上下文 $sessionFile" -ForegroundColor Yellow
    Write-Host "第一次必须在 Trae 里跑一次：scripts\deploy-backend.ps1 -AuthCheck" -ForegroundColor Yellow
    Write-Host "（Trae 会注入 TRAE_PROJECT_ID / TRAE_REGION / TRAE_CHAT_SESSION_ID，脚本把非敏感部分落到 .tmp）" -ForegroundColor Yellow
    Write-Host ""
}

$nodeArgs = @($deployScript, "--project", $root, "--config", $configPath)
if ($AuthCheck) {
    $nodeArgs += "--auth-check"
}
elseif ($VerifyOnly) {
    $nodeArgs += "--verify-only"
}
else {
    if ($SiteName) { $nodeArgs += @("--site-name", $SiteName) }
    if ($AccessPolicy) { $nodeArgs += @("--access-policy", $AccessPolicy) }
    if ($DryRun) { $nodeArgs += "--dry-run" }
}

Write-Host "项目根：$root"
Write-Host "配置  ：$configPath"
Write-Host "技能  ：$deployScript"
Write-Host ""

& node @nodeArgs
$code = $LASTEXITCODE
if ($code -ne 0) { throw "部署脚本退出码 $code" }

if (-not $AuthCheck -and -not $VerifyOnly -and -not $DryRun) {
    try {
        $cfg = Get-Content $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($cfg.baseUrl) {
            Write-Host ""
            Write-Host "站点地址：$($cfg.baseUrl)"
            Write-Host "下一步：把这个地址填到 desktop\electron\src\api-config.js 的 API_BASE，然后重新打包客户端。"
        }
    }
    catch {
        Write-Warning "读取部署后的 deploy.config.json 失败：$($_.Exception.Message)"
    }
}
