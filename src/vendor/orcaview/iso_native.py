# -*- coding: utf-8 -*-
"""vendor.orcaview.iso_native —— 原生 C++20 等值面、GTO 网格/梯度、EDT 与环境遮蔽引擎桥接（ov_iso.dll v102）。

特性：
- 8×8×8 空间块极值跳过 + 单趟正负双相去重 Marching Cubes（省去 9*F 面展开法线分配）；
- 预计算 1D 轴表 + 16×16 动态瓦片窃取可分离 GTO 网格求值（支持单轨与 1..4 轨单遍批求值）；
- 多线程解析 GTO 顶点波函数梯度 ∇ψ(r)（壳层 rcut² 剔除）；
- 精确 O(N) 三维抛物线包络平方 EDT（SES 连续窄带有向距离）与三维空间桶立体角 AO；
- 兼容源码与 PyInstaller 冻结运行，DLL 缺失或旧版时自动无缝回退至纯 NumPy 实现。
"""
from __future__ import annotations

import ctypes
import sys
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np


class _OvIsoMesh(ctypes.Structure):
    _fields_ = [
        ("n_verts", ctypes.c_int32),
        ("n_faces", ctypes.c_int32),
        ("vertices", ctypes.POINTER(ctypes.c_float)),
        ("faces", ctypes.POINTER(ctypes.c_uint32)),
        ("vert_normals", ctypes.POINTER(ctypes.c_float)),
        ("face_normals", ctypes.POINTER(ctypes.c_float)),
    ]


_DLL = None
_DLL_VERSION = 0
_DLL_TRIED = False
_DLL_LOCK = threading.Lock()
_BLOCK_CACHE: OrderedDict[tuple, tuple[np.ndarray, np.ndarray]] = OrderedDict()
_BLOCK_LOCK = threading.Lock()

# 平台无关的库文件名：Windows 为 ov_iso.dll，Linux/macOS 为 ov_iso.so / ov_iso.dylib（同一份 C++20 源码）
_LIB_NAME = (
    "ov_iso.dll" if sys.platform.startswith("win")
    else "ov_iso.dylib" if sys.platform == "darwin"
    else "ov_iso.so"
)


def _candidate_paths() -> list[Path]:
    here = Path(__file__).resolve().parent
    cands = [here / "iso_native" / _LIB_NAME]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "vendor" / "orcaview" / "iso_native" / _LIB_NAME)
        cands.append(Path(meipass) / _LIB_NAME)
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        cands.append(exe_dir / "_internal" / "vendor" / "orcaview" / "iso_native" / _LIB_NAME)
    return cands


def _load_dll():
    global _DLL, _DLL_VERSION, _DLL_TRIED
    if _DLL_TRIED:
        return _DLL
    with _DLL_LOCK:
        if _DLL_TRIED:
            return _DLL
        loaded_lib = None
        loaded_ver = 0
        try:
            for p in _candidate_paths():
                if not p.is_file():
                    continue
                try:
                    lib = ctypes.CDLL(str(p))
                    lib.ov_iso_version.argtypes = []
                    lib.ov_iso_version.restype = ctypes.c_int

                    lib.ov_build_block_minmax.argtypes = [
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                    ]
                    lib.ov_build_block_minmax.restype = ctypes.c_int

                    lib.ov_extract_isosurface.argtypes = [
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.c_float,
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_double),
                        ctypes.POINTER(ctypes.c_double),
                    ]
                    lib.ov_extract_isosurface.restype = ctypes.POINTER(_OvIsoMesh)

                    lib.ov_free_mesh.argtypes = [ctypes.POINTER(_OvIsoMesh)]
                    lib.ov_free_mesh.restype = None

                    lib.ov_compute_orbital_ao.argtypes = [
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.c_float,
                        ctypes.POINTER(ctypes.c_float),
                    ]
                    lib.ov_compute_orbital_ao.restype = ctypes.c_int

                    lib.ov_eval_mo_grid.argtypes = [
                        ctypes.c_int, ctypes.c_int, ctypes.c_int,
                        ctypes.POINTER(ctypes.c_double),
                        ctypes.POINTER(ctypes.c_double),
                        ctypes.POINTER(ctypes.c_double),
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_int32),
                        ctypes.POINTER(ctypes.c_double),
                        ctypes.POINTER(ctypes.c_int32),
                        ctypes.POINTER(ctypes.c_int32),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_float),
                        ctypes.POINTER(ctypes.c_int32),
                        ctypes.c_int,
                        ctypes.POINTER(ctypes.c_float),
                    ]
                    lib.ov_eval_mo_grid.restype = ctypes.c_int

                    ver = int(lib.ov_iso_version())
                    if ver < 100:
                        continue

                    if ver >= 102:
                        lib.ov_extract_both_isosurfaces.argtypes = [
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.c_float,
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.POINTER(_OvIsoMesh)),
                            ctypes.POINTER(ctypes.POINTER(_OvIsoMesh)),
                        ]
                        lib.ov_extract_both_isosurfaces.restype = ctypes.c_int

                        lib.ov_eval_mo_grid_batch.argtypes = [
                            ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.c_int, ctypes.c_int,
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_float),
                        ]
                        lib.ov_eval_mo_grid_batch.restype = ctypes.c_int

                        lib.ov_eval_mo_grad_points.argtypes = [
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_int32),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_double),
                        ]
                        lib.ov_eval_mo_grad_points.restype = ctypes.c_int

                        lib.ov_erode_envelope_edt.argtypes = [
                            ctypes.POINTER(ctypes.c_float),
                            ctypes.c_int, ctypes.c_int, ctypes.c_int,
                            ctypes.c_float, ctypes.c_float,
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_float),
                        ]
                        lib.ov_erode_envelope_edt.restype = ctypes.c_int

                        lib.ov_ambient_exposure.argtypes = [
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.c_int,
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_double),
                            ctypes.POINTER(ctypes.c_float),
                        ]
                        lib.ov_ambient_exposure.restype = ctypes.c_int

                    loaded_lib = lib
                    loaded_ver = ver
                    break
                except (OSError, AttributeError):
                    continue
        finally:
            _DLL = loaded_lib
            _DLL_VERSION = loaded_ver
            _DLL_TRIED = True
        return _DLL


def available() -> bool:
    return _load_dll() is not None


def version() -> int:
    return _DLL_VERSION if _load_dll() is not None else 0


def _volume_signature(arr: np.ndarray) -> tuple:
    flat = arr.ravel()
    n = flat.size
    if n <= 8:
        samp = tuple(float(x) for x in flat)
    else:
        idxs = (0, n // 7, (2 * n) // 7, (3 * n) // 7, (4 * n) // 7, (5 * n) // 7, (6 * n) // 7, n - 1)
        samp = tuple(float(flat[i]) for i in idxs)
    return (int(arr.ctypes.data), arr.shape, samp)


def _get_block_minmax(lib, arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    key = _volume_signature(arr)
    with _BLOCK_LOCK:
        hit = _BLOCK_CACHE.get(key)
        if hit is not None:
            _BLOCK_CACHE.move_to_end(key)
            return hit

    nx, ny, nz = arr.shape
    nbx = (nx - 1 + 7) // 8
    nby = (ny - 1 + 7) // 8
    nbz = (nz - 1 + 7) // 8
    nblk = nbx * nby * nbz
    bmin = np.empty(nblk, dtype=np.float32)
    bmax = np.empty(nblk, dtype=np.float32)
    rc = lib.ov_build_block_minmax(
        arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        nx, ny, nz,
        bmin.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        bmax.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    if rc != 0:
        raise RuntimeError(f"ov_build_block_minmax failed: {rc}")

    with _BLOCK_LOCK:
        _BLOCK_CACHE[key] = (bmin, bmax)
        _BLOCK_CACHE.move_to_end(key)
        while len(_BLOCK_CACHE) > 6:
            _BLOCK_CACHE.popitem(last=False)
    return bmin, bmax


def _empty_mesh_dict(sign: int) -> dict:
    return {
        "vertices": np.zeros((0, 3), dtype=np.float32),
        "faces": np.zeros((0, 3), dtype=np.uint32),
        "sign": int(sign),
        "normals": None,
        "vert_normals": np.zeros((0, 3), dtype=np.float32),
    }


def _unpack_mesh_ptr(ptr, sign: int) -> dict:
    if not ptr:
        return _empty_mesh_dict(sign)
    m = ptr.contents
    nv = int(m.n_verts)
    nf = int(m.n_faces)
    if nv <= 0 or nf <= 0:
        return _empty_mesh_dict(sign)
    verts = np.ctypeslib.as_array(m.vertices, shape=(nv, 3)).copy()
    faces = np.ctypeslib.as_array(m.faces, shape=(nf, 3)).copy()
    vnorms = np.ctypeslib.as_array(m.vert_normals, shape=(nv, 3)).copy()
    fnorms = (
        np.ctypeslib.as_array(m.face_normals, shape=(nf * 3, 3)).copy()
        if bool(m.face_normals)
        else None
    )
    return {
        "vertices": verts,
        "faces": faces,
        "sign": int(sign),
        "normals": fnorms,
        "vert_normals": vnorms,
    }


def extract_isosurface_native(
    values: np.ndarray,
    grid,
    level: float,
    sign: int = 1,
) -> dict | None:
    """使用原生 C++20 块跳 Marching Cubes 提取单相等值面与平滑解析梯度法线。"""
    lib = _load_dll()
    if lib is None:
        return None

    arr = np.ascontiguousarray(values, dtype=np.float32)
    if arr.ndim != 3 or arr.size == 0 or any(s < 2 for s in arr.shape):
        return _empty_mesh_dict(sign)

    bmin, bmax = _get_block_minmax(lib, arr)
    origin = np.ascontiguousarray(grid.origin, dtype=np.float64).reshape(3)
    if getattr(grid, "axes", None) is not None:
        axes = np.ascontiguousarray(grid.axes, dtype=np.float64).reshape(9)
    else:
        st = float(grid.step)
        axes = np.array([st, 0.0, 0.0, 0.0, st, 0.0, 0.0, 0.0, st], dtype=np.float64)

    nx, ny, nz = arr.shape
    ptr = lib.ov_extract_isosurface(
        arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        nx, ny, nz,
        bmin.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        bmax.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ctypes.c_float(float(level)),
        ctypes.c_int(1 if sign > 0 else -1),
        origin.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        axes.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
    )
    if not ptr:
        return None
    try:
        return _unpack_mesh_ptr(ptr, 1 if sign > 0 else -1)
    finally:
        lib.ov_free_mesh(ptr)


def extract_both_isosurfaces_native(
    values: np.ndarray,
    grid,
    level: float,
) -> tuple[dict, dict] | None:
    """单趟共享 8×8×8 块极值同时提取 +level 与 -level 正负双相等值面（仅输出紧凑 vert_normals，零 9*F 面法线膨胀）。"""
    lib = _load_dll()
    if lib is None or _DLL_VERSION < 102:
        return None

    arr = np.ascontiguousarray(values, dtype=np.float32)
    if arr.ndim != 3 or arr.size == 0 or any(s < 2 for s in arr.shape):
        return _empty_mesh_dict(+1), _empty_mesh_dict(-1)

    bmin, bmax = _get_block_minmax(lib, arr)
    origin = np.ascontiguousarray(grid.origin, dtype=np.float64).reshape(3)
    if getattr(grid, "axes", None) is not None:
        axes = np.ascontiguousarray(grid.axes, dtype=np.float64).reshape(9)
    else:
        st = float(grid.step)
        axes = np.array([st, 0.0, 0.0, 0.0, st, 0.0, 0.0, 0.0, st], dtype=np.float64)

    nx, ny, nz = arr.shape
    ptr_pos = ctypes.POINTER(_OvIsoMesh)()
    ptr_neg = ctypes.POINTER(_OvIsoMesh)()
    rc = lib.ov_extract_both_isosurfaces(
        arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        nx, ny, nz,
        bmin.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        bmax.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ctypes.c_float(float(level)),
        origin.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        axes.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ctypes.byref(ptr_pos),
        ctypes.byref(ptr_neg),
    )
    if rc != 0:
        return None
    try:
        return _unpack_mesh_ptr(ptr_pos, +1), _unpack_mesh_ptr(ptr_neg, -1)
    finally:
        if ptr_pos:
            lib.ov_free_mesh(ptr_pos)
        if ptr_neg:
            lib.ov_free_mesh(ptr_neg)


def compute_orbital_ao_native(
    verts: np.ndarray,
    vert_normals: np.ndarray,
    occ_centers: np.ndarray,
    occ_r2: np.ndarray,
    strength: float,
) -> np.ndarray | None:
    """多线程 C++20 轨道叶瓣与分子骨架环境遮蔽（~2–5 ms）。"""
    lib = _load_dll()
    if lib is None:
        return None
    v = np.ascontiguousarray(verts, dtype=np.float32)
    vn = np.ascontiguousarray(vert_normals, dtype=np.float32)
    c = np.ascontiguousarray(occ_centers, dtype=np.float32)
    r2 = np.ascontiguousarray(occ_r2, dtype=np.float32).reshape(-1)
    if v.ndim != 2 or v.shape[1] != 3 or vn.shape != v.shape:
        return None
    if c.size > 0 and (c.ndim != 2 or c.shape[1] != 3 or len(r2) != len(c)):
        return None
    nv = len(v)
    if nv == 0:
        return np.ones(0, dtype=np.float32)
    out = np.empty(nv, dtype=np.float32)
    rc = lib.ov_compute_orbital_ao(
        nv,
        v.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        vn.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        len(c),
        c.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        r2.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ctypes.c_float(float(strength)),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out if rc == 0 else None


_MONO_SLOT: dict[int, dict[tuple[int, int, int], int]] = {
    0: {(0, 0, 0): 0},
    1: {(1, 0, 0): 0, (0, 1, 0): 1, (0, 0, 1): 2},
    2: {(2, 0, 0): 0, (0, 2, 0): 1, (0, 0, 2): 2, (1, 1, 0): 3, (1, 0, 1): 4, (0, 1, 1): 5},
    3: {
        (3, 0, 0): 0, (0, 3, 0): 1, (0, 0, 3): 2,
        (2, 1, 0): 3, (2, 0, 1): 4, (1, 2, 0): 5,
        (0, 2, 1): 6, (1, 0, 2): 7, (0, 1, 2): 8,
        (1, 1, 1): 9,
    },
    4: {tuple(label.count(axis) for axis in "xyz"): i for i, label in enumerate((
        "xxxx", "yyyy", "zzzz", "xxxy", "xxxz", "yyyx", "yyyz", "zzzx", "zzzy",
        "xxyy", "xxzz", "yyzz", "xxyz", "yyxz", "zzxy"))},
}


def _pack_shell_tasks(shell_tasks: list, n_mos: int = 1):
    n_sh = len(shell_tasks)
    sh_l = np.empty(n_sh, dtype=np.int32)
    sh_center = np.empty((n_sh, 3), dtype=np.float64)
    sh_bbox = np.empty((n_sh, 6), dtype=np.int32)
    sh_prim_off = np.empty(n_sh + 1, dtype=np.int32)
    stride = 15 if any(t[0] == 4 for t in shell_tasks) else 10
    sh_poly = np.zeros((n_sh, n_mos, stride), dtype=np.float32)

    prim_alpha_list: list[float] = []
    prim_cl_list: list[float] = []
    prim_bbox_list: list[tuple[int, int, int, int, int, int]] = []
    off = 0
    for s_idx, (l_val, center, gx0, gx1, gy0, gy1, gz0, gz1, prims, active_comps) in enumerate(shell_tasks):
        if l_val not in _MONO_SLOT:
            return None
        sh_l[s_idx] = int(l_val)
        sh_center[s_idx, 0] = float(center[0])
        sh_center[s_idx, 1] = float(center[1])
        sh_center[s_idx, 2] = float(center[2])
        sh_bbox[s_idx] = (gx0, gx1, gy0, gy1, gz0, gz1)
        sh_prim_off[s_idx] = off
        slots = _MONO_SLOT[l_val]
        if n_mos == 1:
            for _ci, terms, c_row in active_comps:
                cc = float(c_row[0])
                for (a, b, c, k) in terms:
                    sh_poly[s_idx, 0, slots[(a, b, c)]] += np.float32(cc * k)
        else:
            for _ci, terms, c_row in active_comps:
                cv = np.asarray(c_row, dtype=np.float32).reshape(n_mos)
                for (a, b, c, k) in terms:
                    sh_poly[s_idx, :, slots[(a, b, c)]] += cv * np.float32(k)
        for alpha_f, c_l_f, px0, px1, py0, py1, pz0, pz1 in prims:
            prim_alpha_list.append(float(alpha_f))
            prim_cl_list.append(float(c_l_f))
            prim_bbox_list.append((px0, px1, py0, py1, pz0, pz1))
            off += 1
    sh_prim_off[n_sh] = off
    prim_alpha = np.ascontiguousarray(prim_alpha_list, dtype=np.float32)
    prim_cl = np.ascontiguousarray(prim_cl_list, dtype=np.float32)
    prim_bbox = np.ascontiguousarray(prim_bbox_list, dtype=np.int32).reshape(-1, 6)
    return sh_l, sh_center, sh_bbox, sh_prim_off, sh_poly, prim_alpha, prim_cl, prim_bbox


def eval_mo_grid_native(
    axes_f64: list[np.ndarray],
    shell_tasks: list,
    shape: tuple[int, int, int],
    *,
    n_threads: int = 0,
) -> np.ndarray | None:
    """原生 C++20 多线程可分离 s/p/d/f GTO 网格求值（预计算 1D 轴表 + 16×16 动态瓦片）。"""
    lib = _load_dll()
    if lib is None:
        return None
    nx, ny, nz = (int(shape[0]), int(shape[1]), int(shape[2]))
    n_sh = len(shell_tasks)
    out = np.empty((nx, ny, nz), dtype=np.float32)
    if n_sh == 0:
        out.fill(0.0)
        return out

    if version() < 106 and any(t[0] == 4 for t in shell_tasks):
        return None
    packed = _pack_shell_tasks(shell_tasks, n_mos=1)
    if packed is None:
        return None
    sh_l, sh_center, sh_bbox, sh_prim_off, sh_poly, prim_alpha, prim_cl, prim_bbox = packed
    ax_x = np.ascontiguousarray(axes_f64[0], dtype=np.float64).reshape(-1)
    ax_y = np.ascontiguousarray(axes_f64[1], dtype=np.float64).reshape(-1)
    ax_z = np.ascontiguousarray(axes_f64[2], dtype=np.float64).reshape(-1)
    if len(ax_x) < nx or len(ax_y) < ny or len(ax_z) < nz:
        return None

    rc = lib.ov_eval_mo_grid(
        nx, ny, nz,
        ax_x.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ax_y.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ax_z.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        n_sh,
        sh_l.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_center.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        sh_bbox.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_prim_off.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_poly.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_cl.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_bbox.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        int(n_threads or 0),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out if rc == 0 else None


def eval_mo_grid_batch_native(
    axes_f64: list[np.ndarray],
    shell_tasks: list,
    shape: tuple[int, int, int],
    n_mos: int,
    *,
    n_threads: int = 0,
) -> np.ndarray | None:
    """原生 C++20 单遍多轨道 GTO 网格求值：每个空间瓦片仅做 1 次高斯径向收缩并同时累加 n_mos 条轨道。"""
    lib = _load_dll()
    if lib is None or _DLL_VERSION < 102 or n_mos <= 0:
        return None
    nx, ny, nz = (int(shape[0]), int(shape[1]), int(shape[2]))
    n_sh = len(shell_tasks)
    out = np.empty((n_mos, nx, ny, nz), dtype=np.float32)
    if n_sh == 0:
        out.fill(0.0)
        return out

    if version() < 106 and any(t[0] == 4 for t in shell_tasks):
        return None
    packed = _pack_shell_tasks(shell_tasks, n_mos=n_mos)
    if packed is None:
        return None
    sh_l, sh_center, sh_bbox, sh_prim_off, sh_poly, prim_alpha, prim_cl, prim_bbox = packed
    ax_x = np.ascontiguousarray(axes_f64[0], dtype=np.float64).reshape(-1)
    ax_y = np.ascontiguousarray(axes_f64[1], dtype=np.float64).reshape(-1)
    ax_z = np.ascontiguousarray(axes_f64[2], dtype=np.float64).reshape(-1)
    if len(ax_x) < nx or len(ax_y) < ny or len(ax_z) < nz:
        return None

    rc = lib.ov_eval_mo_grid_batch(
        nx, ny, nz,
        ax_x.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ax_y.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ax_z.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        n_sh, int(n_mos),
        sh_l.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_center.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        sh_bbox.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_prim_off.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_poly.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_cl.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        prim_bbox.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        int(n_threads or 0),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out if rc == 0 else None


def eval_mo_grad_points_native(
    pts_bohr: np.ndarray,
    active_shells: list,
    *,
    n_threads: int = 0,
) -> np.ndarray | None:
    """原生 C++20 多线程点集解析波函数梯度 ∇_Bohr ψ(r)（壳层 rcut² 剔除，双精度累加）。"""
    lib = _load_dll()
    if lib is None or _DLL_VERSION < 102:
        return None
    pts = np.ascontiguousarray(pts_bohr, dtype=np.float64).reshape(-1, 3)
    n_pts = len(pts)
    if n_pts == 0:
        return np.zeros((0, 3), dtype=np.float64)
    n_sh = len(active_shells)
    if n_sh == 0:
        return np.zeros((n_pts, 3), dtype=np.float64)

    sh_l = np.empty(n_sh, dtype=np.int32)
    sh_center = np.empty((n_sh, 3), dtype=np.float64)
    sh_rcut2 = np.empty(n_sh, dtype=np.float64)
    sh_prim_off = np.empty(n_sh + 1, dtype=np.int32)
    stride = 15 if any(t[0] == 4 for t in active_shells) else 10
    if stride == 15 and version() < 106:
        return None
    sh_poly = np.zeros((n_sh, stride), dtype=np.float64)
    prim_alpha_list: list[float] = []
    prim_cl_list: list[float] = []
    off = 0
    for s_idx, (l_val, center, rcut2, prims, comp_list) in enumerate(active_shells):
        if l_val not in _MONO_SLOT:
            return None
        sh_l[s_idx] = int(l_val)
        sh_center[s_idx, 0] = float(center[0])
        sh_center[s_idx, 1] = float(center[1])
        sh_center[s_idx, 2] = float(center[2])
        sh_rcut2[s_idx] = float(rcut2)
        sh_prim_off[s_idx] = off
        slots = _MONO_SLOT[l_val]
        for cc, terms in comp_list:
            for (a, b, c, k) in terms:
                sh_poly[s_idx, slots[(a, b, c)]] += float(cc) * float(k)
        for a_f, c_l in prims:
            prim_alpha_list.append(float(a_f))
            prim_cl_list.append(float(c_l))
            off += 1
    sh_prim_off[n_sh] = off

    prim_alpha = np.ascontiguousarray(prim_alpha_list, dtype=np.float64)
    prim_cl = np.ascontiguousarray(prim_cl_list, dtype=np.float64)
    out = np.empty((n_pts, 3), dtype=np.float64)
    rc = lib.ov_eval_mo_grad_points(
        n_pts,
        pts.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        n_sh,
        sh_l.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_center.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        sh_rcut2.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        sh_prim_off.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        sh_poly.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        prim_alpha.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        prim_cl.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        int(n_threads or 0),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
    )
    return out if rc == 0 else None


def erode_envelope_edt_native(
    field: np.ndarray,
    radius: float,
    step: float,
    *,
    n_threads: int = 0,
) -> np.ndarray | None:
    """原生 C++20 精确 O(N) 三维抛物线包络平方 EDT（输出连续窄带有向距离）。"""
    lib = _load_dll()
    if lib is None or _DLL_VERSION < 102:
        return None
    arr = np.ascontiguousarray(field, dtype=np.float32)
    if arr.ndim != 3 or arr.size == 0:
        return None
    nx, ny, nz = arr.shape
    out = np.empty_like(arr, dtype=np.float32)
    rc = lib.ov_erode_envelope_edt(
        arr.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        nx, ny, nz,
        ctypes.c_float(float(radius)),
        ctypes.c_float(float(step)),
        int(n_threads or 0),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out if rc == 0 else None


def ambient_exposure_native(
    directions: np.ndarray,
    centers: np.ndarray,
    radii: np.ndarray,
) -> np.ndarray | None:
    """原生 C++20 三维空间桶多线程立体角遮蔽（千原子 < 2 ms）。"""
    lib = _load_dll()
    if lib is None or _DLL_VERSION < 102:
        return None
    d = np.ascontiguousarray(directions, dtype=np.float64).reshape(-1, 3)
    c = np.ascontiguousarray(centers, dtype=np.float64).reshape(-1, 3)
    r = np.ascontiguousarray(radii, dtype=np.float64).reshape(-1)
    if len(c) != len(r):
        return None
    out = np.empty(len(c) * len(d), dtype=np.float32)
    if len(c) == 0 or len(d) == 0:
        return out
    rc = lib.ov_ambient_exposure(
        len(d),
        d.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        len(c),
        c.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        r.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        out.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out if rc == 0 else None


def _molden_vector(raw, result):
    lib = _load_dll()
    if not lib or not hasattr(lib, "ov_molden_vector"):
        return None
    reader = lib.ov_molden_vector
    return reader(ctypes.c_char_p(raw), ctypes.c_size_t(len(raw)), ctypes.c_int(len(result)),
                  ctypes.c_void_p(result.ctypes.data))


from core.molden_records import install_reader as _install_reader
_install_reader(_molden_vector)
