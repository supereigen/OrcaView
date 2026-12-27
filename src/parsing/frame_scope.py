"""Coordinate tables and property boundaries in one ORCA job."""

from __future__ import annotations

import math
import re
from bisect import bisect_right

from core.cancellation import parsing_checkpoint
from core.elements import ELEMENTS
from core.orca_syntax import ENERGY, number

ANG = "CARTESIAN COORDINATES (ANGSTROEM)"
AU = "CARTESIAN COORDINATES (A.U.)"
SPECIAL = ("REACTANT", "SADDLE POINT", "PRODUCT")
BOHR = 0.529177210903


def atoms_of(block, bohr):
    scale = BOHR if bohr else 1.0
    atoms = []
    header = None
    for i, line in enumerate(block.splitlines()):
        parts = line.split()
        if not parts:
            if atoms:
                break
            continue
        if not atoms:
            if i == 0 and "(ANGSTROEM)" in line or i == 0 and "(A.U.)" in line:
                continue
            if not line.strip(" -\t="):
                continue
            if parts[0] == "NO" and "LB" in parts and all(c in parts for c in "XYZ"):
                header = [parts.index(k) for k in ("LB", "X", "Y", "Z")]
                continue
        if header is not None:
            if not parts[0].isdigit() or max(header) >= len(parts):
                break
            if int(parts[0]) != len(atoms):
                return []
            sym, *coords = [parts[k] for k in header]
        else:
            if len(parts) >= 5 and parts[0].isdigit():
                parts = parts[1:]
            if len(parts) != 4:
                break
            sym, *coords = parts
        if sym.capitalize() not in ELEMENTS:
            break
        try:
            xyz = [scale * number(word) for word in coords]
        except ValueError:
            return []
        if not all(map(math.isfinite, xyz)):
            return []
        atoms.append(dict(symbol=sym.capitalize(), **dict(zip("xyz", xyz))))
    return atoms


def table(scope, pos, end, bohr):
    width = scope.width
    size = 4096 * width
    while True:
        parsing_checkpoint()
        text = scope.read(pos, min(end, pos + size))
        boundary = re.search(r"\r?\n[ \t]*\r?\n", text)
        if boundary or pos + size >= end:
            break
        size *= 2
    block = text[: boundary.start()] if boundary else text
    return atoms_of(block, bohr), bool(
        boundary
        or end < len(scope.source)
        or text.endswith(("\r", "\n"))
        or re.search(r"\n\s*[-=*]{3}", text[80:])
    )


def _same(a, b):
    return len(a) == len(b) and all(
        x["symbol"] == y["symbol"] and all(abs(x[k] - y[k]) < 1e-6 for k in "xyz")
        for x, y in zip(a, b)
    )


def _steps(scope, key):
    pattern = scope.key(key)
    cursor = 0
    while (pos := scope.source.find(pattern, cursor)) >= 0:
        parsing_checkpoint()
        yield pos
        cursor = pos + len(pattern)


def read_frames(scope, mark, *, preview=False):
    """Return complete frames, selected ordinal, scope of final properties, and pending flag."""

    def positions(key):
        if not preview:
            return list(_steps(scope, key))
        # Need the first complete frame to establish identity. Search back
        # from EOF only as far as necessary on long trajectories.
        a = scope.source.find(scope.key(key))
        if a < 0:
            return []
        end = len(scope.source)
        seq = []
        for _ in range(3):
            p = scope.last(key, end)
            if p <= a:
                break
            seq.append(p)
            end = p
        return [a, *reversed(seq)]

    locations = [(p, None) for p in positions(ANG)]
    bohr = not locations
    if bohr:
        locations = [(p, None) for p in positions(AU)]
    if not locations:
        bohr = False
        locations = sorted(
            (p, k) for k in SPECIAL for p in positions(k + " (ANGSTROEM)")
        )
    if not locations:
        return [], 0, 0, False
    expected = re.search(
        r"(?im)^[ \t]*Number of atoms\s*\.{2,}\s*(\d+)",
        scope.read(0, 200000 * scope.width),
    )
    count = int(expected[1]) if expected else None
    symbols = None
    frames = []
    offsets = []
    pending = False
    for i, (p, label) in enumerate(locations):
        end = locations[i + 1][0] if i + 1 < len(locations) else len(scope.source)
        atoms, boundary = table(scope, p, end, bohr)
        elements = tuple(a["symbol"] for a in atoms)
        pending = (
            not atoms
            or (count is not None and len(atoms) != count)
            or (symbols is not None and elements != symbols)
            or (count is None and not boundary)
        )
        if pending:
            continue
        count = len(atoms)
        symbols = elements
        frames.append({"atoms": atoms, **({"label": label} if label else {})})
        offsets.append(p)
    if not frames:
        return [], 0, len(scope.source), pending
    special = "label" in frames[0]
    if not preview and not special:
        mark(
            frames,
            offsets,
            _steps(scope, "GEOMETRY OPTIMIZATION CYCLE"),
            _steps(scope, "FINAL ENERGY EVALUATION"),
        )
    idx = next(
        (
            i
            for i in reversed(range(len(frames)))
            if frames[i].get("label") == "SADDLE POINT"
        ),
        len(frames) - 1,
    )
    start = offsets[idx]
    for i in range(idx, 0, -1):
        if not _same(frames[i]["atoms"], frames[i - 1]["atoms"]):
            break
        if (
            frames[i].get("opt_cycle")
            or scope.source.find(
                scope.key("GEOMETRY OPTIMIZATION CYCLE"), offsets[i - 1], offsets[i]
            )
            >= 0
        ):
            break
        start = offsets[i - 1]
    if idx == 0 and not special and not frames[0].get("opt_cycle"):
        start = 0
    if not preview:
        for ordinal, (offset, frame) in enumerate(zip(offsets, frames), 1):
            frame["geometry_offset"] = offset
            frame["geometry_step"] = ordinal
    return frames, idx, start, pending


def property_scope(scope, frames, idx, start, pending, origin):
    """Preserve historical attribution without binding stale arrays to the active geometry."""
    good = scope.last("SCF CONVERGED")
    bad = max(
        scope.last(m)
        for m in (
            "SCF NOT CONVERGED",
            "SCF DID NOT CONVERGE",
            "SCF CONVERGENCE FAILURE",
            "SCF FAILED TO CONVERGE",
        )
    )
    failure = max(
        scope.last(m)
        for m in (
            "FATAL ERROR",
            "ORCA TERMINATED ABNORMALLY",
            "ERROR TERMINATION",
            "ORCA finished by error termination",
        )
    )
    result = dict(
        geometry_pending=pending,
        scf_converged=False if bad > good else True if good >= 0 else None,
        error_terminated=failure > scope.last("ORCA TERMINATED NORMALLY"),
    )
    if not frames:
        return result
    end = len(scope.source)
    if idx + 1 < len(frames):
        end = frames[idx + 1]["geometry_offset"]
    frame = frames[idx]
    result["selected_frame"] = idx
    result["property_source"] = {
        **origin,
        "step": idx + 1,
        "start": start,
        "stop": end,
        "elements": [a["symbol"] for a in frame["atoms"]],
    }
    positions = [f["geometry_offset"] for f in frames]
    markers = {
        "energy": "FINAL SINGLE POINT ENERGY",
        "orbitals": "ORBITAL ENERGIES",
        "mulliken": "MULLIKEN ATOMIC CHARGES",
        "loewdin": "LOEWDIN ATOMIC CHARGES",
        "hirshfeld": "HIRSHFELD ANALYSIS",
        "mbis": "MBIS ANALYSIS",
        "chelpg": "CHELPG Charges",
        "bonds": "Mayer bond orders larger than",
    }
    if start:
        history = []
        for key, marker in markers.items():
            pos = scope.last(marker, start)
            if pos < 0:
                continue
            row = bisect_right(positions, pos)
            if not row:
                continue
            record = {
                "field": key,
                "step": row,
                "offset": pos,
                "run": origin["run"],
                "job": origin["job"],
            }
            if key == "energy":
                match = re.match(ENERGY, scope.read(pos, pos + 180 * scope.width))
                if match:
                    record["value"] = number(match[1])
            elif key in ("mulliken", "loewdin", "orbitals"):
                from .orca_out import _charges_from_text, parse_orbital_energies

                bound = min(
                    positions[row],
                    pos
                    + scope.width
                    * max(
                        24000,
                        len(frames[row - 1]["atoms"])
                        * (4000 if key == "orbitals" else 180),
                    ),
                )
                block = scope.read(pos, bound)
                record["records"] = (
                    parse_orbital_energies(block)
                    if key == "orbitals"
                    else _charges_from_text(block).get(key, [])
                )
            history.append(record)
        if history:
            result["property_history"] = history
    return result
