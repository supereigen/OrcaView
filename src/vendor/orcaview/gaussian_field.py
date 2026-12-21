"""Analytic molecular electrostatics. Native coordinates and fields use atomic units."""
from __future__ import annotations

import ctypes as ct
from concurrent.futures import CancelledError
from functools import lru_cache
import math
import weakref
import os

import numpy as np

from core.cancellation import checkpoint
from core.i18n import tr
from .iso_native import _load_dll

_Check = ct.CFUNCTYPE(ct.c_int)
_Tracked = ct.CFUNCTYPE(ct.c_int, ct.c_double)


def _observer(progress):
    # A ctypes callback must never unwind through a native stack frame.
    failures = []
    last = -1.

    @_Tracked
    def track(fraction):
        nonlocal last
        if failures:
            return 1
        try:
            checkpoint()
            if fraction > last and not failures:
                progress(fraction)
                last = fraction
        except Exception as exc:
            failures.append(exc)
        return int(bool(failures))

    def check(ok):
        if failures:
            raise failures[0]
        _check(ok)

    return track, check


@_Check
def _cancel():
    try:
        checkpoint()
    except CancelledError:
        return 1
    return 0


@lru_cache(maxsize=1)
def _library():
    api = _load_dll()
    if not api or not hasattr(api, "ov_field_new"):
        raise ValueError(tr("缺少原生静电势组件，请核对安装文件。"))
    p, i = ct.c_void_p, ct.c_int
    api.ov_field_new.restype = p
    api.ov_field_new.argtypes = [i, p, i, p, p, p, p, p, _Check]
    if hasattr(api,"ov_field_simd"):
        api.ov_field_reference.argtypes = [p]
        api.ov_field_reference.restype = None
        api.ov_field_bytes.argtypes = [p]
        api.ov_field_bytes.restype = ct.c_size_t
        api.ov_field_simd.argtypes = []
        api.ov_field_simd.restype = ct.c_int
    api.ov_field_free.restype = None
    api.ov_field_free.argtypes = [p]
    api.ov_field_grid.argtypes = [p, p, p, ct.c_double, p, _Check]
    if hasattr(api,"ov_field_band"):
        api.ov_field_band.argtypes=[p,p,p,ct.c_double,p,_Check,ct.c_double]
    api.ov_field_esp.argtypes = [p, i, p, p, _Check]
    if hasattr(api, "ov_field_new_progress"):
        api.ov_field_new_progress.restype = p
        api.ov_field_new_progress.argtypes = [*api.ov_field_new.argtypes[:-1], _Tracked]
        api.ov_field_grid_progress.argtypes = [*api.ov_field_grid.argtypes[:-1], _Tracked, ct.c_double]
        api.ov_field_esp_progress.argtypes = [*api.ov_field_esp.argtypes[:-1], _Tracked]
    return api


def accelerated():
    api = _library()
    return (os.environ.get("OV_ESP_SCALAR") != "1" and hasattr(api,"ov_field_simd")
            and bool(api.ov_field_simd()))


def _check(ok):
    checkpoint()
    if not ok:
        raise ValueError(tr("无法分配静电势计算所需的内存，请减小体系或降低网格精度。"))


def _df(l):
    return math.prod(range(1, 2*l+1, 2))


def _solid(l, m):
    """Real solid harmonics without the Condon–Shortley phase, as polynomials."""
    a = abs(m)
    prev = {}
    cur = {}
    for j in range(a+1):
        z = 1j**j * math.comb(a, j) * _df(a)
        cur[a-j, j, 0] = z.imag if m < 0 else z.real
    for k in range(a+1, l+1):
        nxt = {}
        for (x, y, z), v in cur.items():
            nxt[x, y, z+1] = (2*k-1) * v / (k-a)
        for powers, v in prev.items():
            for axis in range(3):
                key = tuple(e + 2*(axis == d) for d, e in enumerate(powers))
                nxt[key] = nxt.get(key, 0) - (k+a-1) * v / (k-a)
        prev, cur = cur, nxt
    norm = math.sqrt((2 if a else 1)*math.factorial(l-a)/math.factorial(l+a)/_df(l))
    return {k: v * norm for k, v in cur.items() if v}


@lru_cache(maxsize=16)
def _angular(l, spherical, orca):
    if l <= 1 or not spherical:
        order = (
            ("",), ("x", "y", "z"), ("xx", "yy", "zz", "xy", "xz", "yz"),
            ("xxx", "yyy", "zzz", "xyy", "xxy", "xxz", "xzz", "yzz", "yyz", "xyz"),
        )
        if l >= len(order):
            raise ValueError(tr("暂不支持 {shell} 壳，请改用 Cube。", shell="15G"))
        powers = [tuple(label.count(a) for a in "xyz") for label in order[l]]
        return powers, np.diag([1/math.sqrt(math.prod(map(_df, pw))) for pw in powers])
    order = [0] + [sign*m for m in range(1, l+1) for sign in (1, -1)]
    polys = [_solid(l, m) for m in order]
    powers = sorted(set().union(*polys))
    transform = np.array([[poly.get(pw, 0) for pw in powers] for poly in polys])
    if orca:
        transform[5:] *= -1  # ORCA's real f and g components with |m| >= 3
    return powers, transform


def _contract(wave, progress=None):
    orca = "orca" in wave.title.casefold()
    shells, prim, powers, blocks = [], [], [], []
    off = 0
    for sh in wave.shells:
        checkpoint()
        if not 0 <= sh.atom < len(wave.atoms) or not 0 <= sh.l <= 4:
            raise ValueError(tr("基组壳数据不完整。"))
        pw, angular = _angular(sh.l, sh.spherical, orca)
        coeff, exps = sh.coeffs, sh.exponents
        if (not len(exps) or len(exps) != len(coeff) or not np.isfinite(coeff).all()
                or not np.isfinite(exps).all() or exps.min() < 1e-10 or exps.max() > 1e15):
            raise ValueError(tr("基组壳数据不完整。"))
        if orca and sh.l == 4:
            # orca_2mkl uses the x²yz primitive normalization in the g shell.
            coeff = coeff * math.sqrt(3.)
        elif not orca:
            coeff = coeff * (2*exps/math.pi)**0.75 * (4*exps)**(sh.l/2)
        shells.append((sh.atom, sh.l, len(powers), len(pw), len(prim), len(exps)))
        blocks.append((off, len(powers), angular))
        powers.extend(pw)
        prim.extend(zip(exps, coeff))
        off += len(angular)
    occupied = [o for o in wave.orbitals if o.occupation > 0]
    if not occupied or not powers or off != wave.nbf or len(powers) > 12000:
        raise ValueError(tr("请核对基组大小与轨道占据数。"))
    # Decontract the angular basis once, not per sample. Use bounded batches
    # when reading a large unrestricted file with lazy MO coefficient spans.
    count = len(powers)
    density = np.zeros((count, count))
    for start in range(0, len(occupied), 192):
        batch = occupied[start:start+192]
        occ = np.array([o.occupation for o in batch])
        raw = np.vstack([o.transient_coeffs() for o in batch])
        cart = np.empty((len(batch), count))
        for i, j, a in blocks:
            cart[:, j:j+a.shape[1]] = raw[:, i:i+len(a)] @ a
        checkpoint()
        cart *= np.sqrt(occ)[:, None]
        for i in range(0, count, 512):
            checkpoint()
            density[i:i+512] += cart[:, i:i+512].T @ cart
        if progress:
            progress(.58 * (start + len(batch)) / len(occupied))
    if not np.isfinite(density).all():
        raise ValueError(tr("轨道系数数目与基函数不匹配"))
    return (np.asarray(shells, dtype=np.int32), density,
            np.asarray(prim, dtype=np.float64), np.asarray(powers, dtype=np.int32))


class GaussianField:
    def __init__(self, wave, centers, charges, *, progress=None):
        self.api = _library()
        self.centers = np.ascontiguousarray(centers, dtype="d")
        self.charges = np.ascontiguousarray(charges, dtype="d")
        if (self.centers.shape != (len(wave.atoms), 3) or self.charges.shape != (len(wave.atoms),)
                or not np.isfinite(self.centers).all() or not np.isfinite(self.charges).all()):
            raise ValueError(tr("无法核对 Molden 电子数或净电荷。"))
        shells, d, prim, powers = _contract(wave, progress)
        total = ct.c_double()
        create, track, check = self.api.ov_field_new, _cancel, _check
        if progress and hasattr(self.api, "ov_field_new_progress"):
            create = self.api.ov_field_new_progress
            track, check = _observer(lambda fraction: progress(.58 + .42*fraction))
        self.ptr = create(len(shells), shells.ctypes.data, len(d), d.ctypes.data,
                          self.centers.ctypes.data, prim.ctypes.data, powers.ctypes.data,
                          ct.byref(total), track)
        if self.ptr:
            self.close = weakref.finalize(self, self.api.ov_field_free, self.ptr)
        check(self.ptr)
        if progress:
            progress(1.)
        self.nbytes = 1 << 30
        if hasattr(self.api,"ov_field_bytes"):
            self.nbytes = self.api.ov_field_bytes(self.ptr) + self.charges.nbytes + self.centers.nbytes
            if not accelerated():
                self.api.ov_field_reference(self.ptr)
        self.integral = total.value
        expected = math.fsum(o.occupation for o in wave.orbitals)
        if not math.isfinite(total.value) or abs(total.value - expected) > max(2e-5, 2e-7*expected):
            self.close()
            raise ValueError(tr("积分电子数与占据数不符，请核对 Molden 基函数约定。"))

    def grid(self, origin, step, shape, *, threshold=0., progress=None):
        origin = np.ascontiguousarray(origin, dtype="d")
        dims = np.ascontiguousarray(shape, dtype="i")
        if (not self.close.alive or dims.shape != (3,) or origin.shape != (3,) or not 0 < step < 1.e5
                or min(dims) < 2 or max(dims) > 100000 or math.prod(map(int,dims)) > 100_000_000):
            raise ValueError(tr("电子密度网格无效。"))
        out = np.zeros(tuple(dims), dtype="d")
        args=(self.ptr, dims.ctypes.data, origin.ctypes.data, step, out.ctypes.data, _cancel)
        if progress and hasattr(self.api, "ov_field_grid_progress"):
            track, check = _observer(progress)
            check(self.api.ov_field_grid_progress(*args[:-1], track, threshold if accelerated() else 0.))
        elif threshold>0 and hasattr(self.api,"ov_field_band") and accelerated():
            _check(self.api.ov_field_band(*args,threshold))
        else:
            _check(self.api.ov_field_grid(*args))
        if not np.isfinite(out).all() or out.min() < -1e-7:
            raise ValueError(tr("电子密度网格无效。"))
        if progress:
            progress(1.)
        return out.astype("f4")

    def nuclear(self, points):
        """Electrostatic potential at absolute coordinates in bohr."""
        pts = np.ascontiguousarray(points, dtype="d")
        if (not self.close.alive or pts.ndim != 2 or pts.shape[1] != 3
                or not np.isfinite(pts).all() or len(pts) > 100_000_000):
            raise ValueError(tr("电势为空或含无效值。"))
        out = np.empty(len(pts))
        batch = max(1, 200000 // len(self.centers))
        for i in range(0, len(pts), batch):
            checkpoint()
            r = pts[i:i+batch, None, :] - self.centers[None,:,:]
            r2 = np.einsum("ijk,ijk->ij", r, r)
            if np.any(r2 < 1.e-24):
                raise ValueError(tr("采样点与原子核重合，静电势无定义。"))
            out[i:i+batch] = (1/np.sqrt(r2)) @ self.charges
        return out

    def esp(self, points, *, progress=None):
        pts = np.ascontiguousarray(points, dtype="d")
        out = self.nuclear(pts)
        if progress and hasattr(self.api, "ov_field_esp_progress"):
            track, check = _observer(progress)
            check(self.api.ov_field_esp_progress(self.ptr, len(pts), pts.ctypes.data, out.ctypes.data, track))
        else:
            _check(self.api.ov_field_esp(self.ptr, len(pts), pts.ctypes.data, out.ctypes.data, _cancel))
        if progress:
            progress(1.)
        if not np.isfinite(out).all():
            raise ValueError(tr("电势为空或含无效值。"))
        return out
