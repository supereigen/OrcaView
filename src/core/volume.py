"""Chunked Gaussian Cube I/O with Bohr/Å conversion and interleaved MO datasets."""

from __future__ import annotations

from dataclasses import dataclass
import re
from core.esp import BOHR

import numpy as np
import os

from core.elements import ELEMENTS as _ELEMENTS
from core.i18n import tr

_Z_TO_SYMBOL = {info["z"]: sym for sym, info in _ELEMENTS.items()}


@dataclass
class Cube:
    comments: list[str]
    atoms: np.ndarray  # (N,5): [Z, charge, x, y, z]
    origin: np.ndarray  # (3,)
    axes: np.ndarray  # (3,3) 网格步长向量
    shape: tuple[int, int, int]
    datasets: list[np.ndarray]  # 每个 dataset 是 (nx,ny,nz) 3D 数组

    scale: float = BOHR
    role: str = "unknown"
    layout: str = "single"
    unit_assumed: bool = False

    @property
    def coords_ang(self):
        return self.coords * self.scale

    def check(self, symbols, coords, role):
        if self.role != role or len(self.datasets) != 1 or min(self.shape) < 2:
            raise CubeError(tr("请选择标明总电子密度或静电势的单场 Cube。"))
        if self.symbols != list(symbols) or not np.allclose(self.coords_ang, coords, atol=0.002, rtol=0):
            raise CubeError(tr("Cube 的原子、顺序或几何与当前结构不符。"))
        if role == "density" and np.min(self.datasets[0]) < -1e-7:
            raise CubeError(tr("总电子密度含明显负值，请核对数据类型。"))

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


def _float_blocks(stream, prefix="", block_size=512*1024):
    """Bound decoding and leave incomplete exponent tokens for the next read."""
    from .cancellation import checkpoint
    import warnings
    carry=prefix
    while True:
        checkpoint()
        block=stream.read(block_size)
        part=carry+block
        if block:
            end=max(part.rfind(ch) for ch in " \r\n\t")+1
            part,carry=part[:end],part[end:]
            if len(carry)>4096:
                raise CubeError(tr("Cube 数据长度或数值无效。"))
        if part.strip():
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("error",DeprecationWarning)
                    values=np.fromstring(part.replace("D","E").replace("d","e"),sep=" ",dtype=np.float32)
            except (ValueError,DeprecationWarning):
                raise CubeError(tr("Cube 数据长度或数值无效。")) from None
            if not np.isfinite(values).all():
                raise CubeError(tr("Cube 数据长度或数值无效。"))
            yield values
        if not block:
            break


def _read_datasets(stream,shape,count,prefix):
    n=int(np.prod(shape,dtype=object))
    if not 0<=count<=4096 or n*max(1,count)>os.fstat(stream.fileno()).st_size+len(prefix):
        raise CubeError(tr("Cube 数据长度或数值无效。"))
    # Fill one array per dataset directly, including interleaved MO values.
    arrays=[np.empty(n,dtype="f4") for _ in range(count or 1)]
    done=0
    for values in _float_blocks(stream,prefix):
        if count>1:
            if done+len(values)>n*count:
                raise CubeError(tr("Cube 数据长度或数值无效。"))
            for d,a in enumerate(arrays):
                first=(d-done)%count
                src=values[first::count]
                i=(done+first)//count
                a[i:i+len(src)]=src
            done+=len(values)
        else:
            i=0
            while i<len(values):
                if done>=len(arrays)*n:
                    if count or len(arrays)>=4096:
                        raise CubeError(tr("Cube 数据长度或数值无效。"))
                    arrays.append(np.empty(n,dtype="f4"))
                length=min(len(values)-i,n-done%n)
                arrays[done//n][done%n:done%n+length]=values[i:i+length]
                done+=length
                i+=length
    if done!=n*len(arrays):
        raise CubeError(tr("数据点不足：{got} < {need}",got=done,need=n*len(arrays)))
    return [v.reshape(shape) for v in arrays]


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
                origin = np.array([float(x.replace("D","E").replace("d","e")) for x in p3[1:4]], dtype=np.float64)
            except ValueError as exc:
                raise CubeError(tr("第 3 行数值解析失败：{exc}").format(exc=exc)) from exc
            n_atoms = abs(raw_n_atoms)

            axes_list, shape_list, signs = [], [], []
            for r in (3, 4, 5):
                p = hdr[r].split()
                if len(p) < 4:
                    raise CubeError(tr("第 {row} 行格式错误（缺网格维度）").format(row=r + 1))
                try:
                    dim = abs(int(p[0]))
                    signs.append(int(p[0]) < 0)
                    vec = [float(x.replace("D","E").replace("d","e")) for x in p[1:4]]
                except ValueError as exc:
                    raise CubeError(tr("第 {row} 行数值解析失败：{exc}").format(row=r + 1, exc=exc)) from exc
                if dim <= 0:
                    raise CubeError(tr("第 {row} 行网格维度无效：{dim}").format(row=r + 1, dim=dim))
                shape_list.append(dim)
                axes_list.append(vec)
            axes = np.array(axes_list, dtype=np.float64)
            if (
                len(set(signs)) != 1
                or not np.isfinite(axes).all()
                or not np.isfinite(origin).all()
                or abs(np.linalg.det(axes)) < 1.0e-15
            ):
                raise CubeError(tr("Cube 网格方向、单位或步长无效。"))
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
                    atoms.append(
                        [
                            int(p[0]),
                            float(p[1].replace("D", "E").replace("d", "e")),
                            float(p[2].replace("D", "E").replace("d", "e")),
                            float(p[3].replace("D", "E").replace("d", "e")),
                            float(p[4].replace("D", "E").replace("d", "e")),
                        ]
                    )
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
                        if not 1 <= n_mo_interleaved <= 4096:
                            raise CubeError(tr("Cube 数据长度或数值无效。"))
                        need = 1 + n_mo_interleaved

            extra=" ".join(mo_tokens[need:])+" " if raw_n_atoms<0 else ""
            try:
                declared = int(p3[4]) if len(p3) > 4 and raw_n_atoms >= 0 else 0
            except ValueError as exc:
                raise CubeError(tr("Cube 数据长度或数值无效。")) from exc
            datasets=_read_datasets(fh,shape,n_mo_interleaved or declared,extra)
            count=len(datasets)
            interleaved=bool(n_mo_interleaved or declared) and count>1
    except OSError as exc:
        raise CubeError(tr("无法打开：{exc}").format(exc=exc)) from exc
    if not np.isfinite(atoms).all():
        raise CubeError(tr("Cube 数据长度或数值无效。"))
    comment = (c1 + " " + c2).lower()
    role = "unknown"
    if raw_n_atoms < 0 or re.search(
        r"\borbital\b|spin density|diff(?:erence)? density|transition density|spindens|spin-density", comment
    ):
        role = "other"
    elif re.search(r"\besp\b|electrostatic potential|electrostaticpotential", comment):
        role = "esp"
    elif re.search(r"electron(?:ic)? density|total density|\beldens\b|electrondensity", comment):
        role = "density"
    if count > 1:
        role = "multiple"
    scale = 1.0 if signs[0] else BOHR
    if role == "density" and re.search(r"e\s*/\s*(?:å|ang(?:strom)?)\^?[³3]", comment):
        datasets[0] *= BOHR**3
    assumed = False
    if role == "esp":
        # Ignore the word "V" in filenames or an element list. Value and grid units differ.
        volts = re.search(r"(?:potential|\besp\b|units?\s*[:=])\s*[\[(]?\s*(?:v|volts?)\b",comment)
        au = re.search(r"\b(?:hartree\s*/\s*e|eh\s*/\s*e|a\.?u\.?\b|atomic units)\b",comment)
        if volts and (au or re.search(r"\b(?:kcal|kj|ev)\b",comment)):
            raise CubeError(tr("电势单位冲突，请核对 Cube 文件。"))
        if volts:
            datasets[0] /= 27.211386246
        elif re.search(r"\b(?:kcal|kj|ev)\b", comment):
            raise CubeError(tr("请将静电势转换为原子单位后载入。"))

        assumed = not (volts or au)
    atoms_arr = np.array(atoms, dtype=np.float64) if atoms else np.zeros((0, 5), dtype=np.float64)
    return Cube(
        comments=[c1, c2],
        atoms=atoms_arr,
        origin=origin,
        axes=axes,
        shape=shape,
        datasets=datasets,
        scale=scale,
        role=role,unit_assumed=assumed,
        layout="interleaved" if interleaved else ("blocks" if count > 1 else "single"),
    )


def serialize(*args, **kwargs):
    return "".join(iter_cube(*args,**kwargs))


def iter_cube(symbols, coords, grid, values, comment1, comment2, step_vec_ang=None, *, nuclear_charges=None, atom_records=None):
    from .cancellation import checkpoint
    from .elements import lookup
    import io

    ANG_TO_BOHR = 1.0 / BOHR
    nx, ny, nz = grid.shape
    origin_b = np.asarray(grid.origin, dtype=np.float64) * ANG_TO_BOHR
    axes = np.asarray(grid.axes if grid.axes is not None else np.eye(3) * grid.step, dtype=float)
    if step_vec_ang is not None:
        axes = np.diag(step_vec_ang)
    axes = axes * ANG_TO_BOHR
    coords_b = np.asarray(coords, dtype=np.float64) * ANG_TO_BOHR
    if isinstance(values,(list,tuple)) and values and np.ndim(values[0])==3:
        vals=[np.asarray(v).reshape(nx*ny,nz) for v in values]
    else:
        arr=np.asarray(values)
        vals=list(arr.reshape(-1,nx*ny,nz))
    count=len(vals)
    if not 1<=count<=4096:
        raise CubeError(tr("Cube 数据长度或数值无效。"))

    c1 = comment1.encode("ascii", errors="ignore").decode("ascii").strip() or "ORCA View ESP Cube"
    c2 = comment2.encode("ascii", errors="ignore").decode("ascii").strip() or "Units: Bohr, Hartree/e"
    buf = io.StringIO()
    buf.write(f"{c1}\n{c2}\n")
    extra=f" {count}" if count>1 else ""
    buf.write(f"{len(symbols):5d}{origin_b[0]:12.6f}{origin_b[1]:12.6f}{origin_b[2]:12.6f}{extra}\n")
    for dim, row in zip(grid.shape, axes):
        buf.write(f"{dim:5d}" + "".join(f" {x:15.10f}" for x in row) + "\n")
    if nuclear_charges is not None and len(nuclear_charges) != len(symbols):
        raise CubeError(tr("无法核对 Molden 电子数或净电荷。"))
    if atom_records is not None:
        atom_records=np.asarray(atom_records,dtype=float)
        if atom_records.shape!=(len(symbols),2) or not np.isfinite(atom_records).all():
            raise CubeError(tr("Cube 数据长度或数值无效。"))
    for index, (sym, xyz) in enumerate(zip(symbols, coords_b)):
        z_num = int(lookup(sym)["z"]) if atom_records is None else int(atom_records[index,0])
        q = z_num if nuclear_charges is None else float(nuclear_charges[index])
        if atom_records is not None:
            z_num,q=int(atom_records[index,0]),atom_records[index,1]
        elif not 0 < q <= z_num:
            raise CubeError(tr("无法核对 Molden 电子数或净电荷。"))
        buf.write(f"{z_num:5d}{q:12.6f}{xyz[0]:12.6f}{xyz[1]:12.6f}{xyz[2]:12.6f}\n")

    # 按标准 Gaussian cube 顺序（x 最慢, y 次之, z 最快，每条 z 柱每 6 个数换行）经 C-speed 格式串写出
    yield buf.getvalue()
    q_cols, rem_cols = divmod(nz*count, 6)
    line_parts = ["%13.5E" * 6] * q_cols
    if rem_cols:
        line_parts.append("%13.5E" * rem_cols)
    row_fmt = "\n".join(line_parts) + "\n"
    batch=max(1,min(100,65536//(nz*count)))
    for i in range(0,nx*ny,batch):
        checkpoint()
        rows=np.stack([v[i:i+batch] for v in vals],axis=2).reshape(-1,nz*count)
        if not np.isfinite(rows).all():
            raise CubeError(tr("Cube 数据长度或数值无效。"))
        yield "".join(row_fmt % tuple(row) for row in rows.tolist())
    checkpoint()


def as_text(cube):
    return "".join(iter_text(cube))


def iter_text(cube):
    from types import SimpleNamespace

    grid = SimpleNamespace(shape=cube.shape, origin=cube.origin * cube.scale, axes=cube.axes * cube.scale)
    return iter_cube(
        cube.symbols,
        cube.coords_ang,
        grid,
        cube.datasets if len(cube.datasets)>1 else cube.datasets[0],
        "OrcaView " + {"esp": "Electrostatic Potential", "density": "Total electron density"}.get(cube.role, cube.role),
        {"esp": "Bohr, Hartree/e (a.u.)", "density": "Bohr, e/bohr^3"}.get(cube.role, "Bohr"),
        atom_records=cube.atoms[:,:2],
    )
