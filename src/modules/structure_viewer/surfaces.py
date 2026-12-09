# -*- coding: utf-8 -*-
"""Molecular surfaces (VDW / SAS / SES / ESP) with selectable fineness and Gaussian .cube export."""
from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import numpy as np

from core import settings
from core.elements import lookup
from vendor.orcaview.colormap import ESP_RWB, map_diverging
from vendor.orcaview.grid import Grid, make_grid
from vendor.orcaview.isosurface import extract_surface, trilinear

PROBE_RADIUS = 1.4
ANG_TO_BOHR = 1.8897261254578281
BOHR_TO_ANG = 1.0 / ANG_TO_BOHR

SURFACE_LABELS = {
    "vdw": "范德华表面",
    "sas": "溶剂可及表面",
    "ses": "溶剂排除表面",
    "esp": "静电势表面",
}

# 4 档精细程度（大幅提升 VDW / SAS / SES 网格分辨率，彻底告别粗糙多面体感）
SURFACE_QUALITIES = {
    "coarse": {
        "label": "流畅",
        "min_step": 0.16,
        "max_points": 500_000,
        "target_axis": 115,
        "orca_n": 65,
    },
    "medium": {
        "label": "标准",
        "min_step": 0.10,
        "max_points": 1_400_000,
        "target_axis": 165,
        "orca_n": 90,
    },
    "fine": {
        "label": "精细",
        "min_step": 0.068,
        "max_points": 3_200_000,
        "target_axis": 225,
        "orca_n": 120,
    },
    "ultra": {
        "label": "极细",
        "min_step": 0.048,
        "max_points": 6_400_000,
        "target_axis": 290,
        "orca_n": 150,
    },
}

# Pauling 电负性兜底（仅当无 QM 电荷且 RDKit 无法识别金属配合物时使用）
_EN_FALLBACK = {
    "H": 2.20, "B": 2.04, "C": 2.55, "N": 3.04, "O": 3.44, "F": 3.98,
    "Si": 1.90, "P": 2.19, "S": 2.58, "Cl": 3.16, "Br": 2.96, "I": 2.66,
    "Li": 0.98, "Na": 0.93, "K": 0.82, "Mg": 1.31, "Ca": 1.00,
    "Fe": 1.83, "Co": 1.88, "Ni": 1.91, "Cu": 1.90, "Zn": 1.65,
    "Pd": 2.20, "Pt": 2.28, "Au": 2.54, "Ag": 1.93,
}


def _sphere_field(grid, coords, radii, *, margin: float | None = None):
    """Negative inside the union of spheres, positive outside."""
    axes = [grid.axis(axis) for axis in range(3)]
    m = float(margin) if margin is not None else float(PROBE_RADIUS + 2 * grid.step)
    field = np.full(grid.shape, m, dtype=np.float32)
    for center, radius in zip(coords, radii):
        indices = [slice(np.searchsorted(values, coord - radius - m),
                         np.searchsorted(values, coord + m + radius, side="right"))
                   for values, coord in zip(axes, center)]
        if any(seg.start >= seg.stop for seg in indices):
            continue
        x, y, z = np.ix_(*(values[segment] - coord for values, segment, coord in
                            zip(axes, indices, center)))
        distances = np.sqrt(x * x + y * y + z * z) - radius
        current = field[tuple(indices)]
        np.minimum(current, distances, out=current)
    return field


def _promolecular_density_field(grid, coords, radii):
    """光滑前分子电子密度场：单原子在 r=rvdw 处等于 0.001 a.u.，成键处自然融合无硬棱。"""
    axes = [grid.axis(axis) for axis in range(3)]
    decay = 0.28  # Å，控制密度衰减斜率，贴近真实 DFT ρ=0.001 e/bohr³ 轮廓
    pad = 2.2     # Å，超越 rvdw+2.2 Å 处贡献 < 4e-7，可安全截断加速
    field = np.zeros(grid.shape, dtype=np.float32)
    for center, radius in zip(coords, radii):
        cutoff = float(radius) + pad
        indices = [slice(np.searchsorted(values, coord - cutoff),
                         np.searchsorted(values, coord + cutoff, side="right"))
                   for values, coord in zip(axes, center)]
        if any(seg.start >= seg.stop for seg in indices):
            continue
        x, y, z = np.ix_(*(values[segment] - coord for values, segment, coord in
                            zip(axes, indices, center)))
        r = np.sqrt(x * x + y * y + z * z)
        # 截断指数防止核中心溢出 float32
        expo = np.clip((radius - r) / decay, -30.0, 12.0)
        contrib = (0.001 * np.exp(expo)).astype(np.float32)
        field[tuple(indices)] += contrib
    return field


def _erode_envelope(field, step, radius):
    """Compute exact SES signed distance via O(N) 3-pass separable parabolic EDT (C++20 ov_iso.dll + Python fallback)."""
    try:
        from vendor.orcaview.iso_native import erode_envelope_edt_native
        native_edt = erode_envelope_edt_native(field, float(radius), float(step))
        if native_edt is not None:
            return native_edt
    except Exception:  # noqa: BLE001
        pass

    nx, ny, nz = field.shape
    reach = max(1, int(np.ceil(float(radius) / float(step))) + 3)
    cap = float(reach + 1)
    cap2 = np.float32(cap * cap)
    d2 = np.empty((nx, ny, nz), dtype=np.float32)

    # Pass 1 (along X): exact 1D squared distance to {field > -0.5 * step} (zero-bias sub-voxel threshold).
    # Independent across (y, z); tile over Y so scratch stays < 2 MB in L2/L3 cache.
    thresh = np.float32(-0.5 * float(step))
    idx_x = np.arange(nx, dtype=np.int32)[:, None, None]
    neg_inf = np.int32(-nx - reach - 2)
    pos_inf = np.int32(2 * nx + reach + 2)
    y_slab = max(1, min(ny, 262_144 // max(1, nx * nz)))
    for y0 in range(0, ny, y_slab):
        y1 = min(ny, y0 + y_slab)
        out_mask = field[:, y0:y1, :] > thresh
        fwd = np.where(out_mask, idx_x, neg_inf)
        np.maximum.accumulate(fwd, axis=0, out=fwd)
        d_fwd = idx_x - fwd
        bwd = np.where(out_mask, idx_x, pos_inf)
        bwd = np.minimum.accumulate(bwd[::-1], axis=0)[::-1]
        d_bwd = bwd - idx_x
        d1 = np.minimum(d_fwd, d_bwd).astype(np.float32)
        np.minimum(d1, np.float32(cap), out=d1)
        np.multiply(d1, d1, out=d2[:, y0:y1, :])

    # Pass 2 (along Y) & Pass 3 (along Z): independent per X-plane; tile over X (< 2 MB scratch).
    x_slab = max(1, min(nx, 262_144 // max(1, ny * nz)))
    ky = min(reach, ny - 1)
    kz = min(reach, nz - 1)
    for x0 in range(0, nx, x_slab):
        x1 = min(nx, x0 + x_slab)
        s_in = d2[x0:x1]
        s_mid = s_in.copy()
        tmp = np.empty_like(s_in)
        for d in range(1, ky + 1):
            off = np.float32(d * d)
            np.add(s_in[:, :-d, :], off, out=tmp[:, d:, :])
            np.minimum(s_mid[:, d:, :], tmp[:, d:, :], out=s_mid[:, d:, :])
            np.add(s_in[:, d:, :], off, out=tmp[:, :-d, :])
            np.minimum(s_mid[:, :-d, :], tmp[:, :-d, :], out=s_mid[:, :-d, :])
        s_out = s_mid.copy()
        for d in range(1, kz + 1):
            off = np.float32(d * d)
            np.add(s_mid[:, :, :-d], off, out=tmp[:, :, d:])
            np.minimum(s_out[:, :, d:], tmp[:, :, d:], out=s_out[:, :, d:])
            np.add(s_mid[:, :, d:], off, out=tmp[:, :, :-d])
            np.minimum(s_out[:, :, :-d], tmp[:, :, :-d], out=s_out[:, :, :-d])
        np.minimum(s_out, cap2, out=s_in)

    # Signed distance: +radius outside SAS, 0 on SES, negative inside SES.
    np.sqrt(d2, out=d2)
    d2 *= np.float32(-float(step))
    d2 += np.float32(float(radius))
    return d2


def _smooth_field(field):
    """Suppress grid stair steps using a narrow separable kernel."""
    for axis in range(3):
        values = np.moveaxis(field, axis, 0)
        values[1:-1] = (values[:-2] + 2 * values[1:-1] + values[2:]) * 0.25
    return field


def _extract_oriented_mesh(field, grid, level: float, *, sign: int = 1):
    """提取等值面并按场梯度定向法线，保证所有三角形一致朝外（ov_iso.dll 可用时零 np.gradient 全场分配）。"""
    result = extract_surface(field, grid, level, sign=sign)
    verts, faces = result["vertices"], result["faces"]
    if len(faces):
        native_fn = result.get("normals")
        native_vn = result.get("vert_normals")
        if native_fn is not None and len(native_fn) == 3 * len(faces):
            if native_vn is not None and len(native_vn) == len(verts):
                result["vertex_normals"] = np.asarray(native_vn, dtype=np.float32)
            else:
                from vendor.orcaview.lighting import _vertex_normals_from_mesh
                result["vertex_normals"] = _vertex_normals_from_mesh(verts, faces, native_fn)
            return result

        gradients = np.gradient(field)
        # 对负内正外场（sign=-1），外法线同梯度方向；对正内负外场（sign=+1，如电子密度），外法线为负梯度方向
        dir_sign = -1.0 if sign > 0 else 1.0
        normals = np.column_stack([trilinear(g, grid, verts) for g in gradients]) * dir_sign
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-7)
        triangles = verts[faces]
        areas = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        # 逐三角形校准外向绕序（CCW 朝外），彻底杜绝局部翻转面片在背面剔除下出现空洞或内壁伪影
        avg_n = normals[faces[:, 0]] + normals[faces[:, 1]] + normals[faces[:, 2]]
        dots = np.einsum("ij,ij->i", areas, avg_n)
        flip = dots < 0.0
        if np.any(flip):
            faces = faces.copy()
            faces[flip] = faces[flip][:, [0, 2, 1]]
        result["faces"] = faces
        result["normals"] = normals[faces].reshape(-1, 3)
        result["vertex_normals"] = normals.astype(np.float32)
    return result


# ---------------------------------------------------------------- 电荷与静电势计算

def _extract_charge_array(entries, n_atoms: int) -> np.ndarray | None:
    if not entries or len(entries) != n_atoms:
        return None
    if isinstance(entries[0], dict):
        vals = np.zeros(n_atoms, dtype=np.float64)
        for k, row in enumerate(entries):
            idx = int(row.get("index", k))
            if 0 <= idx < n_atoms:
                vals[idx] = float(row.get("charge", 0.0))
        return vals
    arr = np.asarray(entries, dtype=np.float64)
    return arr if len(arr) == n_atoms and np.isfinite(arr).all() else None


# Classic Gasteiger-Marsili (1980) orbital electronegativity parameters: (a, b, c)
_GASTEIGER_PARAMS: dict[tuple[str, str], tuple[float, float, float]] = {
    ("H", "sp3"): (7.17, 6.24, -0.56),
    ("H", "sp2"): (7.17, 6.24, -0.56),
    ("H", "sp"):  (7.17, 6.24, -0.56),
    ("C", "sp3"): (7.98, 9.18, 1.88),
    ("C", "sp2"): (8.79, 9.32, 1.51),
    ("C", "sp"):  (10.39, 9.45, 0.73),
    ("N", "sp3"): (11.54, 10.82, 1.36),
    ("N", "sp2"): (12.87, 11.15, 0.85),
    ("N", "sp"):  (15.68, 11.70, -0.27),
    ("O", "sp3"): (14.18, 12.92, 1.39),
    ("O", "sp2"): (17.07, 13.79, 0.47),
    ("O", "sp"):  (17.07, 13.79, 0.47),
    ("F", "sp3"): (14.66, 13.85, 2.31),
    ("F", "sp2"): (14.66, 13.85, 2.31),
    ("F", "sp"):  (14.66, 13.85, 2.31),
    ("Cl", "sp3"): (11.00, 9.69, 1.35),
    ("Cl", "sp2"): (11.00, 9.69, 1.35),
    ("Cl", "sp"):  (11.00, 9.69, 1.35),
    ("Br", "sp3"): (10.08, 8.47, 1.16),
    ("Br", "sp2"): (10.08, 8.47, 1.16),
    ("Br", "sp"):  (10.08, 8.47, 1.16),
    ("I", "sp3"):  (9.90, 7.96, 0.96),
    ("I", "sp2"):  (9.90, 7.96, 0.96),
    ("I", "sp"):   (9.90, 7.96, 0.96),
    ("S", "sp3"):  (10.14, 9.13, 1.38),
    ("S", "sp2"):  (10.88, 9.49, 1.33),
    ("S", "sp"):   (10.88, 9.49, 1.33),
    ("P", "sp3"):  (8.90, 8.24, 0.96),
    ("P", "sp2"):  (9.67, 8.50, 0.96),
    ("P", "sp"):   (9.67, 8.50, 0.96),
    ("Si", "sp3"): (7.30, 6.57, 0.66),
    ("Si", "sp2"): (7.30, 6.57, 0.66),
    ("Si", "sp"):  (7.30, 6.57, 0.66),
    ("B", "sp3"):  (5.98, 6.82, 1.60),
    ("B", "sp2"):  (5.98, 6.82, 1.60),
    ("B", "sp"):   (5.98, 6.82, 1.60),
}


def _gasteiger_charges(symbols: list[str], coords: np.ndarray) -> np.ndarray | None:
    """纯 Python/NumPy Gasteiger-Marsili (1980) 迭代部分电荷（零外部依赖，无 .out 电荷时用于 .xyz/.inp）。"""
    n = len(symbols)
    if n == 0:
        return None
    from vendor.orcaview.bonds import perceive_bond_orders
    from .geometry import guess_bonds

    bonds = guess_bonds(symbols, coords)
    if not bonds:
        return None
    orders = perceive_bond_orders(symbols, coords, bonds)

    max_ord = [1.0] * n
    n_double = [0] * n
    for (i, j), ov in zip(bonds, orders):
        fv = float(ov)
        if fv > max_ord[i]:
            max_ord[i] = fv
        if fv > max_ord[j]:
            max_ord[j] = fv
        if 1.75 <= fv < 2.5:
            n_double[i] += 1
            n_double[j] += 1

    a = np.empty(n, dtype=np.float64)
    b = np.empty(n, dtype=np.float64)
    c = np.empty(n, dtype=np.float64)
    d_plus = np.empty(n, dtype=np.float64)

    for i, sym in enumerate(symbols):
        hyb = "sp" if (max_ord[i] >= 2.5 or n_double[i] >= 2) else ("sp2" if max_ord[i] >= 1.35 else "sp3")
        params = _GASTEIGER_PARAMS.get((sym, hyb))
        if params is None:
            return None  # 含过渡金属或非常规元素，交由电负性兜底
        ai, bi, ci = params
        a[i], b[i], c[i] = ai, bi, ci
        d_plus[i] = 20.02 if sym == "H" else (ai + bi + ci)

    bi_arr = np.fromiter((i for i, _ in bonds), dtype=np.intp, count=len(bonds))
    bj_arr = np.fromiter((j for _, j in bonds), dtype=np.intp, count=len(bonds))
    q = np.zeros(n, dtype=np.float64)
    alpha = 0.5
    for _ in range(6):
        chi = a + q * (b + c * q)
        dchi = chi[bi_arr] - chi[bj_arr]
        denom = np.where(dchi >= 0.0, d_plus[bj_arr], d_plus[bi_arr])
        denom = np.maximum(denom, 1e-6)
        delta = (dchi / denom) * alpha
        dq = np.zeros(n, dtype=np.float64)
        np.add.at(dq, bi_arr, -delta)
        np.add.at(dq, bj_arr, delta)
        q += dq
        alpha *= 0.5

    if not np.isfinite(q).all() or np.abs(q).max() < 1e-6:
        return None
    return q


def _electronegativity_charges(symbols: list[str], coords: np.ndarray) -> np.ndarray:
    """极简 Pauling 电负性键极化兜底（保证任何金属/未知配合物都不崩）。"""
    from .geometry import guess_bonds
    n = len(symbols)
    q = np.zeros(n, dtype=np.float64)
    bonds = guess_bonds(symbols, coords)
    for i, j in bonds:
        en_i = _EN_FALLBACK.get(symbols[i], 2.2)
        en_j = _EN_FALLBACK.get(symbols[j], 2.2)
        dq = 0.22 * (en_j - en_i)
        q[i] += dq
        q[j] -= dq
    return q


def _resolve_charges(symbols: list[str], coords: np.ndarray,
                     charges_map: dict | None) -> tuple[np.ndarray, str]:
    """按精度优先级选电荷：MBIS → Hirshfeld → NBO → Löwdin → Mulliken → Gasteiger → 电负性兜底。"""
    n = len(symbols)
    if isinstance(charges_map, dict):
        for key, label in (("mbis", "MBIS 电荷"),
                           ("hirshfeld", "Hirshfeld 电荷"),
                           ("nbo", "NBO 电荷"),
                           ("loewdin", "Löwdin 电荷"),
                           ("mulliken", "Mulliken 电荷")):
            arr = _extract_charge_array(charges_map.get(key), n)
            if arr is not None and np.abs(arr).max() > 1e-6:
                return arr, label
    q = _gasteiger_charges(symbols, coords)
    if q is not None:
        return q, "Gasteiger 电荷"
    return _electronegativity_charges(symbols, coords), "电负性估算电荷"


def _compute_esp_grid(grid: Grid, coords: np.ndarray, charges: np.ndarray) -> np.ndarray:
    """在 3D 均匀网格上向量化计算静电势 V(r)（单位 Hartree/e = a.u.，分片低内存）。"""
    nx, ny, nz = grid.shape
    coords_b = np.asarray(coords, dtype=np.float32) * np.float32(ANG_TO_BOHR)
    q_arr = np.asarray(charges, dtype=np.float32)
    ax_x = (grid.axis(0) * ANG_TO_BOHR).astype(np.float32)
    ax_y = (grid.axis(1) * ANG_TO_BOHR).astype(np.float32)
    ax_z = (grid.axis(2) * ANG_TO_BOHR).astype(np.float32)
    soft2 = np.float32(0.35 * 0.35)  # 仅平滑核内奇点，在 VDW 表面（r>2 Bohr）误差 < 1%

    esp = np.zeros((nx, ny, nz), dtype=np.float32)
    # 沿 X 分片计算：每个 (slab_x, ny, nz) × n_atoms 控制在 ~20 MB 以内
    slab = max(1, min(nx, int(3_000_000 // max(1, ny * nz * max(1, len(q_arr))))))
    yy = ax_y[None, :, None, None]  # (1, ny, 1, 1)
    zz = ax_z[None, None, :, None]  # (1, 1, nz, 1)
    cx = coords_b[None, None, None, :, 0]
    cy = coords_b[None, None, None, :, 1]
    cz = coords_b[None, None, None, :, 2]

    for x0 in range(0, nx, slab):
        x1 = min(nx, x0 + slab)
        xx = ax_x[x0:x1, None, None, None]
        dx = xx - cx
        dy = yy - cy
        dz = zz - cz
        inv_r = 1.0 / np.sqrt(dx * dx + dy * dy + dz * dz + soft2)
        esp[x0:x1] = np.tensordot(inv_r, q_arr, axes=([-1], [0]))
    return esp


def _eval_esp_at_points(points_ang: np.ndarray, coords: np.ndarray,
                        charges: np.ndarray) -> np.ndarray:
    """在表面顶点处直接求精确解析库仑静电势（单位 Hartree/e = a.u.）。"""
    pts_b = np.asarray(points_ang, dtype=np.float64) * ANG_TO_BOHR
    c_b = np.asarray(coords, dtype=np.float64) * ANG_TO_BOHR
    q = np.asarray(charges, dtype=np.float64)
    out = np.zeros(len(pts_b), dtype=np.float64)
    batch = 8192
    for i0 in range(0, len(pts_b), batch):
        i1 = min(len(pts_b), i0 + batch)
        diff = pts_b[i0:i1, None, :] - c_b[None, :, :]
        dist = np.sqrt(np.einsum("ijk,ijk->ij", diff, diff) + 1e-6)
        out[i0:i1] = (1.0 / dist) @ q
    return out


# ---------------------------------------------------------------- 标准 Gaussian .cube 读写

def default_esp_cube_path(source_path: str | None) -> Path:
    """根据当前打开文件路径推导同步生成的 `_esp.cube` 路径。"""
    if source_path:
        p = Path(source_path)
        return p.with_name(f"{p.stem}_esp.cube")
    return Path.home() / "ORCA-View_esp.cube"


def write_gaussian_cube(path: str | Path, symbols: list[str], coords: np.ndarray,
                        grid: Grid, values: np.ndarray,
                        comment1: str = "ORCA View Electrostatic Potential (ESP) Cube",
                        comment2: str = "Units: Bohr, Hartree/e (a.u.)",
                        step_vec_ang: np.ndarray | None = None) -> Path:
    """写出标准 Gaussian .cube 文件（Bohr 单位，6 列科学计数，VMD/Multiwfn/GV6/ORCA 通用）。"""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    nx, ny, nz = grid.shape
    origin_b = np.asarray(grid.origin, dtype=np.float64) * ANG_TO_BOHR
    if step_vec_ang is not None:
        sv_b = np.asarray(step_vec_ang, dtype=np.float64) * ANG_TO_BOHR
        sx_b, sy_b, sz_b = float(sv_b[0]), float(sv_b[1]), float(sv_b[2])
    else:
        sx_b = sy_b = sz_b = float(grid.step) * ANG_TO_BOHR
    coords_b = np.asarray(coords, dtype=np.float64) * ANG_TO_BOHR
    vals = np.asarray(values, dtype=np.float64).reshape(nx * ny, nz)

    c1 = comment1.encode("ascii", errors="ignore").decode("ascii").strip() or "ORCA View ESP Cube"
    c2 = comment2.encode("ascii", errors="ignore").decode("ascii").strip() or "Units: Bohr, Hartree/e"
    buf = io.StringIO()
    buf.write(f"{c1}\n{c2}\n")
    buf.write(f"{len(symbols):5d}{origin_b[0]:12.6f}{origin_b[1]:12.6f}{origin_b[2]:12.6f}\n")
    buf.write(f"{nx:5d}{sx_b:12.6f}{0.0:12.6f}{0.0:12.6f}\n")
    buf.write(f"{ny:5d}{0.0:12.6f}{sy_b:12.6f}{0.0:12.6f}\n")
    buf.write(f"{nz:5d}{0.0:12.6f}{0.0:12.6f}{sz_b:12.6f}\n")
    for sym, xyz in zip(symbols, coords_b):
        z_num = int(lookup(sym)["z"])
        buf.write(f"{z_num:5d}{float(z_num):12.6f}{xyz[0]:12.6f}{xyz[1]:12.6f}{xyz[2]:12.6f}\n")

    # 按标准 Gaussian cube 顺序（x 最慢, y 次之, z 最快，每条 z 柱每 6 个数换行）经 C-speed 格式串写出
    import file_output
    q_cols, rem_cols = divmod(nz, 6)
    line_parts = ["%13.5E" * 6] * q_cols
    if rem_cols:
        line_parts.append("%13.5E" * rem_cols)
    row_fmt = "\n".join(line_parts) + "\n"
    buf.writelines(row_fmt % tuple(row) for row in vals.tolist())
    file_output.export_cube(out_path, buf.getvalue(), overwrite=True)
    return out_path


# ---------------------------------------------------------------- ORCA 精确波函数 ESP 通道（可选加速）

def _find_orca_dir() -> Path | None:
    """探测本机 ORCA 安装目录（设置 → PATH → 常见安装路径）。"""
    cfg = settings.resolve_orca_dir() or settings.get("orca_path", "")
    if cfg:
        p = Path(cfg)
        cand = p if p.is_dir() else p.parent
        if (cand / "orca_plot.exe").is_file() and (cand / "orca_vpot.exe").is_file():
            return cand
    which = shutil.which("orca_plot") or shutil.which("orca")
    if which:
        cand = Path(which).parent
        if (cand / "orca_plot.exe").is_file() and (cand / "orca_vpot.exe").is_file():
            return cand
    for base in (Path("D:/Apps"), Path("C:/"), Path("D:/")):
        if not base.is_dir():
            continue
        for item in sorted(base.glob("ORCA*"), reverse=True):
            if (item / "orca_plot.exe").is_file() and (item / "orca_vpot.exe").is_file():
                return item
    return None


def _parse_single_cube_bohr(path: Path) -> tuple[Grid, np.ndarray, np.ndarray]:
    """极速读取 orca_plot 生成的 Bohr 单位 .cube（头部逐行 + np.fromfile 零百万级字符串分配）。"""
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        _ = fh.readline()
        _ = fh.readline()
        p3 = fh.readline().split()
        raw_n_atoms = int(p3[0])
        n_atoms = abs(raw_n_atoms)
        origin_b = np.array([float(x) for x in p3[1:4]], dtype=np.float64)
        shape = []
        steps_b = []
        for _r in range(3):
            p = fh.readline().split()
            shape.append(abs(int(p[0])))
            steps_b.append(float(np.linalg.norm([float(x) for x in p[1:4]])))
        for _a in range(n_atoms):
            fh.readline()
        if raw_n_atoms < 0:
            mo_tokens: list[str] = []
            need = 1
            while len(mo_tokens) < need:
                ln = fh.readline()
                if not ln:
                    break
                mo_tokens.extend(ln.split())
                if len(mo_tokens) >= 1 and need == 1:
                    need = 1 + abs(int(mo_tokens[0]))
        n_per = shape[0] * shape[1] * shape[2]
        data_pos = fh.tell()
        raw = np.fromfile(fh, sep=" ", dtype=np.float32)
        if raw.size < n_per:
            fh.seek(data_pos)
            rem = fh.read().replace("D", "E").replace("d", "e")
            raw = np.fromstring(rem, sep=" ", dtype=np.float32)
    step_vec_ang = np.asarray(steps_b, dtype=np.float64) * BOHR_TO_ANG
    grid = Grid(origin=origin_b * BOHR_TO_ANG,
                step=float(np.mean(step_vec_ang)),
                shape=(shape[0], shape[1], shape[2]))
    return grid, raw[:n_per].reshape(grid.shape), step_vec_ang


def _try_orca_exact_esp(source_path: str | None, quality: str,
                        out_cube_path: Path, symbols: list[str],
                        coords: np.ndarray) -> dict | None:
    """若源文件旁存在 .gbw + .scfp 且本机装有 ORCA，调用 orca_plot + orca_vpot 算精确 QM 密度与 ESP。"""
    if not source_path:
        return None
    src = Path(source_path)
    gbw = src.with_suffix(".gbw")
    scfp = src.with_suffix(".scfp")
    if not gbw.is_file() or not scfp.is_file():
        return None
    orca_dir = _find_orca_dir()
    if orca_dir is None:
        return None
    orca_plot = orca_dir / "orca_plot.exe"
    orca_vpot = orca_dir / "orca_vpot.exe"
    n_grid = int(SURFACE_QUALITIES.get(quality, SURFACE_QUALITIES["medium"])["orca_n"])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        with tempfile.TemporaryDirectory(prefix="orcaview_esp_") as tmp:
            tdir = Path(tmp)
            # 复制 .gbw/.scfp 到纯 ASCII 临时工作目录，彻底规避 ORCA 中文路径限制
            w_gbw = tdir / "mol.gbw"
            w_scfp = tdir / "mol.scfp"
            shutil.copy2(gbw, w_gbw)
            shutil.copy2(scfp, w_scfp)
            dens = src.with_suffix(".densities")
            if dens.is_file():
                shutil.copy2(dens, tdir / "mol.densities")

            # 1) orca_plot 生成电子密度 .cube：1(类型)→2(电子密度)→4(网格点数)→5(格式)→7(Gaussian cube)→11(生成)→12(退出)
            script = f"1\n2\n4\n{n_grid}\n5\n7\n11\n12\n"
            subprocess.run(
                [str(orca_plot), "mol.gbw", "-i"],
                input=script, text=True, cwd=str(tdir),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=creationflags, timeout=180, check=False,
            )
            eldens_candidates = list(tdir.glob("*.eldens.cube")) + list(tdir.glob("*.cube"))
            if not eldens_candidates:
                return None
            grid, dens_vol, step_vec_ang = _parse_single_cube_bohr(eldens_candidates[0])

            # 2) 用精确三轴网格坐标调用 orca_vpot 求每个格点的精确 QM 静电势 V(r)（Bohr 坐标）
            nx, ny, nz = grid.shape
            origin_b = np.asarray(grid.origin, dtype=np.float64) * ANG_TO_BOHR
            steps_b = step_vec_ang * ANG_TO_BOHR
            ax_x = origin_b[0] + np.arange(nx, dtype=np.float64) * steps_b[0]
            ax_y = origin_b[1] + np.arange(ny, dtype=np.float64) * steps_b[1]
            ax_z = origin_b[2] + np.arange(nz, dtype=np.float64) * steps_b[2]
            gx, gy, gz = np.meshgrid(ax_x, ax_y, ax_z, indexing="ij")
            pts_b = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])
            vpot_xyz = tdir / "mol.vpot.xyz"
            vpot_out = tdir / "mol.vpot.out"
            with open(vpot_xyz, "wb") as fh:
                fh.write(f"{len(pts_b)}\n".encode("ascii"))
                np.savetxt(fh, pts_b, fmt="%.6f %.6f %.6f")

            subprocess.run(
                [str(orca_vpot), "mol.gbw", "mol.scfp", "mol.vpot.xyz", "mol.vpot.out"],
                cwd=str(tdir),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=creationflags, timeout=300, check=False,
            )
            if not vpot_out.is_file():
                return None
            with open(vpot_out, "r", encoding="ascii", errors="replace") as fh:
                first_line = fh.readline()
                n_pts = int(first_line.strip())
                if n_pts != len(pts_b):
                    return None
                raw_vpot = np.fromstring(fh.read(), sep=" ", dtype=np.float64)
            if n_pts <= 0 or raw_vpot.size < n_pts or raw_vpot.size % n_pts != 0:
                return None
            n_cols = raw_vpot.size // n_pts
            pot = raw_vpot.reshape(n_pts, n_cols)[:, -1].reshape(grid.shape)

            # 3) 写出标准 Gaussian ESP .cube 并提取精确 ρ = 0.001 e/bohr³ 表面
            saved = write_gaussian_cube(
                out_cube_path, symbols, coords, grid, pot,
                comment1="ORCA View Exact QM Electrostatic Potential (orca_plot + orca_vpot)",
                comment2="Units: Bohr, Hartree/e (a.u.) | Isodensity: 0.001 e/bohr^3",
                step_vec_ang=step_vec_ang,
            )
            mesh = _extract_oriented_mesh(dens_vol.astype(np.float32), grid, 0.001, sign=1)
            if not len(mesh["faces"]):
                return None
            # 先在索引对齐网格上采样静电势，再还原各向异性物理坐标与法线
            v_esp = trilinear(pot, grid, mesh["vertices"])
            scale = step_vec_ang / float(grid.step)
            if np.max(np.abs(scale - 1.0)) > 1e-5:
                origin = np.asarray(grid.origin, dtype=np.float64)
                verts = np.asarray(mesh["vertices"], dtype=np.float64)
                mesh["vertices"] = (origin + (verts - origin) * scale).astype(np.float32)
                if "normals" in mesh and len(mesh["normals"]):
                    inv_scale = (1.0 / np.maximum(scale, 1e-9)).astype(np.float32)
                    nrm = np.asarray(mesh["normals"], dtype=np.float32) * inv_scale
                    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-7)
                    mesh["normals"] = nrm
            vmax = float(np.percentile(np.abs(v_esp), 98)) if len(v_esp) else 0.05
            vmax = max(vmax, 0.015)
            mesh["colors"] = map_diverging(v_esp, vmax=vmax, lut=ESP_RWB).astype(np.float32)
            mesh["esp_values"] = v_esp
            mesh["esp_vmax"] = vmax
            mesh["cube_path"] = str(saved)
            mesh["esp_source"] = "精确波函数格点计算"
            return mesh
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 统一主入口

def molecular_surface(symbols, coords, kind, *, quality: str = "medium",
                      charges: dict | None = None,
                      source_path: str | None = None,
                      cube_path: str | Path | None = None,
                      export_cube: bool | None = None,
                      probe_radius: float = PROBE_RADIUS):
    """生成分子表面网格。

    - ``vdw``：范德华表面
    - ``sas``：溶剂可及表面（1.4 Å 探针）
    - ``ses``：溶剂排除表面（1.4 Å 探针回滚，代数恒等式单次球场 + 线性 EDT）
    - ``esp``：静电势着色分子表面：
      常规交互查看（``cube_path=None, export_cube=None``）默认仅提取等密度面并在表面顶点直算库仑势（`< 100 ms` 秒出，不隐式写盘）；
      仅当显式传入 ``cube_path`` 或 ``export_cube=True`` 时才计算全三维网格并写出标准 Gaussian ``.cube`` 文件。
    """
    if kind not in SURFACE_LABELS:
        raise ValueError("未知分子表面")
    xyz = np.asarray(coords, dtype=np.float64)
    if not len(xyz) or not np.isfinite(xyz).all():
        raise ValueError("分子坐标无效")
    q_cfg = SURFACE_QUALITIES.get(quality, SURFACE_QUALITIES["medium"])
    radii = np.array([lookup(symbol)["rvdw"] for symbol in symbols], dtype=float)

    if kind == "esp":
        should_export = bool(export_cube) if export_cube is not None else (cube_path is not None)
        if should_export:
            target_cube = Path(cube_path) if cube_path is not None else default_esp_cube_path(source_path)
            exact = _try_orca_exact_esp(source_path, quality, target_cube, list(symbols), xyz)
            if exact is not None:
                return exact

        grid = make_grid(
            xyz, padding=float(radii.max()) + 2.4,
            min_step=q_cfg["min_step"],
            max_points=q_cfg["max_points"],
            target_axis=q_cfg["target_axis"],
        )
        dens = _promolecular_density_field(grid, xyz, radii)
        q_arr, q_label = _resolve_charges(list(symbols), xyz, charges)

        saved_path: str | None = None
        if should_export:
            target_cube = Path(cube_path) if cube_path is not None else default_esp_cube_path(source_path)
            esp_grid = _compute_esp_grid(grid, xyz, q_arr)
            ascii_tag = {
                "MBIS 电荷": "MBIS charges",
                "Hirshfeld 电荷": "Hirshfeld charges",
                "NBO 电荷": "NBO charges",
                "Löwdin 电荷": "Loewdin charges",
                "Mulliken 电荷": "Mulliken charges",
                "Gasteiger 电荷": "Gasteiger charges",
                "电负性估算电荷": "Electronegativity charges",
            }.get(q_label, "Atomic charges")
            saved = write_gaussian_cube(
                target_cube, list(symbols), xyz, grid, esp_grid,
                comment1=f"ORCA View Electrostatic Potential ({ascii_tag})",
                comment2=f"Units: Bohr, Hartree/e (a.u.) | Grid: {grid.shape[0]}x{grid.shape[1]}x{grid.shape[2]}",
            )
            saved_path = str(saved)

        result = _extract_oriented_mesh(dens, grid, 0.001, sign=1)
        if len(result["faces"]):
            v_esp = _eval_esp_at_points(result["vertices"], xyz, q_arr)
            vmax = float(np.percentile(np.abs(v_esp), 98)) if len(v_esp) else 0.05
            vmax = max(vmax, 0.015)
            result["colors"] = map_diverging(v_esp, vmax=vmax, lut=ESP_RWB).astype(np.float32)
            result["esp_values"] = v_esp
            result["esp_vmax"] = vmax
        result["cube_path"] = saved_path
        result["esp_source"] = q_label
        return result

    probe = 0.0 if kind == "vdw" else max(0.3, float(probe_radius))
    grid = make_grid(
        xyz, padding=float(radii.max()) + 2 * probe + 0.6,
        min_step=q_cfg["min_step"],
        max_points=q_cfg["max_points"],
        target_axis=q_cfg["target_axis"],
    )
    if kind == "ses" and grid.step > probe / 2.5:
        raise ValueError("当前结构跨度过大，请调高表面精细度以分辨溶剂探针")
    if kind == "ses":
        # Invariant #2: margin = max(PROBE_RADIUS, probe) + 2*step 严格保证代数恒等式 S_0 = min(m, S_p + p)
        margin = float(max(PROBE_RADIUS, probe) + 2.0 * grid.step)
        sp_raw = _sphere_field(grid, xyz, radii + probe, margin=margin)
        eroded = _smooth_field(_erode_envelope(sp_raw, grid.step, probe))
        np.minimum(np.float32(margin), sp_raw + np.float32(probe), out=sp_raw)
        field = np.minimum(eroded, sp_raw, out=eroded)
    else:
        field = _smooth_field(_sphere_field(grid, xyz, radii + probe))
    return _extract_oriented_mesh(1.0 - field, grid, 1.0, sign=1)
