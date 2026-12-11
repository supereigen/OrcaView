# -*- coding: utf-8 -*-
"""job_submit.builder —— 纯逻辑层：电子数/奇偶校验 + ORCA 输入文本组装。

不依赖 Qt，便于单元测试。settings 字典由 dialog 收集，schema 见各函数。
"""
from __future__ import annotations

import re

import numpy as np

from core.elements import ELEMENTS
from .data import METHODS, OPT_PRESET_THRESHOLDS, method_is_composite

DISPERSION_KEYWORDS = ("D3BJ", "D4", "D3ZERO", "NL", "SCNL")
_METHOD_NAMES = {name.upper(): name for name, _ in METHODS}

# ---------------------------------------------------------------- 电子数 / 校验


def atomic_number(symbol: str) -> int:
    """元素符号 -> 原子序数（查不到按 0 计，供电子数统计兜底）。"""
    return int(ELEMENTS.get(str(symbol).strip().capitalize(), {}).get("z", 0))


def n_electrons(symbols, charge) -> int:
    """电子数 = Σ原子序数 − 电荷。"""
    return sum(atomic_number(s) for s in symbols) - int(charge)


def parity_ok(symbols, charge, mult) -> bool:
    """电荷 + 多重度是否与电子数奇偶一致。

    规则：2S+1 的奇偶 = 电子数奇偶（S 为整数 ⟺ 电子数为偶）。
    即 (mult − 1) % 2 == 电子数 % 2，且 mult ≥ 1、电子数 ≥ 0。
    """
    try:
        c = int(charge)
        m = int(mult)
    except (TypeError, ValueError):
        return False
    if m < 1:
        return False
    ne = n_electrons(symbols, c)
    if ne < 0:
        return False
    return (m - 1) % 2 == ne % 2


# ---------------------------------------------------------------- `!` 关键字行


def build_bang_line(s: dict) -> str:
    """把所有行内关键字拼成 `! ...` 一行。"""
    method = (s.get("method") or "HF").strip()
    dispersion = s.get("dispersion") or ""
    base, _, suffix = method.rpartition("-")
    if (method.upper() not in _METHOD_NAMES and base.upper() in _METHOD_NAMES
            and suffix.upper() in DISPERSION_KEYWORDS and not method_is_composite(_METHOD_NAMES[base.upper()])):
        method = base
        dispersion = dispersion or suffix.upper()
    parts: list[str] = [method]
    composite = method_is_composite(_METHOD_NAMES.get(method.upper(), method))

    if not composite and s.get("basis"):
        parts.append(s["basis"])

    if not composite and dispersion in DISPERSION_KEYWORDS:
        parts.append(dispersion)

    if s.get("ref_type"):
        parts.append(str(s["ref_type"]))

    task_keyword = s.get("task_keyword") or ""
    if task_keyword and not (s.get("task") == "tddft" and task_keyword.strip().upper() == "TD-DFT"):
        parts.append(task_keyword)

    if s.get("grid"):
        parts.append(s["grid"])

    if s.get("scf") in ("LooseSCF", "NormalSCF", "TightSCF", "VeryTightSCF", "ExtremeSCF"):
        parts.append(s["scf"])

    if s.get("scf_strategy"):
        parts.append(str(s["scf_strategy"]))

    if s.get("scf_guess") == "NoAutoStart":
        parts.append("NoAutoStart")
    elif s.get("scf_guess") == "MORead":
        parts.append("MORead")

    if s.get("opt") in ("LooseOpt", "TightOpt", "VeryTightOpt"):
        parts.append(s["opt"])

    if s.get("relativistic"):
        parts.append(str(s["relativistic"]))

    if s.get("finite_nucleus"):
        parts.append("FiniteNucleus")

    if s.get("pno_level"):
        parts.append(str(s["pno_level"]))

    ri_approx = (s.get("ri_approx") or "").strip()
    if not composite:
        if ri_approx:
            parts.append(ri_approx)
            if ri_approx == "RIJCOSX" and s.get("def2j"):
                parts.append("def2/J")
        elif s.get("def2j"):
            parts += ["RIJCOSX", "def2/J"]

    if not composite and s.get("autoaux"):
        parts.append("AutoAux")

    aux_basis = (s.get("aux_basis") or "").strip()
    if not composite and aux_basis:
        if not (s.get("def2j") and aux_basis.upper() == "DEF2/J"):
            parts.append(aux_basis)

    if s.get("solvent_model") and s.get("solvent"):
        parts.append(f"{s['solvent_model']}({s['solvent']})")

    if s.get("symmetry") == "UseSym":
        parts.append("UseSym")

    if s.get("mass2016"):
        parts.append("Mass2016")

    if s.get("stability_check"):
        parts.append("StabilityAnalysis")

    if s.get("print_level"):
        parts.append(str(s["print_level"]))

    for flag_key, kw in (
        ("print_basis", "PrintBasis"),
        ("print_mos", "PrintMOs"),
        ("keep_dens", "KeepDens"),
        ("output_aim", "AIM"),
        ("pop_hirshfeld", "Hirshfeld"),
        ("pop_chelpg", "CHELPG"),
        ("pop_mayer", "Mayer"),
        ("pop_npa", "NPA"),
    ):
        if s.get(flag_key):
            parts.append(kw)

    extra_kw = (s.get("extra_keywords") or "").strip()
    if extra_kw:
        for tok in extra_kw.split():
            if tok not in parts:
                parts.append(tok)

    return "! " + " ".join(parts)


# 路由行里除「方法 / 基组」之外的行内关键字（用于还原默认设置时跳过）
_ROUTE_NON_BASIS = {
    "OPT", "OPTTS", "COPT", "L-OPT", "L-OPTH", "SCANTS", "CI-OPT", "OPTCI", "OPTMECP",
    "LOOSEOPT", "TIGHTOPT", "VERYTIGHTOPT", "VERYLOOSEOPT",
    "CALCHESS", "FREQ", "NUMFREQ", "ANFREQ", "ENGRAD", "NUMGRAD", "MASS2016",
    "IRC", "SCAN", "NEB", "NEB-TS", "NEB-CI", "ZOOM-NEB-TS", "MD", "NMR", "SP",
    "GOAT", "SOLVATOR", "STABILITYANALYSIS",
    "RHF", "UHF", "ROHF", "RKS", "UKS", "ROKS",
    "D3BJ", "D4", "D3", "D3ZERO", "NL", "SCNL", "GCP",
    "RI", "RI-J", "NORI", "RIJONX", "RIJK", "RIJCOSX", "AUTOAUX",
    "DEF2/J", "DEF2/JK", "DEF2/C",
    "LOOSEPNO", "NORMALPNO", "TIGHTPNO", "VERYTIGHTPNO",
    "USESYM", "LOOSESCF", "NORMALSCF", "TIGHTSCF", "VERYTIGHTSCF", "EXTREMESCF",
    "SMARTSCF", "SMARTSCF(AH)", "SMARTSCF(BFGS)",
    "SLOWCONV", "VERYSLOWCONV", "KDIIS", "SOSCF", "NOSOSCF", "TRAH", "AUTOTRAH", "NOTRAH",
    "DEFGRID1", "DEFGRID2", "DEFGRID3",
    "GRID2", "GRID3", "GRID4", "GRID5", "GRID6", "GRID7", "NOFINALGRID",
    "CPCM", "SMD", "ZORA", "DKH", "DKH2", "X2C", "DLU-X2C", "FINITENUCLEUS",
    "PRINTBASIS", "PRINTMOS", "LARGEPRINT", "NORMALPRINT", "MINIPRINT",
    "MOREAD", "NOAUTOSTART", "KEEPDENS", "AIM", "HIRSHFELD", "CHELPG", "MAYER", "NPA", "ALLPOP",
    "FREEZECORE", "NOFROZENCORE",
}


def parse_route_defaults(route: str | None) -> dict:
    """从 `!` 行内容还原 {method, basis}，供生成输入对话框回填默认设置。

    只做轻量启发（方法 = 首词，基组 = 紧随方法、且非任务/辅助关键字的词），
    不追求解析 ORCA 全部关键字——还原不出的字段留空，交由对话框默认值兜底。
    """
    if not route:
        return {}
    toks = [t for t in route.replace(",", " ").split() if t]
    if not toks:
        return {}
    method = toks[0]
    base, _, suffix = method.rpartition("-")
    if suffix.upper() in ("D3BJ", "D4", "D3", "D3ZERO"):
        method = base
    basis = ""
    for t in toks[1:]:
        up = t.upper()
        if (
            up in _ROUTE_NON_BASIS
            or "(" in up
            or ")" in up
            or (up.startswith("PAL") and up[3:].isdigit())
        ):
            continue
        basis = t
        break
    return {"method": method, "basis": basis}


# ---------------------------------------------------------------- `%` 块


def _split_custom_basis_entries(entries: list[dict]) -> tuple[list[dict], dict[int, list[dict]]]:
    """区分元素级（写入 `%basis` 块）与单原子级（按 ORCA 语法内联到几何坐标行）。"""
    elem_entries: list[dict] = []
    atom_entries: dict[int, list[dict]] = {}
    for e in entries or []:
        if e.get("atom_index") is not None:
            idx = int(e["atom_index"])
            atom_entries.setdefault(idx, []).append(e)
        else:
            elem_entries.append(e)
    return elem_entries, atom_entries


def build_custom_basis_block(entries: list[dict]) -> str:
    """元素级自定义基组 `%basis` 块（ORCA `%basis` 仅接受元素符号；单原子指定写入坐标行）。"""
    elem_entries, _ = _split_custom_basis_entries(entries)
    if not elem_entries:
        return ""
    lines = ["%basis"]
    for e in elem_entries:
        el = (e.get("element") or "").strip()
        if not el:
            continue
        basis = (e.get("basis") or "").strip()
        if "\n" in basis:
            # 贴入 / 读取的 Gaussian94 定义：内联进 NewGTO ... end
            lines.append(f"  NewGTO {el}")
            for ln in basis.splitlines():
                lines.append("    " + ln.strip())
            lines.append("  end")
        elif basis:
            lines.append(f'  NewGTO {el} "{basis}" end')
        ecp = (e.get("ecp") or "").strip()
        if ecp:
            lines.append(f'  NewECP {el} "{ecp}" end')
    if len(lines) == 1:
        return ""
    lines.append("end")
    return "\n".join(lines)


def build_scf_block(v: dict, s: dict | None = None) -> str:
    """自定义 SCF 控制 `%scf` 块（遵循 ORCA 5/6 合法关键字：TolE / TolRMSP / TolG / TolMaxP / MaxIter / Guess / BrokenSym）。"""
    s = s or {}
    lines = ["%scf"]
    if s.get("scf") == "custom" or (v and any(v.get(k) for k in ("etol", "rtol", "diis", "extra"))):
        lines.append("  ConvForced true")
    if v.get("etol"):
        lines.append(f"  TolE {v['etol']}")       # 能量变化阈值
    if v.get("rtol"):
        lines.append(f"  TolRMSP {v['rtol']}")    # RMS 密度变化阈值
    if v.get("diis"):
        lines.append(f"  TolG {v['diis']}")       # 轨道梯度 / DIIS 误差阈值
    if v.get("extra"):
        lines.append(f"  TolMaxP {v['extra']}")   # 最大密度变化阈值
    maxiter = v.get("maxiter") or s.get("scf_maxiter")
    if maxiter is not None and int(maxiter) > 0:
        lines.append(f"  MaxIter {int(maxiter)}")
    guess = (s.get("scf_guess") or "").strip()
    if guess in ("PModel", "PAtom", "Hueckel", "OneElec"):
        lines.append(f"  Guess {guess}")
    bs = (s.get("broken_sym") or "").strip()
    if bs:
        lines.append(f"  BrokenSym {bs}")
    if len(lines) == 1:
        return ""
    lines.append("end")
    return "\n".join(lines)


def _scan_coord(scan: dict) -> str:
    kind = scan.get("kind", "D")
    atoms = [int(a) for a in scan.get("atoms", [])]
    start = scan.get("start", 0.0)
    end = scan.get("end", 360.0)
    steps = int(scan.get("steps", 10))
    if kind == "D" and len(atoms) >= 4:
        a, b, c, d = atoms[:4]
        return f"D {a} {b} {c} {d} = {start}, {end}, {steps}"
    if kind == "A" and len(atoms) >= 3:
        a, b, c = atoms[:3]
        return f"A {a} {b} {c} = {start}, {end}, {steps}"
    if len(atoms) >= 2:
        a, b = atoms[:2]
        return f"B {a} {b} = {start}, {end}, {steps}"
    return ""


def default_geom_maxiter(n_atoms: int = 0) -> int:
    """ORCA 几何优化默认最大步数：max(3 * NAtoms, 50)。"""
    return max(3 * max(1, int(n_atoms or 0)), 50)


def build_geom_block(s: dict, n_atoms: int = 0) -> str:
    """`%geom` 块（对照 ORCA 6.1.1 手册表 4.4）：MaxIter / MaxStep / Trust / Step / Update / coordsys / InHess / Calc_Hess / Recalc_Hess / Hybrid_Hess / TS_Mode / Scan / Constraints / 分类别收敛判据。"""
    parts: list[str] = []

    eff_natoms = int(n_atoms or s.get("_n_atoms") or 0)
    def_mi = default_geom_maxiter(eff_natoms) if eff_natoms > 0 else -1
    mi = s.get("geom_maxiter")
    if mi not in (None, "") and int(mi) > 0 and int(mi) != def_mi:
        parts.append(f"  MaxIter {int(mi)}")

    cs = (s.get("geom_coordsys") or "").strip()
    if cs in ("redundant", "cartesian"):
        parts.append(f"  coordsys {cs}")

    step_algo = (s.get("geom_step") or "").strip()
    if step_algo in ("rfo", "prfo", "qn"):
        parts.append(f"  Step {step_algo}")

    upd = (s.get("geom_update") or "").strip()
    if upd in ("BFGS", "Bofill", "Powell"):
        parts.append(f"  Update {upd}")

    ms = s.get("geom_maxstep")
    if ms not in (None, "") and float(ms) > 0:
        parts.append(f"  MaxStep {float(ms):g}")

    tr_rad = s.get("geom_trust")
    if tr_rad not in (None, "") and abs(float(tr_rad)) > 1e-9:
        parts.append(f"  Trust {float(tr_rad):g}")

    inhess = (s.get("geom_inhess") or "").strip()
    if inhess == "calc_hess":
        parts.append("  Calc_Hess true")
    elif inhess:
        parts.append(f"  InHess {inhess}")
        if inhess == "Read":
            hname = (s.get("geom_inhess_name") or "").strip()
            if hname:
                parts.append(f'  InHessName "{hname}"')

    if s.get("geom_numhess"):
        parts.append("  NumHess true")

    rh = s.get("recalc_hess")
    if rh not in (None, "") and int(rh) > 0:
        parts.append(f"  Recalc_Hess {int(rh)}")

    hh = (s.get("hybrid_hess_atoms") or "").strip()
    if hh:
        parts.append(f"  Hybrid_Hess {{ {hh} }} end")

    ts_mode = (s.get("ts_mode") or "").strip()
    if ts_mode:
        if not ts_mode.startswith("{"):
            ts_mode = f"{{ {ts_mode} }}"
        parts.append(f"  TS_Mode {ts_mode} end")

    if s.get("optimize_hydrogens"):
        parts.append("  optimizeHydrogens true")
    if s.get("freeze_hydrogens"):
        parts.append("  freezeHydrogens true")

    if s.get("scan"):
        coord = _scan_coord(s["scan"])
        if coord:
            parts += ["  Scan", f"    {coord}", "  end"]

    if s.get("constraints"):
        parts.append("  Constraints")
        for c in s["constraints"]:
            parts.append(f"    {c}")
        parts.append("  end")

    opt_mode = str(s.get("opt") or "none")
    v = s.get("opt_custom") or {}
    overrides = s.get("opt_custom_overrides")
    base_key = opt_mode if opt_mode in OPT_PRESET_THRESHOLDS else "none"
    base_tols = OPT_PRESET_THRESHOLDS[base_key]
    if overrides is not None:
        active_keys = set(overrides)
        for key, kw in (("energy", "TolE"), ("maxgrad", "TolMaxG"),
                        ("rmsgrad", "TolRMSG"), ("maxstep", "TolMaxD"),
                        ("rmsstep", "TolRMSD")):
            if key in active_keys and v.get(key) not in (None, "", 0, 0.0):
                val = float(v[key])
                if abs(val - base_tols[key]) > 1e-12 * max(1.0, abs(base_tols[key])):
                    parts.append(f"  {kw} {val:g}")
    elif v:
        for key, kw in (("energy", "TolE"), ("maxgrad", "TolMaxG"),
                        ("rmsgrad", "TolRMSG"), ("maxstep", "TolMaxD"),
                        ("rmsstep", "TolRMSD")):
            if v.get(key) not in (None, "", 0, 0.0):
                val = float(v[key])
                if abs(val - base_tols[key]) > 1e-12 * max(1.0, abs(base_tols[key])):
                    parts.append(f"  {kw} {val:g}")

    if not parts:
        return ""
    return "%geom\n" + "\n".join(parts) + "\nend"


def build_freq_block(s: dict) -> str:
    """`%freq` 块（ORCA 6.1.1：Temp / Pressure / Scale / QuasiRRHO / CutOffFreq）。"""
    parts: list[str] = []
    temp = s.get("freq_temp")
    if temp not in (None, "") and abs(float(temp) - 298.15) > 1e-3 and float(temp) > 0:
        parts.append(f"  Temp {float(temp):.2f}")
    press = s.get("freq_pressure")
    if press not in (None, "") and abs(float(press) - 1.0) > 1e-4 and float(press) > 0:
        parts.append(f"  Pressure {float(press):g}")
    scale = s.get("freq_scale")
    if scale not in (None, "") and abs(float(scale) - 1.0) > 1e-5 and float(scale) > 0:
        parts.append(f"  Scale {float(scale):.4f}")
    qrrho = (s.get("freq_qrrho") or "").strip()
    if qrrho in ("true", "false"):
        parts.append(f"  QuasiRRHO {qrrho}")
    cutoff = s.get("freq_cutoff")
    if cutoff not in (None, "") and float(cutoff) > 0:
        parts.append(f"  CutOffFreq {float(cutoff):g}")
    if not parts:
        return ""
    return "%freq\n" + "\n".join(parts) + "\nend"


def build_cpcm_block(s: dict) -> str:
    """`%cpcm` 扩展块（自定义介电常数 / 折射率 / ORCA 6 DRACO 动态半径）。"""
    parts: list[str] = []
    eps = s.get("cpcm_epsilon")
    if eps not in (None, "") and float(eps) > 0:
        parts.append(f"  epsilon {float(eps):g}")
    ref = s.get("cpcm_refrac")
    if ref not in (None, "") and float(ref) > 0:
        parts.append(f"  refrac {float(ref):g}")
    if s.get("cpcm_draco"):
        parts.append("  draco true")
    if not parts:
        return ""
    return "%cpcm\n" + "\n".join(parts) + "\nend"


def build_irc_block(s: dict) -> str:
    """`%irc` 块（ORCA 6.1.1：MaxIter / Direction / InitHess）。"""
    parts: list[str] = []
    mi = s.get("irc_maxiter")
    if mi not in (None, "") and int(mi) > 0:
        parts.append(f"  MaxIter {int(mi)}")
    direction = (s.get("irc_direction") or "").strip()
    if direction in ("forward", "backward", "both"):
        parts.append(f"  Direction {direction}")
    ih = (s.get("irc_inithess") or "").strip()
    if ih in ("calc_anfreq", "calc_numfreq", "read"):
        parts.append(f"  InitHess {ih}")
    if not parts:
        return ""
    return "%irc\n" + "\n".join(parts) + "\nend"


def build_neb_block(s: dict) -> str:
    """`%neb` 块（ORCA 6.1.1：NEB_End_XYZFile / NImages / PreOpt_Ends）。"""
    parts: list[str] = []
    end_xyz = (s.get("neb_end_xyz") or "").strip()
    if end_xyz:
        parts.append(f'  NEB_End_XYZFile "{end_xyz}"')
    nimg = s.get("neb_nimages")
    if nimg not in (None, "") and int(nimg) > 0:
        parts.append(f"  NImages {int(nimg)}")
    if s.get("neb_preopt_ends"):
        parts.append("  PreOpt_Ends true")
    if not parts:
        return ""
    return "%neb\n" + "\n".join(parts) + "\nend"


def build_percent_blocks(s: dict, n_atoms: int = 0) -> list[str]:
    """所有 `%` 块（含 %pal / %maxcore / %moinp / %basis / %cpcm / %scf / %tddft / %geom / %freq / %irc / %neb / %sym）。"""
    blocks: list[str] = []

    nprocs = s.get("nprocs") or 0
    if nprocs and int(nprocs) > 0:
        blocks.append(f"%pal nprocs {int(nprocs)} end")

    maxcore = s.get("maxcore") or 0
    if maxcore:
        blocks.append(f"%maxcore {int(maxcore)}")

    moinp = (s.get("moinp_file") or "").strip()
    if s.get("scf_guess") == "MORead" and moinp:
        blocks.append(f'%moinp "{moinp}"')

    if s.get("custom_basis"):
        cb = build_custom_basis_block(s["custom_basis"])
        if cb:
            blocks.append(cb)

    cpcm = build_cpcm_block(s)
    if cpcm:
        blocks.append(cpcm)

    if s.get("task") in ("tddft", "optci"):
        nr = s.get("nroots") or 1
        tda_flag = "true" if s.get("tda") else "false"
        td_lines = ["%tddft", f"  NRoots {int(nr)}", f"  TDA {tda_flag}"]
        iroot = s.get("tddft_iroot")
        if iroot not in (None, "") and int(iroot) > 0:
            td_lines.append(f"  IRoot {int(iroot)}")
        if s.get("tddft_triplets"):
            td_lines.append("  Triplets true")
        if s.get("tddft_donto"):
            td_lines.append("  DoNTO true")
        maxdim = s.get("tddft_maxdim")
        if maxdim not in (None, "") and int(maxdim) > 0:
            td_lines.append(f"  MaxDim {int(maxdim)}")
        td_lines.append("end")
        blocks.append("\n".join(td_lines))

    scf_blk = build_scf_block(
        (s.get("scf_custom") or {}) if s.get("scf") == "custom" else {},
        s,
    )
    if scf_blk:
        blocks.append(scf_blk)

    geom = build_geom_block(s, n_atoms=n_atoms)
    if geom:
        blocks.append(geom)

    if s.get("task") in ("freq", "numfreq", "optfreq", "opttsfreq"):
        freq_blk = build_freq_block(s)
        if freq_blk:
            blocks.append(freq_blk)

    if s.get("task") == "irc":
        irc_blk = build_irc_block(s)
        if irc_blk:
            blocks.append(irc_blk)

    if s.get("task") in ("neb", "nebci"):
        neb_blk = build_neb_block(s)
        if neb_blk:
            blocks.append(neb_blk)

    sym = s.get("symmetry") or ""
    if sym and sym != "UseSym":
        blocks.append(f"%sym\n  Sym {sym}\nend")

    extra_blocks = (s.get("extra_blocks") or "").strip()
    if extra_blocks:
        blocks.append(extra_blocks)

    return blocks


# ---------------------------------------------------------------- 几何块


def measure_internal_coord(coords, kind: str, atoms: list[int]) -> float | None:
    """按指定原子顺序测量键长（Å）、键角或有符号二面角（°）。"""
    need = {"B": 2, "A": 3, "D": 4}.get(kind)
    if need is None or len(atoms) < need:
        return None
    indices = list(atoms[:need])
    coords = np.asarray(coords, dtype=float)
    if (coords.ndim != 2 or coords.shape[1] != 3 or len(set(indices)) != need
            or any(i < 0 or i >= len(coords) for i in indices)):
        return None
    points = coords[indices]
    if not np.isfinite(points).all():
        return None

    first = points[0] - points[1]
    first_norm = float(np.linalg.norm(first))
    if kind == "B":
        return first_norm if 0.0 < first_norm < np.inf else None
    axis = points[2] - points[1]
    axis_norm = float(np.linalg.norm(axis))
    if first_norm < 1e-12 or axis_norm < 1e-12:
        return None
    if kind == "A":
        cosine = np.clip(np.dot(first, axis) / (first_norm * axis_norm), -1.0, 1.0)
        return float(np.degrees(np.arccos(cosine)))

    # 右手系二面角：沿第二个原子指向第三个原子的键轴投影两端的键。
    axis /= axis_norm
    last = points[3] - points[2]
    v = first - np.dot(first, axis) * axis
    w = last - np.dot(last, axis) * axis
    nv, nw = float(np.linalg.norm(v)), float(np.linalg.norm(w))
    if nv < 1e-12 or nw < 1e-12:
        return None
    x = float(np.dot(v, w)) / (nv * nw)
    y = float(np.dot(np.cross(axis, v), w)) / (nv * nw)
    return float(np.degrees(np.arctan2(y, x)))


def zmatrix_lines(symbols, coords) -> list[str]:
    """笛卡尔坐标 -> ORCA `* int` Z-matrix（参考原子 1-based，含链接方式）。

    每个原子连到最近的 1~3 个已定义原子；前三个分别用 0/1/2 个参考。
    """
    symbols = list(symbols)
    coords = np.asarray(coords, dtype=float)
    n = len(symbols)
    if n == 0:
        return []

    def d(i, j):
        return float(np.linalg.norm(coords[i] - coords[j]))

    def ang(i, j, k):
        angle = measure_internal_coord(coords, "A", [i, j, k])
        return 0.0 if angle is None else angle

    def dih(i, j, k, l):
        dihedral = measure_internal_coord(coords, "D", [i, j, k, l])
        return 0.0 if dihedral is None else dihedral

    lines = [f"{symbols[0]:<3}  0  0  0   0.0   0.0   0.0"]
    for i in range(1, n):
        prev = list(range(i))
        a = min(prev, key=lambda j: d(i, j))
        if i == 1:
            lines.append(f"{symbols[i]:<3}  {a + 1}  0  0   {d(i, a):.6f}   0.0   0.0")
        elif i == 2:
            b = min((j for j in prev if j != a), key=lambda j: d(a, j))
            lines.append(f"{symbols[i]:<3}  {a + 1}  {b + 1}  0   {d(i, a):.6f}  "
                         f"{ang(i, a, b):.6f}  0.0")
        else:
            b = min((j for j in prev if j != a), key=lambda j: d(a, j))
            c = min((j for j in prev if j != a and j != b), key=lambda j: d(b, j))
            lines.append(f"{symbols[i]:<3}  {a + 1}  {b + 1}  {c + 1}   "
                         f"{d(i, a):.6f}  {ang(i, a, b):.6f}  {dih(i, a, b, c):.6f}")
    return lines


def _format_inline_atom_basis(entries: list[dict]) -> list[str]:
    """按 ORCA 语法将单原子 NewGTO / NewECP 拼成紧跟在坐标行后的后缀片段。"""
    inline_parts: list[str] = []
    extra_lines: list[str] = []
    for e in entries:
        basis = (e.get("basis") or "").strip()
        if "\n" in basis:
            extra_lines.append("  NewGTO")
            for ln in basis.splitlines():
                extra_lines.append("    " + ln.strip())
            extra_lines.append("  end")
        elif basis:
            inline_parts.append(f'NewGTO "{basis}" end')
        ecp = (e.get("ecp") or "").strip()
        if ecp:
            inline_parts.append(f'NewECP "{ecp}" end')
    suffix = ("  " + " ".join(inline_parts)) if inline_parts else ""
    return [suffix] + extra_lines


def build_geometry(s: dict, structure: dict) -> list[str]:
    """几何块：`* xyz charge mult` 或 `* int charge mult` + 原子 + `*`。"""
    symbols = list(structure.get("symbols") or [])
    raw_coords = structure.get("coords")
    coords = np.asarray(raw_coords if raw_coords is not None else [], dtype=float)
    charge = int(s.get("charge") or 0)
    mult = int(s.get("mult") or 1)
    _, atom_basis = _split_custom_basis_entries(s.get("custom_basis") or [])

    if s.get("coord_mode") == "int":
        header = f"* int {charge} {mult}"
        raw_body = zmatrix_lines(symbols, coords)
    else:
        header = f"* xyz {charge} {mult}"
        raw_body = [
            f"{sym:>3}  {row[0]:.8f}  {row[1]:.8f}  {row[2]:.8f}"
            for sym, row in zip(symbols, coords)
        ]

    body: list[str] = []
    for idx, line in enumerate(raw_body):
        if idx in atom_basis:
            parts = _format_inline_atom_basis(atom_basis[idx])
            body.append(line + parts[0])
            body.extend(parts[1:])
        else:
            body.append(line)

    return [header] + body + ["*"]


# ---------------------------------------------------------------- 汇总 / 完整


def build_summary(s: dict, n_atoms: int = 0) -> str:
    """关键词总结文本框内容 = 可选标题注释 + `!` 行 + `%` 块（不含几何块）。"""
    lines: list[str] = []
    title = (s.get("title") or "").strip()
    if title:
        lines.append("# " + title)
    lines.append(build_bang_line(s))
    blocks = build_percent_blocks(s, n_atoms=n_atoms)
    if blocks:
        lines.append("")
        lines.extend(blocks)
    return "\n".join(lines) + "\n"


_EPRNMR_BLOCK_RE = re.compile(r"(?ims)^\s*%eprnmr\b.*?^\s*end\b")


def split_post_geometry_blocks(text: str) -> tuple[str, str]:
    """将 ORCA 要求置于坐标块 `* xyz ... *` 之后的 `%eprnmr ... end` 块拆分出来。"""
    found = [m.group(0).strip() for m in _EPRNMR_BLOCK_RE.finditer(text or "")]
    if not found:
        return text, ""
    pre = _EPRNMR_BLOCK_RE.sub("", text).strip()
    return pre, "\n\n".join(found)


def build_input(s: dict, structure: dict) -> str:
    """完整 .inp 文本 = 标题注释 + 关键词 + %块 + 几何块（%eprnmr 自动置于几何块之后）。"""
    n_atoms = len(structure.get("symbols") or [])
    lines: list[str] = []
    title = (s.get("title") or "").strip()
    if title:
        lines.append("# " + title)
    lines.append(build_bang_line(s))
    post_blocks: list[str] = []
    for b in build_percent_blocks(s, n_atoms=n_atoms):
        pre_b, post_b = split_post_geometry_blocks(b)
        if pre_b:
            lines.append("")
            lines.append(pre_b)
        if post_b:
            post_blocks.append(post_b)
    lines.append("")
    lines.extend(build_geometry(s, structure))
    for pb in post_blocks:
        lines.append("")
        lines.append(pb)
    return "\n".join(lines) + "\n"


def job_needs_geometry(idx: int, jobs: list[dict]) -> bool:
    """判断多任务串联中第 idx 个任务是否需要显式写出几何块。

    ORCA `$new_job` 规则：
    - 第 1 个任务（idx == 0）必须写出几何块。
    - 后续任务若勾选 `inherit_geometry` 且与上一步电荷/多重度相同且无单原子内联基组，
      省略几何块即可自动继承上一步（含优化后）最终构型与电荷/多重度；
      否则显式写出几何块以确保语法合法。
    """
    if idx == 0:
        return True
    cur = jobs[idx]
    prev = jobs[idx - 1]
    if not cur.get("inherit_geometry", True):
        return True
    if int(cur.get("charge") or 0) != int(prev.get("charge") or 0):
        return True
    if int(cur.get("mult") or 1) != int(prev.get("mult") or 1):
        return True
    _, atom_basis = _split_custom_basis_entries(cur.get("custom_basis") or [])
    if atom_basis:
        return True
    return False


def _geom_placeholder_line(idx: int, s: dict, n_atoms: int) -> str:
    mode = "int" if s.get("coord_mode") == "int" else "xyz"
    q = int(s.get("charge") or 0)
    m = int(s.get("mult") or 1)
    return f"# <<< GEOMETRY_JOB_{idx + 1}: * {mode} {q} {m} ({n_atoms} atoms) >>>"


def build_multi_job_summary(jobs: list[dict], n_atoms: int = 0) -> str:
    """多任务串联预览文本（1 个任务时与 `build_summary` 完全等价）。"""
    if not jobs:
        return ""
    if len(jobs) == 1:
        return build_summary(jobs[0], n_atoms=n_atoms)
    sections: list[str] = []
    for idx, job in enumerate(jobs):
        lines: list[str] = []
        if idx > 0:
            lines.append("$new_job")
        title = (job.get("title") or "").strip()
        if title:
            lines.append("# " + title)
        lines.append(build_bang_line(job))
        for b in build_percent_blocks(job, n_atoms=n_atoms):
            lines.append("")
            lines.append(b)
        if job_needs_geometry(idx, jobs):
            lines.append("")
            lines.append(_geom_placeholder_line(idx, job, n_atoms))
        else:
            lines.append("# (Inherits final geometry, charge, and multiplicity from previous job)")
        sections.append("\n".join(lines))
    return "\n\n".join(sections) + "\n"


def build_multi_job_input(jobs: list[dict], structure: dict) -> str:
    """完整多任务 `$new_job` .inp 文本（1 个任务时与 `build_input` 完全等价）。"""
    if not jobs:
        return ""
    if len(jobs) == 1:
        return build_input(jobs[0], structure)
    n_atoms = len(structure.get("symbols") or [])
    sections: list[str] = []
    for idx, job in enumerate(jobs):
        lines: list[str] = []
        post_job_blocks: list[str] = []
        if idx > 0:
            lines.append("$new_job")
        title = (job.get("title") or "").strip()
        if title:
            lines.append("# " + title)
        lines.append(build_bang_line(job))
        for b in build_percent_blocks(job, n_atoms=n_atoms):
            pre_b, post_b = split_post_geometry_blocks(b)
            if pre_b:
                lines.append("")
                lines.append(pre_b)
            if post_b:
                post_job_blocks.append(post_b)
        if job_needs_geometry(idx, jobs):
            lines.append("")
            lines.extend(build_geometry(job, structure))
        else:
            lines.append("# (Inherits final geometry, charge, and multiplicity from previous job)")
        for pb in post_job_blocks:
            lines.append("")
            lines.append(pb)
        sections.append("\n".join(lines))
    return "\n\n".join(sections) + "\n"
