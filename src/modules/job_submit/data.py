# -*- coding: utf-8 -*-
"""job_submit.data —— 作业提交对话框用的静态清单（方法 / 基组 / 溶剂 / 收敛预设）。

EULA 红线：这里只内置「基组名称 / 家族 / 可用性」这类元数据，
绝不内置任何基组参数定义（指数 / 收缩系数等）。基组参数一律走
用户本机 ORCA 库或 BSE 定义文件导入（见 dialog.py 的自定义基组窗口）。

清单来源：ORCA 用户手册确认可用的常用项；`基组大全.xlsx` 批量扩展后置。
"""
from __future__ import annotations

from core.i18n import tr

# ---------------------------------------------------------------- ORCA 版本元数据
ORCA_VERSIONS: list[tuple[str, str]] = [
    (tr("ORCA 7.0（最新）"), "7.0"),
    ("ORCA 6.1", "6.1"),
    ("ORCA 6.0", "6.0"),
    ("ORCA 5.0", "5.0"),
]
DEFAULT_ORCA_VERSION = "7.0"


def orca_version_tuple(ver: str | None) -> tuple[int, int]:
    """将版本串（如 '7.0.0' / '6.1' / '5.0.4'）解析为 (major, minor) 元组。"""
    s = str(ver or DEFAULT_ORCA_VERSION).strip()
    nums: list[int] = []
    for tok in s.split(".")[:2]:
        digits = "".join(c for c in tok if c.isdigit())
        if digits:
            nums.append(int(digits))
    if not nums:
        return (7, 0)
    if len(nums) == 1:
        return (nums[0], 0)
    return (nums[0], nums[1])


def normalize_orca_version(ver: str | None) -> str:
    """将检测到的原始 ORCA 版本串规范化为受支持的选项键。"""
    if not ver:
        return DEFAULT_ORCA_VERSION
    major, minor = orca_version_tuple(ver)
    if major >= 7:
        return "7.0"
    if major == 6:
        return "6.1" if minor >= 1 else "6.0"
    return "5.0"


def version_supports(selected_ver: str | None, min_ver: str | None) -> bool:
    """判断 selected_ver 是否满足最小版本要求 min_ver。"""
    if not min_ver:
        return True
    return orca_version_tuple(selected_ver) >= orca_version_tuple(min_ver)


# ---------------------------------------------------------------- 方法
# (方法名, 是否「一体化/复合」方法)
# 复合方法自带基组（GFN-xTB / GFN-FF / r2SCAN-3c / *-3c 等），无需另选基组。
# 方法：DFT 泛函（ORCA 手册表 3.1~3.9）+ HF/后 HF/半经验。复合方法（*-3c/GFN-xTB/GFN-FF）自带基组。
# 方法：DFT 泛函（ORCA 手册表 3.1~3.9）+ HF/后 HF/半经验。复合方法（*-3c/GFN-xTB/GFN-FF）自带基组。
METHODS: list[tuple[str, bool]] = [
    ("HFS", False),
    ("LDA", False),
    ("LSD", False),
    ("VWN", False),
    ("VWN5", False),
    ("VWN3", False),
    ("PWLDA", False),
    ("BP86", False),
    ("BLYP", False),
    ("OLYP", False),
    ("GLYP", False),
    ("XLYP", False),
    ("PW91", False),
    ("MPWPW", False),
    ("MPWLYP", False),
    ("PBE", False),
    ("RPBE", False),
    ("REVPBE", False),
    ("RPW86PBE", False),
    ("PWP", False),
    ("B97-3C", True),
    ("B97M-V", False),
    ("B97M-D3BJ", False),
    ("B97M-D4", False),
    ("SCANFUNC", False),
    ("RSCAN", False),
    ("R2SCAN", False),
    ("M06L", False),
    ("TPSS", False),
    ("REVTPSS", False),
    ("R2SCAN-3C", True),
    ("B1LYP", False),
    ("B3LYP", False),
    ("O3LYP", False),
    ("X3LYP", False),
    ("B1P86", False),
    ("B3P86", False),
    ("B3PW91", False),
    ("PW1PW", False),
    ("MPW1PW", False),
    ("MPW1LYP", False),
    ("PBE0", False),
    ("REVPBE0", False),
    ("REVPBE38", False),
    ("BHANDHLYP", False),
    ("M06", False),
    ("M062X", False),
    ("PW6B95", False),
    ("TPSSH", False),
    ("TPSS0", False),
    ("Skala", False),
    ("R2SCANH", False),
    ("R2SCAN0", False),
    ("R2SCAN50", False),
    ("PBEH-3C", True),
    ("B3LYP-3C", True),
    ("WB97", False),
    ("WB97X", False),
    ("WB97X-V", False),
    ("WB97X-D3", False),
    ("WB97X-D3BJ", False),
    ("WB97X-D4", False),
    ("WB97X-D4REV", False),
    ("CAM-B3LYP", False),
    ("LC-BLYP", False),
    ("LC-PBE", False),
    ("WB97M-V", False),
    ("WB97M-D3BJ", False),
    ("WB97M-D4", False),
    ("WB97M-D4REV", False),
    ("WR2SCAN", False),
    ("SURFF", True),
    ("WB97X-3C", True),
    ("DSD-PBEB95", False),
    ("B2PLYP", False),
    ("mPW2PLYP", False),
    ("B2GP-PLYP", False),
    ("B2K-PLYP", False),
    ("B2T-PLYP", False),
    ("B2NC-PLYP", False),
    ("PWPB95", False),
    ("PBE-QIDH", False),
    ("PBE0-DH", False),
    ("R2SCAN-CIDH", False),
    ("R2SCAN-QIDH", False),
    ("R2SCAN0-2", False),
    ("R2SCAN0-DH", False),
    ("PR2SCAN50", False),
    ("PR2SCAN69", False),
    ("KPR2SCAN50", False),
    ("SCS-PBE-QIDH", False),
    ("SOS-PBE-QIDH", False),
    ("SCS-B2GP-PLYP21", False),
    ("SOS-B2GP-PLYP21", False),
    ("WB97X-2", False),
    ("WPR2SCAN50", False),
    ("RSX-QIDH", False),
    ("RSX-0DH", False),
    ("WB2PLYP", False),
    ("WB2GP-PLYP", False),
    ("WB88PP86", False),
    ("WPBEPP86", False),
    ("SCS-WB2GP-PLYP", False),
    ("SOS-WB2GP-PLYP", False),
    ("SCS-RSX-QIDH", False),
    ("SOS-RSX-QIDH", False),
    ("SCS-WB88PP86", False),
    ("SOS-WB88PP86", False),
    ("SCS-WPBEPP86", False),
    ("SOS-WPBEPP86", False),
    ("HF", False),
    ("HF-3c", True),
    ("MP2", False),
    ("F12-MP2", False),
    ("RI-MP2", False),
    ("RIJKMP2", False),
    ("DLPNO-MP2", False),
    ("CCSD", False),
    ("CCSD(T)", False),
    ("DLPNO-CCSD(T)", False),
    ("AM1", False),
    ("PM3", False),
    ("PM6", False),
    ("MNDO", False),
    ("MNDOD", False),
    ("GFN0-xTB", True),
    ("GFN1-xTB", True),
    ("GFN2-xTB", True),
    ("g-xTB", True),
    ("GFN-FF", True),
    # 多参考方法（一般用不到，低调放末尾）
    ("CASSCF", False),
    ("RASSCF", False),
    ("NEVPT2", False),
    ("CASPT2", False),
    ("DMRG", False),
    ("MRCI", False),
    ("FCI", False),
    ("MR-EOM-CC", False),
]


_EXTRA_METHODS = """
B3LYP/G PZ81 B97 COACH WB97M(2) DSD-BLYP DSD-PBEP86 DSD-BLYP/2013 DSD-PBEP86/2013
REVDSD-PBEP86/2021 REVDSD-PBEP86-D4/2021 REVDOD-PBEP86/2021 REVDOD-PBEP86-D4/2021
SCS-B2PLYP21 SOS-B2PLYP21 DLPNO-CCSD DLPNO-CCSD(T1) SCS-MP2 MP3 MP4 CC2 CC3 CCSDT
CISD CISDT QCISD CEPA/1 CPF RI-RPA FIC-NEVPT2 DLPNO-NEVPT2 QD-NEVPT2 CASPT2-K
ORMAS DDCI3 ROCIS ROCIS/DFT EOM-CCSD STEOM-CCSD DLPNO-STEOM-CCSD
"""
METHODS.extend((key, False) for key in _EXTRA_METHODS.split())
METHODS.extend((key, True) for key in ("ZINDO/1","ZINDO/2","ZINDO/S","ZNDDO/1","ZNDDO/2"))
_NO_BASIS = {"AM1", "PM3", "PM6", "MNDO", "MNDOD"}


def method_is_composite(name: str) -> bool:
    if name in _NO_BASIS:
        return True
    for m, composite in METHODS:
        if m == name:
            return composite
    return False


# ---------------------------------------------------------------- 基组
# 家族 -> [基组名]（每个家族一个二级下拉）
BASIS_FAMILIES: list[tuple[str, list[str]]] = [
    ("def2 (Ahlrichs)", ["def2-ECP", "def2-QZVP", "def2-QZVPD", "def2-QZVPP", "def2-QZVPPD", "def2-SV(P)", "def2-SVP", "def2-SVPD", "def2-TZVP", "def2-TZVPD", "def2-TZVPP", "def2-TZVPPD", "def2-mTZVP", "def2-mTZVPP"]),
    ("Pople", ["3-21G", "6-31++G**", "6-31+G*", "6-31+G**", "6-311++G(2d,2p)", "6-311++G(3df,3pd)", "6-311++G**", "6-311+G(2d,p)", "6-311+G*", "6-311+G**", "6-311G", "6-311G(2df,2pd)", "6-311G(d,p)", "6-311G*", "6-311G**", "6-31G", "6-31G(d,p)", "6-31G*", "6-31G**"]),
    ("Dunning cc-pVnZ", ["aug-cc-pCV5Z", "aug-cc-pCVDZ", "aug-cc-pCVQZ", "aug-cc-pCVTZ", "aug-cc-pV5Z", "aug-cc-pV6Z", "aug-cc-pV7Z", "aug-cc-pVDZ", "aug-cc-pVQZ", "aug-cc-pVTZ", "aug-cc-pwCV5Z", "aug-cc-pwCVDZ", "aug-cc-pwCVQZ", "aug-cc-pwCVTZ", "cc-pCV5Z", "cc-pCVDZ", "cc-pCVQZ", "cc-pCVTZ", "cc-pV5Z", "cc-pV6Z", "cc-pVDZ", "cc-pVQZ", "cc-pVTZ", "cc-pwCV5Z", "cc-pwCVDZ", "cc-pwCVQZ", "cc-pwCVTZ"]),
    ("Dunning cc-pVnZ-DK", ["aug-cc-pV5Z-DK", "aug-cc-pVDZ-DK", "aug-cc-pVQZ-DK", "aug-cc-pVTZ-DK", "aug-cc-pwCV5Z-DK", "aug-cc-pwCVQZ-DK", "aug-cc-pwCVTZ-DK", "cc-pV5Z-DK", "cc-pVDZ-DK", "cc-pVQZ-DK", "cc-pVTZ-DK", "cc-pwCV5Z-DK", "cc-pwCVQZ-DK", "cc-pwCVTZ-DK"]),
    ("Jensen pcseg", ["aug-pc-0", "aug-pc-1", "aug-pc-2", "aug-pc-3", "aug-pc-4", "aug-pcH-1", "aug-pcH-2", "aug-pcH-3", "aug-pcH-4", "aug-pcJ-0", "aug-pcJ-1", "aug-pcJ-2", "aug-pcJ-3", "aug-pcJ-4", "aug-pcSseg-0", "aug-pcSseg-1", "aug-pcSseg-2", "aug-pcSseg-3", "aug-pcSseg-4", "aug-pcseg-0", "aug-pcseg-1", "aug-pcseg-2", "aug-pcseg-3", "aug-pcseg-4", "pc-0", "pc-1", "pc-2", "pc-3", "pc-4", "pcH-1", "pcH-2", "pcH-3", "pcH-4", "pcJ-0", "pcJ-1", "pcJ-2", "pcJ-3", "pcJ-4", "pcSseg-0", "pcSseg-1", "pcSseg-2", "pcSseg-3", "pcSseg-4", "pcseg-0", "pcseg-1", "pcseg-2", "pcseg-3", "pcseg-4"]),
    ("ANO", ["ANO-RCC-MB", "ano-pV5Z", "ano-pVDZ", "ano-pVQZ", "ano-pVTZ", "aug-ano-pV5Z", "aug-ano-pVDZ", "aug-ano-pVQZ", "aug-ano-pVTZ", "saug-ano-pV5Z", "saug-ano-pVDZ", "saug-ano-pVQZ", "saug-ano-pVTZ"]),
    ("Truhlar（calendar）", ["apr-cc-pV(Q+d)Z", "jul-cc-pV(D+d)Z", "jul-cc-pV(Q+d)Z", "jul-cc-pV(T+d)Z", "jun-cc-pV(D+d)Z", "jun-cc-pV(Q+d)Z", "jun-cc-pV(T+d)Z", "maug-cc-pV(D+d)Z", "maug-cc-pV(Q+d)Z", "maug-cc-pV(T+d)Z", "may-cc-pV(Q+d)Z", "may-cc-pV(T+d)Z"]),
    ("Sapporo", ["Sapporo-DZP-2012", "Sapporo-QZP-2012", "Sapporo-TZP-2012"]),
    ("Dunning F12", [f"cc-pV{size}Z{pp}-F12" for pp in ("","-PP") for size in "DTQ"]),
    ("Ahlrichs dhf（相对论）", ["dhf-ECP", "dhf-QZVP", "dhf-QZVPP", "dhf-SV(P)", "dhf-SVP", "dhf-TZVP", "dhf-TZVPP"]),
    ("Lehtola HGBS", ["AHGBS-5", "AHGBS-7", "AHGBS-9", "AHGBSP1-5", "AHGBSP1-7", "AHGBSP1-9", "AHGBSP2-5", "AHGBSP2-7", "AHGBSP2-9", "AHGBSP3-5", "AHGBSP3-7", "AHGBSP3-9", "HGBS-5", "HGBS-7", "HGBS-9", "HGBSP1-5", "HGBSP1-7", "HGBSP1-9", "HGBSP2-5", "HGBSP2-7", "HGBSP2-9", "HGBSP3-5", "HGBSP3-7", "HGBSP3-9"]),
    ("Huzinaga", ["MIDI", "MINI"]),
    ("STO", ["STO-3G"]),
    ("UGBS", ["UGBS"]),
    (
        tr("ORCA 7 扩展 / 特化基组"),
        [
            "MP-SVP", "DH-SVPD", "qavg-vSZPs",
            "pecS-1", "pecS-2", "aug-pecS-1", "aug-pecS-2",
            "pecJ-1", "pecJ-2",
            "SIGMADZ2", "SIGMATZ2", "SIGMAQZ2",
            "aug-SIGMADZ2", "aug-SIGMATZ2", "aug-SIGMAQZ2",
        ],
    ),
]

DEFAULT_BASIS = "def2-SVP"


def basis_family_index(basis: str) -> int:
    for i, (_fam, names) in enumerate(BASIS_FAMILIES):
        if basis in names:
            return i
    return 0  # 兜底：def2 (Ahlrichs) 家族


# 高频溶剂快捷标签
QUICK_SOLVENTS: tuple[str, ...] = (
    "Water", "DCM", "Acetonitrile", "THF", "DMSO", "Toluene", "Methanol", "Chloroform",
)


# ---------------------------------------------------------------- 辅助基组
# ORCA 6.1, tables 2.37 and 2.21. PP orbital bases carry the matching ECP.
F12_AUX = {f"cc-pV{size}Z{suffix}-F12-{fit}": f"cc-pV{size}Z{suffix}-F12"
           for size in "DTQ" for suffix,fit in (("","CABS"),("","OptRI"),("-PP","OptRI"))}
AUX_BASES: list[str] = [
    *F12_AUX,
    "def2/J", "def2/JK", "ma-def2/J", "def2-TZVPP/C", "cc-pVTZ/C",
    "cc-pVQZ/C", "aug-cc-pVTZ/C", "cc-pVTZ/JK", "cc-pVQZ/JK", "AutoAux",
]


# ---------------------------------------------------------------- 溶剂
SOLVENT_MODELS: list[str] = ["", "CPCM", "SMD"]

SOLVENTS: list[str] = [
    "Water", "Methanol", "Ethanol", "DMSO", "Chloroform", "Toluene",
    "THF", "DiethylEther", "Hexane", "Acetonitrile", "Acetone", "Benzene",
    "DCM", "Pyridine", "DMF", "Nitromethane", "EthylAcetate", "Heptane",
    "Cyclohexane", "CCl4",
]

# 溶剂中文名与物理常数（静态介电常数 ε、光学折射率 n）
SOLVENT_INFO: dict[str, tuple[str, float, float]] = {
    "Water": (tr("水"), 80.40, 1.333),
    "Methanol": (tr("甲醇"), 32.63, 1.329),
    "Ethanol": (tr("乙醇"), 24.30, 1.361),
    "DMSO": (tr("二甲基亚砜"), 47.20, 1.479),
    "Chloroform": (tr("三氯甲烷"), 4.90, 1.446),
    "Toluene": (tr("甲苯"), 2.40, 1.497),
    "THF": (tr("四氢呋喃"), 7.25, 1.407),
    "DiethylEther": (tr("乙醚"), 4.30, 1.353),
    "Hexane": (tr("正己烷"), 1.89, 1.375),
    "Acetonitrile": (tr("乙腈"), 36.60, 1.344),
    "Acetone": (tr("丙酮"), 20.70, 1.359),
    "Benzene": (tr("苯"), 2.28, 1.501),
    "DCM": (tr("二氯甲烷"), 9.08, 1.424),
    "Pyridine": (tr("吡啶"), 12.50, 1.510),
    "DMF": (tr("二甲基甲酰胺"), 38.30, 1.430),
    "Nitromethane": (tr("硝基甲烷"), 38.20, 1.382),
    "EthylAcetate": (tr("乙酸乙酯"), 6.02, 1.372),
    "Heptane": (tr("正庚烷"), 1.92, 1.388),
    "Cyclohexane": (tr("环己烷"), 2.02, 1.426),
    "CCl4": (tr("四氯化碳"), 2.24, 1.460),
}

# ORCA 6 几何优化收敛等级对应 5 项精确阈值（单位：Eh / Eh·Bohr⁻¹ / Bohr）
OPT_PRESET_THRESHOLDS: dict[str, dict[str, float]] = {
    "none": {
        "energy": 5e-6, "maxgrad": 3e-4, "rmsgrad": 1e-4, "maxstep": 4e-3, "rmsstep": 2e-3,
    },
    "LooseOpt": {
        "energy": 3e-5, "maxgrad": 2e-3, "rmsgrad": 5e-4, "maxstep": 1e-2, "rmsstep": 7e-3,
    },
    "TightOpt": {
        "energy": 1e-6, "maxgrad": 1e-4, "rmsgrad": 3e-5, "maxstep": 1e-3, "rmsstep": 6e-4,
    },
    "VeryTightOpt": {
        "energy": 2e-7, "maxgrad": 3e-5, "rmsgrad": 8e-6, "maxstep": 2e-4, "rmsstep": 1e-4,
    },
}


# ---------------------------------------------------------------- 网格精度（ORCA 5/6 DefGrid 优先，兼容旧 GridX）
GRID_LEVELS: list[str] = [
    "", "DefGrid1", "DefGrid2", "DefGrid3",
    "GridX1", "GridX2", "GridX3", "GridX4", "GridX5",
    "GridX6", "GridX7", "GridX8", "GridX9", "FinalGrid",
]


# ---------------------------------------------------------------- 对称性 / 点群
SYMMETRY: list[tuple[str, str]] = [
    ("自动判断", ""),
    ("UseSym", "UseSym"),
    ("C1", "C1"),
    ("Ci", "Ci"),
    ("Cs", "Cs"),
    ("C2", "C2"),
    ("C2v", "C2v"),
    ("C2h", "C2h"),
    ("C3v", "C3v"),
    ("D2", "D2"),
    ("D2h", "D2h"),
    ("D3h", "D3h"),
    ("Td", "Td"),
    ("Oh", "Oh"),
    ("Cinfv", "Cinfv"),
    ("Dinfh", "Dinfh"),
]


# ---------------------------------------------------------------- 任务种类（按常用频率排序，对照 ORCA 6.1.1 官方手册）
# (显示名, 关键字, 数据键)
TASKS: list[tuple[str, str, str]] = [
    ("单点能 SP", "", "sp"),
    ("几何优化 Opt", "Opt", "opt"),
    ("振动频率 Freq", "Freq", "freq"),
    ("优化 + 频率 Opt Freq", "Opt Freq", "optfreq"),
    ("过渡态优化 OptTS", "OptTS", "optts"),
    (tr("过渡态 + 频率 OptTS Freq"), "OptTS Freq", "opttsfreq"),
    ("反应路径 IRC", "IRC", "irc"),
    ("柔性扫描 Scan", "Opt", "scan"),
    (tr("扫描并寻过渡态 ScanTS"), "ScanTS", "scants"),
    ("激发态 TD-DFT", "", "tddft"),
    ("核磁共振 NMR", "NMR", "nmr"),
    (tr("数值频率 NumFreq"), "NumFreq", "numfreq"),
    (tr("优化 + 数值频率 Opt NumFreq"), "Opt NumFreq", "optnumfreq"),
    ("过渡态路径 NEB-TS", "NEB-TS", "neb"),
    (tr("爬坡弹性带 NEB-CI"), "NEB-CI", "nebci"),
    (tr("笛卡尔优化 COpt"), "COpt", "copt"),
    (tr("大分子优化 L-Opt"), "L-Opt", "lopt"),
    (tr("仅优化氢原子 L-OptH"), "L-OptH", "lopth"),
    (tr("全局构象搜索 GOAT"), "GOAT", "goat"),
    (tr("圆锥交叉优化 CI-OPT"), "CI-OPT", "optci"),
    (tr("最小能量交叉点 OptMECP"), "OptMECP", "optmecp"),
]

# ---------------------------------------------------------------- ORCA 6.1.1 扩展关键词清单
DISPERSION_OPTIONS: list[tuple[str, str]] = [
    (tr("沿用方法默认"), ""),
    ("D3BJ", "D3BJ"),
    ("D4", "D4"),
    ("D3ZERO", "D3ZERO"),
    ("NL", "NL"),
    ("SCNL", "SCNL"),
]

REFERENCE_TYPES: list[tuple[str, str]] = [
    (tr("自动（默认）"), ""),
    ("RKS", "RKS"),
    ("UKS", "UKS"),
    ("ROKS", "ROKS"),
    ("RHF", "RHF"),
    ("UHF", "UHF"),
    ("ROHF", "ROHF"),
]

RI_OPTIONS: list[tuple[str, str]] = [
    (tr("默认自动"), ""),
    ("RIJCOSX", "RIJCOSX"),
    ("RI-J", "RI-J"),
    ("RIJONX", "RIJONX"),
    ("RIJK", "RIJK"),
    ("NORI", "NORI"),
]

RELATIVISTIC_OPTIONS: list[tuple[str, str]] = [
    (tr("无（非相对论）"), ""),
    ("ZORA", "ZORA"),
    ("DKH2", "DKH2"),
    ("X2C", "X2C"),
    ("DLU-X2C", "DLU-X2C"),
]

PNO_LEVELS: list[tuple[str, str]] = [
    (tr("默认"), ""),
    ("LoosePNO", "LoosePNO"),
    ("NormalPNO", "NormalPNO"),
    ("TightPNO", "TightPNO"),
    ("VeryTightPNO", "VeryTightPNO"),
]

GEOM_STEP_ALGOS: list[tuple[str, str]] = [
    (tr("默认步长算法"), ""),
    (tr("有理函数优化"), "rfo"),
    (tr("分区有理函数"), "prfo"),
    (tr("拟牛顿步"), "qn"),
]

GEOM_UPDATERS: list[tuple[str, str]] = [
    (tr("默认更新器"), ""),
    ("BFGS", "BFGS"),
    ("Bofill", "Bofill"),
    ("Powell", "Powell"),
]

GEOM_COORDSYS: list[tuple[str, str]] = [
    (tr("默认坐标系"), ""),
    (tr("冗余内坐标"), "redundant"),
    (tr("笛卡尔坐标"), "cartesian"),
]

GEOM_INHESS_OPTIONS: list[tuple[str, str]] = [
    (tr("默认模型矩阵"), ""),
    (tr("初始精确二阶导数"), "calc_hess"),
    ("Almloef", "Almloef"),
    ("Lindh", "Lindh"),
    ("Schlegel", "Schlegel"),
    ("Swart", "Swart"),
    ("unit", "unit"),
    ("XTB2", "XTB2"),
    ("XTB1", "XTB1"),
    ("GFNFF", "GFNFF"),
    (tr("读取外部二阶导数文件"), "Read"),
]

SCF_STRATEGIES: list[tuple[str, str]] = [
    (tr("默认策略"), ""),
    ("SmartSCF", "SmartSCF"),
    ("SmartSCF(AH)", "SmartSCF(AH)"),
    ("SmartSCF(BFGS)", "SmartSCF(BFGS)"),
    ("SlowConv", "SlowConv"),
    ("VerySlowConv", "VerySlowConv"),
    ("KDIIS", "KDIIS"),
    ("SOSCF", "SOSCF"),
    ("NoSOSCF", "NoSOSCF"),
    ("TRAH", "TRAH"),
    ("AutoTRAH", "AutoTRAH"),
    ("NoTRAH", "NoTRAH"),
]

# 各功能/方法/基组对最低 ORCA 版本的约束（未列名默认 5.0+ 通用）
TASK_MIN_VERSION: dict[str, str] = {
    "goat": "6.0",
    "optci": "6.0",
}

METHOD_MIN_VERSION: dict[str, str] = {
    "COACH": "7.0", "B97": "7.0", "PZ81": "6.1", "WB97M(2)": "6.1",
    "REVDSD-PBEP86/2021": "6.1", "REVDSD-PBEP86-D4/2021": "6.1",
    "REVDOD-PBEP86/2021": "6.1", "REVDOD-PBEP86-D4/2021": "6.1",
    "Skala": "7.0",
    "SURFF": "7.0",
    "g-xTB": "7.0",
    "RIJKMP2": "7.0",
    "WB97X-D4REV": "6.1",
    "WB97M-D4REV": "6.1",
    "WR2SCAN": "6.1",
    "R2SCANH": "6.0",
    "R2SCAN0": "6.0",
    "R2SCAN50": "6.0",
    "R2SCAN-CIDH": "6.0",
    "R2SCAN-QIDH": "6.0",
    "R2SCAN0-2": "6.0",
    "R2SCAN0-DH": "6.0",
    "PR2SCAN50": "6.0",
    "PR2SCAN69": "6.0",
    "KPR2SCAN50": "6.0",
    "WPR2SCAN50": "6.0",
    "WB2PLYP": "6.0",
    "WB2GP-PLYP": "6.0",
    "WB88PP86": "6.0",
    "WPBEPP86": "6.0",
}

BASIS_MIN_VERSION: dict[str, str] = {
    "MP-SVP": "7.0",
    "DH-SVPD": "7.0",
    "qavg-vSZPs": "7.0",
    "pecS-1": "7.0",
    "pecS-2": "7.0",
    "aug-pecS-1": "7.0",
    "aug-pecS-2": "7.0",
    "pecJ-1": "7.0",
    "pecJ-2": "7.0",
    "SIGMADZ2": "7.0",
    "SIGMATZ2": "7.0",
    "SIGMAQZ2": "7.0",
    "aug-SIGMADZ2": "7.0",
    "aug-SIGMATZ2": "7.0",
    "aug-SIGMAQZ2": "7.0",
}

BASIS_FAMILY_MIN_VERSION: dict[str, str] = {
    tr("ORCA 7 扩展 / 特化基组"): "7.0",
}

SCF_STRATEGY_MIN_VERSION: dict[str, str] = {
    "SmartSCF": "7.0",
    "SmartSCF(AH)": "7.0",
    "SmartSCF(BFGS)": "7.0",
}

RELATIVISTIC_MIN_VERSION: dict[str, str] = {
    "X2C": "6.0",
    "DLU-X2C": "6.0",
}

SCF_GUESSES: list[tuple[str, str]] = [
    (tr("默认初猜"), ""),
    ("PModel", "PModel"),
    ("PAtom", "PAtom"),
    ("Hueckel", "Hueckel"),
    ("OneElec", "OneElec"),
    ("MORead", "MORead"),
    ("NoAutoStart", "NoAutoStart"),
]

PRINT_LEVELS: list[tuple[str, str]] = [
    (tr("默认详略"), ""),
    ("MiniPrint", "MiniPrint"),
    ("NormalPrint", "NormalPrint"),
    ("LargePrint", "LargePrint"),
]

IRC_DIRECTIONS: list[tuple[str, str]] = [
    (tr("双向追踪（默认）"), ""),
    (tr("仅正向追踪"), "forward"),
    (tr("仅逆向追踪"), "backward"),
]

IRC_INITHESS: list[tuple[str, str]] = [
    (tr("默认（自动）"), ""),
    (tr("解析二阶导数"), "calc_anfreq"),
    (tr("数值二阶导数"), "calc_numfreq"),
    (tr("读取外部二阶导数文件"), "read"),
]

QUICK_EXTRA_KEYWORDS: list[tuple[str, str]] = [
    ("EField", tr("均匀电场，按 X、Y、Z 输入原子单位分量")),
    ("SmearTemp", tr("电子占据展宽温度（K）")),
    ("QField", tr("四极电场，输入六个独立分量")),
    ("AutoAux", tr("自动生成拟合辅助基组")),
    ("SlowConv", tr("慢收敛阻尼 SCF")),
    ("KDIIS", tr("KDIIS 加速收敛")),
    ("NoAutoStart", tr("忽略已有 .gbw 重新初猜")),
    ("KeepDens", tr("保留电子密度文件")),
    ("PrintMOs", tr("输出分子轨道系数")),
    ("PrintBasis", tr("输出完整基组信息")),
    ("MBIS", tr("MBIS 原子电荷")),
    ("Hirshfeld", tr("Hirshfeld 电荷分析")),
    ("CHELPG", tr("CHELPG 静电势拟合电荷")),
    ("Mayer", tr("Mayer 键级分析")),
    ("AIM", tr("输出 .wfx 供波函数分析")),
    ("NPA", tr("自然布居分析，需配置 NBO")),
    ("NBO", tr("自然键轨道分析，需配置 NBO")),
    ("SOSCF", tr("启用二阶自洽场收敛")),
    ("NoSOSCF", tr("禁用二阶自洽场收敛")),
    ("TRAH", tr("信赖域增广海森矩阵优化")),
    ("NoTRAH", tr("禁用自动 TRAH")),
    ("VerySlowConv", tr("为难收敛体系增强阻尼")),
    ("NoSym", tr("关闭对称性处理")),
    ("AllPop", tr("输出全部布居分析")),
    ("Mass2016", tr("2016 同位素精确质量")),
    ("NoFrozenCore", tr("全电子相关（不冻结内层）")),
    ("NumGrad", tr("强制数值梯度")),
    ("StabilityAnalysis", tr("波函数稳定性检查")),
]

# ---------------------------------------------------------------- 预设模板（一键填充）
# (显示名, {method, basis, task, dispersion?, solvent_model?, solvent?})
PRESETS: list[tuple[str, dict]] = [
    ("r²SCAN-3c · 快速优化 + 频率", {"method": "R2SCAN-3C", "basis": None, "task": "optfreq"}),
    ("B3LYP-D3BJ / def2-SVP · 几何优化", {"method": "B3LYP", "basis": "def2-SVP", "task": "opt", "dispersion": "D3BJ"}),
    ("B3LYP-D3BJ / def2-TZVP · 优化 + 频率", {"method": "B3LYP", "basis": "def2-TZVP", "task": "optfreq", "dispersion": "D3BJ"}),
    ("PBE0-D3BJ / def2-TZVP · 单点能", {"method": "PBE0", "basis": "def2-TZVP", "task": "sp", "dispersion": "D3BJ"}),
    ("ωB97X-D3 / def2-TZVP · 高精度单点", {"method": "WB97X-D3", "basis": "def2-TZVP", "task": "sp"}),
    ("B3LYP-D3BJ / def2-SVP · 过渡态 OptTS", {"method": "B3LYP", "basis": "def2-SVP", "task": "optts", "dispersion": "D3BJ"}),
    (tr("B3LYP-D3BJ / def2-SVP · 过渡态 + 频率 OptTS Freq"), {"method": "B3LYP", "basis": "def2-SVP", "task": "opttsfreq", "dispersion": "D3BJ"}),
    ("CAM-B3LYP / def2-TZVP · TD-DFT 激发态", {"method": "CAM-B3LYP", "basis": "def2-TZVP", "task": "tddft"}),
    ("DLPNO-CCSD(T) / cc-pVTZ · 高精度单点", {"method": "DLPNO-CCSD(T)", "basis": "cc-pVTZ", "task": "sp"}),
    ("GFN2-xTB · 极速半经验优化", {"method": "GFN2-xTB", "basis": None, "task": "opt"}),
]

# ---------------------------------------------------------------- 按任务类型常用计算模板（方法与基组页顶部）
# 每项: (显示名, {method, basis, dispersion?, def2j?}) — 仅填充方法/基组/色散，不覆盖用户已选任务类型
TASK_METHOD_TEMPLATES: dict[str, list[tuple[str, dict]]] = {
    "opt": [
        (tr("常用 · r²SCAN-3c（快速几何优化）"), {"method": "R2SCAN-3C", "basis": None, "dispersion": ""}),
        (tr("常用 · B3LYP-D3BJ / def2-SVP（有机小分子优化）"), {"method": "B3LYP", "basis": "def2-SVP", "dispersion": "D3BJ"}),
        (tr("高精度 · B3LYP-D3BJ / def2-TZVP"), {"method": "B3LYP", "basis": "def2-TZVP", "dispersion": "D3BJ"}),
        (tr("配合物 · PBE0-D3BJ / def2-TZVP（过渡金属）"), {"method": "PBE0", "basis": "def2-TZVP", "dispersion": "D3BJ"}),
        (tr("弱相互作用 · ωB97X-D3 / def2-TZVP"), {"method": "WB97X-D3", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("极速预优化 · GFN2-xTB（超大体系）"), {"method": "GFN2-xTB", "basis": None, "dispersion": ""}),
    ],
    "sp": [
        (tr("常用 · ωB97M-V / def2-TZVPP（高精度单点能）"), {"method": "WB97M-V", "basis": "def2-TZVPP", "dispersion": ""}),
        (tr("常用 · ωB97X-D3 / def2-TZVP"), {"method": "WB97X-D3", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("配合物 · PBE0-D3BJ / def2-TZVP"), {"method": "PBE0", "basis": "def2-TZVP", "dispersion": "D3BJ"}),
        (tr("经典 · B3LYP-D3BJ / def2-TZVPP"), {"method": "B3LYP", "basis": "def2-TZVPP", "dispersion": "D3BJ"}),
        (tr("金标准 · DLPNO-CCSD(T) / cc-pVTZ（耦合簇）"), {"method": "DLPNO-CCSD(T)", "basis": "cc-pVTZ", "dispersion": ""}),
        (tr("快速 · r²SCAN-3c"), {"method": "R2SCAN-3C", "basis": None, "dispersion": ""}),
    ],
    "freq": [
        (tr("常用 · r²SCAN-3c（快速频率与热化学）"), {"method": "R2SCAN-3C", "basis": None, "dispersion": ""}),
        (tr("常用 · B3LYP-D3BJ / def2-SVP（有机振动频率）"), {"method": "B3LYP", "basis": "def2-SVP", "dispersion": "D3BJ"}),
        (tr("高精度 · PBE0-D3BJ / def2-TZVP"), {"method": "PBE0", "basis": "def2-TZVP", "dispersion": "D3BJ"}),
        (tr("高精度 · ωB97X-D3 / def2-TZVP"), {"method": "WB97X-D3", "basis": "def2-TZVP", "dispersion": ""}),
    ],
    "ts": [
        (tr("常用 · B3LYP-D3BJ / def2-SVP（过渡态初搜）"), {"method": "B3LYP", "basis": "def2-SVP", "dispersion": "D3BJ"}),
        (tr("反应能垒 · M062X-D3ZERO / def2-TZVP"), {"method": "M062X", "basis": "def2-TZVP", "dispersion": "D3ZERO"}),
        (tr("高精度 · ωB97X-D3 / def2-TZVP"), {"method": "WB97X-D3", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("快速 · r²SCAN-3c（大体系过渡态 / 路径）"), {"method": "R2SCAN-3C", "basis": None, "dispersion": ""}),
        (tr("配合物 · PBE0-D3BJ / def2-SVP"), {"method": "PBE0", "basis": "def2-SVP", "dispersion": "D3BJ"}),
    ],
    "tddft": [
        (tr("常用 · CAM-B3LYP / def2-TZVP（长程校正激发态）"), {"method": "CAM-B3LYP", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("电荷转移 · ωB97X-D3 / def2-TZVP"), {"method": "WB97X-D3", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("发色团 · PBE0 / def2-TZVP"), {"method": "PBE0", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("常规局部激发 · B3LYP / def2-TZVP"), {"method": "B3LYP", "basis": "def2-TZVP", "dispersion": ""}),
        (tr("快速预估 · PBE0 / def2-SVP"), {"method": "PBE0", "basis": "def2-SVP", "dispersion": ""}),
    ],
    "nmr": [
        (tr("常用 · PBE0-D3BJ / def2-TZVP（核磁屏蔽）"), {"method": "PBE0", "basis": "def2-TZVP", "dispersion": "D3BJ"}),
        (tr("核磁专用基组 · B3LYP / pcSseg-2"), {"method": "B3LYP", "basis": "pcSseg-2", "dispersion": ""}),
        (tr("快速预估 · TPSS / def2-TZVP"), {"method": "TPSS", "basis": "def2-TZVP", "dispersion": ""}),
    ],
    "goat": [
        (tr("常用 · GFN2-xTB（全局构象搜索）"), {"method": "GFN2-xTB", "basis": None, "dispersion": ""}),
        (tr("极速力场 · GFN-FF（柔性大分子）"), {"method": "GFN-FF", "basis": None, "dispersion": ""}),
        (tr("DFT 精修 · r²SCAN-3c"), {"method": "R2SCAN-3C", "basis": None, "dispersion": ""}),
    ],
}

_TASK_TEMPLATE_FAMILY: dict[str, str] = {
    "opt": "opt", "optfreq": "opt", "optnumfreq": "opt", "copt": "opt", "lopt": "opt", "lopth": "opt",
    "scan": "opt", "optmecp": "opt",
    "sp": "sp",
    "freq": "freq", "numfreq": "freq",
    "optts": "ts", "opttsfreq": "ts", "scants": "ts", "irc": "ts", "neb": "ts", "nebci": "ts",
    "tddft": "tddft", "optci": "tddft",
    "nmr": "nmr",
    "goat": "goat",
}


def recommended_templates_for_task(task_key: str) -> list[tuple[str, dict]]:
    """按计算任务类型返回常用计算模板清单。"""
    fam = _TASK_TEMPLATE_FAMILY.get((task_key or "opt").strip().lower(), "opt")
    return list(TASK_METHOD_TEMPLATES.get(fam, TASK_METHOD_TEMPLATES["opt"]))

# ---------------------------------------------------------------- 多任务串联预设（$new_job）
MULTI_JOB_PRESETS: list[tuple[str, list[dict]]] = [
    (
        tr("优化+频率 → 高精度单点"),
        [
            {"title": "Step 1: Opt Freq", "method": "B3LYP", "basis": "def2-SVP", "task": "optfreq", "dispersion": "D3BJ"},
            {"title": "Step 2: High-level SP", "method": "WB97X-D3", "basis": "def2-TZVP", "task": "sp", "inherit_geometry": True},
        ],
    ),
    (
        tr("过渡态+频率 → 高精度单点"),
        [
            {"title": "Step 1: OptTS Freq", "method": "B3LYP", "basis": "def2-SVP", "task": "opttsfreq", "dispersion": "D3BJ"},
            {"title": "Step 2: High-level SP", "method": "WB97X-D3", "basis": "def2-TZVP", "task": "sp", "inherit_geometry": True},
        ],
    ),
    (
        tr("优化+频率 → 激发态计算"),
        [
            {"title": "Step 1: Opt Freq", "method": "B3LYP", "basis": "def2-SVP", "task": "optfreq", "dispersion": "D3BJ"},
            {"title": "Step 2: TD-DFT", "method": "CAM-B3LYP", "basis": "def2-TZVP", "task": "tddft", "nroots": 10, "inherit_geometry": True},
        ],
    ),
    (
        tr("优化+频率 → 核磁共振"),
        [
            {"title": "Step 1: Opt Freq", "method": "B3LYP", "basis": "def2-SVP", "task": "optfreq", "dispersion": "D3BJ"},
            {"title": "Step 2: NMR", "method": "PBE0", "basis": "def2-TZVP", "task": "nmr", "dispersion": "D3BJ", "inherit_geometry": True},
        ],
    ),
]


# 基组元素覆盖元数据（从基组大全.xlsx 提取）：{基组名: '元素,元素,...'}。
# 用于提交前校验：当前分子的元素必须都在所选基组覆盖范围内（否则重元素缺基组会算错）。
BASIS_ELEMENTS: dict[str, str] = {"ANO-RCC-MB": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm", "MINI": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "STO-3G": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe", "3-21G": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs", "6-31+G*": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "6-31G": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "6-31G*": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "def2-SV(P)": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "MIDI": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Al,Si,P,S,Cl,Ar,K,Cs", "pc-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr", "pcseg-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcSseg-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "6-311+G*": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "6-311G": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr,I", "6-311G*": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr,I", "aug-pc-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr", "aug-pcseg-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcSseg-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "def2-mTZVP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr", "pcJ-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-pcJ-0": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "6-31+G**": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "6-31G(d,p)": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "6-31G**": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "ano-pVDZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "ano-pVTZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pVDZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pVDZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "def2-mTZVPP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr", "def2-SVP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "jul-cc-pV(D+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "jun-cc-pV(D+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "maug-cc-pV(D+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "pc-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcseg-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcSseg-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "Sapporo-DZP-2012": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe", "6-31++G**": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "6-311+G(2d,p)": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "6-311+G**": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "6-311G(d,p)": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr,I", "6-311G**": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Ga,Ge,As,Se,Br,Kr,I", "def2-TZVP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "saug-ano-pVDZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "6-311++G**": "H,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "def2-SVPD": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "aug-ano-pVDZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-cc-pVDZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-cc-pVDZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pc-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcseg-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcSseg-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pVDZ-F12": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "def2-TZVPD": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "HGBS-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "6-311++G(2d,2p)": "H,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca", "pcH-1": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "pcJ-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "AHGBS-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "6-311G(2df,2pd)": "H,He,Li,Be,B,C,N,O,F,Ne,K,Ca", "aug-pcH-1": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "aug-pcJ-1": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pVTZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pVTZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd", "def2-TZVPP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "jul-cc-pV(T+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "jun-cc-pV(T+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "maug-cc-pV(T+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "may-cc-pV(T+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "pc-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcseg-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcSseg-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "Sapporo-TZP-2012": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe", "HGBS-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "saug-ano-pVTZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "AHGBS-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "def2-TZVPPD": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "6-311++G(3df,3pd)": "H,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pVTZ-F12": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "UGBS": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pu,Am,Cf,Es,Fm,Md,No,Lr", "aug-ano-pVTZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-cc-pVTZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-cc-pVTZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd", "aug-pc-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcseg-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcSseg-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "HGBS-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "pcJ-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "AHGBS-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "pcH-2": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "HGBSP1-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "ano-pV5Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "ano-pVQZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "apr-cc-pV(Q+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-ano-pV5Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-ano-pVQZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pVQZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pVQZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "def2-QZVP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "def2-QZVPP": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "jul-cc-pV(Q+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "jun-cc-pV(Q+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "maug-cc-pV(Q+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "may-cc-pV(Q+d)Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "Sapporo-QZP-2012": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe", "saug-ano-pV5Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "saug-ano-pVQZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-pcJ-2": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "def2-QZVPD": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "def2-QZVPPD": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "pcseg-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcSseg-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcH-2": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "cc-pVQZ-F12": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "pc-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "AHGBSP1-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "pcJ-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "HGBSP1-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "aug-cc-pVQZ": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-cc-pVQZ-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcH-3": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "aug-pcseg-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcSseg-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pc-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "HGBSP2-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP1-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "cc-pV5Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pV5Z-DK": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcJ-3": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "pcseg-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "pcSseg-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcH-3": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "pc-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "HGBSP1-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP2-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "pcJ-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "pcH-4": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "AHGBSP1-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "aug-cc-pV5Z": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-cc-pV5Z-DK": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "HGBSP3-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "HGBSP2-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "aug-pcseg-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pcSseg-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "aug-pc-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr", "cc-pV6Z": "H,He,Be,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "aug-pcJ-4": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-pcH-4": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "AHGBSP2-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP3-5": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "aug-cc-pV6Z": "H,He,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "HGBSP2-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "HGBSP3-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP2-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP3-7": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "HGBSP3-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "AHGBSP3-9": "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,K,Ca,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Ga,Ge,As,Se,Br,Kr,Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn,Fr,Ra,Ac,Th,Pa,U,Np,Pu,Am,Cm,Bk,Cf,Es,Fm,Md,No,Lr,Rf,Db,Sg,Bh,Hs,Mt,Ds,Rg,Cn,Nh,Fl,Mc,Lv,Ts,Og", "cc-pCVDZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca", "aug-cc-pCVDZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pCVTZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca", "aug-cc-pCVTZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pCVQZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca", "aug-cc-pCVQZ": "Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "cc-pwCVDZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "aug-cc-pwCVDZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar", "cc-pwCVTZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "aug-cc-pwCVTZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "cc-pwCVQZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Br", "aug-cc-pwCVQZ": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Br", "cc-pCV5Z": "B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar,Ca", "cc-pwCV5Z": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "aug-cc-pCV5Z": "B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar", "aug-cc-pwCV5Z": "B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar,Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "aug-cc-pV7Z": "B,C,N,O,F,Ne", "cc-pwCVTZ-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd", "aug-cc-pwCVTZ-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd", "cc-pwCVQZ-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "aug-cc-pwCVQZ-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "cc-pwCV5Z-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "aug-cc-pwCV5Z-DK": "Sc,Ti,V,Cr,Mn,Fe,Co,Ni,Cu,Zn", "def2-ECP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,La,Ce,Pr,Nd,Pm,Sm,Eu,Gd,Tb,Dy,Ho,Er,Tm,Yb,Lu,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-ECP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-SV(P)": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-SVP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-TZVP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-TZVPP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-QZVP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn", "dhf-QZVPP": "Rb,Sr,Y,Zr,Nb,Mo,Tc,Ru,Rh,Pd,Ag,Cd,In,Sn,Sb,Te,I,Xe,Cs,Ba,Hf,Ta,W,Re,Os,Ir,Pt,Au,Hg,Tl,Pb,Bi,Po,At,Rn"}

F12_PP_ELEMENTS = "Ga,Ge,As,Se,Br,Kr,In,Sn,Sb,Te,I,Xe,Tl,Pb,Bi,Po,At,Rn"
for _orbital in F12_AUX.values():
    if "-PP-" in _orbital:
        BASIS_ELEMENTS[_orbital]=F12_PP_ELEMENTS
F12_AUX_ELEMENTS = {
    name: F12_PP_ELEMENTS if "-PP-" in name else
    ("H,B,C,N,O,F,Ne,Al,Si,P,S,Cl,Ar" if name.endswith("CABS") else
     "H,He,Li,Be,B,C,N,O,F,Ne,Na,Mg,Al,Si,P,S,Cl,Ar")
    for name in F12_AUX
}


def basis_covers(basis: str, symbols) -> tuple[bool, list[str]]:
    """校验基组覆盖：返回 (是否全部覆盖, 缺失元素列表)。symbols 为元素符号序列。"""
    els = BASIS_ELEMENTS.get(basis)
    if not els:
        return True, []  # 未知基组不拦截（自定义基组走单独路径）
    covered = set(els.split(","))
    missing = []
    for s in symbols:
        cap = s.capitalize()
        if cap not in covered and cap not in missing:
            missing.append(cap)
    return (not missing), missing


def version_message(terms, current, required):
    """The target is a file setting. Never change it without a deliberate choice."""
    from core.i18n import tr

    if isinstance(terms, str):
        terms = [terms]
    terms = list(dict.fromkeys(terms))
    names = "、".join(terms)
    if len(terms) > 1:
        return tr(
            "ORCA {current} 不支持以下关键词：{terms}。改用 ORCA {required}？",
            current=current,
            terms=", ".join(terms),
            required=required,
        )
    return tr(
        "ORCA {current} 不支持“{term}”。改用 ORCA {required}？",
        current=current,
        term=names,
        required=required,
    )
