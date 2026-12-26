"""Real Gaussian functions and analytic overlap in the file's original AO order.

All coordinates here are in bohr. Raw MO and GTO arrays are never rescaled
in place. Each convention describes an entire file, not independent shells.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import hashlib
import os
import threading
from pathlib import Path
import math

import numpy as np

from .cancellation import checkpoint
from .i18n import tr
from .molden_records import BOHR_TO_ANG, MoldenError

BASIS_VERSION = "real-gto-3"
NAMES = {"standard": "Molden", "orca": "ORCA", "psi4": "PSI4 (≤ 1.0)",
         "psi4-cart": "PSI4 (Cartesian)", "psi4-raw": "PSI4 (Cartesian, unnormalized)", "cfour": "CFOUR", "turbomole": "Turbomole"}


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
def _angular(l, spherical, orca=False):
    if l <= 1 or not spherical:
        order = (
            ("",), ("x", "y", "z"), ("xx", "yy", "zz", "xy", "xz", "yz"),
            ("xxx", "yyy", "zzz", "xyy", "xxy", "xxz", "xzz", "yzz", "yyz", "xyz"),
            ("xxxx", "yyyy", "zzzz", "xxxy", "xxxz", "yyyx", "yyyz", "zzzx", "zzzy",
             "xxyy", "xxzz", "yyzz", "xxyz", "yyxz", "zzxy"),
        )
        if l >= len(order):
            raise ValueError(tr("暂不支持 {shell} 壳，请改用 Cube。", shell=str(l)))
        powers = [tuple(label.count(a) for a in "xyz") for label in order[l]]
        return powers, np.diag([1/math.sqrt(math.prod(map(_df, pw))) for pw in powers])
    order = [0] + [sign*m for m in range(1, l+1) for sign in (1, -1)]
    polys = [_solid(l, m) for m in order]
    powers = sorted(set().union(*polys))
    transform = np.array([[poly.get(pw, 0) for pw in powers] for poly in polys])
    if orca and l in (3, 4):
        transform[5:] *= -1  # ORCA's real f and g components with |m| >= 3
    return powers, transform



@lru_cache(maxsize=64)
def angular(l, spherical, convention):
    powers, matrix = _angular(l, spherical, convention == "orca")
    if l >= 2 and not spherical:
        if convention in ("psi4-cart", "psi4-raw"):
            matrix = np.eye(len(powers)) / math.sqrt(_df(l))
        elif convention == "turbomole":
            matrix = matrix * math.sqrt(_df(l))
        elif convention == "cfour":
            matrix = np.eye(len(powers))
    matrix.setflags(write=False)
    return tuple(powers), matrix


def radial(sh, convention):
    c = sh.coeffs
    if convention == "orca":
        return c * math.sqrt(3.) if sh.l == 4 else c
    if convention == "psi4":
        return c * math.sqrt(_df(sh.l)) if sh.l >= 2 else c
    a = sh.exponents
    norm = (2*a/math.pi)**.75 * (4*a)**(.5*sh.l)
    return c * norm


@dataclass(frozen=True)
class Basis:
    convention: str
    shells: tuple
    fingerprint: str
    shell_error: float
    error: float = math.inf
    checked: int = 0


def prepare(wave, name, centers):
    """One radial contraction per shell and one angular matrix per shell type."""
    digest = hashlib.sha256(BASIS_VERSION.encode() + centers.tobytes())
    bound = 0.
    shells = []
    for n, sh in enumerate(wave.shells):
        if n % 128 == 0:
            checkpoint()
        a = sh.exponents
        if not len(a) or a.min() < 1.e-10 or a.max() > 1.e15:
            raise MoldenError(tr("高斯指数超出可计算范围。"))
        c = radial(sh, name)
        # Do this once for each radial contraction. No (nprim x nprim)
        # unbounded temporary even for an unusually long contraction.
        norm = 0.
        for start in range(0, len(a), 128):
            p = a[start:start+128, None] + a
            norm += c[start:start+128] @ ((np.pi/p)**1.5 / (2*p)**sh.l) @ c
        if not math.isfinite(norm) or norm <= 0:
            raise MoldenError(tr("Molden 基函数归一化校验失败。"))
        if name == "psi4-raw" and len(c) > 1:
            # Legacy PSI4 exports unnormalised contractions, including inner
            # columns of general contractions. Apply the same rule file-wide.
            c = c/math.sqrt(norm)
            norm = 1.
        bound = max(bound, abs(norm-1))
        powers, angular_matrix = angular(sh.l, sh.spherical, name)
        digest.update(c.tobytes())
        digest.update(angular_matrix.tobytes())
        c.setflags(write=False)
        shells.append((replace(sh, coeffs=c), powers, angular_matrix))
    return Basis(name, tuple(shells), digest.hexdigest(), bound)


def _groups(basis, centers):
    # Bound both primitive pair and contracted Cartesian blocks.
    buckets = {}
    off = 0
    for sh, powers, transform in basis.shells:
        idx = (sh.l, sh.spherical, len(sh.coeffs))
        buckets.setdefault(idx, []).append((sh, off))
        off += len(transform)
    for (l, spherical, size), entries in sorted(buckets.items()):
        pw, transform = angular(l, spherical, basis.convention)
        chunk = max(1, min(232//size, 280//len(pw)))
        for start in range(0, len(entries), chunk):
            batch = entries[start:start+chunk]
            ids = np.array([off for _, off in batch])[:, None] + np.arange(len(transform))
            xyz = centers[[sh.atom for sh, _ in batch]]
            exps = np.concatenate([sh.exponents for sh, _ in batch])
            coeff = np.concatenate([sh.coeffs for sh, _ in batch])
            yield (ids.ravel(), np.repeat(xyz, size, axis=0), exps, coeff, size, l, pw, transform)


def _axis(delta, a, b, inv, la, lb):
    pa, pb = -delta*b*inv, delta*a*inv
    t = {(0, 0): 1.}
    for i in range(la):
        t[i+1, 0] = pa*t[i, 0] + (i*.5*inv*t[i-1, 0] if i else 0.)
    for j in range(lb):
        for i in range(la+1):
            v = pb*t[i, j]
            if i:
                v += i*.5*inv*t[i-1, j]
            if j:
                v += j*.5*inv*t[i, j-1]
            t[i, j+1] = v
    return t


def _block(left, right):
    _, x, a, c, n, la, lp, u = left
    _, y, b, d, m, lb, rp, v = right
    a = a[:, None]
    inv = 1. / (a + b)
    delta = x[:, None, :] - y
    dist2 = np.einsum("ijk,ijk->ij", delta, delta)
    arg = -a*b*inv*dist2
    if arg.max() < -95.:
        return None
    weight = c[:, None]*d * (np.pi*inv)**1.5 * np.exp(arg)
    axes = [_axis(delta[:, :, k], a, b, inv, la, lb) for k in range(3)]
    cart = np.empty((len(c)//n, len(d)//m, len(lp), len(rp)))
    for i, (ax, ay, az) in enumerate(lp):
        for j, (bx, by, bz) in enumerate(rp):
            t = weight*axes[0][ax, bx]*axes[1][ay, by]*axes[2][az, bz]
            cart[:, :, i, j] = t.reshape(len(c)//n, n, len(d)//m, m).sum(axis=(1, 3))
    block = u @ cart @ v.T
    return block.transpose(0, 2, 1, 3).reshape(len(left[0]), len(right[0]))


def overlap_blocks(basis, centers):
    groups = list(_groups(basis, centers))
    for n, left in enumerate(groups):
        for j in range(n+1):
            checkpoint()
            right = groups[j]
            block = _block(left, right)
            if block is not None:
                yield left[0], right[0], block, n == j


def overlap_matrix(basis, centers):
    """Reference matrix for testing and small files. Large systems use projections."""
    n = sum(len(t) for _, _, t in basis.shells)
    result = np.zeros((n, n))
    for rows, cols, block, same in overlap_blocks(basis, centers):
        result[np.ix_(rows, cols)] = block
        if not same:
            result[np.ix_(cols, rows)] = block.T
    return result


def _samples(wave):
    """Work in separate spin subspaces. Do not populate the lazy render cache."""
    high = np.repeat([sh.l >= 3 for sh in wave.shells],
                     [wave.ncomp(sh.l, sh.spherical) for sh in wave.shells])
    for spin in ("alpha", "beta"):
        orbitals = [o for o in wave.orbitals if o.spin.lower() == spin and math.isfinite(o.energy)]
        if not orbitals:
            continue
        if len(orbitals) <= 320:
            yield np.array([mo.transient_coeffs() for mo in orbitals], dtype=float)
            continue
        occupied = [i for i, mo in enumerate(orbitals) if mo.occupation > 1.e-6]
        pivot = occupied[-1] if occupied else 0
        fixed = {0, len(orbitals)-1, len(orbitals)//2, pivot//2}
        fixed.update(range(max(pivot-2, 0), min(pivot+4, len(orbitals))))
        rows = [orbitals[i].transient_coeffs() for i in sorted(fixed)]
        if high.any():
            # Look beyond HOMO/LUMO for a high-l mixture that can discriminate phases.
            scored = []
            for i in np.linspace(0, len(orbitals)-1, 36, dtype=int):
                checkpoint()
                if i not in fixed:
                    c = orbitals[i].transient_coeffs()
                    scored.append((float(np.linalg.norm(c[high])), c))
            rows.extend(c for _, c in sorted(scored, key=lambda item: -item[0])[:4])
        yield np.asarray(rows, dtype=float)


def overlap_error(basis, centers, samples):
    if not samples:
        return math.inf
    gram = [np.zeros((len(c), len(c))) for c in samples]
    if samples[0].shape[1] <= 480:
        s = overlap_matrix(basis, centers)
        gram = [c @ s @ c.T for c in samples]
    else:
        for i, j, block, same in overlap_blocks(basis, centers):
            for g, c in zip(gram, samples):
                value = (c[:, i] @ block) @ c[:, j].T
                g += value
                if not same:
                    g += value.T
    return max(float(np.max(np.abs(g - np.eye(len(g))))) for g in gram)


@dataclass(frozen=True)
class Decision:
    basis: Basis | None
    choices: tuple = ()
    reason: str = ""

    def require(self):
        if self.basis is None:
            raise MoldenError(tr(self.reason))
        return self.basis


def _equivalent(a, b, samples):
    if a.fingerprint == b.fingerprint:
        return True
    # Two whole-MO sign choices have exactly the same density and nodes.
    # Never infer equivalence on the basis of a sample of a larger list.
    pos = [np.ones(len(c), bool) for c in samples]
    neg = [mask.copy() for mask in pos]
    off = 0
    for (sh, _, u), (other, _, v) in zip(a.shells, b.shells):
        if not np.allclose(sh.coeffs, other.coeffs, rtol=5e-7, atol=1e-14):
            return False
        for c, plus, minus in zip(samples, pos, neg):
            section = c[:, off:off+len(u)]
            plus &= np.max(abs(section @ (u-v)), axis=1) < 1e-11
            minus &= np.max(abs(section @ (u+v)), axis=1) < 1e-11
        off += len(u)
    return all(np.all(plus | minus) for plus, minus in zip(pos, neg))


def candidates(wave, xyz):
    if getattr(wave, "provenance", "") == "fchk":
        yield prepare(wave, "standard", xyz)
        return
    cart = any(not sh.spherical and sh.l >= 2 for sh in wave.shells)
    schemes = ["standard", "orca", "psi4"]
    if cart:
        schemes.extend(("psi4-cart", "cfour", "turbomole"))
        if any(len(sh.coeffs) > 1 for sh in wave.shells):
            schemes.append("psi4-raw")
    seen = set()
    for name in schemes:
        basis = prepare(wave, name, xyz)
        if basis.fingerprint not in seen:
            seen.add(basis.fingerprint)
            yield basis


def _evaluate(wave, xyz):
    if not wave.complete:
        return Decision(None, reason=tr("Molden 文件缺少完整的轨道、占据数或基组。", _lang="zh_CN"))
    possible = sorted(candidates(wave, xyz), key=lambda c: c.shell_error)
    samples = list(_samples(wave))
    checked = sum(len(c) for c in samples)
    # A rounded coefficient C+δC affects both sides of the metric. Bound the
    # first-order term using the observed coefficient magnitude and precision.
    rounding = wave.coefficient_step * max(1., max((np.linalg.norm(c, ord=1, axis=1).max()
                                                     for c in samples), default=1.))
    limit = min(4.e-4, max(2.e-5, rounding*2))
    fits = []
    for candidate in possible:
        checkpoint()
        if candidate.shell_error > max(1.e-3, possible[0].shell_error + 1.e-7):
            break
        error = overlap_error(candidate, xyz, samples)
        if math.isfinite(error) and error <= limit:
            fits.append(replace(candidate, error=error, checked=checked))
    if not fits and wave.coefficient_step >= 1.e-5:
        return Decision(None, reason=tr("Molden 轨道系数精度不足或数据不完整，请重新导出更高精度的文件。", _lang="zh_CN"))
    if not fits:
        return Decision(None, reason=tr("Molden 轨道归一化或正交性校验失败，请核对基组、坐标和系数精度，或使用 Cube。", _lang="zh_CN"))
    fits.sort(key=lambda item: item.error)
    best = fits[0]
    if len(fits) == 1 or (checked == len(wave.orbitals)
                          and all(_equivalent(best, other, samples) for other in fits[1:])):
        return Decision(best)
    return Decision(None, tuple(fits), tr("请选择 Molden 基函数约定。多个约定通过了正交性校验。", _lang="zh_CN"))


def choice_key(wave):
    return BASIS_VERSION + ":" + wave.fingerprint


def preferred(wave):
    from core import settings
    if not wave.fingerprint:
        return ""
    choices = settings.get("molden_conventions", {})
    return choices.get(choice_key(wave), "") if isinstance(choices, dict) else ""


def remember(wave, name):
    from core import settings
    if name not in NAMES or not wave.fingerprint:
        raise MoldenError(tr("Molden 基函数约定无效。"))
    config = dict(settings.get("molden_conventions", {}))
    config[choice_key(wave)] = name
    if not settings.set("molden_conventions", dict(list(config.items())[-128:])):
        raise MoldenError(tr("无法保存基函数约定。"))


def evaluation_coords(wave):
    return wave.coords if wave.evaluation_coords is None else wave.evaluation_coords


@dataclass(frozen=True)
class Choice:
    fingerprint: str
    options: tuple
    revision: tuple
    provenance: str


_registry = {}
_registry_lock = threading.Lock()


def choice_for(path):
    if not path:
        return None
    with _registry_lock:
        info = _registry.get(os.path.normcase(os.path.abspath(path)))
    if info is not None and info.revision:
        from .molden import _revision
        try:
            if _revision(Path(path).stat()) != info.revision:
                return None
        except OSError:
            return None
    return info


def choice_stamp(path):
    info = choice_for(path)
    return (BASIS_VERSION, preferred(info) if info else "")


def record_conversion(wave, origin):
    """Remember only verified content and backend, never account or host details."""
    from core.settings import cache_dir
    if not wave.fingerprint or origin not in ("local", "wsl", "ssh"):
        return
    wave.provenance = origin
    try:
        path = Path(cache_dir("wave", "conventions")) / (wave.fingerprint + ".txt")
        path.write_text(origin, encoding="ascii")
    except OSError:
        pass


def inspect_basis(wave, centers=None):
    xyz = np.ascontiguousarray(evaluation_coords(wave)/BOHR_TO_ANG if centers is None else centers,
                               dtype=np.float64)
    if xyz.shape != (len(wave.atoms), 3) or not np.isfinite(xyz).all():
        raise MoldenError(tr("Molden 文件包含无效数值。"))
    key = (BASIS_VERSION, xyz.tobytes())
    with wave._prepare_lock:
        if key not in wave._prepared:
            try:
                result = _evaluate(wave, xyz)
            except MoldenError as exc:
                result = Decision(None, reason=str(exc))
            wave._prepared[key] = result
        answer = wave._prepared[key]
    if answer.choices:
        if not wave.provenance and wave.fingerprint:
            from core.settings import cache_dir
            try:
                record = Path(cache_dir("wave", "conventions")) / (wave.fingerprint + ".txt")
                wave.provenance = record.read_text(encoding="ascii").strip()
            except (OSError, UnicodeError):
                pass
        if wave.source:
            info = Choice(wave.fingerprint, tuple(b.convention for b in answer.choices),
                          wave.revision, wave.provenance)
            with _registry_lock:
                _registry[os.path.normcase(os.path.abspath(wave.source))] = info
                if len(_registry) > 256:
                    del _registry[next(iter(_registry))]
        name = preferred(wave)
        if not name and wave.provenance in ("local", "ssh", "wsl"):
            name = "orca"
        match = next((item for item in answer.choices if item.convention == name), None)
        if match:
            return Decision(match, answer.choices)
    return answer
