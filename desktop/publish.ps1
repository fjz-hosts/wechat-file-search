# 把安装包发布到 GitHub Releases（自动更新靠它）
# 前置：安装 GitHub CLI 并登录一次（gh auth login）
# 用法：powershell -ExecutionPolicy Bypass -File desktop\publish.ps1 -Repo fjz-hosts/wechat-file-search
param(
    [string]$Repo = "fjz-hosts/wechat-file-search",
    [string]$Notes = "",
    [switch]$Draft
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

$pkg = Get-Content "desktop\electron\package.json" -Raw | ConvertFrom-Json
$version = $pkg.version
$tag = "v$version"

$gh = Get-Command gh -ErrorAction SilentlyContinue
if (-not $gh) { throw "未找到 gh。请先安装 GitHub CLI 并执行 gh auth login。" }

$setup = "release/ChatSeek-Setup-$version.exe"
$latest = "release/latest.yml"
if (-not (Test-Path $setup)) { throw "找不到安装包：$setup（先运行 desktop\build.ps1）" }
if (-not (Test-Path $latest)) { throw "找不到更新清单：$latest（electron-builder 会生成）" }

$files = @($setup, $latest)
$blockmap = "$setup.blockmap"
if (Test-Path $blockmap) { $files += $blockmap }
$sig = "$latest.sig"
if (Test-Path $sig) { $files += $sig }

if (-not $Notes) {
    # 优先用应用内更新日志生成发布说明，避免每个版本都贴同一段旧文案
    $clPath = "app/changelog.json"
    if (Test-Path $clPath) {
        $cl = Get-Content $clPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $entry = $cl.versions | Where-Object { $_.version -eq $version } | Select-Object -First 1
        if ($entry) {
            $lines = @("ChatSeek v$version", "", "**$($entry.title)**", "")
            foreach ($item in $entry.items) { $lines += "- $item" }
            $Notes = ($lines -join "`n")
        }
    }
}
if (-not $Notes) {
    $Notes = @"
ChatSeek v$version

- 更名 ChatSeek：微信 + QQ 双平台，同一套本地索引与检索
- QQ 附件：图片、视频、语音、文档、压缩包；QQ 图片直接预览与 OCR
- QQ 聊天记录：只读解密本机 nt_msg.db；设置里可一键自动提取密钥
- 更新器：静默下载、应用内圆环进度、每次启动检查更新
- 修复：升级后误连旧版后端、QQ 视频封面路径、PNG 解密等问题
"@
}

$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
& gh release view $tag --repo $Repo *> $null
$releaseExists = ($LASTEXITCODE -eq 0)
if ($releaseExists) {
    Write-Host "发布已存在，追加/覆盖资源：$tag"
    & gh release upload $tag @files --repo $Repo --clobber
} else {
    $extra = @()
    if ($Draft) { $extra += "--draft" }
    & gh release create $tag @files --repo $Repo --title "ChatSeek $version" --notes $Notes @extra
}
$code = $LASTEXITCODE
$ErrorActionPreference = $prevEap
if ($code -ne 0) { throw "发布失败（gh 退出码 $code）" }

Write-Host ""
Write-Host "已发布 ${tag}：https://github.com/$Repo/releases/tag/$tag"
