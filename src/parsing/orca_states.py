# -*- coding: utf-8 -*-
"""parsing.orca_states —— 电子结构附加信息：自旋污染 ⟨S²⟩、隐式溶剂化、CASSCF / NEVPT2 态、
多作业（$new_job）分段、SOC 校正吸收谱与磷光（ESD）。

所有函数只接收已解码文本（大文件路径传入局部窗口拼接的文本），返回 JSON 友好的 dict / list，
缺失时返回空值，绝不抛异常（解析失败按「无此数据」处理）。
"""
from __future__ import annotations

import re

_NUM = r"[-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?"
_EH_KCAL = 627.509474


def _f(s: str) -> float:
    return float(s.replace("D", "E").replace("d", "e"))


# ------------------------------------------------------------------ ⟨S²⟩

_S2_RE = re.compile(rf"Expectation value of <S\*\*2>\s*:\s*({_NUM})")
_S2_IDEAL_RE = re.compile(rf"Ideal value S\*\(S\+1\) for S=({_NUM})\s*:\s*({_NUM})")


def parse_spin_contamination(text: str) -> dict | None:
    """开壳层 UHF / UKS 的 ⟨S²⟩：最后一次 SCF 的值、理想值与偏差，以及历次 SCF 的序列。"""
    vals = [_f(m.group(1)) for m in _S2_RE.finditer(text)]
    if not vals:
        return None
    ideal = None
    spin = None
    last_ideal = None
    for last_ideal in _S2_IDEAL_RE.finditer(text):
        pass
    if last_ideal is not None:
        spin, ideal = _f(last_ideal.group(1)), _f(last_ideal.group(2))
    # ORCA 每次 SCF 会把同一值打印两遍（警告段 + 汇总段），按相邻去重得到逐次 SCF 序列
    history: list[float] = []
    for v in vals:
        if not history or abs(history[-1] - v) > 1e-9:
            history.append(v)
    s2 = vals[-1]
    out = {"s2": s2, "ideal": ideal, "spin": spin,
           "deviation": (s2 - ideal) if ideal is not None else None,
           "history": history}
    if ideal is not None:
        # 常用经验判据：偏差超过理想值的 10% 视为自旋污染显著
        out["contaminated"] = abs(s2 - ideal) > max(0.1 * ideal, 0.05)
    return out


# ------------------------------------------------------------------ 隐式溶剂化

def parse_solvation(text: str) -> dict | None:
    """CPCM / SMD 隐式溶剂化：模型、溶剂、介电常数、折射率与溶剂化能量项（取最后一次 SCF）。"""
    head = text.rfind("CPCM SOLVATION MODEL")
    scope = text[head:] if head >= 0 else text   # 多作业换溶剂时，参数与能量取自同一次计算
    diel = list(re.finditer(rf"CPCM Dielectric\s*:\s*({_NUM})\s*Eh", scope))
    if head < 0 and not diel:
        return None
    out: dict = {"model": "CPCM", "solvent": None, "epsilon": None, "refrac": None,
                 "dielectric_energy_eh": None, "cds_energy_eh": None}
    block = text[head:head + 4000] if head >= 0 else ""
    m = re.search(rf"Epsilon\s+\.\.\.\s+({_NUM})", block)
    if m:
        out["epsilon"] = _f(m.group(1))
    m = re.search(rf"Refrac\s+\.\.\.\s+({_NUM})", block)
    if m:
        out["refrac"] = _f(m.group(1))
    m = re.search(r"Solvent:\s+\.\.\.\s+(\S[^\r\n]*)", block)
    if m:
        out["solvent"] = m.group(1).strip()
    if diel:
        out["dielectric_energy_eh"] = _f(diel[-1].group(1))
    # SMD：ORCA 6 在能量分项中给出 SMD CDS (Gcds)，旧版本以 kcal/mol 给出 CDS 校正
    cds = list(re.finditer(rf"SMD CDS \(Gcds\)\s*:\s*({_NUM})\s*Eh", scope))
    if cds:
        out["cds_energy_eh"] = _f(cds[-1].group(1))
    else:
        cds_k = list(re.finditer(rf"SMD CDS free energy correction energy\s*:\s*({_NUM})\s*Kcal/mol",
                                 scope, re.I))
        if cds_k:
            out["cds_energy_eh"] = _f(cds_k[-1].group(1)) / _EH_KCAL
    if out["cds_energy_eh"] is not None or re.search(r"\bSMD\b[^\n]*(?:model|solvent)", block, re.I):
        out["model"] = "SMD"
    parts = [v for v in (out["dielectric_energy_eh"], out["cds_energy_eh"]) if v is not None]
    out["solvation_energy_eh"] = sum(parts) if parts else None
    return out


# ------------------------------------------------------------------ CASSCF / NEVPT2

_ROOT_RE = re.compile(rf"^ROOT\s+(\d+):\s+E=\s*({_NUM})\s*Eh", re.M)
_BLOCK_RE = re.compile(r"CAS-SCF STATES FOR BLOCK\s+(\d+)\s+MULT=\s*(\d+)\s+NROOTS=\s*(\d+)")
_CFG_RE = re.compile(rf"^\s+({_NUM})\s+\[\s*\d+\]:\s+(\S+)", re.M)


def parse_casscf(text: str) -> dict | None:
    """最后一次 CASSCF 结果：总能量、各自旋块的根（能量 + 主要组态）、SA-CASSCF 跃迁能。"""
    hits = [m.start() for m in re.finditer(r"^CASSCF RESULTS\s*$", text, re.M)]
    if not hits:
        return None
    energies = [_f(m.group(1)) for m in re.finditer(
        rf"Final CASSCF energy\s*:\s*({_NUM})\s*Eh", text)]
    i = hits[-1]
    end_m = re.search(r"^\s*DENSITY MATRIX\s*$|^ORCA TERMINATED|^\s*NEVPT2", text[i:i + 400_000], re.M)
    seg = text[i:i + (end_m.start() if end_m else 400_000)]
    states: list[dict] = []
    blocks = list(_BLOCK_RE.finditer(seg))
    for bi, b in enumerate(blocks):
        b_end = blocks[bi + 1].start() if bi + 1 < len(blocks) else len(seg)
        bseg = seg[b.end():b_end]
        roots = list(_ROOT_RE.finditer(bseg))
        for ri, r in enumerate(roots):
            r_end = roots[ri + 1].start() if ri + 1 < len(roots) else len(bseg)
            cfgs = [{"weight": _f(c.group(1)), "config": c.group(2)}
                    for c in _CFG_RE.finditer(bseg[r.end():r_end])][:6]
            states.append({"block": int(b.group(1)), "mult": int(b.group(2)),
                           "root": int(r.group(1)), "energy_eh": _f(r.group(2)),
                           "configs": cfgs})
    trans: list[dict] = []
    t = seg.find("SA-CASSCF TRANSITION ENERGIES")
    if t >= 0:
        for m in re.finditer(rf"^\s*(\d+):\s+(\d+)\s+(\d+)\s+({_NUM})\s+({_NUM})\s+({_NUM})",
                             seg[t:t + 20_000], re.M):
            trans.append({"state": int(m.group(1)), "root": int(m.group(2)),
                          "mult": int(m.group(3)), "de_eh": _f(m.group(4)),
                          "de_ev": _f(m.group(5)), "de_cm": _f(m.group(6))})
    occ = None
    m = re.search(r"N\(occ\)=\s*((?:[-+\d.]+\s+)+)", text[max(0, i - 4000):i])
    if m:
        occ = [_f(x) for x in m.group(1).split()]
    return {"final_energy_eh": energies[-1] if energies else None,
            "energy_history": energies, "n_results": max(len(hits), len(energies)),
            "states": states, "transitions": trans, "active_occupations": occ}


def parse_nevpt2(text: str) -> dict | None:
    """NEVPT2（含 QD-NEVPT2）：各根总能量与能量校正；若有跃迁能表一并给出。"""
    i = text.rfind("NEVPT2 Results")
    if i < 0:
        i = text.rfind("NEVPT2 RESULTS")
    if i < 0:
        return None
    seg = text[i:i + 200_000]
    roots: list[dict] = []
    cur: dict | None = None
    mult = None
    for line in seg.splitlines():
        mm = re.search(r"\bMULT\s*=?\s*(\d+)", line)
        if mm:
            mult = int(mm.group(1))
        mr = re.search(r"\bROOT\s*=?\s*(\d+)", line)
        if mr:
            cur = {"mult": mult, "root": int(mr.group(1))}
            continue
        if mm:
            continue
        m = re.search(rf"Total Energy Correction\s*:\s*dE\s*=\s*({_NUM})", line)
        if m:
            if cur is None:
                cur = {"mult": mult}
            cur["correction_eh"] = _f(m.group(1))
            continue
        m = re.search(rf"Total Energy \(E0\+dE\)\s*:\s*E\s*=\s*({_NUM})", line) or \
            re.search(rf"Total Energy \(E0\+dE\)\s*:\s*({_NUM})", line)
        if m:
            entry = dict(cur or {"mult": mult})
            entry["energy_eh"] = _f(m.group(1))
            roots.append(entry)
            cur = None
    trans: list[dict] = []
    t = seg.find("TRANSITION ENERGIES")
    if t >= 0:
        for m in re.finditer(rf"^\s*(\d+):\s+(\d+)\s+(\d+)\s+({_NUM})\s+({_NUM})\s+({_NUM})",
                             seg[t:t + 20_000], re.M):
            trans.append({"state": int(m.group(1)), "root": int(m.group(2)),
                          "mult": int(m.group(3)), "de_eh": _f(m.group(4)),
                          "de_ev": _f(m.group(5)), "de_cm": _f(m.group(6))})
    if not roots and not trans:
        return None
    return {"roots": roots, "transitions": trans}


# ------------------------------------------------------------------ 多作业

JOB_FLAGS: tuple[tuple[str, str], ...] = (
    ("opt", "GEOMETRY OPTIMIZATION CYCLE"), ("freq", "VIBRATIONAL FREQUENCIES"),
    ("tddft", "ABSORPTION SPECTRUM VIA"), ("nmr", "CHEMICAL SHIELDING SUMMARY"),
    ("casscf", "CASSCF RESULTS"), ("thermo", "THERMOCHEMISTRY"),
)
JOB_MARKER_RE = re.compile(r"\${4,}\s*JOB NUMBER\s+(\d+)\s*\${2,}")
_ENERGY_RE = re.compile(rf"FINAL SINGLE POINT ENERGY\s+({_NUM})")


def split_jobs(text: str) -> list[dict]:
    """按 ORCA「JOB NUMBER n」分隔线把多作业输出切段，给出各作业的偏移、任务关键词与末能量。

    单作业返回空列表（调用方据此判断是否为多作业输出）。
    """
    marks = [(m.start(), int(m.group(1))) for m in JOB_MARKER_RE.finditer(text)]
    if not marks:
        return []
    bounds = [(0, 1)] + marks
    jobs: list[dict] = []
    for k, (start, num) in enumerate(bounds):
        end = bounds[k + 1][0] if k + 1 < len(bounds) else len(text)
        seg = text[start:end]
        energies = _ENERGY_RE.findall(seg)
        flags = [key for key, pat in JOB_FLAGS if pat in seg]
        jobs.append({"job": num, "offset": start, "length": end - start,
                     "final_energy": _f(energies[-1]) if energies else None,
                     "n_energies": len(energies), "contains": flags})
    return jobs


# ------------------------------------------------------------------ SOC / 磷光

def parse_soc_absorption(text: str) -> list[dict]:
    """SOC 校正后的吸收谱（TD-DFT + SOC）：跃迁、能量、波长与振子强度。"""
    i = text.rfind("SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS")
    if i < 0:
        i = text.rfind("SPIN ORBIT CORRECTED ABSORPTION SPECTRUM")
    if i < 0:
        return []
    end = min(len(text), i + 80_000)
    for marker in ("SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION VELOCITY",
                   "SOC CORRECTED CD SPECTRUM", "Timings", "TOTAL RUN TIME"):
        k = text.find(marker, i + 20)
        if k != -1:
            end = min(end, k)
    out: list[dict] = []
    for line in text[i:end].splitlines():
        if "->" in line:
            m = re.match(r"^\s*(\S+(?:\s+[A-Za-z][\w']*)?)\s*->\s*(\S+(?:\s+[A-Za-z][\w']*)?)\s+(.+)$", line)
            if not m:
                continue
            nums = re.findall(_NUM, m.group(3))
            if len(nums) < 4:
                continue
            ev, cm, wl, fosc = (_f(x) for x in nums[:4])
            lhs, rhs = (" ".join(g.split()) for g in (m.group(1), m.group(2)))
            out.append({"transition": f"{lhs} -> {rhs}", "energy_ev": ev,
                        "energy_cm": cm, "wavelength_nm": wl, "fosc": fosc})
            continue
        m = re.match(rf"^\s*(\d+)\s+(\d+)\s+({_NUM})\s+({_NUM})\s+({_NUM})", line)
        if m:   # 旧格式：States  Energy(cm-1)  Wavelength(nm)  fosc …
            cm, wl, fosc = _f(m.group(3)), _f(m.group(4)), _f(m.group(5))
            out.append({"transition": f"{m.group(1)} -> {m.group(2)}", "energy_ev": cm / 8065.544,
                        "energy_cm": cm, "wavelength_nm": wl, "fosc": fosc})
    return out


def parse_phosphorescence(text: str) -> dict | None:
    """ESD(PHOSP) 磷光：辐射速率常数（各 Ms 分量与平均）与光谱峰表（若有）。"""
    i = text.find("PHOSPHORESCENCE")
    if i < 0:
        return None
    seg = text[i:i + 200_000]
    rates = [_f(m.group(1)) for m in re.finditer(
        rf"phosphorescence rate constant(?: is)?\s*:?\s*({_NUM})\s*s-?1", seg, re.I)]
    avg = None
    m = re.search(rf"(?:average|mean)[^\n]*rate[^\n]*?({_NUM})\s*s-?1", seg, re.I)
    if m:
        avg = _f(m.group(1))
    peaks: list[dict] = []
    for line in seg.splitlines():
        m = re.match(rf"^\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*$", line)
        if m:
            x1, x2, inten = _f(m.group(1)), _f(m.group(2)), _f(m.group(3))
            if inten > 0:
                peaks.append({"energy_cm": x1, "wavelength_nm": x2, "intensity": inten})
    if not rates and not peaks and avg is None:
        return None
    if avg is None and len(rates) == 3:
        # 三个 Ms 子能级齐全时才给出平均速率；单个子能级不能代表平均值与辐射寿命
        avg = sum(rates) / 3.0
    return {"rates_s": rates, "average_rate_s": avg, "peaks": peaks}


def parse_all(text: str) -> dict:
    """一次性解析全部附加信息（小文件路径）；大文件路径对拼接窗口调用同一函数。"""
    return {
        "spin_contamination": parse_spin_contamination(text),
        "solvation": parse_solvation(text),
        "casscf": parse_casscf(text),
        "nevpt2": parse_nevpt2(text),
        "uvvis_soc": parse_soc_absorption(text),
        "phosphorescence": parse_phosphorescence(text),
    }
