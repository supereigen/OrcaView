# -*- coding: utf-8 -*-
"""Molecular surfaces (VDW / SAS / SES / ESP) with selectable fineness and Gaussian .cube export."""
from __future__ import annotations

from core.cancellation import checkpoint
from core.i18n import tr

import os
from pathlib import Path
import shutil

import numpy as np

from core import settings
from core.esp import TIERS as SURFACE_QUALITIES, PROBE as PROBE_RADIUS
from core.elements import lookup
from vendor.orcaview.grid import Grid, make_grid
from vendor.orcaview.isosurface import extract_surface, trilinear

ANG_TO_BOHR = 1.8897261254578281
BOHR_TO_ANG = 1.0 / ANG_TO_BOHR

SURFACE_LABELS = {
    "vdw": "范德华表面",
    "sas": "溶剂可及表面",
    "ses": "溶剂排除表面",
    "esp": "静电势表面",
}

def _sphere_field(grid, coords, radii, *, margin: float | None = None):
    """Negative inside the union of spheres, positive outside."""
    axes = [grid.axis(axis) for axis in range(3)]
    m = float(margin) if margin is not None else float(PROBE_RADIUS + 2 * grid.step)
    field = np.full(grid.shape, m, dtype=np.float32)
    for center, radius in zip(coords, radii):
        checkpoint()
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
        checkpoint()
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
        checkpoint()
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
    from core.esp import charges
    try:
        return charges(entries, [""]*n_atoms)
    except (ValueError,TypeError):
        return None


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
            return None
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


def _resolve_charges(symbols,coords,charges_map):
    from core import esp
    for key,label in esp.CHARGES.items():
        if key in (charges_map or {}) and len(charges_map[key]):
            return esp.charges(charges_map[key], symbols), tr("{method} 电荷",method=label)
    raise ValueError(tr("没有可核对的原子电荷。"))


def _eval_esp_at_points(points_ang, coords, charges):
    from core.esp import point_potential
    return point_potential(points_ang,coords,charges)


def _compute_esp_grid(grid, coords, charges):
    values = np.empty(grid.size, float)
    for start in range(0,grid.size,65536):
        end = min(start+65536,grid.size)
        p = grid.world(np.column_stack(np.unravel_index(np.arange(start,end),grid.shape)))
        values[start:end] = _eval_esp_at_points(p,coords,charges)
    return values.reshape(grid.shape)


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
                        step_vec_ang: np.ndarray | None = None, *, nuclear_charges=None, atom_records=None, target=None) -> Path:
    """写出标准 Gaussian .cube 文件（Bohr 单位，6 列科学计数，VMD/Multiwfn/GV6/ORCA 通用）。"""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    from core.volume import iter_cube
    import file_output
    text=iter_cube(symbols,coords,grid,values,comment1,comment2,step_vec_ang, nuclear_charges=nuclear_charges, atom_records=atom_records)
    file_output.export_cube(out_path, text, overwrite=True, target=target).require_success()
    return out_path


# ---------------------------------------------------------------- ORCA 精确波函数 ESP 通道（可选加速）

def _tool(name: str) -> str:
    """ORCA 可执行文件名（Windows 带 .exe，Linux/macOS 不带扩展名）。"""
    return f"{name}.exe" if os.name == "nt" else name


def _find_orca_dir() -> Path | None:
    """探测本机 ORCA 安装目录（设置 → PATH → 常见安装路径）。"""
    plot = _tool("orca_plot")
    cfg = settings.resolve_orca_dir() or settings.get("orca_path", "")
    if cfg:
        p = Path(cfg)
        cand = p if p.is_dir() else p.parent
        if (cand / plot).is_file():
            return cand
    which = shutil.which("orca_plot") or shutil.which("orca")
    if which:
        cand = Path(which).parent
        if (cand / plot).is_file():
            return cand
    roots = [Path("D:/Apps"), Path("C:/"), Path("D:/")] if os.name == "nt" else \
        [Path("/opt"), Path("/usr/local"), Path.home()]
    for base in roots:
        if not base.is_dir():
            continue
        for item in sorted(base.glob("ORCA*") if os.name == "nt" else base.glob("orca*"), reverse=True):
            if (item / plot).is_file():
                return item
    return None


def molecular_surface(symbols, coords, kind, *, quality: str = "medium",
                      charges: dict | None = None,
                      source_path: str | None = None,
                      cube_path: str | Path | None = None,
                      export_cube: bool | None = None,
                      probe_radius: float = PROBE_RADIUS, request=None, checked=None, refresh=False, progress=None):
    """Build a surface using the requested data source. Only an explicit export writes a Cube."""
    if kind not in SURFACE_LABELS:
        raise ValueError("未知分子表面")
    xyz = np.asarray(coords, dtype=np.float64)
    if not len(xyz) or not np.isfinite(xyz).all():
        raise ValueError("分子坐标无效")
    q_cfg = SURFACE_QUALITIES.get(quality, SURFACE_QUALITIES["medium"])
    radii = np.array([lookup(symbol)["rvdw"] for symbol in symbols], dtype=float)

    if kind == "esp":
        from .esp_field import Request, build, export
        result = build(list(symbols),xyz,quality,charges,source_path,request or Request(),checked=checked,refresh=refresh,progress=progress)
        if export_cube or (cube_path is not None and export_cube is not False):
            target = cube_path or default_esp_cube_path(source_path)
            result["cube_path"] = str(export(result,target))
        return result

    probe = 0.0 if kind == "vdw" else max(0.3, float(probe_radius))
    grid = make_grid(
        xyz, padding=float(radii.max()) + 2 * probe + 0.6,
        min_step=q_cfg["min_step"],
        max_points=q_cfg["max_points"],
        target_axis=q_cfg["target_axis"],
    )
    if progress:
        progress(20, tr("正在生成分子表面…"))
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
    if progress:
        progress(75, tr("正在绘制表面…"))
    return _extract_oriented_mesh(1.0 - field, grid, 1.0, sign=1)
