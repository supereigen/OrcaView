"""Conservative IR assignments from first-order internal-coordinate changes.

A matching score is deliberately not a probability or a potential-energy
distribution. Angles and distances are redundant and no Hessian is assumed.
All distances are in angstrom and all frequencies in inverse centimetres.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
import math

import numpy as np

from core.cancellation import checkpoint
from core.elements import atomic_mass
from vendor.orcaview.molecule import guess_bonds_fast


# Broad windows for calculated harmonic frequencies, not experimental cutoffs.
# A distance test is only a candidate filter. A strong projected motion and
# a compatible frequency are both required before any label is displayed.
_STRETCH = {
    "O–H": (2800, 4000), "N–H": (2800, 3900), "C–H": (2600, 3550),
    "S–H": (2200, 2870), "P–H": (2000, 2650), "Si–H": (1850, 2470),
    "C=O": (1480, 2000), "C≡N": (2040, 2490), "C≡C": (1950, 2430),
    "C=C": (1450, 1850), "C=N": (1450, 1850), "N=O": (1380, 2030),
    "C–O": (860, 1390), "C–N": (880, 1440), "C–S": (500, 910),
    "C–F": (900, 1490), "C–Cl": (480, 930), "C–Br": (420, 760),
    "P=O": (1020, 1430), "S=O": (890, 1500), "Si–O": (850, 1280),
    "O=C=O": (1150, 2600), "NO₂": (1150, 1830), "COO": (1180, 1800),
    "S–S": (370, 620), "C–C": (1320, 1740), "single_cc": (750, 1300),
}
_BEND = {
    "H–O–H": (1300, 1940), "H–N–H": (850, 1880), "H–C–H": (1050, 1690),
    "C–O–H": (900, 1580), "C–N–H": (950, 1740), "O=C=O": (430, 910),
    "O–N–O": (500, 990), "O–C–O": (430, 940),
    "in_plane_ch": (940, 1350), "out_of_plane_ch": (600, 1050),
}


@dataclass(frozen=True)
class Evidence:
    group: str
    notation: str
    atoms: tuple[str, ...]
    dominance: float
    quality: float
    bend: bool = False

    def confidence(self, wavenumber: float) -> int:
        """Dimensionless 0–100 match, not a statistically calibrated estimate."""
        low, high = (_BEND if self.bend else _STRETCH)[self.group]
        if not math.isfinite(wavenumber) or wavenumber <= 0:
            return 0
        distance = max(0., (low-wavenumber)/low, (wavenumber-high)/high)
        # Taper the edges to accommodate different harmonic methods and scaling.
        agreement = max(0., 1. - distance/.23)
        return round(100 * min(.99, self.quality * agreement))


def _stretch_group(a, b, length, neighbors, symbols):
    sa, sb = symbols[a], symbols[b]
    if sa == "H":
        a, b, sa, sb = b, a, sb, sa
    if sb == "H":
        if len(neighbors[b]) != 1:
            return None
        bounds = {"C": (.89, 1.21), "O": (.80, 1.16), "N": (.82, 1.19),
                  "S": (1.18, 1.48), "P": (1.24, 1.59), "Si": (1.29, 1.66)}
        if sa in bounds and bounds[sa][0] <= length <= bounds[sa][1]:
            return sa+"–H"
        return None
    pair = tuple(sorted((sa, sb)))
    if pair == ("C", "O"):
        oxygen = a if sa == "O" else b
        if 1.09 <= length <= 1.265 and len(neighbors[oxygen]) == 1:
            return "C=O"
        if 1.315 <= length <= 1.56:
            return "C–O"
    elif pair == ("C", "N"):
        nitrogen = a if sa == "N" else b
        if 1.06 <= length <= 1.205 and len(neighbors[nitrogen]) == 1:
            return "C≡N"
        if 1.23 <= length <= 1.31:
            return "C=N"
        if 1.38 <= length <= 1.58:
            return "C–N"
    elif pair == ("C", "C"):
        if 1.12 <= length <= 1.245:
            return "C≡C"
        if 1.28 <= length <= 1.37:
            return "C=C"
        if 1.37 < length <= 1.45 and len(neighbors[a]) == len(neighbors[b]) == 3:
            return "C–C"
        if 1.45 < length <= 1.62 and max(len(neighbors[a]),len(neighbors[b])) <= 4:
            return "single_cc"
    else:
        rule = {
            ("C","F"): ("C–F",1.20,1.53), ("C","Cl"): ("C–Cl",1.55,1.99),
            ("Br","C"): ("C–Br",1.73,2.13), ("C","S"): ("C–S",1.68,1.98),
            ("O","S"): ("S=O",1.31,1.54), ("O","P"): ("P=O",1.32,1.55),
            ("N","O"): ("N=O",1.08,1.255), ("O","Si"): ("Si–O",1.48,1.78),
            ("S","S"): ("S–S",1.87,2.22),
        }.get(pair)
        if rule and rule[1] <= length <= rule[2]:
            return rule[0]
    return None


def _topology(symbols, xyz):
    neighbors = [[] for _ in symbols]
    bonds = guess_bonds_fast(list(symbols), xyz, tol=.25)
    distances = {}
    for i, j in bonds:
        neighbors[i].append(j)
        neighbors[j].append(i)
        distances[i,j] = distances[j,i] = float(np.linalg.norm(xyz[i]-xyz[j]))
    # Equivalent terminal oxygens: distinguish CO2 from a carboxylate. Do not
    # assign a specific double bond to an arbitrary end of a delocalized group.
    paired = {}
    for center, links in enumerate(neighbors):
        if symbols[center] not in ("C", "N"):
            continue
        terminal = [j for j in links if symbols[j] == "O" and len(neighbors[j]) == 1
                    and 1.07 <= distances[center,j] <= 1.33]
        if len(terminal) == 2 and abs(distances[center,terminal[0]]-distances[center,terminal[1]]) < .055:
            group = ("NO₂" if symbols[center] == "N" else
                     "O=C=O" if len(links) == 2 else "COO")
            for j in terminal:
                paired[tuple(sorted((center,j)))] = group
    groups = []
    for a,b in bonds:
        group = paired.get(tuple(sorted((a,b)))) or _stretch_group(a,b,distances[a,b],neighbors,symbols)
        groups.append(group)
    # At a planar trigonal C bearing one H, the ordinary angle derivatives
    # vanish for an out-of-plane motion. Measure the displacement of H
    # relative to the moving plane of the three heavy atoms instead.
    planes = {}
    for c, links in enumerate(neighbors):
        if symbols[c] != "C" or len(links) != 3:
            continue
        hydrogens = [a for a in links if symbols[a] == "H"]
        heavy = [a for a in links if symbols[a] in ("C", "N", "O")]
        if len(hydrogens) != 1 or len(heavy) != 2:
            continue
        h = hydrogens[0]
        if len(neighbors[h]) != 1 or not .9 <= distances[c,h] <= 1.18:
            continue
        if not all(1.23 <= distances[c,a] <= 1.48 for a in heavy):
            continue
        a,b = heavy
        p, q, v = xyz[[a,b,h]]-xyz[c]
        n = np.cross(p,q)
        area = np.linalg.norm(n)
        if area < .8 or abs(n @ v) > .10*area:
            continue
        n /= area
        alpha = float(np.cross(v,q) @ n)/area
        beta = float(np.cross(p,v) @ n)/area
        if max(alpha,beta) >= 0:
            continue
        planes[c] = ((h,c,a,b), n, [1.,alpha+beta-1.,-alpha,-beta])
    angles = []
    for center, links in enumerate(neighbors):
        # Avoid the combinatorial explosion of spurious angles around a metal.
        if not 2 <= len(links) <= 5:
            continue
        for a,b in combinations(links, 2):
            angles.append((a,center,b))
            ends = sorted((symbols[a], symbols[b]))
            name = "–".join((ends[0], symbols[center], ends[1]))
            if name == "O–C–O" and paired.get(tuple(sorted((center,a)))) == "O=C=O":
                name = "O=C=O"
            if center in planes and "H" in ends:
                name = "in_plane_ch"
            groups.append(name if name in _BEND else None)
    groups.extend(["out_of_plane_ch"]*len(planes))
    return bonds, angles, list(planes.values()), groups


def _dot(u, v):
    return np.einsum("ij,ij->i", u, v)


class _Projector:
    """Share the geometry and sparse stretch / bend factors across every mode."""

    def __init__(self, symbols, xyz, masses=None):
        self.symbols = symbols
        bonds, angles, planes, names = _topology(symbols, xyz)
        self.sites = bonds + angles + [p[0] for p in planes]
        self.n_bonds = len(bonds)
        self.mass = np.asarray(masses if masses is not None else [atomic_mass(s) for s in symbols], dtype=float)
        inv = 1. / self.mass
        self.plane_atoms = np.array([p[0] for p in planes], dtype=int).reshape(-1,4)
        self.plane_normal = np.array([p[1] for p in planes]).reshape(-1,3)
        self.plane_weight = np.array([p[2] for p in planes]).reshape(-1,4)
        self.plane_factor = 1./_dot(self.plane_weight**2, inv[self.plane_atoms])
        self.a, self.b = np.asarray(bonds, dtype=int).reshape(-1,2).T
        delta = xyz[self.b]-xyz[self.a]
        self.unit = delta / np.linalg.norm(delta, axis=1)[:, None]
        # Normalize each internal-coordinate gradient with its own diagonal
        # element of B M^-1 B^T. Keep the ORCA displacement in Cartesian units.
        self.stretch_factor = 1./(inv[self.a]+inv[self.b])
        self.i, self.j, self.k = np.asarray(angles, dtype=int).reshape(-1,3).T
        left, right = xyz[self.i]-xyz[self.j], xyz[self.k]-xyz[self.j]
        self.r = np.linalg.norm(left, axis=1)
        self.s = np.linalg.norm(right, axis=1)
        self.u, self.v = left/self.r[:,None], right/self.s[:,None]
        self.sine = np.sqrt(np.clip(1.-_dot(self.u,self.v)**2, 0., 1.))
        self.linear = self.sine < 1.e-3
        self.bend_factor = 1./((inv[self.i]+inv[self.j])/self.r**2
                                + (inv[self.k]+inv[self.j])/self.s**2
                                - 2*_dot(self.u,self.v)*inv[self.j]/(self.r*self.s))
        # Group coupled changes of the same type, but keep every unsupported
        # coordinate in the denominator to avoid false certainty for mixed modes.
        groups = defaultdict(list)
        for index, name in enumerate(names):
            if name:
                # CO2 bending and stretching have the same fragment name but different windows.
                groups[name,index>=self.n_bonds].append(index)
        self.group_keys = list(groups)
        self.group_ids = np.full(len(names), len(groups), dtype=int)
        for code, name in enumerate(self.group_keys):
            self.group_ids[groups[name]] = code

    def project(self, motion):
        if not self.group_keys:
            return None
        if motion.shape != (len(self.symbols),3) or not np.isfinite(motion).all():
            return None
        norm = float(np.max(np.abs(motion)))
        if norm < 1.e-10:
            return None
        d = motion/norm
        stretch = _dot(d[self.b]-d[self.a], self.unit)
        # dθ from the derivative of the dot product of two unit bond
        # vectors. At 180° use the change in their vector sum instead.
        da, db = d[self.i]-d[self.j], d[self.k]-d[self.j]
        du = (da - self.u*_dot(da,self.u)[:,None])/self.r[:,None]
        dv = (db - self.v*_dot(db,self.v)[:,None])/self.s[:,None]
        bend = -(_dot(du,self.v)+_dot(dv,self.u))/np.maximum(self.sine,1.e-3)
        if self.linear.any():
            sl = self.linear
            side = np.sign(_dot(self.u[sl],self.v[sl]))
            bend[sl] = np.linalg.norm(du[sl]-side[:,None]*dv[sl],axis=1)
        oop = _dot(self.plane_normal, np.einsum("ij,ijk->ik", self.plane_weight, d[self.plane_atoms]))
        weight = np.concatenate((stretch**2*self.stretch_factor, bend**2*self.bend_factor,
                                 oop**2 * self.plane_factor))
        motion_size = float(self.mass @ _dot(d,d))
        total = float(weight.sum())
        if total < .16*motion_size:
            return None
        parts = np.bincount(self.group_ids, weights=weight, minlength=len(self.group_keys)+1)
        idx = int(np.argmax(parts[:-1]))
        share = float(parts[idx])/total
        parts[idx] = 0.
        group,is_angle = self.group_keys[idx]
        rows = np.flatnonzero(self.group_ids == idx)
        # Redundant angles at a moving centre can account for a substantial
        # combined share even when one bond follows almost the entire mode.
        # A single normalized squared projection is bounded by one. Their
        # sum is not. Only a well-isolated direction may relax the group test.
        primary = float(weight[rows].max())/motion_size
        competitor = float(np.max(weight[self.group_ids != idx], initial=0.))/motion_size
        isolated = primary >= .70 and primary-competitor >= .25
        if not isolated and (share<.45 or share - float(np.max(parts))/total < .10):
            return None
        strong = rows[weight[rows] >= .10*float(weight[rows].max())]
        coords = [self.sites[j] for j in strong]
        sites = sorted({atom for site in coords for atom in site})
        prefix = "δ" if is_angle else "ν"
        if not is_angle and len(strong) in (2, 3) and group in ("C–H", "N–H", "O–H", "O=C=O", "NO₂", "COO"):
            # Only resolve the phase when the moving bonds share a centre.
            # Flipping the arbitrary overall sign of a mode changes nothing.
            common = set.intersection(*(set(site) for site in coords))
            if len(common) == 1:
                changes = stretch[strong]
                if abs(float(changes.sum())) < .30*np.sum(abs(changes)):
                    prefix = "νₐₛ"
                elif np.min(abs(changes)) > .65*np.max(abs(changes)) and np.all(changes*changes[0] > 0):
                    center = next(iter(common))
                    if sum(center in self.sites[j] for j in rows) == len(strong):
                        prefix = "νₛ"
        if group == "out_of_plane_ch":
            prefix = "γ"
        label = "C–H" if group in ("in_plane_ch","out_of_plane_ch") else group
        if group=="single_cc":
            label="C–C"
        atoms = tuple(self.symbols[i]+str(i+1) for i in sites)
        # Penalize weak projections and withhold ambiguous assignments.
        coverage = min(1., total / (.60*motion_size))
        quality = math.sqrt(share) * math.sqrt(coverage)
        if isolated:
            quality = max(quality, .70*math.sqrt(min(primary,1.))+.30*math.sqrt(share))
        return Evidence(group, f"{prefix}({label})", atoms, share, quality, is_angle)


def analyze(geometry, modes, rows):
    """Return evidence in peak source order. Never join modes by row position."""
    result = [None] * len(rows)
    if not geometry or not modes or not rows:
        return result
    try:
        xyz = np.array([[a[k] for k in "xyz"] for a in geometry], dtype=float)
        symbols = [a["symbol"].strip().title() for a in geometry]
    except (AttributeError, TypeError, KeyError, ValueError, OverflowError):
        return result
    if len(symbols) < 2 or not np.isfinite(xyz).all() or any(atomic_mass(s) <= 0 for s in set(symbols)):
        return result
    vectors = {}
    for mode in modes:
        try:
            number = int(mode["mode"])
            vectors[number] = None if number in vectors else mode
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    counts = Counter(row.get("mode") for row in rows)
    checkpoint()
    masses=[atom.get("mass") or atomic_mass(s) for atom,s in zip(geometry,symbols)]
    if not all(math.isfinite(m) and m>0 for m in masses):
        return result
    projector = _Projector(symbols, xyz,masses)
    for index, row in enumerate(rows):
        checkpoint()
        if row.get("imaginary") or row.get("kind", "vibration") != "vibration":
            continue
        try:
            number = int(row["mode"])
            source = vectors.get(number)
            freq = float(row["freq"])
            intensity = float(row["intensity"])
            if (not source or counts[row["mode"]] != 1 or source.get("imaginary")
                    or not math.isfinite(freq) or not math.isfinite(intensity)
                    or freq <= 0 or intensity <= 0):
                continue
            if "freq" in source and not math.isclose(float(source["freq"]), freq, abs_tol=.1):
                continue
            from core.mode_vectors import column_array
            motions = column_array(source["vectors"])
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        result[index] = projector.project(motions)
    return result
