# ORCA 6 回归测试数据来源（CC BY 4.0）

本目录中的 ORCA 6.1.1 输出 / 输入文件原样取自以下公开数据集，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 许可再分发，仅作为解析器回归测试数据使用，未作任何修改（仅重命名）。

| 本仓库文件 | 原始文件 | 数据集 |
| :--- | :--- | :--- |
| `h2o_opt_freq_b3lyp.out` / `.inp` | `water.out` | Ali, Shahid. *DFT input and output files for: A Comprehensive DFT Investigation of PVA/CA/H₃PO₄ Membrane Systems*. Zenodo. doi:[10.5281/zenodo.19033500](https://doi.org/10.5281/zenodo.19033500) |
| `c2h9o5p_sp_b3lyp.out` / `.inp` | `calcB_ELF.out` | 同上 |
| `tpe_tda_camb3lyp.out` | `source_orca/tddft/TPE_reference_tddft.out` | Tat, Sana. *Substituent Effects on the Electronic Excitations of Tetraphenylethylene Derivatives: An Exploratory DFT/TD-DFT and NTO Study*. Zenodo. doi:[10.5281/zenodo.23344777](https://doi.org/10.5281/zenodo.23344777) |
| `tpe_meta_cn_tda_camb3lyp.out` | `source_orca/tddft/TPE_meta_CN_tddft.out` | 同上 |

其余许可尚未逐一核实的第三方样例不入库：放在 `tests/data/external/ORCA-Database/`（已在 `.gitignore` 中忽略）即可启用扩展回归测试，缺失时相关用例自动跳过。
