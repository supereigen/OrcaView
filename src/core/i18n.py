"""Runtime language selection and the English interface catalog."""
from __future__ import annotations

from collections.abc import Callable

from core import settings

LANGUAGES = (("zh_CN", "简体中文"), ("en_US", "English"))
_DEFAULT_LANGUAGE = "zh_CN"
_SUPPORTED = tuple(code for code, _ in LANGUAGES)
_language: str | None = None
_settings_path: str | None = None
_listeners: list[Callable[[], None]] = []


def _normalize(lang: object) -> str:
    return lang if isinstance(lang, str) and lang in _SUPPORTED else _DEFAULT_LANGUAGE


def get_language() -> str:
    """Read the active language, reloading when the settings file changes."""
    global _language, _settings_path
    try:
        path = settings._path()
    except OSError:
        path = None
    if _language is None or path != _settings_path:
        _language = _normalize(settings.get("language", _DEFAULT_LANGUAGE))
        _settings_path = path
    return _language


def set_language(lang: str, *, persist: bool = True) -> str:
    """Activate a supported language and notify registered callbacks."""
    global _language
    get_language()
    lang = _normalize(lang)
    if persist:
        settings.set("language", lang)
    _language = lang
    for callback in tuple(_listeners):
        try:
            callback()
        except Exception:
            # A callback may belong to a widget that has since been destroyed.
            continue
    return lang


def register_listener(cb: Callable[[], None]) -> None:
    if cb not in _listeners:
        _listeners.append(cb)


def unregister_listener(cb: Callable[[], None]) -> None:
    if cb in _listeners:
        _listeners.remove(cb)


def tr(zh_text: str, *, _lang: str | None = None, **kwargs) -> str:
    """Translate interface text and interpolate any named arguments."""
    lang = _lang if _lang is not None else get_language()
    text = _EN_CATALOG.get(zh_text, zh_text) if lang == "en_US" else zh_text
    return text.format(**kwargs) if kwargs else text


_EN_CATALOG = {
    "正在取消": "Cancelling",
    "超出资源上限": "Exceeds resource limits",
    "终止失败，仍在监控": "Termination failed, still monitoring",
    "未找到结构匹配的单点计算。": "No single-point calculation matched this structure.",
    "正在计算轨道 {n}…": "Computing orbital {n}…",
    "网格 {x}×{y}×{z}（{step} Å · {size}k 点）": "Grid {x}×{y}×{z} ({step} Å · {size}k points)",
    "重建网格（{quality}）…": "Rebuilding the grid ({quality})…",
    "轨道计算失败：{error}": "Orbital calculation failed: {error}",
    "未收敛，请检查结构": "Not converged. Check the structure.",
    "备用方法 {engine}": "Fallback method {engine}",
    "（迭代 {n} 次）": " ({n} iterations)",
    # Top bar
    "工具 ▾": "Tools ▾",
    "设置": "Settings",
    "帮助": "Help",
    "打开文件": "Open File",
    "新建分子": "New Molecule",
    "新建空白分子 (Ctrl+N)": "New Blank Molecule (Ctrl+N)",
    "拖入量子化学文件  ·  Ctrl+O 打开  ·  Ctrl+N 新建":
        "Drop quantum chemistry files · Ctrl+O Open · Ctrl+N New",
    "就绪": "Ready",
    "编辑模式": "Edit Mode",
    "已退出编辑模式": "Exited Edit Mode",
    # Tools and help menus
    "结果汇总…": "Results Summary…",
    "作业监控…": "Job Monitor…",
    "队列调度…": "Job Scheduler…",
    "进程管理…": "Process Manager…",
    "批处理…": "Batch Processor…",
    "生成 cube（orca_plot）…": "Generate Cube (orca_plot)…",
    "生成 molden（orca_2mkl）…": "Generate Molden (orca_2mkl)…",
    "orca_2mkl（GBW 转 Molden 轨道）…": "orca_2mkl (GBW to Molden)…",
    "orca_plot（GBW 生成 Cube 格点）…": "orca_plot (GBW to Cube)…",
    "orca_2aim（GBW 转 WFN/WFX）…": "orca_2aim (GBW to WFN/WFX)…",
    "orca_2json（GBW 转 JSON）…": "orca_2json (GBW to JSON)…",
    "orca_mapspc（光谱展宽导出）…": "orca_mapspc (Spectrum Broadening)…",
    "启动 ORCA 计算并监控…": "Launch & Monitor ORCA Job…",
    "任务队列与调度…": "Job Queue & Scheduler…",
    "使用说明与快捷键…": "User Guide & Shortcuts…",
    "检查 ORCA 环境…": "Check ORCA Environment…",
    "打开数据与缓存目录…": "Open Data & Cache Folder…",
    "关于 ORCA View": "About OrcaView",
    "关于 OrcaView": "About OrcaView",
    "使用说明与功能介绍": "User Guide & Features",
    # Sidebar and results
    "基本信息": "Molecule Info",
    "保存结构 (Ctrl+S)": "Save Structure (Ctrl+S)",
    "建模 (E)": "Build / Edit",
    "建模": "Build / Edit",
    "原子群": "Atom Groups",
    "点群与对称性": "Symmetry & Point Group",
    "创建输入文件": "Create Input File",
    "作业监控": "Job Monitor",
    "计算结果": "Results",
    "分子表面": "Surfaces",
    "优化与反应路径": "Optimization / Path",
    "振动频率": "Vibrations",
    "光谱": "Spectra",
    "原子电荷": "Atomic Charges",
    "键级分析": "Bond Orders",
    "分子轨道": "Molecular Orbitals",
    "热化学": "Thermochemistry",
    "分子动力学": "Molecular Dynamics",
    "电磁性质": "EM / EPR Properties",
    "计算详情": "Compute Details",
    "还原输入": "Reconstruct Input",
    # Inspector
    "概览": "Overview",
    "优化曲线": "Optimization",
    "振动": "Vibrations",
    "电荷": "Charges",
    "电磁/EPR": "EM / EPR",
    "热力学": "Thermo",
    "组合候选": "Composite",
    "热力学组合": "Composite Thermo",
    "MD 轨迹": "MD Trajectory",
    "输入文件还原": "Input File",
    "停靠回面板": "Dock to Panel",
    "弹出为独立窗口": "Pop Out Window",
    "松手转为独立窗口": "Release to pop out",
    "关闭检查器": "Close Inspector",
    # Export and shared actions
    "导出图片": "Export Image",
    "导出图像": "Export Image",
    "导出高清分子图像": "Export High-Res Molecule Image",
    "导出带轨道的高清图像": "Export High-Res Orbital Image",
    "图片格式：": "Image Format:",
    "输出分辨率：": "Resolution:",
    "固定尺寸：": "Dimensions:",
    "透明背景（仅 PNG / TIFF 生效）": "Transparent background (PNG / TIFF only)",
    "启用 2× 超采样抗锯齿与原子细节锐化（推荐）":
        "Enable 2× supersampling AA & sharpening (recommended)",
    "选择保存位置…": "Save As…",
    "取消": "Cancel",
    "关闭": "Close",
    "应用": "Apply",
    "确定": "OK",
    "恢复默认": "Reset Defaults",
    "恢复默认设置": "Reset All to Defaults",
    # Settings navigation and general
    "常规与语言": "General & Language",
    "三维显示": "3D Display",
    "ORCA 与计算": "ORCA & Computing",
    "交互与快捷键": "Interaction & Shortcuts",
    "导出与缓存": "Export & Cache",
    "语言与单位": "Language & Units",
    "界面语言": "Interface Language",
    "简体中文 (zh_CN)": "简体中文 (zh_CN)",
    "English (en_US)": "English (en_US)",
    "主界面、设置中心与主要结果分析面板支持英文；建模器、作业监控与输入生成器暂仅提供中文":
        "The main window, settings, and primary analysis panels are available in English; the builder, job monitor, and input generator are currently Chinese only.",
    "能量显示单位": "Energy Unit",
    "Hartree (Eh)": "Hartree (Eh)",
    "电子伏特 (eV)": "Electronvolt (eV)",
    "千卡/摩尔 (kcal/mol)": "Kilocalories per Mole (kcal/mol)",
    "长度显示单位": "Length Unit",
    "埃 (Å)": "Ångström (Å)",
    "玻尔 (Bohr)": "Bohr (a₀)",
    "文档": "Documents",
    "关闭前提示未保存修改": "Warn of Unsaved Changes on Close",
    "自动检测已打开文件的外部修改": "Detect External Changes to Open Files",
    "启动时显示免责声明": "Show Disclaimer at Startup",
    "每次启动软件时显示项目免责声明窗口": "Show the project disclaimer window each time OrcaView starts",
    "开启后，当前文档对应的磁盘文件被外部程序（如正在运行的 ORCA）修改后，将弹窗询问是否重新载入":
        "When enabled, OrcaView asks whether to reload the active document after its file is modified by "
        "another program (for example, a running ORCA job)",
    # 3D display
    "分子外观": "Molecular Appearance",
    "骨架样式": "Skeleton Style",
    "默认分子外观预设": "Default Skeleton Style",
    "默认骨架样式": "Default Skeleton Style",
    "显示设置…": "Display Settings…",
    "系统设置…": "Preferences…",
    "陶瓷球棍（默认）": "Ceramic Ball-and-Stick (Default)",
    "默认陶瓷球棍": "Ceramic Ball-and-Stick (Default)",
    "石墨球棍": "Graphite Satin",
    "高光球棍": "Glossy Ball-and-Stick",
    "经典球棍": "Classic CPK",
    "纤细球棍": "Slim Ball-and-Stick",
    "柔光渐变": "Soft Gradient Gloss",
    "莫兰迪哑光": "Morandi Matte",
    "高对比描边": "High-Contrast Outline",
    "金属配位": "Metallic Coordination",
    "青碳球棍": "Cyan-Carbon Glossy",
    "灰碳球棍": "Gray-Carbon Glossy",
    "暖沙球棍": "Warm Sand Outline",
    "等径棒状": "Licorice Stick",
    "空间填充": "Space-Filling (VDW)",
    "单色银灰": "Monochrome Silver",
    "扁平插画": "Flat Illustration",
    "深描边哑光": "Matte Ink Outline",
    "深灰细棍": "Dark Graphite Stick",
    "网格精细度": "Mesh Quality",
    "流畅 (balanced)": "Smooth (Balanced)",
    "标准 (high)": "Standard (High)",
    "高清 (ultra)": "HD (Ultra)",
    "极致 (extreme)": "Extreme",
    "流畅 (smooth)": "Smooth",
    "均衡 (balanced)": "Balanced",
    "高 (high)": "High",
    "极细 (ultra)": "Ultra",
    "画布背景色": "Canvas Background",
    "选择画布背景色": "Choose Canvas Background",
    "白色": "White",
    "深色": "Dark",
    "显示左下角 XYZ 坐标轴": "Show XYZ Axes in the Lower Left",
    "默认显示氢键与非共价接触": "Show Hydrogen Bonds and Noncovalent Contacts by Default",
    "轨道显示": "Orbital Display",
    "默认轨道样式": "Default Orbital Preset",
    "经典红蓝": "Classic Red / Blue",
    "青绿清漆": "Cyan / Green Gloss",
    "青黄高光": "Cyan / Yellow Highlight",
    "靛灰丝绒": "Indigo / Gray Velvet",
    "默认轨道网格精度": "Default Orbital Grid Resolution",
    "低 (0.20 Å)": "Low (0.20 Å)",
    "中 (0.12 Å · 默认)": "Medium (0.12 Å · Default)",
    "高 (0.08 Å)": "High (0.08 Å)",
    "极细 (0.055 Å)": "Ultra (0.055 Å)",
    # ORCA
    "ORCA 安装目录": "ORCA Installation Folder",
    "浏览…": "Browse…",
    "自动探测": "Auto-Detect",
    "打开目录": "Open Folder",
    "选择 ORCA 安装目录": "Select ORCA Installation Folder",
    "未找到 ORCA 安装目录。": "No ORCA installation folder was found.",
    "已找到": "Found",
    "未找到": "Missing",
    "计算默认值": "Calculation Defaults",
    "计算后自动生成 Molden": "Generate Molden After Calculation",
    "不自动生成": "Do Not Generate",
    "生成 .molden（推荐）": "Generate .molden (Recommended)",
    "生成 .molden.input": "Generate .molden.input",
    "生成 .molden.input（推荐）": "Generate .molden.input (Recommended)",
    "生成 .molden": "Generate .molden",
    "默认 CPU 核数": "Default CPU Core Count",
    "默认单核内存 (MB)": "Default Memory per Core (MB)",
    # Interaction
    "鼠标设置": "Mouse Settings",
    "反转滚轮缩放方向": "Invert Scroll Wheel Zoom",
    "滚轮缩放灵敏度": "Scroll Wheel Zoom Sensitivity",
    "鼠标与快捷键速查表": "Mouse and Keyboard Shortcuts",
    "左键拖动": "Left Drag",
    "绕分子重心自由旋转": "Rotate freely about the molecular center of mass",
    "Shift + 左键 / 中键拖动": "Shift + Left Drag / Middle Drag",
    "平移视图": "Pan the view",
    "滚轮": "Scroll Wheel",
    "以鼠标位置为中心缩放": "Zoom about the pointer position",
    "Ctrl + 左键单击 / 拖动": "Ctrl + Left Click / Drag",
    "仅选择原子（单击多选 / 拖动框选，无缩放）":
        "Select atoms only (click for multi-selection or drag a selection box, without zooming)",
    "Alt + Shift + 左键拖动（建模）": "Alt + Shift + Left Drag (Build Mode)",
    "正对原子时单独移动该原子；空白处无效果":
        "Move only the atom under the pointer. Dragging over empty space has no effect.",
    "Ctrl + Alt + 左键拖动（建模）": "Ctrl + Alt + Left Drag (Build Mode)",
    "位于孤立分子片段区域时单独旋转该分子": "Rotate only the isolated molecular fragment under the pointer",
    "打开 / 新建 / 保存": "Open / New / Save",
    "隐藏选中原子 / 显示全部": "Hide Selected Atoms / Show All",
    # Export and cache settings
    "图像导出": "Image Export",
    "默认导出格式": "Default Export Format",
    "默认输出分辨率": "Default Export Resolution",
    "2400 × 1800 (4:3 出版标准)": "2400 × 1800 (4:3 Publication)",
    "默认启用透明背景": "Use a Transparent Background by Default",
    "默认启用 2× 超采样抗锯齿": "Enable 2× Supersampling Antialiasing by Default",
    "默认导出目录": "Default Export Folder",
    "默认与当前文件同目录": "Same Folder as the Current File",
    "选择默认导出目录": "Select Default Export Folder",
    "清除": "Clear",
    "缓存": "Cache",
    "缓存上限 (MB)": "Cache Limit (MB)",
    "缓存用量": "Cache Usage",
    "{size} · {count} 个文件": "{size} · {count} file(s)",
    "清理轨道缓存": "Clear Orbital Cache",
    "清理全部缓存": "Clear All Cache",
    "打开缓存目录": "Open Cache Folder",
    "是否清理磁盘上的轨道网格与等值面缓存？":
        "Clear the orbital grids and isosurfaces cached on disk?",
    "是否清理磁盘上的全部计算缓存？": "Clear all calculation data cached on disk?",
    "无法打开目录：{path}": "Could not open the folder: {path}",
    "是否将本对话框中的设置恢复为默认值？选择「应用」或「确定」后保存。":
        "Reset the settings in this dialog to their defaults? Select Apply or OK to save.",
    "表格数值按化学意义着色": "Color Table Values by Chemical Significance",
    "分子建模": "Molecular Modeling",
    "新增原子时自动按 VSEPR 调整配位构型": "Auto-Relax Coordination Geometry by VSEPR When Adding Atoms",
    "向已有中心原子添加新化学键时，自动将非成环取代基微调为合理的 VSEPR 配位几何；关闭后保持原构型原子位置不变":
        "Automatically relax acyclic substituents toward VSEPR coordination geometry when bonding a new atom to an existing center; disable to keep existing atom positions unchanged.",
    "流畅": "Balanced",
    "标准": "Standard",
    "高清": "High",
    "极致": "Extreme",
    "任务队列与调度…": "Task Queue & Scheduler…",
    "生成格点文件…": "Generate Grid File…",
    "生成轨道文件…": "Generate Orbital File…",
    "分子表面设置": "Molecular Surface Settings",
    "分子轨道": "Molecular Orbitals",
    "优化曲线": "Optimization Curve",
    "频率分析": "Frequency Analysis",
    "过渡态优化": "Transition-State Optimization",
    "内禀反应路径": "Intrinsic Reaction Coordinate",
    "红外光谱": "Infrared Spectrum",
    "拉曼光谱": "Raman Spectrum",
    "紫外可见光谱": "UV-Vis Spectrum",
    "核磁共振": "NMR Spectrum",
    "分子动力学轨迹": "Molecular Dynamics Trajectory",
    "电磁与磁共振性质": "Electromagnetic & Magnetic Resonance Properties",
    "实时同步": "Live Sync",
    "点击开启持续实时同步：计算产生新数据时自动更新到主窗口":
        "Toggle continuous live sync: automatically update the main window as new calculation steps arrive.",
    "实时同步已开启：新步骤产生时自动更新主窗口（点击关闭）":
        "Live sync is active: new calculation steps automatically update the main window (click to disable).",
    "已关闭实时同步": "Live sync disabled",
    "实时同步中：主窗口已关联并持续跟踪 {name}":
        "Live sync active: main window is tracking {name}",
    "对 IR/Raman/UV-Vis 强度、原子电荷、键级与化学位移等列表数值按化学惯例着色（如弱峰蓝→强峰红、负电荷红/正电荷蓝）":
        "Apply chemistry-aware pastel shading to numeric table cells (e.g., IR/Raman/UV intensity blue→red, charges red=positive/blue=negative, bond orders, NMR shifts).",
    # Startup boot preferences dialog
    "启动显示偏好 — OrcaView": "Startup Preferences — OrcaView",
    "请选择打开 ORCA 计算结果文件时，是否自动展开右侧结果面板（优化曲线、振动、轨道、电荷等）：":
        "Choose whether to automatically expand the right-hand results panel when opening ORCA output files (optimization, vibrations, orbitals, charges, etc.):",
    "打开文件时自动显示结果面板（优化曲线、频率、电荷等）（默认）":
        "Automatically show the results panel when opening files (Recommended)",
    "仅显示三维分子结构，需要查看结果时再手动展开":
        "Show 3D molecular structure only; expand results manually when needed",
    "请选择界面显示语言：": "Choose interface display language:",
    "简体中文（默认）": "Simplified Chinese (Default)",
    "简体中文": "Simplified Chinese",
    "English": "English",
    "前往设置…": "Open Settings…",
    "三维万向节尺寸": "3D Triad Gizmo Size",
    "调节分子建模模式下三维万向节的屏幕显示大小（默认 100%）":
        "Adjust the screen size of the 3D transform Triad gizmo in Build mode (default 100%).",
    "拖入量子化学文件  ·  Ctrl+O 打开  ·  Ctrl+N 新建  ·  Ctrl+V 粘贴结构":
        "Drop quantum chemistry files · Ctrl+O Open · Ctrl+N New · Ctrl+V Paste Structure",
    "剪贴板中未检测到可识别的化学结构": "No recognizable chemical structure detected in clipboard",
    "粘贴结构 {n}": "Pasted Structure {n}",
    "正在解析并生成三维分子构象…": "Parsing and generating 3D conformation…",
    "正在生成三维分子构象…": "Generating 3D conformation…",
    "剪贴板结构未包含有效原子": "Clipboard structure contains no valid atoms",
    "正在构建分子三维网格…": "Building 3D molecular mesh…",
    "准备显示…": "Preparing view…",
    "粘贴结构失败：{err}": "Failed to paste structure: {err}",
    "已从剪贴板导入": "Imported from clipboard",
    # Updater & Settings Update tab
    "检查更新": "Check for Updates",
    "版本与更新": "Version & Updates",
    "便携免安装版": "Portable Edition",
    "安装程序版": "Installer Edition",
    "源码运行": "Running from Source",
    "点击「检查更新」获取 GitHub 上的最新版本与安装包。":
        "Click \"Check for Updates\" to fetch the latest release and packages from GitHub.",
    "更新安装包": "Update Package",
    "一键下载并更新": "Download & Update",
    "取消下载": "Cancel Download",
    "前往 Releases 页面": "Open Releases Page",
    "更新偏好": "Update Preferences",
    "检查更新时包含内测版（Pre-release）": "Include pre-release builds when checking for updates",
    "下载安装包时将自动校验文件大小与 SHA-256 哈希，仅从 GitHub 官方发布源获取。":
        "Downloads are fetched only from official GitHub releases and verified by size and SHA-256 checksum.",
    "正在检查…": "Checking…",
    "正在下载…": "Downloading…",
    "正在连接 GitHub 检查最新版本…": "Connecting to GitHub to check for the latest release…",
    "暂未查询到可用的发布版本。": "No published releases found.",
    "发现新版本 {latest}（当前 v{current}）": "Update available: {latest} (current: v{current})",
    "当前已是最新版本（v{current}）": "You are up to date (v{current})",
    "内测版": "Pre-release",
    "暂无更新说明。": "No release notes provided.",
    "检查更新失败：{err}": "Failed to check for updates: {err}",
    "正在连接下载服务器…": "Connecting to download server…",
    "正在取消下载…": "Cancelling download…",
    "软件更新": "Software Update",
    "更新包已下载并校验完成（{name}），是否立即打开所在文件夹？":
        "Update package downloaded and verified ({name}). Open the containing folder now?",
    "更新包已下载并校验完成（{name}）。\n\n是否立即关闭当前软件并启动更新？":
        "Update package downloaded and verified ({name}).\n\nClose OrcaView and start the updater now?",
    "更新包已保存至：{path}": "Update package saved to: {path}",
    "下载更新失败：{err}": "Failed to download update: {err}",
    "无效的更新下载地址": "Invalid update download URL",
    "更新地址必须使用 HTTPS 协议：{url}": "Update URL must use HTTPS: {url}",
    "拒绝访问非 GitHub 官方域名：{host}": "Refused to access non-GitHub host: {host}",
    "已取消下载": "Download cancelled",
    "网络初始化失败（错误码 {code}）": "Network initialization failed (code {code})",
    "无法连接 GitHub 服务器（错误码 {code}）": "Unable to connect to GitHub (code {code})",
    "创建请求失败（错误码 {code}）": "Failed to create HTTP request (code {code})",
    "连接 GitHub 失败（错误码 {code}）": "Failed to connect to GitHub (code {code})",
    "接收服务器响应失败（错误码 {code}）": "Failed to receive response from server (code {code})",
    "读取响应状态失败（错误码 {code}）": "Failed to read HTTP status (code {code})",
    "下载数据中断（错误码 {code}）": "Download stream interrupted (code {code})",
    "网络请求失败：{err}": "Network request failed: {err}",
    "服务器返回格式异常": "Unexpected server response format",
    "GitHub API 请求频率受限，请稍后再试或前往 Releases 页面查看":
        "GitHub API rate limit exceeded. Please try again later or open the Releases page.",
    "未找到发布仓库或 Release 信息": "Release repository or release entry not found",
    "检查更新失败（HTTP {status}）": "Update check failed (HTTP {status})",
    "解析更新信息失败：{err}": "Failed to parse update metadata: {err}",
    "非法的安装包文件名：{name}": "Invalid update filename: {name}",
    "下载安装包失败（HTTP {status}）": "Failed to download package (HTTP {status})",
    "安装包大小校验失败（期望 {expected} 字节，实际 {actual} 字节）":
        "Package size mismatch (expected {expected} bytes, got {actual} bytes)",
    "安装包 SHA-256 校验失败，文件可能已损坏，请重试下载":
        "Package SHA-256 verification failed. The file may be corrupted; please retry.",
    "下载的安装包格式无效（非有效的 Windows 可执行文件）":
        "Downloaded installer is invalid (not a valid Windows executable).",
    "下载的压缩包已损坏，无法通过 ZIP 完整性检查":
        "Downloaded archive failed ZIP integrity verification.",
    "便携更新包缺少 ORCA-View.exe 或 _internal 目录":
        "Portable update package is missing ORCA-View.exe or _internal directory.",
    "更新压缩包包含不安全的路径条目：{name}": "Archive contains unsafe path entry: {name}",
    "更新压缩包包含越界路径：{name}": "Archive contains out-of-bounds path: {name}",
    "未找到已下载的更新文件：{path}": "Downloaded update file not found: {path}",
}

# 分析模块词条（按模块分批接入，见 core/i18n_modules.py）
try:
    from core.i18n_modules import EN_MODULES as _EN_MODULES
except ImportError:  # pragma: no cover
    _EN_MODULES = {}
_EN_CATALOG.update({k: v for k, v in _EN_MODULES.items() if k not in _EN_CATALOG})

# ------------------------------------------------------------------ 已打开界面的即时重译
_REVERSE: dict[str, str] | None = None


def _source_text(text: str) -> str | None:
    """由当前显示文本反查中文原文（中文直接返回；英文经目录反查）。"""
    global _REVERSE
    if not text:
        return None
    if text in _EN_CATALOG:
        return text
    if _REVERSE is None:
        _REVERSE = {}
        for zh, en in _EN_CATALOG.items():
            _REVERSE.setdefault(en, zh)
    return _REVERSE.get(text)


def retranslate_tree(root) -> None:
    """按当前语言重设 root 及其全部子控件的静态文本（标签、按钮、复选框、分组框、页签、
    表头、下拉项、提示与窗口标题）。带格式化参数的动态文本由各控件自行刷新。"""
    from PySide6.QtWidgets import (QAbstractButton, QComboBox, QGroupBox, QLabel, QTableWidget,
                                   QTabWidget, QWidget)

    def _apply(get, set_):
        src = _source_text(get())
        if src is not None:
            set_(tr(src))

    widgets = [root] + list(root.findChildren(QWidget))
    for w in widgets:
        try:
            if isinstance(w, (QLabel, QAbstractButton)):
                _apply(w.text, w.setText)
            elif isinstance(w, QGroupBox):
                _apply(w.title, w.setTitle)
            if isinstance(w, QTabWidget):
                for i in range(w.count()):
                    _apply(lambda i=i: w.tabText(i), lambda t, i=i: w.setTabText(i, t))
            if isinstance(w, QComboBox):
                for i in range(w.count()):
                    _apply(lambda i=i: w.itemText(i), lambda t, i=i: w.setItemText(i, t))
            if isinstance(w, QTableWidget):
                for c in range(w.columnCount()):
                    it = w.horizontalHeaderItem(c)
                    if it is not None:
                        _apply(it.text, it.setText)
            _apply(w.toolTip, w.setToolTip)
            if w.isWindow():
                _apply(w.windowTitle, w.setWindowTitle)
        except RuntimeError:   # 控件已被销毁
            continue


def attach_retranslator(widget) -> None:
    """语言切换时自动重译 widget 子树；控件销毁后自动注销（弱引用，不延长控件生命周期）。"""
    import weakref
    ref = weakref.ref(widget)

    def _cb():
        w = ref()
        if w is None:
            unregister_listener(_cb)
            return
        retranslate_tree(w)
        hook = getattr(w, "on_language_changed", None)
        if callable(hook):
            hook()

    register_listener(_cb)
    try:
        widget.destroyed.connect(lambda *_: unregister_listener(_cb))
    except (AttributeError, RuntimeError):
        pass
