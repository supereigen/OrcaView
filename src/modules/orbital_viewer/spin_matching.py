"""Compare real alpha and beta orbitals without modifying either canonical set."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from itertools import groupby
from math import isfinite
from threading import Lock

import numpy as np

from core.cancellation import checkpoint

# Confidence cutoffs for annotating canonical orbitals, not definitions of spin.
_MIN_PAIR_OVERLAP = .90
_MIN_UNPAIRED_WEIGHT = .90
_MAX_WORK_BYTES = 256 * 1024**2
_SOLVE_LOCK = Lock()


@dataclass(frozen=True)
class SpinMatch:
    # All keys refer to original, unique wavefunction indices, never table rows.
    partners: dict[int, tuple[int, float]]
    unpaired: dict[int, float]
    # An empty opposite-spin partner is evidence, never a second occupied MO.
    virtual: dict[int, tuple[int, float]] = field(default_factory=dict)
    weights: dict[int, float] = field(default_factory=dict)
    ambiguous: frozenset[int] = frozenset()
    uco: tuple = field(default_factory=tuple, compare=False, repr=False)

    signature: str = ""

    @property
    def dimension(self):
        return round(sum((self.weights or self.unpaired).values()))

    def unique(self, confirm):
        weights=self.weights or self.unpaired
        ordered=sorted(weights.values(),reverse=True)
        rank=self.dimension
        # A tie across the subspace boundary cannot be resolved by MO number.
        cutoff=ordered[rank] if rank<len(ordered) else 0.0
        return {i for i,w in weights.items() if i not in self.ambiguous and
                w+1.e-12>=confirm and w>max(.5,cutoff)+1.e-7}

    def assignments(self, confirm=.9, candidate=.7):
        if not 0 < candidate < confirm <= 1:
            raise ValueError("Invalid SOMO thresholds")
        result, possible = self.unique(confirm), set()
        for idx, w in (self.weights or self.unpaired).items():
            if idx in self.ambiguous:
                continue
            if idx not in result and w+1.e-12>=candidate:
                possible.add(idx)
        return result, possible


def _matrix(orbitals):
    n = len(orbitals)
    coeffs = np.empty((n, n), dtype=np.float64, order="F")
    for j, orbital in enumerate(orbitals):
        checkpoint()
        col = orbital.transient_coeffs()
        if col.shape != (n,) or not np.isfinite(col).all():
            return None
        coeffs[:, j] = col
    return coeffs


def _cross_overlap(alpha, beta):
    """Cαᵀ S Cβ = solve(Cα, Cβ) for complete S-orthonormal column bases.

    The common AO transformations used for Molden export cancel. Never take a
    Euclidean dot product of AO coefficients or invert a truncated MO basis.
    """
    a = _matrix(alpha)
    if a is None:
        return None
    b = _matrix(beta)
    if b is None:
        return None
    checkpoint()
    overlap = np.linalg.solve(a, b)
    del a, b
    checkpoint()
    if not np.isfinite(overlap).all():
        return None
    gram = overlap.T @ overlap
    gram.flat[::len(alpha) + 1] -= 1.
    if np.max(np.abs(gram)) > 1.e-3:
        return None
    return overlap


def _classify(alpha, beta, overlap) -> SpinMatch:
    """Conservative canonical labels from the occupied corresponding-orbital subspaces."""
    aocc = [i for i, o in enumerate(alpha) if o.occupation > .5]
    bocc = [i for i, o in enumerate(beta) if o.occupation > .5]
    weights, virtual, ambiguous = {}, {}, set()
    block = overlap[np.ix_(aocc,bocc)]
    u, singular, vt = np.linalg.svd(block, full_matrices=True)
    if len(aocc) != len(bocc):
        majority, indices, left, cross, opposite = alpha, aocc, u, overlap, beta
        if len(bocc)>len(aocc):
            majority, indices, left, cross, opposite = beta, bocc, vt.T, overlap.T, alpha
        shares = np.sum(left[:, len(singular):]**2,axis=1)
        for i, weight in zip(indices,shares):
            idx = majority[i].index
            weights[idx] = min(1.,float(weight))
            # A small paired singular value indicates additional spin coupling.
            # An occupied degeneracy across subspaces permits arbitrary rotations.
            if ((len(singular) and singular[-1] < .85) or
                any(k!=i and abs(majority[i].energy-majority[k].energy)<=1.e-8 and
                    (min(weight,other)<1.-1.e-7 and max(weight,other)>1.e-7)
                    for k,other in zip(indices,shares))):
                ambiguous.add(idx)
            if weight>=.01:
                j=int(np.argmax(abs(cross[i])))
                strength=float(abs(cross[i,j]))
                if (opposite[j].occupation<=1.e-6 and strength>=_MIN_PAIR_OVERLAP
                        and int(np.argmax(abs(cross[:,j])))==i):
                    virtual[idx]=(opposite[j].index,strength)
    eligible=SpinMatch({}, {}, weights=weights,ambiguous=frozenset(ambiguous)).unique(_MIN_UNPAIRED_WEIGHT)
    unpaired={i:weights[i] for i in eligible}
    # UCOs rotate only occupied columns; singular values (not energies) label pairs.
    transformed = []
    for group, indices, rotation in ((alpha,aocc,u),(beta,bocc,vt.T)):
        checkpoint()
        if not indices:
            transformed.append(np.empty((len(alpha),0)))
            continue
        coeff = np.column_stack([group[i].transient_coeffs() for i in indices])
        rotated = np.asfortranarray(coeff @ rotation)
        rotated.flags.writeable=False
        transformed.append(rotated)
    checkpoint()
    partners = {}
    magnitude = np.abs(overlap)
    best_a = magnitude.argmax(axis=0)
    for i, j in enumerate(magnitude.argmax(axis=1)):
        strength = float(magnitude[i, j])
        a, b = alpha[i], beta[j]
        if (best_a[j] != i or strength < _MIN_PAIR_OVERLAP
                or abs(a.occupation - b.occupation) > 1.e-6):
            continue
        partners[a.index] = (b.index, strength)
        partners[b.index] = (a.index, strength)
    from hashlib import sha256
    signature=sha256()
    for c in transformed:
        signature.update(c.T.tobytes())
    return SpinMatch(partners, unpaired, virtual, weights, frozenset(ambiguous),
                     (*transformed,singular),signature.hexdigest()[:20])


def match_wavefunction(molden) -> SpinMatch | None:
    """Return None for incomplete, fractional, singular or oversized inputs."""
    n = molden.nbf
    if n <= 0 or len(molden.orbitals) != 2 * n or 64 * n * n > _MAX_WORK_BYTES:
        return None
    alpha, beta = [], []
    for orb in molden.orbitals:
        if (not isfinite(orb.occupation) or not isfinite(orb.energy)
                or min(abs(orb.occupation), abs(orb.occupation - 1.)) > 1.e-6):
            return None
        name = orb.spin.strip().lower()
        if name not in ("alpha", "beta"):
            return None
        (beta if name == "beta" else alpha).append(orb)
    if (len(alpha) != n or len(beta) != n or not getattr(molden, "complete", True)
            or len({o.index for o in molden.orbitals}) != 2*n):
        return None
    # Bound peak memory across document tabs. Waiting jobs are cancellable.
    while not _SOLVE_LOCK.acquire(timeout=.1):
        checkpoint()
    try:
        overlap = _cross_overlap(alpha, beta)
        return None if overlap is None else _classify(alpha, beta, overlap)
    except (np.linalg.LinAlgError, OSError, ValueError, MemoryError):
        return None
    finally:
        _SOLVE_LOCK.release()


def _candidates(a, b, tol, match):
    """Candidate display pairs in increasing (alpha, beta) energy order."""
    energies = [e.energy_ev for e in b]
    beta_pos = {e.index: j for j, e in enumerate(b)}
    for i, left in enumerate(a):
        if match is not None:
            partner = match.partners.get(left.index)
            if partner is not None and partner[0] in beta_pos:
                yield i, beta_pos[partner[0]], partner[1]
            continue
        energy = left.energy_ev
        lo = bisect_left(energies, energy - tol)
        hi = bisect_right(energies, energy + tol, lo)
        # Avoid a quadratic block for thousands of identical printed energies.
        if hi - lo > 32:
            mid = bisect_left(energies, energy, lo, hi)
            around = max(lo, min(i, hi - 1))
            choices = sorted({mid - 1, mid, around - 1, around, around + 1})
        else:
            choices = range(lo, hi)
        for j in choices:
            if not lo <= j < hi or abs(left.occupation - b[j].occupation) > 1.e-6:
                continue
            # An exact match outweighs a pair of merely nearby levels.
            yield i, j, 1. / (1. + 4. * abs(energy - energies[j]) / tol)


def aligned_rows(alpha, beta, *, tol_ev=.01, match=None):
    """Maximum-weight noncrossing pairs. Retain unmatched levels as separate rows.

    A prefix maximum tree keeps work proportional to the number of candidate
    pairs times log(n), without allocating a dense table on the GUI thread.
    """
    def sort_key(e):
        return e.energy_eh, e.label_no, e.index

    a, b = sorted(alpha, key=sort_key), sorted(beta, key=sort_key)
    best = [(0., -1)] * (len(b) + 1)
    links = []

    def prefix(end):
        value = (0., -1)
        while end:
            if best[end][0] > value[0]:
                value = best[end]
            end -= end & -end
        return value

    # Descending j within one i prevents matching a single alpha twice.
    candidates = _candidates(a, b, max(1.e-9, tol_ev), match)
    for _, group in groupby(candidates, key=lambda edge: edge[0]):
        for i, j, weight in reversed(list(group)):
            prev, parent = prefix(j)
            score = prev + weight
            links.append((i, j, parent))
            k = j + 1
            while k <= len(b):
                if score > best[k][0]:
                    best[k] = (score, len(links) - 1)
                k += k & -k

    rows = []
    i, j = len(a), len(b)
    _, tail = prefix(j)
    while i or j:
        ai, bj, parent = links[tail] if tail >= 0 else (-1, -1, -1)
        if i == ai + 1 and j == bj + 1:
            rows.append((a[ai], b[bj]))
            i, j, tail = ai, bj, parent
        elif i > ai + 1 and (j == bj + 1 or a[i-1].energy_eh >= b[j-1].energy_eh):
            i -= 1
            rows.append((a[i], None))
        else:
            j -= 1
            rows.append((None, b[j]))
    return rows


def possible_somos(rows, excess):
    """Energy-only clue for isolated holes bracketed by two close pairs on each side.

    A candidate is never used as a confirmed assignment or a SOMO jump target.
    """
    if not excess or abs(excess - round(excess)) > 1.e-6:
        return set()
    side = 0 if excess > 0 else 1
    occupied = [(a, b) for a, b in rows if (a or b).occupation > .5]
    for column in (0, 1):
        labels = [row[column].label_no for row in occupied if row[column] is not None]
        if sorted(labels) != list(range(1, len(labels) + 1)):
            return set()

    def close(pair):
        a, b = pair
        return a and b and abs(a.energy_ev - b.energy_ev) < .001

    found = set()
    for i in range(2, len(occupied) - 2):
        row = occupied[i]
        if row[side] is None or row[1-side] is not None:
            continue
        if not all(close(occupied[i + k]) for k in (-2, -1, 1, 2)):
            continue
        # A degeneracy can leave one row empty without singling out any MO.
        if all(abs(occupied[i+k][1-side].energy_ev - row[side].energy_ev) > .01 for k in (-1, 1)):
            found.add(row[side].index)
    return found if len(found) == abs(round(excess)) else set()
