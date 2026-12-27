# -*- coding: utf-8 -*-
"""parsing.structure_formats —— 全量常见三维分子/晶体结构文件解析器。

支持格式：
- XYZ / 多帧轨迹 / Tinker XYZ（.xyz / .trj）
- Chem3D 笛卡尔类型表（.cc1 / .cc2）
- MDL Molfile V2000 / V3000 与多帧 SDF（.mol / .sdf / .sd / .mdl）
- Tripos MOL2（.mol2）
- Protein Data Bank 多帧与 CONECT（.pdb / .ent）
- CIF / mmCIF 含折叠行、分数坐标与晶胞向量（.cif / .mmcif）
- Chemical Markup Language（.cml）
- Gaussian 输入（.gjf / .com，笛卡尔与 Z-矩阵）
- GAMESS 输入 $DATA（.inp）
- Schrödinger Maestro（.mae）
- Chem3D XML 与二进制（.c3xml / .c3d / .c3t）
- Alchemy（.alc）、Chem3D CT（.ct）、MacroModel（.mcm）
- Polygen ChemNote（.msm）、SMD（.smd）、SML（.sml）
- MOPAC 笛卡尔与内坐标（.mop / .mopin）
- Chem3D / Tinker MM2 内坐标（.int）
- GROMACS（.gro，nm 自动换算 Å）
- VASP（.vasp / POSCAR / CONTCAR）
- 含 3D 坐标的 ChemDraw XML（.cdxml，xyz 属性）

依赖边界：仅依赖 core.elements、core.textio、numpy 与 Python 标准库。
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET

import numpy as np

from core.elements import ELEMENTS
from core.i18n import tr
from core.textio import read_text

# 标准原子序数 -> 元素符号
_Z_TO_SYMBOL: dict[int, str] = {int(v["z"]): sym for sym, v in ELEMENTS.items()}
_ELM_UPPER: dict[str, str] = {sym.upper(): sym for sym in ELEMENTS}

SUPPORTED_STRUCTURE_EXTS: tuple[str, ...] = (
    ".xyz", ".trj", ".cc1", ".cc2",
    ".mol", ".sdf", ".sd", ".mdl",
    ".mol2", ".pdb", ".ent", ".cif", ".mmcif", ".cml",
    ".gjf", ".com", ".mae",
    ".c3xml", ".c3d", ".c3t",
    ".alc", ".ct", ".mcm", ".msm", ".smd", ".sml",
    ".mop", ".mopin", ".int",
    ".gro", ".vasp",
)
STRUCTURE_2D_EXTS: tuple[str, ...] = (".cdxml", ".cdx")
SUPPORTED_STRUCTURE_FILENAMES: frozenset[str] = frozenset({"POSCAR", "CONTCAR"})

_FLOAT_RE = re.compile(r"^[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?$")
_SML_COORD_Z_ELM_RE = re.compile(r"^([-+]?\d+(?:\.\d*)?)([A-Za-z]{1,2})$")


def _fnum(tok: str) -> float:
    return float(tok.strip().replace("D", "E").replace("d", "e"))


_LATE_ELEMENTS = "BK CF ES FM MD NO LR RF DB SG BH HS MT DS RG CN NH FL MC LV TS OG".split()


class UnsupportedElement(ValueError):
    """A recognized chemical identity must never fall through to bare coordinates."""


def _norm_el(tok: str | None) -> str | None:
    if not tok:
        return None
    s = re.sub(r"[^A-Za-z]", "", str(tok).strip())
    if not s:
        return None
    if s.upper() in _ELM_UPPER:
        return _ELM_UPPER[s.upper()]
    if s.upper() in _LATE_ELEMENTS:
        raise UnsupportedElement(tr("暂不支持元素 {symbol}。",symbol=s.capitalize()))
    return None


def _el_from_z(z_val: int | float) -> str | None:
    try:
        z = int(round(float(z_val)))
    except (TypeError, ValueError):
        return None
    if 97 <= z <=118:
        raise UnsupportedElement(tr("暂不支持元素 {symbol}。",symbol=_LATE_ELEMENTS[z-97].capitalize()))
    return _Z_TO_SYMBOL.get(z)


def _norm_bond_order(raw: int | float | str) -> int:
    s = str(raw).strip().upper()
    if s in ("AR", "AROMATIC", "4"):
        return 4
    if s in ("2", "DOUBLE", "DB"):
        return 2
    if s in ("3", "TRIPLE", "TR"):
        return 3
    try:
        v = int(float(s))
        return max(1, min(4, v))
    except ValueError:
        return 1


def _to_frame(atoms: list[dict], comment: str = "") -> dict:
    return {"comment": comment, "atoms": atoms}


# ---------------------------------------------------------------- 通用 NeRF / Chiral 内坐标与晶胞矩阵

def _place_zmat_atom(
    coords: list[np.ndarray],
    a1: int,
    r: float,
    a2: int | None = None,
    ang_deg: float | None = None,
    a3: int | None = None,
    val_deg: float | None = None,
    chiral: int = 0,
) -> np.ndarray:
    """将单步内坐标（标准 NeRF 二面角或 MM2/Tinker 双键角手性定义）转为笛卡尔坐标。"""
    if a1 < 0 or a1 >= len(coords):
        return np.zeros(3, dtype=np.float64)
    p1 = coords[a1]
    if a2 is None or ang_deg is None or a2 < 0 or a2 >= len(coords):
        return p1 + np.array([r, 0.0, 0.0], dtype=np.float64)
    p2 = coords[a2]
    v12 = p2 - p1
    n12 = float(np.linalg.norm(v12))
    u12 = v12 / n12 if n12 > 1e-12 else np.array([1.0, 0.0, 0.0], dtype=np.float64)
    th = math.radians(float(ang_deg))

    if a3 is None or val_deg is None or a3 < 0 or a3 >= len(coords):
        # 仅知一个键角（第 3 个原子），放置在 XY 平面
        perp = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        if abs(float(np.dot(u12, perp))) > 0.9:
            perp = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        ortho = np.cross(u12, perp)
        ortho /= float(np.linalg.norm(ortho))
        return p1 + r * (math.cos(th) * u12 + math.sin(th) * ortho)

    p3 = coords[a3]
    if chiral != 0:
        # MM2/Tinker 双键角模式：ang_deg = angle(self-a1-a2), val_deg = angle(self-a1-a3)
        v13 = p3 - p1
        n13 = float(np.linalg.norm(v13))
        u13 = v13 / n13 if n13 > 1e-12 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
        ca = math.cos(th)
        cb = math.cos(math.radians(float(val_deg)))
        c12_13 = float(np.clip(np.dot(u12, u13), -0.999999, 0.999999))
        denom = 1.0 - c12_13 * c12_13
        if denom > 1e-10:
            alpha = (ca - c12_13 * cb) / denom
            beta = (cb - c12_13 * ca) / denom
            in_plane = alpha * u12 + beta * u13
            h2 = max(0.0, 1.0 - float(np.dot(in_plane, in_plane)))
            normal = np.cross(u12, u13)
            nn = float(np.linalg.norm(normal))
            if nn > 1e-10:
                normal /= nn
                sign = 1.0 if chiral > 0 else -1.0
                direction = in_plane + sign * math.sqrt(h2) * normal
                dn = float(np.linalg.norm(direction))
                if dn > 1e-12:
                    return p1 + r * (direction / dn)

    # 标准 NeRF：dihedral(self, a1, a2, a3) = val_deg
    # b = unit(a1 - a2) = -u12，使 cos(pi - th) 沿着 u12 与 bond a1->self 一致
    v32 = p2 - p3
    n32 = float(np.linalg.norm(v32))
    if n32 <= 1e-12:
        perp = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(float(np.dot(u12, perp))) > 0.9:
            perp = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        normal = np.cross(u12, perp)
    else:
        normal = np.cross(v32 / n32, -u12)
    nn = float(np.linalg.norm(normal))
    if nn <= 1e-12:
        perp = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        if abs(float(np.dot(u12, perp))) > 0.9:
            perp = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        normal = np.cross(u12, perp)
        nn = float(np.linalg.norm(normal))
    normal /= nn
    m = np.cross(normal, -u12)
    phi = math.radians(float(val_deg))
    direction = math.cos(th) * u12 + math.sin(th) * (math.cos(phi) * m + math.sin(phi) * normal)
    return p1 + r * direction


def _cell_matrix(a: float, b: float, c: float, alpha: float, beta: float, gamma: float) -> np.ndarray:
    """将晶胞参数 (Å, 度) 构造为 3×3 正交化矩阵（行向量为晶胞基矢 a, b, c）。"""
    ar, br, gr = math.radians(alpha), math.radians(beta), math.radians(gamma)
    ca, cb, cg = math.cos(ar), math.cos(br), math.cos(gr)
    sg = max(1e-12, math.sin(gr))
    ax, ay, az = a, 0.0, 0.0
    bx, by, bz = b * cg, b * sg, 0.0
    cx = c * cb
    cy = c * (ca - cb * cg) / sg
    cz_sq = max(0.0, c * c - cx * cx - cy * cy)
    cz = math.sqrt(cz_sq)
    return np.array([[ax, ay, az], [bx, by, bz], [cx, cy, cz]], dtype=np.float64)


# ---------------------------------------------------------------- 原子类型映射表（MM2 / MacroModel / Alchemy / MOL2）

# Tinker / Chem3D MM2 数值原子类型 -> 元素符号
_MM2_TYPE_TO_EL: dict[int, str] = {
    1: "C", 2: "C", 3: "C", 4: "C", 22: "C", 29: "C", 30: "C", 38: "C",
    50: "C", 56: "C", 57: "C", 58: "C", 68: "C", 71: "C",
    5: "H", 21: "H", 23: "H", 24: "H", 28: "H", 36: "H", 44: "H", 48: "H", 73: "H",
    6: "O", 7: "O", 41: "O", 42: "O", 47: "O", 49: "O", 59: "O", 60: "O", 69: "O", 70: "O", 75: "O",
    8: "N", 9: "N", 10: "N", 37: "N", 39: "N", 40: "N", 43: "N", 45: "N", 46: "N", 54: "N", 72: "N",
    11: "F", 12: "Cl", 13: "Br", 14: "I",
    15: "S", 16: "S", 17: "S", 18: "S", 74: "S",
    19: "Si", 25: "P", 26: "B", 27: "B", 31: "Ge", 32: "Sn", 33: "Pb", 34: "Se", 35: "Te",
    51: "Li", 52: "Na", 53: "K", 55: "Mg", 61: "Fe", 62: "Fe", 63: "Ni", 64: "Ni",
    65: "Co", 66: "Co", 67: "Zn",
}

# MacroModel (.mcm) 数值原子类型 -> 元素符号
_MMOD_TYPE_TO_EL: dict[int, str] = {
    **{i: "C" for i in range(1, 15)},
    **{i: "O" for i in range(15, 24)},
    **{i: "N" for i in range(24, 41)},
    **{i: "H" for i in range(41, 49)},
    49: "S", 50: "S", 51: "S", 52: "S",
    53: "P", 54: "B", 55: "B", 56: "F", 57: "Cl", 58: "Br", 59: "I", 60: "Si",
    61: "Na", 62: "K", 63: "Ca", 64: "Mg", 65: "Fe", 66: "Zn",
}

_ALCHEMY_SPECIAL = {
    "CAR": "C", "CA": "C", "CAT": "C", "CR": "C",
    "NAR": "N", "NA": "N", "NPL3": "N", "N3": "N", "N2": "N", "N1": "N", "N4": "N",
    "O2": "O", "O3": "O", "OC": "O", "OP": "O",
    "S2": "S", "S3": "S", "SO": "S", "SO2": "S",
    "P3": "P", "BR": "Br", "CL": "Cl", "SI": "Si", "FE": "Fe", "ZN": "Zn", "CU": "Cu",
    "MG": "Mg", "MN": "Mn", "NI": "Ni", "CO": "Co", "CA": "Ca", "LI": "Li", "NA": "Na",
}


def _alchemy_or_sybyl_el(tok: str) -> str | None:
    s = tok.strip()
    if "." in s:
        s = s.split(".", 1)[0]
    up = s.upper()
    if up in ("DU", "LP", "ANY", "HEV", "HET", "X", "*"):
        return None
    if up in _ALCHEMY_SPECIAL:
        return _ALCHEMY_SPECIAL[up]
    if up in _ELM_UPPER:
        return _ELM_UPPER[up]
    # C2, C3, C1, H, O2... (单个大写元素+数字后缀)
    m = re.match(r"^([A-Za-z]{1,2})\d*$", s)
    if m:
        return _norm_el(m.group(1))
    return _norm_el(s)


# ---------------------------------------------------------------- XYZ / Tinker XYZ / CC1 / CC2

def _parse_xyz_tinker_or_cc(text: str) -> dict:
    lines = text.splitlines()
    n_lines = len(lines)
    i = 0
    frames: list[dict] = []
    bonds: list[tuple[int, int, int]] | None = None
    fmt = "xyz"

    while i < n_lines:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        first_tok = s.split()[0]
        try:
            n_atoms = int(first_tok)
        except ValueError:
            break
        if n_atoms <= 0:
            break

        # 探测 i+1 行类型：
        # 1) CC1/CC2: `<Sym> <idx> <x> <y> <z> <type> ...`（第 2 列为整数编号）
        # 2) Tinker XYZ: `<idx> <Sym> <x> <y> <z> <type> ...`（第 1 列为整数 1，第 2 列为元素，无注释行）
        # 3) 标准 XYZ: i+1 为注释行，i+2.. 为 `<Sym> <x> <y> <z>`
        next_parts = lines[i + 1].split() if (i + 1 < n_lines) else []
        is_cc = (
            len(next_parts) >= 5
            and _norm_el(next_parts[0]) is not None
            and next_parts[1].isdigit()
            and _FLOAT_RE.match(next_parts[2])
            and _FLOAT_RE.match(next_parts[3])
            and _FLOAT_RE.match(next_parts[4])
        )
        is_tinker = (
            not is_cc
            and len(next_parts) >= 5
            and next_parts[0].isdigit()
            and int(next_parts[0]) == 1
            and _norm_el(next_parts[1]) is not None
            and _FLOAT_RE.match(next_parts[2])
            and _FLOAT_RE.match(next_parts[3])
            and _FLOAT_RE.match(next_parts[4])
        )
        if is_cc or is_tinker:
            fmt = "cc1" if is_cc else "tinker_xyz"
            comment = s[len(first_tok):].strip()
            cursor = i + 1
            atoms: list[dict] = []
            bond_set: set[tuple[int, int]] = set()
            while cursor < n_lines and len(atoms) < n_atoms:
                row = lines[cursor].split()
                cursor += 1
                if not row:
                    continue
                if len(row) < 5:
                    break
                sym = _norm_el(row[0] if is_cc else row[1])
                if sym is None:
                    break
                try:
                    x, y, z = _fnum(row[2]), _fnum(row[3]), _fnum(row[4])
                except ValueError:
                    break
                idx_a = len(atoms)
                atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
                if len(row) > 6:
                    for nb_tok in row[6:]:
                        if nb_tok.isdigit():
                            nb = int(nb_tok) - 1
                            if 0 <= nb < n_atoms and nb != idx_a:
                                a, b = (idx_a, nb) if idx_a < nb else (nb, idx_a)
                                bond_set.add((a, b))
            if len(atoms) != n_atoms:
                break
            frames.append(_to_frame(atoms, comment))
            if not frames[:-1] and bond_set:
                bonds = [(a, b, 1) for a, b in sorted(bond_set)]
            i = cursor
            continue

        # 标准 XYZ（允许行首数字，i+1 注释行）
        if i + 1 + n_atoms > n_lines:
            break
        comment = lines[i + 1].strip()
        atom_id=None
        props=re.search(r"(?i)\bProperties=([^\s]+)",comment)
        if props:
            fields=props[1].split(":")
            column=0
            for j in range(0,len(fields)-2,3):
                if fields[j].lower() in ("id","atom_id","identifier") and fields[j+2]=="1":
                    atom_id=column
                if not fields[j+2].isdigit():
                    break
                column+=int(fields[j+2])
        atoms = []
        ok = True
        for row_str in lines[i + 2:i + 2 + n_atoms]:
            parts = row_str.split()
            if len(parts) < 4:
                ok = False
                break
            sym = _norm_el(parts[0])
            if sym is None:
                ok = False
                break
            try:
                x, y, z = _fnum(parts[1]), _fnum(parts[2]), _fnum(parts[3])
            except ValueError:
                ok = False
                break
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
            if atom_id is not None and atom_id<len(parts):
                atoms[-1]["atom_id"]=parts[atom_id]
        if not ok or len(atoms) != n_atoms:
            break
        frames.append(_to_frame(atoms, comment))
        i += 2 + n_atoms

    complete = (not frames or not any(ln.strip() for ln in lines[i:]))
    if not frames:
        # 裸笛卡尔坐标兜底：要求首列为合法元素 + 3 个有限浮点，至少 1 原子
        atoms = []
        for row_str in lines:
            ln = row_str.split("#", 1)[0].strip()
            parts = ln.split()
            if len(parts) >= 4:
                sym = _norm_el(parts[0].rstrip(":"))
                if sym and all(_FLOAT_RE.match(parts[k]) for k in (1, 2, 3)):
                    atoms.append({"symbol": sym, "x": _fnum(parts[1]), "y": _fnum(parts[2]), "z": _fnum(parts[3])})
        if atoms:
            frames.append(_to_frame(atoms, ""))

    cell=periodic=None
    if frames:
        comment=frames[-1].get("comment","")
        match=re.search(r'(?i)\bLattice="([^"]+)"',comment)
        if match and len(match[1].split())==9:
            cell={"vectors":np.asarray(list(map(_fnum,match[1].split()))).reshape(3,3).tolist()}
            flags=re.search(r'(?i)\bpbc="([tf01 ]+)"',comment)
            if flags and len(flags[1].split())==3:
                periodic=[v.lower() in ("t","1") for v in flags[1].split()]
    return {"frames": frames, "bonds": bonds, "format": fmt, "title": "", "cell": cell,
            "periodic":periodic,"complete":complete}


# ---------------------------------------------------------------- MOL (V2000 / V3000) & SDF

def _parse_mol_block(block: str) -> tuple[list[dict], list[tuple[int, int, int]], str]:
    lines = block.splitlines()
    if len(lines) < 4:
        return [], [], ""
    title = lines[0].strip()
    if "V3000" in block.upper() and "M  V30" in block:
        return _parse_mol_v3000(lines, title)
    if "V3000" in lines[3].upper():
        return _parse_mol_v3000(lines, title)
    counts = lines[3]
    try:
        if len(counts) >= 6 and counts[:3].strip().isdigit() and counts[3:6].strip().isdigit():
            n_at = int(counts[:3].strip())
            n_bd = int(counts[3:6].strip())
        else:
            sp = counts.split()
            n_at, n_bd = int(sp[0]), int(sp[1]) if len(sp) > 1 else 0
    except ValueError:
        return [], [], title

    atoms: list[dict] = []
    for ln in lines[4:4 + n_at]:
        parts = ln.split()
        if len(parts) < 4 or not (sym := _norm_el(parts[3])):
            raise ValueError(tr("无效的原子或坐标「{token}」。", token=ln.strip()[:90]))
        xyz = [_fnum(v) for v in parts[:3]]
        code = int(parts[5]) if len(parts) > 5 and parts[5].lstrip("+-").isdigit() else 0
        atom = {
            "symbol": sym,
            "x": xyz[0],
            "y": xyz[1],
            "z": xyz[2],
            "formal_charge": {1: 3, 2: 2, 3: 1, 5: -1, 6: -2, 7: -3}.get(code, 0),
        }
        if code == 4:
            atom["radical"] = 2
        atoms.append(atom)
    if len(atoms) != n_at:
        raise ValueError(tr("原子数不一致"))
    overrides = set()
    for raw in lines[4 + n_at + n_bd :]:
        tokens = raw.split()
        if tokens[:2] == ["M", "END"]:
            break
        if len(tokens) < 3 or tokens[0] != "M" or tokens[1] not in ("CHG", "RAD"):
            continue
        kind = "formal_charge" if tokens[1] == "CHG" else "radical"
        if kind not in overrides:
            for a in atoms:
                a[kind] = 0
            overrides.add(kind)
        if len(tokens) != 3 + 2 * int(tokens[2]):
            raise ValueError(tr("无效的原子或坐标「{token}」。", token=raw[:90]))
        for idx, v in zip(tokens[3::2], tokens[4::2]):
            if not 1 <= int(idx) <= n_at:
                raise ValueError(tr("原子数不一致"))
            atoms[int(idx)-1][kind]=int(v)
    bonds: list[tuple[int, int, int]] = []
    for index in range(n_bd):
        line_index=4+n_at+index
        ln=lines[line_index] if line_index<len(lines) else ""
        parts=[ln[i:i+3].strip() for i in (0,3,6)]
        if not all(v.isdigit() for v in parts):
            parts=ln.split()[:3]
        try:
            first,second,order=map(int,parts)
            if not (1<=first<=n_at and 1<=second<=n_at and first!=second and 1<=order<=8):
                raise ValueError
            bonds.append((first-1,second-1,_norm_bond_order(order)))
        except ValueError as exc:
            raise ValueError(tr("第 {line} 行的 V2000 键记录无效。",line=line_index+1)) from exc
    return atoms, bonds, title


def _parse_mol_v3000(lines: list[str], title: str) -> tuple[list[dict], list[tuple[int, int, int]], str]:
    # 合并 M  V30 续行（末尾以 '-' 续行）
    v30_lines: list[str] = []
    buf = ""
    for raw in lines:
        if not raw.startswith("M  V30 "):
            continue
        body = raw[7:].rstrip()
        if body.endswith("-"):
            buf += body[:-1]
        else:
            v30_lines.append((buf + body).strip())
            buf = ""
    if buf:
        v30_lines.append(buf.strip())

    atoms: list[dict] = []
    id_to_idx: dict[int, int] = {}
    bonds: list[tuple[int, int, int]] = []
    section = ""
    for ln in v30_lines:
        if ln == "BEGIN ATOM":
            section = "atom"
            continue
        if ln == "END ATOM":
            section = ""
            continue
        if ln == "BEGIN BOND":
            section = "bond"
            continue
        if ln == "END BOND":
            section = ""
            continue
        if section == "atom":
            parts = ln.split()
            if len(parts) >= 5 and parts[0].isdigit():
                aid = int(parts[0])
                sym = _norm_el(parts[1])
                if sym:
                    try:
                        id_to_idx[aid] = len(atoms)
                        atoms.append({
                            "symbol": sym,
                            "x": _fnum(parts[2]),
                            "y": _fnum(parts[3]),
                            "z": _fnum(parts[4]),
                            "formal_charge": int(m[1]) if (m:=re.search(r"\bCHG=([+-]?\d+)",ln)) else 0,
                            "radical": int(m[1]) if (m:=re.search(r"\bRAD=(\d+)",ln)) else 0,
                        })
                    except ValueError:
                        pass
        elif section == "bond":
            parts = ln.split()
            if len(parts) >= 4 and parts[1].isdigit() and parts[2].isdigit() and parts[3].isdigit():
                order = int(parts[1])
                a1 = id_to_idx.get(int(parts[2]))
                a2 = id_to_idx.get(int(parts[3]))
                if a1 is not None and a2 is not None and a1 != a2:
                    bonds.append((a1, a2, _norm_bond_order(order)))
    return atoms, bonds, title


def _parse_mol_or_sdf(text: str) -> dict:
    blocks = re.split(r"\r?\n\$\$\$\$\r?\n?", text.rstrip())
    frames: list[dict] = []
    first_bonds: list[tuple[int, int, int]] | None = None
    first_title = ""
    for ordinal,blk in enumerate(blocks,1):
        if not blk.strip():
            continue
        try:
            atoms, bonds, title = _parse_mol_block(blk)
        except ValueError as exc:
            raise ValueError(tr("分子记录 {index} · {reason}",index=ordinal,reason=str(exc))) from exc
        if atoms:
            frame = _to_frame(atoms, title)
            frame["charge"] = sum(a.get("formal_charge", 0) for a in atoms)
            frame.update(bonds=bonds,record=True,explicit_graph=True)
            radicals = [a["radical"] for a in atoms if a.get("radical")]
            if len(radicals) == 1 and radicals[0] in (1, 2, 3):
                frame["multiplicity"] = radicals[0]
            frames.append(frame)
            if first_bonds is None and bonds:
                first_bonds = bonds
            if not first_title:
                first_title = title
    fmt = "sdf" if ("$$$$" in text or len(frames) > 1) else "mol"
    return {"frames":frames, "bonds":frames[-1]["bonds"] or None if frames else first_bonds, "format":fmt,
            "title":first_title,"cell":None,
            **({k:frames[-1][k] for k in ("charge","multiplicity") if k in frames[-1]} if frames else {})}


# ---------------------------------------------------------------- Tripos MOL2

def _parse_mol2(text: str) -> dict:
    frames: list[dict] = []
    first_bonds: list[tuple[int, int, int]] | None = None
    first_title = ""
    # 按 @<TRIPOS>MOLECULE 分块支持多分子 .mol2
    chunks = re.split(r"(?i)(?=@<TRIPOS>MOLECULE)", text)
    for ch in chunks:
        if "@<TRIPOS>ATOM" not in ch.upper():
            continue
        section = ""
        title = ""
        atoms: list[dict] = []
        id_to_idx: dict[int, int] = {}
        bonds: list[tuple[int, int, int]] = []
        mol_hdr_lines = 0
        for raw in ch.splitlines():
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            up = s.upper()
            if up.startswith("@<TRIPOS>"):
                section = up[len("@<TRIPOS>"):].strip()
                mol_hdr_lines = 0
                continue
            if section == "MOLECULE":
                mol_hdr_lines += 1
                if mol_hdr_lines == 1 and not title:
                    title = s
            elif section == "ATOM":
                parts = s.split()
                if len(parts) >= 6:
                    try:
                        aid = int(parts[0])
                        x, y, z = _fnum(parts[2]), _fnum(parts[3]), _fnum(parts[4])
                    except ValueError:
                        continue
                    sym = _alchemy_or_sybyl_el(parts[5]) or _norm_el(parts[1])
                    if sym:
                        id_to_idx[aid] = len(atoms)
                        atoms.append({"symbol": sym, "x": x, "y": y, "z": z,"atom_type":parts[5]})
            elif section == "BOND":
                parts = s.split()
                if len(parts) >= 4:
                    try:
                        a1 = id_to_idx.get(int(parts[1]))
                        a2 = id_to_idx.get(int(parts[2]))
                    except ValueError:
                        continue
                    if a1 is not None and a2 is not None and a1 != a2:
                        bonds.append((a1, a2, _norm_bond_order(parts[3])))
        if atoms:
            frames.append(_to_frame(atoms, title))
            if first_bonds is None and bonds:
                first_bonds = bonds
            if not first_title:
                first_title = title
    return {"frames": frames, "bonds": first_bonds, "format": "mol2", "title": first_title, "cell": None}


# ---------------------------------------------------------------- PDB / ENT

def _conformers(atoms, title, edges=()):
    """Keep shared sites. Prefer one compatible alternate per residue, ties by ID."""
    from collections import defaultdict
    models=defaultdict(list)
    for atom in atoms:
        models[atom.get("model","")].append(atom)
    output=[]
    for model,sites in models.items():
        def residue(a):
            return tuple(a.get(k,"") for k in ("chain","residue","insertion","residue_name"))
        occupancy=defaultdict(dict)
        for a in sites:
            alt=a.get("alt")
            if alt:
                group=occupancy[residue(a)]
                group[alt]=group.get(alt,0.)+float(str(a.get("occupancy",1.)).split("(")[0])
        preferred={key:min(vals,key=lambda name:(-vals[name],name)) for key,vals in occupancy.items()}
        variants=[]
        labels=sorted({alt for g in occupancy.values() for alt in g})
        for label in labels+[None]:
            chosen={k:label if label in alts else preferred[k] for k,alts in occupancy.items()}
            if label and (chosen==preferred or chosen in variants):
                continue
            variants.append(chosen)
            selected=[a for a in sites if not a.get("alt") or a["alt"]==chosen[residue(a)]]
            frame=_to_frame(selected," ".join(filter(None,[title, str(model),label or ""])))
            if occupancy:
                frame.update(record=True,alternates=sites)
            ids={a.get("serial"):i for i,a in enumerate(selected)}
            bonds=[(ids[i],ids[j],1) for i,j in sorted(edges) if i in ids and j in ids]
            if bonds or edges:
                frame["bonds"]=bonds
            output.append(frame)
    return output


def _parse_pdb(text: str) -> dict:
    frames: list[dict] = []
    cur_atoms: list[dict] = []
    connect=set()
    in_model = False
    model_comment = ""
    pdb_cell=None

    def _flush_model():
        nonlocal cur_atoms, model_comment
        if cur_atoms:
            frames.append(_to_frame(cur_atoms, model_comment))
        cur_atoms = []
        model_comment = ""

    for raw in text.splitlines():
        rec = raw[:6].strip().upper()
        if rec == "CRYST1":
            try:
                a,b,c,alpha,beta,gamma=map(float,raw[6:54].split())
                if min(a,b,c)>0 and max(a,b,c)>1.001:
                    pdb_cell={"vectors":_cell_matrix(a,b,c,alpha,beta,gamma).tolist()}
            except (ValueError, ArithmeticError):
                pass
        if rec == "MODEL":
            _flush_model()
            in_model = True
            model_comment = raw[6:].strip()
            continue
        if rec == "ENDMDL":
            _flush_model()
            in_model = False
            continue
        if rec in ("ATOM", "HETATM"):
            if len(raw) < 54:
                continue
            try:
                serial = int(raw[6:11].strip()) if raw[6:11].strip().isdigit() else len(cur_atoms) + 1
                x = _fnum(raw[30:38])
                y = _fnum(raw[38:46])
                z = _fnum(raw[46:54])
            except ValueError:
                continue
            elem_col = raw[76:78].strip() if len(raw) >= 78 else ""
            sym = _norm_el(elem_col)
            if not sym:
                atom_field = raw[12:16]
                aname = atom_field.strip().lstrip("0123456789")
                # One-letter elements start in column 14. In older records
                # standard residue CA/CB/etc. are also carbon atom names.
                if (
                    atom_field[:1].isspace()
                    or atom_field[:1].isdigit()
                    or rec == "ATOM"
                    and aname in {"CA", "CB", "CD", "CE", "CG", "CZ", "NE", "ND", "OG", "SG"}
                ):
                    sym = _norm_el(aname[:1])
                else:
                    sym = _norm_el(aname[:2]) or _norm_el(aname[:1])
            if not sym:
                raise ValueError(tr("无法识别 PDB 原子「{name}」。",name=raw[12:16].strip()))
            if sym:
                occ=raw[54:60].strip()
                cur_atoms.append(dict(symbol=sym, x=x,y=y,z=z, serial=serial,name=raw[12:16].strip(),
                    model=model_comment, occupancy=_fnum(occ) if occ else 1., alt=raw[16:17].strip(),residue_name=raw[17:20].strip(),
                    chain=raw[21:22].strip(),residue=raw[22:26].strip(),insertion=raw[26:27].strip(),
                    atom_id=f"{serial}:{raw[12:27].strip()}"))
        elif rec == "CONECT":
            tokens=[raw[i:i+5].strip() for i in range(6,min(len(raw),31),5)]
            ids=[int(t) for t in tokens if t.isdigit()]
            connect.update(tuple(sorted((ids[0],j))) for j in ids[1:] if ids[0]!=j)
    _flush_model()
    frames=[v for f in frames for v in _conformers(f["atoms"],"",connect)]
    return {"frames":frames,"bonds":(frames[-1].get("bonds") or None) if frames else None,
            "format":"pdb","title":"","cell":pdb_cell}


def _tokenize_cif(text: str) -> list[str]:
    """按 CIF/STAR 词法分词（支持 # 注释、单引号/双引号串、以及换行折叠字段）。"""
    tokens: list[str] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if ch == ";" and (i == 0 or text[i - 1] in "\r\n"):
            end = text.find("\n;", i + 1)
            if end < 0:
                tokens.append(text[i + 1:].strip())
                break
            tokens.append(text[i + 1:end].strip())
            i = end + 2
            continue
        if ch in ("'", '"'):
            q = ch
            j = i + 1
            while j < n:
                if text[j] == q and (j + 1 >= n or text[j + 1] in " \t\r\n"):
                    break
                j += 1
            tokens.append(text[i + 1:j])
            i = j + 1
            continue
        j = i
        while j < n and text[j] not in " \t\r\n":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def _parse_cif(text: str) -> dict:
    tokens = _tokenize_cif(text)
    n_tok = len(tokens)
    scalars: dict[str, str] = {}
    atom_atoms: list[dict] = []
    fract_raw: list[tuple[str, float, float, float]] = []
    cell_info: dict[str, float] = {}
    title = ""

    i = 0
    while i < n_tok:
        tok = tokens[i]
        low = tok.lower()
        if low.startswith("data_") and not title:
            title = tok[5:]
            i += 1
            continue
        if low == "loop_":
            i += 1
            tags: list[str] = []
            while i < n_tok and tokens[i].startswith("_"):
                tags.append(tokens[i].lower())
                i += 1
            if not tags:
                continue
            ncols = len(tags)
            rows: list[list[str]] = []
            while i < n_tok:
                tlow = tokens[i].lower()
                if tlow == "loop_" or tlow.startswith("_") or tlow.startswith("data_"):
                    break
                if i + ncols > n_tok:
                    break
                rows.append(tokens[i:i + ncols])
                i += ncols

            if any(t.startswith(("_atom_site_", "_atom_site.")) for t in tags):
                def _col(candidates: tuple[str, ...]) -> int:
                    for c in candidates:
                        if c in tags:
                            return tags.index(c)
                    return -1

                columns={
                    name:_col(tuple("_atom_site."+field for field in fields))
                    for name,fields in {"chain":("auth_asym_id","label_asym_id"),
                        "residue":("auth_seq_id","label_seq_id"),"model":("pdbx_pdb_model_num",),
                        "insertion":("pdbx_pdb_ins_code",),"residue_name":("auth_comp_id","label_comp_id"),
                        "alt":("label_alt_id",),"occupancy":("occupancy",),"atom_id":("id",),"name":("auth_atom_id","label_atom_id")}.items()
                }
                def records(row):
                    return {name:row[k] for name,k in columns.items() if k>=0 and row[k] not in (".","?")}
                i_sym = _col(("_atom_site_type_symbol", "_atom_site.type_symbol", "_atom_site_label", "_atom_site.label_atom_id"))
                i_lbl = _col(("_atom_site_label", "_atom_site.label_atom_id"))
                i_cx = _col(("_atom_site_cartn_x", "_atom_site.cartn_x"))
                i_cy = _col(("_atom_site_cartn_y", "_atom_site.cartn_y"))
                i_cz = _col(("_atom_site_cartn_z", "_atom_site.cartn_z"))
                i_fx = _col(("_atom_site_fract_x", "_atom_site.fract_x"))
                i_fy = _col(("_atom_site_fract_y", "_atom_site.fract_y"))
                i_fz = _col(("_atom_site_fract_z", "_atom_site.fract_z"))

                if i_cx >= 0 and i_cy >= 0 and i_cz >= 0 and (i_sym >= 0 or i_lbl >= 0):
                    for row in rows:
                        sym = _norm_el(row[i_sym] if i_sym >= 0 else "") or _norm_el(row[i_lbl] if i_lbl >= 0 else "")
                        if not sym:
                            continue
                        try:
                            x = _fnum(row[i_cx].split("(")[0])
                            y = _fnum(row[i_cy].split("(")[0])
                            z = _fnum(row[i_cz].split("(")[0])
                        except ValueError:
                            continue
                        atom_atoms.append({"symbol": sym, "x": x, "y": y, "z": z, **records(row)})
                elif i_fx >= 0 and i_fy >= 0 and i_fz >= 0 and (i_sym >= 0 or i_lbl >= 0):
                    for row in rows:
                        sym = _norm_el(row[i_sym] if i_sym >= 0 else "") or _norm_el(row[i_lbl] if i_lbl >= 0 else "")
                        if not sym:
                            continue
                        try:
                            fx = _fnum(row[i_fx].split("(")[0])
                            fy = _fnum(row[i_fy].split("(")[0])
                            fz = _fnum(row[i_fz].split("(")[0])
                        except ValueError:
                            continue
                        fract_raw.append((sym, fx, fy, fz,records(row)))
            continue

        if low.startswith("_") and i + 1 < n_tok and not tokens[i + 1].startswith("_"):
            scalars[low] = tokens[i + 1]
            i += 2
            continue
        i += 1

    # 提取晶胞参数
    cell_keys = {
        "a": ("_cell_length_a", "_cell.length_a"),
        "b": ("_cell_length_b", "_cell.length_b"),
        "c": ("_cell_length_c", "_cell.length_c"),
        "alpha": ("_cell_angle_alpha", "_cell.angle_alpha"),
        "beta": ("_cell_angle_beta", "_cell.angle_beta"),
        "gamma": ("_cell_angle_gamma", "_cell.angle_gamma"),
    }
    for k, candidates in cell_keys.items():
        for tag in candidates:
            if tag in scalars:
                try:
                    cell_info[k] = _fnum(scalars[tag].split("(")[0])
                    break
                except ValueError:
                    pass

    if not atom_atoms and fract_raw:
        missing = [k for k in cell_keys if k not in cell_info]
        if missing:
            problem=UnsupportedElement(tr("无法换算分数坐标，缺少晶胞参数 {fields}。",fields=", ".join(missing)))
            problem.fractional = fract_raw
            problem.cell = cell_info
            raise problem
        mat=_cell_matrix(**cell_info)
        if (not np.isfinite(mat).all() or min(cell_info[k] for k in "abc")<=0 or
            any(not 0<cell_info[k]<180 for k in ("alpha","beta","gamma")) or abs(np.linalg.det(mat))<1.e-12):
            raise UnsupportedElement(tr("晶胞无效，无法换算分数坐标。"))
        for sym, fx, fy, fz, attributes in fract_raw:
            xyz = np.array([fx, fy, fz], dtype=np.float64) @ mat
            atom_atoms.append({"symbol": sym, "x": float(xyz[0]), "y": float(xyz[1]), "z": float(xyz[2]),**attributes})

    if all(k in cell_info for k in ("a","b","c","alpha","beta","gamma")):
        cell_info["vectors"]=_cell_matrix(**cell_info).tolist()
    frames = _conformers(atom_atoms,title)
    return {
        "frames": frames,
        "bonds": None,
        "format": "cif",
        "periodic": (True,True,True) if fract_raw else None,
        "title": title,
        "cell": cell_info if len(cell_info) >= 3 else None,
    }


# ---------------------------------------------------------------- CML & C3XML & 3D CDXML

def _parse_cml(text: str) -> dict:
    root = ET.fromstring(text.strip())
    frames: list[dict] = []
    first_bonds: list[tuple[int, int, int]] | None = None
    first_title = root.attrib.get("title") or ""

    mols = [el for el in root.iter() if el.tag.split("}")[-1].lower() == "molecule"] or [root]
    for mol in mols:
        atoms: list[dict] = []
        id_to_idx: dict[str, int] = {}
        bonds: list[tuple[int, int, int]] = []
        for elem in mol.iter():
            tag = elem.tag.split("}")[-1].lower()
            if tag == "atomarray":
                # 既支持 <atomArray elementType="C H" x3="..." y3="..." z3="..."/> 属性紧凑写法
                if elem.attrib.get("elementType") and elem.attrib.get("x3"):
                    els = elem.attrib["elementType"].split()
                    xs = elem.attrib["x3"].split()
                    ys = elem.attrib["y3"].split()
                    zs = elem.attrib["z3"].split()
                    ids = elem.attrib.get("atomID", "").split()
                    for idx_a, sym_raw in enumerate(els):
                        sym = _norm_el(sym_raw)
                        if sym and idx_a < min(len(xs), len(ys), len(zs)):
                            aid = ids[idx_a] if idx_a < len(ids) else str(idx_a + 1)
                            id_to_idx[aid] = len(atoms)
                            atoms.append({"symbol": sym, "x": _fnum(xs[idx_a]), "y": _fnum(ys[idx_a]), "z": _fnum(zs[idx_a])})
            elif tag == "atom":
                sym = _norm_el(elem.attrib.get("elementType"))
                if sym and "x3" in elem.attrib and "y3" in elem.attrib and "z3" in elem.attrib:
                    try:
                        x, y, z = _fnum(elem.attrib["x3"]), _fnum(elem.attrib["y3"]), _fnum(elem.attrib["z3"])
                    except ValueError:
                        continue
                    aid = elem.attrib.get("id") or str(len(atoms) + 1)
                    id_to_idx[aid] = len(atoms)
                    atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
            elif tag == "bond":
                refs = elem.attrib.get("atomRefs2", "").split()
                if len(refs) == 2 and refs[0] in id_to_idx and refs[1] in id_to_idx:
                    a1, a2 = id_to_idx[refs[0]], id_to_idx[refs[1]]
                    if a1 != a2:
                        bonds.append((a1, a2, _norm_bond_order(elem.attrib.get("order", "1"))))
        if atoms:
            frames.append(_to_frame(atoms, mol.attrib.get("title") or first_title))
            if first_bonds is None and bonds:
                first_bonds = bonds
    return {"frames": frames, "bonds": first_bonds, "format": "cml", "title": first_title, "cell": None}


def _parse_c3xml(text: str) -> dict:
    root = ET.fromstring(text.strip())
    atoms: list[dict] = []
    id_to_idx: dict[str, int] = {}
    bonds: list[tuple[int, int, int]] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "atom" and "cartCoords" in elem.attrib:
            sym = _norm_el(elem.attrib.get("symbol"))
            if not sym and elem.attrib.get("atomicNumber"):
                sym = _el_from_z(int(elem.attrib["atomicNumber"]))
            parts = elem.attrib["cartCoords"].split()
            if sym and len(parts) >= 3:
                try:
                    x, y, z = _fnum(parts[0]), _fnum(parts[1]), _fnum(parts[2])
                except ValueError:
                    continue
                aid = elem.attrib.get("id") or str(len(atoms) + 1)
                id_to_idx[aid] = len(atoms)
                atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        elif tag == "bond":
            b1 = id_to_idx.get(elem.attrib.get("bondAtom1", ""))
            b2 = id_to_idx.get(elem.attrib.get("bondAtom2", ""))
            if b1 is not None and b2 is not None and b1 != b2:
                bonds.append((b1, b2, _norm_bond_order(elem.attrib.get("bondOrder", "1"))))
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "c3xml", "title": "", "cell": None}


def _parse_cdxml_3d(text: str) -> dict:
    """解析内含三维坐标属性 `xyz` 的 .cdxml（若纯二维则抛出引导至 2D->3D 的异常或空）。"""
    root = ET.fromstring(text.strip())
    atoms: list[dict] = []
    id_to_idx: dict[str, int] = {}
    bonds: list[tuple[int, int, int]] = []
    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "n" and "xyz" in elem.attrib:
            ntype = (elem.attrib.get("NodeType") or "").lower()
            if ntype in ("fragment", "genericnickname", "nickname"):
                continue
            z_attr = elem.attrib.get("Element")
            sym = _el_from_z(int(z_attr)) if (z_attr and z_attr.isdigit()) else "C"
            parts = elem.attrib["xyz"].split()
            if sym and len(parts) >= 3:
                try:
                    x, y, z = _fnum(parts[0]), _fnum(parts[1]), _fnum(parts[2])
                except ValueError:
                    continue
                aid = elem.attrib.get("id") or str(len(atoms) + 1)
                id_to_idx[aid] = len(atoms)
                atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        elif tag == "b":
            b1 = id_to_idx.get(elem.attrib.get("B", ""))
            b2 = id_to_idx.get(elem.attrib.get("E", ""))
            if b1 is not None and b2 is not None and b1 != b2:
                bonds.append((b1, b2, _norm_bond_order(elem.attrib.get("Order", "1"))))
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "cdxml_3d", "title": "", "cell": None}


# ---------------------------------------------------------------- Gaussian (.gjf / .com) & GAMESS ($DATA)

def _parse_gjf(text: str) -> dict:
    from .gaussian_input import parse_input
    return parse_input(text)


def _parse_gamess_inp(text: str) -> dict:
    m = re.search(r"(?is)\$DATA\b(.*?)\$END\b", text)
    if not m:
        return {"frames": [], "bonds": None, "format": "gamess_inp", "title": "", "cell": None}
    lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
    if len(lines) < 3:
        return {"frames": [], "bonds": None, "format": "gamess_inp", "title": "", "cell": None}
    title = lines[0]
    # lines[1] = point group (e.g. C1), optional blank line after symmetry group if non-C1
    start = 2
    atoms: list[dict] = []
    for ln in lines[start:]:
        parts = ln.split()
        if len(parts) >= 5 and _FLOAT_RE.match(parts[1]):
            sym = _el_from_z(_fnum(parts[1])) or _norm_el(parts[0])
            if not sym:
                continue
            try:
                x, y, z = _fnum(parts[2]), _fnum(parts[3]), _fnum(parts[4])
                atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
            except ValueError:
                continue
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": None, "format": "gamess_inp", "title": title, "cell": None}


# ---------------------------------------------------------------- Schrödinger Maestro (.mae)

def _split_m2io_row(line: str) -> list[str]:
    """切分 m2io 数据行（支持双引号字段，如 "  C  "）。"""
    out: list[str] = []
    n = len(line)
    i = 0
    while i < n:
        while i < n and line[i] in " \t":
            i += 1
        if i >= n:
            break
        if line[i] == '"':
            j = line.find('"', i + 1)
            if j < 0:
                out.append(line[i + 1:])
                break
            out.append(line[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and line[j] not in " \t":
                j += 1
            out.append(line[i:j])
            i = j
    return out


def _parse_mae_block(block_body: str) -> tuple[list[dict], list[tuple[int, int, int]]]:
    parts = block_body.split(":::", 1)
    if len(parts) != 2:
        return [], []
    # 简化的 m_atom / m_bond 提取走专用块搜索
    return [], []


def _parse_mae(text: str) -> dict:
    def _extract_table(tbl_name: str) -> tuple[list[str], list[list[str]]]:
        pat = re.compile(rf"(?ms)\b{tbl_name}\s*\[\s*\d+\s*\]\s*\{{(.*?):::(.*?):::")
        m = pat.search(text)
        if not m:
            return [], []
        cols = [
            ln.strip()
            for ln in m.group(1).splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        rows = [
            _split_m2io_row(ln.strip())
            for ln in m.group(2).splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        return cols, rows

    acols, arows = _extract_table("m_atom")
    if not acols or not arows:
        return {"frames": [], "bonds": None, "format": "mae", "title": "", "cell": None}
    # 第 0 列总是行序号（未在 header 列名列出）
    col_pos = {name: idx + 1 for idx, name in enumerate(acols)}
    ix = col_pos.get("r_m_x_coord", -1)
    iy = col_pos.get("r_m_y_coord", -1)
    iz = col_pos.get("r_m_z_coord", -1)
    iznum = col_pos.get("i_m_atomic_number", -1)
    iname = col_pos.get("s_m_pdb_atom_name", -1)
    atoms: list[dict] = []
    id_to_idx: dict[int, int] = {}
    if ix >= 0 and iy >= 0 and iz >= 0:
        for row in arows:
            if len(row) <= max(ix, iy, iz):
                continue
            sym = _el_from_z(_fnum(row[iznum])) if (iznum >= 0 and iznum < len(row) and row[iznum] != "<>") else None
            if not sym and iname >= 0 and iname < len(row):
                sym = _norm_el(row[iname])
            if not sym:
                continue
            try:
                aid = int(row[0])
                x, y, z = _fnum(row[ix]), _fnum(row[iy]), _fnum(row[iz])
            except ValueError:
                continue
            id_to_idx[aid] = len(atoms)
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})

    bcols, brows = _extract_table("m_bond")
    bpos = {name: idx + 1 for idx, name in enumerate(bcols)}
    i1, i2, io = bpos.get("i_m_from", -1), bpos.get("i_m_to", -1), bpos.get("i_m_order", -1)
    bonds: list[tuple[int, int, int]] = []
    if i1 >= 0 and i2 >= 0:
        for row in brows:
            if len(row) <= max(i1, i2):
                continue
            try:
                a1 = id_to_idx.get(int(row[i1]))
                a2 = id_to_idx.get(int(row[i2]))
                order = int(row[io]) if (io >= 0 and io < len(row)) else 1
            except ValueError:
                continue
            if a1 is not None and a2 is not None and a1 != a2:
                bonds.append((a1, a2, _norm_bond_order(order)))
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "mae", "title": "", "cell": None}


# ---------------------------------------------------------------- Chem3D Binary (.c3d / .c3t)

def parse_c3d_bytes(data: bytes) -> dict:
    """解析 Chem3D 二进制文件（`.c3d` / `.c3t`，magic ``PcDNIW``）。"""
    if len(data) < 20 or data[:6] != b"PcDNIW":
        raise ValueError(tr("不是合法的 Chem3D PcDNIW 二进制文件"))
    n_atoms, _n_bonds, _ = struct.unpack_from("<HHH", data, 6)
    if n_atoms <= 0 or n_atoms > 200000:
        raise ValueError(tr("Chem3D 原子数异常：{n}").format(n=n_atoms))

    pos_trac = data.find(b"traC")
    pos_bmys = data.find(b"bmys")
    if pos_trac < 0 or pos_bmys < 0:
        raise ValueError(tr("Chem3D 二进制文件缺少 traC / bmys 坐标与元素块"))

    # 定位 traC 块后的双精度坐标：兼容头部与载荷之间紧跟的 4 字节大小头或直接 24*N 字节
    coord_off = -1
    for hdr_skip in (4, 8, 12):
        cand = pos_trac + hdr_skip
        if cand + n_atoms * 24 <= len(data):
            # 抽样前两个坐标检查数值范围是否合理（|x| < 1e4 Å，非 NaN/subnormal）
            vals = struct.unpack_from("<3d", data, cand)
            if all(math.isfinite(v) and (abs(v) == 0.0 or 1e-8 < abs(v) < 1e4) for v in vals):
                coord_off = cand
                break
    if coord_off < 0:
        coord_off = pos_trac + 4

    # 定位 bmys 元素符号流（每条为 [len_byte, ascii...] 按 4 字节对齐）
    sym_off = -1
    for hdr_skip in (4, 8, 12):
        cand = pos_bmys + hdr_skip
        if cand + 4 <= len(data):
            slen = data[cand]
            if 1 <= slen <= 3 and _norm_el(data[cand + 1:cand + 1 + slen].decode("ascii", errors="ignore")):
                sym_off = cand
                break
    if sym_off < 0:
        sym_off = pos_bmys + 4

    atoms: list[dict] = []
    cur_s = sym_off
    for idx_a in range(n_atoms):
        if coord_off + (idx_a + 1) * 24 > len(data) or cur_s >= len(data):
            break
        x, y, z = struct.unpack_from("<3d", data, coord_off + idx_a * 24)
        slen = data[cur_s]
        raw_sym = data[cur_s + 1:cur_s + 1 + slen].decode("ascii", errors="ignore")
        rec_stride = max(4, ((1 + slen + 3) // 4) * 4)
        cur_s += rec_stride
        sym = _norm_el(raw_sym)
        if sym:
            atoms.append({"symbol": sym, "x": float(x), "y": float(y), "z": float(z)})

    frames = [_to_frame(atoms, "")] if len(atoms) == n_atoms else []
    return {"frames": frames, "bonds": None, "format": "c3d", "title": "", "cell": None}


# ---------------------------------------------------------------- Alchemy (.alc) / Chem3D CT (.ct) / MCM / MSM / SMD / SML

def _parse_alc(text: str) -> dict:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {"frames": [], "bonds": None, "format": "alc", "title": "", "cell": None}
    m = re.match(r"^(\d+)\s+ATOMS(?:\s*,\s*(\d+)\s+BONDS)?", lines[0], re.I)
    if not m:
        return {"frames": [], "bonds": None, "format": "alc", "title": "", "cell": None}
    n_at = int(m.group(1))
    n_bd = int(m.group(2) or 0)
    atoms: list[dict] = []
    id_to_idx: dict[int, int] = {}
    for ln in lines[1:1 + n_at]:
        parts = ln.split()
        if len(parts) >= 5:
            sym = _alchemy_or_sybyl_el(parts[1])
            if not sym:
                continue
            try:
                aid = int(parts[0])
                x, y, z = _fnum(parts[2]), _fnum(parts[3]), _fnum(parts[4])
            except ValueError:
                continue
            id_to_idx[aid] = len(atoms)
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
    bonds: list[tuple[int, int, int]] = []
    for ln in lines[1 + n_at:1 + n_at + n_bd]:
        parts = ln.split()
        if len(parts) >= 4:
            try:
                a1 = id_to_idx.get(int(parts[1]))
                a2 = id_to_idx.get(int(parts[2]))
            except ValueError:
                continue
            if a1 is not None and a2 is not None and a1 != a2:
                bonds.append((a1, a2, _norm_bond_order(parts[3])))
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "alc", "title": "", "cell": None}


def _parse_ct(text: str) -> dict:
    lines = text.splitlines()
    if len(lines) < 3:
        return {"frames": [], "bonds": None, "format": "ct", "title": "", "cell": None}
    title = lines[0].strip()
    sp = lines[1].split()
    if not sp or not sp[0].isdigit():
        return {"frames": [], "bonds": None, "format": "ct", "title": title, "cell": None}
    n_at = int(sp[0])
    n_bd = int(sp[1]) if len(sp) > 1 and sp[1].isdigit() else 0
    atoms: list[dict] = []
    for ln in lines[2:2 + n_at]:
        parts = ln.split()
        if len(parts) >= 4:
            sym = _norm_el(parts[3])
            if not sym:
                continue
            try:
                atoms.append({"symbol": sym, "x": _fnum(parts[0]), "y": _fnum(parts[1]), "z": _fnum(parts[2])})
            except ValueError:
                continue
    bonds: list[tuple[int, int, int]] = []
    for ln in lines[2 + n_at:2 + n_at + n_bd]:
        parts = ln.split()
        if len(parts) >= 3:
            try:
                a1, a2 = int(parts[0]) - 1, int(parts[1]) - 1
                if 0 <= a1 < len(atoms) and 0 <= a2 < len(atoms) and a1 != a2:
                    bonds.append((a1, a2, _norm_bond_order(parts[2])))
            except ValueError:
                continue
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "ct", "title": title, "cell": None}


def _parse_mcm(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return {"frames": [], "bonds": None, "format": "mcm", "title": "", "cell": None}
    head = lines[0].split()
    if not head or not head[0].isdigit():
        return {"frames": [], "bonds": None, "format": "mcm", "title": "", "cell": None}
    n_at = int(head[0])
    title = lines[0][len(head[0]):].strip()
    atoms: list[dict] = []
    bond_seen: dict[tuple[int, int], int] = {}
    for idx_a, ln in enumerate(lines[1:1 + n_at]):
        parts = ln.split()
        if len(parts) < 16:
            continue
        try:
            mtype = int(parts[0])
            x, y, z = _fnum(parts[13]), _fnum(parts[14]), _fnum(parts[15])
        except ValueError:
            continue
        sym = _MMOD_TYPE_TO_EL.get(mtype)
        if not sym:
            continue
        atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        for pair_i in range(1, 13, 2):
            try:
                nb = int(parts[pair_i]) - 1
                bo = int(parts[pair_i + 1])
            except ValueError:
                continue
            if 0 <= nb < n_at and nb != idx_a and bo > 0:
                a, b = (idx_a, nb) if idx_a < nb else (nb, idx_a)
                bond_seen[(a, b)] = max(bond_seen.get((a, b), 1), _norm_bond_order(bo))
    bonds = [(a, b, o) for (a, b), o in sorted(bond_seen.items())]
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "mcm", "title": title, "cell": None}


def _parse_msm(text: str) -> dict:
    lines = text.splitlines()
    atoms: list[dict] = []
    bonds: list[tuple[int, int, int]] = []
    id_to_idx: dict[int, int] = {}
    section = ""
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("!"):
            continue
        if s.startswith("*"):
            low = s.lower()
            if "atom list" in low:
                section = "atoms"
            elif "atom#" in low:
                continue
            elif section == "atoms" and not atoms:
                continue
            else:
                section = ""
            continue
        if section == "atoms":
            parts = s.split()
            if len(parts) >= 8 and parts[0].isdigit():
                sym = _norm_el(parts[1])
                if not sym:
                    continue
                try:
                    aid = int(parts[0])
                    x, y, z = _fnum(parts[5]), _fnum(parts[6]), _fnum(parts[7])
                except ValueError:
                    continue
                id_to_idx[aid] = len(atoms)
                atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "msm", "title": "", "cell": None}


def _parse_smd(text: str) -> dict:
    lines = text.splitlines()
    n = len(lines)
    symbols: list[str] = []
    bonds: list[tuple[int, int, int]] = []
    coords: list[tuple[float, float, float]] = []
    i = 0
    while i < n:
        s = lines[i].strip()
        if s.startswith(">CT"):
            i += 1
            if i < n:
                sp = lines[i].split()
                n_at = int(sp[0]) if sp and sp[0].isdigit() else 0
                n_bd = int(sp[1]) if len(sp) > 1 and sp[1].isdigit() else 0
                i += 1
                for _ in range(n_at):
                    if i < n:
                        ap = lines[i].split()
                        sym = _norm_el(ap[0]) if ap else None
                        if sym:
                            symbols.append(sym)
                        i += 1
                for _ in range(n_bd):
                    if i < n:
                        bp = lines[i].split()
                        if len(bp) >= 3:
                            try:
                                a1, a2 = int(bp[0]) - 1, int(bp[1]) - 1
                                if a1 >= 0 and a2 >= 0 and a1 != a2:
                                    bonds.append((a1, a2, _norm_bond_order(bp[2])))
                            except ValueError:
                                pass
                        i += 1
                continue
        elif s.startswith(">CO"):
            i += 1
            while i < n and not lines[i].strip().startswith(">"):
                cp = lines[i].split()
                if len(cp) >= 3 and all(_FLOAT_RE.match(cp[k]) for k in (0, 1, 2)):
                    # SMD >CO Points 存储 1e-4 Å 整数坐标（如 29928 -> 2.9928 Å）
                    scale = 1.0 if ("." in cp[0] or "." in cp[1] or "." in cp[2]) else 1e-4
                    coords.append((_fnum(cp[0]) * scale, _fnum(cp[1]) * scale, _fnum(cp[2]) * scale))
                i += 1
            continue
        i += 1

    atoms = [
        {"symbol": symbols[k], "x": coords[k][0], "y": coords[k][1], "z": coords[k][2]}
        for k in range(min(len(symbols), len(coords)))
    ]
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "smd", "title": "", "cell": None}


def _parse_sml(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {"frames": [], "bonds": None, "format": "sml", "title": "", "cell": None}
    m = re.match(r"^\s*(\d+)\s+MOL\b(.*)$", lines[0], re.I)
    if not m:
        return {"frames": [], "bonds": None, "format": "sml", "title": "", "cell": None}
    n_at = int(m.group(1))
    title = m.group(2).strip()
    atoms: list[dict] = []
    id_to_idx: dict[int, int] = {}
    for ln in lines[1:1 + n_at]:
        parts = ln.split()
        if len(parts) >= 5 and parts[0].isdigit():
            aid = int(parts[0])
            # 第 4 列起可能为 "-0.1531C"（坐标紧贴元素）或分列 "-0.1531 C"
            mz = _SML_COORD_Z_ELM_RE.match(parts[4])
            if mz:
                z = _fnum(mz.group(1))
                sym = _norm_el(mz.group(2))
            elif len(parts) >= 6:
                z = _fnum(parts[4])
                sym = _norm_el(parts[5])
            else:
                continue
            if not sym:
                continue
            try:
                x, y = _fnum(parts[2]), _fnum(parts[3])
            except ValueError:
                continue
            id_to_idx[aid] = len(atoms)
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
    bonds: list[tuple[int, int, int]] = []
    for ln in lines[1 + n_at:]:
        s = ln.strip()
        if re.match(r"^0\s+MOL\b", s, re.I):
            break
        parts = s.split()
        if len(parts) >= 4 and parts[0].isdigit():
            try:
                a1 = id_to_idx.get(int(parts[1]))
                a2 = id_to_idx.get(int(parts[2]))
                order = int(parts[3])
            except ValueError:
                continue
            if a1 is not None and a2 is not None and a1 != a2:
                bonds.append((a1, a2, _norm_bond_order(order)))
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "sml", "title": title, "cell": None}


# ---------------------------------------------------------------- MOPAC (.mop / .mopin) & Chem3D/MM2 INT (.int)

def _parse_mopac(text: str) -> dict:
    lines = text.splitlines()
    # 跳过前 3 行 MOPAC 关键词/标题/注释
    geom_lines = lines[3:] if len(lines) > 3 else lines
    atoms: list[dict] = []
    coords: list[np.ndarray] = []
    for raw in geom_lines:
        s = raw.strip()
        if not s:
            if atoms:
                break
            continue
        parts = s.split()
        sym = _norm_el(parts[0])
        if not sym or len(parts) < 4:
            continue
        # MOPAC Z-matrix: Sym r f a f d f na nb nc (共 10 列，且后 3 列为整数参考索引)
        if len(parts) >= 10 and parts[7].isdigit() and parts[8].isdigit() and parts[9].isdigit():
            try:
                r = _fnum(parts[1])
                ang = _fnum(parts[3])
                dih = _fnum(parts[5])
                na, nb, nc = int(parts[7]) - 1, int(parts[8]) - 1, int(parts[9]) - 1
            except ValueError:
                continue
            if na < 0:
                p = np.zeros(3, dtype=np.float64)
            elif nb < 0:
                p = _place_zmat_atom(coords, na, r)
            elif nc < 0:
                p = _place_zmat_atom(coords, na, r, nb, ang)
            else:
                p = _place_zmat_atom(coords, na, r, nb, ang, nc, dih)
            coords.append(p)
            atoms.append({"symbol": sym, "x": float(p[0]), "y": float(p[1]), "z": float(p[2])})
        else:
            # 笛卡尔坐标：Sym x fx y fy z fz（6 或 7 列）或 Sym x y z
            try:
                if len(parts) >= 7:
                    x, y, z = _fnum(parts[1]), _fnum(parts[3]), _fnum(parts[5])
                elif len(parts) >= 6:
                    x, y, z = _fnum(parts[1]), _fnum(parts[3]), _fnum(parts[5]) if _FLOAT_RE.match(parts[5]) else _fnum(parts[3])
                else:
                    x, y, z = _fnum(parts[1]), _fnum(parts[2]), _fnum(parts[3])
            except ValueError:
                continue
            p = np.array([x, y, z], dtype=np.float64)
            coords.append(p)
            atoms.append({"symbol": sym, "x": float(p[0]), "y": float(p[1]), "z": float(p[2])})
    frames = [_to_frame(atoms, "")] if atoms else []
    return {"frames": frames, "bonds": None, "format": "mopac", "title": "", "cell": None}


def _parse_int_zmat(text: str) -> dict:
    """解析 Chem3D / Tinker MM2 内坐标 `.int`（含手性双键角与环形闭合键）。"""
    lines = text.splitlines()
    title = lines[0].strip() if lines else ""
    atoms_rows: list[list[str]] = []
    extra_bonds: list[tuple[int, int, int]] = []
    past_blank = False
    for raw in lines[1:]:
        s = raw.strip()
        if not s:
            if atoms_rows:
                past_blank = True
            continue
        parts = s.split()
        if not past_blank:
            atoms_rows.append(parts)
        elif len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            a1, a2 = int(parts[0]) - 1, int(parts[1]) - 1
            if a1 != a2:
                extra_bonds.append((a1, a2, 1))

    coords: list[np.ndarray] = []
    atoms: list[dict] = []
    bonds: list[tuple[int, int, int]] = []
    for idx_a, parts in enumerate(atoms_rows):
        if not parts[0].isdigit():
            continue
        mm2_t = int(parts[0])
        sym = _MM2_TYPE_TO_EL.get(mm2_t)
        if sym is None:
            sym = "C"
        try:
            if len(parts) == 1:
                p = np.zeros(3, dtype=np.float64)
            elif len(parts) == 3:
                a1, r = int(parts[1]) - 1, _fnum(parts[2])
                p = _place_zmat_atom(coords, a1, r)
                if 0 <= a1 < idx_a:
                    bonds.append((a1, idx_a, 1))
            elif len(parts) == 5:
                a1, r, a2, ang = int(parts[1]) - 1, _fnum(parts[2]), int(parts[3]) - 1, _fnum(parts[4])
                p = _place_zmat_atom(coords, a1, r, a2, ang)
                if 0 <= a1 < idx_a:
                    bonds.append((a1, idx_a, 1))
            else:
                a1, r = int(parts[1]) - 1, _fnum(parts[2])
                a2, ang = int(parts[3]) - 1, _fnum(parts[4])
                a3, val = int(parts[5]) - 1, _fnum(parts[6])
                chiral = int(parts[7]) if len(parts) >= 8 and parts[7].lstrip("+-").isdigit() else 0
                p = _place_zmat_atom(coords, a1, r, a2, ang, a3, val, chiral=chiral)
                if 0 <= a1 < idx_a:
                    bonds.append((a1, idx_a, 1))
        except (ValueError, IndexError):
            p = np.zeros(3, dtype=np.float64)
        coords.append(p)
        atoms.append({"symbol": sym, "x": float(p[0]), "y": float(p[1]), "z": float(p[2])})

    for a1, a2, o in extra_bonds:
        if 0 <= a1 < len(atoms) and 0 <= a2 < len(atoms):
            bonds.append((a1, a2, o))
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": bonds or None, "format": "int", "title": title, "cell": None}


# ---------------------------------------------------------------- GROMACS (.gro) & VASP (POSCAR / CONTCAR)

def _parse_gro(text: str) -> dict:
    lines = text.splitlines()
    n_lines = len(lines)
    i = 0
    frames: list[dict] = []
    first_title = ""
    while i + 2 < n_lines:
        title = lines[i].strip()
        try:
            n_at = int(lines[i + 1].strip())
        except ValueError:
            break
        if n_at <= 0 or i + 2 + n_at >= n_lines:
            break
        atoms: list[dict] = []
        for row in lines[i + 2:i + 2 + n_at]:
            if len(row) < 44:
                parts = row.split()
                if len(parts) >= 6:
                    sym = _norm_el(parts[1])
                    if sym:
                        atoms.append({"symbol": sym, "x": _fnum(parts[3]) * 10.0, "y": _fnum(parts[4]) * 10.0, "z": _fnum(parts[5]) * 10.0})
                continue
            aname = row[10:15].strip()
            sym = _norm_el(aname) or _norm_el(aname[:1])
            if not sym:
                continue
            try:
                x = _fnum(row[20:28]) * 10.0
                y = _fnum(row[28:36]) * 10.0
                z = _fnum(row[36:44]) * 10.0
            except ValueError:
                continue
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        if atoms:
            frames.append(_to_frame(atoms, title))
            if not first_title:
                first_title = title
        i += 2 + n_at + 1  # box line
    return {"frames": frames, "bonds": None, "format": "gro", "title": first_title, "cell": None}


def _parse_vasp(text: str) -> dict:
    lines = text.splitlines()
    if len(lines) < 8:
        return {"frames": [], "bonds": None, "format": "vasp", "title": "", "cell": None}
    title = lines[0].strip()
    scales = [_fnum(k) for k in lines[1].split()]
    if len(scales) not in (1,3) or not np.isfinite(scales).all() or 0. in scales or (len(scales)==3 and min(scales)<=0):
        raise UnsupportedElement(tr("POSCAR 缩放系数无效。"))
    scale = scales[0]
    vecs = np.array([[_fnum(x) for x in lines[k].split()[:3]] for k in (2, 3, 4)], dtype=np.float64)
    if scale < 0:
        vol = abs(float(np.linalg.det(vecs)))
        scale = ((-scale) / max(1e-12, vol)) ** (1.0 / 3.0)
    if len(scales)==3:
        scale = np.array(scales)
    lat = vecs * scale
    if not np.isfinite(lat).all() or abs(float(np.linalg.det(lat)))<1.e-12:
        raise UnsupportedElement(tr("POSCAR 晶格无效。"))

    tok5 = lines[5].split()
    idx = 5
    if tok5 and all(t.isdigit() for t in tok5):
        # VASP 4（无元素符号行）
        counts = [int(t) for t in tok5]
        symbols_list = [_norm_el(s) if s.isalpha() else None for s in title.split()]
        idx = 6
    else:
        symbols_list = [_norm_el(t) for t in tok5]
        counts = [int(t) for t in lines[6].split()]
        idx = 7

    if len(symbols_list)!=len(counts) or not all(symbols_list) or any(c<0 for c in counts):
        problem=UnsupportedElement(tr("请按物种顺序补充 POSCAR 元素行。数量为 {counts}。",counts=" ".join(map(str,counts))))
        problem.species_counts=counts
        problem.source=text
        raise problem

    if idx < len(lines) and lines[idx].strip()[:1].lower() == "s":
        idx += 1  # Selective dynamics
    coord_mode = lines[idx].strip()[:1].lower() if idx < len(lines) else "d"
    idx += 1

    expanded_syms: list[str] = []
    for sym, cnt in zip(symbols_list, counts):
        expanded_syms.extend([sym] * cnt)

    atoms: list[dict] = []
    is_direct = coord_mode == "d"
    for sym, ln in zip(expanded_syms, lines[idx:idx + len(expanded_syms)]):
        parts = ln.split()
        if len(parts) < 3:
            continue
        vec = np.array([_fnum(parts[0]), _fnum(parts[1]), _fnum(parts[2])], dtype=np.float64)
        xyz = (vec @ lat) if is_direct else (vec * scale)
        atoms.append({"symbol": sym, "x": float(xyz[0]), "y": float(xyz[1]), "z": float(xyz[2])})

    if len(atoms)!=sum(counts) or coord_mode not in ("d","c","k"):
        raise UnsupportedElement(tr("POSCAR 坐标行数或类型无效。"))

    a, b, c = (float(np.linalg.norm(lat[k])) for k in range(3))
    cell = {"a": a, "b": b, "c": c, "vectors": lat.tolist()}
    frames = [_to_frame(atoms, title)] if atoms else []
    return {"frames": frames, "bonds": None, "format": "vasp", "title": title, "cell": cell, "periodic": (True,True,True)}


# ---------------------------------------------------------------- 统一调度入口

def parse_structure_text(text: str, ext: str = "", name: str = "") -> dict:
    """按文件扩展名与内容自动识别并解析为 ``{frames, bonds, format, title, cell}``。"""
    low_ext = (ext or "").lower()
    up_name = (name or "").upper()
    if low_ext == ".rdl":
        raise ValueError(tr("RDL 文件仅包含连接拓扑，不含三维坐标"))

    if low_ext in (".mol", ".sdf", ".sd", ".mdl") or "V2000" in text or "V3000" in text or "$$$$" in text:
        res = _parse_mol_or_sdf(text)
        if res["frames"]:
            return res
    if low_ext == ".mol2" or "@<TRIPOS>ATOM" in text.upper():
        res = _parse_mol2(text)
        if res["frames"]:
            return res
    if low_ext in (".pdb", ".ent") or re.search(r"(?m)^(?:ATOM  |HETATM)", text):
        res = _parse_pdb(text)
        if res["frames"]:
            return res
    if low_ext in (".cif", ".mmcif") or "_atom_site_" in text.lower() or "_atom_site." in text.lower():
        res = _parse_cif(text)
        if res["frames"]:
            return res
    if low_ext == ".c3xml" or "<C3XML" in text:
        res = _parse_c3xml(text)
        if res["frames"]:
            return res
    if low_ext == ".cdxml" or "<CDXML" in text:
        res = _parse_cdxml_3d(text)
        if res["frames"]:
            return res
        raise ValueError(tr("CDXML 文件不含三维坐标（将尝试作为二维结构生成三维构象）"))
    if low_ext == ".cml" or "<atomArray" in text or "xml-cml.org" in text:
        res = _parse_cml(text)
        if res["frames"]:
            return res
    if low_ext == ".mae" or "s_m_m2io_version" in text or "m_atom[" in text:
        res = _parse_mae(text)
        if res["frames"]:
            return res
    if low_ext == ".inp" or "$DATA" in text.upper():
        res = _parse_gamess_inp(text)
        if res["frames"]:
            return res
    if low_ext in (".gjf", ".com"):
        res = _parse_gjf(text)
        if res["frames"]:
            return res
    if low_ext == ".alc" or re.match(r"^\s*\d+\s+ATOMS\b", text, re.I):
        res = _parse_alc(text)
        if res["frames"]:
            return res
    if low_ext == ".mcm":
        res = _parse_mcm(text)
        if res["frames"]:
            return res
    if low_ext == ".msm" or "! Polygen" in text or "* Atom List" in text:
        res = _parse_msm(text)
        if res["frames"]:
            return res
    if low_ext == ".smd" or ">CT" in text:
        res = _parse_smd(text)
        if res["frames"]:
            return res
    if low_ext == ".sml" or re.match(r"^\s*\d+\s+MOL\b", text, re.I):
        res = _parse_sml(text)
        if res["frames"]:
            return res
    if low_ext == ".ct":
        res = _parse_ct(text)
        if res["frames"]:
            return res
    if low_ext in (".mop", ".mopin"):
        res = _parse_mopac(text)
        if res["frames"]:
            return res
    if low_ext == ".int":
        res = _parse_int_zmat(text)
        if res["frames"]:
            return res
    if low_ext == ".gro":
        res = _parse_gro(text)
        if res["frames"]:
            return res
    if low_ext == ".vasp" or up_name in ("POSCAR", "CONTCAR") or up_name.startswith(("POSCAR", "CONTCAR")):
        res = _parse_vasp(text)
        if res["frames"]:
            return res

    # XYZ / Tinker XYZ / CC1 / CC2 / 裸坐标兜底
    res = _parse_xyz_tinker_or_cc(text)
    if res["frames"]:
        return res
    raise ValueError(tr("无法从结构文件中解析到有效的原子坐标：{name}").format(name=name or low_ext or "text"))


def parse_output_atoms(*,path=None,text=None):
    """Geometry-only interface for structure tools, also supporting mapped outputs."""
    from .orca_out import quick_peek_orca_out,geometry_from_output
    if path is not None:
        result=quick_peek_orca_out(path)
        atoms=result.get("geometry") if result else None
    else:
        atoms=geometry_from_output(text or "")
    if not atoms:
        raise ValueError(tr("没有可用的完整笛卡尔坐标表。"))
    return atoms


def parse_structure_file(path: str | Path) -> dict:
    """读取任意受支持的三维分子结构文件 -> ``{frames, bonds, format, title, cell}``。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".rdl":
        raise ValueError(tr("RDL 文件仅包含连接拓扑，不含三维坐标：{name}").format(name=p.name))
    with open(p, "rb") as fh:
        magic = fh.read(16)
    if magic.startswith(b"PcDNIW"):
        return parse_c3d_bytes(p.read_bytes())
    text = read_text(p)[0]
    return parse_structure_text(text, ext=ext, name=p.name)
