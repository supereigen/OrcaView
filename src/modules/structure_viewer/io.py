# -*- coding: utf-8 -*-
"""structure_viewer.io —— 结构文件读写（.xyz / ORCA .out / .molden [Atoms]）。

只依赖同模块 model.py；编码兜底：ORCA 输出经 PowerShell 重定向可能是 UTF-16。
"""
from __future__ import annotations

import math
from pathlib import Path
import re

from core.i18n import tr
from core.textio import detect_encoding, read_text

from .model import Atom, Structure, ELEMENT_SYMBOLS, _norm_sym

BOHR_TO_ANGSTROM = 0.529177210903


def _read_text(path: str | Path) -> str:
    """统一编码读取（UTF-8 / BOM / 有无 BOM 的 UTF-16），见 core.textio。"""
    return read_text(path)[0]


def _is_element_token(token: str) -> bool:
    return token.capitalize() in ELEMENT_SYMBOLS


# ── .xyz ──────────────────────────────────────────────────────────────
def read_xyz(text: str) -> Structure:
    """解析单帧或多帧 .xyz 文本：多帧轨迹时默认提取最后一步（最后一帧）结构坐标。"""
    raw_lines = text.splitlines()
    n_total = len(raw_lines)
    idx = 0
    while idx < n_total and not raw_lines[idx].strip():
        idx += 1
    if idx >= n_total:
        raise ValueError(tr("xyz 文件为空"))

    last_atoms: list[Atom] = []
    while idx < n_total:
        head = raw_lines[idx].strip()
        if not head:
            idx += 1
            continue
        try:
            n = int(head)
        except ValueError as exc:
            raise ValueError(tr("xyz 帧首行不是原子数：{ln}").format(ln=raw_lines[idx])) from exc
        if n <= 0 or idx + 2 > n_total:
            raise ValueError(tr("xyz 文件过短（至少需要 原子数 + 注释 + 1 个原子）"))
        # idx + 1 为注释行（允许为空行），其后紧跟 n 行原子坐标
        cursor = idx + 2
        frame_atoms: list[Atom] = []
        while cursor < n_total and len(frame_atoms) < n:
            ln = raw_lines[cursor].strip()
            cursor += 1
            if not ln:
                continue
            parts = ln.split()
            if len(parts) < 4 or not _is_element_token(parts[0]):
                raise ValueError(tr("xyz 原子行格式无效：{ln}").format(ln=ln))
            try:
                x, y, z = (float(parts[k].replace("D", "E").replace("d", "e")) for k in (1, 2, 3))
            except ValueError as exc:
                raise ValueError(tr("xyz 坐标数值无效：{ln}").format(ln=ln)) from exc
            if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
                raise ValueError(tr("xyz 坐标数值无效：{ln}").format(ln=ln))
            frame_atoms.append(Atom(_norm_sym(parts[0]), x, y, z))
        if len(frame_atoms) != n:
            raise ValueError(tr("xyz 原子数声明 {n}，实际解析 {m}").format(n=n, m=len(frame_atoms)))
        last_atoms = frame_atoms
        idx = cursor
        while idx < n_total and not raw_lines[idx].strip():
            idx += 1

    if not last_atoms:
        raise ValueError("xyz 中没有解析到任何原子")
    return Structure(last_atoms)


def write_xyz(struct: Structure, path: str | Path, comment: str = "") -> None:
    import file_output
    file_output.export_text(path, struct.to_xyz(comment), overwrite=True).require_success()


# ── ORCA .out 几何 ────────────────────────────────────────────────────
def read_orca_geometry(text: str) -> Structure:
    """解析 ORCA 输出里最后一个 CARTESIAN COORDINATES (ANGSTROEM) 块。

    只取“最后一块”= 优化后的最终结构；用 rfind 尾部定位，O(n) 一次扫描，
    避免把每个块的子串都复制出来（大文件 + 多步优化时省下成片内存拷贝）。
    """
    marker = "CARTESIAN COORDINATES (ANGSTROEM)"
    pos = text.rfind(marker)
    bohr = False
    if pos == -1:
        marker = "CARTESIAN COORDINATES (A.U.)"
        pos = text.rfind(marker)
        bohr = True
    if pos == -1:
        raise ValueError("ORCA 输出中没有找到 CARTESIAN COORDINATES 几何块")
    return _parse_cartesian_block(text[pos:], bohr=bohr)


def _parse_cartesian_block(block: str, bohr: bool = False) -> Structure:
    """只读连续的原子行：分隔线之后逐行解析，遇到第一个非原子行即停。

    ORCA 的 ANGSTROEM 块后面紧跟着 A.U. 块，必须截断，否则原子翻倍。
    """
    atoms: list[Atom] = []
    factor = BOHR_TO_ANGSTROM if bohr else 1.0
    started = False
    for line in block.splitlines():
        parts = line.split()
        if len(parts) >= 4 and _is_element_token(parts[0]):
            try:
                x, y, z = (float(parts[i].replace("D", "E").replace("d", "e"))
                           for i in (1, 2, 3))
            except ValueError:
                break
            atoms.append(Atom(_norm_sym(parts[0]), x * factor, y * factor, z * factor))
            started = True
        elif started:
            break  # 原子行序列结束（空行 / 下一个块的头）
    if not atoms:
        raise ValueError("几何块中没有解析到原子行")
    return Structure(atoms)


# ── .molden [Atoms] ───────────────────────────────────────────────────
def read_molden_atoms(text: str) -> Structure:
    from core.molden_records import read_atoms
    atoms = [Atom(_norm_sym(a.symbol), a.x, a.y, a.z) for a in read_atoms(text)]
    return Structure(atoms)


# ── ORCA .inp 输入文件 & 通用文本坐标兜底 ─────────────────────────────
_INP_XYZ_HEAD = re.compile(
    r"^[ \t]*\*[ \t]*(xyz|xyzfile)[ \t]+([-+]?\d+)[ \t]+(\d+)(?:[ \t]+([^\r\n]+))?[ \t]*\r?$",
    re.I | re.M)


def read_orca_inp_meta(text: str) -> dict:
    """从 ORCA .inp 提取关键词路线、电荷与多重度（供顶栏与保存/作业提交复用）。"""
    routes: list[str] = []
    from core.orca_coordinates import NEW_JOB
    text = NEW_JOB.split(text, 1)[0]
    for raw in text.splitlines():
        ln = raw.split("#", 1)[0].strip()
        if ln.startswith("!"):
            body = ln.lstrip("!").strip()
            if body:
                routes.append(body)
    charge = None
    mult = None
    m = _INP_XYZ_HEAD.search(text)
    if m:
        charge = int(m.group(2))
        mult = int(m.group(3))
    return {
        "route": " ".join(routes),
        "charge": charge,
        "multiplicity": mult,
    }


def read_orca_inp(text: str, base_dir: Path | None = None, *, replacement=None) -> Structure:
    from core.orca_coordinates import attach, read_centers

    centers = read_centers(text, base_dir, replacement=replacement)
    from core.display_metadata import declarations
    from core.orca_coordinates import NEW_JOB
    struct=attach(Structure([Atom(c.symbol, *c.xyz) for c in centers]), centers)
    struct.input_metadata.update(declarations(NEW_JOB.split(text)[0],[a.symbol for a in centers],
                                               struct.input_metadata.get("xyz_labels")))
    return struct


def read_bare_coords(text: str) -> Structure:
    """通用文本坐标兜底：从任意扩展名文本中提取 `元素 x y z` 笛卡尔坐标行。"""
    atoms: list[Atom] = []
    for raw in text.splitlines():
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        parts = ln.split()
        if len(parts) >= 4 and _is_element_token(parts[0].rstrip(":")):
            try:
                x, y, z = (float(parts[i].replace("D", "E").replace("d", "e")) for i in (1, 2, 3))
            except ValueError:
                continue
            atoms.append(Atom(_norm_sym(parts[0].rstrip(":")), x, y, z))
    if not atoms:
        raise ValueError("文本中未解析到任何有效原子坐标（元素 x y z）")
    return Structure(atoms)


# ── 统一入口 ──────────────────────────────────────────────────────────
def load_frames(path, *, strict=False):
    """Parse structure and trajectory in one pass; reject an incomplete reload."""
    from parsing.structure_formats import parse_structure_file, UnsupportedElement
    p=Path(path)
    try:
        parsed=parse_structure_file(p)
        if strict and not parsed.get("complete",True):
            raise ValueError(tr("原子数不一致"))
        frames=parsed.get("frames") or []
        if frames:
            atoms=frames[-1]["atoms"]
            if strict and p.suffix.lower()==".xyz":
                with p.open(encoding="utf-8-sig",errors="replace") as fh:
                    first=fh.readline().split()
                    if first and first[0].isdigit() and len(atoms)!=int(first[0]):
                        raise ValueError(tr("原子数不一致"))
            struct=Structure([Atom(_norm_sym(a["symbol"]),a["x"],a["y"],a["z"]) for a in atoms])
            struct.input_metadata = {
                k: parsed[k] for k in ("charge", "multiplicity", "program", "jobs", "job", "format", "cell", "periodic") if parsed.get(k) is not None
            }
            struct.input_bonds = list(parsed.get("bonds") or [])
            if any("residue" in a for a in atoms):
                struct.input_metadata["residues"]=[{k:a.get(k,"") for k in
                    ("model","chain","residue","residue_name","alt","insertion","serial","name")} for a in atoms]
            if all("atom_id" in a for a in atoms) and len({a["atom_id"] for a in atoms})==len(atoms):
                struct.input_metadata["source_ids"]=[a["atom_id"] for a in atoms]
            if parsed.get("format")=="gjf" and parsed.get("bonds") is not None:
                struct.input_metadata["explicit_graph"]=True
            if any("formal_charge" in a for a in atoms):
                struct.input_metadata["formal_charges"]=[a.get("formal_charge",0) for a in atoms]
            return struct, frames if len(frames)>1 else []
    except UnsupportedElement:
        raise
    except (ValueError,KeyError,IndexError):
        if strict or p.suffix.lower() in (".gjf",".com",".sdf",".mol",".mol2",".pdb",".ent"):
            raise
    return load(p), []


def load(path: str | Path) -> Structure:
    """按内容识别并读取结构（全量支持 .xyz/.mol/.sdf/.mol2/.pdb/.cif/.c3d/ORCA/Molden 等）。

    小文件整读；大文件（>5MB）走 mmap 只在尾部解码几何块，50MB .out 也近瞬间。
    """
    p = Path(path)
    with open(p, "rb") as fh:
        magic = fh.read(16)
    if magic.startswith(b"PcDNIW"):
        from parsing.structure_formats import parse_structure_file
        parsed = parse_structure_file(p)
        ats = (parsed.get("frames") or [{}])[-1].get("atoms") or []
        return Structure([Atom(_norm_sym(a["symbol"]), a["x"], a["y"], a["z"]) for a in ats])
    if p.suffix.lower()==".inp" or p.stat().st_size <= 5 * 1024 * 1024:
        return _load_text(_read_text(p), base_dir=p.parent, ext=p.suffix, name=p.name)
    return _load_large(p)


def _load_text(text: str, base_dir: Path | None = None, ext: str = "", name: str = "") -> Structure:
    if "Program Version" in text or "* O   R   C   A *" in text:
        return read_orca_geometry(text)
    if re.search(r"\[(?:molden format|atoms)\]", text, re.I):
        return read_molden_atoms(text)
    if _INP_XYZ_HEAD.search(text):
        return read_orca_inp(text, base_dir=base_dir)
    from parsing.structure_formats import parse_structure_text, UnsupportedElement
    try:
        parsed = parse_structure_text(text, ext=ext, name=name)
        ats = (parsed.get("frames") or [{}])[-1].get("atoms") or []
        if ats:
            return Structure([Atom(_norm_sym(a["symbol"]), a["x"], a["y"], a["z"]) for a in ats])
    except UnsupportedElement:
        raise
    except ValueError:
        if ext.lower() in (".gjf",".com",".sdf",".mol",".mol2",".pdb",".ent"):
            raise
    try:
        return read_xyz(text)
    except ValueError:
        return read_bare_coords(text)


def _load_large(p: Path) -> Structure:
    """大文件：mmap + 字节级 rfind，只解码需要的块，不把整个文件解码成 str。"""
    import mmap

    with open(p, "rb") as f:
        head = f.read(4096)
    enc, search_enc, _report = detect_encoding(head)

    def eb(s: str) -> bytes:
        return s.encode(search_enc)

    with open(p, "rb") as f:
        mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        if mm.find(eb("* O   R   C   A *")) != -1 or mm.find(eb("Program Version")) != -1:
            pos = mm.rfind(eb("CARTESIAN COORDINATES (ANGSTROEM)"))
            bohr = False
            if pos == -1:
                pos = mm.rfind(eb("CARTESIAN COORDINATES (A.U.)"))
                bohr = True
            if pos == -1:
                raise ValueError("ORCA 输出中没有找到 CARTESIAN COORDINATES 几何块")
            block = mm[pos:pos + 4 * 1024 * 1024].decode(enc, errors="replace")
            return _parse_cartesian_block(block, bohr=bohr)
        mpos = next((i for marker in ("[Atoms]", "[ATOMS]", "[atoms]")
                     if (i := mm.find(eb(marker))) >= 0), -1)
        if mpos != -1:
            chunk = mm[mpos:mpos + 2 * 1024 * 1024].decode(enc, errors="replace")
            return read_molden_atoms(chunk)
    return _load_text(_read_text(p))
