# ORCA View（Python 主线）代码签名 + 去 MOTW —— 消除 SmartScreen「Windows 已保护你的电脑」蓝框
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\sign.ps1
#
# 重要说明（务必读）：
#   1. 自签名证书（本脚本默认）只能消除「未知发布者」提示，且仅在「本机已信任该证书」时生效；
#      在【全新电脑】上，自签名证书不在受信任根存储里，SmartScreen 仍会弹蓝框。
#   2. 要在任何新电脑首次运行都不弹蓝框，必须使用【付费的受信任代码签名证书】：
#      - EV（扩展验证）证书：签发后立即获得 SmartScreen 信誉，蓝框直接消失；
#      - OV（组织验证）证书：价格较低，但需要积累下载量后 SmartScreen 才不再警告。
#      设置环境变量 OV_CERT_PFX 与 OV_CERT_PASSWORD 指向真实证书，本脚本会自动优先使用。
#   3. 证书费用与身份核验无法由脚本替代；开源后可申请 SignPath Foundation 免费签名。
param([string]$Exe = "", [string]$SetupExe = "")

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not $Exe)      { $Exe = Join-Path $root "build\ORCA-View.exe" }
if (-not $SetupExe) { $SetupExe = Join-Path $root "build\ORCA-View-*-win64-setup.exe" }

function Find-Signtool {
    $kits = "C:\Program Files (x86)\Windows Kits\10\bin"
    if (Test-Path $kits) {
        $cand = Get-ChildItem $kits -Recurse -Filter "signtool.exe" -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\" } | Sort-Object FullName -Descending
        if ($cand) { return $cand[0].FullName }
    }
    return $null
}

$signtool = Find-Signtool
if (-not $signtool) { throw "未找到 signtool.exe（需安装 Windows SDK）。" }
Write-Host "[sign] signtool = $signtool"

# ---- 选择证书：优先真实证书（OV_CERT_PFX），否则自签名本地兜底 ----
$pfx = $env:OV_CERT_PFX
$certPwd = $env:OV_CERT_PASSWORD

if (-not $pfx -or -not $certPwd) {
    $certDir = Join-Path $env:LOCALAPPDATA "OrcaView"
    $pfx = Join-Path $certDir "codesign.pfx"
    $certPwd = "OrcaView-Local-Sign-2026"
    New-Item -ItemType Directory -Force -Path $certDir | Out-Null
    if (-not (Test-Path $pfx)) {
        Write-Host "[sign] 生成自签名证书（本地兜底，非公开签名）…"
        $thumb = New-SelfSignedCertificate -Type CodeSigningCert `
            -Subject "CN=ORCA View" -CertStoreLocation Cert:\CurrentUser\My `
            -NotAfter (Get-Date).AddYears(5) | Select-Object -ExpandProperty Thumbprint
        $cert = Get-ChildItem Cert:\CurrentUser\My\$thumb
        $ssPwd = ConvertTo-SecureString -String $certPwd -Force -AsPlainText
        Export-PfxCertificate -Cert $cert -FilePath $pfx -Password $ssPwd | Out-Null
        Write-Host "[sign] 自签名证书已生成：$pfx"
    } else {
        Write-Host "[sign] 复用本地自签名证书：$pfx"
    }
} else {
    Write-Host "[sign] 使用真实代码签名证书：$pfx"
}

$ssPwd = ConvertTo-SecureString -String $certPwd -Force -AsPlainText

# ---- 签名目标 ----
$targets = @()
if (Test-Path $Exe) { $targets += $Exe }
foreach ($p in (Get-ChildItem $SetupExe -ErrorAction SilentlyContinue)) { $targets += $p.FullName }
if ($targets.Count -eq 0) { throw "未找到待签名文件（先运行 build.ps1 / build_installer.ps1）。" }

foreach ($t in $targets) {
    Write-Host "[sign] 签名：$t"
    & $signtool sign /fd SHA256 /f $pfx /p $certPwd /tr http://timestamp.digicert.com /td SHA256 /v $t
    if ($LASTEXITCODE -ne 0) { throw "signtool 签名失败：$t" }
    # 去除下载标记（Mark-of-the-Web），避免「从网络下载」触发的额外警告
    Remove-Item -Path "$t`:Zone.Identifier" -Force -ErrorAction SilentlyContinue
    Write-Host "[sign] 已去除 Mark-of-the-Web"
}

Write-Host "[sign] 完成。"
Write-Host "[sign] 提醒：自签名仅在本地可信；公开分发消除 SmartScreen 需 EV/OV 真实证书。"
