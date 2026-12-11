# -*- coding: utf-8 -*-
"""density_viewer.cube —— 极速读取 Gaussian cube 格式（ORCA / Gaussian / Multiwfn 通用）。

优化特性（P0-3.3）：
- 仅用 ``fh.readline()`` 逐行读取头部（兼容 ``raw_n_atoms < 0`` 的 Gaussian MO 多轨道列表头），
  随后直接对文件流执行 C 级 ``np.fromfile(fh, sep=" ", dtype=np.float32)``（Fortran ``D`` 指数回退 ``fromstring``），
  彻底消灭百万级 Python 字符串与 ``float`` 列表分配（提速 15–30×）。
- 支持多 dataset（ORCA 顺序多数据块以及 Gaussian MO 交织多轨道数据块）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from core.elements import ELEMENTS as _ELEMENTS
from core.i18n import tr

_Z_TO_SYMBOL = {info["z"]: sym for sym, info in _ELEMENTS.items()}


@dataclass
class Cube:
    comments: list[str]
    atoms: np.ndarray          # (N,5): [Z, charge, x, y, z]
    origin: np.ndarray         # (3,)
    axes: np.ndarray           # (3,3) 网格步长向量
    shape: tuple[int, int, int]
    datasets: list[np.ndarray]  # 每个 dataset 是 (nx,ny,nz) 3D 数组

    @property
    def n_atoms(self) -> int:
        return len(self.atoms)

    @property
    def n_datasets(self) -> int:
        return len(self.datasets)

    @property
    def symbols(self) -> list[str]:
        return [_Z_TO_SYMBOL.get(int(z), "X") for z in self.atoms[:, 0]]

    @property
    def coords(self) -> np.ndarray:
        return self.atoms[:, 2:5].astype(np.float64)


class CubeError(Exception):
    """cube 文件解析失败。"""


def parse_cube(path: str) -> Cube:
    """极速读取 .cube 文件（空格分隔浮点，x 最慢 / y 次之 / z 最快 C-order 排列）。"""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            hdr = [fh.readline() for _ in range(6)]
            if any(not ln for ln in hdr):
                raise CubeError(tr("cube 文件过短（缺头部）"))

            c1, c2 = hdr[0].strip(), hdr[1].strip()
            p3 = hdr[2].split()
            if len(p3) < 4:
                raise CubeError(tr("第 3 行格式错误（缺原子数/原点）"))
            try:
                raw_n_atoms = int(p3[0])
                origin = np.array([float(x) for x in p3[1:4]], dtype=np.float64)
            except ValueError as exc:
                raise CubeError(tr("第 3 行数值解析失败：{exc}").format(exc=exc)) from exc
            n_atoms = abs(raw_n_atoms)

            axes_list, shape_list = [], []
            for r in (3, 4, 5):
                p = hdr[r].split()
                if len(p) < 4:
                    raise CubeError(tr("第 {row} 行格式错误（缺网格维度）").format(row=r + 1))
                try:
                    dim = abs(int(p[0]))
                    vec = [float(x) for x in p[1:4]]
                except ValueError as exc:
                    raise CubeError(tr("第 {row} 行数值解析失败：{exc}").format(row=r + 1, exc=exc)) from exc
                if dim <= 0:
                    raise CubeError(tr("第 {row} 行网格维度无效：{dim}").format(row=r + 1, dim=dim))
                shape_list.append(dim)
                axes_list.append(vec)
            axes = np.array(axes_list, dtype=np.float64)
            shape: tuple[int, int, int] = (shape_list[0], shape_list[1], shape_list[2])

            atoms = []
            for i in range(n_atoms):
                ln = fh.readline()
                if not ln:
                    raise CubeError(tr("原子行 {idx} 缺失").format(idx=i + 1))
                p = ln.split()
                if len(p) < 5:
                    raise CubeError(tr("原子行 {idx} 格式错误").format(idx=i + 1))
                try:
                    atoms.append([
                        int(p[0]),
                        float(p[1].replace("D", "E").replace("d", "e")),
                        float(p[2].replace("D", "E").replace("d", "e")),
                        float(p[3].replace("D", "E").replace("d", "e")),
                        float(p[4].replace("D", "E").replace("d", "e")),
                    ])
                except ValueError as exc:
                    raise CubeError(tr("原子行 {idx} 数值错误：{exc}").format(idx=i + 1, exc=exc)) from exc

            n_mo_interleaved = 0
            if raw_n_atoms < 0:
                mo_tokens: list[str] = []
                need = 1
                while len(mo_tokens) < need:
                    ln = fh.readline()
                    if not ln:
                        raise CubeError(tr("Gaussian MO cube 缺少轨道索引头"))
                    mo_tokens.extend(ln.split())
                    if len(mo_tokens) >= 1 and need == 1:
                        try:
                            n_mo_interleaved = abs(int(mo_tokens[0]))
                        except ValueError as exc:
                            raise CubeError(tr("MO 数量解析失败：{exc}").format(exc=exc)) from exc
                        need = 1 + n_mo_interleaved

            n_per = shape[0] * shape[1] * shape[2]
            data_pos = fh.tell()
            data = np.fromfile(fh, sep=" ", dtype=np.float32)
            if data.size < n_per:
                fh.seek(data_pos)
                rem = fh.read().replace("D", "E").replace("d", "e")
                data = np.fromstring(rem, sep=" ", dtype=np.float32)
    except OSError as exc:
        raise CubeError(tr("无法打开：{exc}").format(exc=exc)) from exc

    if data.size < n_per:
        raise CubeError(tr("数据点不足：{got} < {need}").format(got=data.size, need=n_per))

    if raw_n_atoms < 0 and n_mo_interleaved > 1 and data.size >= n_per * n_mo_interleaved:
        vol_all = data[:n_per * n_mo_interleaved].reshape((shape[0], shape[1], shape[2], n_mo_interleaved))
        datasets = [np.ascontiguousarray(vol_all[..., m]) for m in range(n_mo_interleaved)]
    else:
        n_ds = data.size // n_per
        datasets = [data[d * n_per:(d + 1) * n_per].reshape(shape) for d in range(n_ds)]

    atoms_arr = np.array(atoms, dtype=np.float64) if atoms else np.zeros((0, 5), dtype=np.float64)
    return Cube(
        comments=[c1, c2],
        atoms=atoms_arr,
        origin=origin,
        axes=axes,
        shape=shape,
        datasets=datasets,
    )
