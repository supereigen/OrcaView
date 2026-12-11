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
    file_output.export_text(path, struct.to_xyz(comment), overwrite=True)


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
    """解析 .molden 的 [Atoms] 块。单位缺省 Å；AU/Bohr 自动换算。"""
    m = re.search(r"\[Atoms\]\s*([^\n]*)", text, re.I)
    if not m:
        raise ValueError("molden 文件中没有 [Atoms] 块")
    unit_line = m.group(1).strip().lower()
    bohr = "bohr" in unit_line or unit_line == "au"
    factor = BOHR_TO_ANGSTROM if bohr else 1.0

    tail = text[m.end():]
    tail = re.split(r"\[", tail, maxsplit=1)[0]  # 到下一个 [区块 为止
    atoms: list[Atom] = []
    for line in tail.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        if not _is_element_token(parts[0]):
            continue
        try:
            x, y, z = (float(parts[-3].replace("D", "E").replace("d", "e")),
                       float(parts[-2].replace("D", "E").replace("d", "e")),
                       float(parts[-1].replace("D", "E").replace("d", "e")))
        except ValueError:
            continue
        atoms.append(Atom(_norm_sym(parts[0]), x * factor, y * factor, z * factor))
    if not atoms:
        raise ValueError("molden [Atoms] 块中没有解析到原子")
    return Structure(atoms)


# ── ORCA .inp 输入文件 & 通用文本坐标兜底 ─────────────────────────────
_INP_XYZ_HEAD = re.compile(
    r"^[ \t]*\*[ \t]*(xyz|xyzfile)[ \t]+([-+]?\d+)[ \t]+(\d+)(?:[ \t]+([^\r\n]+))?[ \t]*\r?$",
    re.I | re.M)


def read_orca_inp_meta(text: str) -> dict:
    """从 ORCA .inp 提取关键词路线、电荷与多重度（供顶栏与保存/作业提交复用）。"""
    routes: list[str] = []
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


def read_orca_inp(text: str, base_dir: Path | None = None) -> Structure:
    """解析 ORCA 输入文件（支持 `* xyz` 内联坐标块与 `* xyzfile` 外链 .xyz）。"""
    m = _INP_XYZ_HEAD.search(text)
    if not m:
        raise ValueError("ORCA 输入文件中未找到 * xyz / * xyzfile 坐标块")
    kind = m.group(1).lower()
    if kind == "xyzfile":
        ref = (m.group(4) or "").split("#", 1)[0].strip().strip('"').strip("'")
        if not ref:
            raise ValueError("* xyzfile 缺少外部坐标文件名")
        p = Path(ref)
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        if p.is_file():
            return read_xyz(_read_text(p))
        # 外链 .xyz 缺失时，尝试从同目录 output.out / *.out 补全坐标
        if base_dir is not None:
            candidates = [base_dir / "output.out"] + sorted(base_dir.glob("*.out"))
            for cand in candidates:
                if cand.is_file():
                    try:
                        return _read_orca_out_coords(cand)
                    except Exception:  # noqa: BLE001
                        continue
        raise ValueError(f"未找到 * xyzfile 指定的坐标文件：{p}")

    # 检查 `!` 路线行是否声明了 Bohrs
    route_low = " ".join(
        ln.split("#", 1)[0].lower() for ln in text.splitlines() if ln.lstrip().startswith("!")
    )
    bohr = bool(re.search(r"\bbohrs?\b", route_low))
    factor = BOHR_TO_ANGSTROM if bohr else 1.0

    atoms: list[Atom] = []
    for raw in text[m.end():].splitlines():
        ln = raw.split("#", 1)[0].strip()
        if not ln:
            continue
        if ln.startswith("*"):
            break
        parts = ln.split()
        if len(parts) < 4:
            continue
        sym_tok = parts[0].rstrip(":")
        if not _is_element_token(sym_tok):
            continue
        try:
            x, y, z = (float(parts[i].replace("D", "E").replace("d", "e")) for i in (1, 2, 3))
        except ValueError:
            continue
        atoms.append(Atom(_norm_sym(sym_tok), x * factor, y * factor, z * factor))
    if not atoms:
        raise ValueError("ORCA 输入文件 * xyz 块中没有解析到原子坐标")
    return Structure(atoms)


def _read_orca_out_coords(path: Path) -> Structure:
    """从同目录 ORCA .out 提取最后一个笛卡尔坐标块（作为缺失 * xyzfile 的兜底）。"""
    txt = _read_text(path)
    pos = txt.rfind("CARTESIAN COORDINATES (ANGSTROEM)")
    if pos < 0:
        pos = txt.rfind("SADDLE POINT (ANGSTROEM)")
    if pos < 0:
        pos = txt.rfind("REACTANT (ANGSTROEM)")
    if pos < 0:
        raise ValueError("sibling .out has no cartesian coordinates")
    atoms: list[Atom] = []
    started = False
    for raw in txt[pos:].splitlines()[1:]:
        ln = raw.strip()
        if not ln:
            if started:
                break
            continue
        if set(ln) <= {"-", "=", "*"}:
            continue
        parts = ln.split()
        if len(parts) >= 4 and _is_element_token(parts[0]):
            try:
                x, y, z = (float(parts[k].replace("D", "E")) for k in (1, 2, 3))
            except ValueError:
                if started:
                    break
                continue
            atoms.append(Atom(_norm_sym(parts[0]), x, y, z))
            started = True
        elif started:
            break
    if not atoms:
        raise ValueError("sibling .out coordinate block empty")
    return Structure(atoms)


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
    if p.stat().st_size <= 5 * 1024 * 1024:
        return _load_text(_read_text(p), base_dir=p.parent, ext=p.suffix, name=p.name)
    return _load_large(p)


def _load_text(text: str, base_dir: Path | None = None, ext: str = "", name: str = "") -> Structure:
    if "Program Version" in text or "* O   R   C   A *" in text:
        return read_orca_geometry(text)
    if "[Molden Format]" in text or "[Atoms]" in text:
        return read_molden_atoms(text)
    if _INP_XYZ_HEAD.search(text):
        return read_orca_inp(text, base_dir=base_dir)
    from parsing.structure_formats import parse_structure_text
    try:
        parsed = parse_structure_text(text, ext=ext, name=name)
        ats = (parsed.get("frames") or [{}])[-1].get("atoms") or []
        if ats:
            return Structure([Atom(_norm_sym(a["symbol"]), a["x"], a["y"], a["z"]) for a in ats])
    except ValueError:
        pass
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
        mpos = mm.find(eb("[Atoms]"))
        if mpos != -1:
            chunk = mm[mpos:mpos + 2 * 1024 * 1024].decode(enc, errors="replace")
            return read_molden_atoms(chunk)
    return _load_text(_read_text(p))
