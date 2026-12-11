# ORCA View — one-shot verification (architecture check + full unit test suite).
# Usage (Windows PowerShell 5.1, repo root):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1 -SkipNative   # headless only
# Offscreen suites run with QT_QPA_PLATFORM=offscreen; src/app suites need a real desktop OpenGL context.

param(
    [string]$Python = "python",
    [switch]$SkipNative
)

# PowerShell 5.1 会把原生程序写入 stderr 的行当成 NativeCommandError；在 Stop 模式下
# 这会中断脚本并让 $LASTEXITCODE 失真（Qt 字体告警就曾导致“全部 OK 却 FAILED”）。
# 因此改用 Continue：是否失败只以各组的 $LASTEXITCODE 为准。
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$src = Join-Path $root "src"
$venvSite = Join-Path $root ".venv\Lib\site-packages"
$env:PYTHONPATH = if (Test-Path $venvSite) { "$src;$venvSite" } else { $src }
$failed = @()

& $Python tools\check_arch.py
if ($LASTEXITCODE -ne 0) { $failed += "check_arch" }

$env:QT_QPA_PLATFORM = "offscreen"
foreach ($pkg in @("core", "display", "file_output", "parsing")) {
    Write-Host "== unittest src/$pkg (offscreen) =="
    & $Python -m unittest discover -s (Join-Path $src $pkg) -t $src -p "test_*.py"
    if ($LASTEXITCODE -ne 0) { $failed += "src/$pkg" }
}
# modules/ is a namespace directory (no __init__.py): discover each independent feature module separately
Get-ChildItem (Join-Path $src "modules") -Directory | Where-Object { $_.Name -ne "__pycache__" } | ForEach-Object {
    if (Get-ChildItem $_.FullName -Filter "test_*.py" -File) {
        Write-Host "== unittest src/modules/$($_.Name) (offscreen) =="
        & $Python -m unittest discover -s $_.FullName -t $src -p "test_*.py"
        if ($LASTEXITCODE -ne 0) { $failed += "src/modules/$($_.Name)" }
    }
}
Write-Host "== unittest tools (offscreen) =="
& $Python -m unittest discover -s (Join-Path $root "tools") -t (Join-Path $root "tools") -p "test_*.py"
if ($LASTEXITCODE -ne 0) { $failed += "tools" }
Write-Host "== unittest tools/release (offscreen) =="
& $Python -m unittest discover -s (Join-Path $root "tools\release") -t (Join-Path $root "tools\release") -p "test_*.py"
if ($LASTEXITCODE -ne 0) { $failed += "tools/release" }
Remove-Item Env:QT_QPA_PLATFORM -ErrorAction SilentlyContinue

if (-not $SkipNative) {
    Write-Host "== unittest src/app (native OpenGL) =="
    & $Python -m unittest discover -s (Join-Path $src "app") -t $src -p "test_*.py"
    if ($LASTEXITCODE -ne 0) { $failed += "src/app" }
}

if ($failed.Count -gt 0) {
    Write-Host ("FAILED: " + ($failed -join ", "))
    exit 1
}
Write-Host "ALL CHECKS PASSED"
