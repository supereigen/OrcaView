<p align="right">
  <a href="README.md" title="English"><img src="assets/readme/lang-en.svg" alt="English" width="116" height="30"></a>
</p>

<div align="center">

<img src="assets/readme/logo.png" width="76" alt="OrcaView">

# OrcaView

**所算即所见**<br>
<sub>面向 ORCA 2.0–7.0 的结果可视化、分子编辑与作业监控</sub>

<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.7/ORCA-View-v1.1.7-win64-setup.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-Windows-2563EB?style=for-the-badge&logo=windows&logoColor=white"></a>
&nbsp;
<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-linux64-setup.tar.gz"><img alt="Download for Linux" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-Linux-334155?style=for-the-badge&logo=linux&logoColor=white"></a>
&nbsp;
<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-android.apk"><img alt="Download for Android" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-Android-16A34A?style=for-the-badge&logo=android&logoColor=white"></a>
<br>
<a href="https://github.com/supereigen/OrcaView/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/supereigen/OrcaView?label=release&style=flat-square&color=2563EB"></a>
<a href="https://github.com/supereigen/OrcaView/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/supereigen/OrcaView/ci.yml?branch=main&style=flat-square&label=CI"></a>
<img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Android-334155?style=flat-square">
<a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-334155?style=flat-square"></a>

<sub><a href="#功能">功能</a> · <a href="#下载安装">下载安装</a> · <a href="#快速上手">快速上手</a> · <a href="#支持格式">支持格式</a> · <a href="#开发">开发</a> · <a href="CHANGELOG.md">更新日志</a></sub>

<br><br>

<img src="assets/screenshots/hero.png" width="100%" alt="咖啡因的最高占据分子轨道及能级列表">

</div>

<br>

<table>
<tr>
<td width="33%" valign="top">

### 📂 拖入即看
<sub>拖入 <code>.out</code>、<code>.gbw</code>、<code>.cube</code> 等文件，自动识别计算类型并打开相应的分析页面。</sub>

</td>
<td width="33%" valign="top">

### 🔗 三维与数据联动
<sub>光谱、振动模式、轨道能级与三维结构相互联动，选中任一项即可定位。</sub>

</td>
<td width="33%" valign="top">

### ⚙️ 从编辑到监控
<sub>编辑分子、生成输入文件，在本机或超算集群上运行 ORCA，随时查看计算进度。</sub>

</td>
</tr>
</table>

> [!NOTE]
> **[OrcaView v1.1.7](https://github.com/supereigen/OrcaView/releases/tag/v1.1.7)** 是最新的 Windows 正式版。Linux 和 Android 仍为 v1.1.6。欢迎在 [Issues](https://github.com/supereigen/OrcaView/issues) 反馈问题或建议。

## 功能

### 分子轨道与分子表面
<sub>分子轨道、电子密度与分子表面的三维可视化。</sub>

<img src="assets/screenshots/orbital-styles.png" width="100%" alt="多种轨道渲染风格">

- **分子轨道**　按能级列表浏览轨道，可按 HOMO / LUMO 相对序号快速定位。开壳层计算可对照 α、β 轨道。
- **渲染风格**　内置多套轨道配色，可调整光照、透明度与剖切显示，并导出高清图片。
- **分子表面**　可从 Molden 波函数计算静电势（ESP），并映射到电子密度等值面。支持范德华表面、溶剂可及表面，也可载入外部 `.cube` 文件。

### 振动、光谱与电子性质
<sub>振动模式、各类光谱与电子结构性质的分析。</sub>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/vibration.png" alt="丙酮羰基伸缩振动的位移矢量"><br><sub><b>简正振动</b> · 振动动画与原子位移矢量显示</sub></td>
<td width="50%"><img src="assets/screenshots/charges.png" alt="原子电荷着色"><br><sub><b>电荷布居</b> · 按电荷着色并标注数值，支持多种电荷方案</sub></td>
</tr>
</table>

<img src="assets/screenshots/ir-spectrum.png" width="100%" alt="红外光谱联动">
<p align="center"><sub><b>红外光谱</b> · 点击谱峰查看对应的振动模式，可按置信度筛选归属或叠加实验谱</sub></p>

- **红外分析**　可在模拟透过率与吸光度之间切换。程序根据简正模式位移、局部结构和波数范围给出初步归属。匹配分数用于筛选候选，请结合动画复核。
- **光谱**　侧栏可预览 Raman、UV–Vis、ECD、VCD、NMR、XPS 和 XAS，双击打开完整谱图，调整展宽或导出矢量图。红外谱从振动页打开。
- **ORCA ESD**　从输出文件读取荧光、磷光速率及内嵌峰表。配套的 `.spectrum` 文件可显示吸收和发射连续谱，并按文件内容提供 FC、HT 分量。
- **热力学**　可在指定温度与压力下重新计算热力学量，支持准 RRHO 校正。
- **电子结构**　Mulliken、Löwdin、Hirshfeld、MBIS、NBO 等电荷与键级分析，以及 EPR、溶剂化、CASSCF 等结果。

### 分子编辑与片段库
<sub>经典工具盘 &nbsp;·&nbsp; 双列工具盘 &nbsp;·&nbsp; 横向编辑栏 &nbsp;·&nbsp; 竖向工具带 &emsp; <a href="docs/modeling-shortcuts.zh-CN.md#工具栏布局与轮盘">布局与轮盘 →</a></sub>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/modeling-triad.png" alt="双列工具盘与咖啡因分子上的变换万向节"><br><sub><b>变换万向节</b> · 沿坐标轴平移或旋转选中的原子与片段</sub></td>
<td width="50%"><img src="assets/screenshots/fragment-library.png" alt="右侧竖向工具带与片段库中的色氨酸位点预览"><br><sub><b>片段库</b> · 常用基团与配体一键添加，支持收藏与 η 配位</sub></td>
</tr>
</table>

<img src="assets/screenshots/element-wheel.png" width="100%" alt="咖啡因、底部常用元素栏与氮元素轮盘，外圈显示构型和常用官能团">
<p align="center"><sub><b>元素轮盘</b> · 指向 N，滑向构型或官能团。双击常用元素也能直接选用，可在设置中加入自己的片段</sub></p>

- **编辑模式**　常规模式点选工具，现代模式还可按住 <kbd>Tab</kbd> 或长按左键，用轮盘切换元素、构型和片段。
- **片段栏**　按类别查看常用片段，也可固定单个片段并沿用上次选择的连接位点。
- **导入结构式**　支持 SMILES、Molfile、SDF、CDXML、CDX，自动生成三维结构。
- **结构调整**　可设定键长、键角与二面角，支持点群识别与对称化。

### 输入生成与作业监控
<sub>本地任务 &nbsp;·&nbsp; SSH 输出文件 &nbsp;·&nbsp; SSH 作业队列 &emsp; <a href="docs/ssh-monitor.zh-CN.md">集群配置指南 →</a></sub>

<img src="assets/screenshots/job-monitor.png" width="100%" alt="锌卟啉几何优化的六张收敛曲线，分别显示能量、能量变化、均方根梯度、最大梯度、均方根步长和最大步长">

- **输入向导**　涵盖常见计算任务，提供计算模板与关键词说明，也可由已有输出文件生成输入文件。详见[基组选择](docs/ssh-monitor.zh-CN.md#基组选择)。
- **超算集群**　通过 SSH 提交作业、查看队列并跟踪 ORCA 输出。内置 Slurm、PBS、LSF 模板，也可自定义调度命令。
- **实时监控**　查看几何优化、SCF 收敛曲线和[频率计算进度](docs/ssh-monitor.zh-CN.md#频率计算进度)。选中优化步可联动三维结构。
- **ORCA 配套工具**　可在本机、WSL 或 SSH 集群上配置版本匹配的 `orca_2mkl`，将 GBW 转为 Molden 文件。还可使用 `orca_plot` 生成 Cube 文件。详见[波函数转换](docs/ssh-monitor.zh-CN.md#波函数转换)。

## 下载安装

| 平台 | 安装包 | 大小 | 安装方式 |
| :-- | :-- | :-: | :-- |
| Windows | [`win64-setup.exe`](https://github.com/supereigen/OrcaView/releases/download/v1.1.7/ORCA-View-v1.1.7-win64-setup.exe) | 55.2 MiB | 安装向导，**推荐** |
| Windows | [`win64-portable.zip`](https://github.com/supereigen/OrcaView/releases/download/v1.1.7/ORCA-View-v1.1.7-win64-portable.zip) | 50.4 MiB | 免安装，解压即用 |
| Linux | [`linux64-setup.tar.gz`](https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-linux64-setup.tar.gz) | 69.9 MiB | x86_64，含三套原生加速库 |
| Android | [`android.apk`](https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-android.apk) | 11.3 MiB | Android 8.0+，离线查看、编辑与超算 SSH 监控（不含本地计算） |

```bash
# Linux
tar -xzf ORCA-View-v1.1.6-linux64-setup.tar.gz
cd ORCA-View-v1.1.6-linux64-setup && ./setup.sh
```

> **Windows v1.1.7 · Linux v1.1.6 · Android v1.1.6**　其他版本见 [Releases](https://github.com/supereigen/OrcaView/releases)。

<details>
<summary>系统要求</summary>

- **Windows**　Windows 10 / 11 x64，显卡支持 OpenGL 2.1
- **Linux**　glibc ≥ 2.35，X11 或 Wayland 桌面，OpenGL 2.1（无独立显卡时自动使用软件渲染）
- **Android**　Android 8.0+（API 26+），支持 OpenGL ES 3.0。不含本地 ORCA 计算，通过 SSH/SFTP 连接超算集群
- **ORCA**　需自行从官方渠道获取，见文末[声明](#声明)
- 使用便携版即表示同意包内 `必读-README.txt` 中的条款

</details>

## 快速上手

1. **打开文件**　将 ORCA 输出文件或结构文件拖入主窗口。
2. **分析与出图**　在右侧面板切换分析页面，右键画布可导出 PNG、SVG 或 PDF。
3. **分子编辑**　在左栏选择「分子编辑」，首次进入可选布局与交互模式。按 <kbd>W</kbd> 调出万向节调整结构。
4. **提交与监控**　在「创建输入文件」中选择本机或 SSH，提交后从「作业监控」查看进度。

<details>
<summary>常用快捷键</summary>

| 操作 | 效果 |
| :-- | :-- |
| 左键拖动 | 旋转 |
| <kbd>Shift</kbd> + 左键 / 中键拖动 | 平移 |
| 滚轮 | 以光标为中心缩放 |
| <kbd>Ctrl</kbd> + 左键 | 点选或框选原子 |
| <kbd>Alt</kbd> + <kbd>Shift</kbd> + 左键拖动 | 平移单个原子（分子编辑模式） |
| <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + 左键拖动 | 旋转单个片段（分子编辑模式） |
| <kbd>W</kbd> | 调出或锁定万向节 |
| <kbd>G</kbd> / <kbd>H</kbd> | UFF 力场优化 / 自动补氢 |
| <kbd>Ctrl</kbd> + <kbd>X</kbd> | 剪切所选原子（分子编辑模式） |
| <kbd>Ctrl</kbd> + <kbd>W</kbd> | 关闭当前标签页 |
| <kbd>Ctrl</kbd> + <kbd>Tab</kbd> | 切换至下一个标签页 |
| 右键 | 上下文菜单 |

完整说明见 [docs/modeling-shortcuts.zh-CN.md](docs/modeling-shortcuts.zh-CN.md)。

</details>

## 支持格式

可解析 **ORCA 2.0 – 7.0** 各主版本系列的输出，自动识别 UTF-8 与 UTF-16 编码。回归实测覆盖 **22 个版本、374 个真实输出样例**。

| ORCA 主版本 | 回归实测版本 |
| :-- | :-- |
| 2.x | 2.6 · 2.8 · 2.9.0 · 2.9.1 |
| 3.x | 3.0.0 – 3.0.3 |
| 4.x | 4.1.0 – 4.2.1 |
| 5.x | 5.0.0 – 5.0.4 |
| 6.x | 6.0.0 – 6.1.1 |
| 7.x | 7.0.0 |

`.out` `.log` `.inp` `.gbw` `.molden` `.cube` `.hess` `.spectrum` `.spectrum.rootN` `.opt` `.trj`

**3D 坐标 / 结构文件**　`.xyz` `.pdb` `.cif` `.mol` `.sdf` · SMILES · CDXML · CDX

<details>
<summary>解析支持情况</summary>

<br>

| 状态 | 内容 |
| :-- | :-- |
| ✅ 支持 | 单点能、几何优化 / 过渡态、IRC、NEB、弛豫扫描、频率 / IR / Raman / VCD、热化学、TD-DFT / ECD、NMR、电荷与键级、偶极矩与极化率、EPR、AIMD、XAS / XPS、⟨S²⟩、CPCM / SMD、CASSCF |
| 🟡 初步支持 | NEVPT2、多步任务（`$new_job`）、SOC 吸收谱、ESD 磷光 |
| ⬜ 暂不支持 | 破对称 J、ZFS、Mössbauer / EFG、CHELPG / RESP、QM/MM、MECP |

</details>

## 开发

```powershell
git clone https://github.com/supereigen/OrcaView.git
Set-Location OrcaView
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe src/app/launcher.py
```

<sub>需要 Python ≥ 3.11（已在 3.12 上验证）。</sub>

<details>
<summary>测试与打包</summary>

```powershell
.\.venv\Scripts\python.exe tools/check_arch.py                                   # 架构边界检查
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1 -Python .\.venv\Scripts\python.exe    # 全量测试
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1             # 打包（需 pyinstaller，单文件安装程序需 VS 2022 C++）
```

</details>

<details>
<summary>目录结构</summary>

```text
src/
├── app/            主窗口与全局调度
├── core/           配置、双语文案、元素表、UI 令牌
├── display/        通用组件与三维视口
├── file_output/    图像 / 矢量 / 表格导出
├── parsing/        ORCA 2.0–7.0 及结构 / 波函数格式解析
├── modules/        24 个互相独立的功能模块
└── vendor/         渲染内核与 C++20 加速库（ov_ff / ov_iso / ov_ray）
assets/toolbar/     顶栏与左侧工具栏的 SVG 图标
tools/ · tests/ · docs/ · assets/ · installer/ · licenses/
```

</details>

在 Windows 上修改等值面或静电势内核后，用 x64 MSVC 开发者命令提示符运行 `src\vendor\orcaview\iso_native\build.cmd`。

提交 Pull Request 前，请先在本地跑通 `tools/run_tests.ps1`。

## 作者

| 作者 | 单位及联系方式 |
| :-- | :-- |
| **Mengyang Han** · [@WilliamWhite080808](https://github.com/WilliamWhite080808) | Tsinghua University · [hanmy26@mails.tsinghua.edu.cn](mailto:hanmy26@mails.tsinghua.edu.cn) |
| **Haozong Guan** · [@supereigen](https://github.com/supereigen) | Guizhou University · [ce.hzguan24@gzu.edu.cn](mailto:ce.hzguan24@gzu.edu.cn) |

## 许可

源码以 [MIT](LICENSE) 协议发布。发行包包含的第三方组件（PySide6 / Qt 6 为 LGPL-3.0，VisPy 和 NumPy 为 BSD-3-Clause 等）见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 声明

OrcaView 是独立的开源项目，与 FACCTs GmbH、Max-Planck-Institut für Kohlenforschung 及 ORCA 开发团队没有任何隶属、授权、赞助或背书关系。作者单位仅用于身份说明。

本项目不包含、不捆绑、不分发 ORCA 程序或其专有文件。请从官方渠道合法获取 ORCA 并遵守其 EULA，在发表前自行核验计算与解析结果。如发现版权或合规问题，请通过 [Issues](https://github.com/supereigen/OrcaView/issues) 或邮件联系作者。

**致谢**　感谢 ORCA 开发团队（F. Neese 及合作者）将 ORCA 免费提供给学术界。发表成果时，请按 [ORCA 官网](https://orca-programm.de/)的要求引用 ORCA。

---

<p align="center"><a href="#orcaview">返回顶部 ↑</a> &nbsp;·&nbsp; <a href="README.md">English</a></p>
