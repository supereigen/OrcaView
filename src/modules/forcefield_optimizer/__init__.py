# -*- coding: utf-8 -*-
"""modules.forcefield_optimizer —— 主架构独立力场优化器模块。

说明（任务书 4.12.3）：
- 严禁触碰独立力场支线（tools/stage/）；
- 本模块将力场优化作为主架构正式功能模块独立暴露，内置 RDKit MMFF94 / UFF（自动回退 +
  局部固定原子）与纯 numpy 简谐兜底，同时预留 `register_backend(name, fn)` 插件注册口，
  方便后续接入独立力场支线引擎。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable

import numpy as np

from core.elements import lookup
from core.tasks import run_in_background
from display.viewport3d import perceive_bond_orders

__version__ = "0.1.0"

MODULE_INFO = {
    "id": "forcefield_optimizer",
    "name": "力场优化器",
    "category": "geometry",
    "version": __version__,
    "right_panel_priority": 75,
}


@dataclass
class OptimizationResult:
    coords: np.ndarray
    engine: str
    converged: bool
    energy_kcal: float | None = None
    message: str = ""


_CUSTOM_BACKENDS: dict[str, Callable] = {}


def register_backend(name: str, fn: Callable) -> None:
    """预留外部力场后端注册接口（例如后续挂接 GFN-FF / 独立力场支线）。"""
    _CUSTOM_BACKENDS[name.upper()] = fn


def available_forcefields() -> list[str]:
    base = ["OV_UFF", "MMFF94", "UFF", "HARMONIC"]
    for k in _CUSTOM_BACKENDS:
        if k not in base:
            base.append(k)
    return base


def _optimize_ov_native(symbols: list[str], coords: np.ndarray,
                        indices: list[int] | None, max_iters: int,
                        restraint_k: float = 0.0) -> OptimizationResult:
    from vendor.orcaview.ff_native import optimize_native

    n = len(symbols)
    fixed = sorted(set(range(n)) - set(indices)) if indices is not None else None
    # 显式传入拓扑：ov_ff.dll 内置默认阈值（1.25 × rcov 之和）会把被拉长的键（如 1.40 Å 的 O–H）
    # 判为无键，导致零 RDKit 环境下原地不动；此处取「rcov + 0.45 Å 加性容差」与「1.25 × rcov 之和
    # 乘性阈值」两种判据的并集（前者覆盖拉长的轻原子键，后者覆盖重原子间较长的键），再感知键级。
    bonds = _union_bonds(_guess_bonds(symbols, coords), _multiplicative_bonds(symbols, coords))
    orders = perceive_bond_orders(symbols, coords, bonds) if bonds else []
    res = optimize_native(
        symbols, coords,
        bonds=bonds or None,
        bond_orders=list(orders) if bonds else None,
        fixed_atoms=fixed,
        max_iterations=max(100, int(max_iters)),
        restraint_k=float(restraint_k),
    )
    tag = "已收敛" if res["converged"] else f"迭代 {res['iterations']} 步"
    return OptimizationResult(
        coords=res["coords"],
        engine="OV_UFF",
        converged=bool(res["converged"]),
        energy_kcal=float(res["energy"]),
        message=f"自研全周期表力场（OV_UFF · {tag}）优化完成",
    )


def _guess_bonds(symbols: list[str], coords: np.ndarray, tol: float = 0.45) -> list[tuple[int, int]]:
    from vendor.orcaview.molecule import guess_bonds_fast
    return guess_bonds_fast(symbols, coords, tol=tol)


def _multiplicative_bonds(symbols: list[str], coords: np.ndarray,
                          factor: float = 1.25) -> list[tuple[int, int]]:
    """与 ov_ff.dll 默认拓扑一致的乘性判据：d < factor × (rcov_i + rcov_j)。"""
    xyz = np.asarray(coords, dtype=np.float64).reshape(-1, 3)
    n = len(symbols)
    if n < 2:
        return []
    rc = np.array([float(lookup(s).get("rcov", 0.75)) for s in symbols], dtype=np.float64)
    out: list[tuple[int, int]] = []
    for i in range(n - 1):
        d = np.linalg.norm(xyz[i + 1:] - xyz[i], axis=1)
        lim = factor * (rc[i] + rc[i + 1:])
        for k in np.nonzero((d < lim) & (d > 0.1))[0]:
            out.append((i, i + 1 + int(k)))
    return out


def _union_bonds(*lists: list[tuple[int, int]]) -> list[tuple[int, int]]:
    seen: set[tuple[int, int]] = set()
    for lst in lists:
        for i, j in lst:
            seen.add((min(int(i), int(j)), max(int(i), int(j))))
    return sorted(seen)


def _optimize_rdkit(symbols: list[str], coords: np.ndarray,
                    indices: list[int] | None, ff: str, max_iters: int) -> OptimizationResult:
    from rdkit import Chem
    from rdkit.Chem import AllChem

    n = len(symbols)
    bonds = _guess_bonds(symbols, coords)
    orders = perceive_bond_orders(symbols, coords, bonds) if bonds else []

    rw = Chem.RWMol()
    for sym in symbols:
        a = Chem.Atom(int(lookup(sym)["z"]))
        a.SetNoImplicit(True)
        rw.AddAtom(a)
    bt_map = {
        1.0: Chem.BondType.SINGLE,
        1.5: Chem.BondType.AROMATIC,
        2.0: Chem.BondType.DOUBLE,
        3.0: Chem.BondType.TRIPLE,
    }
    for (i, j), ov in zip(bonds, orders):
        rw.AddBond(int(i), int(j), bt_map.get(float(ov), Chem.BondType.SINGLE))
    mol = rw.GetMol()
    conf = Chem.Conformer(n)
    for i, xyz in enumerate(coords):
        conf.SetAtomPosition(i, (float(xyz[0]), float(xyz[1]), float(xyz[2])))
    mol.AddConformer(conf, assignId=True)
    try:
        Chem.SanitizeMol(mol)
    except Exception:  # noqa: BLE001
        Chem.SanitizeMol(
            mol,
            Chem.SanitizeFlags.SANITIZE_ALL
            ^ Chem.SanitizeFlags.SANITIZE_PROPERTIES
            ^ Chem.SanitizeFlags.SANITIZE_KEKULIZE,
        )

    ffobj = None
    used = "UFF"
    if ff.upper() in ("MMFF", "MMFF94"):
        try:
            mp = AllChem.MMFFGetMoleculeProperties(mol)
            if mp is not None:
                ffobj = AllChem.MMFFGetMoleculeForceField(mol, mp)
                used = "MMFF94"
        except Exception:  # noqa: BLE001
            ffobj = None
    if ffobj is None:
        ffobj = AllChem.UFFGetMoleculeForceField(mol)
        used = "UFF"
    if ffobj is None:
        raise ValueError("MMFF94/UFF 均无法初始化该体系")

    if indices is not None:
        fixed = set(range(n)) - set(indices)
        for idx in fixed:
            ffobj.AddFixedPoint(idx)
    status = ffobj.Minimize(maxIts=max_iters)
    e_val = float(ffobj.CalcEnergy())
    c_out = mol.GetConformer()
    out_xyz = np.array([[c_out.GetAtomPosition(i).x, c_out.GetAtomPosition(i).y,
                         c_out.GetAtomPosition(i).z] for i in range(n)], dtype=np.float64)
    return OptimizationResult(out_xyz, used, status == 0, e_val, f"{used} 优化完成")


def _optimize_harmonic(symbols: list[str], coords: np.ndarray,
                       indices: list[int] | None, max_iters: int) -> OptimizationResult:
    out = np.array(coords, dtype=np.float64, copy=True)
    bonds = _guess_bonds(symbols, out)
    movable = set(indices) if indices is not None else set(range(len(symbols)))
    r0s = [lookup(symbols[i])["rcov"] + lookup(symbols[j])["rcov"] for i, j in bonds]
    for _ in range(min(max_iters, 120)):
        grad = np.zeros_like(out)
        for (i, j), r0 in zip(bonds, r0s):
            vec = out[j] - out[i]
            r = float(np.linalg.norm(vec))
            if r < 1e-8:
                continue
            g = 2.0 * (r - r0) * (vec / r)
            if i in movable:
                grad[i] -= g
            if j in movable:
                grad[j] += g
        gnorm = float(np.linalg.norm(grad))
        if gnorm < 1e-3:
            break
        out -= 0.05 * grad / max(1.0, gnorm)
    return OptimizationResult(out, "HARMONIC", True, None, "简谐兜底力场优化完成")


def optimize_coords(symbols: list[str], coords: np.ndarray, *,
                    indices: list[int] | None = None,
                    frozen_indices: list[int] | set[int] | None = None,
                    ff: str = "OV_UFF", max_iters: int = 800,
                    restraint_k: float = 0.0) -> OptimizationResult:
    """对分子（或指定原子索引子集）执行力场优化，返回 OptimizationResult。

    默认使用自研纯 C++20 全周期表力场（OV_UFF，覆盖有机、过渡金属与镧系配合物）。
    传入 ``frozen_indices`` 时自动从可移动目标集合中剔除冻结原子。
    """
    pts = np.asarray(coords, dtype=np.float64)
    n = len(symbols)
    if n == 0:
        return OptimizationResult(pts.copy(), ff, True, 0.0, "无需优化")
    if frozen_indices:
        frozen = {int(i) for i in frozen_indices if 0 <= int(i) < n}
        if frozen:
            target = set(range(n)) if indices is None else {int(i) for i in indices if 0 <= int(i) < n}
            indices = sorted(target - frozen)
            if not indices:
                return OptimizationResult(pts.copy(), ff, True, 0.0, "所选目标原子均已冻结，未执行力场优化")
    if indices is not None and len(indices) == 0:
        return OptimizationResult(pts.copy(), ff, True, 0.0, "无需优化")
    key = (ff or "OV_UFF").upper()
    if key in _CUSTOM_BACKENDS:
        return _CUSTOM_BACKENDS[key](symbols, pts, indices=indices, max_iters=max_iters)
    if key == "HARMONIC":
        return _optimize_harmonic(symbols, pts, indices, max_iters)
    if key in ("OV_UFF", "AUTO", "NATIVE"):
        try:
            return _optimize_ov_native(symbols, pts, indices, max_iters, restraint_k=restraint_k)
        except Exception:  # noqa: BLE001
            key = "MMFF94"
    try:
        return _optimize_rdkit(symbols, pts, indices, key, max_iters)
    except ImportError:
        try:
            return _optimize_ov_native(symbols, pts, indices, max_iters, restraint_k=restraint_k)
        except Exception:  # noqa: BLE001
            return _optimize_harmonic(symbols, pts, indices, max_iters)
    except Exception:  # noqa: BLE001
        return _optimize_harmonic(symbols, pts, indices, max_iters)


def optimize_async(symbols: list[str], coords: np.ndarray, *,
                   on_done: Callable[[OptimizationResult | None, Exception | None], None],
                   indices: list[int] | None = None,
                   frozen_indices: list[int] | set[int] | None = None,
                   ff: str = "OV_UFF", max_iters: int = 800,
                   restraint_k: float = 0.0) -> None:
    """后台线程异步力场优化，不阻塞 UI。"""
    run_in_background(
        lambda: optimize_coords(
            symbols, coords, indices=indices, frozen_indices=frozen_indices, ff=ff,
            max_iters=max_iters, restraint_k=restraint_k,
        ),
        on_done=on_done,
    )
