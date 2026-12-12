# -*- coding: utf-8 -*-
"""structure_editor.forcefield —— 选中片段 / 全分子的力场优化。

默认使用 OV_UFF，记录实际引擎和收敛状态，显式选区外的原子保持固定。
"""
from __future__ import annotations

from core.i18n import tr
from .model import Structure


def optimization_status(result: Structure) -> str:
    engine, converged, iterations = result.optimization_report
    status = tr("已收敛") if converged else tr("未收敛，请检查结构")
    method = engine if engine == "OV_UFF" else tr("备用方法 {engine}", engine=engine)
    if iterations is not None:
        status += tr("（迭代 {n} 次）", n=iterations)
    return f"{method} · {status}"


def optimize(struct: Structure, indices: list[int] | None = None,
             ff: str = "OV_UFF", max_iters: int = 800,
             restraint_k: float = 0.0, *, respect_frozen: bool = True) -> Structure:
    """优化结构，返回新 Structure（不修改入参）。

    默认优先调用自研纯 C++20 全周期表力场引擎（OV_UFF，覆盖有机、过渡金属与镧系配合物）；
    显式指定 MMFF/UFF 时若本机安装 RDKit 则优先调用，未安装时无缝回退至 OV_UFF 与纯 numpy 简谐兜底。
    - ``respect_frozen=True``（默认）时自动剔除 ``struct.atom_groups`` 中 ``kind='geometry'`` 的冻结原子；
    - ``indices=None`` → 全分子（扣除冻结原子）；可移动集合为空时直接深拷贝返回。
    """
    if respect_frozen and struct.n_atoms:
        from core.atom_groups import frozen_atom_indices
        frozen = frozen_atom_indices(getattr(struct, "atom_groups", None), struct.n_atoms)
        if frozen:
            target = (
                set(range(struct.n_atoms))
                if indices is None
                else {int(i) for i in indices if 0 <= int(i) < struct.n_atoms}
            )
            indices = sorted(target - frozen)
    if indices is not None and not indices:
        return struct.copy()
    key = (ff or "OV_UFF").upper()
    if key == "HARMONIC":
        return _optimize_fallback(struct, indices, max_iters)
    if key in ("MMFF", "MMFF94", "UFF"):
        try:
            return _optimize_rdkit(struct, indices, "UFF" if key == "UFF" else "MMFF", max_iters)
        except ImportError:
            pass
        try:
            return _optimize_ov_native(struct, indices, max_iters, restraint_k=restraint_k)
        except Exception:  # noqa: BLE001
            return _optimize_fallback(struct, indices, max_iters)
    try:
        return _optimize_ov_native(struct, indices, max_iters, restraint_k=restraint_k)
    except Exception:  # noqa: BLE001
        pass
    try:
        return _optimize_rdkit(struct, indices, "MMFF", max_iters)
    except Exception:  # noqa: BLE001
        return _optimize_fallback(struct, indices, max_iters)


def _optimize_ov_native(struct: Structure, indices: list[int] | None,
                        max_iters: int, *, restraint_k: float = 0.0) -> Structure:
    import numpy as np
    from vendor.orcaview.ff_native import is_available, optimize_native

    if not is_available():
        raise ImportError("ov_ff.dll 不可用")
    n = struct.n_atoms
    if n == 0:
        return struct.copy()
    symbols = [a.symbol for a in struct.atoms]
    coords = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
    bond_objs = struct.bonds()
    bonds = [(b.i, b.j) for b in bond_objs]
    orders = [1.5 if b.order == 15 else float(b.order) for b in bond_objs]
    fixed = sorted(set(range(n)) - set(indices)) if indices is not None else None
    res = optimize_native(
        symbols, coords,
        bonds=bonds or None,
        bond_orders=orders or None,
        fixed_atoms=fixed,
        max_iterations=max(1, int(max_iters)),
        restraint_k=float(restraint_k),
    )
    out = struct.copy()
    out.optimization_report = (res["engine"], res["converged"], res["iterations"])
    opt_xyz = np.asarray(res["coords"], dtype=float)
    if opt_xyz.shape != (n, 3) or not np.isfinite(opt_xyz).all():
        raise ValueError("Non-finite optimized coordinates")
    for i, a in enumerate(out.atoms):
        a.x, a.y, a.z = float(opt_xyz[i, 0]), float(opt_xyz[i, 1]), float(opt_xyz[i, 2])
    return out


def _optimize_rdkit(struct, indices, ff, max_iters):
    from rdkit.Chem import AllChem
    from .chemistry import to_rdkit, from_rdkit
    mol = to_rdkit(struct)
    n = mol.GetNumAtoms()
    ffobj = None
    if ff.upper() != "UFF":
        try:
            mp = AllChem.MMFFGetMoleculeProperties(mol)
            if mp is not None:
                ffobj = AllChem.MMFFGetMoleculeForceField(mol, mp)
        except Exception:  # noqa: BLE001
            ffobj = None
    # MMFF 不支持该元素/键态时自动无缝回退到全周期表支持的 UFF
    if ffobj is None:
        ff = "UFF"
        try:
            ffobj = AllChem.UFFGetMoleculeForceField(mol)
        except Exception:  # noqa: BLE001
            ffobj = None
    if ffobj is None:
        raise ValueError("力场初始化失败（MMFF 与 UFF 均无法构建该体系）")
    # 仅在显式指定选中片段（indices 非 None）时才固定未选中原子；全分子优化不固定任何原子！
    if indices is not None:
        fixed = set(range(n)) - set(indices)
        for i in fixed:
            ffobj.AddFixedPoint(i)
    rc = ffobj.Minimize(maxIts=max_iters)
    out = from_rdkit(mol)
    out.optimization_report = (ff, rc == 0, None)
    return out


def _optimize_fallback(struct, indices, max_iters):
    """纯 numpy 简谐力场（键伸缩 + 角弯曲 + 近距离斥）+ 数值梯度最速下降。

    仅为 RDKit 缺失时的保底，精度有限；有 RDKit 请走 _optimize_rdkit。
    """
    import math
    import numpy as np

    from .model import covalent_radius

    symbols = [a.symbol for a in struct.atoms]
    coords = np.array([[a.x, a.y, a.z] for a in struct.atoms], dtype=np.float64)
    bonds = [(b.i, b.j, max(1, b.order)) for b in struct.bonds()]
    # 键角三元组
    neigh: dict[int, list[int]] = {}
    for i, j, _ in bonds:
        neigh.setdefault(i, []).append(j)
        neigh.setdefault(j, []).append(i)
    angles = []
    for k, ns in neigh.items():
        for a in range(len(ns)):
            for b in range(a + 1, len(ns)):
                angles.append((ns[a], k, ns[b]))
    movable = set(indices) if indices is not None else set(range(len(symbols)))

    bonded = {(min(i, j), max(i, j)) for i, j, _ in bonds}
    radii = [covalent_radius(s) for s in symbols]

    def energy(x):
        e = 0.0
        for i, j, _ in bonds:
            r = np.linalg.norm(x[i] - x[j])
            r0 = radii[i] + radii[j]
            e += 300.0 * (r - r0) ** 2
        for i, j, k in angles:
            v1 = x[i] - x[j]
            v2 = x[k] - x[j]
            c = np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2) + 1e-9)
            th = math.degrees(math.acos(max(-1.0, min(1.0, c))))
            e += 40.0 * (th - 109.5) ** 2
        for i in range(len(x)):
            for j in range(i + 1, len(x)):
                if (i, j) in bonded:
                    continue
                r = np.linalg.norm(x[i] - x[j])
                r0 = radii[i] + radii[j]
                if r < 0.8 * r0:
                    e += 200.0 * (0.8 * r0 - r) ** 2
        return e

    step = 0.01
    converged = False
    iterations = 0
    for iterations in range(1, max_iters + 1):
        g = np.zeros_like(coords)
        e0 = energy(coords)
        h = 1e-4
        for i in sorted(movable):
            for d in range(3):
                coords[i, d] += h
                g[i, d] = (energy(coords) - e0) / h
                coords[i, d] -= h
        if np.linalg.norm(g) < 1e-3:
            converged = True
            break
        coords -= step * g / (np.linalg.norm(g) + 1e-9)

    out = struct.copy()
    out.optimization_report = ("HARMONIC", converged, iterations)
    for i, a in enumerate(out.atoms):
        a.x, a.y, a.z = float(coords[i, 0]), float(coords[i, 1]), float(coords[i, 2])
    return out
