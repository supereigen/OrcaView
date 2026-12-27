"""Lossless ORCA Cartesian centres. Internal coordinates are always in angstroms."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re

from .elements import ELEMENTS
from .orca_syntax import uncomment
from .i18n import tr
from .textio import read_text

BOHR = 0.529177210903
HEADER = re.compile(
    r"(?im)^[ \t]*\*[ \t]*(xyzfile|xyz)[ \t]+([-+]?\d+)[ \t]+(\d+)(?:[ \t]+([^\r\n]+))?[ \t]*\r?$"
)
INPUT_HEADER = re.compile(HEADER.pattern.replace("xyzfile|xyz","xyzfile|xyz|int"))
NEW_JOB = re.compile(r"(?im)^[ \t]*\$new_job\b")
_LABEL = re.compile(r"(?i)([a-z]{1,3})(:)?(?:\(\s*(\d+)\s*\))?(:)?")
_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
ROW = re.compile(
    rf"(?i)[ \t]*({_LABEL.pattern.replace('(?i)', '')})[ \t]+({_NUMBER})[ \t]+({_NUMBER})[ \t]+({_NUMBER})(?=[ \t\r\n]|$)"
)
_PROPERTY = re.compile(rf"(?i)\b([mz])\s*=\s*({_NUMBER})(?![\w.])")
_BASIS = re.compile(r"(?i)(?:new(?:gto|aux[\w/]*|ecp|cabs)|del(?:gto|ecp)|nucgrad)\b")


class MissingCoordinates(ValueError):
    def __init__(self, path):
        self.path = Path(path)
        super().__init__(tr("找不到坐标文件「{path}」。", path=self.path))


class InvalidCoordinate(ValueError):
    def __init__(self, line, token):
        self.line = line
        self.token = token
        self.detail = tr("无效的原子或坐标「{token}」。", token=token)
        super().__init__(tr("第 {n} 行 · {detail}", n=line, detail=self.detail))


def scale(text):
    """Factor from a single job's declared units to angstroms, ignoring comments."""
    unit = "angs"
    for raw in text.splitlines():
        line = uncomment(raw).strip()
        if line.startswith("!"):
            for word in line.lstrip("!").lower().split():
                if word in ("angs", "angstrom", "bohrs", "bohr"):
                    unit = word
    block = re.search(r"(?ims)^\s*%coords\b(.*?)(?:\bend\b|\Z)", uncomment(text))
    if block and (match := re.search(r"(?i)\bunits\s*=?\s*(angs?|bohrs?)\b", block[1])):
        unit = match[1].lower()
    return BOHR if unit.startswith("bohr") else 1.0


def element(label):
    match = _LABEL.fullmatch(str(label).strip())
    return match[1].capitalize() if match else ""


def ghost(label):
    return ":" in str(label)


def number(v):
    return float(v.replace("D", "E").replace("d", "e"))


@dataclass(frozen=True)
class Center:
    symbol: str
    label: str
    fragment: int | None
    ghost: bool
    nuclear_charge: float
    mass: float | None
    annotation: str
    xyz: tuple[float, float, float]
    line: int


def parse_row(raw, index, factor=1.0):
    line = uncomment(raw).rstrip()
    match = ROW.match(line)
    if not match or match[2].capitalize() not in ELEMENTS or (match[3] and match[5]):
        raise InvalidCoordinate(index, line.strip()[:90])
    xyz = tuple(number(match[j]) * factor for j in (6, 7, 8))
    symbol = match[2].capitalize()
    suffix = line[match.end() :].strip()
    props = {}
    pos = 0
    while pos < len(suffix):
        if _BASIS.match(suffix, pos):
            break
        item = _PROPERTY.match(suffix, pos)
        if not item or item[1].lower() in props:
            raise InvalidCoordinate(index, suffix[pos : pos + 80])
        props[item[1].lower()] = number(item[2])
        pos = item.end()
        while pos < len(suffix) and suffix[pos] in " \t,":
            pos += 1
    if not all(math.isfinite(v) for v in (*xyz, *props.values())) or props.get("m", 1) <= 0:
        raise InvalidCoordinate(index, line.strip()[:90])
    is_ghost = ghost(match[1])
    z = 0.0 if is_ghost else props.get("z", float(ELEMENTS[symbol]["z"]))
    return Center(
        symbol,
        match[1],
        int(match[4]) if match[4] else None,
        is_ghost,
        z,
        props.get("m"),
        suffix[:pos].strip(", "),
        xyz,
        index,
    )


def inline(text, header=None):
    header = header or HEADER.search(text)
    if not header or header[1].lower() != "xyz":
        return []
    factor = scale(NEW_JOB.split(text[: header.start()])[-1])
    start = text.count("\n", 0, header.start()) + 1
    centers = []
    basis = False
    for num, raw in enumerate(text[header.end() :].splitlines(), start):
        value = uncomment(raw).strip()
        if not value:
            continue
        if value.startswith("*"):
            if centers and not basis:
                return centers
            raise InvalidCoordinate(num, value)
        if basis or (centers and _BASIS.match(value)):
            basis = not bool(re.search(r"(?i)\bend\s*$", value))
            continue
        centers.append(parse_row(raw, num, factor))
        ending = value[ROW.match(value).end() :].strip()
        basis = bool(_BASIS.search(ending) and not re.search(r"(?i)\bend\s*$", ending))
    raise ValueError(tr("坐标段缺少结束符 *。"))


def input_meta(text):
    part = uncomment(NEW_JOB.split(text.lstrip("\ufeff"), 1)[0])
    header = INPUT_HEADER.search(part)
    routes = [line.lstrip("!").strip() for raw in part.splitlines()
              if (line:=raw.strip()).startswith("!")]
    return dict(route=" ".join(routes),charge=int(header[2]) if header else None,
                multiplicity=int(header[3]) if header else None)


def _internal(text,header):
    """ORCA numeric 1-based distance, angle and signed dihedral references."""
    import numpy as np
    from dataclasses import replace
    rows=[]
    coords=[]
    factor=scale(text)
    for line_no, raw in enumerate(text[header.end():].splitlines(),text.count("\n",0,header.end())+1):
        parts=uncomment(raw).split()
        if not parts:
            continue
        if parts==["*"] and rows:
            return rows
        i=len(coords)
        try:
            if len(parts)!=7 or not element(parts[0]):
                raise ValueError
            refs=[int(v) for v in parts[1:4]]
            used=min(3,i)
            if (len(set(refs[:used]))!=used or any(k<1 or k>i for k in refs[:used])
                    or any(refs[used:])):
                raise ValueError
            length,angle,dihedral=map(number,parts[4:])
            if not all(math.isfinite(x) for x in (length,angle,dihedral)) or (i and length<=0) or not 0<=angle<=180:
                raise ValueError
            point=np.zeros(3)
            if i:
                origin=coords[refs[0]-1]
                direction=np.array([1.,0.,0.])
                if i>=2:
                    axis=coords[refs[1]-1]-origin
                    if np.linalg.norm(axis)<1.e-10:
                        raise ValueError
                    axis=axis/np.linalg.norm(axis)
                    w=coords[refs[2]-1]-origin if i>=3 else np.array([0.,1.,0.])
                    w=w-axis*np.dot(w,axis)
                    a,d=map(math.radians,(angle,dihedral))
                    if np.linalg.norm(w)<1.e-10:
                        if abs(math.sin(a))>1.e-8:
                            raise ValueError
                        direction=axis*math.cos(a)
                    else:
                        w=w/np.linalg.norm(w)
                        direction=axis*math.cos(a)+math.sin(a)*(w*math.cos(d)-np.cross(axis,w)*math.sin(d))
                point=origin+length*factor*direction
            atom=parse_row(parts[0]+" 0 0 0",line_no)
            rows.append(replace(atom,xyz=tuple(map(float,point))))
            coords.append(point)
        except (IndexError,TypeError,ValueError,OverflowError) as exc:
            raise InvalidCoordinate(line_no,raw[:96]) from exc
    raise ValueError(tr("坐标段缺少结束符 *。"))


def read_centers(text, base_dir=None, *, replacement=None):
    text = NEW_JOB.split(text.lstrip("\ufeff"), 1)[0]
    header = INPUT_HEADER.search(uncomment(text))
    if not header:
        raise ValueError(tr("未找到 * xyz、* int 或 * xyzfile 坐标段。"))
    if header[1].lower()=="int":
        return _internal(text,header)
    if header[1].lower() == "xyz":
        return inline(text, header)
    ref = (header[4] or "").strip()
    if ref[:1] in ("'", '"'):
        ref = ref[1:].split(ref[0], 1)[0]
    else:
        ref = uncomment(ref).strip()
    if not ref:
        raise ValueError(tr("* xyzfile 缺少坐标文件名。"))
    path = Path(replacement) if replacement else Path(base_dir or ".") / ref
    if not path.is_file():
        raise MissingCoordinates(path)
    lines = read_text(path)[0].lstrip("\ufeff").splitlines()
    rows = []
    index = 0
    factor = scale(text)
    while index < len(lines):
        if not lines[index].strip():
            index += 1
            continue
        if not lines[index].strip().isdigit() or not 1 <= int(lines[index]) <= len(lines) - index - 2:
            raise InvalidCoordinate(index + 1, lines[index][:90])
        last = index + 2 + int(lines[index])
        rows = [parse_row(lines[i], i + 1, factor) for i in range(index + 2, last)]
        index = last
    if not rows:
        raise ValueError(tr("xyz 文件为空"))
    return rows


def attributes(centers):
    if not centers:
        return {}
    return {
        "xyz_labels": [c.label for c in centers],
        "xyz_annotations": [c.annotation for c in centers],
        "nuclear_charges": [c.nuclear_charge for c in centers],
        "isotope_masses": [c.mass for c in centers],
    }


def fields(info, symbols):
    labels = info.get("xyz_labels") or []
    annotations = info.get("xyz_annotations") or []
    if [element(label) for label in labels] != list(symbols):
        if any(
            str(label) != element(label) and (ghost(label) or "(" in label) for label in labels
        ) or any(annotations):
            raise ValueError(tr("原子顺序或元素已改变，请核对片段、虚中心与同位素。"))
        return list(symbols), [""] * len(symbols)
    return labels, annotations or [""] * len(symbols)


def attach(structure, centers):
    for atom, center in zip(structure.atoms, centers, strict=True):
        atom.center = center
    structure.input_metadata = attributes(centers)
    return structure


def replace_xyz(text, symbols, coords, previous=None):
    """Patch numeric spans only. Keep original labels, atom options, precision and comments."""
    first = NEW_JOB.split(text, 1)[0]
    header = HEADER.search(first)
    if not header or header[1].lower() != "xyz":
        return None
    centers = inline(first, header)
    factor = scale(first)
    if [r.symbol for r in centers] != list(symbols) or len(centers) != len(coords):
        return None
    lines = text.splitlines(keepends=True)
    for i, (row, vec) in enumerate(zip(centers, coords)):
        line = lines[row.line - 1]
        m = ROW.match(line)
        if not m or len(vec) != 3:
            return None
        for axis in (2, 1, 0):
            value = float(vec[axis])
            if not math.isfinite(value):
                raise InvalidCoordinate(row.line, str(value))
            if previous is not None and abs(value - previous[i][axis + 1]) < 1e-8:
                continue
            if abs(row.xyz[axis] - value) > 1e-11:
                start, end = m.span(6 + axis)
                line = line[:start] + f"{value / factor:.10f}" + line[end:]
        lines[row.line - 1] = line
    return "".join(lines)


def restore_centers(structure, metadata):
    """Bind special centres to individual editor atoms before sorting or deletion."""
    if not metadata or not metadata.get("xyz_labels"):
        return
    symbols = [a.symbol for a in structure.atoms]
    labels, suffixes = fields(metadata, symbols)
    for i, (atom, label, tail) in enumerate(zip(structure.atoms, labels, suffixes, strict=True)):
        atom.center = parse_row(f"{label} 0 0 0 {tail}", i + 1)
    structure.input_metadata = dict(metadata)


def editor_metadata(structure, original):
    """Follow atoms through deletion and reordering, never recover by a row number."""
    if not hasattr(structure, "input_metadata") and not any(getattr(a,"center",None) for a in structure.atoms):
        return original or {}
    result = dict(original or {})
    centers = []
    for i, atom in enumerate(structure.atoms):
        center = getattr(atom, "center", None)
        if center is None or center.symbol != atom.symbol:
            center = parse_row(f"{atom.symbol} 0 0 0", i + 1)
        centers.append(center)
    for field in ("xyz_labels", "isotope_masses", "xyz_annotations", "nuclear_charges"):
        result.pop(field, None)
    result.update(attributes(centers))
    return result


def physical_indices(symbols, meta):
    labels = meta.get("xyz_labels") or []
    if len(labels) == len(symbols) and all(element(l) == s for s, l in zip(symbols, labels)):
        return [i for i, label in enumerate(labels) if not ghost(label)]
    return list(range(len(symbols)))
