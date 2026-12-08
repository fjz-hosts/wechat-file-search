# ChatSeek MCP 注册脚本
# 把 chatseek 写进常见 AI 客户端的 mcpServers 配置，写前自动备份。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File register.ps1 -DryRun
#   powershell -ExecutionPolicy Bypass -File register.ps1 -Client claude
#   powershell -ExecutionPolicy Bypass -File register.ps1 -ConfigPath "D:\xxx\mcp.json"
#   powershell -ExecutionPolicy Bypass -File register.ps1 -Python "C:\Python313\python.exe"

param(
    [ValidateSet('auto', 'claude', 'cursor', 'trae', 'trae-cn', 'windsurf')]
    [string]$Client = 'auto',
    [string]$ConfigPath = '',
    [string]$Python = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$ScriptPath = Join-Path $PSScriptRoot 'chatseek_mcp.py'
if (-not (Test-Path -LiteralPath $ScriptPath)) {
    throw "找不到 $ScriptPath"
}

# 客户端统一指向稳定入口，避免仓库移动后 MCP 失效；每次注册顺手同步到最新版。
# 稳定入口放在 ChatSeek 的数据目录（安装目录下的 data\mcp），不再写 %LOCALAPPDATA%。
function Resolve-ChatSeekData {
    if ($env:CHATSEEK_DATA) { return $env:CHATSEEK_DATA }
    if ($env:CHATSEEK_INSTALL_DIR) { return (Join-Path $env:CHATSEEK_INSTALL_DIR 'data') }
    $projectRoot = Split-Path -Parent $PSScriptRoot
    if (Test-Path -LiteralPath (Join-Path $projectRoot 'app\main.py')) {
        return (Join-Path $projectRoot 'data')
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
$env:CHATSEEK_DATA = $DataDir
$StableDir = Join-Path $DataDir 'mcp'
$Stable = Join-Path $StableDir 'chatseek_mcp.py'
if (-not $DryRun) {
    if (-not (Test-Path -LiteralPath $StableDir)) {
        New-Item -ItemType Directory -Path $StableDir -Force | Out-Null
    }
    Copy-Item -LiteralPath $ScriptPath -Destination $Stable -Force
    Write-Host "已同步 MCP 服务：$Stable"
}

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
if (-not $Python) { throw "没找到 python.exe，请用 -Python 指定 python.exe 的绝对路径。" }
if ($Python -like '*\py.exe') {
    throw "检测到的是 py 启动器，请用 -Python 指定真正的 python.exe（例如 C:\...\Python313\python.exe）。"
}

function Find-ClientConfig([string]$name) {
    $appData = $env:APPDATA
    $userProfile = $env:USERPROFILE
    switch ($name) {
        'claude'   { return (Join-Path $appData 'Claude\claude_desktop_config.json') }
        'cursor'   { return (Join-Path $userProfile '.cursor\mcp.json') }
        'trae'     { return (Join-Path $appData 'Trae\User\mcp.json') }
        'trae-cn'  { return (Join-Path $appData 'Trae CN\User\mcp.json') }
        'windsurf' { return (Join-Path $userProfile '.codeium\windsurf\mcp_config.json') }
    }
    return $null
}

$candidates = @()
if ($ConfigPath) {
    $candidates = @($ConfigPath)
} elseif ($Client -ne 'auto') {
    $candidates = @(Find-ClientConfig $Client)
} else {
    foreach ($name in 'claude', 'cursor', 'trae', 'trae-cn', 'windsurf') {
        $path = Find-ClientConfig $name
        if ($path -and (Test-Path -LiteralPath (Split-Path -Parent $path))) {
            $candidates += $path
        }
    }
}

if (-not $candidates -or $candidates.Count -eq 0) {
    throw "没有找到已知客户端的配置目录。请用 -ConfigPath 直接指定 mcp.json 的路径。"
}

$entry = [ordered]@{
    command = $Python
    args    = @($Stable)
    env     = [ordered]@{ CHATSEEK_MCP_PRIVACY = 'content'; CHATSEEK_DATA = $DataDir }
}
$projectRoot = Split-Path -Parent $PSScriptRoot
if (Test-Path -LiteralPath (Join-Path $projectRoot 'app\main.py')) {
    $entry.env['CHATSEEK_PROJECT'] = $projectRoot
}

foreach ($path in $candidates) {
    if (-not $path) { continue }
    Write-Host "==> $path"
    $dir = Split-Path -Parent $path
    if (-not (Test-Path -LiteralPath $dir)) {
        if ($DryRun) { Write-Host "    (dry-run) 将创建目录 $dir"; continue }
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }

    $config = [ordered]@{}
    if (Test-Path -LiteralPath $path) {
        try {
            $raw = Get-Content -LiteralPath $path -Raw -Encoding UTF8
            if ($raw.Trim()) {
                $parsed = $raw | ConvertFrom-Json
                foreach ($prop in $parsed.PSObject.Properties) { $config[$prop.Name] = $prop.Value }
            }
        } catch {
            throw "现有配置不是合法 JSON，已停止，避免覆盖：$path"
        }
    }

    if (-not $config.Contains('mcpServers') -or $null -eq $config['mcpServers']) {
        $config['mcpServers'] = [ordered]@{}
    } elseif ($config['mcpServers'] -is [System.Management.Automation.PSCustomObject]) {
        $servers = [ordered]@{}
        foreach ($prop in $config['mcpServers'].PSObject.Properties) {
            $servers[$prop.Name] = $prop.Value
        }
        $config['mcpServers'] = $servers
    }
    $config['mcpServers']['chatseek'] = $entry

    $json = $config | ConvertTo-Json -Depth 12
    if ($DryRun) {
        Write-Host "    (dry-run) 将写入："
        Write-Host $json
        continue
    }

    if (Test-Path -LiteralPath $path) {
        $backup = "$path.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
        Copy-Item -LiteralPath $path -Destination $backup
        Write-Host "    已备份：$backup"
    }
    $json | Set-Content -LiteralPath $path -Encoding UTF8
    Write-Host "    已写入 chatseek MCP 配置"
}

Write-Host ""
Write-Host "完成后请完全退出并重启 AI 客户端，让 MCP 生效。"
Write-Host "验证：python `"$ScriptPath`" --selftest"
