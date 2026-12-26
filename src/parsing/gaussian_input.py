"""Gaussian molecular specifications. Each Link1 section owns its coordinates."""

from __future__ import annotations

import math
import re

import numpy as np

from core.i18n import tr
from core.orca_coordinates import BOHR

from .structure_formats import _el_from_z, _norm_el, _place_zmat_atom, _to_frame

_LINK = re.compile(r"(?im)^[ \t]*--+\s*link1\s*--+[ \t]*\r?$")
_NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
_CHARGE = re.compile(r"([-+]?\d+)\s+(\d+)(?:\s+[-+]?\d+\s+\d+)*\s*")


def _invalid(token=""):
    return ValueError(tr("无效的原子或坐标「{token}」。", token=str(token)[:90]))


def _number(word, variables):
    clean = word.strip().lower()
    sign = -1.0 if clean.startswith("-") else 1.0
    name = clean.lstrip("+-")
    if name in variables:
        return sign * variables[name]
    if not re.fullmatch(_NUMBER, clean):
        raise _invalid(word)
    value = float(clean.replace("d", "e"))
    if not math.isfinite(value):
        raise _invalid(word)
    return value


def _element(label):
    head = label.split("-", 1)[0].split("(", 1)[0].split("_", 1)[0]
    if not head or re.search(r"(?i)-(?:bq|gh)\b", label):
        raise _invalid(label)
    if head.isdigit():
        if int(head) == 0:
            return None
        el = _el_from_z(int(head))
    else:
        stem = re.match(r"[A-Za-z]+", head)
        if not stem:
            raise _invalid(label)
        if stem[0].upper() == "X":
            return None
        el = _norm_el(stem[0])
    if not el:
        raise _invalid(label)
    return el


def _reference(word, names, count):
    if word.isdigit():
        index = int(word) - 1
    else:
        index = names.get(word.casefold(), -1)
    if index < 0 or index >= count:
        raise _invalid(word)
    return index


def _points(rows, variables, factor):
    labels, positions, atoms, mapping = {}, [], [], {}
    for raw in rows:
        parts = re.sub(r"\([^)]*\)", "", raw).replace(",", " ").split()
        if not parts:
            raise _invalid(raw)
        tag = parts[0]
        el = _element(tag)
        number = len(positions)
        fields = parts[1:]
        # On the third Z-matrix row "1 R 2 A" starts with an atom
        # number, not a Cartesian freeze code. Mixed symbolic Cartesian rows
        # use an explicit 0 before all three coordinates.
        if number == 0:
            internal = not fields
        count = min(number, 3)
        reference_pair = (
            number == 2
            and len(fields) == 4
            and fields[0] == "1"
            and (fields[2] == "2" or labels.get(fields[2].casefold()) == 1)
        )
        if fields and fields[0] == "0" and len(fields) == 4:
            p = np.array([_number(v, variables) for v in fields[1:]])
        elif (
            len(fields) >= 4
            and fields[0] in ("-1", "-2", "0", "1")
            and (
                len(fields) == 4
                and not internal
                and not reference_pair
                or len(fields) >= 5
                and fields[4].upper() in {"H", "M", "L"}
            )
        ):
            p = np.array([_number(v, variables) for v in fields[1:4]])
        elif not number and not fields:
            p = np.zeros(3)
        elif (
            len(fields) == 3
            and not (internal and count == 1 and fields[0] == "0")
            or len(fields) >= 4
            and fields[3].upper() in {"H", "M", "L"}
            and not internal
        ):
            p = np.array([_number(v, variables) for v in fields[:3]])
        else:
            internal = True
            if len(fields) == count * 2 + 1 and fields[0] == "0":
                fields = fields[1:]
            if not count or not (
                len(fields) == count * 2 or count == 3 and len(fields) == 7
            ):
                raise _invalid(raw)
            refs = [_reference(fields[2 * i], labels, number) for i in range(count)]
            values = [_number(fields[2 * i + 1], variables) for i in range(count)]
            if (
                len(set(refs)) != count
                or values[0] <= 0
                or count > 1
                and not 0 <= values[1] <= 180
            ):
                raise _invalid(raw)
            if (
                count == 3
                and np.linalg.norm(
                    np.cross(
                        positions[refs[1]] - positions[refs[0]],
                        positions[refs[2]] - positions[refs[1]],
                    )
                )
                < 1.0e-10
            ):
                raise _invalid(raw)
            mode = int(fields[-1]) if len(fields) == 7 else 0
            if mode not in (-1, 0, 1) or mode and not 0 < values[2] < 180:
                raise _invalid(raw)
            p = _place_zmat_atom(
                positions, *[v for pair in zip(refs, values) for v in pair], chiral=mode
            )
            if mode:
                # An impossible pair of angles must not be silently projected onto the plane.
                center = positions[refs[0]]
                for a, angle in zip(refs[1:], values[1:]):
                    v = positions[a] - center
                    actual = (p - center) @ v / (values[0] * np.linalg.norm(v))
                    if abs(actual - math.cos(math.radians(angle))) > 1.0e-6:
                        raise _invalid(raw)
        if not np.isfinite(p).all():
            raise _invalid(raw)
        positions.append(p)
        key = tag.casefold()
        labels[key] = number if key not in labels else -1
        if el is not None:
            mapping[number + 1] = len(atoms)
            x, y, z = map(float, p * factor)
            atoms.append({"symbol": el, "x": x, "y": y, "z": z})
    if not atoms:
        raise _invalid()
    return atoms, mapping


def _connectivity(lines, mapping):
    bonds = {}
    seen = set()
    for row in lines:
        fields = row.replace(",", " ").split()
        if not fields or len(fields) % 2 == 0 or not fields[0].isdigit():
            raise _invalid(row)
        i = int(fields[0])
        if i in seen or i not in mapping:
            raise _invalid(row)
        seen.add(i)
        for k in range(1, len(fields), 2):
            j = int(fields[k])
            order = _number(fields[k + 1], {})
            if j not in mapping or j == i or order < 0:
                raise _invalid(row)
            pair = tuple(sorted((mapping[i], mapping[j])))
            if pair in bonds and bonds[pair] != order:
                raise _invalid(row)
            bonds[pair] = order
    return [(a, b, order) for (a, b), order in bonds.items()]


def _section(text, number):
    sections = re.split(r"\n[ \t]*\n(?:[ \t]*\n)*", text.replace("\r\n", "\n").strip())
    route = " ".join(sections[0].split())
    if "#" not in route:
        raise _invalid(route)
    info = {"job": number, "geometry": [], "charge": None, "multiplicity": None}
    if re.search(
        r"(?i)\bgeom\s*(?:=\s*)?\(?\s*(?:allcheck|check(?:point)?|step|ngeom)\b", route
    ):
        return info
    if len(sections) < 3:
        return info
    title = " ".join(sections[1].split())
    rows = [x.split("!", 1)[0].strip() for x in sections[2].splitlines()]
    header = _CHARGE.fullmatch(rows[0].replace(",", " ").strip())
    if not header or int(header[2]) < 1:
        raise _invalid(rows[0])
    rows = [line for line in rows[1:] if line]
    info.update(charge=int(header[1]), multiplicity=int(header[2]), title=title)
    if not rows:
        return info
    variables = {}
    rest = sections[3:]
    for i, row in enumerate(rows):
        if re.fullmatch(r"(?i)(?:variables?|constants?)\s*:?", row) or re.match(
            r"^[a-zA-Z]\w*\s*=", row
        ):
            rest = ["\n".join(rows[i:]), *rest]
            rows = rows[:i]
            break
    for block in rest:
        for line in block.splitlines():
            m = re.fullmatch(
                rf"\s*([a-zA-Z]\w*)[\s=,]+({_NUMBER})(?:\s+[-+]?\d+)?\s*",
                line.split("!", 1)[0],
            )
            if m:
                key = m[1].casefold()
                value = _number(m[2], {})
                if variables.setdefault(key, value) != value:
                    raise _invalid(key)
    factor = (
        BOHR
        if re.search(r"(?i)\bunits\s*=?\s*\(?\s*(?:bohrs?|au|a\.u\.)", route)
        else 1.0
    )
    coordinates, mapping = _points(rows, variables, factor)
    info["geometry"] = coordinates
    has_bonds = re.search(
        r"(?i)\bgeom\s*=?\s*(?:connectivity|\([^)]*\bconnectivity\b)", route
    )
    block = next((b for b in rest if re.match(r"^\s*1(?:[\s,]|$)", b)), None)
    if has_bonds and not block:
        raise _invalid("Geom=Connectivity")
    if block and (
        has_bonds
        or len(block.splitlines()) == len(mapping)
        and all(
            re.fullmatch(r"\s*\d+(?:[,\s]+\d+[,\s]+[\d.]+)*\s*", ln)
            for ln in block.splitlines()
        )
    ):
        info["bonds"] = _connectivity(block.splitlines(), mapping)
    return info


def parse_input(text):
    sections = [s for s in _LINK.split(text) if s.strip()]
    jobs = [_section(s, i + 1) for i, s in enumerate(sections)]
    valid = [j for j in jobs if j["geometry"]]
    if not valid:
        raise ValueError(tr("未找到可用的分子坐标。"))
    job = valid[-1]
    result = dict(
        job,
        jobs=jobs,
        frames=[
            dict(
                _to_frame(job["geometry"], job["title"]),
                charge=job["charge"],
                multiplicity=job["multiplicity"],
            )
        ],
        format="gjf",
        program="Gaussian",
        cell=None,
    )
    result.setdefault("bonds", None)
    return result
