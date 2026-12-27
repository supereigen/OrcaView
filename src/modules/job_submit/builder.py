# -*- coding: utf-8 -*-
"""job_submit.builder —— 纯逻辑层：电子数/奇偶校验 + ORCA 输入文本组装。

不依赖 Qt，便于单元测试。settings 字典由 dialog 收集，schema 见各函数。
"""
from __future__ import annotations

import re

import numpy as np

from core.elements import ELEMENTS
from core.orca_coordinates import element, fields, ghost, replace_xyz, scale
from .keyword_parameters import BLOCK_KEYS, FLAGS, inline_parameters, parameter_lines
from .data import METHODS, OPT_PRESET_THRESHOLDS, method_is_composite

DISPERSION_KEYWORDS = ("D3BJ", "D4", "D3ZERO", "NL", "SCNL")
_METHOD_NAMES = {name.upper(): name for name, _ in METHODS}

# ---------------------------------------------------------------- 电子数 / 校验


def atomic_number(symbol: str) -> int:
    """元素符号 -> 原子序数（查不到按 0 计，供电子数统计兜底）。"""
    return 0 if ghost(symbol) else int(ELEMENTS.get(element(symbol), {}).get("z", 0))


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
    return m - 1 <= ne and (ne - (m - 1)) % 2 == 0


def active_electrons(labels, charge, basis, custom=None):
    """Count explicit electrons when ECP cores are known, excluding ghost centres."""
    from .mixed_basis import resolve, materialize, ecp_info

    symbols = [element(s) for s in labels]
    resolved = resolve(custom or [], symbols, primary=basis)
    ne = n_electrons(labels, charge)
    for label, (el, orbital, ecp, _) in zip(labels, materialize(resolved, symbols, basis)):
        if ghost(label):
            continue
        _, core = ecp_info(orbital, el, ecp)
        if core is not None:
            ne -= core
    return ne


def possible_spin(labels, charge, mult, basis, custom=None):
    ne = active_electrons(labels, charge, basis, custom)
    return ne, 1 <= mult <= ne + 1 and (ne - (mult - 1)) % 2 == 0


# ---------------------------------------------------------------- `!` 关键字行


def validate_centers(text):
    """Validate the literal file that will be run, including manually edited XYZ."""
    from core.orca_coordinates import HEADER, inline
    from core.i18n import tr
    from .memory import parse_inp_to_jobs

    for n, section in enumerate(_JOB_BOUNDARY.split(text)[::2], 1):
        head = HEADER.search(section)
        if head is None or head[1].lower() != "xyz":
            continue
        centers = inline(section, head)
        cfg = parse_inp_to_jobs(section)[0]
        ne, ok = possible_spin(
            [c.label for c in centers],
            int(head[2]),
            int(head[3]),
            cfg.get("basis") or "",
            cfg.get("custom_basis"),
        )
        if not ok:
            raise ValueError(tr("第 {n} 步 · {ne} 个电子不允许多重度 {m}。",n=n,ne=ne,m=head[3]))


def build_bang_line(s: dict) -> str:
    """把所有行内关键字拼成 `! ...` 一行。"""
    method = (s.get("method") or "HF").strip()
    dispersion = s.get("dispersion") or ""
    base, _, suffix = method.rpartition("-")
    if (method.upper() not in _METHOD_NAMES and base.upper() in _METHOD_NAMES
            and suffix.upper() in DISPERSION_KEYWORDS and not method_is_composite(_METHOD_NAMES[base.upper()])):
        method = base
        dispersion = dispersion or suffix.upper()
    from .method_catalog import D3, ALIASES, needs_auxc
    method = ALIASES.get(method.upper(), method)
    if method in D3:
        dispersion = "D3BJ"
    if method == "PM6":
        return "# ORCAVIEW-DRAFT PM6 (external interface required)"
    if method == "RI-RPA":
        parts = [s.get("reference_method") or "PBE"]
    elif method == "ROCIS/DFT":
        parts = ["B3LYP", "ROCIS"]
    elif s.get("libxc"):
        parts = [f"LibXC({'SCAN' if method == 'SCANFUNC' else method})"]
    else:
        parts = ["CASPT2K" if method == "CASPT2-K" else method]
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
        elif s.get("def2j"):
            parts.append("RIJCOSX")
        from .basis_advice import auxiliary
        if s.get("autoaux"):
            parts.append("AutoAux")
        aux = auxiliary(s)
        if aux and aux.lower() not in {t.lower() for t in (s.get("extra_keywords") or "").split()}:
            parts.append(aux)

    if s.get("solvent_model") and s.get("solvent"):
        parts.append(f"{s['solvent_model']}({s['solvent']})")

    if s.get("symmetry") == "UseSym":
        parts.append("UseSym")

    if s.get("mass2016"):
        parts.append("Mass2016")

    if s.get("print_level"):
        parts.append(str(s["print_level"]))

    for flag_key, kw in FLAGS.items():
        if s.get(flag_key):
            parts.append(kw)

    extra_kw, _, valid = inline_parameters(s.get("extra_keywords") or "")
    if extra_kw and valid:
        for tok in extra_kw.split():
            if tok.lower() not in BLOCK_KEYS and tok.lower() not in {p.lower() for p in parts}:
                parts.append(tok)

    if needs_auxc(method) and s.get("basis"):
        basis = s["basis"]
        tokens = {x.upper() for word in parts for x in word.split()}
        if "AUTOAUX" not in tokens and not any(x.endswith("/C") for x in tokens):
            if basis.lower() in ("def2-svp","def2-tzvp","def2-tzvpp","def2-qzvp","def2-qzvpp"):
                parts.append(basis + "/C")
            else:
                parts.append("AutoAux")
        if (method=="RI-RPA" and "AutoAux" not in parts and basis.lower().startswith("def2-")
                and not any(x.endswith(("/J","/JK")) for x in tokens)):
            parts.append("def2/J")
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
    from .method_catalog import ALIASES
    if toks[0] == "!":
        toks = toks[1:]
    if not toks:
        return {}
    method = toks[0]
    info = {}
    lib = re.fullmatch(r"(?i)LibXC\(([^()]+)\)",method)
    if lib:
        method = lib[1]
        info["libxc"] = True
    method = ALIASES.get(method.upper(),method)
    if any(tok.upper()=="RPAC" for tok in toks[1:]):
        info["reference_method"] = method
        method = "RI-RPA"
    base, _, suffix = method.rpartition("-")
    if method.upper() not in _METHOD_NAMES and suffix.upper() in ("D3BJ", "D4", "D3", "D3ZERO"):
        method = base
    basis = ""
    for t in toks[1:]:
        up = t.upper()
        if (
            up in _ROUTE_NON_BASIS or up == "RPAC"
            or "(" in up
            or ")" in up
            or (up.startswith("PAL") and up[3:].isdigit())
        ):
            continue
        basis = t
        break
    return {"method": method, "basis": basis, **info}


# ---------------------------------------------------------------- `%` 块


def _split_custom_basis_entries(entries: list[dict], primary="", symbols=()) -> tuple[list[dict], dict[int, list[dict]]]:
    """区分元素级（写入 `%basis` 块）与单原子级（按 ORCA 语法内联到几何坐标行）。"""
    from .mixed_basis import resolve
    resolved = resolve(entries,symbols,primary=primary)
    return resolved.elements, {k:[v] for k,v in resolved.atoms.items()}


def build_custom_basis_block(entries: list[dict], primary="") -> str:
    from .mixed_basis import directives
    elements, _ = _split_custom_basis_entries(entries,primary)
    lines = ["  "+cmd.replace("\n", "\n  ") for entry in elements for cmd in directives(entry, True)]
    return "\n".join(["%basis", *lines, "end"]) if lines else ""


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
    lines.extend(parameter_lines(s))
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
        cb = build_custom_basis_block(s["custom_basis"],s.get("basis",""))
        if cb:
            blocks.append(cb)

    cpcm = build_cpcm_block(s)
    if cpcm:
        blocks.append(cpcm)

    from .method_catalog import ACTIVE, EXCITED
    method = s.get("method")
    if method=="RI-RPA":
        block = ["%method","  DFTRPAC true"]
        if s.get("rpa_extra"):
            block.append(s["rpa_extra"])
        blocks.append("\n".join(block+["end"]))
    if method in ACTIVE:
        cas = ["%casscf", "  nel " + str(int(s.get("active_electrons") or 0)),
               "  norb " + str(int(s.get("active_orbitals") or 0))]
        if s.get("cas_extra"):
            cas.append(s["cas_extra"])
        blocks.append("\n".join(cas+["end"]))
    if method in EXCITED:
        code = "rocis" if method.startswith("ROCIS") else "mdci"
        roots = int(s.get("nroots") or 1)
        lines = ["%"+code, f"  NRoots {roots}"]
        if method=="ROCIS/DFT":
            lines.extend(["  DoGenROCIS false", "  DoDFTCIS true"])
        if s.get("excited_extra"):
            lines.append(s["excited_extra"])
        blocks.append("\n".join(lines+["end"]))
    elif s.get("tddft_block"):
        blocks.append("%tddft\n  " + s["tddft_block"] + "\nend")
    elif s.get("task") in ("tddft", "optci"):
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
        if s.get("tddft_extra"):
            td_lines.extend("  "+line.strip() for line in s["tddft_extra"].splitlines() if line.strip())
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

    if s.get("task") in ("freq", "numfreq", "optfreq", "optnumfreq", "opttsfreq"):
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
        # Merge advanced TD settings into the existing block. ORCA accepts
        # a single definition; inserting a second one can shadow IRoot.
        td = next((i for i, b in enumerate(blocks) if b.lower().startswith("%tddft")), None)
        if td is not None:
            def merge(m):
                current = blocks[td].rsplit("\n", 1)[0]
                for item in m[1].strip().splitlines():
                    if item.strip() and item.strip().lower() not in current.lower():
                        current += "\n  " + item.strip()
                blocks[td] = current + "\nend"
                return ""
            extra_blocks = re.sub(r"(?ims)^[ \t]*%tddft\b(.*?)^[ \t]*end\b[ \t]*$", merge, extra_blocks).strip()
        if extra_blocks:
            blocks.append(extra_blocks)
    if re.search(r"(?i)\bESD\(PHOSP\)", str(s.get("extra_keywords", ""))):
        for i, block in enumerate(blocks):
            if block.lower().startswith("%tddft") and not re.search(r"(?i)\bdosoc\b", block):
                blocks[i] = block.rsplit("\n", 1)[0] + "\n  DoSOC true\nend"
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
            choices=sorted((j for j in prev if j not in (a,b)),key=lambda j:d(b,j))
            c=next((k for k in choices if np.linalg.norm(np.cross(coords[b]-coords[a],coords[k]-coords[b]))>1.e-9),choices[0])
            if measure_internal_coord(coords,"D",[i,a,b,c]) is None and abs(np.sin(np.radians(ang(i,a,b))))>1.e-7:
                from core.i18n import tr
                raise ValueError(tr("第 {n} 个原子的参考点共线，请改用笛卡尔坐标。",n=i+1))
            lines.append(f"{symbols[i]:<3}  {a + 1}  {b + 1}  {c + 1}   "
                         f"{d(i, a):.6f}  {ang(i, a, b):.6f}  {dih(i, a, b, c):.6f}")
    return lines


def _format_inline_atom_basis(entries: list[dict]) -> list[str]:
    """按 ORCA 语法将单原子 NewGTO / NewECP 拼成紧跟在坐标行后的后缀片段。"""
    from .mixed_basis import directives
    tokens = [cmd for e in entries for cmd in directives(e)]
    return ("  " + " ".join(tokens)).splitlines() if tokens else [""]


def build_geometry(s: dict, structure: dict) -> list[str]:
    """几何块：`* xyz charge mult` 或 `* int charge mult` + 原子 + `*`。"""
    symbols = list(structure.get("symbols") or [])
    raw_coords = structure.get("coords")
    coords = np.asarray(raw_coords if raw_coords is not None else [], dtype=float)
    charge = int(s.get("charge") or 0)
    mult = int(s.get("mult") or 1)
    _, atom_basis = _split_custom_basis_entries(s.get("custom_basis") or [],s.get("basis",""),symbols)

    if s.get("coord_mode") == "int":
        from core.i18n import tr
        if (structure.get("xyz_labels",symbols)!=symbols or any(structure.get("xyz_annotations",[]))):
            raise ValueError(tr("片段、虚中心或同位素需要笛卡尔坐标。"))
        header = f"* int {charge} {mult}"
        raw_body = zmatrix_lines(symbols, coords / scale(build_bang_line(s)))
    else:
        header = f"* xyz {charge} {mult}"
        labels, annotations = fields(structure, symbols)
        factor = scale(build_bang_line(s) + "\n" + (s.get("extra_blocks") or ""))
        raw_body = [
            f"{sym:>3}  {row[0]/factor:.8f}  {row[1]/factor:.8f}  {row[2]/factor:.8f}"
            + (" " + suffix if suffix else "")
            for sym, row, suffix in zip(labels, coords, annotations, strict=True)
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


_SIMPLE_PAL = re.compile(
    r"(?im)^[ \t]*%pal[ \t\n]+nprocs[ \t]+(\d+)[ \t\n]+end[ \t]*$"
)


def format_input_layout(text: str, *, compact: bool = False) -> str:
    """Space top-level ORCA directives without reflowing data inside blocks."""
    text = text.replace("\r\n", "\n")
    pal = r"%pal nprocs \1 end" if compact else r"%pal\n  nprocs \1\nend"
    text = _SIMPLE_PAL.sub(pal, text)
    # Limit whitespace changes to directive boundaries, including manually
    # supplied % blocks. Preserve notes, nested basis sections and coordinates.
    out: list[str] = []
    for line in text.split("\n"):
        if line.lstrip().startswith("%") and out:
            while out and not out[-1].strip():
                out.pop()
            if out and (not compact or out[-1].lstrip().startswith(("!", "*", "$"))):
                out.append("")
        out.append(line)
    return "\n".join(out)


def _two_step(s, n_atoms, compact):
    """Both steps use the same initial geometry and orbital basis."""
    base = dict(s, task="sp", task_keyword="", dispersion="", libxc=False, scf_guess="",
                moinp_file="", def2j=False, autoaux=False, aux_basis="", aux_auto=False, ri_approx="")
    first = build_bang_line(dict(base,method="WB97M-V"))
    second = build_bang_line(dict(base,method="WB97M(2)"))
    basis = base.get("basis") or ""
    aux = s.get("aux_basis") or ""
    standard = basis.lower() in ("def2-svp","def2-tzvp","def2-tzvpp","def2-qzvp","def2-qzvpp")
    j = aux if aux.lower().endswith(("/j","/jk")) else ("def2/J" if standard else "AutoAux")
    c = aux if aux.lower().endswith("/c") else (basis+"/C" if standard else "AutoAux")
    def route(line, *extra):
        used = {word.upper() for word in line.split()}
        for token in extra:
            if token.upper() not in used:
                line += " " + token
                used.add(token.upper())
        return line
    blocks = build_percent_blocks(base,n_atoms)
    first = route(first, "SCNL", j)
    second = route(second, "SCNL", j, c, "NoIter", "CalcGuessEnergy")
    again = [*blocks]
    for i, block in enumerate(again):
        if block.lower().startswith("%scf"):
            again[i] = re.sub(r"(?i)end\s*$", "  IgnoreConv 1\nend",block)
            break
    else:
        again.append("%scf IgnoreConv 1 end")
    lines = ["%Compound", "NewStep", first, *blocks, "StepEnd", "ReadMOs(1);",
             "NewStep",second,*again,"%mp2 RI true end","StepEnd","End"]
    return format_input_layout("\n".join(lines)+"\n", compact=compact)


def build_summary(s: dict, n_atoms: int = 0, *, compact: bool = False) -> str:
    """关键词总结文本框内容 = 可选标题注释 + `!` 行 + `%` 块（不含几何块）。"""
    lines: list[str] = []
    title = (s.get("title") or "").strip()
    if title:
        lines.append("# " + title)
    if s.get("method")=="WB97M(2)":
        return "".join(line+"\n" for line in lines) + _two_step(s,n_atoms,compact)
    lines.append(build_bang_line(s))
    blocks = build_percent_blocks(s, n_atoms=n_atoms)
    if blocks:
        lines.append("")
        lines.extend(blocks)
    return format_input_layout("\n".join(lines) + "\n", compact=compact)


_EPRNMR_BLOCK_RE = re.compile(r"(?ims)^\s*%eprnmr\b.*?^\s*end\b")


def split_post_geometry_blocks(text: str) -> tuple[str, str]:
    """将 ORCA 要求置于坐标块 `* xyz ... *` 之后的 `%eprnmr ... end` 块拆分出来。"""
    found = [m.group(0).strip() for m in _EPRNMR_BLOCK_RE.finditer(text or "")]
    if not found:
        return text, ""
    pre = _EPRNMR_BLOCK_RE.sub("", text).strip()
    return pre, "\n\n".join(found)


def build_input(s: dict, structure: dict, *, compact: bool = False) -> str:
    """完整 .inp 文本 = 标题注释 + 关键词 + %块 + 几何块（%eprnmr 自动置于几何块之后）。"""
    n_atoms = len(structure.get("symbols") or [])
    lines: list[str] = []
    title = (s.get("title") or "").strip()
    if title:
        lines.append("# " + title)
    if s.get("method")=="WB97M(2)":
        lines.extend(build_geometry(s,structure))
        return "\n".join(lines)+"\n\n"+_two_step(s,n_atoms,compact)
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
    return format_input_layout("\n".join(lines) + "\n", compact=compact)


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
    from .mixed_basis import inheritance_conflict
    if inheritance_conflict(idx, cur):
        return False
    if int(cur.get("charge") or 0) != int(prev.get("charge") or 0):
        return True
    if int(cur.get("mult") or 1) != int(prev.get("mult") or 1):
        return True
    return False


def _geom_placeholder_line(idx: int, s: dict, n_atoms: int) -> str:
    mode = "int" if s.get("coord_mode") == "int" else "xyz"
    q = int(s.get("charge") or 0)
    m = int(s.get("mult") or 1)
    return f"# <<< GEOMETRY_JOB_{idx + 1}: * {mode} {q} {m} ({n_atoms} atoms) >>>"


def build_multi_job_summary(jobs: list[dict], n_atoms: int = 0, *, compact: bool = False) -> str:
    """多任务串联预览文本（1 个任务时与 `build_summary` 完全等价）。"""
    if not jobs:
        return ""
    if len(jobs) == 1:
        return build_summary(jobs[0], n_atoms=n_atoms, compact=compact)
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
    return format_input_layout("\n\n".join(sections) + "\n", compact=compact)


def build_multi_job_input(jobs: list[dict], structure: dict, *, compact: bool = False) -> str:
    """完整多任务 `$new_job` .inp 文本（1 个任务时与 `build_input` 完全等价）。"""
    if not jobs:
        return ""
    if len(jobs) == 1:
        return build_input(jobs[0], structure, compact=compact)
    n_atoms = len(structure.get("symbols") or [])
    from .mixed_basis import summary_error
    sections: list[str] = []
    for idx, job in enumerate(jobs):
        if error := summary_error(job, structure, idx, None):
            raise ValueError(error)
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
    return format_input_layout("\n\n".join(sections) + "\n", compact=compact)


_JOB_BOUNDARY = re.compile(r"(?im)(^[ \t]*\$new_job\b[^\n]*\n?)")
_COORD_HEADER = re.compile(r"(?im)^([ \t]*\*[ \t]*(?:xyzfile|xyz|int|gzmt)[ \t]+)[+-]?\d+[ \t]+\d+\b")


def with_current_coordinates(text, structure):
    """Keep a reference only when it still resolves to the requested structure."""
    from core.orca_coordinates import INPUT_HEADER, read_centers
    from pathlib import Path
    part=_JOB_BOUNDARY.split(text)[0]
    header = INPUT_HEADER.search(part)
    if not header:
        return text
    if structure.get("geometry_edited") and structure.get("charge") is not None and structure.get("mult"):
        text=text[:header.start(2)]+str(structure["charge"])+" "+str(structure["mult"])+text[header.end(3):]
        part=_JOB_BOUNDARY.split(text)[0]
        header=INPUT_HEADER.search(part)
    if header[1].lower() in ("xyzfile","int"):
        only_ref=header[1].lower()=="xyzfile"
        if only_ref and not (header[4] or "").strip():
            return text
        src=structure.get("source_path")
        try:
            original=read_centers(part,Path(src).parent if src else None)
            if ([row.symbol for row in original]==list(structure["symbols"]) and
                np.allclose([row.xyz for row in original],structure["coords"],rtol=0,atol=1e-7)
                and not structure.get("external_geometry")):
                return text
        except (ValueError,OSError):
            pass
        end=header.end()
        if not only_ref:
            close=re.search(r"(?m)^[ \t]*\*[ \t]*(?:#[^\n]*)?$",part[end:])
            if not close:
                return None
            end+=close.end()
        settings={"charge":int(header[2]),"mult":int(header[3])}
        block=build_geometry(settings,dict(structure,coords=np.asarray(structure["coords"])/scale(part)))
        return text[:header.start()]+"\n".join(block)+text[end:]
    try:
        return replace_xyz(text, structure["symbols"], structure["coords"])
    except ValueError:
        return None


def relocate_references(text,source,target):
    """Retain external coordinates when Save As moves a job to another folder."""
    from pathlib import Path
    from core.orca_coordinates import HEADER
    from core.orca_syntax import uncomment
    if not source or Path(source).parent.resolve()==Path(target).parent.resolve():
        return text
    for m in reversed(list(HEADER.finditer(uncomment(text)))):
        if m[1].lower()!="xyzfile" or not (m[4] or "").strip():
            continue
        path=m[4].strip()
        original=Path(path.strip("\'\""))
        if original.is_absolute():
            continue
        resolved=(Path(source).parent/original).resolve()
        if resolved.is_file():
            a=m.start(4)
            text=text[:a]+'"'+str(resolved)+'"'+text[a+len(path):]
    return text


def patch_restored(text, index, before, after, n_atoms):
    """Edit only the active step, retaining unsupported directives, comments and other jobs."""
    from core.orca_scheduler import patch_resources
    from core.orca_syntax import uncomment
    from collections import Counter
    parts = _JOB_BOUNDARY.split(text)
    part = parts[index * 2]
    changes = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    if "title" in changes:
        start_title = str(before.get("title") or "").strip()
        new_title = str(after.get("title") or "").strip()
        replacement = "# " + new_title + "\n" if new_title else ""
        if start_title:
            old_title = re.compile(r"(?m)^[ \t]*#+[ \t]*" + re.escape(start_title) + r"[ \t]*(?:\n|$)")
            part, count = old_title.subn(lambda _: replacement, part, count=1)
            if not count:
                raise ValueError
        elif replacement:
            part = replacement + part
    if changes & {"inherit_geometry", "coord_mode"}:
        if before.get("_full_geometry"):
            raise ValueError
        placeholder = r"(?m)^# <<< GEOMETRY_JOB_\d+: [^\n]*>>>[ \t]*$"
        inherited = "# (Inherits final geometry, charge, and multiplicity from previous job)"
        if after.get("inherit_geometry"):
            part = re.sub(placeholder, inherited, part)
        elif index or re.search(placeholder, part):
            marker = _geom_placeholder_line(index, after, n_atoms)
            if inherited in part:
                part = part.replace(inherited, marker, 1)
            elif re.search(placeholder, part):
                part = re.sub(placeholder, marker, part, count=1)
            else:
                part = part.rstrip() + "\n\n" + marker + "\n"
    part = patch_resources(part, after.get("nprocs") if "nprocs" in changes else None,
                           after.get("maxcore") if "maxcore" in changes else None)
    if changes & {"charge", "mult"}:
        part, count = _COORD_HEADER.subn(lambda m: f"{m[1]}{after['charge']} {after['mult']}", part)
        if not count and not before.get("_full_geometry"):
            # The editor normally keeps coordinates separate. A serial job
            # may have a placeholder instead of a literal * xyz section.
            part = re.sub(r"(?im)^(# <<< GEOMETRY_JOB_\d+: \* (?:xyz|int) )[-+]?\d+ \d+",
                          lambda m: f"{m[1]}{after['charge']} {after['mult']}", part)
        elif count != 1:
            raise ValueError
    def tokens(cfg):
        return re.findall(r"(?:[^\s,()]|\([^()]*\))+", build_bang_line(cfg).lstrip("! "))
    old, new = tokens(before), tokens(after)
    remove = Counter(t.casefold() for t in old) - Counter(t.casefold() for t in new)
    add = Counter(new) - Counter(old)
    if remove or add:
        def replace_token(m):
            key = m[0].casefold()
            if not remove[key]:
                return m[0]
            remove[key] -= 1
            return ""
        lines = part.splitlines(keepends=True)
        first = None
        for i,line in enumerate(lines):
            if not line.lstrip().startswith("!"):
                continue
            first = i if first is None else first
            spans=[]
            for match in re.finditer(r"(?:[^\s,!()]|\([^()]*\))+",uncomment(line)):
                if not replace_token(match):
                    spans.append(match.span())
            for a,b in reversed(spans):
                line=line[:a]+line[b:]
            lines[i]=line
        # Defaults inferred for omitted route fields need no deletion from the source.
        implicit = {str(before.get(k) or "").casefold() for k in ("basis", "method", "task_keyword")}
        implicit.update(("sp", "def2/j"))
        if set(+remove) - implicit:
            raise ValueError
        if add:
            added = " ".join(add.elements())
            if first is None:
                lines.insert(0, "! " + added + "\n")
            else:
                line = lines[first]
                code, mark, comment = line.partition("#")
                tail = " #" + comment if mark else ("\n" if line.endswith("\n") else "")
                lines[first] = code.rstrip() + " " + added + tail
        part = "".join(lines)
    if "custom_basis" in changes:
        from .mixed_basis import read_section,atom_rule
        if any(atom_rule(r) for r in after.get("custom_basis") or []) and not _COORD_HEADER.search(part) and before.get("_full_geometry"):
            raise ValueError
        _, part = read_section(part, rewrite=after.get("custom_basis") or [], n_atoms=n_atoms,primary=after.get("basis") or "")

    def blocks(cfg):
        if "custom_basis" in changes:
            cfg = dict(cfg, custom_basis=[])
        return [b for b in build_percent_blocks(cfg, n_atoms=n_atoms)
                if not re.match(r"(?i)^%(?:pal|maxcore)\b", b)]
    prev, now = blocks(before), blocks(after)
    # A form may represent only a subset of %scf. Patch individual fields
    # without deleting tolerances and nested directives not shown in the form.
    old_scf = next((b for b in prev if b.lower().startswith("%scf")), "")
    new_scf = next((b for b in now if b.lower().startswith("%scf")), "")
    if old_scf != new_scf and re.search(r"(?im)^[ \t]*%scf\b", part):
        starts = list(re.finditer(r"(?im)^[ \t]*%scf\b", part))
        if len(starts) != 1:
            raise ValueError
        start = starts[0].end()
        masked = uncomment(part[start:])
        end = re.search(r"(?im)\bend\b|^[ \t]*[%*!$]", masked)
        if not end or end[0].lower() != "end":
            raise ValueError
        body = part[start:start+end.start()]
        def fields(block):
            return {k.lower(): (k, v) for k,v in
                    (line.strip().split(None, 1) for line in block.splitlines()[1:-1] if line.strip())}
        left, right = fields(old_scf), fields(new_scf)
        for key in sorted(left.keys() | right.keys()):
            if left.get(key) == right.get(key):
                continue
            if key not in {"maxiter", "tole", "tolrmsp", "tolmaxp", "tolg", "convforced", "guess"}:
                raise ValueError
            value = " ".join(right[key]) if key in right else ""
            mask = uncomment(body)
            hits = list(re.finditer(r"(?i)\b" + key + r"[ \t]+\S+", mask))
            if len(hits) > 1:
                raise ValueError
            if hits:
                body = body[:hits[0].start()] + value + body[hits[0].end():]
            elif value:
                body += "\n  " + value + "\n"
        part = part[:start] + body + part[start+end.start():]
        if old_scf:
            prev.remove(old_scf)
        if new_scf:
            now.remove(new_scf)
    for block in prev:
        if block in now:
            now.remove(block)
            continue
        if part.count(block) != 1:
            raise ValueError
        part = part.replace(block, "", 1)
    for block in now:
        name = block.split()[0]
        if re.search(r"(?im)^[ \t]*" + re.escape(name) + r"\b", part):
            raise ValueError
        header = _COORD_HEADER.search(part)
        at = header.start() if header and name.lower() != "%eprnmr" else len(part)
        part = part[:at].rstrip() + "\n\n" + block + "\n\n" + part[at:]
    # Switching between Bohr and angstroms must convert all three components
    # of the original (possibly user-edited) geometry in the same transaction.
    old_part = parts[2 * index]
    if scale(old_part) != scale(part):
        from core.orca_coordinates import HEADER, inline

        header = HEADER.search(old_part)
        if header and header[1].lower() == "xyz":
            old_rows = inline(old_part, header)
            part = replace_xyz(part, [c.symbol for c in old_rows], [c.xyz for c in old_rows])
            if part is None:
                raise ValueError
        elif _COORD_HEADER.search(old_part):
            raise ValueError
    parts[2 * index] = part
    return "".join(parts)
