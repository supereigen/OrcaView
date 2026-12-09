# ORCA View（Python 主线）安装包「壳」编译脚本
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
# 前置：已完成 build.ps1 打包（build\ORCA-View.exe + build\_internal\），并已安装 Inno Setup 6（ISCC.exe）。
# 输出：build\ORCA-View-<版本>-win64-setup.exe

$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# 1. 读取版本单一真源
$verFile = Join-Path $PSScriptRoot "..\VERSION"
if (-not (Test-Path $verFile)) { throw "未找到 VERSION" }
$AppVersion = (Get-Content $verFile -Raw).Trim()

# 2. 确认便携版已打包
$portableExe = Join-Path $PSScriptRoot "..\build\ORCA-View.exe"
if (-not (Test-Path $portableExe)) {
    throw "未找到 build\ORCA-View.exe，请先运行 build.ps1 完成 --onedir 打包。"
}

# 3. 定位 Inno Setup 编译器
$isccCandidates = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "D:\Apps\Inno Setup 6\ISCC.exe"
)
$iscc = $isccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    throw "未找到 ISCC.exe（Inno Setup 6）。请安装 Inno Setup 6，或把其安装目录加入 PATH 后重试。"
}

# 4. 编译安装包
Write-Host "== 编译安装包 ORCA-View $AppVersion（便携目录 → 可安装形态）=="
& $iscc "/DAppVersion=$AppVersion" (Join-Path $PSScriptRoot "orca-view-python.iss")
if ($LASTEXITCODE -ne 0) {
    throw "ISCC 编译失败（exit $LASTEXITCODE）。"
}

$out = Join-Path $PSScriptRoot "..\build\ORCA-View-$AppVersion-win64-setup.exe"
if (Test-Path $out) {
    $sz = (Get-Item $out).Length
    Write-Host ("OK：{0}  {1:N1} MB" -f $out, ($sz / 1MB))
} else {
    throw "编译完成但未在预期路径找到安装包：$out"
}
