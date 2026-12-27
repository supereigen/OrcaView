"""Verified source annotations for visual grouping only."""

from __future__ import annotations

import re
from collections import defaultdict

import numpy as np

from .i18n import tr
from .orca_coordinates import BOHR, NEW_JOB, element, ghost, inline
from .spatial_groups import named


def _indices(body, n):
    result = set()
    for token in re.split(r"[\s,]+", re.sub(r"\s*:\s*", ":", body.strip())):
        m = re.fullmatch(r"(\d{1,8})(?::(\d{1,8}))?", token)
        if not m or not 0 <= int(m[1]) <= int(m[2] or m[1]) < n:
            return []
        result.update(range(int(m[1]), int(m[2] or m[1]) + 1))
    return sorted(result)


def declarations(text, symbols, labels=None):
    """Read unambiguous declarations. No implicit fragment 0 or implicit MM membership."""
    n = len(symbols)
    frag = {}
    regions = {}
    src = re.sub(r"(?m)#.*$", "", text)
    if (
        labels
        and len(labels) == n
        and all(element(l) == s and not ghost(l) for l, s in zip(labels, symbols))
    ):
        for i, lbl in enumerate(labels):
            if m := re.search(r"\((\d{1,7})\)", lbl):
                if int(m[1]) > 0:
                    frag[i] = int(m[1])
    conflict = False
    for block in re.findall(r"(?ims)^[ \t]*%frag\b(.*?)(?=^[ \t]*[%!*$]|\Z)", src):
        if not re.search(r"\bdefinition\b", block, re.IGNORECASE):
            continue
        for number, body in re.findall(
            r"(?i)\b(\d{1,7})\s*\{([^{}]*)\}\s*end\b", block
        ):
            current = int(number)
            if not current:
                continue
            indices = _indices(body, n)
            if not indices:
                conflict = True
            for i in indices:
                if frag.setdefault(i, current) != current:
                    conflict = True
    if conflict:
        frag.clear()
    for block in re.findall(
        r"(?ims)^[ \t]*%(?:qmmm|geom|multiscale)\b(.*?)(?=^[ \t]*[%!*$]|\Z)", src
    ):
        for label, body in re.findall(
            r"(?i)\b(QMAtoms|QM2Atoms|MMAtoms|ActiveAtoms|FrozenAtoms)\s*=?\s*\{([^{}]*)\}",
            block,
        ):
            group = label[:-5].upper()
            ids = _indices(body, n)
            if ids:
                regions[group] = sorted(set(regions.get(group, [])) | set(ids))
        frozen = [
            int(i)
            for i in re.findall(r"(?i)\{\s*C\s+(\d+)\s+C\s*\}", block)
            if int(i) < n
        ]
        if frozen:
            regions["FROZEN"] = sorted(set(frozen + regions.get("FROZEN", [])))
    return {
        "fragment_input": [frag.get(i) for i in range(n)] if frag else [],
        "regions": regions,
    }


def from_output(scope, atoms, echo, job):
    """Use explicit atom indices and positions, never row order in re-sorted fragment output."""
    if not atoms:
        return {}
    n = len(atoms)
    syms = [r["symbol"] for r in atoms]
    target = np.asarray([[a[k] for k in "xyz"] for a in atoms])
    result = {}
    start = scope.last("CARTESIAN COORDINATES (A.U.)")
    if start >= 0:
        text = scope.read(start, start + scope.width * (512 + n * 168))
        entries = {}
        masses = {}
        if re.search(r"NO\s+LB\s+ZA\s+FRAG\s+MASS", text[:360]):
            for line in text.splitlines():
                words = line.split()
                if len(words) != 8 or not words[0].isdigit() or not words[3].isdigit():
                    if entries:
                        break
                    continue
                idx = int(words[0])
                if (
                    idx not in range(n)
                    or idx in entries
                    or syms[idx] != words[1].capitalize()
                ):
                    break
                try:
                    coordinates = np.asarray([float(c.replace("D","E")) for c in words[5:]]) * BOHR
                    mass = float(words[4].replace("D","E"))
                except ValueError:
                    break
                if not np.allclose(coordinates, target[idx], atol=2.0e-4, rtol=0):
                    break
                if np.isfinite(mass) and mass>0:
                    masses[idx]=mass
                entries[idx] = int(words[3]) or None
                if len(entries) == n:
                    break
        if len(entries)==n and len(masses)==n:
            result["atomic_masses"]=[masses[i] for i in range(n)]
        if len(entries) == n and any(entries.values()):
            result["fragment_final"] = [entries[i] for i in range(n)]
    if echo:
        steps = NEW_JOB.split(echo)
        if 1 <= job <= len(steps):
            active = steps[job - 1]
            try:
                centers = inline(active)
                if (
                    centers
                    and [c.symbol for c in centers] == syms
                    and not any(ghost(c.label) for c in centers)
                ):
                    if np.allclose(
                        target, [c.xyz for c in centers], rtol=0, atol=0.0002
                    ):
                        if any(c.mass is not None for c in centers):
                            from core.elements import atomic_mass
                            result["isotope_masses"]=[c.mass for c in centers]
                            recorded=result.get("atomic_masses") or [atomic_mass(s) for s in syms]
                            result["atomic_masses"]=[c.mass if c.mass is not None else m for c,m in zip(centers,recorded)]
                        result.update(
                            declarations(active, syms, [c.label for c in centers])
                        )
            except (ValueError, IndexError):
                pass
    # Cartesian gradients in ORCA are in Eh/bohr. Reject rows referring to an earlier frame.
    origin = scope.last("CARTESIAN GRADIENT")
    if origin >= 0 and origin > max(
        start, scope.last("CARTESIAN COORDINATES (ANGSTROEM)")
    ):
        block = scope.read(origin, origin + scope.width * (512 + n * 132))
        values = []
        for line in block.splitlines():
            fields = line.replace(":", " ").split()
            if len(fields) == 5 and fields[0].isdigit():
                i = len(values)
                if int(fields[0]) != i or fields[1].capitalize() != syms[i]:
                    break
                try:
                    values.append([float(x) for x in fields[-3:]])
                except ValueError:
                    break
                if len(values) == n:
                    break
        if len(values) == n and np.isfinite(values).all():
            result["gradient_vectors"] = values
            result["gradient_unit"] = "Eh/bohr"
    return result


def source_groups(meta, source, size, variant=""):
    by = defaultdict(list)
    if source == "fragment":
        values = (
            meta.get("fragment_input")
            if variant == "input"
            else meta.get("fragment_final") or meta.get("fragment_input")
        ) or ()
        if len(values) == size:
            for i, number in enumerate(values):
                if number and int(number) > 0:
                    by[tr("片段 {n}", n=number)].append(i)
    if source == "residue" and len(meta.get("residues") or ()) == size:
        for i, row in enumerate(meta["residues"]):
            if not row or not row.get("residue"):
                continue
            key = (row.get("model", ""), row.get("chain", ""))
            if variant != "chain":
                key += tuple(
                    row.get(f, "")
                    for f in ("residue_name", "residue", "insertion", "alt")
                )
            by[" · ".join(str(x) for x in key if x) or "—"].append(i)
    if source == "region":
        for k, ids in (meta.get("regions") or {}).items():
            if ids and all(0 <= i < size for i in ids):
                by[{"ACTIVE": tr("活动原子"), "FROZEN": tr("冻结原子")}.get(k, k)] = ids
    return [named(name, v) for name, v in by.items()]
