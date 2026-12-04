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

$setup = "release/wechat-file-search-Setup-$version.exe"
$latest = "release/latest.yml"
if (-not (Test-Path $setup)) { throw "找不到安装包：$setup（先运行 desktop\build.ps1）" }
if (-not (Test-Path $latest)) { throw "找不到更新清单：$latest（electron-builder 会生成）" }

$files = @($setup, $latest)
$blockmap = "$setup.blockmap"
if (Test-Path $blockmap) { $files += $blockmap }

if (-not $Notes) {
    $Notes = @"
微信附件检索 v$version

- 一期：文件索引底座（自动探测 / 扫描 / 中文全文检索 / 重复文件 / 导出）
- 安装后程序会在启动时自动检查更新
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
    & gh release create $tag @files --repo $Repo --title "微信附件检索 $version" --notes $Notes @extra
}
$code = $LASTEXITCODE
$ErrorActionPreference = $prevEap
if ($code -ne 0) { throw "发布失败（gh 退出码 $code）" }

Write-Host ""
Write-Host "已发布 ${tag}：https://github.com/$Repo/releases/tag/$tag"
