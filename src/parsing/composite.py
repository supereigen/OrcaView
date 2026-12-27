# -*- coding: utf-8 -*-
"""parsing.composite —— 热力学组合计算自动识别（低精度 Opt+Freq + 高精度 SP）。

判定策略（两阶段，兼顾速度与鲁棒性）：
1. 粗筛：一个文档含热化学频率结果（thermochemistry），另一个文档为不同计算级别的单点能
   （final_energy 且无频率热化学，或明显更高级别方法/基组），且电荷/多重度/原子数一致。
2. 精判：按元素建立一一映射，用保留手性的刚体对齐核验坐标与局部成键关系。

组合热力学公式：
    G_composite = E_high + (G_low - E_el_low) = E_high + G_corr_low
    H_composite = E_high + (H_low - E_el_low) = E_high + H_corr_low
    U_composite = E_high + (U_low - E_el_low)
    E_ZPE_comp  = E_high + ZPE_low
"""
from __future__ import annotations

from core.cancellation import checkpoint

import math
import re
from functools import lru_cache
from collections import Counter

import numpy as np

from core.elements import hill_formula, lookup

KCAL_PER_EH = 627.509474


def _route_level_score(route: str | None) -> tuple[int, int]:
    """粗估计算方法与基组精度级别，用于区分低精度与高精度（分数越高越精确）。"""
    u = (route or "").upper()
    # 方法级别
    if any(k in u for k in ("CCSD(T)", "DLPNO-CCSD", "CCSDT", "FCI", "CASPT2", "NEVPT2", "MRCI")):
        m_score = 60
    elif any(k in u for k in ("B2PLYP", "DSD-", "PWPB95", "MP2", "RI-MP2", "DLPNO-MP2")):
        m_score = 45
    elif any(k in u for k in ("WB97", "M06", "CAM-B3LYP", "LC-", "B3LYP", "PBE0", "TPSSH", "M08", "MN15")):
        m_score = 35
    elif any(k in u for k in ("PBE", "BLYP", "BP86", "TPSS", "SCAN", "R2SCAN", "M06L")):
        m_score = 25
    elif any(k in u for k in ("HF", "RHF", "UHF")):
        m_score = 18
    elif any(k in u for k in ("XTB", "GFN", "PM3", "AM1", "HF-3C", "PBEH-3C", "B97-3C")):
        m_score = 10
    else:
        m_score = 20

    # 基组级别
    if any(k in u for k in ("QZV", "CC-PVQZ", "PVQZ", "DEF2-QZVP", "MA-DEF2-QZVP")):
        b_score = 40
    elif any(k in u for k in ("TZV", "CC-PVTZ", "PVTZ", "DEF2-TZVP", "6-311")):
        b_score = 30
    elif any(k in u for k in ("DZV", "SVP", "CC-PVDZ", "PVDZ", "DEF2-SVP", "6-31G")):
        b_score = 20
    elif any(k in u for k in ("STO-3G", "3-21G", "MINI", "SV ")):
        b_score = 10
    else:
        b_score = 15

    return m_score, b_score


def _doc_formula(doc: dict) -> str:
    geom = doc.get("geometry") or []
    return hill_formula(Counter(a["symbol"] for a in geom))


def _geometry_key(atoms):
    return tuple((a["symbol"], a["x"], a["y"], a["z"]) for a in atoms)


@lru_cache(maxsize=24)
def _aligned_rmsd(a: tuple, b: tuple) -> float:
    """RMSD after a proper rotation. Never interchange different elements.

    Most SP files keep the optimization atom order. Only take the more
    expensive path for reordered structures. Reject ambiguous matches safely.
    """
    inf = float("inf")
    if not a or len(a) != len(b):
        return inf
    if a == b:
        return 0.0
    sa, sb = [p[0] for p in a], [p[0] for p in b]
    if Counter(sa) != Counter(sb):
        return inf
    x, y = (np.array([p[1:] for p in g], dtype=float) for g in (a, b))
    if not np.isfinite(x).all() or not np.isfinite(y).all():
        return inf
    x -= x.mean(axis=0)
    y -= y.mean(axis=0)
    n = len(x)
    radii = np.array([lookup(s)["rcov"] for s in sa])

    def score(target):
        u, _, vt = np.linalg.svd(x.T @ target)
        u[:, -1] *= np.sign(np.linalg.det(u @ vt))
        residual = np.linalg.norm(x @ u @ vt - target, axis=1)
        # A moved substituent must not disappear into a large molecule's mean.
        if residual.max() > 0.45:
            return inf
        if residual.max() > 0.075:
            for start in range(0, n, 64):
                block = slice(start, start + 64)
                cut = 1.2 * (radii[block, None] + radii)
                dx, dy = (np.linalg.norm(c[block, None] - c, axis=2) for c in (x, target))
                if np.any((np.minimum(dx, dy) < cut - 0.075) & (np.maximum(dx, dy) > cut + 0.075)):
                    return inf
        return float(np.sqrt(np.mean(residual ** 2)))

    best = score(y) if sa == sb else inf
    if best < 1e-5:
        return best
    # Resolve permutations with signatures invariant to translation and rotation.
    # Limit quadratic storage to small structures. Alignment validates the result.
    if n > 256:
        ia, ib = (np.lexsort((np.linalg.norm(c, axis=1), symbols))
                  for c, symbols in ((x, sa), (y, sb)))
        return min(best, score(y[ib[np.argsort(ia)]]))

    def signatures(c, symbols):
        distances = np.linalg.norm(c[:, None] - c, axis=2)
        parts = [np.sort(distances[:, np.array(symbols) == s], axis=1) for s in sorted(set(symbols))]
        return distances, np.hstack(parts)

    da, fa = signatures(x, sa)
    db, fb = signatures(y, sb)
    order = sorted(range(n), key=lambda i: sa.count(sa[i]))
    assigned = []
    remaining = set(range(n))
    for i in order:
        options = [j for j in remaining if sb[j] == sa[i]]
        # Previous anchors disambiguate atoms in symmetric groups.
        def cost(j):
            return np.mean((fa[i] - fb[j]) ** 2) + sum(
                (da[i, k] - db[j, l]) ** 2 for k, l in assigned)
        selected = min(options, key=cost)
        assigned.append((i, selected))
        remaining.remove(selected)
    perm = [j for i, j in sorted(assigned)]
    return min(best, score(y[perm]))


def _geometry_distance_rmsd(geom_a: list[dict], geom_b: list[dict]) -> float:
    return _aligned_rmsd(_geometry_key(geom_a), _geometry_key(geom_b))


def _compatible_centers(a,b):
    from core.elements import atomic_mass
    def signature(d):
        geom=d.get("geometry") or []
        syms=[atom["symbol"] for atom in geom]
        masses=d.get("isotope_masses") or d.get("atomic_masses") or [None]*len(syms)
        if len(masses)!=len(syms):
            return None
        labels=d.get("xyz_labels") or syms
        charges=d.get("nuclear_charges") or [None]*len(syms)
        if len(labels)!=len(syms) or len(charges)!=len(syms):
            return None
        return [(s,lab,z,float(m or atomic_mass(s))) for s,lab,z,m in zip(syms,labels,charges,masses)]
    aa,bb=signature(a),signature(b)
    if not aa or not bb or len(aa)!=len(bb):
        return False
    return all(r[:3]==s[:3] and abs(r[3]-s[3])<0.02 for r,s in zip(aa,bb))


def _trusted(doc):
    energy = doc.get("final_energy")
    return (
        doc.get("terminated_normally") is True
        and not doc.get("geometry_pending")
        and not doc.get("vibration_pending")
        and doc.get("scf_converged") is not False
        and (not (doc.get("is_opt") or doc.get("task") in ("opt","optts","optfreq") or
                  re.search(r"(?i)(?:^|\s)(?:tight|loose|verytight)?opt(?:ts)?\b",doc.get("route") or "")) or doc.get("converged") is True)
        and not doc.get("error_terminated")
        and not doc.get("_quick_preview")
        and doc.get("charge") is not None
        and bool(doc.get("multiplicity"))
        and isinstance(energy, (int, float))
        and math.isfinite(energy)
    )


def _medium(doc):
    sol = doc.get("solvation") or {}
    route = re.search(r"(?i)\b(CPCM|SMD|COSMO|ALPB)\s*(?:\(([^)]+)\))?", doc.get("route") or "")
    model = sol.get("model") or (route[1] if route else "")
    solvent = sol.get("solvent") or (route[2] if route else "")
    return " ".join(str(p) for p in (model, solvent, sol.get("epsilon")) if p) or "—"


def compute_composite(low_doc: dict, high_doc: dict, geom_rmsd: float) -> dict | None:
    """用低级别 Opt+Freq 的热化学校正与高级别 SP 电子能计算组合热力学。"""
    thermos = low_doc.get("thermochemistry") or []
    e_high = high_doc.get("final_energy")
    if not thermos or not _trusted(low_doc) or not _trusted(high_doc):
        return None
    if any(low_doc[k]!=high_doc[k] for k in ("charge","multiplicity")):
        return None
    if not _compatible_centers(low_doc,high_doc):
        return None
    t_low = thermos[-1]
    e_low = t_low.get("electronic_energy_eh")
    if e_low is None:
        e_low = low_doc.get("final_energy")
    if e_low is None or not math.isfinite(e_low) or abs(low_doc["final_energy"]-e_low)>1e-6:
        return None

    zpe = t_low.get("zpe_eh")
    h_low = t_low.get("enthalpy_eh")
    g_low = t_low.get("gibbs_eh")
    u_low = t_low.get("inner_energy_eh")
    g_corr = t_low.get("gibbs_corr_eh")
    if g_corr is None and g_low is not None:
        g_corr = g_low - e_low
    h_corr = t_low.get("enthalpy_corr_eh")
    if h_corr is None and h_low is not None:
        h_corr = h_low - e_low
    u_corr = (u_low - e_low) if u_low is not None else None

    g_comp = (e_high + g_corr) if g_corr is not None else None
    h_comp = (e_high + h_corr) if h_corr is not None else None
    u_comp = (e_high + u_corr) if u_corr is not None else None
    zpe_comp = (e_high + zpe) if zpe is not None else None

    return {
        "formula": _doc_formula(low_doc),
        "imaginary_modes":[(f.get("mode"), f.get("freq")) for f in low_doc.get("frequencies",[]) if f.get("imaginary")],
        "scf_unknown":[k for k,d in (("low",low_doc),("high",high_doc)) if d.get("scf_converged") is None],
        "low_medium": _medium(low_doc),
        "high_medium": _medium(high_doc),
        "reference": t_low,
        "low_geometry": low_doc["geometry"],
        "frequencies": low_doc.get("frequencies", []),
        "multiplicity": low_doc["multiplicity"],
        "masses": low_doc.get("atomic_masses"),
        "temperature_k": t_low.get("temperature_k"),
        "pressure_atm": t_low.get("pressure_atm"),
        "low_level_file": low_doc.get("source_file"),
        "low_level_path": low_doc.get("source_path"),
        "low_level_route": low_doc.get("route") or "",
        "high_level_file": high_doc.get("source_file"),
        "high_level_path": high_doc.get("source_path"),
        "high_level_route": high_doc.get("route") or "",
        "geometry_rmsd_ang": round(geom_rmsd, 5),
        "e_low_eh": e_low,
        "e_high_eh": e_high,
        "delta_e_elec_kcal": (e_high - e_low) * KCAL_PER_EH,
        "zpe_eh": zpe,
        "enthalpy_corr_eh": h_corr,
        "gibbs_corr_eh": g_corr,
        "entropy_j_mol_k": t_low.get("entropy_j_mol_k"),
        "composite_zpe_eh": zpe_comp,
        "composite_u_eh": u_comp,
        "composite_enthalpy_eh": h_comp,
        "composite_gibbs_eh": g_comp,
    }


def detect_composite_pairs(docs: list[dict], *, rmsd_tol: float = 0.05,
                           single_point_only: bool = False, explicit=False) -> list[dict]:
    """从一组已解析文档中自动识别热力学组合计算配对（低级 Opt+Freq + 高级 SP）。

    返回匹配到的组合热力学结果列表，并把结果挂回对应文档的
    `composite_thermochemistry` 字段中方便热力学面板直接展示。
    """
    if len(docs) < 2:
        return []

    low_cands = [d for d in docs if d.get("thermochemistry") and d.get("geometry") and _trusted(d)]
    sp_cands = [d for d in docs if _trusted(d) and d.get("geometry")]
    if single_point_only:
        sp_cands = [d for d in sp_cands if d.get("task") == "sp"]

    pairs: list[dict] = []
    used_high: set[int] = set()

    for low in low_cands:
        checkpoint()
        low_formula = _doc_formula(low)
        low_charge = low.get("charge")
        low_mult = low.get("multiplicity")
        low_score = sum(_route_level_score(low.get("route")))

        best_match: tuple[float, int, dict, float] | None = None
        for hi_idx, high in enumerate(sp_cands):
            if hi_idx % 64 == 0:
                checkpoint()
            if high is low or hi_idx in used_high:
                continue
            # 粗筛：同一分子基本特征（原子数/化学式/电荷/多重度）
            if len(high.get("geometry") or []) != len(low.get("geometry") or []):
                continue
            if _doc_formula(high) != low_formula:
                continue
            if (low_charge is not None and high.get("charge") is not None
                    and low_charge != high.get("charge")):
                continue
            if (low_mult is not None and high.get("multiplicity") is not None
                    and low_mult != high.get("multiplicity")):
                continue

            # 粗判是否像组合计算：high 是无频率的 SP，或级别更高/路由不同
            high_has_freq = bool(high.get("thermochemistry"))
            high_score = sum(_route_level_score(high.get("route")))
            same_route = (low.get("route") or "").strip().lower() == (high.get("route") or "").strip().lower()
            if not explicit and (
                high_score <= low_score
                or _medium(high).casefold() != _medium(low).casefold()
                or not low.get("route")
                or not high.get("route")
            ):
                continue
            if not _compatible_centers(low,high):
                continue
            if high_has_freq or high.get("is_opt") or high.get("frequencies") or high.get("is_md"):
                continue
            if same_route and high_has_freq:
                continue

            # 精判：几何容差比对（允许存在微小差异）
            rmsd = _geometry_distance_rmsd(low["geometry"], high["geometry"])
            if rmsd <= rmsd_tol:
                # 优先选精度级别更高、几何更接近的
                rank = (rmsd - (0.05 if high_score > low_score else 0.0))
                if best_match is None or rank < best_match[0]:
                    best_match = (rank, hi_idx, high, rmsd)

        if best_match is not None:
            _, hi_idx, high, rmsd = best_match
            comp = compute_composite(low, high, rmsd)
            if comp is not None:
                used_high.add(hi_idx)
                pairs.append(comp)
                low["composite_thermochemistry"] = comp
                high["composite_thermochemistry"] = comp

    return pairs
