<p align="right">
  <a href="README.zh-CN.md" title="简体中文"><img src="assets/readme/lang-zh-CN.svg" alt="简体中文" width="116" height="30"></a>
</p>

<div align="center">

<img src="assets/readme/logo.png" width="76" alt="OrcaView">

# OrcaView

**Explore your ORCA calculations in 3D**<br>
<sub>Visualize results, edit molecules, and monitor jobs for ORCA 2.0–7.0.</sub>

<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-win64-setup.exe"><img alt="Download for Windows" src="https://img.shields.io/badge/Download-Windows-2563EB?style=for-the-badge&logo=windows&logoColor=white"></a>
&nbsp;
<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.5/ORCA-View-v1.1.5-linux64-setup.tar.gz"><img alt="Download for Linux" src="https://img.shields.io/badge/Download-Linux-334155?style=for-the-badge&logo=linux&logoColor=white"></a>
&nbsp;
<a href="https://github.com/supereigen/OrcaView/releases/download/v1.1.5/ORCA-View-v1.1.5-android.apk"><img alt="Download for Android" src="https://img.shields.io/badge/Download-Android-16A34A?style=for-the-badge&logo=android&logoColor=white"></a>
<br>
<a href="https://github.com/supereigen/OrcaView/releases/latest"><img alt="Release" src="https://img.shields.io/github/v/release/supereigen/OrcaView?label=release&style=flat-square&color=2563EB"></a>
<a href="https://github.com/supereigen/OrcaView/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/supereigen/OrcaView/ci.yml?branch=main&style=flat-square&label=CI"></a>
<img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20Android-334155?style=flat-square">
<a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-334155?style=flat-square"></a>

<sub><a href="#features">Features</a> · <a href="#downloads">Downloads</a> · <a href="#quick-start">Quick start</a> · <a href="#supported-formats">Supported formats</a> · <a href="#development">Development</a> · <a href="CHANGELOG.md">Changelog (Chinese)</a></sub>

<br><br>

<img src="assets/screenshots/hero.en.png" width="100%" alt="The highest occupied molecular orbital of caffeine and its position in the orbital energy list">

</div>

<br>

<table>
<tr>
<td width="33%" valign="top">

### 📂 Open a calculation
<sub>Drop an <code>.out</code>, <code>.gbw</code>, or <code>.cube</code> file into the window. OrcaView identifies the calculation and opens the relevant view.</sub>

</td>
<td width="33%" valign="top">

### 🔗 Link data to structure
<sub>Select an IR peak to animate its normal mode, or choose an orbital energy level to see the orbital on the molecule.</sub>

</td>
<td width="33%" valign="top">

### ⚙️ Run and monitor jobs
<sub>Edit a structure, prepare an input file, and follow the calculation on your computer or an HPC cluster over SSH.</sub>

</td>
</tr>
</table>

> [!NOTE]
> **[OrcaView v1.1.6](https://github.com/supereigen/OrcaView/releases/tag/v1.1.6)** is the latest Windows release. Linux and Android remain at v1.1.5. Report bugs or suggest features in [GitHub Issues](https://github.com/supereigen/OrcaView/issues).

## Features

### Molecular orbitals and surfaces

<img src="assets/screenshots/orbital-styles.png" width="100%" alt="Four rendering styles for molecular orbital isosurfaces">

- **Orbitals** — Browse energy levels, jump to the HOMO or LUMO, and locate nearby orbitals by relative index. Compare the α and β channels of open-shell calculations.
- **Rendering** — Adjust colors, lighting, opacity, and clipping. Export high-resolution images with a white or transparent background.
- **Surfaces** — Map electrostatic potential (ESP) onto an electron density isosurface using a Molden wavefunction. Display van der Waals and solvent-accessible surfaces, or load an external `.cube` file.

### Vibrations, spectra, and electronic properties

<table>
<tr>
<td width="50%"><img src="assets/screenshots/vibration.en.png" alt="Displacement vectors for a carbonyl stretching mode in acetone"><br><sub><b>Normal modes</b> · Animate vibrations and inspect atomic displacement vectors.</sub></td>
<td width="50%"><img src="assets/screenshots/charges.en.png" alt="Mulliken charges on the atoms of acetone"><br><sub><b>Charge populations</b> · Compare charge schemes using atom colors and numerical labels.</sub></td>
</tr>
</table>

<img src="assets/screenshots/ir-spectrum.en.png" width="100%" alt="Simulated IR transmittance of acetone with labeled bands and a sortable peak table">
<p align="center"><sub><b>IR assignments</b> · Select a peak to inspect its normal mode, adjust the confidence threshold, or overlay an experimental spectrum.</sub></p>

- **IR analysis** — View simulated transmittance or absorbance. Preliminary assignments use normal-mode displacements, local geometry, and wavenumber ranges. Use the score to filter candidates and verify each assignment against the animation.
- **Spectra** — Preview Raman, UV–Vis, ECD, VCD, NMR, XPS and XAS in the sidebar. Double-click to open the full plot, adjust line broadening or export vector graphics. Open IR from Vibrations.
- **ORCA ESD** — Inspect fluorescence and phosphorescence rates and embedded peaks in the output. Open matching `.spectrum` files for sampled absorption and emission curves, including FC and HT components when available.
- **Thermochemistry** — Recalculate thermodynamic quantities at a chosen temperature and pressure, including quasi-RRHO corrections.
- **Electronic structure** — Inspect Mulliken, Löwdin, Hirshfeld, MBIS, and NBO analyses, bond orders, EPR parameters, solvation results, and CASSCF data.

### Molecule editing and fragment library

<sub>Classic palette &nbsp;·&nbsp; Two columns &nbsp;·&nbsp; Horizontal bar &nbsp;·&nbsp; Vertical strip &emsp; <a href="docs/modeling-shortcuts.zh-CN.md#工具栏布局与轮盘">Layouts and radial menus (Chinese) →</a></sub>

<table>
<tr>
<td width="50%"><img src="assets/screenshots/modeling-triad.en.png" alt="Two-column toolbar and 3D transform gizmo on caffeine"><br><sub><b>Transform gizmo</b> · Move or rotate selected atoms and fragments along the coordinate axes.</sub></td>
<td width="50%"><img src="assets/screenshots/fragment-library.en.png" alt="Fragment library with an attachment site preview for L-tryptophan"><br><sub><b>Fragment library</b> · Pick an attachment site, save favorites, and add ligands with η coordination.</sub></td>
</tr>
</table>

<img src="assets/screenshots/element-wheel.en.png" width="100%" alt="Nitrogen geometries and functional groups in the element wheel above the horizontal toolbar">
<p align="center"><sub><b>Element wheel</b> · Point to N and move outward to choose a geometry or functional group. Double-click a pinned element to see its shortcuts. Add your own fragments in Settings.</sub></p>

- **Editing controls** — Click tools directly in either mode. In Modern mode, hover over a tool and hold <kbd>Tab</kbd> or the left mouse button to open its radial menu.
- **Fragments** — Browse common families, pin individual fragments, and reuse attachment sites.
- **Structure import** — Generate 3D structures from SMILES, Molfile, SDF, CDXML, or CDX.
- **Geometry** — Set bond lengths, angles, and dihedral angles. Identify a point group and symmetrize the structure.

### Input files and job monitoring

<sub>Local jobs &nbsp;·&nbsp; Remote output files &nbsp;·&nbsp; Cluster queues &emsp; <a href="docs/ssh-monitor.zh-CN.md">SSH setup guide (Chinese) →</a></sub>

<img src="assets/screenshots/job-monitor.en.png" width="100%" alt="Zinc porphyrin geometry optimization with six plots for energy, energy change, RMS and maximum gradients, and RMS and maximum steps">

- **Input wizard** — Start from a template or recover the original input from an ORCA output file. Search methods, select basis sets, and check keywords before submission. [Basis set guide (Chinese)](docs/ssh-monitor.zh-CN.md#基组选择)
- **HPC clusters** — Submit jobs over SSH, inspect the queue, and follow ORCA output. Use the Slurm, PBS, or LSF templates, or enter commands for your scheduler.
- **Live monitoring** — Follow geometry optimization, SCF convergence, and [frequency calculations (Chinese)](docs/ssh-monitor.zh-CN.md#频率计算进度). Select an optimization step to inspect the corresponding structure.
- **ORCA utilities** — To convert GBW files to Molden format, configure a compatible `orca_2mkl` locally, in WSL, or on an SSH cluster. You can also use `orca_plot` to generate cube files. [Conversion guide (Chinese)](docs/ssh-monitor.zh-CN.md#波函数转换)

## Downloads

| Platform | Package | Size | Installation |
| :-- | :-- | --: | :-- |
| Windows | [`win64-setup.exe`](https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-win64-setup.exe) | 55.1 MiB | **Recommended.** Run the installer for guided setup. |
| Windows | [`win64-portable.zip`](https://github.com/supereigen/OrcaView/releases/download/v1.1.6/ORCA-View-v1.1.6-win64-portable.zip) | 50.4 MiB | Extract the entire archive and run `ORCA-View.exe`. |
| Linux | [`linux64-setup.tar.gz`](https://github.com/supereigen/OrcaView/releases/download/v1.1.5/ORCA-View-v1.1.5-linux64-setup.tar.gz) | 69.5 MiB | x86-64, with native libraries for force fields, isosurfaces, and ray tracing. |
| Android | [`android.apk`](https://github.com/supereigen/OrcaView/releases/download/v1.1.5/ORCA-View-v1.1.5-android.apk) | 11.3 MiB | Android 8.0 or later. View and edit structures offline, or monitor cluster jobs over SSH. |

**Linux installation**

```bash
tar -xzf ORCA-View-v1.1.5-linux64-setup.tar.gz
cd ORCA-View-v1.1.5-linux64-setup && ./setup.sh
```

> **Windows v1.1.6 · Linux v1.1.5 · Android v1.1.5** · [All releases](https://github.com/supereigen/OrcaView/releases)

<details>
<summary>System requirements</summary>

- **Windows** — Windows 10 or 11, 64-bit, with OpenGL 2.1 support.
- **Linux** — glibc 2.35 or later, X11 or Wayland, and OpenGL 2.1. Software rendering is available on systems without a dedicated GPU.
- **Android** — Android 8.0 (API 26) or later with OpenGL ES 3.0. Run ORCA jobs on a cluster over SSH. Local ORCA execution and WSL are unavailable on Android.
- **ORCA** — Obtain ORCA separately from its official distribution channels to run calculations. See the [disclaimer](#disclaimer).
- Using the portable edition means accepting the terms in `必读-README.txt` included in the archive.

</details>

## Quick start

1. **Open a file.** Drag an ORCA output or molecular structure into the main window.
2. **Inspect a result.** Choose a tab in the right panel. Right-click the 3D view to export a PNG, SVG, or PDF.
3. **Edit a molecule.** Select the molecule editor in the left toolbar. Choose a layout and interaction mode on first use. Press <kbd>W</kbd> to move or rotate your selection with the gizmo.
4. **Run a calculation.** Create an input file, choose the local computer or an SSH profile, then submit the job and open the job monitor.

<details>
<summary>Keyboard and mouse shortcuts</summary>

| Action | Result |
| :-- | :-- |
| Left-drag | Rotate the view |
| <kbd>Shift</kbd> + left-drag or middle-drag | Pan |
| Scroll wheel | Zoom around the pointer |
| <kbd>Ctrl</kbd> + left-click or drag | Select atoms individually or by rectangle |
| <kbd>Alt</kbd> + <kbd>Shift</kbd> + left-drag | Move one atom in the editor |
| <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + left-drag | Rotate one fragment in the editor |
| <kbd>W</kbd> | Toggle the transform gizmo |
| <kbd>G</kbd> / <kbd>H</kbd> | Optimize with UFF / Add hydrogens |
| <kbd>Ctrl</kbd> + <kbd>X</kbd> | Cut selected atoms in the editor |
| <kbd>Ctrl</kbd> + <kbd>W</kbd> | Close the current tab |
| <kbd>Ctrl</kbd> + <kbd>Tab</kbd> | Switch to the next tab |
| Right-click | Open the context menu |

[Full keyboard and mouse guide (Chinese)](docs/modeling-shortcuts.zh-CN.md)

</details>

## Supported formats

OrcaView reads UTF-8 and UTF-16 output from **ORCA 2.0–7.0**. Regression tests cover **374 real output files from 22 versions**.

| ORCA series | Versions tested |
| :-- | :-- |
| 2.x | 2.6 · 2.8 · 2.9.0 · 2.9.1 |
| 3.x | 3.0.0 – 3.0.3 |
| 4.x | 4.1.0 – 4.2.1 |
| 5.x | 5.0.0 – 5.0.4 |
| 6.x | 6.0.0 – 6.1.1 |
| 7.x | 7.0.0 |

**Calculation files** · `.out` `.log` `.inp` `.gbw` `.molden` `.cube` `.hess` `.spectrum` `.spectrum.rootN` `.opt` `.trj`

**Molecular structures** · `.xyz` `.pdb` `.cif` `.mol` `.sdf` · SMILES · CDXML · CDX

<details>
<summary>Output parsing coverage</summary>

| Status | Calculation types and properties |
| :-- | :-- |
| ✅ Supported | Single-point energies, geometry and transition-state optimizations, IRC, NEB, relaxed scans, frequencies, IR, Raman, VCD, thermochemistry, TD-DFT, ECD, NMR, charges and bond orders, dipole moments and polarizabilities, EPR, AIMD, XAS, XPS, ⟨S²⟩, CPCM, SMD, CASSCF |
| 🟡 Partial | NEVPT2, multi-step jobs (`$new_job`), SOC absorption spectra, ESD phosphorescence |
| ⬜ Currently unsupported | Broken-symmetry exchange coupling (J), ZFS, Mössbauer parameters, EFG, CHELPG, RESP, QM/MM, MECP |

</details>

## Development

To run the Python desktop app from source on Windows, use Python 3.11 or later. The project has been tested with Python 3.12.

```powershell
git clone https://github.com/supereigen/OrcaView.git
Set-Location OrcaView
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints.txt
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe src/app/launcher.py
```

<details>
<summary>Tests and packaging</summary>

```powershell
# Check module boundaries
.\.venv\Scripts\python.exe tools/check_arch.py

# Run the full test suite
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\run_tests.ps1 -Python .\.venv\Scripts\python.exe

# Build the Windows packages
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

Packaging requires PyInstaller. The single-file installer also requires the Visual Studio 2022 C++ build tools.

</details>

<details>
<summary>Project layout</summary>

```text
src/
├── app/            Main window and application coordination
├── core/           Settings, translations, element data, and UI tokens
├── display/        Shared widgets and 3D viewport
├── file_output/    Image, vector, and table export
├── parsing/        ORCA output, structures, and wavefunctions
├── modules/        24 independent feature modules
└── vendor/         Rendering and native libraries (ov_ff, ov_iso, ov_ray)
assets/toolbar/     SVG icons for the top and left toolbars
tools/ · tests/ · docs/ · assets/ · installer/ · licenses/
```

</details>

After changing the isosurface or ESP engine on Windows, run `src\vendor\orcaview\iso_native\build.cmd` from an x64 MSVC Developer Command Prompt.

Run the full test suite locally before submitting a pull request.

## Authors

| Contributor | Affiliation and contact |
| :-- | :-- |
| **Mengyang Han** · [@WilliamWhite080808](https://github.com/WilliamWhite080808) | Tsinghua University · [hanmy26@mails.tsinghua.edu.cn](mailto:hanmy26@mails.tsinghua.edu.cn) |
| **Haozong Guan** · [@supereigen](https://github.com/supereigen) | Guizhou University · [ce.hzguan24@gzu.edu.cn](mailto:ce.hzguan24@gzu.edu.cn) |

## License

OrcaView is released under the [MIT License](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES.md) for bundled components, including PySide6 and Qt 6 (LGPL-3.0), VisPy and NumPy (BSD-3-Clause), and their license terms.

## Disclaimer

OrcaView is an independent open-source project. It has no affiliation with, authorization from, sponsorship by, or endorsement from FACCTs GmbH, the Max-Planck-Institut für Kohlenforschung, or the ORCA development team. Institutional affiliations identify the authors only.

OrcaView does not bundle or distribute ORCA binaries or proprietary files. Obtain ORCA from official channels and follow its EULA. Verify calculations and parsed results before publication. Please report copyright or compliance concerns through [Issues](https://github.com/supereigen/OrcaView/issues) or email the authors.

**Acknowledgments** — We thank F. Neese and the ORCA development team for making ORCA freely available to the academic community. Follow the [official ORCA citation instructions](https://orca-programm.de/) when publishing your work.

---

<p align="center"><a href="#orcaview">Back to top ↑</a> &nbsp;·&nbsp; <a href="README.zh-CN.md">简体中文</a></p>
