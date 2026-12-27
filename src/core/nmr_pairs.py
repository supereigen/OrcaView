"""One identity and conflict check for indexed NMR data, spectra and tables."""

import math
from dataclasses import dataclass

from .nmr_reference import normalize, nucleus


@dataclass(frozen=True)
class System:
    sites: tuple  # (atom, nucleus, ppm, coordinate)
    couplings: tuple  # (atom, atom, signed Hz)
    partial: bool = False
    conflicts: int = 0


def _identity(row, status):
    return tuple(
        row.get(key, status.get(key)) for key in ("job", "run", "structure_id")
    )


def spin_system(data, sites):
    """Reject conflicting or misidentified pairs before any intensity calculation."""
    status = data.get("nmr_status") or {}
    geometry = data.get("geometry") or []
    blocked, invalid, pairs, ids = set(), set(), {}, {}
    partial = bool(
        status.get("partial_j")
        or status.get("partial_shield")
        or status.get("normal") is False
        or data.get("terminated_normally") is False
    )
    for i, row in enumerate(data.get("nmr") or ()):
        atom = int(row.get("index", i))
        if atom in ids or (
            geometry
            and (
                not 0 <= atom < len(geometry)
                or normalize(geometry[atom].get("symbol"))
                != nucleus(row).lstrip("0123456789")
            )
        ):
            blocked.add(atom)
        ids[atom] = _identity(row, status)
    for row in data.get("nmr_2d") or ():
        if not isinstance(row, dict):
            continue
        a = row.get("atom_a", row.get("atom_i", row.get("i")))
        b = row.get("atom_b", row.get("atom_j", row.get("j")))
        if a is None or b is None:
            continue
        if a == b or a not in sites or b not in sites:
            partial = True
            continue
        key = tuple(sorted((a, b)))
        try:
            j = float(row.get("j_hz", row.get("coupling_hz")))
        except (ValueError, TypeError):
            partial = True
            continue
        if (
            not math.isfinite(j)
            or row.get("computed") is False
            or row.get("completed") is False
        ):
            partial = True
            continue
        for atom, side in ((a, "a"), (b, "b")):
            el = row.get("element_" + side)
            mass = row.get("isotope_" + side)
            if el and normalize(el) != sites[atom][1].lstrip("0123456789"):
                invalid.add(key)
            if (
                mass
                and nucleus({"element": el or sites[atom][1], "isotope": mass})
                != sites[atom][1]
            ):
                invalid.add(key)
        if (
            a in blocked
            or b in blocked
            or ids.get(a) != ids.get(b)
            or _identity(row, status) != ids.get(a)
            or key in pairs
            and not math.isclose(j, pairs[key], abs_tol=1.0e-8)
        ):
            invalid.add(key)
            continue
        pairs[key] = j
    for key in invalid:
        pairs.pop(key, None)
    if status.get("normal") is False or data.get("terminated_normally") is False:
        pairs.clear()
    return System(
        tuple(sorted((i, v[1], float(v[0]), v[2]) for i, v in sites.items())),
        tuple((a, b, v) for (a, b), v in sorted(pairs.items())),
        bool(partial or invalid or blocked),
        len(invalid) + status.get("conflicts", 0),
    )


def valid_rows(data):
    rows = data.get("nmr_2d") or []
    if not data.get("nmr"):
        return [
            row
            for row in rows
            if row.get("computed") is not False and row.get("j_hz") is not None
        ]
    sites = {
        int(row.get("index", i)): (float(row["isotropic"]), nucleus(row), "σ")
        for i, row in enumerate(data["nmr"])
        if row.get("isotropic") is not None
    }
    allowed = {(a, b) for a, b, _ in spin_system(data, sites).couplings}
    result = []
    for row in rows:
        a, b = row.get("atom_a"), row.get("atom_b")
        if (
            a is None
            or b is None
            or row.get("computed") is False
            or row.get("j_hz") is None
        ):
            continue
        key = tuple(sorted((a, b)))
        if key in allowed:
            result.append(row)
            allowed.remove(key)
    return result
