<div align="center">

<img src="assets/readme/logo.png" width="76" alt="OrcaView">

# OrcaView

**所算即所见**<br>
<sub>面向量子化学程序 ORCA 3.0 – 7.0 的可视化 · 建模 · 作业工作台</sub>

<a href="https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-win64-setup.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-Windows-2563EB?style=for-the-badge&logo=windows&logoColor=white"></a>
&nbsp;
<a href="https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-linux64-setup.tar.gz"><img alt="Download for Linux" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD-Linux-334155?style=for-the-badge&logo=linux&logoColor=white"></a>
<br>
<a href="https://github.com/supereigen/OrcaView/releases"><img alt="Release" src="https://img.shields.io/github/v/release/supereigen/OrcaView?include_prereleases&label=release&style=flat-square&color=2563EB"></a>
<a href="https://github.com/supereigen/OrcaView/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/supereigen/OrcaView/ci.yml?branch=main&style=flat-square&label=CI"></a>
<img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-334155?style=flat-square">
<a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-334155?style=flat-square"></a>

<sub><a href="#功能">功能</a> · <a href="#下载安装">下载安装</a> · <a href="#快速上手">快速上手</a> · <a href="#支持格式">支持格式</a> · <a href="#开发">开发</a> · <a href="CHANGELOG.md">更新日志</a></sub>

<br><br>

<img src="assets/screenshots/hero.png" width="100%" alt="OrcaView 主界面">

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

### ⚙️ 从建模到提交
<sub>结构搭建、输入文件生成、计算提交与进度查看，均可在同一软件中完成。</sub><br>
<sub><i>注：SSH 监控集群作业功能开发中</i></sub>

</td>
</tr>
</table>

> [!NOTE]
> OrcaView 目前是**公开测试版（v1.0.5）**，功能还在持续迭代。欢迎在 [Issues](https://github.com/supereigen/OrcaView/issues) 反馈问题或建议。

## 功能

### 分子轨道与分子表面
<sub>分子轨道、电子密度与分子表面的三维可视化。</sub>

<img src="assets/screenshots/orbital-styles.png" width="100%" alt="多种轨道渲染风格">

- **分子轨道**：按能级列表浏览轨道，可按 HOMO / LUMO 相对序号快速定位。
- **渲染风格**：内置多套轨道配色，可调整光照、透明度与剖切显示，并导出高清图片。
- **分子表面**：支持静电势（ESP）、范德华表面与溶剂可及表面，也可载入外部 `.cube` 文件。

### 振动、光谱与电子性质
<sub>振动模式、各类光谱与电子结构性质的分析。</sub>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/vibration.png" alt="简正振动与位移箭头"><br><sub><b>简正振动</b> · 振动动画与原子位移矢量显示</sub></td>
<td width="50%"><img src="assets/screenshots/charges.png" alt="原子电荷着色"><br><sub><b>原子电荷</b> · 按电荷着色并标注数值，支持多种电荷方案</sub></td>
</tr>
</table>

<img src="assets/screenshots/ir-spectrum.png" width="100%" alt="红外光谱联动">
<p align="center"><sub><b>光谱联动</b> · 点击谱峰即可查看对应的振动模式，支持叠加实验谱</sub></p>

- **光谱**：IR、Raman、UV-Vis、ECD、VCD、NMR、荧光、XPS、XAS，可设置展宽并导出矢量图。
- **热力学**：可在指定温度与压力下重新计算热力学量，支持准 RRHO 校正。
- **电子结构**：Mulliken、Löwdin、Hirshfeld、MBIS、NBO 等电荷与键级分析，以及 EPR、溶剂化、CASSCF 等结果。

### 三维建模与片段库
<sub>分子结构的搭建、修改与预优化。</sub>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/modeling-triad.png" alt="三维变换万向节"><br><sub><b>变换万向节</b> · 沿坐标轴平移或旋转选中的原子与片段</sub></td>
<td width="50%"><img src="assets/screenshots/fragment-library.png" alt="片段库"><br><sub><b>片段库</b> · 常用基团与配体一键添加，支持收藏与 η 配位</sub></td>
</tr>
</table>

- **导入结构式**：支持 SMILES、Molfile、SDF、CDXML、CDX，自动生成三维结构。
- **结构调整**：可设定键长、键角与二面角，支持点群识别与对称化。

### 输入生成与作业监控
<sub>输入文件生成、计算提交与运行进度查看。</sub>

<img src="assets/screenshots/job-monitor.png" width="100%" alt="实时作业监控">

- **输入向导**：涵盖常见计算任务，提供计算模板与关键词说明，也可由已有输出文件生成输入文件。
- **实时监控**：显示几何优化与 SCF 收敛曲线及运行日志，选中任一步即可查看对应的三维结构。
- **ORCA 配套工具**：可调用本机已安装的 `orca_2mkl`、`orca_plot` 等程序，支持 WSL。

## 下载安装

| 平台 | 安装包 | 大小 | |
| :-- | :-- | :-: | :-- |
| Windows | [`win64-setup.exe`](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-win64-setup.exe) | 51 MB | 安装向导，**推荐** |
| Windows | [`win64-portable.zip`](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-win64-portable.zip) | 48 MB | 免安装，解压即用 |
| Linux | [`linux64-setup.tar.gz`](https://github.com/supereigen/OrcaView/releases/download/v1.0.5/ORCA-View-v1.0.5-linux64-setup.tar.gz) | 68 MB | x86_64 |

```bash
# Linux
tar -xzf ORCA-View-v1.0.5-linux64-setup.tar.gz
cd ORCA-View-v1.0.5-linux64-setup && ./setup.sh
```

<details>
<summary>系统要求</summary>

- **Windows**：Windows 10 / 11 x64，显卡支持 OpenGL 2.1
- **Linux**：glibc ≥ 2.35，X11 或 Wayland 桌面，OpenGL 2.1（无独立显卡时自动使用软件渲染）
- **ORCA**：需自行从官方渠道获取，见文末[声明](#声明)
- 使用便携版即表示同意包内 `必读-README.txt` 中的条款

</details>

## 快速上手

1. **打开文件**：将 ORCA 输出文件或结构文件拖入主窗口。
2. **分析与出图**：在右侧面板切换分析页面，右键画布可导出 PNG、SVG 或 PDF。
3. **建模与计算**：在左栏点击「建模」搭建结构，按 <kbd>W</kbd> 调出万向节进行调整，再点击「创建输入文件」提交计算。

<details>
<summary>常用快捷键</summary>

| 操作 | 效果 |
| :-- | :-- |
| 左键拖动 | 旋转 |
| <kbd>Shift</kbd> + 左键 / 中键拖动 | 平移 |
| 滚轮 | 以光标为中心缩放 |
| <kbd>Ctrl</kbd> + 左键 | 点选或框选原子 |
| <kbd>Alt</kbd> + <kbd>Shift</kbd> + 左键拖动 | 平移单个原子（建模模式） |
| <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + 左键拖动 | 旋转单个片段（建模模式） |
| <kbd>W</kbd> | 调出或锁定万向节 |
| <kbd>G</kbd> / <kbd>H</kbd> | UFF 力场优化 / 自动补氢 |
| 右键 | 上下文菜单 |

完整说明见 [docs/modeling-shortcuts.zh-CN.md](docs/modeling-shortcuts.zh-CN.md)。

</details>

## 支持格式

可解析 ORCA 3.0 – 7.0 中大部分常见计算任务类型的输出，并自动识别 UTF-8 和 UTF-16 编码。

`.out` `.log` `.inp` `.gbw` `.molden` `.cube` `.hess` `.opt` `.trj`

**3D 坐标 / 结构文件**：`.xyz` `.pdb` `.cif` `.mol` `.sdf` · SMILES · CDXML · CDX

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
git clone https://github.com/supereigen/OrcaView.git && cd OrcaView
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt -c constraints.txt
$env:PYTHONPATH = "src"; .\.venv\Scripts\python src/app/launcher.py
```

<sub>需要 Python ≥ 3.11（已在 3.12 上验证）。</sub>

<details>
<summary>测试与打包</summary>

```powershell
.\.venv\Scripts\python tools/check_arch.py                                   # 架构边界检查
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1    # 全量测试
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1             # 打包（需 pyinstaller；单文件安装程序需 VS 2022 C++）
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
├── parsing/        ORCA 3.0–7.0 及结构 / 波函数格式解析
├── modules/        24 个互相独立的功能模块
└── vendor/         渲染内核与 C++20 加速库（ov_ff / ov_iso）
tools/ · tests/ · docs/ · assets/ · installer/ · licenses/
```

</details>

提交 Pull Request 前，请先在本地跑通 `tools/run_tests.ps1`。

## 作者

| | |
| :-- | :-- |
| **Mengyang Han** · [@WilliamWhite080808](https://github.com/WilliamWhite080808) | Tsinghua University · [hanmy26@mails.tsinghua.edu.cn](mailto:hanmy26@mails.tsinghua.edu.cn) |
| **Haozong Guan** · [@supereigen](https://github.com/supereigen) | Guizhou University · [ce.hzguan24@gzu.edu.cn](mailto:ce.hzguan24@gzu.edu.cn) |

## 许可

源码以 [MIT](LICENSE) 协议发布。发行包包含的第三方组件（PySide6 / Qt 6 为 LGPL-3.0，VisPy 和 NumPy 为 BSD-3-Clause 等）见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

---

<a id="声明"></a>
<sub>

**声明**：OrcaView 是独立的开源项目，与 FACCTs GmbH、Max-Planck-Institut für Kohlenforschung 及 ORCA 开发团队没有任何隶属、授权、赞助或背书关系。本项目不包含、不捆绑、不分发 ORCA 程序或其专有文件。请从官方渠道合法获取 ORCA 并遵守其 EULA，在发表前自行核验计算与解析结果。如发现版权或合规问题，请通过 Issues 或邮箱联系我们，我们会尽快处理。

**Disclaimer**: OrcaView is an independent open-source project, not affiliated with, endorsed or sponsored by FACCTs GmbH, the Max-Planck-Institut für Kohlenforschung, or the ORCA development team (affiliations are for identification only). It does not include or distribute any ORCA binaries. Obtain ORCA from official channels, comply with its EULA, and verify all results before publication.

**致谢**：感谢 ORCA 开发团队（F. Neese 及合作者）将 ORCA 免费提供给学术界。发表成果时，请按 [ORCA 官网](https://orca-programm.de/)的要求引用 ORCA。

</sub>
