"""读取二维分子结构，并生成带显式氢的三维构象。"""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import math
from pathlib import PureWindowsPath
import re
import struct
from xml.etree import ElementTree as ET

import numpy as np
from numpy.typing import NDArray

from core.elements import ELEMENTS, atomic_mass

from . import forcefield
from .chemistry import free_coordination_directions
from .model import Atom, Structure, covalent_radius
from .smiles_3d import _ORGANIC_VALENCES, _bond_length, smiles_to_3d_structure


@dataclass
class Atom2D:
    """二维原子及其形式电荷、显式氢数、同位素和总价态。"""

    symbol: str
    x: float
    y: float
    charge: int = 0
    explicit_h: int | None = None
    isotope: int | None = None
    valence: int | None = None  # None 表示未指定，0 表示零价态。


@dataclass
class Bond2D:
    """键的零基下标、键级，以及从窄端 i 指向 j 的楔键方向。"""

    i: int
    j: int
    order: int
    stereo: int = 0


@dataclass
class Mol2D:
    """二维分子图，可能包含多个连通分量。"""

    atoms: list[Atom2D]
    bonds: list[Bond2D]
    source_format: str = ""
    title: str = ""


_BY_Z = {info["z"]: symbol for symbol, info in ELEMENTS.items()}
_BY_Z.update(enumerate("Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og".split(), 97))
_ELEMENTS = frozenset(_BY_Z.values())
_HYDROGEN_ISOTOPES = {"D": 2, "T": 3}
# 常见元素的平均原子质量取整后可能不同于主同位素的质量数。
_MAJOR_ISOTOPES = {
    "Ni": 58, "Cu": 63, "Zn": 64, "Ga": 69, "Ge": 74, "Se": 80,
    "Br": 79, "Kr": 84, "Rb": 85, "Sr": 88, "Zr": 90, "Mo": 98,
    "Ru": 102, "Pd": 106, "Ag": 107, "Cd": 114, "In": 115, "Sn": 120,
    "Sb": 121, "Te": 130, "Xe": 132, "Ba": 138, "Ce": 140, "Nd": 142,
    "Sm": 152, "Eu": 153, "Gd": 158, "Dy": 164, "Er": 166, "Yb": 174,
    "Hf": 180, "W": 184, "Re": 187, "Os": 192, "Ir": 193, "Pt": 195,
    "Hg": 202, "Tl": 205, "Pb": 208,
}
_MAJOR_ISOTOPES.update(zip(
    (_BY_Z[z] for z in range(97, 119)),
    (247, 251, 252, 257, 258, 259, 266, 267, 268, 269, 270, 269, 277, 281,
     282, 285, 286, 289, 290, 293, 294, 294),
    strict=True,
))
_MOL_ERROR = "无法解析 MDL Molfile 数据。"
_CDXML_ERROR = "无法解析 ChemDraw CDXML 数据。"
_CDX_ERROR = "无法解析 ChemDraw CDX 数据。"
_MDLCT_ERROR = "无法解析 MDLCT 剪贴板数据。"
_GENERIC_GROUP = "包含未定义的通用基团（R、X 等）。"
_MISSING_FRAGMENT = "缩写节点缺少可展开的分子片段。"
_QUERY_ATOM = "包含无法转换为具体元素的查询原子。"
_MOL_VERSION = re.compile(r"\bV(2000|3000)\s*$", re.IGNORECASE)
_MDL_ORDERS = {1: 1, 2: 2, 3: 3, 4: 15, 5: 1, 6: 1, 7: 1, 8: 1}


def _mdl_atom(symbol: str, x: float, y: float) -> Atom2D:
    symbol = symbol.strip('"').capitalize()
    if symbol in _HYDROGEN_ISOTOPES:
        return Atom2D("H", x, y, isotope=_HYDROGEN_ISOTOPES[symbol])
    if symbol not in _ELEMENTS:
        raise ValueError(_QUERY_ATOM)
    return Atom2D(symbol, x, y)


def _v2000_atom(line: str) -> Atom2D:
    try:
        if len(line) < 34 or not line[30].isspace() or not line[31:34].strip():
            raise ValueError
        x, y, _ = (float(line[start:start + 10]) for start in (0, 10, 20))
        symbol = line[31:34].strip()
        mass = int(line[34:36].strip() or "0")
        charge = int(line[36:39].strip() or "0")
        valence = int(line[48:51].strip() or "0")
    except ValueError:
        fields = line.split()
        x, y, _ = map(float, fields[:3])
        symbol = fields[3]
        mass = int(fields[4]) if len(fields) > 4 else 0
        charge = int(fields[5]) if len(fields) > 5 else 0
        valence = int(fields[9]) if len(fields) > 9 else 0
    if not 0 <= valence <= 15:
        raise ValueError(_MOL_ERROR)
    atom = _mdl_atom(symbol, x, y)
    if mass and atom.isotope is None:
        base_mass = _MAJOR_ISOTOPES.get(atom.symbol, round(atomic_mass(atom.symbol)))
        atom.isotope = base_mass + mass
    atom.charge = {1: 3, 2: 2, 3: 1, 5: -1, 6: -2, 7: -3}.get(charge, 0)
    atom.valence = 0 if valence == 15 else valence or None
    return atom


def _v2000_bond(line: str) -> Bond2D:
    try:
        i, j, order = (int(line[start:start + 3]) for start in (0, 3, 6))
        stereo = int(line[9:12].strip() or "0")
    except ValueError:
        i, j, order, stereo, *_ = map(int, [*line.split(), "0"])
    return Bond2D(i - 1, j - 1, _MDL_ORDERS[order], {1: 1, 6: -1}.get(stereo, 0))


def _parse_v2000(lines: list[str]) -> Mol2D:
    counts = lines[3]
    try:
        n_atoms, n_bonds = int(counts[:3]), int(counts[3:6])
    except ValueError:
        n_atoms, n_bonds = map(int, counts.split()[:2])
    atom_end = 4 + n_atoms
    bond_end = atom_end + n_bonds
    if n_atoms < 1 or n_bonds < 0 or bond_end > len(lines):
        raise ValueError(_MOL_ERROR)
    atoms = [_v2000_atom(line) for line in lines[4:atom_end]]
    bonds = [_v2000_bond(line) for line in lines[atom_end:bond_end]]
    seen_charge = False
    for line in lines[bond_end:]:
        fields = line.split()
        if fields[:2] not in (["M", "CHG"], ["M", "ISO"]):
            continue
        count = int(fields[2])
        values = fields[3:]
        if count < 0 or len(values) != 2 * count:
            raise ValueError(_MOL_ERROR)
        is_charge = fields[1] == "CHG"
        if is_charge and not seen_charge:
            for atom in atoms:
                atom.charge = 0
            seen_charge = True
        for index, value in zip(values[::2], values[1::2], strict=True):
            atom_index = int(index)
            if not 1 <= atom_index <= n_atoms:
                raise ValueError(_MOL_ERROR)
            atom = atoms[atom_index - 1]
            if is_charge:
                atom.charge = int(value)
            else:
                atom.isotope = int(value) or None
    return Mol2D(atoms, bonds, "molfile", lines[0].strip())


def _v3000_records(lines: list[str]) -> Iterator[list[str]]:
    pending: list[str] = []
    for line in lines:
        match = re.match(r"^\s*M\s+V30[ \t](.*)$", line)
        if match is None:
            if pending:
                raise ValueError(_MOL_ERROR)
            continue
        record = match[1].rstrip()
        if record.endswith("-"):
            pending.append(record[:-1])
            continue
        records = "".join([*pending, record])
        pending.clear()
        yield records.split()
    if pending:
        raise ValueError(_MOL_ERROR)


def _parse_v3000(lines: list[str]) -> Mol2D:
    atoms: list[Atom2D] = []
    bonds: list[Bond2D] = []
    indices: dict[int, int] = {}
    blocks: list[str] = []
    counts: tuple[int, int] | None = None
    bond_ids: set[int] = set()
    for fields in _v3000_records(lines[4:]):
        kind = fields[0]
        if kind == "BEGIN":
            blocks.append(fields[1])
        elif kind == "END":
            if not blocks or blocks.pop() != fields[1]:
                raise ValueError(_MOL_ERROR)
        elif blocks == ["CTAB"] and kind == "COUNTS":
            counts = int(fields[1]), int(fields[2])
        elif blocks == ["CTAB", "ATOM"]:
            index = int(kind)
            if index < 1 or index in indices:
                raise ValueError(_MOL_ERROR)
            if fields[1].startswith("[") or fields[1] == "NOT":
                raise ValueError(_QUERY_ATOM)
            x, y, _ = map(float, fields[2:5])
            int(fields[5])  # 原子映射号
            props = dict(field.split("=", 1) for field in fields[6:] if "=" in field)
            hcount = int(props.get("HCOUNT", "0"))
            valence = int(props.get("VAL", "0"))
            if hcount < -1 or not -1 <= valence <= 14:
                raise ValueError(_MOL_ERROR)
            atom = _mdl_atom(fields[1], x, y)
            atom.charge = int(props.get("CHG", "0"))
            atom.isotope = int(props.get("MASS", "0")) or atom.isotope
            atom.explicit_h = max(0, hcount) if hcount else None
            atom.valence = max(0, valence) if valence else None
            indices[index] = len(atoms)
            atoms.append(atom)
        elif blocks == ["CTAB", "BOND"]:
            index, order, i, j = map(int, fields[:4])
            if index < 1 or index in bond_ids:
                raise ValueError(_MOL_ERROR)
            bond_ids.add(index)
            cfg = next((int(field[4:]) for field in fields[4:] if field.startswith("CFG=")), 0)
            bonds.append(Bond2D(indices[i], indices[j], _MDL_ORDERS[order], {1: 1, 3: -1}.get(cfg, 0)))
    if blocks or counts != (len(atoms), len(bonds)):
        raise ValueError(_MOL_ERROR)
    return Mol2D(atoms, bonds, "molfile-v3000", lines[0].strip())


def _validate_mol(mol: Mol2D, error: str) -> Mol2D:
    if not mol.atoms:
        raise ValueError(error)
    for atom in mol.atoms:
        if (atom.symbol not in _ELEMENTS or not math.isfinite(atom.x) or not math.isfinite(atom.y)
                or (atom.explicit_h is not None and atom.explicit_h < 0)
                or (atom.valence is not None and atom.valence < 0)
                or (atom.isotope is not None and atom.isotope < 1)):
            raise ValueError(error)
    seen: set[tuple[int, int]] = set()
    for bond in mol.bonds:
        i, j = sorted((bond.i, bond.j))
        if (i < 0 or i == j or j >= len(mol.atoms) or (i, j) in seen
                or bond.order not in (1, 2, 3, 15) or bond.stereo not in (-1, 0, 1)):
            raise ValueError(error)
        seen.add((i, j))
    return mol


def parse_molfile(text: str) -> Mol2D:
    """读取 MDL V2000 或 V3000 连接表，仅取 SDF 的首条记录。"""
    lines = []
    for line in text.removeprefix("\ufeff").splitlines():
        if line.strip() == "$$$$" or line.split() == ["M", "END"]:
            break
        lines.append(line)
    version = _MOL_VERSION.search(lines[3]) if len(lines) > 3 else None
    if version is None:
        raise ValueError(_MOL_ERROR)
    parser = _parse_v3000 if version[1] == "3000" else _parse_v2000
    try:
        return _validate_mol(parser(lines), _MOL_ERROR)
    except (IndexError, KeyError, OverflowError, ValueError) as exc:
        if exc.args in ((_MOL_ERROR,), (_QUERY_ATOM,)):
            raise
        raise ValueError(_MOL_ERROR) from exc


def _decode_text(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_mdlct(data: bytes) -> Mol2D:
    """读取逐行附有单字节长度的 Windows MDLCT 数据。"""
    lines: list[bytes] = []
    offset = 0
    while offset < len(data):
        length = data[offset]
        offset += 1
        if length > len(data) - offset:
            raise ValueError(_MDLCT_ERROR)
        line = data[offset:offset + length]
        if b"\n" in line or b"\r" in line or b"\0" in line:
            raise ValueError(_MDLCT_ERROR)
        lines.append(line)
        offset += length
        if line.strip() == b"$$$$" or line.split() == [b"M", b"END"]:
            break
    try:
        mol = parse_molfile(_decode_text(b"\n".join(lines)))
    except ValueError as exc:
        if exc.args == (_QUERY_ATOM,):
            raise
        raise ValueError(_MDLCT_ERROR) from exc
    mol.source_format = "mdlct"
    return mol


_ABBREVIATIONS = {"Nickname", "Fragment", "GenericNickname", "Unspecified", ""}
_IGNORED_NODES = {"LinkNode", "Anonymous", "AnonymousAlternativeGroup", "ElementList", "ElementListNickname"}
_ECP = "ExternalConnectionPoint"
_WEDGES = {"WedgeBegin": (1, False), "WedgeEnd": (1, True),
           "WedgedHashBegin": (-1, False), "WedgedHashEnd": (-1, True)}
_CHEMDRAW_ORDERS = {"1": 1, "2": 2, "3": 3, "1.5": 15, "aromatic": 15}
_MAX_DEPTH = 64
_ATOM_LABEL = re.compile(r"([A-Z][a-z]?)H(\d*)|H(\d*)([A-Z][a-z]?)")


def _cd_atom(node: ET.Element) -> Atom2D:
    x, y = map(float, node.attrib["p"].split())
    symbol = _BY_Z[int(node.get("Element", "6"))]
    hcount = node.get("NumHydrogens")
    label = node.find("t")
    if label is not None:
        # 原子标签有时将氢数写在文本中，例如 OH 或 H3C。
        match = _ATOM_LABEL.fullmatch("".join(label.itertext()).strip())
        if match is not None:
            label_symbol, count = (match[1], match[2]) if match[1] else (match[4], match[3])
            if label_symbol in _ELEMENTS and ("Element" not in node.attrib or label_symbol == symbol):
                symbol = label_symbol
                if hcount is None:
                    hcount = count or "1"
    return Atom2D(symbol, x, y, int(node.get("Charge", "0")),
                  int(hcount) if hcount is not None else None,
                  int(node.get("Isotope") or "0") or None)


def _translate_fragment(mol: Mol2D, start: int, bond_start: int, attachment: int, point: str) -> None:
    x, y = map(float, point.split())
    atom = mol.atoms[attachment]
    dx, dy = x - atom.x, y - atom.y
    lengths = [math.hypot(mol.atoms[b.i].x - mol.atoms[b.j].x, mol.atoms[b.i].y - mol.atoms[b.j].y)
               for b in mol.bonds[bond_start:]]
    positive = [length for length in lengths if length > 0.0]
    threshold = 0.5 * float(np.median(positive)) if positive else 0.0
    if math.hypot(dx, dy) > threshold:
        for other in mol.atoms[start:]:
            other.x += dx
            other.y += dy


def _expand_fragment(fragment: ET.Element, mol: Mol2D, depth: int = 0) -> list[int]:
    if depth >= _MAX_DEPTH:
        raise ValueError(_CDXML_ERROR)
    node_elements = fragment.findall("n")
    nodes = {node.attrib["id"]: node for node in node_elements}
    if len(nodes) != len(node_elements):
        raise ValueError(_CDXML_ERROR)
    edges = [(bond.attrib["B"], bond.attrib["E"], bond) for bond in fragment.findall("b")]
    incident: dict[str, list[int]] = {id_: [] for id_ in nodes}
    for index, (begin, end, _) in enumerate(edges):
        incident[begin].append(index)
        incident[end].append(index)
    endpoints: dict[tuple[str, int], int] = {}
    for id_, node in nodes.items():
        kind = node.get("NodeType", "")
        inner = node.find("fragment")
        if kind in _IGNORED_NODES or kind == _ECP:
            continue
        indices = incident[id_]
        if inner is not None and kind in _ABBREVIATIONS:
            start, bond_start = len(mol.atoms), len(mol.bonds)
            attachments = _expand_fragment(inner, mol, depth + 1)
            if len(attachments) < len(indices):
                raise ValueError(_CDXML_ERROR)
            if ordering := node.get("BondOrdering"):
                by_id = {edges[i][2].attrib["id"]: i for i in indices}
                indices = [by_id[bond_id] for bond_id in ordering.split()]
                if sorted(indices) != sorted(incident[id_]):
                    raise ValueError(_CDXML_ERROR)
            if attachments and (point := node.get("p")):
                _translate_fragment(mol, start, bond_start, attachments[0], point)
            for index, attachment in zip(indices, attachments):
                endpoints[id_, index] = attachment
        else:
            if kind == "GenericNickname":
                raise ValueError(_GENERIC_GROUP)
            if kind in {"Nickname", "Fragment"}:
                raise ValueError(_MISSING_FRAGMENT)
            atom_index = len(mol.atoms)
            mol.atoms.append(_cd_atom(node))
            for index in indices:
                endpoints[id_, index] = atom_index

    connections: dict[str, list[int]] = {id_: [] for id_, node in nodes.items() if node.get("NodeType") == _ECP}
    for index, (begin, end, bond) in enumerate(edges):
        i, j = endpoints.get((begin, index)), endpoints.get((end, index))
        if i is not None and j is not None:
            order = _CHEMDRAW_ORDERS.get(bond.get("Order", "1").lower(), 1)
            stereo, swap = _WEDGES.get(bond.get("Display", ""), (0, False))
            mol.bonds.append(Bond2D(j, i, order, stereo) if swap else Bond2D(i, j, order, stereo))
        elif i is not None and end in connections:
            connections[end].append(i)
        elif j is not None and begin in connections:
            connections[begin].append(j)
    ordering = fragment.get("ConnectionOrder")
    connection_ids = ordering.split() if ordering else connections
    return [index for id_ in connection_ids for index in connections[id_]]


def _chemdraw_mol(root: ET.Element, source: str, error: str) -> Mol2D:
    if root.tag != "CDXML":
        raise ValueError(error)
    mol = Mol2D([], [], source, root.get("Name", ""))
    stack = [root]
    while stack:
        element = stack.pop()
        if element.tag == "fragment":
            _expand_fragment(element, mol)
        elif element.tag in {"CDXML", "page", "group"}:
            stack.extend(reversed(element))
    return _validate_mol(mol, error)


def _read_cdxml(text: str | bytes) -> Mol2D:
    try:
        root = ET.fromstring(text)
        for element in root.iter():
            element.tag = element.tag.rsplit("}", 1)[-1]
        return _chemdraw_mol(root, "cdxml", _CDXML_ERROR)
    except (ET.ParseError, LookupError, OverflowError, ValueError) as exc:
        if exc.args in ((_GENERIC_GROUP,), (_MISSING_FRAGMENT,), (_CDXML_ERROR,)):
            raise
        raise ValueError(_CDXML_ERROR) from exc


def parse_cdxml(text: str) -> Mol2D:
    """读取 ChemDraw XML，展开含有连接点的缩写片段。"""
    return _read_cdxml(text)


_CDX_MAGIC = b"VjCD0100"
_CDX_MARKERS = (b"\x04\x03\x02\x01", b"\x01\x02\x03\x04")
_CDX_OBJECTS = {0x8000: "CDXML", 0x8001: "page", 0x8002: "group",
                0x8003: "fragment", 0x8004: "n", 0x8005: "b"}
_CDX_NODE_TYPES = {0: "Unspecified", 1: "Element", 2: "ElementList", 3: "ElementListNickname",
                   4: "Nickname", 5: "Fragment", 7: "GenericNickname",
                   8: "AnonymousAlternativeGroup", 12: _ECP, 13: "LinkNode"}
_CDX_DISPLAYS = {3: "WedgedHashBegin", 4: "WedgedHashEnd", 6: "WedgeBegin", 7: "WedgeEnd"}
_CDX_ORDERS = {0x0001: "1", 0x0002: "2", 0x0004: "3", 0x0080: "1.5"}
_CDX_FIELDS = {
    "n": {0x0402: ("Element", "<h"), 0x0420: ("Isotope", "<h"),
          0x042B: ("NumHydrogens", "<H")},
    "b": {0x0604: ("B", "<I"), 0x0605: ("E", "<I")},
}


def _cdx_property(element: ET.Element, tag: int, payload: memoryview) -> None:
    kind = element.tag
    field = _CDX_FIELDS.get(kind, {}).get(tag)
    if field is not None:
        name, fmt = field
        element.set(name, str(struct.unpack(fmt, payload)[0]))
    elif kind == "n" and tag == 0x0200:
        y, x = struct.unpack("<ii", payload)
        element.set("p", f"{x / 65536} {y / 65536}")
    elif kind == "n" and tag == 0x0400:
        value, = struct.unpack("<h", payload)
        element.set("NodeType", _CDX_NODE_TYPES.get(value, str(value)))
    elif kind == "n" and tag == 0x0421:
        charge, = struct.unpack("<i" if len(payload) == 4 else "<b", payload)
        element.set("Charge", str(charge))
    elif kind == "b" and tag == 0x0600:
        order, = struct.unpack("<H", payload)
        element.set("Order", _CDX_ORDERS.get(order, "1"))
    elif kind == "b" and tag == 0x0601:
        display, = struct.unpack("<h", payload)
        element.set("Display", _CDX_DISPLAYS.get(display, ""))
    elif (kind, tag) in {("fragment", 0x0505), ("n", 0x0431)}:
        name = "ConnectionOrder" if kind == "fragment" else "BondOrdering"
        element.set(name, " ".join(str(id_) for (id_,) in struct.iter_unpack("<I", payload)))


def parse_cdx(data: bytes) -> Mol2D:
    """读取小端 ChemDraw CDX，并校验对象嵌套和属性边界。"""
    if len(data) < 28 or not data.startswith(_CDX_MAGIC) or data[8:12] not in _CDX_MARKERS:
        raise ValueError(_CDX_ERROR)
    root = ET.Element("CDXML")
    stack: list[ET.Element | None] = [root]
    view = memoryview(data)
    offset = 28
    try:
        while offset < len(view):
            tag, = struct.unpack_from("<H", view, offset)
            offset += 2
            if tag == 0:
                if len(stack) == 1:
                    if any(view[offset:]):
                        raise ValueError(_CDX_ERROR)
                    break
                stack.pop()
            elif tag & 0x8000:
                id_, = struct.unpack_from("<I", view, offset)
                offset += 4
                if len(stack) > _MAX_DEPTH:
                    raise ValueError(_CDX_ERROR)
                parent, kind = stack[-1], _CDX_OBJECTS.get(tag)
                child = ET.SubElement(parent, kind, id=str(id_)) if parent is not None and kind else None
                stack.append(child)
            else:
                length, = struct.unpack_from("<H", view, offset)
                offset += 2
                if length == 0xFFFF:
                    length, = struct.unpack_from("<I", view, offset)
                    offset += 4
                end = offset + length
                if end > len(view):
                    raise ValueError(_CDX_ERROR)
                if stack[-1] is not None:
                    _cdx_property(stack[-1], tag, view[offset:end])
                offset = end
        if len(stack) != 1:
            raise ValueError(_CDX_ERROR)
        return _chemdraw_mol(root, "cdx", _CDX_ERROR)
    except (struct.error, KeyError, OverflowError, ValueError) as exc:
        if exc.args in ((_CDX_ERROR,), (_GENERIC_GROUP,), (_MISSING_FRAGMENT,)):
            raise
        raise ValueError(_CDX_ERROR) from exc


_MOL_EXTENSIONS = {".mol", ".sdf", ".sd", ".mdl"}
_SMILES_EXTENSIONS = {".smi", ".smiles"}
_SMILES_ATOM = r"(?:Cl|Br|[BCNOPSFIbcnops*]|\[\d*(?:[A-Z][a-z]?|se|as|[bcnops*])[^\[\]\s]*\])"
_SMILES = re.compile(rf"(?=.*{_SMILES_ATOM})(?:{_SMILES_ATOM}|[0-9().=#$:/\\-]|%[0-9]{{2}})+")


def parse_any(data: bytes | str, *, filename: str | None = None) -> Mol2D | str:
    """识别二维化学格式，或返回可交由 SMILES 导入器处理的文本。"""
    extension = PureWindowsPath(filename or "").suffix.lower()
    if isinstance(data, bytes) and (data.startswith(_CDX_MAGIC) or extension == ".cdx"):
        return parse_cdx(data)
    if extension == ".cdx":
        raise ValueError(_CDX_ERROR)
    if isinstance(data, bytes):
        # 交由 XML 解析器处理声明的编码，包含不带 BOM 的 UTF-16 XML。
        if extension == ".cdxml" or re.match(br"<\?xml\b|<CDXML\b", data.lstrip(), re.IGNORECASE):
            return _read_cdxml(data.rstrip(b"\0") if b"\0" not in data[:8] else data)
        if data.startswith((b"<\x00?\x00", b"\x00<\x00?")):
            return _read_cdxml(data)
    try:
        text = _decode_text(data) if isinstance(data, bytes) else data.removeprefix("\ufeff")
    except UnicodeDecodeError as exc:
        raise ValueError("无法解码二维结构文本。") from exc
    stripped = text.strip(" \t\r\n\0")
    if extension == ".cdxml" or re.match(r"<\?xml\b|<CDXML\b", stripped, re.IGNORECASE):
        return parse_cdxml(stripped)
    lines = text.splitlines()
    if len(lines) > 3 and _MOL_VERSION.search(lines[3]):
        return parse_molfile(text)
    if extension in _MOL_EXTENSIONS and isinstance(data, str):
        return parse_molfile(text)
    if extension in _SMILES_EXTENSIONS and stripped:
        stripped = stripped.split(None, 1)[0]
    if extension not in _MOL_EXTENSIONS and _SMILES.fullmatch(stripped):
        return stripped
    if isinstance(data, bytes):
        try:
            return parse_mdlct(data)
        except ValueError as exc:
            if exc.args != (_MDLCT_ERROR,):
                raise
    if extension in _MOL_EXTENSIONS:
        return parse_molfile(text)
    raise ValueError("无法识别二维化学结构格式。")


_VALENCES = {**_ORGANIC_VALENCES, "Si": (4,), "Se": (2, 4, 6), "As": (3, 5)}
_CHARGED_VALENCES = {
    ("B", -1): (4,), ("B", 1): (2,), ("C", -1): (3,), ("C", 1): (3,),
    ("N", -1): (2,), ("N", 1): (4,), ("O", -1): (1,), ("O", 1): (3,),
    ("Si", -1): (3,), ("Si", 1): (3,), ("P", -1): (2, 4), ("P", 1): (4, 6),
    ("As", -1): (2, 4), ("As", 1): (4, 6), ("S", -1): (1, 3, 5),
    ("S", 1): (3, 5), ("Se", -1): (1, 3, 5), ("Se", 1): (3, 5),
    **{(symbol, -1): (0,) for symbol in ("F", "Cl", "Br", "I")},
}
_COORDINATION_GEOMETRIES = {1: "terminal", 4: "tetrahedral", 5: "trigonal_bipyramidal",
                            6: "octahedral", 7: "pentagonal_bipyramidal"}
_Adjacency = list[list[tuple[int, int]]]
_WedgeDepths = dict[int, dict[int, float]]
_ChiralVolumes = list[tuple[list[int], float]]
_MIN_CHIRAL_VOLUME = 1e-8


def _hydrogen_count(atom: Atom2D, orders: list[int]) -> int:
    valence = sum(1.5 if order == 15 else order for order in orders)
    if atom.valence is not None:
        return max(0, math.floor(atom.valence - valence))
    if atom.explicit_h is not None:
        return atom.explicit_h
    if 15 in orders and atom.symbol not in {"B", "C"}:
        return 0
    targets = _CHARGED_VALENCES.get((atom.symbol, atom.charge), _VALENCES.get(atom.symbol, ()))
    return next((math.floor(target - valence) for target in targets if target >= valence), 0)


def _geometry(symbol: str, coordination: int, orders: list[int]) -> str:
    if coordination == 2:
        if 3 in orders or orders.count(2) == 2:
            return "linear"
        return "bent_120" if 2 in orders or 15 in orders else "bent_109"
    if coordination == 3:
        return "trigonal_planar" if 2 in orders or 15 in orders or symbol == "B" else "trigonal_pyramidal"
    return _COORDINATION_GEOMETRIES.get(coordination, "tetrahedral")


def _initial_coordinates(mol: Mol2D, adjacency: _Adjacency, hydrogens: list[int],
                         wedges: _WedgeDepths, rng: np.random.Generator) -> NDArray[np.float64]:
    coords = np.array([(atom.x, atom.y, 0.0) for atom in mol.atoms], dtype=float)
    coords -= coords.mean(axis=0)
    if mol.source_format in {"cdxml", "cdx"}:
        coords[:, 1] *= -1
    lengths = [float(np.linalg.norm(coords[b.i] - coords[b.j])) for b in mol.bonds]
    heavy = [length for bond, length in zip(mol.bonds, lengths, strict=True)
             if length > 0.0 and "H" not in (mol.atoms[bond.i].symbol, mol.atoms[bond.j].symbol)]
    sample = heavy or [length for length in lengths if length > 0.0]
    if sample:
        coords *= 1.45 / float(np.median(sample))

    # 各窄端的局部深度以其邻域平均值为基准。共用宽端的深度可抵消，
    # 此时两侧中心及其其余配体仍具有各自的相对位移。
    seed_counts = np.zeros(len(coords), dtype=int)
    for i, depths in wedges.items():
        indices = [i, *(j for j, _ in adjacency[i])]
        local = np.array([depths.get(j, 0.0) for j in indices])
        coords[indices, 2] += local - local.mean()
        seed_counts[indices] += 1
    np.divide(coords[:, 2], seed_counts, out=coords[:, 2], where=seed_counts > 0)
    direction = 1
    for i, (atom, neighbors, count) in enumerate(zip(mol.atoms, adjacency, hydrogens, strict=True)):
        orders = [order for _, order in neighbors]
        if (not seed_counts[i] and atom.symbol != "H" and len(neighbors) + count >= 2
                and all(order == 1 for order in orders)
                and _geometry(atom.symbol, len(neighbors) + count, orders) != "trigonal_planar"):
            coords[i, 2] = direction * rng.uniform(0.08, 0.12)
            direction *= -1
    return coords


def _remove_extra_bonds(structure: Structure, explicit: dict[tuple[int, int], int]) -> None:
    for bond in structure.bonds():
        if (bond.i, bond.j) not in explicit:
            structure.remove_bond(bond.i, bond.j)


def _signed_volume(points: NDArray[np.float64]) -> float:
    return float(np.linalg.det(points[:3] - points[3]))


def _chiral_volumes(coords: NDArray[np.float64], neighbors: list[list[int]],
                    wedges: _WedgeDepths) -> _ChiralVolumes:
    volumes = []
    for i, depths in wedges.items():
        indices = neighbors[i]
        if len(indices) == 3:
            indices = [*indices, i]
        if len(indices) != 4:
            continue
        local = coords[indices]
        if all(j < len(neighbors) for j in indices):
            # 等长投影保留绘图的键方向，避免三根平面键的端点恰好共线时丢失构型。
            xy = local[:, :2]
            xy -= coords[i, :2]
            lengths = np.linalg.norm(xy, axis=1, keepdims=True)
            np.divide(xy, lengths, out=xy, where=lengths > 0.0)
        local[:, 2] = [depths.get(j, 0.0) if j < len(neighbors) else coords[j, 2] - coords[i, 2]
                       for j in indices]
        volume = _signed_volume(local)
        if abs(volume) > _MIN_CHIRAL_VOLUME:
            volumes.append((indices, volume))
    return volumes


def _preserves_stereo(coords: NDArray[np.float64], volumes: _ChiralVolumes) -> bool:
    return all(math.copysign(1.0, volume) * _signed_volume(coords[indices]) > _MIN_CHIRAL_VOLUME
               for indices, volume in volumes)


def _resolve_stereo_seed(coords: NDArray[np.float64], volumes: _ChiralVolumes) -> None:
    # XY 固定时，有向体积是各配体 Z 坐标的线性函数。只在局部构型合并后
    # 出现反转或退化时，沿各约束的梯度校正深度。
    constraints = []
    error = "无法根据楔形键生成一致的立体构型。"
    for indices, volume in volumes:
        points = coords[indices]
        x, y = (points[:3, :2] - points[3, :2]).T
        areas = x[[1, 2, 0]] * y[[2, 0, 1]] - y[[1, 2, 0]] * x[[2, 0, 1]]
        gradient = np.append(areas, -areas.sum()) * math.copysign(1.0, volume)
        norm_sq = float(gradient @ gradient)
        if not norm_sq:
            raise ValueError(error)
        constraints.append((indices, gradient, norm_sq, abs(volume)))

    for _ in range(32):
        for indices, gradient, norm_sq, target in constraints:
            current = float(gradient @ coords[indices, 2])
            if current <= _MIN_CHIRAL_VOLUME:
                coords[indices, 2] += (target - current) / norm_sq * gradient
        if _preserves_stereo(coords, volumes):
            return
    raise ValueError(error)


def mol2d_to_structure(mol: Mol2D) -> Structure:
    """按绘图比例构造三维坐标、补氢，并弛豫楔键限定的构型。"""
    _validate_mol(mol, "二维分子图包含无效的原子或化学键。")
    adjacency: _Adjacency = [[] for _ in mol.atoms]
    wedges: _WedgeDepths = {}
    for b in mol.bonds:
        adjacency[b.i].append((b.j, b.order))
        adjacency[b.j].append((b.i, b.order))
        if b.stereo:
            length = _bond_length(mol.atoms[b.i].symbol, mol.atoms[b.j].symbol, b.order)
            wedges.setdefault(b.i, {})[b.j] = b.stereo * 0.75 * length
    hydrogens = [_hydrogen_count(atom, [order for _, order in neighbors])
                 for atom, neighbors in zip(mol.atoms, adjacency, strict=True)]
    rng = np.random.default_rng(0x5A17)
    coords = _initial_coordinates(mol, adjacency, hydrogens, wedges, rng)
    structure = Structure([Atom(atom.symbol, *map(float, point))
                           for atom, point in zip(mol.atoms, coords, strict=True)])
    explicit: dict[tuple[int, int], int] = {}
    for bond in mol.bonds:
        structure.add_bond(bond.i, bond.j, bond.order)
        explicit[min(bond.i, bond.j), max(bond.i, bond.j)] = bond.order

    neighbors_3d = [[j for j, _ in neighbors] for neighbors in adjacency]
    for i, (atom, neighbors, count) in enumerate(zip(mol.atoms, adjacency, hydrogens, strict=True)):
        if not count:
            continue
        occupied = [coords[j] - coords[i] for j, _ in neighbors]
        if i in wedges:
            for direction, (j, _) in zip(occupied, neighbors, strict=True):
                direction[2] = wedges[i].get(j, 0.0)
        geom = _geometry(atom.symbol, len(neighbors) + count, [order for _, order in neighbors])
        directions = free_coordination_directions(geom, occupied)
        length = max(0.95, covalent_radius(atom.symbol) + covalent_radius("H"))
        for h in range(count):
            direction = np.asarray(directions[h]) if h < len(directions) else rng.normal(size=3)
            point = coords[i] + length * direction / np.linalg.norm(direction)
            j = structure.add_atom("H", *map(float, point))
            structure.add_bond(i, j)
            explicit[i, j] = 1
            neighbors_3d[i].append(j)

    original = np.array([a.position for a in structure.atoms])
    volumes = _chiral_volumes(original, neighbors_3d, wedges)
    if not _preserves_stereo(original, volumes):
        _resolve_stereo_seed(original, volumes)
        for atom, z in zip(structure.atoms, original[:, 2], strict=True):
            atom.z = float(z)
    _remove_extra_bonds(structure, explicit)
    if structure.n_atoms >= 2:
        try:
            relaxed = forcefield.optimize(structure, indices=None, ff="OV_UFF", max_iters=600)
            final = np.array([a.position for a in relaxed.atoms])
            # 有向体积过零表示立体构型反转或退化，保留原始构象。
            if (final.shape == original.shape and np.isfinite(final).all()
                    and _preserves_stereo(final, volumes)):
                for (i, j), order in explicit.items():
                    relaxed.add_bond(i, j, order)
                # 力场改变距离后可能出现新的近邻，仍以输入连接表为准。
                _remove_extra_bonds(relaxed, explicit)
                structure = relaxed
        except Exception:  # noqa: BLE001
            pass
    structure.translate(*(-value for value in structure.center()))
    structure.net_charge = int(sum(atom.charge for atom in mol.atoms))
    return structure


def import_2d(data: bytes | str, *, filename: str | None = None) -> tuple[Structure, Mol2D | None]:
    """导入二维绘图或 SMILES，返回三维结构及可用的二维分子图。"""
    result = parse_any(data, filename=filename)
    if isinstance(result, str):
        return smiles_to_3d_structure(result), None
    return mol2d_to_structure(result), result


# ---------------------------------------------------------------- 剪贴板结构探测（ChemDraw / Molfile / SMILES / XYZ）

_ORGANIC_SMILES_CHARS = frozenset("BCNOSPFIBrcnosp=")
_SMILES_ATOM_RE = re.compile(_SMILES_ATOM)


def detect_3d_molfile(text: str) -> bool:
    """判断 MDL Molfile / SDF 文本是否为真正包含非平面 Z 坐标（或显式 3D 标记）的三维结构。"""
    lines = text.splitlines()
    if len(lines) >= 2 and len(lines[1]) >= 22 and lines[1][20:22].strip().upper() == "3D":
        return True
    try:
        from parsing.structure_formats import parse_structure_text
        res = parse_structure_text(text, ext=".mol")
        ats = (res.get("frames") or [{}])[0].get("atoms") or []
    except Exception:  # noqa: BLE001
        return False
    if len(ats) < 2:
        return False
    zs = [float(a["z"]) for a in ats]
    return (max(zs) - min(zs)) > 1e-3


def _is_plausible_clipboard_smiles(text: str) -> str | None:
    """严格判别单行文本是否为真实 SMILES（避免将普通英文词、路径、句子或文件名误判为 SMILES）。"""
    s = (text or "").strip()
    if not s or "\n" in s or "\r" in s:
        return None
    parts = s.split()
    if len(parts) > 2:
        return None
    tok = parts[0]
    if len(tok) < 2 or len(tok) > 512:
        return None
    low = tok.lower()
    if "\\" in tok or "://" in low or low.startswith(("http", "file:", "/", "c:", "d:")):
        return None
    if re.search(r"\.[a-z0-9]{1,5}$", low):
        return None
    if " " in tok or any(ord(c) > 127 for c in tok):
        return None
    has_syntax = any(c in tok for c in "=#()[]123456789")
    if not has_syntax:
        # 无环号/键级/括号时，拒绝仅 2 字母的常见词/元素歧义词（如 No/Co/In/CN/CO/ON），要求 >= 3 原子纯有机链
        if len(tok) < 3 or any(c not in _ORGANIC_SMILES_CHARS for c in tok):
            return None
    if not _SMILES.fullmatch(tok):
        return None
    atom_tokens = _SMILES_ATOM_RE.findall(tok)
    if len(atom_tokens) < 2:
        return None
    return tok


def parse_clipboard_payloads(
    payloads: dict[str, bytes] | None,
    text: str = "",
) -> tuple[str, bytes | str] | None:
    """从剪贴板 MIME 字典与纯文本中识别化学结构，返回 ``(kind, payload)``。

    ``kind`` 取值：``cdx`` / ``cdxml`` / ``mdlct`` / ``mol2d`` / ``mol3d`` / ``xyz`` / ``smiles``；
    未检测到化学结构则返回 ``None``。
    """
    norm: dict[str, bytes] = {}
    for k, v in (payloads or {}).items():
        if v:
            norm[str(k).lower()] = bytes(v)

    # 1. 原生 ChemDraw CDX
    for k, raw in norm.items():
        if "chemdraw interchange format" in k or k in ("cdx", "application/x-cdx") or raw.startswith(b"VjCD0100"):
            return ("cdx", raw)

    # 2. CDXML XML
    for k, raw in norm.items():
        if "cdxml" in k or b"<CDXML" in raw[:2048]:
            try:
                parse_cdxml(raw)
                return ("cdxml", raw)
            except Exception:  # noqa: BLE001
                pass

    # 3. MDLCT / Molfile 二进制流
    for k, raw in norm.items():
        if "mdlct" in k:
            try:
                parse_mdlct(raw)
                return ("mdlct", raw)
            except Exception:  # noqa: BLE001
                pass
    for k, raw in norm.items():
        if "molfile" in k:
            txt_raw = raw.decode("utf-8", errors="replace")
            if "V2000" in txt_raw or "V3000" in txt_raw or "M  END" in txt_raw:
                return ("mol3d" if detect_3d_molfile(txt_raw) else "mol2d", txt_raw)

    # 4. 纯文本：Molfile/SDF -> CDXML -> 多原子 XYZ -> SMILES
    txt = text or ""
    stripped = txt.strip()
    if not stripped:
        return None
    up = stripped.upper()
    if "V2000" in up or "V3000" in up or "M  END" in up:
        try:
            mol2d = parse_molfile(txt)
            if mol2d.atoms:
                return ("mol3d" if detect_3d_molfile(txt) else "mol2d", txt)
        except Exception:  # noqa: BLE001
            pass
    if "<CDXML" in stripped:
        try:
            parse_cdxml(stripped)
            return ("cdxml", stripped)
        except Exception:  # noqa: BLE001
            pass
    if "\n" in stripped:
        lines = stripped.splitlines()
        head_toks = lines[0].split()
        if head_toks and head_toks[0].isdigit() and int(head_toks[0]) >= 2:
            try:
                from parsing.structure_formats import parse_structure_text
                res = parse_structure_text(txt, ext=".xyz")
                ats = (res.get("frames") or [{}])[0].get("atoms") or []
                if len(ats) == int(head_toks[0]):
                    return ("xyz", txt)
            except Exception:  # noqa: BLE001
                pass
    smi = _is_plausible_clipboard_smiles(stripped)
    if smi:
        return ("smiles", smi)
    return None


def read_clipboard_structure(clipboard) -> tuple[str, bytes | str] | None:
    """从 Qt QClipboard 读取可识别的化学结构（支持 ChemDraw / Molfile / CDXML / SMILES / XYZ）。"""
    if clipboard is None:
        return None
    md = clipboard.mimeData()
    if md is None:
        return None
    payloads: dict[str, bytes] = {}
    for fmt in md.formats():
        fl = str(fmt).lower()
        if any(tag in fl for tag in ("chemdraw", "cdx", "cdxml", "mdlct", "molfile")):
            try:
                raw = bytes(md.data(fmt))
            except Exception:  # noqa: BLE001
                raw = b""
            if raw:
                payloads[str(fmt)] = raw
    text = ""
    try:
        text = md.text() or ""
    except Exception:  # noqa: BLE001
        text = ""
    return parse_clipboard_payloads(payloads, text)

