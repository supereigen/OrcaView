<div align="center">

<img src="assets/readme/logo.png" width="88" alt="OrcaView logo">

# OrcaView

所算即所见 —— 兼容 ORCA 2.0 – ORCA 7.0 全版本输出的量子化学可视化、建模与作业工作台

<p>
<a href="https://github.com/supereigen/OrcaView/releases/tag/v1.0.5"><img alt="Release" src="https://img.shields.io/github/v/release/supereigen/OrcaView?include_prereleases&label=release&style=flat-square&color=2563EB"></a>
<img alt="Compat" src="https://img.shields.io/badge/compat-ORCA%202.0%E2%80%93ORCA%207.0%20%E5%85%A8%E7%89%88%E6%9C%AC-16A34A?style=flat-square">
<a href="https://github.com/supereigen/OrcaView/issues"><img alt="Stage" src="https://img.shields.io/badge/status-%E5%88%9D%E6%AD%A5%E6%B5%8B%E8%AF%95%20(Pre--release)-D97706?style=flat-square"></a>
<a href="https://github.com/supereigen/OrcaView/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/supereigen/OrcaView/actions/workflows/ci.yml/badge.svg?branch=main"></a>
<img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-334155?style=flat-square">
<a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-334155?style=flat-square"></a>
</p>

<a href="#下载安装">下载安装</a> &nbsp;·&nbsp; <a href="#核心能力">核心能力</a> &nbsp;·&nbsp; <a href="#支持格式">支持格式</a> &nbsp;·&nbsp; <a href="#快速上手">快速上手</a> &nbsp;·&nbsp; <a href="#源码与开发">源码与开发</a> &nbsp;·&nbsp; <a href="CHANGELOG.md">更新日志</a>

</div>

<br>

> [!NOTE]
> **阶段说明（初步测试阶段）**：OrcaView 目前处于**初步测试阶段**（当前公开内测版本 [`v1.0.5`](https://github.com/supereigen/OrcaView/releases/tag/v1.0.5)），各项功能与交互细节仍在持续迭代完善中。若您在使用过程中有任何想法、建议或使用反馈，非常欢迎通过 [GitHub Issues](https://github.com/supereigen/OrcaView/issues) 或[开发者邮箱](#作者)与我们交流！

## 下载安装

当前公开内测版本：**[`v1.0.5`（Pre-release）](https://github.com/supereigen/OrcaView/releases/tag/v1.0.5)** · 全部版本见 [Releases](https://github.com/supereigen/OrcaView/releases)

| 发行包 | 大小 | 说明 |
| :--- | :---: | :--- |
| **[ORCA-View-v1.0.5-win64-setup.exe](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-win64-setup.exe)** | 约 51 MB | 单文件安装程序（推荐），双击启动交互式安装向导（协议确认、安装目录、Windows / WSL ORCA 与 NBO 可选配置及文件关联） |
| **[ORCA-View-v1.0.5-win64-portable.zip](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-win64-portable.zip)** | 约 48 MB | 便携免安装压缩包，完整解压后双击 `ORCA-View.exe` 即用（内含 `必读-README.txt`；不含引导配置，使用即默认同意协议与免责声明；如需向导安装请下载上方 `setup.exe`） |
| **[ORCA-View-v1.0.5-linux64-setup.tar.gz](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-linux64-setup.tar.gz)** | 约 68 MB | **Linux x86_64** 免解压包，解压后执行 `./setup.sh`（逐页确认许可协议、「ORCA 官方 / 第三方」认知题通过后安装到 `~/.local/opt/orca-view`） |

> 系统要求：Windows 10 / 11 x64 与支持 OpenGL 2.1 的显卡；Linux 需 glibc ≥ 2.35、X11 或 Wayland 桌面会话与 OpenGL 2.1（无独显时自动回退软件渲染），版本演进记录见 [CHANGELOG.md](CHANGELOG.md)。ORCA 程序须由用户自行从官方渠道合法获取；使用便携版即视为您已阅读并默认同意包内 `必读-README.txt` 中的协议与免责声明。

Linux 安装（安装器内含与 Windows 向导一致的协议确认与 ORCA 第三方属性认知题）：

```bash
tar -xzf ORCA-View-v1.0.5-linux64-setup.tar.gz
cd ORCA-View-v1.0.5-linux64-setup && ./setup.sh
```

> ORCA 为第三方软件：发行包不包含、不捆绑、不分发 ORCA 主程序或专有数据，须自行从官方渠道获取并遵守其 EULA；OrcaView 与 ORCA 官方无隶属、授权、赞助或背书关系。

## 核心能力

### 1. 分子轨道与分子表面

同一窗口内无缝完成前线分子轨道等值面与分子表面的出版级布光渲染：

<div align="center">
<img src="assets/screenshots/orbital-styles.png" width="90%" alt="分子轨道多种原位渲染预设风格">
<br>
<sub><b>多预设原位分子轨道渲染</b> · 支持默认「半透红蓝」「钴蓝珊瑚玻璃」「经典红蓝」「青绿清漆」「青黄高光」「靛灰丝绒」等样式与骨架自由混搭</sub>
</div>

<br>

- **持久双槽位管线与解析梯度法线**：`ov_iso.dll` `v102` 驱动毫秒级双叶瓣提取与多线程 GTO $\nabla\psi$ 解析法线，切换轨道零 GLSL 重编译，大体系提供 20 ms 粗网格瞬时预览与后台异步缓存。
- **高级布光抽屉与开壳层双列**：底部「‹ 更多」向左无挤压展开摄影棚灯位球、正交/透视投影、空间雾化与三维剖面裁剪；支持 Multiwfn 风格直达跳转（`h`、`l+2`、`ha`、`hb-1`、`267b`）、`eV / Eh` 切换与开壳层 α/β 紧凑双列能级表。
- **原位分子表面与体积数据**：即时着色 ESP 静电势表面（支持表面极值点标注与按需导出 `.cube`），并支持 VDW、SAS、SES（线性三维抛物线 EDT）及外部 `.cube` 密度文件。

### 2. 振动分析、光谱联动与电子性质

简正振动、红外光谱与热力学重算在三维分子结构与数值表格之间实时双向同步：

<img src="assets/screenshots/vibration.png" width="100%" alt="简正振动模式表、IR 强度着色与三维位移矢量箭头">

<table>
<tr>
<td width="50%" valign="top"><img src="assets/screenshots/ir-spectrum.png" alt="红外光谱展宽与简正模式双向联动"><br><sub><b>红外光谱双向联动</b> · 洛伦兹/高斯展宽、实验谱叠加，单击谱线即时同步三维振动模式</sub></td>
<td width="50%" valign="top"><img src="assets/screenshots/charges.png" alt="原子电荷三维着色与数值标注"><br><sub><b>原子电荷与偶极矩</b> · 默认红正蓝负色标（双击可换预设或翻转极性）、三维数值标注与列表渐进上色</sub></td>
</tr>
</table>

- **三维振动矢量与准 RRHO 热力学**：简正模式表（0 起含平动/转动与虚频高亮）、带光照三维实体位移箭头（可开关与调倍率）、多模式位移叠加与频率校正因子；右侧热力学支持高低级别组合计算，点击「更多信息」可展开准 RRHO 温压重算详细窗口（同步支持 `.hess`）。
- **全谱种展宽与化学意义着色**：涵盖 IR、Raman、UV-Vis、ECD、VCD、NMR、荧光、XPS、XAS 谱图展宽与矢量导出；IR 强度、电荷、键级与 NMR 表格支持按化学意义渐进着色（可在设置中关闭）。
- **全面电子结构与多文件汇总**：支持 Mulliken / Löwdin / Hirshfeld / MBIS / NBO 电荷、Mayer / Löwdin / Wiberg 键级、EPR g 张量与超精细耦合、⟨S²⟩ 自旋污染、CPCM/SMD 溶剂化、CASSCF 态与多文件结果汇总表。

### 3. 三维建模、片段库与对称性

零 RDKit 依赖内置完整三维分子装配、构象弛豫与对称化工具链：

<table>
<tr>
<td width="50%" valign="top"><img src="assets/screenshots/modeling-triad.png" alt="三维建模与变换万向节"><br><sub><b>三维变换万向节（Triad）</b> · 恒定尺寸三色平移/旋转轴、Alt 核/键吸附与标尺量角器定量微调</sub></td>
<td width="50%" valign="top"><img src="assets/screenshots/fragment-library.png" alt="可管理片段库与三维连接位点预览"><br><sub><b>可管理片段库</b> · 89 内置片段、常用/自定义库卡片拖拽排序、三维位点切换与 η 环中心配位</sub></td>
</tr>
</table>

- **18 套骨架样式与精细几何锁定**：默认「陶瓷球棍」等样式修改即时同步所有已开视图，支持并环/螺环融合以及逐原子键长、键角、二面角定长固定与基团联动。
- **可管理片段库与非共价 π 放置**：支持「常用」与自定义库内卡片拖动排序、快捷收藏按钮，以及平面环一键 η 环中心配位（金属配位距离 / 非金属 vdW 堆积距离自动区分，不误连单键）。
- **2D 结构式三维化与点群对称化**：支持粘贴或导入 SMILES、Molfile（V2000 / V3000）、SDF、剪贴板 MDLCT、CDXML 与 CDX，自动保持楔键手性并由 `ov_ff.dll` UFF 力场优化；支持点群识别与约束对称化。

### 4. 输入文件生成、实时监控与格式转换

从参数构建、队列调度到收敛曲线与波函数转换的一站式作业工作流：

<img src="assets/screenshots/job-monitor.png" width="100%" alt="实时作业监控 6 联几何优化收敛曲线">

- **六页纯净输入构建与一键还原**：覆盖 20 类 ORCA 6 计算任务、智能计算模板、混合基组/ECP、`$new_job` 多步串联与 300+ 关键词速查，勾选「高级设置」按需展开深层控制块；支持三维视口直接点选扫描/约束原子，并可从 `.out` 一键还原完整 `.inp`。
- **实时监控、选步联动与队列调度**：无黑框启动计算，提供 6 联优化、4 联 SCF（含收敛阈值虚线）、4,000 行环形实时日志与 ORCA 专属四线磁盘读写监控；支持「实时同步」与点击监控步联动主窗口切换对应三维构型帧，多任务队列自动感知外部 ORCA 进程防超载。
- **调用本机 ORCA 配套程序（需自行安装 ORCA）**：配置 ORCA 路径后，可在顶栏「工具 ▾」中调用用户本机已安装的 `orca_2mkl`、`orca_plot`、`orca_2aim`、`orca_2json`、`orca_mapspc` 完成格式转换（支持 Windows 与 WSL 路径）；本软件不包含、不分发上述程序。

## 支持格式

直接支持打开 `.out` `.log` `.inp` `.xyz` `.molden` / `.molden.input` `.gbw` `.cube` `.hess` `.opt` `.trj` `.cif` `.mol` `.sdf` `.pdb`，以及通过 SMILES / Molfile / SDF / CDXML / CDX 导入 2D 结构式；原生解析 **ORCA 2.0 – ORCA 7.0 全版本输出**；UTF-8（含 BOM）与 PowerShell 重定向生成的 UTF-16（有或无 BOM）输出文件均可自动识别读取。

<details>
<summary><b>解析支持范围矩阵（ORCA 2.0 – ORCA 7.0 全版本兼容；回归数据库逐版实测）</b></summary>

<br>

| 支持状态 | 涵盖内容 |
| :--- | :--- |
| **完整支持** | 单点能、几何优化 / 过渡态（含 `Opt` / `COPT` / `ZOPT` / `L-Opt` / `TightOpt` / `LooseOpt` 等全变体轨迹帧与收敛曲线）、IRC、NEB / NEB-TS、弛豫扫描、频率（`VIBRATIONAL FREQUENCIES` / `NORMAL MODES` / IR / Raman / VCD）、热化学（含点群与转动对称数）、TD-DFT / TDA 吸收与 ECD、NMR 屏蔽与耦合、Mulliken / Löwdin / Hirshfeld / MBIS / NBO 电荷、Mayer / Löwdin / Wiberg 键级、偶极矩与极化率、EPR g 张量与超精细、AIMD、XAS / XPS、`.hess`、`.molden`、`.cube` |
| **6.x 新增实测** | 开壳层 ⟨S²⟩ 自旋污染、CPCM / SMD 隐式溶剂化能量项、CASSCF（含 SA）态能量 / 主组态 / 活性轨道占据数 / 跃迁能 |
| **按手册格式实现（待补实测样例）** | NEVPT2 各根能量、`$new_job` 多作业分段、SOC 校正吸收谱、ESD 磷光速率常数 |
| **暂不支持** | 破对称交换耦合 J、零场分裂 ZFS、Mössbauer / EFG、CHELPG / RESP 电荷、QM/MM 分区、MECP、ORCA 6 `.property.txt` / property JSON、`.engrad` |

> 回归实测数据库覆盖 **22 个 ORCA 版本、374 个真实输出样例**：2.6、2.8、2.9.0、2.9.1、3.0.0–3.0.3、4.1.0–4.2.1、5.0.0–5.0.4、6.0.0–6.1.1、7.0.0。

</details>

## 快速上手

1. **拖入即看**：启动软件后将任意 ORCA 输出或结构文件拖入主窗口，右侧自动定位至「基本信息」与可用分析页（如优化曲线、振动、轨道、电荷、热力学）。
2. **联动分析与出图**：在振动页点击「红外」可双向联动谱线与三维位移箭头，在热力学页点击「更多信息」可展开准 RRHO 重算窗口；右键画布即可导出高清透明 PNG 或矢量 SVG / PDF。
3. **建模与提交计算**：点击左栏「建模」调出悬浮工具盘与片段库，按 `W` 开启三维万向节精修构型，随后点击左栏「创建输入文件」生成 `.inp` 并一键启动实时监控。

<details>
<summary><b>常用鼠标与键盘快捷键</b></summary>

<br>

| 操作 | 效果 |
| :--- | :--- |
| 左键拖动 | 绕分子重心自由旋转视角 |
| `Shift` + 左键拖动 / 中键拖动 | 平移视图 |
| 滚轮 | 以光标为中心缩放 |
| `Ctrl` + 左键单击 / 拖动 | 追加点选 / 拉框选择原子（不触发缩放或滚转） |
| `Alt` + `Shift` + 左键拖动 | 建模模式：单独平移光标下的原子 |
| `Ctrl` + `Alt` + 左键拖动 | 建模模式：单独旋转光标所在的孤立分子片段 |
| `W`（短按 / 长按） | 建模模式：锁定切换 / 临时呼出三维变换万向节（Triad） |
| `G` / `H` | 建模模式：`ov_ff.dll` UFF 力场几何优化 / 一键自动补氢 |
| 右键单击 | 按光标对象分层的上下文菜单（显示设置、连接片段、生成输入、导出图像） |

完整操作说明见 [docs/modeling-shortcuts.zh-CN.md](docs/modeling-shortcuts.zh-CN.md)。

</details>

## 源码与开发

从源码运行需要 Windows 10 / 11 x64 与 Python ≥ 3.11（已在 Python 3.12 通过完整验证）：

```powershell
git clone https://github.com/supereigen/OrcaView.git
cd OrcaView
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt -c constraints.txt

$env:PYTHONPATH = "src"
.\.venv\Scripts\python src/app/launcher.py
```

<details>
<summary><b>架构检查、全量测试与打包命令</b></summary>

<br>

```powershell
# 六层模块化架构边界检查（24 个功能模块零互引）
.\.venv\Scripts\python tools/check_arch.py

# 全量单元测试（含 tools/release 打包测试与原生 OpenGL 交互回归）
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1

# 构建 build\ 免解压目录版，以及 releases\ 下的便携版 portable.zip 与单文件安装程序 setup.exe
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

打包需要安装 `pyinstaller`；单文件自解压安装程序需要 Visual Studio 2022 C++ 工具链（传入 `-NoSingle` 可跳过单文件编译）。

</details>

<details>
<summary><b>源码目录结构</b></summary>

<br>

```text
src/
├── app/                主窗口、多文档标签管理、安装向导与全局调度
├── core/               配置持久化、中英双语目录、元素表、化学意义表格着色、UI 令牌
├── display/            通用界面组件（ui_kit）与三维视口底座
├── file_output/        统一的图像、矢量图与表格磁盘导出层
├── parsing/            ORCA 3.x–6.x 输出及多种化学结构/波函数格式解析与分片缓存
├── modules/            24 个互不依赖的功能模块（轨道、表面、振动、光谱、热力学、建模、监控等）
└── vendor/orcaview/    三维渲染内核与自研 C++20 原生加速库（ov_ff.dll / ov_iso.dll）
tools/
├── check_arch.py       六层模块化架构边界校验脚本
├── run_tests.ps1       全量自动化测试入口
├── ui_audit.py         界面双语与颜色令牌棘轮检查
└── release/            双模安装向导打包器（pack_sfx.py）与原生 Win32 SFX 启动器
installer/              Inno Setup 安装脚本（可选）
docs/                   文档索引、建模快捷键说明与界面设计规范
tests/data/             轻量单元测试样例与 CC BY 4.0 ORCA 6 真实回归数据
assets/                 品牌图标与界面展示截图
licenses/               第三方开源组件许可证全文
```

更多界面与快捷键文档见 [docs/README.md](docs/README.md)。

</details>

### 反馈与参与贡献

软件目前处于**初步测试阶段**，非常期待来自计算化学与量子化学研究者的真实使用体验——无论是功能需求、界面交互建议、特殊 ORCA 输出样例还是问题反馈，都欢迎随时在 [GitHub Issues](https://github.com/supereigen/OrcaView/issues) 发起讨论或通过下方邮箱与我们交流；提交 Pull Request 前请确保本地运行 `.\tools\run_tests.ps1` 全部通过。

## 许可

源码以 [MIT](LICENSE) 协议发布。发行包以动态链接方式包含 PySide6 / Qt 6（LGPL-3.0）、VisPy 与 NumPy（BSD-3-Clause）等第三方组件，完整清单、许可证全文与 LGPL 动态库替换说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)（随发行包分发）。

## 作者

- **Mengyang Han** · [@WilliamWhite080808](https://github.com/WilliamWhite080808) — Tsinghua University · [hanmy26@mails.tsinghua.edu.cn](mailto:hanmy26@mails.tsinghua.edu.cn)
- **Haozong Guan** · [@supereigen](https://github.com/supereigen) — Guizhou University · [ce.hzguan24@gzu.edu.cn](mailto:ce.hzguan24@gzu.edu.cn)

## 免责声明

本项目系独立开源项目，与 **FACCTs GmbH**、**Max-Planck-Institut für Kohlenforschung** 及 **ORCA 开发团队**无任何隶属、合作或背书关系。本项目不包含、不捆绑、不分发 ORCA 程序或其任何专有数据文件；用户须自行从官方渠道合法获取 ORCA 并严格遵守其最终用户许可协议（EULA），且在学术发表或应用前独立核验计算与解析结果的准确性。

若有任何想法、建议或使用反馈，欢迎通过 [GitHub Issues](https://github.com/supereigen/OrcaView/issues) 或上方邮箱交流；若发现软件有任何版权、商标或其他合规争议，亦请联系指正，我们将第一时间核实处理。

> **Disclaimer**: **OrcaView** is an independent open-source project and is **not** affiliated with, endorsed by, or sponsored by **FACCTs GmbH**, the **Max-Planck-Institut für Kohlenforschung**, or the official **ORCA development team** *(authors' institutional affiliations are listed for identification purposes only)*. This project does not include, bundle, or distribute any ORCA binaries or proprietary files. Users must obtain ORCA from official channels, comply with its EULA, and independently verify all scientific results prior to publication. For suggestions, bug reports, or good-faith IP/compliance inquiries, please open an [Issue](https://github.com/supereigen/OrcaView/issues) or reach out via the developer emails listed above.

## 致谢 / Acknowledgment

感谢 **ORCA** 开发团队（F. Neese 及合作者）对计算化学领域的卓越贡献，以及将 ORCA 免费提供给学术界使用的开放精神。本项目围绕 ORCA 输出文件构建，建议在学术发表时按 ORCA 官方要求正确引用 ORCA 程序（引用条目请以 [ORCA 官方网站](https://orca-programm.de/) 与官方手册的现行版本为准）。

We thank the **ORCA** developers (F. Neese and co-workers) for their outstanding contributions to computational chemistry and for making ORCA freely available to the academic community. This project is built around ORCA output files; when publishing results, please cite ORCA following the official guidelines on the [ORCA website](https://orca-programm.de/) / manual.
