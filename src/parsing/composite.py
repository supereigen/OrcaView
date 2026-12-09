# -*- coding: utf-8 -*-
"""parsing.composite —— 热力学组合计算自动识别（低精度 Opt+Freq + 高精度 SP）。

判定策略（两阶段，兼顾速度与鲁棒性）：
1. 粗筛：一个文档含热化学频率结果（thermochemistry），另一个文档为不同计算级别的单点能
   （final_energy 且无频率热化学，或明显更高级别方法/基组），且电荷/多重度/原子数一致。
2. 精判：化学式（Hill 记法）完全一致，且按元素配对的距离矩阵排序特征（与原子顺序/旋转/
   平移均无关）最大偏差在容差内（允许单点与优化几何存在合理微小差异，默认 RMS <= 0.35 Å）。

组合热力学公式：
    G_composite = E_high + (G_low - E_el_low) = E_high + G_corr_low
    H_composite = E_high + (H_low - E_el_low) = E_high + H_corr_low
    U_composite = E_high + (U_low - E_el_low)
    E_ZPE_comp  = E_high + ZPE_low
"""
from __future__ import annotations

import re
from collections import Counter

import numpy as np

from core.elements import hill_formula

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


def _geometry_distance_rmsd(geom_a: list[dict], geom_b: list[dict]) -> float:
    """对旋转/平移/原子排列均不敏感的几何差异估计（排序距离矩阵 RMSD，单位 Å）。"""
    if len(geom_a) != len(geom_b) or not geom_a:
        return float("inf")
    if len(geom_a) == 1:
        return 0.0
    ca = np.array([[a["x"], a["y"], a["z"]] for a in geom_a], dtype=np.float64)
    cb = np.array([[a["x"], a["y"], a["z"]] for a in geom_b], dtype=np.float64)
    da = np.linalg.norm(ca[:, None, :] - ca[None, :, :], axis=-1)
    db = np.linalg.norm(cb[:, None, :] - cb[None, :, :], axis=-1)
    iu = np.triu_indices(len(geom_a), k=1)
    va = np.sort(da[iu])
    vb = np.sort(db[iu])
    return float(np.sqrt(np.mean((va - vb) ** 2)))


def compute_composite(low_doc: dict, high_doc: dict, geom_rmsd: float) -> dict | None:
    """用低级别 Opt+Freq 的热化学校正与高级别 SP 电子能计算组合热力学。"""
    thermos = low_doc.get("thermochemistry") or []
    e_high = high_doc.get("final_energy")
    if not thermos or e_high is None:
        return None
    t_low = thermos[-1]
    e_low = t_low.get("electronic_energy_eh")
    if e_low is None:
        e_low = low_doc.get("final_energy")
    if e_low is None:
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


def detect_composite_pairs(docs: list[dict], *, rmsd_tol: float = 0.35,
                           single_point_only: bool = False) -> list[dict]:
    """从一组已解析文档中自动识别热力学组合计算配对（低级 Opt+Freq + 高级 SP）。

    返回匹配到的组合热力学结果列表，并把结果挂回对应文档的
    `composite_thermochemistry` 字段中方便热力学面板直接展示。
    """
    if len(docs) < 2:
        return []

    low_cands = [d for d in docs if (d.get("thermochemistry") or []) and d.get("geometry")]
    sp_cands = [d for d in docs if d.get("final_energy") is not None and d.get("geometry")]
    if single_point_only:
        sp_cands = [d for d in sp_cands if d.get("task") == "sp"]

    pairs: list[dict] = []
    used_high: set[int] = set()

    for low in low_cands:
        low_formula = _doc_formula(low)
        low_charge = low.get("charge")
        low_mult = low.get("multiplicity")
        low_score = sum(_route_level_score(low.get("route")))

        best_match: tuple[float, int, dict] | None = None
        for hi_idx, high in enumerate(sp_cands):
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
            if high_has_freq and high_score <= low_score:
                continue
            if same_route and high_has_freq:
                continue

            # 精判：几何容差比对（允许存在微小差异）
            rmsd = _geometry_distance_rmsd(low["geometry"], high["geometry"])
            if rmsd <= rmsd_tol:
                # 优先选精度级别更高、几何更接近的
                rank = (rmsd - (0.05 if high_score > low_score else 0.0))
                if best_match is None or rank < best_match[0]:
                    best_match = (rank, hi_idx, high)

        if best_match is not None:
            _, hi_idx, high = best_match
            rmsd = _geometry_distance_rmsd(low["geometry"], high["geometry"])
            comp = compute_composite(low, high, rmsd)
            if comp is not None:
                used_high.add(hi_idx)
                pairs.append(comp)
                low["composite_thermochemistry"] = comp
                high["composite_thermochemistry"] = comp

    return pairs
