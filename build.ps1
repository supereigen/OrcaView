# ORCA View packaging script. Run after every release (Windows PowerShell 5.1):
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
# src-layout：全部 Python 源码包位于 src\（PyInstaller pathex = src），VERSION / assets 位于仓库根。
# D-11（2026-11-25 老板拍板）：默认构建 --onedir 免解压目录版（秒开、免临时解压）；
# 双模发版产物规范：
#   1. PyInstaller 与原生 SFX 启动器中间编译缓存统一置于临时目录 _tmp_pyi_work，完成后自动删除，绝不污染 build/。
#   2. build\ 根目录仅存放唯一可运行免解压版本（build\ORCA-View.exe + build\_internal\，Medium 完整性），
#      不再在 dist\ORCA-View\ 保留冗余拷贝，亦不嵌套多版本子目录。
#   3. releases\ 输出两种发版包（已加入 .gitignore，不入库）：
#        - releases\ORCA-View-v<VERSION>-win64-portable.zip  便携免安装压缩包（含 ORCA-View.exe + _internal\ + 必读-README.txt + LICENSE + THIRD_PARTY_NOTICES.md）
#        - releases\ORCA-View-v<VERSION>-win64-setup.exe     单文件自解压安装程序（启动交互式安装向导）
#   4. 版本号单一真源为根目录 VERSION，自动注入应用运行期与 Windows EXE 资源元数据。

param(
    [string]$Python = "",
    [switch]$Onefile,
    [switch]$SkipRelease,
    [switch]$NoSingle,
    [switch]$NoZip
)

Set-Location $PSScriptRoot

# Heavy packages that ORCA View does NOT need (PyInstaller otherwise bundles the
# whole ML/data-science/system site-packages stack, bloating the bundle).
$excludes = @(
  'torch', 'torchvision', 'torchaudio', 'torchgen', 'triton',
  'cv2', 'llvmlite', 'numba',
  'onnxruntime', 'onnx',
  'scipy', 'sklearn', 'skimage',
  'pandas',
  'matplotlib',
  'PIL', 'Pillow',
  'lxml', 'cryptography', 'paramiko', 'bcrypt', 'nacl', 'yaml', 'google',
  'networkx', 'sympy', 'imageio', 'tifffile',
  'pytest', 'setuptools', 'pkg_resources',
  'tkinter', '_tkinter',
  'urllib3', 'requests', 'certifi', 'charset_normalizer', 'idna',
  # System/user site-packages accidentally visible via include-system-site-packages
  'pythonnet', 'clr_loader',
  'win32com', 'win32api', 'win32con', 'win32gui', 'win32ui',
  'pywintypes', 'pythoncom', 'pythonwin',
  'psutil', 'pyreadline3',
  # Unused stdlib native DLLs (0 production imports; hashlib.md5/sha1 use builtin C modules)
  'sqlite3', '_sqlite3', 'ssl', '_ssl', '_hashlib',
  # Unused PySide6 modules (QtOpenGL/QtTest shimmed for vispy _pyside6 in src/app/launcher.py; keep Qt6OpenGL.dll for Qt6OpenGLWidgets)
  'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuickWidgets',
  'PySide6.QtPdf', 'PySide6.QtNetwork',
  'PySide6.QtVirtualKeyboard', 'PySide6.QtMultimedia', 'PySide6.QtSql',
  'PySide6.QtOpenGL', 'PySide6.QtTest',
  # RDKit completely replaced by baked 89-fragment catalog + native ov_ff.dll + pure-Python Gasteiger/AddHs/Chirality (-30.8 MB)
  'rdkit'
)

$hiddenImports = @(
  'vendor.orcaview.ff_native',
  'vendor.orcaview.iso_native',
  'vispy.app.backends._pyside6',
  'vispy.geometry.isosurface',
  'modules.orbital_viewer.viewer',
  'modules.orbital_viewer.levels_widget',
  'modules.orbital_viewer.surface',
  'modules.orbital_viewer.cache',
  'modules.orbital_viewer.basis',
  'modules.orbital_viewer.molden',
  'modules.vibration_viewer.panel',
  'modules.vibration_viewer.model',
  'modules.vibration_viewer.thermo',
  'modules.vibration_viewer.thermo_dialog',
  'modules.density_viewer.viewer',
  'modules.density_viewer.cube',
  'modules.job_runner.ui',
  'modules.job_runner.charts',
  'modules.job_runner.parser',
  'modules.job_runner.runner',
  'modules.job_submit.builder',
  'modules.job_submit.data',
  'modules.job_submit.dialog',
  'modules.job_submit.subdialogs',
  'modules.job_submit.templates',
  'modules.job_submit.memory',
  'modules.job_submit.orca_keywords_help',
  'modules.spectrum_viewer.window',
  'modules.spectrum_viewer.plot',
  'modules.optviewer.ui',
  'modules.optviewer.parse',
  'modules.optviewer.plot',
  'modules.structure_viewer.surfaces',
  'modules.structure_viewer.viewer',
  'modules.structure_viewer.geometry',
  'modules.structure_viewer.io',
  'modules.structure_viewer.model',
  'modules.structure_viewer.panel',
  'PySide6.QtSvg',
  'core.ui_tokens',
  'core.atom_groups',
  'core.table_colors',
  'core.orca_scheduler',
  'core.logs',
  'core.procfs',
  'core.textio',
  'core.updater',
  'core.i18n_modules',
  'modules.structure_editor.viewer',
  'modules.structure_editor.dialogs',
  'modules.structure_editor.builder',
  'modules.structure_editor.icons',
  'modules.structure_editor.measure_panel',
  'modules.structure_editor.atom_groups',
  'modules.structure_editor.element_picker',
  'modules.structure_editor.fragment_attach',
  'modules.structure_editor.fragment_icons',
  'modules.structure_editor.fragment_library',
  'modules.structure_editor.fragment_picker',
  'modules.structure_editor.vsepr_math',
  'modules.structure_editor.mol2d',
  'modules.structure_editor.properties',
  'modules.structure_editor.chemistry',
  'modules.structure_editor.modeling_ops',
  'modules.structure_editor.smiles_3d',
  'modules.structure_editor.export',
  'modules.structure_editor.forcefield',
  'modules.structure_editor.geometry',
  'modules.structure_editor.gimbal',
  'modules.structure_editor.gimbal_math',
  'modules.structure_editor.triad_overlay',
  'modules.structure_editor.triad_popover',
  'modules.structure_editor.io',
  'modules.structure_editor.model',
  'modules.structure_editor.ring_library',
  'modules.structure_editor.structure2d',
  'modules.results_table.window',
  'modules.charge_analysis',
  'modules.molecule_info',
  'modules.symmetry_analyzer',
  'modules.symmetry_analyzer.constraint',
  'modules.surface_viewer',
  'modules.compute_details',
  'modules.forcefield_optimizer',
  'modules.thermochemistry',
  'modules.process_manager',
  'modules.job_scheduler',
  'modules.md_viewer',
  'modules.em_properties',
  'modules.batch_processor',
  'modules.input_viewer',
  'parsing',
  'parsing.orca_out',
  'parsing.orca_extras',
  'parsing.formats',
  'parsing.structure_formats',
  'parsing.composite',
  'parsing.shards',
  'parsing.thermochemistry',
  'parsing.versions',
  'display',
  'display.axes_overlay',
  'display.canvas_hud',
  'display.icons',
  'display.plot2d',
  'display.frame_strip',
  'display.help_dialog',
  'display.progress_overlay',
  'display.left_toolbar',
  'display.pick_banner',
  'display.results_drawer',
  'display.right_panel',
  'display.settings_dialog',
  'display.ui_kit',
  'display.viewport3d',
  'display.workspace_docks',
  'file_output',
  'app.main',
  'app.setup_wizard',
  'app.splash',
  'app.theme',
  'app.dialogs',
  'app.analysis_mixin',
  'app.v2_bridge_mixin',
  'vendor.orcaview.bonds',
  'vendor.orcaview.camera',
  'vendor.orcaview.colormap',
  'vendor.orcaview.colorbar',
  'vendor.orcaview.grid',
  'vendor.orcaview.isosurface',
  'vendor.orcaview.molecule',
  'vendor.orcaview.lighting',
  'vendor.orcaview.svg_export'
)

function Find-VcVars64 {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio\Installer\vswhere.exe"
    if (Test-Path $vswhere) {
        $inst = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath 2>$null
        if ($inst) {
            $cand = Join-Path $inst "VC\Auxiliary\Build\vcvars64.bat"
            if (Test-Path $cand) { return $cand }
        }
    }
    foreach ($base in @(
        "C:\Program Files\Microsoft Visual Studio\2022",
        "C:\Program Files (x86)\Microsoft Visual Studio\2022"
    )) {
        if (Test-Path $base) {
            $hit = Get-ChildItem -Path $base -Recurse -Filter "vcvars64.bat" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    return $null
}

Write-Host "== building ORCA-View (--onedir unpacked + dual portable/single-EXE releases) =="

$isOnedir = -not $Onefile
$wantSingleSfx = $isOnedir -and (-not $SkipRelease) -and (-not $NoSingle)
$wantPortableZip = $isOnedir -and (-not $SkipRelease) -and (-not $NoZip)
$appName = "ORCA-View"
$workDir = Join-Path $PSScriptRoot ("_tmp_pyi_work_" + $PID)
$exe = if ($isOnedir) { "dist\$appName\ORCA-View.exe" } else { "dist\ORCA-View.exe" }
$package = if ($isOnedir) { "dist\$appName" } else { $exe }

# 读取单一真源 VERSION
$verFile = Join-Path $PSScriptRoot "VERSION"
$verStr = if (Test-Path $verFile) { (Get-Content $verFile -Raw).Trim() } else { "0.0.0" }
$parts = $verStr -split '\.'
$v0 = if ($parts.Count -ge 1 -and $parts[0] -match '^\d+$') { [int]$parts[0] } else { 0 }
$v1 = if ($parts.Count -ge 2 -and $parts[1] -match '^\d+$') { [int]$parts[1] } else { 0 }
$v2 = if ($parts.Count -ge 3 -and $parts[2] -match '^\d+$') { [int]$parts[2] } else { 0 }
$v3 = if ($parts.Count -ge 4 -and $parts[3] -match '^\d+$') { [int]$parts[3] } else { 0 }

$releasesDir = Join-Path $PSScriptRoot "releases"
$portableZipOut = Join-Path $releasesDir "ORCA-View-v$verStr-win64-portable.zip"
$singleExeOut = Join-Path $releasesDir "ORCA-View-v$verStr-win64-setup.exe"

# 清理可能残留的旧临时工作目录与 dist/ 中过期的多版本目录/单文件 exe
if (Test-Path $workDir) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $workDir
}
if ($isOnedir -and (Test-Path "dist")) {
    Get-ChildItem -Path "dist" -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -like "ORCA-View-*" -or $_.Name -eq "ORCA-View.exe"
    } | ForEach-Object {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $_.FullName
    }
}

# 若目标 exe 正在运行则报错提醒先关闭（避免生成多个子级版本目录）
$targetCheckExe = if ($isOnedir) { "build\ORCA-View.exe" } else { $exe }
foreach ($cand in @($exe, $targetCheckExe)) {
    if (Test-Path $cand) {
        try {
            [System.IO.File]::OpenWrite($cand).Close()
        } catch {
            throw "目标 $cand 正在运行，请先关闭 ORCA-View.exe 后再重新打包。"
        }
    }
}

# 优先用显式传入的 Python，其次项目 venv（本机 PATH 里的 python 可能不是开发环境）
$py = if ($Python) { $Python } elseif (Test-Path ".venv\Scripts\python.exe") { ".venv\Scripts\python.exe" } else { "python" }
$pythonPath = (Get-Command $py -ErrorAction Stop).Source
$previousPath = $env:Path
$buildPath = @(
  (Split-Path -Parent $pythonPath),
  (Join-Path $env:SystemRoot "System32"),
  $env:SystemRoot
)

$icoPath = Join-Path $PSScriptRoot "assets\orca_view.ico"
$hasIcon = Test-Path $icoPath
$buildLog = Join-Path $workDir "build-ORCA-View.log"
New-Item -ItemType Directory -Force -Path $workDir | Out-Null

# 动态生成 Windows EXE 版本资源文件（PyInstaller）
$genVerInfo = Join-Path $workDir "version_info.txt"
$verContent = @"
# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=($v0, $v1, $v2, $v3),
    prodvers=($v0, $v1, $v2, $v3),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'ORCA View Open Source Contributors'),
          StringStruct('FileDescription', 'ORCA View - Quantum Chemistry Visualizer'),
          StringStruct('FileVersion', '$v0.$v1.$v2.$v3'),
          StringStruct('InternalName', 'ORCA-View'),
          StringStruct('LegalCopyright', 'Copyright (c) 2026 ORCA View Contributors. MIT License.'),
          StringStruct('OriginalFilename', 'ORCA-View.exe'),
          StringStruct('ProductName', 'ORCA View'),
          StringStruct('ProductVersion', '$verStr'),
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@
Set-Content -Path $genVerInfo -Value $verContent -Encoding UTF8

$finalExe = $exe
$builtZip = $null
$builtSingle = $null

try {
    $env:Path = $buildPath -join [IO.Path]::PathSeparator

    if ($isOnedir) {
        # 通过 JSON 数据传递全部路径，避免检出目录含单引号或非 ASCII 字符时破坏 .spec 语法
        $specPath = Join-Path $workDir "ORCA-View.spec"
        $cfgPath = Join-Path $workDir "build_cfg.json"
        @{
            root = $PSScriptRoot
            app_name = $appName
            version_info = $genVerInfo
            icon = if ($hasIcon) { $icoPath } else { $null }
            want_sfx_app = [bool]$wantSingleSfx
            hiddenimports = $hiddenImports
            excludes = $excludes
        } | ConvertTo-Json -Depth 4 | Set-Content -Path $cfgPath -Encoding UTF8

        $specBody = @'
# -*- mode: python ; coding: utf-8 -*-
import json
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

cfg = json.loads((Path(SPECPATH) / "build_cfg.json").read_text(encoding="utf-8-sig"))
root = Path(cfg["root"])
src = root / "src"

datas = [
    (str(root / "VERSION"), "."),
    # 许可证与第三方声明随包分发（LGPL / BSD 等要求附带许可文本）
    (str(root / "LICENSE"), "."),
    (str(root / "THIRD_PARTY_NOTICES.md"), "."),
    (str(root / "licenses"), "licenses"),
    (str(root / "assets" / "orca_view.png"), "assets"),
    (str(root / "assets" / "toolbar"), "assets/toolbar"),
    (str(root / "assets" / "orca_view.ico"), "assets"),
    (str(src / "modules" / "structure_editor" / "ring_catalog_baked.json"), r"modules\structure_editor"),
    (str(src / "modules" / "structure_editor" / "fragment_previews_baked.json"), r"modules\structure_editor"),
]
datas += collect_data_files("vispy")

binaries = [
    (str(src / "vendor" / "orcaview" / "forcefield" / "ov_ff.dll"), r"vendor\orcaview\forcefield"),
    (str(src / "vendor" / "orcaview" / "iso_native" / "ov_iso.dll"), r"vendor\orcaview\iso_native"),
    (str(src / "vendor" / "orcaview" / "ray_native" / "ov_ray.dll"), r"vendor\orcaview\ray_native"),
]

a = Analysis(
    [str(src / "app" / "launcher.py")],
    pathex=[str(src)],
    binaries=binaries,
    datas=datas,
    hiddenimports=cfg["hiddenimports"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=cfg["excludes"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=cfg["app_name"],
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    version=cfg["version_info"],
    icon=cfg["icon"],
    contents_directory="_internal",
)

if cfg["want_sfx_app"]:
    exe_sfx_app = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="ORCA-View-app",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        version=cfg["version_info"],
        icon=cfg["icon"],
        contents_directory=".",
    )

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=["Qt6*.dll", "pyside6*.dll", "shiboken6*.dll", "python3*.dll", "vcruntime*.dll",
                 "msvcp*.dll", "ucrtbase.dll", "ov_ff.dll", "ov_iso.dll", "ov_ray.dll", "libscipy_openblas*.dll",
                 "libfreetype.dll", "*.pyd"],
    name=cfg["app_name"],
)
'@
        Set-Content -Path $specPath -Value $specBody -Encoding UTF8
        & $pythonPath -m PyInstaller --noconfirm --clean `
            --workpath "$workDir" `
            --distpath "dist" `
            "$specPath" *> $buildLog
        $buildExit = $LASTEXITCODE
    } else {
        $extraMeta = @("--version-file", $genVerInfo)
        if ($hasIcon) { $extraMeta += @("--icon", $icoPath) }
        $exArgs = @()
        foreach ($e in $excludes) { $exArgs += '--exclude-module'; $exArgs += $e }
        $hiArgs = @()
        foreach ($h in $hiddenImports) { $hiArgs += '--hidden-import'; $hiArgs += $h }
        & $pythonPath -m PyInstaller --noconfirm --clean --onefile --windowed `
          --name "$appName" `
          --workpath "$workDir" `
          --specpath "$workDir" `
          @extraMeta `
          --paths src `
          --collect-data vispy `
          --add-data "$(Join-Path $PSScriptRoot 'VERSION');." `
          --add-data "$(Join-Path $PSScriptRoot 'LICENSE');." `
          --add-data "$(Join-Path $PSScriptRoot 'THIRD_PARTY_NOTICES.md');." `
          --add-data "$(Join-Path $PSScriptRoot 'licenses');licenses" `
          --add-data "$(Join-Path $PSScriptRoot 'assets\orca_view.png');assets" `
          --add-data "$(Join-Path $PSScriptRoot 'assets\toolbar');assets/toolbar" `
          --add-data "$(Join-Path $PSScriptRoot 'assets\orca_view.ico');assets" `
          --add-data "$(Join-Path $PSScriptRoot 'src\modules\structure_editor\ring_catalog_baked.json');modules\structure_editor" `
          --add-data "$(Join-Path $PSScriptRoot 'src\modules\structure_editor\fragment_previews_baked.json');modules\structure_editor" `
          --add-binary "$(Join-Path $PSScriptRoot 'src\vendor\orcaview\forcefield\ov_ff.dll');vendor\orcaview\forcefield" `
          --add-binary "$(Join-Path $PSScriptRoot 'src\vendor\orcaview\iso_native\ov_iso.dll');vendor\orcaview\iso_native" `
          --add-binary "$(Join-Path $PSScriptRoot 'src\vendor\orcaview\ray_native\ov_ray.dll');vendor\orcaview\ray_native" `
          @hiArgs `
          @exArgs `
          src/app/launcher.py *> $buildLog
        $buildExit = $LASTEXITCODE
    }

    if ($buildExit -ne 0) {
        Write-Host "FAILED (exit $buildExit). Tail of build log:"
        Get-Content $buildLog -Tail 35
        exit $buildExit
    }

    if ($isOnedir) {
        # 第一级零风险后置裁剪：移除 PySide6 hook 隐式带入的未用 QML/Quick/PDF/Network/TLS/冷门图像插件与非中文翻译
        # .NET resolves relative paths against the caller's process directory,
        # which can differ from the PowerShell location in isolated builds.
        $internalDir = Join-Path (Join-Path $PSScriptRoot $package) "_internal"
        $iconRoot = Join-Path $internalDir "assets\toolbar"
        foreach ($svg in Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot "assets\toolbar") -Filter "*.svg" -File) {
            if (-not (Test-Path -LiteralPath (Join-Path $iconRoot $svg.Name) -PathType Leaf)) {
                throw "Missing toolbar artwork: $($svg.Name)"
            }
        }
        [IO.File]::WriteAllText((Join-Path $internalDir "BUILD_ID"), [DateTime]::UtcNow.Ticks.ToString(), [Text.Encoding]::ASCII)
        $qtDir = Join-Path $internalDir "PySide6"
        if (Test-Path $qtDir) {
            $pruneRel = @(
                "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlMeta.dll",
                "Qt6QmlWorkerScript.dll", "Qt6VirtualKeyboard.dll",
                "Qt6Pdf.dll", "Qt6Network.dll", "QtNetwork.pyd",
                "QtOpenGL.pyd", "QtTest.pyd", "Qt6Test.dll",
                "plugins\platforminputcontexts\qtvirtualkeyboardplugin.dll",
                "plugins\imageformats\qpdf.dll", "plugins\imageformats\qwebp.dll",
                "plugins\imageformats\qicns.dll",
                "plugins\imageformats\qgif.dll", "plugins\imageformats\qtga.dll",
                "plugins\imageformats\qwbmp.dll",
                "plugins\platforms\qdirect2d.dll", "plugins\platforms\qminimal.dll",
                "plugins\tls", "plugins\networkinformation", "plugins\generic"
            )
            foreach ($rel in $pruneRel) {
                $tp = Join-Path $qtDir $rel
                if (Test-Path $tp) {
                    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $tp
                }
            }
            $trDir = Join-Path $qtDir "translations"
            if (Test-Path $trDir) {
                Get-ChildItem -Path $trDir -File -ErrorAction SilentlyContinue | Where-Object {
                    $_.Name -ne "qtbase_zh_CN.qm"
                } | Remove-Item -Force -ErrorAction SilentlyContinue
            }
        }
        foreach ($deadDll in @("libcrypto-3.dll", "libssl-3.dll", "sqlite3.dll")) {
            $dp = Join-Path $internalDir $deadDll
            if (Test-Path $dp) {
                Remove-Item -Force -ErrorAction SilentlyContinue $dp
            }
        }
        foreach ($deadDir in @("pywin32_system32", "win32")) {
            $dd = Join-Path $internalDir $deadDir
            if (Test-Path $dd) {
                Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $dd
            }
        }
        # 去重 PyInstaller 与 delvewheel 重复拷贝的 numpy.libs DLL（保留 numpy.libs/，删 _internal/ 根重复副本）
        $npLibsDir = Join-Path $internalDir "numpy.libs"
        if (Test-Path $npLibsDir) {
            Get-ChildItem -Path $npLibsDir -Filter "*.dll" -File -ErrorAction SilentlyContinue | ForEach-Object {
                $rootDup = Join-Path $internalDir $_.Name
                if ((Test-Path $rootDup) -and ((Get-Item $rootDup).Length -eq $_.Length)) {
                    Remove-Item -Force -ErrorAction SilentlyContinue $rootDup
                }
            }
        }

        # 同卷原子切换至 build\ 根目录（先保留旧 build._prev，完整就位校验通过后再删旧版，杜绝半截产物）
        $buildOut = Join-Path $PSScriptRoot "build"
        $buildPrev = Join-Path $PSScriptRoot ("_tmp_build_prev_" + $PID)
        $srcPkg = (Resolve-Path $package).Path
        $hadPrev = $false
        if (Test-Path $buildPrev) {
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $buildPrev
        }
        if (Test-Path $buildOut) {
            try {
                Move-Item -LiteralPath $buildOut -Destination $buildPrev -ErrorAction Stop
                $hadPrev = $true
            } catch {
                # 若 build 目录本身正被资源管理器打开，退回原目录内清空并移入
                Get-ChildItem -LiteralPath $buildOut -Force | Remove-Item -Recurse -Force -ErrorAction Stop
            }
        }
        try {
            if (Test-Path $buildOut) {
                Get-ChildItem -LiteralPath $srcPkg -Force | ForEach-Object {
                    Move-Item -LiteralPath $_.FullName -Destination $buildOut -ErrorAction Stop
                }
                Remove-Item -LiteralPath $srcPkg -Force -ErrorAction SilentlyContinue
            } else {
                Move-Item -LiteralPath $srcPkg -Destination $buildOut -ErrorAction Stop
            }
            if (-not (Test-Path (Join-Path $buildOut "ORCA-View.exe")) -or
                -not (Test-Path (Join-Path $buildOut "_internal"))) {
                throw "Promoted build directory is incomplete."
            }
        } catch {
            if ($hadPrev -and (Test-Path $buildPrev)) {
                Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $buildOut
                Move-Item -LiteralPath $buildPrev -Destination $buildOut -ErrorAction SilentlyContinue
            }
            throw
        }
        if ($hadPrev -and (Test-Path $buildPrev)) {
            Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $buildPrev
        }
        $finalExe = Join-Path $buildOut "ORCA-View.exe"
        # 发行包根目录放置许可证与第三方声明（便携 ZIP 根目录可见）
        foreach ($legal in @("LICENSE", "THIRD_PARTY_NOTICES.md")) {
            Copy-Item -LiteralPath (Join-Path $PSScriptRoot $legal) -Destination $buildOut -Force
        }

        # 恢复完整 PATH 以生成便携压缩包与（按需）编译原生 SFX 安装启动器
        $env:Path = $previousPath

        if ($wantPortableZip) {
            Write-Host "== packing portable ZIP (with 必读-README.txt & legal notices) =="
            & $pythonPath (Join-Path $PSScriptRoot "tools\release\pack_sfx.py") zip `
                --build-dir "$buildOut" `
                --out "$portableZipOut" `
                --root-folder "ORCA-View-v$verStr-win64-portable" `
                --version "$verStr" `
                --with-readme
            if ($LASTEXITCODE -ne 0) { throw "Portable ZIP packaging failed (exit $LASTEXITCODE)" }
            $builtZip = $portableZipOut
        }

        if ($wantSingleSfx) {
            $vcvars = Find-VcVars64
            if (-not $vcvars) {
                throw "未找到 Visual Studio 2022 (vcvars64.bat)，无法编译原生 SFX 安装启动器。"
            }
            $sfxWork = Join-Path $workDir "sfx_build"
            New-Item -ItemType Directory -Force -Path $sfxWork | Out-Null
            $sfxManifest = Join-Path $PSScriptRoot "tools\release\sfx_launcher\sfx_launcher.manifest"
            $icoEsc = $icoPath.Replace('\', '\\')
            $manEsc = $sfxManifest.Replace('\', '\\')
            $icoLine = if ($hasIcon) { "1 ICON `"$icoEsc`"" } else { "" }

            $sfxAppExe = Join-Path $workDir "$appName\ORCA-View-app.exe"
            if (-not (Test-Path $sfxAppExe)) {
                $hitApp = Get-ChildItem -Path $workDir -Recurse -Filter "ORCA-View-app.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($hitApp) { $sfxAppExe = $hitApp.FullName }
            }
            if (-not (Test-Path $sfxAppExe)) {
                throw "Missing embedded SFX app binary: $sfxAppExe"
            }
            Write-Host "== compiling native Win32 Setup SFX stub (MSVC C++20 /MT) =="
            $rcPath = Join-Path $sfxWork "sfx_launcher.rc"
            $resPath = Join-Path $sfxWork "sfx_launcher.res"
            $stubExe = Join-Path $sfxWork "sfx_setup_stub.exe"
            $sfxCpp = Join-Path $PSScriptRoot "tools\release\sfx_launcher\sfx_launcher.cpp"
            $rcBody = @"
#include <winver.h>
$icoLine
1 24 "$manEsc"

VS_VERSION_INFO VERSIONINFO
 FILEVERSION $v0,$v1,$v2,$v3
 PRODUCTVERSION $v0,$v1,$v2,$v3
 FILEFLAGSMASK 0x3fL
 FILEFLAGS 0x0L
 FILEOS VOS_NT_WINDOWS32
 FILETYPE VFT_APP
 FILESUBTYPE 0x0L
BEGIN
    BLOCK "StringFileInfo"
    BEGIN
        BLOCK "040904b0"
        BEGIN
            VALUE "CompanyName", "ORCA View Open Source Contributors\0"
            VALUE "FileDescription", "ORCA View - Single-File Setup Installer\0"
            VALUE "FileVersion", "$v0.$v1.$v2.$v3\0"
            VALUE "InternalName", "ORCA-View-Setup-Single\0"
            VALUE "LegalCopyright", "Copyright (c) 2026 ORCA View Contributors. MIT License.\0"
            VALUE "OriginalFilename", "ORCA-View-v$verStr-win64-setup.exe\0"
            VALUE "ProductName", "ORCA View\0"
            VALUE "ProductVersion", "$verStr\0"
        END
    END
    BLOCK "VarFileInfo"
    BEGIN
        VALUE "Translation", 0x409, 1200
    END
END
"@
            Set-Content -Path $rcPath -Value $rcBody -Encoding Unicode
            $compileBat = Join-Path $sfxWork "build_stub.bat"
            $batBody = @"
@echo off
chcp 65001 >nul
call "$vcvars" >nul || exit /b 1
rc /nologo /fo "$resPath" "$rcPath" || exit /b 1
cl /nologo /utf-8 /O2 /MT /std:c++20 /EHsc /W4 /WX /DUNICODE /D_UNICODE /DORCA_VIEW_SFX_SETUP_MODE "$sfxCpp" "$resPath" /Fe:"$stubExe" /Fo:"$sfxWork\\" /link /SUBSYSTEM:WINDOWS /OPT:REF /OPT:ICF || exit /b 1
"@
            [System.IO.File]::WriteAllText($compileBat, $batBody, (New-Object System.Text.UTF8Encoding($false)))
            $cOut = & cmd.exe /c "`"$compileBat`"" 2>&1
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $stubExe)) {
                Write-Host ($cOut -join "`n")
                throw "Native Setup SFX stub compile failed (exit $LASTEXITCODE)"
            }

            Write-Host "== packing single-EXE Setup installer (LZMS chunked) =="
            & $pythonPath (Join-Path $PSScriptRoot "tools\release\pack_sfx.py") sfx `
                --stub "$stubExe" `
                --internal (Join-Path $buildOut "_internal") `
                --app-exe "$sfxAppExe" `
                --install-exe "$finalExe" `
                --out "$singleExeOut" `
                --alg lzms `
                --chunk-mb 16
            if ($LASTEXITCODE -ne 0) { throw "Single-EXE Setup SFX packaging failed (exit $LASTEXITCODE)" }
            $builtSingle = $singleExeOut
        }
    }
} finally {
    $env:Path = $previousPath
    if (Test-Path $workDir) {
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $workDir
    }
}

if ($isOnedir -and -not (Test-Path -LiteralPath (Join-Path $PSScriptRoot "build\_internal\BUILD_ID"))) {
    throw "Incomplete Windows build"
}
Write-Host "OK"
Write-Host ""
Write-Host "== artifacts =="
if (Test-Path $finalExe) {
    $sz = (Get-Item $finalExe).Length
    Write-Host ("  {0}  {1:N1} MB" -f $finalExe, ($sz / 1MB))
    if ($isOnedir) {
        $total = (Get-ChildItem (Join-Path $PSScriptRoot "build") -Recurse -File | Measure-Object Length -Sum).Sum
        Write-Host ("  build\ 整目录 {0:N1} MB（唯一免解压版本，dist\ 无冗余拷贝）" -f ($total / 1MB))
    }
    if ($builtZip -and (Test-Path $builtZip)) {
        $zsz = (Get-Item $builtZip).Length
        Write-Host ("  {0}  {1:N1} MB（便携免安装压缩包，内含 ORCA-View.exe、_internal\ 与 必读-README.txt）" -f $builtZip, ($zsz / 1MB))
    }
    if ($builtSingle -and (Test-Path $builtSingle)) {
        $ssz = (Get-Item $builtSingle).Length
        Write-Host ("  {0}  {1:N1} MB（单文件安装程序，启动交互式安装向导）" -f $builtSingle, ($ssz / 1MB))
    }
    foreach ($checkExe in @($finalExe, $builtSingle)) {
        if ($checkExe -and (Test-Path $checkExe)) {
            $lowHits = @(icacls $checkExe 2>&1 | Select-String "Low Mandatory")
            if ($lowHits.Count -gt 0) {
                Write-Warning "检测到 $checkExe 继承了 Low Mandatory Level（会导致 Windows SmartScreen 每次运行都拦截）！"
            }
        }
    }
} else {
    throw "Build completed without the expected executable: $finalExe"
}
