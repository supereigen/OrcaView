"""Evaluate a Molden density and its electrostatic potential in process."""

from __future__ import annotations

from dataclasses import dataclass
import math
from .field_cache import cache, digest
from pathlib import Path

import numpy as np

from core import esp, wave
from core.cancellation import checkpoint
from core.i18n import tr
from core.molden import parse_molden
from core.gaussian_basis import BASIS_VERSION, choice_stamp, inspect_basis
from .esp_centers import resolve
from vendor.orcaview.esp_surface import density_surface, potential
from vendor.orcaview.gaussian_field import GaussianField, accelerated
from vendor.orcaview.grid import make_grid


@dataclass(frozen=True)
class Calculation:
    path: str
    revision: tuple
    net: int
    electrons: float
    field: GaussianField
    fingerprint: bytes
    output: tuple = ()
    output_digest: bytes = b""
    center_source: str = ""
    basis_key: str = ""
    selection: tuple = ()

    @property
    def fingerprints(self):
        return (self.fingerprint, self.output_digest) if self.output else (self.fingerprint,)

    def verify(self):
        from .esp_field import stamp
        if (self.selection and self.selection != choice_stamp(self.path)
                or _stamp(self.path) != self.revision or digest(self.path) != self.fingerprint
                or self.output and (stamp(self.output[0]) != self.output
                                    or digest(self.output[0]) != self.output_digest)):
            raise ValueError(wave.message("changed"))


def _stamp(path):
    try:
        s = Path(path).stat()
    except OSError:
        raise ValueError(wave.message("changed")) from None
    return (s.st_size, s.st_mtime_ns)


def _phase(progress, start, end, stage):
    if progress is None:
        return None
    progress(start, stage)
    return lambda fraction: progress(start + (end-start)*fraction, stage)


def inspect_input(path, symbols, xyz, request, checked=None, *, progress=None):
    if not path or not Path(path).is_file():
        raise ValueError(tr("未找到同名 Molden 文件，请手动选择。"))
    revision = _stamp(path)
    if request.molden_stamp and request.molden_stamp != revision:
        raise ValueError(wave.message("changed"))
    scanned = _phase(progress, 2, 12, tr("正在读取波函数…"))
    fingerprint = digest(path, (lambda t: scanned(.2*t)) if scanned else None)
    key = (BASIS_VERSION, str(Path(path).resolve()), revision, fingerprint)
    inputs = cache.get(("wave", key))
    if inputs is None:
        m = parse_molden(path, field_mode=True, progress=(
            (lambda pct, _: scanned(.2 + .006*pct)) if scanned else None))
        verify = (lambda t: scanned(.8 + .2*t)) if scanned else None
        if _stamp(path) != revision or digest(path, verify) != fingerprint:
            raise ValueError(wave.message("changed"))
        # Cost includes coefficient storage and lazy span metadata.
        cache.put(("wave", key), m, sum(
            (o.coeffs.nbytes if o.is_loaded else 0)+1280 for o in m.orbitals) + 1024*len(m.shells))
    else:
        m = inputs
    if (
        m.symbols != list(symbols)
        or m.coords.shape != xyz.shape
    ):
        raise ValueError(tr("Molden 中的原子顺序或坐标与当前结构不符。"))
    if not m.complete or not m.orbitals or not m.shells:
        raise ValueError(tr("Molden 文件缺少完整的轨道、占据数或基组。"))
    channels = {"a": [], "b": []}
    for orbital in m.orbitals:
        spin = orbital.spin.strip().lower()
        if (
            spin not in ("alpha", "beta")
            or not math.isfinite(orbital.energy)
            or not 0 <= orbital.occupation <= 2.000001
        ):
            raise ValueError(tr("请核对 Molden 轨道占据数和自旋。"))
        channels[spin[0]].append(orbital)
    if channels["b"] and any(o.occupation > 1.000001 for o in m.orbitals):
        raise ValueError(tr("请核对 Molden 轨道占据数和自旋。"))
    electrons = math.fsum(o.occupation for o in m.orbitals)
    if electrons <= 0:
        raise ValueError(tr("请核对 Molden 轨道占据数和自旋。"))
    if progress:
        progress(12, tr("正在核对电子数和有效核电荷…"))
    centers = resolve(path, m, request, xyz, electrons)
    if centers.source != "xtb_step" and not np.allclose(m.coords, xyz, atol=.003, rtol=0):
        raise ValueError(tr("Molden 中的原子顺序或坐标与当前结构不符。"))
    if request.orbitals and not centers.earlier_levels:
        seen = set()
        for ch, number, energy, occupation in request.orbitals:
            seen.add(ch)
            if ch not in channels or not 0 <= number < len(channels[ch]) or not math.isfinite(energy+occupation):
                raise ValueError(wave.message("mismatch"))
            mo = channels[ch][number]
            if abs(mo.energy - energy) > 2.0e-5 or abs(mo.occupation - occupation) > 1.0e-4:
                raise ValueError(wave.message("mismatch"))
        if seen != {c for c, entries in channels.items() if entries}:
            raise ValueError(wave.message("mismatch"))
    if _stamp(path) != revision:
        raise ValueError(wave.message("changed"))
    checkpoint()
    q = sum(centers.charges) - electrons
    if abs(round(q) - q) > .003:
        raise ValueError(tr("核电荷减去电子占据数为 {q:.5f} e，请核对波函数。", q=q))
    if request.net is not None and abs(request.net-q) > .003:
        if not centers.source and q > request.net:
            raise ValueError(tr("净电荷为 {q:+d}，任务记录为 {expected:+d}。使用赝势或 xTB 时，请提供匹配的 OUT 文件。",
                                q=round(q), expected=request.net))
        raise ValueError(tr("净电荷与任务记录不符。"))
    if checked:
        checked()
    basis = inspect_basis(m, centers.xyz / esp.BOHR).require()
    selection = choice_stamp(path)
    field_key = ("model", key, basis.fingerprint, accelerated(), centers.charges,
                 centers.xyz.tobytes(), centers.fingerprint)
    field = cache.get(field_key)
    if field is None:
        # The native representation has already contracted the density matrix
        # into Gaussian products. Retaining a second dense matrix wastes RAM.
        prepare = _phase(progress, 14, 27, tr("正在构建电子密度矩阵…"))
        field = GaussianField(m, centers.xyz/esp.BOHR, centers.charges, progress=prepare)
        if _stamp(path)!=revision or choice_stamp(path) != selection:
            raise ValueError(wave.message("changed"))
        cache.put(field_key, field, field.nbytes)
    return Calculation(str(path), revision, round(q), electrons, field, fingerprint,
                       centers.revision, centers.fingerprint, centers.source, basis.fingerprint, selection)


def _outer_density(data, grid, level, field, symbols):
    """Exclude only sublevel pockets *inside* a reduced nucleus from meshing.

    A valence-only density may rise outwards from near zero at the centre.
    A coarse grid then creates tiny internal shells with singular-looking
    potentials. Require a closed, above-threshold box around that same atom.
    The analytic density, ESP values and exported fields remain untouched.
    """
    from core.elements import lookup

    mesh = data
    count = 0
    shape = np.asarray(data.shape)
    for atom, q, center in zip(symbols, field.charges, field.centers):
        if q >= lookup(atom)["z"]:
            continue
        index = (center*esp.BOHR-grid.origin)/grid.step
        seed = np.rint(index).astype(int)
        if np.any(seed < 1) or np.any(seed >= shape-1) or data[tuple(seed)] >= level:
            continue
        # Require sublevel samples within half a Bohr of the effective centre
        # and at least one complete grid layer of molecular density on all sides.
        r = .5*esp.BOHR/grid.step
        lo = np.ceil(index-r).astype(int)-1
        hi = np.floor(index+r).astype(int)+2
        if np.any(lo < 0) or np.any(hi > shape) or np.any(hi-lo < 3):
            continue
        region = tuple(slice(a, b) for a, b in zip(lo, hi))
        block = data[region]
        if any(block.take([0,-1], axis=k).min() < level for k in range(3)):
            continue
        low = np.argwhere(block < level)
        if np.max(np.linalg.norm(low + lo - index, axis=1)) > r:
            continue
        if mesh is data:
            mesh = data.copy()
        mesh[region][block < level] = 2.*level
        count += 1
    return mesh, count


def build(symbols, xyz, quality, request, *, checked=None, refresh=False, progress=None):
    from .esp_field import stamp

    calc = inspect_input(request.molden, symbols, xyz, request, checked, progress=progress)
    tier = esp.TIERS[quality]
    xyz = calc.field.centers * esp.BOHR
    base = (calc.fingerprint, calc.basis_key, calc.output_digest, accelerated(), tuple(symbols), xyz.tobytes(),
            calc.field.charges.tobytes(), quality)
    for attempt, padding in enumerate((3.3, 5.0, 8.0)):
        grid = make_grid(xyz, padding=padding, min_step=tier["min_step"], max_points=tier["max_points"])
        floor = min(0.0005,request.level)
        grid_key = (base, tuple(grid.origin), grid.step, grid.shape, floor)
        density = cache.get(("rho",grid_key))
        if density is None:
            stages = (27, 37, 39, 41)
            grid_progress = _phase(progress, stages[attempt], stages[attempt+1], tr("正在计算电子密度网格…"))
            density = calc.field.grid(grid.origin/esp.BOHR, grid.step/esp.BOHR,
                                      grid.shape, threshold=floor, progress=grid_progress)
            density.setflags(write=False)
            cache.put(("rho",grid_key),density,density.nbytes)
        if all(np.max(density.take([0, -1], axis=i)) < request.level for i in range(3)):
            break
    level = esp.density_level(density, request.level, automatic=request.auto_level)
    surface_key = ("surface", grid_key, level, request.gpu)
    saved = None if refresh else cache.get(surface_key)
    if saved is None:
        if progress:
            progress(41, tr("正在提取电子密度等值面…"))
        boundary, excluded = _outer_density(density, grid, level, calc.field, symbols)
        result = density_surface(boundary, grid, level, refine=True)
        result["inner_cores"] = excluded
        checkpoint()
        points = result["vertices"] / esp.BOHR
        evaluate = _phase(progress, 43, 95, tr("正在计算表面静电势…"))
        if request.gpu:
            from vendor.orcaview.field_gpu import checked_esp
            values, backend = checked_esp(calc.field, points, adaptive=True, progress=evaluate)
        else:
            values = calc.field.esp(points, progress=evaluate)
            backend = "avx2" if accelerated() else "scalar"
        result["backend"] = backend
        potential(result, values)
        cache.put(surface_key,dict(result), sum(v.nbytes for v in result.values() if isinstance(v,np.ndarray)))
    else:
        result = dict(saved)
    result["scale_cache"] = dict(result.get("scale_cache",{}))
    if progress:
        progress(96, tr("正在核对并着色…"))
    calc.verify()
    result.update(
        role="molden", esp_source="Molden", basis_key=calc.basis_key, selection=calc.selection, request=request, net=calc.net,
        real_density=True, tool_version="", molden_calc=calc, field=None, quantum=None,
        point_charges=None, symbols=list(symbols), coords=xyz.copy(), source=calc.path,
        revisions=(stamp(calc.path),) + ((calc.output,) if calc.output else ()),
        center_source=calc.center_source, nuclei=tuple(calc.field.charges),
        step=grid.step, cube_path=None,
    )
    return result


def fill_grid(result, fill):
    calc = result["molden_calc"]
    calc.verify()
    fill(lambda points, progress: calc.field.esp(points / esp.BOHR, progress=progress), tracked=True)
    calc.verify()
