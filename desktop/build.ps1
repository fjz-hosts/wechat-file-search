# 打包：PyInstaller 后端 + electron-builder 安装包
# 用法（项目根目录）：powershell -ExecutionPolicy Bypass -File desktop\build.ps1
#   -OnlyElectron  只重打 Electron 壳（后端已存在时）
#   -SkipBackend   同 -OnlyElectron
param(
    [switch]$OnlyElectron,
    [switch]$SkipBackend
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
Set-Location $root

Write-Host "=============================================="
Write-Host " ChatSeek · 构建"
Write-Host "=============================================="

if (-not ($OnlyElectron -or $SkipBackend)) {
    Write-Host ">>> [1/2] 打包后端（PyInstaller）..."
    if (Test-Path "dist\ChatSeek") { Remove-Item "dist\ChatSeek" -Recurse -Force }
    & py -m PyInstaller "wechatsearch.spec" --noconfirm --clean
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }
    if (-not (Test-Path "dist\ChatSeek\ChatSeek.exe")) { throw "没有生成 dist\ChatSeek\ChatSeek.exe" }
    Write-Host "  后端完成：dist\ChatSeek"
} else {
    Write-Host ">>> [1/2] 跳过后端打包"
}

Write-Host ">>> [2/2] 打包桌面安装包（electron-builder）..."
Push-Location "desktop\electron"
try {
    & npx electron-builder --win nsis --x64 --publish never "--config.electronDist=node_modules/electron/dist"
    if ($LASTEXITCODE -ne 0) { throw "electron-builder 打包失败" }
} finally {
    Pop-Location
}

$pkg = Get-Content "desktop\electron\package.json" -Raw | ConvertFrom-Json
$setup = "release\ChatSeek-Setup-$($pkg.version).exe"
if (-not (Test-Path $setup)) { throw "没有生成安装包：$setup" }
Write-Host ""
Write-Host "构建完成：$setup（$([math]::Round((Get-Item $setup).Length / 1MB, 1)) MB）"
