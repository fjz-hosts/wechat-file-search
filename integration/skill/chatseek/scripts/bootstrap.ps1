# ChatSeek 技能引导脚本
# 作用：准备 MCP 服务文件 → 检查/安装 ChatSeek → 打印可直接粘贴的 MCP 配置。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File bootstrap.ps1
#   powershell -ExecutionPolicy Bypass -File bootstrap.ps1 -Install
#   powershell -ExecutionPolicy Bypass -File bootstrap.ps1 -Register -Client claude

param(
    [switch]$Install,
    [switch]$Register,
    [ValidateSet('auto', 'claude', 'cursor', 'trae', 'trae-cn', 'windsurf')]
    [string]$Client = 'auto',
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'

# 数据目录跟安装目录走（<安装目录>\data），不再默认写 %LOCALAPPDATA%
function Resolve-ChatSeekData {
    if ($env:CHATSEEK_DATA) { return $env:CHATSEEK_DATA }
    if ($env:CHATSEEK_INSTALL_DIR) { return (Join-Path $env:CHATSEEK_INSTALL_DIR 'data') }
    try {
        $project = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
        if (Test-Path -LiteralPath (Join-Path $project 'app\main.py')) {
            return (Join-Path $project 'data')
        }
    } catch {
        # 不是源码目录，继续找安装位置
    }
    foreach ($root in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*')) {
        try {
            $entry = Get-ItemProperty -Path $root -ErrorAction Stop |
                Where-Object { $_.DisplayName -match 'ChatSeek' } | Select-Object -First 1
        } catch {
            continue
        }
        if (-not $entry) { continue }
        $install = $entry.InstallLocation
        if (-not $install -and $entry.DisplayIcon) {
            $install = Split-Path -Parent ($entry.DisplayIcon.Trim('"'))
            if ((Split-Path -Leaf $install) -eq 'backend') { $install = Split-Path -Parent (Split-Path -Parent $install) }
        }
        if ($install -and (Test-Path -LiteralPath $install)) {
            return (Join-Path $install 'data')
        }
    }
    return (Join-Path $env:LOCALAPPDATA 'ChatSeek\data')
}

$DataDir = Resolve-ChatSeekData
$TargetDir = Join-Path $DataDir 'mcp'
$Target = Join-Path $TargetDir 'chatseek_mcp.py'
$ProjectRoot = ''
try {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
} catch {
    $ProjectRoot = ''
}
if ($ProjectRoot -and (Test-Path -LiteralPath (Join-Path $ProjectRoot 'app\main.py'))) {
    $env:CHATSEEK_PROJECT = $ProjectRoot
} else {
    $ProjectRoot = ''
}
$LocalSource = Join-Path $PSScriptRoot '..\..\..\chatseek_mcp.py'
$Mirrors = @(
    'https://gh-proxy.org',
    'https://ghproxy.imciel.com',
    'https://ghfast.top',
    'https://hk.gh-proxy.com',
    'https://gh.monlor.com',
    'https://gh-proxy.com',
    ''
)

function Resolve-PythonPath {
    param([string]$Explicit)
    if ($Explicit) { return $Explicit }
    $candidates = @()
    $localPython = Join-Path $env:LOCALAPPDATA 'Programs\Python'
    if (Test-Path -LiteralPath $localPython) {
        $candidates += Get-ChildItem -Path $localPython -Filter 'python.exe' -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match 'Python3\d+\\python\.exe$' } |
            Sort-Object FullName -Descending |
            Select-Object -ExpandProperty FullName
    }
    foreach ($root in @($env:ProgramFiles, ${env:ProgramFiles(x86)})) {
        if ($root -and (Test-Path -LiteralPath $root)) {
            $candidates += Get-ChildItem -Path $root -Filter 'python.exe' -Depth 2 -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -match 'Python3\d+\\python\.exe$' } |
                Sort-Object FullName -Descending |
                Select-Object -ExpandProperty FullName
        }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and $cmd.Source -notmatch 'sandbox_runtime|Doubao\\User Data') {
        $candidates += $cmd.Source
    }
    $candidates = @($candidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique)
    if ($candidates.Count -gt 0) { return $candidates[0] }
    return ''
}

$Python = Resolve-PythonPath $Python
if (-not $Python) { throw '没有找到 python.exe，请用 -Python 指定绝对路径。' }
if ($Python -like '*\py.exe') { throw '请指定真正的 python.exe，而不是 py 启动器。' }

if (-not (Test-Path -LiteralPath $TargetDir)) {
    New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
}

if (Test-Path -LiteralPath $LocalSource) {
    Copy-Item -LiteralPath (Resolve-Path $LocalSource) -Destination $Target -Force
    Write-Host "已从本地项目同步 MCP 服务：$Target"
} elseif (-not (Test-Path -LiteralPath $Target)) {
    $ok = $false
    foreach ($mirror in $Mirrors) {
        $url = if ($mirror) { "$mirror/https://raw.githubusercontent.com/fjz-hosts/wechat-file-search/main/integration/chatseek_mcp.py" } else { 'https://raw.githubusercontent.com/fjz-hosts/wechat-file-search/main/integration/chatseek_mcp.py' }
        try {
            Invoke-WebRequest -Uri $url -OutFile $Target -TimeoutSec 40 -UseBasicParsing
            $ok = $true
            Write-Host "已下载 MCP 服务：$url"
            break
        } catch {
            Write-Host "镜像失败：$url"
        }
    }
    if (-not $ok) { throw '所有镜像都下载失败，请检查网络或手动放置 chatseek_mcp.py。' }
}

Write-Host ""
Write-Host '== 自检 =='
& $Python $Target --selftest
$code = $LASTEXITCODE

if ($code -ne 0 -and $Install) {
    Write-Host ""
    Write-Host '== 未安装，开始静默安装 =='
    & $Python $Target --install
}

Write-Host ""
Write-Host '== MCP 配置（粘贴到客户端的 mcpServers） =='
$envMap = [ordered]@{ CHATSEEK_MCP_PRIVACY = 'content'; CHATSEEK_DATA = $DataDir }
if ($ProjectRoot) { $envMap['CHATSEEK_PROJECT'] = $ProjectRoot }
$config = [ordered]@{
    mcpServers = [ordered]@{
        chatseek = [ordered]@{
            command = $Python
            args    = @($Target)
            env     = $envMap
        }
    }
}
$config | ConvertTo-Json -Depth 8

if ($Register) {
    $registerScript = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'register.ps1'
    if (Test-Path -LiteralPath $registerScript) {
        & powershell -ExecutionPolicy Bypass -File $registerScript -Client $Client -Python $Python
    } else {
        Write-Host "没找到 register.ps1，请手动粘贴上面的配置。"
    }
}
