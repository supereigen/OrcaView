"""Resolve Molden nuclear charges without inferring a core from a charge deficit."""
from __future__ import annotations

from dataclasses import dataclass
import math
import mmap
from pathlib import Path
import re

import numpy as np

from core import esp, wave
from core.cancellation import checkpoint, parsing_checkpoint
from core.elements import lookup
from core.i18n import tr


@dataclass(frozen=True)
class Centers:
    charges: tuple
    xyz: np.ndarray
    source: str = ""
    revision: tuple = ()
    fingerprint: bytes = b""
    earlier_levels: bool = False


def _invalid():
    return ValueError(tr("无法核对 Molden 电子数或净电荷。"))


def _merge(charges, i, q, full):
    if not float(q).is_integer() or not 0 < q <= full[i]:
        raise _invalid()
    if charges[i] not in (full[i], q):
        raise ValueError(tr("Molden 与有效核电荷记录冲突，请检查赝势与原子顺序。"))
    charges[i] = int(q)


def declared(m):
    """Full Z is the default, while reduced [Atoms], [Pseudo] and [Nval] are explicit."""
    full = [lookup(a.symbol)["z"] for a in m.atoms]
    z = full.copy()
    for i, atom in enumerate(m.atoms):
        _merge(z, i, atom.atomic_number, full)
    seen = set()
    declarations = set()
    for section, text in m.nuclear_records:
        if text.startswith(("#", "!")):
            continue
        try:
            values = text.split()
            symbol = values[0].title()
            if section == "pseudo":
                indices = [int(values[1]) - 1]
                q = float(values[2])
            else:
                indices = [j for j, a in enumerate(m.atoms) if a.symbol.title() == symbol]
                q = float(values[1])
                if not indices:
                    raise _invalid()
        except (IndexError, OverflowError, ValueError):
            raise _invalid() from None
        for i in indices:
            if (not 0 <= i < len(z) or m.atoms[i].symbol.title() != symbol or (section, i) in declarations):
                raise _invalid()
            if i in seen and z[i] != q:
                raise _invalid()
            _merge(z, i, q, full)
            declarations.add((section, i))
            seen.add(i)
    return tuple(z), full, seen


def companion(source, molden):
    """A loaded output takes precedence over similarity of file names."""
    if source and Path(source).suffix.lower() in (".out", ".log"):
        return Path(source)
    base = Path(source) if source and str(source).lower().endswith(".gbw") else Path(molden)
    if base.name.lower().endswith(".molden.input"):
        base = base.with_suffix("")
    return base.with_suffix(".out")


def _last(raw, marker, start=0, end=None):
    """Bound individual reverse scans so a large optimizer log cannot stall Qt."""
    stop = len(raw) if end is None else end
    while stop > start:
        parsing_checkpoint()
        left = max(start, stop - (1 << 20))
        pos = raw.rfind(marker, left, stop)
        if pos >= 0 or left == start:
            return pos
        stop = left + len(marker) - 1
    return -1


def _last_number(raw, key, pattern, start, end):
    at = _last(raw, key, start, end)
    if at >= 0:
        match = re.match(pattern, raw[at:min(end, at+150)], re.I)
        if match:
            return int(match[1])
    return None


def _line(raw):
    pos = raw.tell()
    if pos >= len(raw):
        raise _invalid()
    stop = raw.find(b"\n", pos, pos + 512)
    if stop < 0 and len(raw) - pos > 512:
        raise _invalid()
    return raw.readline()


def _za(raw, pos, m, full):
    """Read only the ZA table belonging to the last evaluated geometry."""
    raw.seek(pos)
    for _ in range(5):
        if _line(raw).split()[:5] == [b"NO", b"LB", b"ZA", b"FRAG", b"MASS"]:
            break
    else:
        raise _invalid()
    xyz = np.empty((len(full), 3), dtype=float)
    z = full.copy()
    for i, atom in enumerate(m.atoms):
        row = _line(raw).split()
        try:
            if (len(row) not in (8, 9) or int(row[0]) != i
                    or row[1].decode("ascii").title() != atom.symbol.title()):
                raise _invalid()
            _merge(z, i, float(row[2].rstrip(b"*")), full)
            xyz[i] = tuple(float(p) for p in row[-3:])
        except (ValueError, IndexError, OverflowError):
            raise _invalid() from None
    if not np.isfinite(xyz).all() or (raw.tell() < len(raw) and _line(raw).split()[:1] == [str(len(full)).encode()]):
        raise _invalid()
    return z, xyz


def _matches_earlier_table(raw, pos, end, rows):
    """Do not suppress a mismatch in a current or unrecognised energy table."""
    if not rows:
        return True
    if pos < 0 or pos >= end or end - pos < 10:
        return False
    raw.seek(pos)
    channel = "a"
    found = 0
    while raw.tell() < end and found < len(rows):
        line = _line(raw)
        if b"SPIN DOWN" in line:
            channel = "b"
        parts = line.split()
        if len(parts) != 4 or not parts[0].isdigit():
            if found:
                break
            if raw.tell() - pos > 2048:
                break
            continue
        ch, number, energy, occ = rows[found]
        try:
            if (channel != ch or int(parts[0]) != number or
                    abs(float(parts[1])-occ) > 1.e-7 or abs(float(parts[2])-energy) > 1.e-8):
                return False
        except ValueError:
            return False
        found += 1
    return found == len(rows)


def _last_step(raw, pos, displacement):
    tail = raw[pos:min(len(raw), pos + 4*1024*1024)]
    if b"optimization did not converge but reached the maximum number of" not in tail:
        return False
    # ORCA reports the RMS and largest Cartesian component in atomic units.
    # Printed ZA coordinates have six decimals. This is not a widened XYZ tolerance.
    for label, value in ((b"RMS", np.sqrt(np.mean(displacement**2))),
                         (b"MAX", np.max(np.abs(displacement)))):
        hit = re.search(rb"(?m)^\s*" + label + rb"\s+step\s+([0-9.eE+-]+)", tail)
        if not hit or not math.isclose(float(hit[1]), value, abs_tol=2.e-6):
            return False
    return True


def _resolve_output(raw, m, request, xyz, electrons, base, full, seen):
    pos = _last(raw, b"CARTESIAN COORDINATES (A.U.)")
    if pos < 0:
        return None
    start = max(0, _last(raw, b"Program Version"))
    if pos <= start:
        return None
    charges, centers = _za(raw, pos, m, full)
    if not any(q != z for q, z in zip(charges, full)):
        return None
    count = _last_number(raw, b"Number of basis functions", rb"Number of basis functions\s+\.+\s*(\d+)", pos, len(raw))
    nel = _last_number(raw, b"Number of Electrons", rb"Number of Electrons\s+NEL\s+\.+\s*(\d+)", start, len(raw))
    net = _last_number(raw, b"Total Charge", rb"Total Charge\s+Charge\s+\.+\s*([-+]?\d+)", start, len(raw))
    if ((count is not None and count != m.nbf) or
            (nel is not None and abs(nel - electrons) > .003) or
            (net is not None and abs(sum(charges)-electrons-net) > .003)):
        raise ValueError(wave.message("mismatch"))
    if any((i in seen or z != full[i]) and z != charges[i] for i, z in enumerate(base)):
        raise ValueError(tr("Molden 与有效核电荷记录冲突，请检查赝势与原子顺序。"))
    xtb = _last(raw, b"XTB-Hamiltonian", start, len(raw))
    is_xtb = xtb >= 0 and b"GFN" in raw[xtb:xtb+90]
    delta = m.coords / esp.BOHR - centers
    step = float(np.abs(delta).max())
    earlier = False
    coords = m.coords
    if step > 1.e-4:
        # Limit this exception to native xTB at the last, unconverged step.
        # The Molden contains the next trial geometry but the preceding MOs.
        if not (is_xtb and nel is not None and net is not None and count is not None
                and step <= .02 and _last_step(raw, pos, delta)
                and (np.allclose(xyz, centers*esp.BOHR, atol=2.e-5, rtol=0)
                     or np.allclose(xyz, m.coords, atol=2.e-5, rtol=0))):
            raise ValueError(tr("Molden 中的原子顺序或坐标与当前结构不符。"))
        coords = centers * esp.BOHR
    if is_xtb and request.orbitals:
        last_mo = _last(raw, b"ORBITAL ENERGIES", start, len(raw))
        if (start < last_mo < pos and _last(raw, b"GEOMETRY OPTIMIZATION CYCLE", last_mo, pos) >= 0
                and nel is not None and net is not None and count is not None):
            earlier = _matches_earlier_table(raw, last_mo, pos, request.orbitals)
    return Centers(tuple(charges), coords, "xtb_step" if step > 1.e-4
                   else ("xtb" if is_xtb else "ecp"), earlier_levels=earlier)


def resolve(path, m, request, xyz, electrons):
    from dataclasses import replace
    from .esp_field import stamp
    from .field_cache import digest

    z, full, seen = declared(m)
    if getattr(m,"provenance","") == "fchk":
        return Centers(z, m.coords, "declared")
    source = companion(request.output, path)
    q = sum(z) - electrons
    # Independent Molden files need no unrelated sibling to compute a well
    # specified density. Resolve missing cores only from matching ORCA data.
    needs_core = (request.net is None or abs(q - request.net) > .003 or
                  any(a != b for a, b in zip(z, full)))
    if needs_core and source.is_file() and source.stat().st_size:
        revision = stamp(source)
        checkpoint()
        with source.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            resolved = _resolve_output(raw, m, request, xyz, electrons, z, full, seen)
        if resolved is not None:
            fingerprint = digest(source)
            if stamp(source) != revision:
                raise ValueError(wave.message("changed"))
            return replace(resolved, revision=revision, fingerprint=fingerprint)
    if (request.net is None and not seen and z == tuple(full) and
            q >= 10 and any(n > 10 for n in full)):
        raise ValueError(tr("Molden 缺少有效核电荷。请同时提供匹配的 OUT 文件，或核对 [Pseudo]、[Nval]。"))
    return Centers(z, m.coords, "declared" if z != tuple(full) else "")
