# -*- coding: utf-8 -*-
"""structure_editor.io —— 结构文件的读写（.xyz / ORCA .out / .molden）。

只依赖 model.py（同模块内相对导入），不 import core 或其他模块。
编码处理：ORCA 输出经 PowerShell 重定向可能变成 UTF-16，这里统一兜底。
"""
from __future__ import annotations

import math
from pathlib import Path
import re

from core.i18n import tr
from core.textio import detect_encoding, read_text

from .model import Atom, Structure, ELEMENT_SYMBOLS, _norm_sym

BOHR_TO_ANGSTROM = 0.529177210903

_FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
_XYZ_HEAD = re.compile(r"^\s*(\d+)\s*$")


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



def geometry_snapshot(struct, meta=None):
    """The displayed structure at Save may differ from an edited INP preview."""
    info = meta or {}
    return (tuple((a.symbol,*a.position) for a in struct.atoms),
            info.get("charge"),info.get("multiplicity"))


def _replace_geometry(text, struct, ext, frame_index, *, previous=None, meta=None):
    """Replace only plain, unambiguous coordinates. Preserve headers, comments and other frames."""
    lines = text.splitlines(keepends=True)
    nl = "\r\n" if "\r\n" in text else "\n"
    factor = 1.0
    if ext == ".inp":
        blocks = [i for i, line in enumerate(lines)
                  if re.match(r"(?i)^\s*\*\s*xyz\s+[-+]?\d+\s+\d+\s*(?:#.*)?$", line)]
        if len(blocks) != 1 or re.search(r"(?im)^\s*(?:\$new_job|\*\s*(?:xyzfile|int)|%coords\b)", text):
            raise ValueError
        start = blocks[0] + 1
        if previous is not None and meta:
            # Only replace fields changed in the model. Never reset a manually
            # chosen spin or charge to an unmodified document default.
            def electronic(m):
                q,mult = meta.get("charge"),meta.get("multiplicity")
                charge = str(int(q)) if q is not None and q!=previous[1] else m[2]
                spin = str(int(mult)) if mult is not None and mult!=previous[2] else m[4]
                return m[1]+charge+m[3]+spin
            lines[start-1] = re.sub(r"(?i)^(\s*\*\s*xyz\s+)([+-]?\d+)(\s+)(\d+)",
                                    electronic,lines[start-1])
        end = next(i for i in range(start, len(lines)) if lines[i].strip().startswith("*"))
        from core.orca_coordinates import replace_xyz, scale, inline

        current = "".join(lines)
        before = previous[0] if previous is not None else None
        original = inline(current)
        if before is not None and [c.symbol for c in original] != [b[0] for b in before]:
            raise ValueError
        if hasattr(struct, "input_metadata") and any(
            c.ghost or c.fragment is not None or c.annotation for c in original
        ):
            from core.orca_coordinates import editor_metadata

            fields_now = editor_metadata(struct, meta)
            if fields_now.get("xyz_labels") != [c.label for c in original] or fields_now.get(
                "xyz_annotations"
            ) != [c.annotation for c in original]:
                raise ValueError
        patched = replace_xyz(
            current, [a.symbol for a in struct.atoms], [a.position for a in struct.atoms], before
        )
        if patched is not None:
            return patched
        # Rebuilding a different atom list is safe only for plain Cartesian rows.
        factor = scale(current)
    elif ext == ".xyz":
        frames = []
        i = 0
        while i < len(lines):
            if not lines[i].strip():
                i += 1
                continue
            n = int(lines[i].strip())
            if n <= 0 or i+2+n > len(lines):
                raise ValueError
            frames.append(i)
            i += 2+n
        # A structure extracted from frame N of an OUT can be saved as a
        # single-frame XYZ. Its only frame is independent of the OUT index.
        idx = frames[0] if len(frames) == 1 else frames[frame_index if frame_index is not None else -1]
        start, end = idx+2, idx+2+int(lines[idx])
    else:
        raise ValueError
    rows = [i for i in range(start, end) if lines[i].strip() and not lines[i].lstrip().startswith("#")]
    pattern = rf"(\s*[A-Za-z]{{1,3}}(?:\(\d+\))?\s+)({_FLOAT})\s+({_FLOAT})\s+({_FLOAT})([ \t]*(?:#.*)?(?:\r?\n)?)"
    matches = [re.fullmatch(pattern, lines[i]) for i in rows]
    if not all(matches):
        raise ValueError
    same = len(rows) == struct.n_atoms and all(
        m[1].strip().split("(")[0].lower() == a.symbol.lower() for m,a in zip(matches, struct.atoms))
    before = previous[0] if previous is not None and ext==".inp" else None
    if before is not None and (len(before)!=len(rows) or any(
            m[1].strip().split("(")[0].casefold()!=b[0].casefold() for m,b in zip(matches,before))):
        # The preview itself changed the nuclei. No safe atom mapping remains.
        raise ValueError
    if same:
        for index,(i,m,a) in enumerate(zip(rows,matches,struct.atoms)):
            edits = []
            for k,v in enumerate(a.position):
                if before is not None and abs(v-before[index][k+1])<1.e-8:
                    continue
                if abs(float(m[k+2].replace("D","E").replace("d","e"))-v)>1.e-12:
                    edits.append((*m.span(k+2),f"{v:.10f}"))
            for left,right,value in reversed(edits):
                lines[i] = lines[i][:left] + value + lines[i][right:]
    else:
        if len(rows) != end-start or any("(" in m[1] or "#" in m[5] for m in matches):
            raise ValueError
        if ext == ".inp" and re.search(r"(?im)^\s*%(?:geom|coords|frag|constraints|plots|basis)\b", text):
            raise ValueError
        if ext == ".xyz":
            if len(frames) > 1:
                raise ValueError
            lines[idx] = str(struct.n_atoms)+nl
        lines[start:end] = [f"{a.symbol}  {a.x/factor:.10f}  {a.y/factor:.10f}  {a.z/factor:.10f}{nl}" for a in struct.atoms]
    return "".join(lines)


def save_structure(struct, target, source, meta=None, frame_index=None, *, previous=None, approval=None):
    import file_output
    target = Path(target)
    guard = None
    if approval is not None:
        guard = approval.target
        guard.verify(target)
    ext = target.suffix.lower()
    if ext == ".xyz":
        from core.orca_coordinates import editor_metadata, ghost

        info = editor_metadata(struct, meta)
        if any(ghost(x) for x in info.get("xyz_labels", ())):
            raise ValueError(tr("XYZ 无法保留虚中心，请保存为 INP。"))
    original = Path(source) if source else None
    if original and original.is_file() and ext == original.suffix.lower() and ext in (".inp", ".xyz"):
        overwrite_source = target.resolve() == original.resolve()
        try:
            raw = original.read_bytes()
            text = raw.decode("utf-8")
            updated = _replace_geometry(text.removeprefix("\ufeff"), struct, ext, frame_index,previous=previous,meta=meta)
            if text.startswith("\ufeff"):
                updated = "\ufeff" + updated
        except (ValueError, StopIteration, IndexError):
            if not overwrite_source:
                if ext == ".inp":
                    return write_inp(struct, target, parse_data=meta, guard=guard)
                return write_xyz(struct, target, guard=guard)
            raise OSError(tr("无法安全替换原文件的坐标，请将当前结构另存为新文件。")) from None
        if updated != text or not overwrite_source:
            file_output.export_text(target, updated, overwrite=True, target=guard).require_success()
    elif ext == ".inp":
        write_inp(struct, target, parse_data=meta, guard=guard)
    elif ext == ".xyz":
        write_xyz(struct, target, guard=guard)
    else:
        raise OSError(tr("请选择 .inp 或 .xyz 文件。"))

def write_xyz(struct: Structure, path: str | Path, comment: str = "", *, guard=None) -> None:
    import file_output
    file_output.export_text(path, struct.to_xyz(comment), overwrite=True, target=guard).require_success()


def render_inp(struct: Structure, parse_data: dict | None = None) -> str:
    """Make exactly the text that is shown in the editable save preview."""
    pd = parse_data if isinstance(parse_data, dict) else {}
    route = "" if pd.get("program")=="Gaussian" else (pd.get("route") or "").strip()
    if route.startswith("!"):
        route = route.lstrip("!").strip()
    if not route:
        route = "B3LYP def2-SVP Opt"
    charge = pd.get("charge")
    mult = pd.get("multiplicity")
    charge = 0 if charge is None else int(charge)
    mult = 1 if mult is None else int(mult)

    from core.save_locations import resources
    cores, memory = resources()
    lines = [f"! {route}", ""]
    if not re.search(r"(?i)\bPAL\d+\b", route):
        lines.extend(["%pal", f"  nprocs {cores}", "end", ""])
    lines.extend([f"%maxcore {memory}", "", f"* xyz {charge} {mult}"])
    from core.orca_coordinates import fields, scale
    from core.orca_coordinates import editor_metadata

    info = editor_metadata(struct, pd)
    labels, annotations = fields(info, [a.symbol for a in struct.atoms])
    factor = scale(lines[0])
    for a, label, suffix in zip(struct.atoms, labels, annotations, strict=True):
        lines.append(
            f"{label:<3s}  {a.x / factor:14.8f}  {a.y / factor:14.8f}  {a.z / factor:14.8f}"
            + (" " + suffix if suffix else "")
        )
    lines.append("*")
    lines.append("")
    return "\n".join(lines)


def preview_inp(struct, source=None, meta=None, frame_index=None, *, previous=None):
    """Return text and whether the original can safely be overwritten."""
    if source and Path(source).suffix.lower() == ".inp" and Path(source).is_file():
        try:
            original = Path(source).read_bytes().decode("utf-8")
            text = _replace_geometry(original.removeprefix("\ufeff"), struct, ".inp", frame_index,previous=previous,meta=meta)
            return ("\ufeff" if original.startswith("\ufeff") else "") + text, True
        except (ValueError, StopIteration, IndexError):
            return render_inp(struct, meta), False
    # Preserve method-specific blocks and dependency references in output-derived drafts.
    echo=(meta or {}).get("input_echo") or ""
    if echo and (meta or {}).get("program")!="Gaussian":
        from core.orca_coordinates import HEADER, NEW_JOB, replace_xyz
        parts=NEW_JOB.split(echo)
        job=int(((meta or {}).get("origin") or {}).get("job") or 1)
        step=parts[job-1] if 1<=job<=len(parts) else ""
        header=HEADER.search(step)
        if header:
            if header[1].lower()=="xyz":
                try:
                    patched=replace_xyz(step,[a.symbol for a in struct.atoms],[a.position for a in struct.atoms])
                except ValueError:
                    patched=None
            else:
                fallback=render_inp(struct,meta)
                block=fallback[fallback.index("* xyz "):].rstrip()
                patched=step[:header.start()]+block+step[header.end():]
            if patched:
                updated=HEADER.search(patched)
                if updated:
                    q=(meta or {}).get("charge")
                    mult=(meta or {}).get("multiplicity")
                    prefix=f"* xyz {q if q is not None else updated[2]} {mult or updated[3]}"
                    patched=patched[:updated.start()]+prefix+patched[updated.end(3):]
                from core.save_locations import resources
                from core.orca_scheduler import patch_resources
                cores,memory=resources()
                if not re.search(r"(?i)\bpal\d+\b|%\s*pal\b",patched):
                    patched=patch_resources(patched,cores=cores)
                if not re.search(r"(?i)%\s*maxcore\b",patched):
                    patched=patch_resources(patched,memory=memory)
                return patched.rstrip()+"\n",True
        if re.search(r"(?im)^\s*%[a-z]",echo):
            draft=tr("草稿 · 无法完整还原原任务，请核对计算块和配套文件。")
            return "# "+draft+"\n"+render_inp(struct,meta),False
    return render_inp(struct, meta), True


def write_inp(struct: Structure, path: str | Path, parse_data: dict | None = None, *, guard=None) -> None:
    import file_output
    file_output.export_inp(path, render_inp(struct, parse_data), overwrite=True, target=guard).require_success()



# ── ORCA .out 几何 ────────────────────────────────────────────────────
def read_orca_geometry(text: str) -> Structure:
    from parsing.structure_formats import parse_output_atoms
    atoms=parse_output_atoms(text=text)
    return Structure([Atom(r["symbol"],r["x"],r["y"],r["z"]) for r in atoms])


def read_molden_atoms(text: str) -> Structure:
    from core.molden_records import read_atoms
    atoms = [Atom(_norm_sym(a.symbol), a.x, a.y, a.z) for a in read_atoms(text)]
    return Structure(atoms)


# ── ORCA .inp 输入文件 & 通用文本坐标兜底 ─────────────────────────────
from core.orca_coordinates import INPUT_HEADER as _INP_XYZ_HEAD


def read_orca_inp(text: str, base_dir: Path | None = None, *, replacement=None) -> Structure:
    from core.orca_coordinates import attach, read_centers

    centers = read_centers(text, base_dir, replacement=replacement)
    return attach(Structure([Atom(c.symbol, *c.xyz) for c in centers]), centers)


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
            from parsing.structure_formats import parse_output_atoms
            mm.close()
            return Structure([Atom(r["symbol"],r["x"],r["y"],r["z"]) for r in parse_output_atoms(path=p)])
        mpos = next((i for marker in ("[Atoms]", "[ATOMS]", "[atoms]")
                     if (i := mm.find(eb(marker))) >= 0), -1)
        if mpos != -1:
            chunk = mm[mpos:mpos + 2 * 1024 * 1024].decode(enc, errors="replace")
            return read_molden_atoms(chunk)
    # 大文件但不是 orca/molden（罕见的大 xyz），整读兜底
    return _load_text(_read_text(p))
