"""Indexed formatted checkpoint reader. Positions are in bohr, MO rows are MO-major."""

from __future__ import annotations

import hashlib
import math
import mmap
import re
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np

from .cancellation import checkpoint
from .elements import ELEMENTS
from .i18n import tr
from .molden_records import BOHR_TO_ANG, Atom, MoldenError, Shell, UnsupportedShell

_EXTS = (".fch", ".fchk")
_RECORD = re.compile(rb"^(.{1,40}?)\s+([IRCHL])\s+(?:N=\s*(\d+)|(.+?))\s*$")
_WORD = re.compile(rb"\S+")
_SYMBOLS = {data["z"]: symbol for symbol, data in ELEMENTS.items()}
_FIELDS = {
    "Number of atoms",
    "Charge",
    "Multiplicity",
    "Number of electrons",
    "Number of alpha electrons",
    "Number of beta electrons",
    "Number of basis functions",
    "Number of independent functions",
    "Number of independant functions",
    "Atomic numbers",
    "Nuclear charges",
    "ECP-RNFroz",
    "Current cartesian coordinates",
    "Number of contracted shells",
    "Number of primitive shells",
    "Shell types",
    "Number of primitives per shell",
    "Shell to atom map",
    "Primitive exponents",
    "Contraction coefficients",
    "P(S=P) Contraction coefficients",
    "Coordinates of each shell",
    "Alpha Orbital Energies",
    "Beta Orbital Energies",
    "Alpha MO coefficients",
    "Beta MO coefficients",
    "SCF Energy",
    "Total Energy",
    "Mulliken Charges",
    "Spin densities",
    "ESP Charges",
}
_KEYS = {key.casefold(): key for key in _FIELDS}


def is_checkpoint(path):
    return str(path).lower().endswith(_EXTS)


def _error(field):
    return MoldenError(tr("波函数字段缺失或不一致。请核对 {field}。", field=field))


def _floats(raw, count, field):
    try:
        raw = raw.replace(b"D", b"E").replace(b"d", b"e")
        # Some NumPy versions return an apparently complete row even if the last
        # field has an invalid suffix. An extra sentinel verifies full consumption.
        values = np.fromstring(raw + b" 0", sep=" ", dtype=np.float64)
        if values.size != count + 1 or values[-1] != 0 or not np.isfinite(values).all():
            raise _error(field)
        values = values[:-1]
    except (ValueError, TypeError, OverflowError):
        raise _error(field) from None
    return values


@dataclass(frozen=True)
class Span:
    offset: int
    end: int
    count: int
    stride: int = 0


def _array_stop(mm, start, count, kind, field):
    if count < 0 or count > len(mm) - start:
        raise _error(field)
    if not count:
        return Span(start, start, 0)
    # Standard arrays are 6I12 and 5E16.8. Large coefficients are indexed without
    # building a per-line Python list or converting the virtual block to float.
    width = 12 if kind == b"I" else 16
    cols = 6 if kind == b"I" else 5
    first = mm.find(b"\n", start)
    stride = first + 1 - start
    newline = 2 if first > 0 and mm[first - 1] == 13 else 1
    if stride == width * cols + newline:
        row, rest = divmod(count - 1, cols)
        last = start + row * stride
        end = last + (rest + 1) * width
        if end <= len(mm) and (end == len(mm) or mm[end : end + 1] in (b"\n", b"\r")):
            after = min(end + newline, len(mm))
            if after == len(mm) or _RECORD.fullmatch(
                mm[
                    after : mm.find(b"\n", after)
                    if mm.find(b"\n", after) >= 0
                    else len(mm)
                ].rstrip()
            ):
                return Span(start, after, count, stride)
    # Also accept variable-width third-party exports. Stop at the declared count.
    pos, n = start, 0
    while n < count:
        end = mm.find(b"\n", pos)
        end = len(mm) if end < 0 else end + 1
        if end <= pos or end - pos > 32 * 1024**2:
            raise _error(field)
        line = mm[pos:end]
        if _RECORD.fullmatch(line.rstrip()):
            raise _error(field)
        n += len(line.split())
        pos = end
        if n % 1024 < max(cols, 1):
            checkpoint()
    if n != count:
        raise _error(field)
    return Span(start, pos, n)


def _index(mm):
    values = {}
    mm.seek(0)
    mm.readline()
    method = mm.readline().decode("latin-1").strip()
    while mm.tell() < len(mm):
        checkpoint()
        raw = mm.readline()
        match = _RECORD.fullmatch(raw.rstrip())
        if not match:
            continue
        key, kind, length, scalar = match.groups()
        name = _KEYS.get(key.decode("latin-1").strip().casefold())
        if kind not in (b"I", b"R"):
            if length:
                n = int(length)
                per_line = {b"C": 5, b"H": 9, b"L": 72}[kind]
                if n > len(mm):
                    raise _error("N")
                for _ in range((n + per_line - 1) // per_line):
                    mm.readline()
            continue
        if name and name in values:
            raise _error(name)
        if length:
            value = _array_stop(mm, mm.tell(), int(length), kind, name or "N")
            mm.seek(value.end)
        elif kind == b"I":
            value = int(scalar)
        else:
            value = float(scalar.replace(b"D", b"E"))
            if not math.isfinite(value):
                raise _error(name or "R")
        if name:
            values[name] = value
    return method, values


def _rows(mm, span, count, nbf):
    if not isinstance(span, Span) or span.count != count * nbf:
        raise _error("MO coefficients")
    if span.stride:
        for i in range(count):
            row, col = divmod(i * nbf, 5)
            last, tail = divmod((i + 1) * nbf - 1, 5)
            yield (
                span.offset + row * span.stride + col * 16,
                span.offset + last * span.stride + (tail + 1) * 16,
            )
        return
    # Nonstandard separators prevent stride arithmetic. Index each orbital once.
    pos = span.offset
    for _ in range(count):
        start = pos
        for _ in range(nbf):
            match = _WORD.search(mm, pos, span.end)
            if match is None:
                raise _error("MO coefficients")
            pos = match.end()
        yield start, pos


def _load_row(path, revision, lo, hi, nbf, checksum, order):
    from .molden import _revision

    try:
        if _revision(path.stat()) != revision:
            raise _error("MO coefficients")
        with path.open("rb") as stream:
            stream.seek(lo)
            raw = stream.read(hi - lo)
        if (
            hashlib.sha256(raw).digest() != checksum
            or _revision(path.stat()) != revision
        ):
            raise _error("MO coefficients")
    except OSError:
        raise MoldenError(tr("波函数文件已更改，请重新载入。")) from None
    return _floats(raw, nbf, "MO coefficients")[order]


def _read(mm, path, stamp, progress, lazy, field_mode, below, above):
    from .molden import Molden, Orbital, _initial_mos, _validate

    method, meta = _index(mm)

    def integer(label):
        value = meta.get(label)
        if type(value) is not int:
            raise _error(label)
        return value

    def array(label, count, integer=False, optional=False):
        span = meta.get(label)
        if span is None and optional:
            return None
        if not isinstance(span, Span) or span.count != count:
            raise _error(label)
        a = _floats(mm[span.offset : span.end], count, label)
        if not integer:
            return a
        if np.any(a != np.rint(a)) or np.any(np.abs(a) > 2**31 - 1):
            raise _error(label)
        return a.astype(np.int64)

    n = integer("Number of atoms")
    nbf = integer("Number of basis functions")
    nshell = integer("Number of contracted shells")
    if not 0 < n <= 1000000 or not 0 < nbf <= 200000 or not 0 < nshell <= nbf:
        raise _error("Number of basis functions")
    ne = integer("Number of electrons")
    alpha = integer("Number of alpha electrons")
    beta = integer("Number of beta electrons")
    charge = integer("Charge")
    multiplicity = integer("Multiplicity")
    if (
        alpha + beta != ne
        or min(alpha, beta) < 0
        or alpha < beta
        or max(alpha, beta) > nbf
        or abs(alpha - beta) + 1 != multiplicity
    ):
        raise _error("Number of electrons")
    z = array("Atomic numbers", n, True)
    xyz = array("Current cartesian coordinates", 3 * n).reshape(-1, 3)
    nuclei = array("Nuclear charges", n)
    core = array("ECP-RNFroz", n, optional=True)
    if core is not None:
        if (
            np.any(core < 0)
            or np.any(core != core.round())
            or np.any(core > z)
            or not np.all((nuclei == z) | (nuclei == z - core))
        ):
            raise _error("ECP-RNFroz")
        nuclei = z - core
    if (
        np.any(nuclei <= 0)
        or np.any(nuclei > z)
        or np.any(nuclei != nuclei.round())
        or np.any(z < 1)
        or int(nuclei.sum()) - charge != ne
    ):
        raise _error("Nuclear charges")
    m = Molden(
        source=str(path),
        provenance="fchk",
        revision=stamp,
        coordinate_scale=BOHR_TO_ANG,
        coefficient_step=1.0e-8,
    )
    for atomic, effective, pos in zip(z, nuclei, xyz):
        if atomic not in _SYMBOLS:
            raise _error("Atomic numbers")
        m.atoms.append(Atom(_SYMBOLS[atomic], int(effective), *(pos * BOHR_TO_ANG)))
    types = array("Shell types", nshell, True)
    sizes = array("Number of primitives per shell", nshell, True)
    owners = array("Shell to atom map", nshell, True) - 1
    if (
        np.min(owners) < 0
        or np.max(owners) >= n
        or np.min(sizes) <= 0
        or np.max(sizes) > 4096
    ):
        raise _error("Shell to atom map")
    centers = array("Coordinates of each shell", 3 * nshell, optional=True)
    if centers is not None and not np.allclose(
        centers.reshape(-1, 3), xyz[owners], rtol=0, atol=2.0e-5
    ):
        raise _error("Coordinates of each shell")
    nprim = int(sizes.sum())
    if meta.get("Number of primitive shells", nprim) != nprim:
        raise _error("Number of primitive shells")
    exponents = array("Primitive exponents", nprim)
    primary = array("Contraction coefficients", nprim)
    sp = array("P(S=P) Contraction coefficients", nprim, optional=-1 not in types)
    order = []
    offset = 0
    for kind, owner, length in zip(types, owners, sizes):
        if abs(kind) > 4:
            raise UnsupportedShell(
                tr("暂不支持 {shell} 壳，请改用 Cube。", shell=f"l={abs(kind)}")
            )
        span = slice(offset, offset + length)
        components = (
            ((0, primary), (1, sp)) if kind == -1 else ((abs(int(kind)), primary),)
        )
        for angular, coefficients in components:
            pure = bool(kind < 0 or angular < 2)
            m.shells.append(
                Shell(int(owner), angular, exponents[span], coefficients[span], pure)
            )
            # Gaussian Cartesian g: zzzz, yzzz, yyzz, ... xxxx. Convert once to
            # the common evaluator order. Cartesian s through f already agree.
            if kind == 4:
                from .gaussian_basis import angular as angular_parts

                raw = [(i, j, 4 - i - j) for i in range(5) for j in range(5 - i)]
                position = len(order)
                order.extend(
                    position + raw.index(p)
                    for p in angular_parts(4, False, "standard")[0]
                )
            else:
                order.extend(range(len(order), len(order) + m.ncomp(angular, pure)))
        offset += length
    if len(order) != nbf:
        raise _error("Number of basis functions")
    order = np.array(order, dtype=np.int64)
    order.setflags(write=False)
    m.spherical_d, m.spherical_f, m.spherical_g = (k not in types for k in (2, 3, 4))
    has_b = "Beta MO coefficients" in meta
    if has_b != ("Beta Orbital Energies" in meta):
        raise _error("Beta MO coefficients")
    components = method.split()
    method_name = (
        (components[1] if len(components) > 1 else method[10:40]).strip().upper()
    )
    if not has_b and method_name.startswith("U") and beta:
        raise _error("Beta MO coefficients")
    independent = meta.get(
        "Number of independent functions", meta.get("Number of independant functions")
    )
    for name, population in (("Alpha", alpha), ("Beta", beta)):
        if name == "Beta" and not has_b:
            continue
        label = name + " Orbital Energies"
        span = meta.get(label)
        if not isinstance(span, Span) or not max(1, population) <= span.count <= nbf:
            raise _error(label)
        if independent is not None and not (
            isinstance(independent, int)
            and max(1, alpha) <= independent <= nbf
            and span.count in (independent, nbf)
        ):
            raise _error(label)
        energies = array(label, span.count)
        block = meta.get(name + " MO coefficients")
        for i, (lo, hi) in enumerate(_rows(mm, block, len(energies), nbf)):
            if i % 32 == 0:
                checkpoint()
                if progress:
                    progress(
                        15
                        + int(
                            66
                            * (i + (len(energies) if name == "Beta" else 0))
                            / (len(energies) * (2 if has_b else 1))
                        ),
                        tr("正在读取波函数…"),
                    )
            raw = mm[lo:hi]
            occ = int(i < population) if has_b else int(i < alpha) + int(i < beta)
            loader = partial(
                _load_row, path, stamp, lo, hi, nbf, hashlib.sha256(raw).digest(), order
            )
            m.orbitals.append(
                Orbital(len(m.orbitals), "", energies[i], occ, name, _loader=loader)
            )
    digest = hashlib.sha256()
    for i in range(0, len(mm), 2**20):
        checkpoint()
        digest.update(mm[i : i + 2**20])
    m.fingerprint = digest.hexdigest()
    if progress:
        progress(86, tr("载入前线轨道系数…"))
    for index in (
        _initial_mos(m, below, above, field_mode) if lazy else range(len(m.orbitals))
    ):
        checkpoint()
        m.orbitals[index].coeffs
    _validate(m)
    charges = {}
    for label, key in (("Mulliken Charges", "mulliken"), ("ESP Charges", "esp_fit")):
        if label not in meta:
            continue
        vals = array(label, n)
        charges[key] = [
            {"index": i, "symbol": a.symbol, "element": a.symbol, "charge": float(v)}
            for i, (a, v) in enumerate(zip(m.atoms, vals))
        ]
    m.metadata = {
        "charge": charge,
        "multiplicity": multiplicity,
        "electron_count": ne,
        "charges": charges,
        "final_energy": meta.get("Total Energy", meta.get("SCF Energy")),
        "file_kind": "fchk",
        "program": "Gaussian",
        "source_file": path.name,
        "source_path": str(path),
    }
    if progress:
        progress(99, tr("正在校验波函数…"))
    return m


def read_fchk(
    path,
    *,
    progress=None,
    lazy=True,
    field_mode=False,
    frontier_below=3,
    frontier_above=3,
):
    from .molden import _revision

    p = Path(path).absolute()
    stamp = _revision(p.stat())
    try:
        with (
            p.open("rb") as handle,
            mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as mm,
        ):
            result = _read(
                mm, p, stamp, progress, lazy, field_mode, frontier_below, frontier_above
            )
        if stamp != _revision(p.stat()):
            raise MoldenError(tr("波函数文件已更改，请重新载入。"))
        return result
    except MoldenError:
        raise
    except (ValueError, TypeError, IndexError, OverflowError):
        raise _error("FCHK") from None


def orbital_rows(m):
    count = {"Alpha": 0, "Beta": 0}
    rows = []
    separate = m.is_unrestricted
    for mo in m.orbitals:
        rows.append(
            {
                "index": count[mo.spin],
                "spin": mo.spin,
                "energy_eh": mo.energy,
                "energy_ev": mo.energy * 27.211386245988,
                "occ": mo.occupation,
                "spin_resolved": separate,
            }
        )
        count[mo.spin] += 1
    return rows


def metadata(m):
    atoms = [
        {"symbol": a.symbol, "x": float(a.x), "y": float(a.y), "z": float(a.z)}
        for a in m.atoms
    ]
    return dict(
        m.metadata,
        schema_version=2,
        task="mo",
        n_atoms=len(atoms),
        geometry=atoms,
        frames=[{"atoms": atoms}],
        orbital_energies=orbital_rows(m),
        n_orbitals=len(m.orbitals),
        is_opt=False,
        is_ts=False,
        is_irc=False,
    )


def matches(data, wave):
    """A similarity transform of the atoms alone would rotate the orbital basis incorrectly."""
    atoms = data.get("geometry") or []
    if [row["symbol"] for row in atoms] != wave.symbols:
        return False
    if any(data.get(k) != wave.metadata.get(k) for k in ("charge", "multiplicity")):
        return False
    coords = np.asarray([[a[k] for k in "xyz"] for a in atoms])
    if not np.allclose(coords, wave.coords, atol=2.0e-5, rtol=0):
        return False
    printed = data.get("orbital_energies") or []
    energy = data.get("final_energy")
    ref = wave.metadata["final_energy"]
    if energy is not None and (
        not math.isfinite(energy) or ref is not None and abs(energy - ref) > 5.0e-5
    ):
        return False
    if not printed:
        return energy is not None and ref is not None
    orbitals = {(row["spin"], row["index"]): row for row in orbital_rows(wave)}
    if {row.get("spin", "Alpha") for row in printed} != {
        channel for channel, i in orbitals
    }:
        return False
    for record in printed:
        candidate = orbitals.get((record.get("spin", "Alpha"), record.get("index")))
        if not candidate or any(
            record.get(key) is None for key in ("energy_eh", "occ")
        ):
            return False
        if (
            not math.isfinite(record["energy_eh"])
            or not math.isfinite(record["occ"])
            or abs(record["energy_eh"] - candidate["energy_eh"]) > 2.0e-5
            or abs(record["occ"] - candidate["occ"]) > 1.0e-5
        ):
            return False
    return True


def companion(path, data):
    from .gaussian_basis import inspect_basis

    if data.get("file_kind") != "gaussian_out" or not data.get("terminated_normally"):
        return None
    path = Path(path)
    import os

    for suffix in (
        (".fchk", ".fch") if os.name == "nt" else (".fchk", ".fch", ".FCHK", ".FCH")
    ):
        other = path.with_suffix(suffix)
        if not other.is_file():
            continue
        try:
            candidate = read_fchk(other)
            if matches(data, candidate):
                inspect_basis(candidate).require()
                return candidate
        except (OSError, ValueError, ArithmeticError):
            continue
    return None
