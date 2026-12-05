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

$setup = "release/WeSeek-Setup-$version.exe"
$latest = "release/latest.yml"
if (-not (Test-Path $setup)) { throw "找不到安装包：$setup（先运行 desktop\build.ps1）" }
if (-not (Test-Path $latest)) { throw "找不到更新清单：$latest（electron-builder 会生成）" }

$files = @($setup, $latest)
$blockmap = "$setup.blockmap"
if (Test-Path $blockmap) { $files += $blockmap }

if (-not $Notes) {
    $Notes = @"
WeSeek v$version

- 聊天记录：只读查看单聊/群聊，显示昵称、时间、文本与图片/文件等消息类型
- 图片：自动派生密钥解密，支持 wxgf 转码，OCR 文字可检索
- 数据后台：账号 / 反馈 / 匿名统计 + 管理员数据面板
- 修复：升级后误连旧版后端，导致左下角版本号不对、聊天记录提示未知接口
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
    & gh release create $tag @files --repo $Repo --title "WeSeek $version" --notes $Notes @extra
}
$code = $LASTEXITCODE
$ErrorActionPreference = $prevEap
if ($code -ne 0) { throw "发布失败（gh 退出码 $code）" }

Write-Host ""
Write-Host "已发布 ${tag}：https://github.com/$Repo/releases/tag/$tag"
