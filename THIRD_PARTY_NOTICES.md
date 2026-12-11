# 第三方组件声明（Third-Party Notices）

ORCA View 本身以 MIT 协议发布（见 `LICENSE`）。发行包（便携 ZIP 与单文件自解压 EXE）中随附以下第三方组件，它们各自遵循原始许可证；许可证全文位于发行包 `_internal/licenses/` 目录（源码仓库 `licenses/` 目录）。

| 组件 | 版本 | 许可证 | 许可证文本 | 源码 |
| :--- | :--- | :--- | :--- | :--- |
| Python 运行时 | 3.12.9 | PSF License 2.0 | `Python-PSF-LICENSE.txt` | https://www.python.org/downloads/source/ |
| Qt for Python（PySide6 / Shiboken6）及 Qt 6 运行库 | 6.11.0 | GNU LGPL v3（以动态链接方式使用） | `LGPL-3.0.txt`、`GPL-3.0.txt` | https://code.qt.io/cgit/pyside/pyside-setup.git/ 、https://download.qt.io/official_releases/qt/ |
| VisPy | 0.17.0 | BSD 3-Clause | `VisPy-LICENSE.txt` | https://github.com/vispy/vispy |
| NumPy（含其随附的 OpenBLAS、LAPACK Lite、GCC 运行库等） | 2.5.5 | BSD 3-Clause；随附组件见文本内逐项声明 | `NumPy-LICENSE.txt` | https://github.com/numpy/numpy |
| freetype-py | 2.5.1 | BSD 3-Clause | `freetype-py-LICENSE.txt` | https://github.com/rougier/freetype-py |
| FreeType（freetype-py 随附的 `libfreetype.dll`） | 随 freetype-py 2.5.1 | FreeType License（FTL）或 GPL v2（二选一，本项目选择 FTL） | 见 https://freetype.org/license.html | https://freetype.org/download.html |
| kiwisolver | 1.5.1 | BSD 3-Clause | `kiwisolver-LICENSE.txt` | https://github.com/nucleic/kiwi |
| hsluv | 5.0.5 | MIT | `hsluv-LICENSE.txt` | https://github.com/hsluv/hsluv-python |
| packaging | 26.4 | Apache-2.0 或 BSD 2-Clause（二选一，本项目选择 BSD） | `packaging-LICENSE.BSD.txt` | https://github.com/pypa/packaging |
| Microsoft Visual C++ 运行库（`VCRUNTIME140*.dll`、`ucrtbase.dll`、`api-ms-win-*.dll`） | — | Microsoft 可再分发组件许可 | — | 随 Visual Studio / Windows SDK 分发 |

## 关于 LGPL 组件（Qt / PySide6）

- ORCA View 仅以**动态链接**方式使用 Qt 与 PySide6，未修改其源码。相应的动态库位于发行包 `_internal/PySide6/` 与 `_internal/shiboken6/` 目录。
- 依据 LGPL v3 第 4 节，您可以用自行编译、版本兼容的 Qt / PySide6 动态库替换上述目录中的同名文件，以运行修改后的版本；本项目的全部源码（含构建脚本 `build.ps1`）在 https://github.com/supereigen/OrcaView 公开，可据此重新打包。
- Qt 与 PySide6 的对应源码可从上表链接获取；如需获取与发行包完全一致版本的源码副本，可在仓库 Issues 中提出。

## 关于 FreeType

FreeType 的部分代码版权归 The FreeType Project 所有（https://freetype.org）。按 FTL 要求在此声明：

> Portions of this software are copyright © The FreeType Project (https://freetype.org). All rights reserved.

## 测试数据

`tests/data/orca6/` 中的 ORCA 输出文件按 CC BY 4.0 再分发，来源与署名见 `tests/data/orca6/ATTRIBUTION.md`；该目录不随发行包分发。
