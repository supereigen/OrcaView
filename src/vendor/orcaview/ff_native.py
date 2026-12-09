# -*- coding: utf-8 -*-
"""vendor.orcaview.ff_native —— 自研纯 C++20 力场优化引擎 (ov::ff) 的 Python ctypes 绑定。

- 毫秒级原位优化，覆盖主族有机、过渡金属配合物与镧系配合物（基于自研 UFF + L-BFGS + 位置约束）；
- 支持显式化学键级传入与局部固定原子（fixed_atoms）；
- 同时兼容源码开发态与 PyInstaller `--onedir` 冻结运行态（自动定位 `ov_ff.dll`）。
"""
from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from typing import Sequence

import numpy as np

from core.elements import lookup

_DLL = None
_DLL_LOAD_ATTEMPTED = False


def _candidate_dll_paths() -> list[Path]:
    here = Path(__file__).resolve().parent
    cands = [here / "forcefield" / "ov_ff.dll"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        cands.insert(0, mp / "vendor" / "orcaview" / "forcefield" / "ov_ff.dll")
        cands.append(mp / "ov_ff.dll")
    exe_dir = Path(sys.executable).resolve().parent
    cands.append(exe_dir / "_internal" / "vendor" / "orcaview" / "forcefield" / "ov_ff.dll")
    cands.append(exe_dir / "ov_ff.dll")
    return cands


def _load_dll():
    global _DLL, _DLL_LOAD_ATTEMPTED
    if _DLL_LOAD_ATTEMPTED:
        return _DLL
    _DLL_LOAD_ATTEMPTED = True
    for p in _candidate_dll_paths():
        if p.is_file():
            try:
                lib = ctypes.CDLL(str(p))
                lib.ov_ff_version.argtypes = []
                lib.ov_ff_version.restype = ctypes.c_int
                lib.ov_ff_optimize.argtypes = [
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.c_int,
                    ctypes.c_double,
                    ctypes.c_double,
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.POINTER(ctypes.c_double),
                    ctypes.POINTER(ctypes.c_int),
                    ctypes.POINTER(ctypes.c_int),
                ]
                lib.ov_ff_optimize.restype = ctypes.c_int
                _DLL = lib
                return _DLL
            except OSError:
                continue
    return None


def is_available() -> bool:
    """检查自研 C++20 力场动态库 ov_ff.dll 是否可用。"""
    return _load_dll() is not None


def optimize_native(
    symbols: Sequence[str],
    coords: np.ndarray,
    *,
    bonds: Sequence[tuple[int, int]] | None = None,
    bond_orders: Sequence[float] | None = None,
    fixed_atoms: Sequence[int] | None = None,
    max_iterations: int = 800,
    grad_tol: float = 1e-4,
    restraint_k: float = 0.0,
) -> dict:
    """调用自研 C++20 力场引擎优化坐标。

    返回字典：``{"coords": ndarray(N,3), "energy": float, "rms_grad": float,
    "iterations": int, "converged": bool, "engine": "OV_UFF"}``。
    """
    lib = _load_dll()
    if lib is None:
        raise RuntimeError("未找到自研力场动态库 ov_ff.dll")

    syms = list(symbols)
    n = len(syms)
    xyz = np.ascontiguousarray(np.asarray(coords, dtype=np.float64).reshape(-1, 3))
    if n == 0:
        return {
            "coords": xyz.copy(),
            "energy": 0.0,
            "rms_grad": 0.0,
            "iterations": 0,
            "converged": True,
            "engine": "OV_UFF",
        }
    if xyz.shape[0] != n:
        raise ValueError(f"symbols 长度 ({n}) 与 coords 行数 ({xyz.shape[0]}) 不匹配")

    z_arr = np.ascontiguousarray(
        [int(lookup(s)["z"]) for s in syms], dtype=np.int32
    )
    out_xyz = np.empty_like(xyz, dtype=np.float64)

    if bonds:
        nb = len(bonds)
        bi = np.ascontiguousarray([int(p[0]) for p in bonds], dtype=np.int32)
        bj = np.ascontiguousarray([int(p[1]) for p in bonds], dtype=np.int32)
        if bond_orders is not None and len(bond_orders) == nb:
            bo = np.ascontiguousarray(
                [1.5 if int(o) == 15 else float(o) for o in bond_orders],
                dtype=np.float64,
            )
        else:
            bo = np.ones(nb, dtype=np.float64)
        p_bi = bi.ctypes.data_as(ctypes.POINTER(ctypes.c_int))
        p_bj = bj.ctypes.data_as(ctypes.POINTER(ctypes.c_int))
        p_bo = bo.ctypes.data_as(ctypes.POINTER(ctypes.c_double))
    else:
        nb = 0
        p_bi = ctypes.POINTER(ctypes.c_int)()
        p_bj = ctypes.POINTER(ctypes.c_int)()
        p_bo = ctypes.POINTER(ctypes.c_double)()

    if fixed_atoms:
        fa = np.ascontiguousarray(sorted(set(int(i) for i in fixed_atoms)), dtype=np.int32)
        nf = len(fa)
        p_fa = fa.ctypes.data_as(ctypes.POINTER(ctypes.c_int))
    else:
        nf = 0
        p_fa = ctypes.POINTER(ctypes.c_int)()

    c_energy = ctypes.c_double(0.0)
    c_rms = ctypes.c_double(0.0)
    c_iters = ctypes.c_int(0)
    c_conv = ctypes.c_int(0)

    rc = lib.ov_ff_optimize(
        int(n),
        z_arr.ctypes.data_as(ctypes.POINTER(ctypes.c_int)),
        xyz.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        int(nb),
        p_bi,
        p_bj,
        p_bo,
        int(nf),
        p_fa,
        int(max_iterations),
        float(grad_tol),
        float(restraint_k),
        out_xyz.ctypes.data_as(ctypes.POINTER(ctypes.c_double)),
        ctypes.byref(c_energy),
        ctypes.byref(c_rms),
        ctypes.byref(c_iters),
        ctypes.byref(c_conv),
    )
    if rc != 0:
        raise RuntimeError(f"ov_ff_optimize 执行失败（返回码 {rc}）")

    return {
        "coords": out_xyz,
        "energy": float(c_energy.value),
        "rms_grad": float(c_rms.value),
        "iterations": int(c_iters.value),
        "converged": bool(c_conv.value),
        "engine": "OV_UFF",
    }
