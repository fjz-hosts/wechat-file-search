# 一键发版：自动升版本号 → 打包（默认连后端一起） → 发布 GitHub Releases → 校验国内镜像
#
# 用法（项目根目录）：
#   powershell -ExecutionPolicy Bypass -File desktop\release.ps1
#   powershell -ExecutionPolicy Bypass -File desktop\release.ps1 -Version 1.0.3
#   powershell -ExecutionPolicy Bypass -File desktop\release.ps1 -Bump minor
#   powershell -ExecutionPolicy Bypass -File desktop\release.ps1 -ShellOnly   # 只重打 Electron 壳
#
# 说明：
#   - 版本号默认 patch +1，自动写入 package.json、version_info.txt 与 app/__init__.py；
#   - 默认会重打 Python 后端，避免安装包里混进旧后端（左下角版本号不对、聊天未知接口）；
#   - 构建产物发布到 GitHub Releases，客户端按「镜像 → 镜像 → GitHub 直连」顺序更新；
#   - 发布后自动 git commit + tag + push（仓库已配置远端时）。
param(
    [string]$Version = "",
    [ValidateSet("patch", "minor", "major")][string]$Bump = "patch",
    [switch]$SkipBuild,
    [switch]$SkipPublish,
    [switch]$SkipGit,
    [switch]$FullBuild,
    [switch]$ShellOnly,
    [string]$Repo = "fjz-hosts/wechat-file-search"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$pkgPath = "desktop/electron/package.json"
$utf8 = New-Object System.Text.UTF8Encoding($false)
$FeedUrl = "https://gh-proxy.com/https://github.com/$Repo/releases/latest/download/"

# 优先 pwsh（PowerShell 7），没有就用系统自带的 powershell，避免新机器没装 pwsh 直接失败
$shell = $null
$pwshCmd = Get-Command pwsh -ErrorAction SilentlyContinue
if ($pwshCmd) { $shell = $pwshCmd.Source }
if (-not $shell) {
    $psCmd = Get-Command powershell -ErrorAction SilentlyContinue
    if ($psCmd) { $shell = $psCmd.Source }
}
if (-not $shell) { $shell = "powershell.exe" }

Write-Host "=============================================="
Write-Host " ChatSeek · 发版  $Repo"
Write-Host "=============================================="

# ---- 1. 版本号 ----
$pkg = [System.IO.File]::ReadAllText($pkgPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
$current = [version]$pkg.version
if ($Version) {
    $next = [version]$Version
} else {
    switch ($Bump) {
        "major" { $next = [version]::new($current.Major + 1, 0, 0) }
        "minor" { $next = [version]::new($current.Major, $current.Minor + 1, 0) }
        default { $next = [version]::new($current.Major, $current.Minor, $current.Build + 1) }
    }
}
$version = $next.ToString(3)

# 每次发版必须有用户可见的更新日志，否则界面里的「更新日志」会缺一段
$clPath = "app/changelog.json"
if (Test-Path $clPath) {
    $cl = [System.IO.File]::ReadAllText($clPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
    if (-not ($cl.versions | Where-Object { $_.version -eq $version })) {
        throw "app/changelog.json 里还没有 v$version 的更新内容，请先补更新日志（同时更新 CHANGELOG.md）"
    }
}

$text = [System.IO.File]::ReadAllText($pkgPath, [System.Text.Encoding]::UTF8)
$text = [regex]::Replace($text, '("version"\s*:\s*")[^"]*(")', ('${1}' + $version + '${2}'), 1)
$idx = $text.IndexOf('"publish"')
if ($idx -lt 0) { throw "package.json 里找不到 build.publish" }
$head = $text.Substring(0, $idx)
$tail = $text.Substring($idx)
$tail = [regex]::Replace(
    $tail,
    '"publish"\s*:\s*\[.*?\]',
    '"publish": [' + "`n      {`n        `"provider`": `"generic`",`n        `"url`": `"$FeedUrl`"`n      }`n    ]",
    [System.Text.RegularExpressions.RegexOptions]::Singleline)
[System.IO.File]::WriteAllText($pkgPath, $head + $tail, $utf8)
Write-Host "版本号：$($current.ToString(3)) → $version"

# version_info.txt 同步
$viPath = "desktop/version_info.txt"
$vi = [System.IO.File]::ReadAllText($viPath, [System.Text.Encoding]::UTF8)
$parts = $version.Split(".")
$quad = "$($parts[0]), $($parts[1]), $($parts[2]), 0"
$vi = [regex]::Replace($vi, "filevers=\([^)]*\)", "filevers=($quad)")
$vi = [regex]::Replace($vi, "prodvers=\([^)]*\)", "prodvers=($quad)")
$vi = [regex]::Replace($vi, "'FileVersion', '[^']*'", "'FileVersion', '$version.0'")
$vi = [regex]::Replace($vi, "'ProductVersion', '[^']*'", "'ProductVersion', '$version.0'")
[System.IO.File]::WriteAllText($viPath, $vi, $utf8)

# app/__init__.py 版本号同步（界面与 API 都读这里）
$initPath = "app/__init__.py"
$init = [System.IO.File]::ReadAllText($initPath, [System.Text.Encoding]::UTF8)
$init = [regex]::Replace($init, '__version__ = "[^"]*"', "__version__ = `"$version`"")
[System.IO.File]::WriteAllText($initPath, $init, $utf8)

# ---- 2. 打包 ----
if (-not $SkipBuild) {
    $args = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "desktop\build.ps1")
    # 默认连 Python 后端一起重打：只重打壳会出现「壳是新的、后端还是旧版」，
    # 表现为左下角版本号不对、聊天记录提示未知接口。
    if ($ShellOnly) { $args += "-OnlyElectron" }
    & $shell @args
    if ($LASTEXITCODE -ne 0) { throw "打包失败，未发布。" }
}

# ---- 3. 校验 latest.yml（保留相对文件名，客户端可自由切换镜像）----
$ymlPath = "release/latest.yml"
$exeName = "ChatSeek-Setup-$version.exe"
$yml = [System.IO.File]::ReadAllText($ymlPath, [System.Text.Encoding]::UTF8)
if ($yml -notmatch [regex]::Escape($exeName)) { throw "latest.yml 与安装包版本不一致：$ymlPath" }
if ($yml -match "(?m)^path:\s*https?://") {
    # 老版本脚本可能写入过绝对镜像地址，这里改回相对路径
    $yml = [regex]::Replace($yml, "(?m)^path:\s*https?://\S*/($([regex]::Escape($exeName)))\s*$", ('path: $1'))
    $yml = [regex]::Replace($yml, "(?m)^(\s*-\s*)url:\s*https?://\S*/($([regex]::Escape($exeName)))\s*$", ('${1}url: $2'))
    [System.IO.File]::WriteAllText($ymlPath, $yml, $utf8)
}

$setup = "release/ChatSeek-Setup-$version.exe"
if (-not (Test-Path $setup)) { throw "找不到安装包 $setup" }
Write-Host ("安装包：{0}  {1} MB" -f $setup, [math]::Round((Get-Item $setup).Length / 1MB, 1))

# ---- 3.5 给 latest.yml 签名（客户端只认签名清单）----
$pubKey = "desktop/electron/src/update-pubkey.json"
$signKey = Join-Path $root "desktop/.signing/ed25519-private.pem"
if (Test-Path $pubKey) {
    if (-not (Test-Path $signKey) -and -not $env:CHATSEEK_SIGN_KEY) {
        throw "缺少更新签名私钥：$signKey`n客户端会拒绝未签名的更新。请从备份恢复，或（仅限首次）运行 node desktop\tools\make-signing-key.mjs"
    }
    & node "desktop\tools\sign-release.mjs" "release"
    if ($LASTEXITCODE -ne 0) { throw "更新清单签名失败，未发布。" }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $setup).Hash
    Write-Host "SHA256：$hash"
    Add-Content -Path "release/SHA256SUMS.txt" -Value "$hash  ChatSeek-Setup-$version.exe" -Encoding ASCII
} else {
    Write-Warning "没有内置公钥：本次发布的更新不会被客户端验签。建议运行 node desktop\tools\make-signing-key.mjs 后重新打包。"
}

# ---- 4. 发布 ----
if (-not $SkipPublish) {
    & $shell -NoProfile -ExecutionPolicy Bypass -File "desktop\publish.ps1" -Repo $Repo
    if ($LASTEXITCODE -ne 0) { throw "发布失败。" }

    Write-Host ""
    Write-Host ">>> 校验国内镜像 $FeedUrl"
    $probe = $null
    foreach ($i in 1..6) {
        try {
            $resp = Invoke-WebRequest "$($FeedUrl)latest.yml" -UseBasicParsing -TimeoutSec 20
            $probe = if ($resp.Content -is [byte[]]) { [System.Text.Encoding]::UTF8.GetString($resp.Content) } else { [string]$resp.Content }
            break
        } catch { Start-Sleep -Seconds 3 }
    }
    if (-not $probe) {
        Write-Warning "镜像暂时取不到 latest.yml（GitHub 已发布，镜像可能有缓存）。"
    } elseif ($probe -notmatch "version:\s*$([regex]::Escape($version))") {
        Write-Warning "镜像上的 latest.yml 还不是 $version（GitHub 已发布，稍后同步）。"
    } else {
        Write-Host "  镜像已同步：version=$version"
    }
}

# ---- 5. 提交版本号并打标签 ----
if (-not $SkipGit) {
    & git rev-parse --is-inside-work-tree *> $null
    if ($LASTEXITCODE -eq 0) {
        $remote = & git remote
        & git add -A
        & git commit -m "chore(release): v$version" | Out-Host
        if ($LASTEXITCODE -eq 0) {
            & git tag -f "v$version"
            if ($remote -contains "origin") {
                & git push origin HEAD
                & git push origin "v$version" --force
            }
        }
    } else {
        Write-Host "（当前目录不是 git 仓库，跳过自动提交）"
    }
}

Write-Host ""
Write-Host "全部完成：v$version"
Write-Host "  Release  : https://github.com/$Repo/releases/tag/v$version"
Write-Host "  国内加速 : $($FeedUrl)latest.yml"
Write-Host "  已装旧版的用户下次启动会自动检测并更新。"

# ---- 6. 清理旧安装包，只保留当前版本 ----
Get-ChildItem "release" -Filter "*Setup-*.exe" -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notlike "*$version*" } |
    Remove-Item -Force -ErrorAction SilentlyContinue
Get-ChildItem "release" -Filter "*Setup-*.blockmap" -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notlike "*$version*" } |
    Remove-Item -Force -ErrorAction SilentlyContinue
Write-Host "  已清理 release 目录中的旧版本安装包"


