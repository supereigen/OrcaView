# -*- coding: utf-8 -*-
"""parsing.formats —— 非 .out 结构/轨道/格点文件统一解析到标准 JSON dict。"""
from __future__ import annotations

import os
import re
from pathlib import Path

from core.elements import ELEMENTS
from core.textio import read_text

BOHR_TO_ANGSTROM = 0.529177210903


def _read_text_auto(path: str | Path) -> str:
    return read_text(path)[0]


def parse_xyz_frames(path: str | Path) -> list[dict]:
    """解析单帧或多帧 .xyz（含裸坐标兜底）-> [{"comment": str, "atoms": [...]}]。"""
    text = _read_text_auto(path)
    lines = text.splitlines()
    frames: list[dict] = []
    i = 0
    n_lines = len(lines)
    while i < n_lines:
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        try:
            n_atoms = int(s)
        except ValueError:
            break
        if n_atoms <= 0 or i + 1 + n_atoms > n_lines:
            break
        comment = lines[i + 1].strip()
        atoms: list[dict] = []
        ok = True
        for row in lines[i + 2:i + 2 + n_atoms]:
            parts = row.split()
            if len(parts) < 4:
                ok = False
                break
            sym = parts[0].capitalize()
            if sym not in ELEMENTS:
                ok = False
                break
            try:
                x, y, z = (float(parts[k].replace("D", "E").replace("d", "e")) for k in (1, 2, 3))
            except ValueError:
                ok = False
                break
            atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        if not ok or len(atoms) != n_atoms:
            break
        frames.append({"comment": comment, "atoms": atoms})
        i += 2 + n_atoms

    if not frames:
        # 裸笛卡尔坐标兜底
        atoms = []
        for row in lines:
            ln = row.split("#", 1)[0].strip()
            parts = ln.split()
            if len(parts) >= 4 and parts[0].capitalize() in ELEMENTS:
                try:
                    x, y, z = (float(parts[k].replace("D", "E").replace("d", "e")) for k in (1, 2, 3))
                    atoms.append({"symbol": parts[0].capitalize(), "x": x, "y": y, "z": z})
                except ValueError:
                    continue
        if atoms:
            frames.append({"comment": "", "atoms": atoms})
    return frames


def parse_xyz(path: str | Path) -> dict:
    p = Path(path)
    frames = parse_xyz_frames(p)
    geom = frames[-1]["atoms"] if frames else []
    is_md = len(frames) > 1 and any(
        "step" in (fr.get("comment") or "").lower() or "fs" in (fr.get("comment") or "").lower()
        for fr in frames[:3]
    )
    return {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "structure_xyz",
        "n_atoms": len(geom),
        "geometry": geom,
        "frames": frames,
        "is_opt": len(frames) > 1 and not is_md,
        "is_ts": False,
        "is_irc": False,
        "is_md": is_md,
        "task": "md" if is_md else ("traj" if len(frames) > 1 else "structure"),
    }


def parse_inp(path: str | Path) -> dict:
    p = Path(path)
    text = _read_text_auto(p)
    routes = [m.group(1).strip() for m in re.finditer(r"^\s*!\s*(.+)$", text, re.M)]
    route = " ".join(routes) if routes else None
    bohr = bool(route and "BOHRS" in route.upper())
    factor = BOHR_TO_ANGSTROM if bohr else 1.0

    nprocs = None
    mp = re.search(r"%pal[\s\S]*?nprocs\s+(\d+)", text, re.I)
    if mp:
        nprocs = int(mp.group(1))
    elif route:
        mp2 = re.search(r"\bPAL(\d+)\b", route, re.I)
        if mp2:
            nprocs = int(mp2.group(1))

    maxcore = None
    mc = re.search(r"%maxcore\s+(\d+)", text, re.I)
    if mc:
        maxcore = float(mc.group(1))

    charge, mult = 0, 1
    atoms: list[dict] = []
    mx = re.search(r"^\s*\*\s*xyzfile\s+([-+]?\d+)\s+(\d+)\s+(\S+)", text, re.I | re.M)
    if mx:
        charge, mult = int(mx.group(1)), int(mx.group(2))
        ext_xyz = p.parent / mx.group(3).strip('"\'')
        if ext_xyz.is_file():
            frs = parse_xyz_frames(ext_xyz)
            atoms = frs[-1]["atoms"] if frs else []
    else:
        mi = re.search(r"^\s*\*\s*xyz\s+([-+]?\d+)\s+(\d+)", text, re.I | re.M)
        if mi:
            charge, mult = int(mi.group(1)), int(mi.group(2))
            for line in text[mi.end():].splitlines():
                s = line.strip()
                if s.startswith("*"):
                    break
                parts = s.split()
                if len(parts) >= 4 and parts[0].capitalize() in ELEMENTS:
                    try:
                        x, y, z = (float(parts[k].replace("D", "E")) * factor for k in (1, 2, 3))
                        atoms.append({"symbol": parts[0].capitalize(), "x": x, "y": y, "z": z})
                    except ValueError:
                        continue

    return {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "orca_inp",
        "route": route,
        "charge": charge,
        "multiplicity": mult,
        "nprocs": nprocs,
        "maxcore_mb": maxcore,
        "n_atoms": len(atoms),
        "geometry": atoms,
        "frames": [{"atoms": atoms}] if atoms else [],
        "task": "input",
        "is_opt": False,
        "is_ts": False,
        "is_irc": False,
        "is_md": False,
    }


def parse_molden_meta(path: str | Path) -> dict:
    """提取 .molden 的几何与轨道元数据（供主 JSON 与 .mo.json 分片使用）。"""
    p = Path(path)
    text = _read_text_auto(p)
    atoms: list[dict] = []
    orbitals_meta: list[dict] = []

    am = re.search(r"\[Atoms\]\s*(AU|Angs)?", text, re.I)
    if am:
        unit = (am.group(1) or "Angs").upper()
        factor = BOHR_TO_ANGSTROM if unit == "AU" else 1.0
        for line in text[am.end():].splitlines():
            s = line.strip()
            if s.startswith("["):
                break
            parts = s.split()
            if len(parts) >= 6 and parts[0].capitalize() in ELEMENTS:
                try:
                    x, y, z = (float(parts[k].replace("D", "E")) * factor for k in (3, 4, 5))
                    atoms.append({"symbol": parts[0].capitalize(), "x": x, "y": y, "z": z})
                except ValueError:
                    continue

    mm = re.search(r"\[MO\]", text, re.I)
    if mm:
        cur: dict | None = None
        for line in text[mm.end():].splitlines():
            s = line.strip()
            if s.startswith("["):
                break
            if s.startswith("Sym="):
                if cur is not None:
                    orbitals_meta.append(cur)
                cur = {"index": len(orbitals_meta), "sym": s.split("=", 1)[1].strip(),
                       "energy": 0.0, "spin": "Alpha", "occup": 0.0}
            elif cur is not None and s.startswith("Ene="):
                try:
                    cur["energy"] = float(s.split("=", 1)[1].strip().replace("D", "E"))
                except ValueError:
                    pass
            elif cur is not None and s.startswith("Spin="):
                cur["spin"] = s.split("=", 1)[1].strip()
            elif cur is not None and s.startswith("Occup="):
                try:
                    cur["occup"] = float(s.split("=", 1)[1].strip().replace("D", "E"))
                except ValueError:
                    pass
        if cur is not None:
            orbitals_meta.append(cur)

    return {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "molden",
        "n_atoms": len(atoms),
        "geometry": atoms,
        "frames": [{"atoms": atoms}] if atoms else [],
        "task": "mo",
        "n_orbitals": len(orbitals_meta),
        "orbitals_meta": orbitals_meta,
        "molden_path": str(p),
        "is_opt": False,
        "is_ts": False,
        "is_irc": False,
        "is_md": False,
    }


def parse_cube_meta(path: str | Path) -> dict:
    """解析 Gaussian .cube 头部与原子几何（Bohr -> Å）。"""
    p = Path(path)
    lines = _read_text_auto(p).splitlines()
    atoms: list[dict] = []
    grid_shape = [0, 0, 0]
    if len(lines) >= 7:
        try:
            n_atoms = abs(int(lines[2].split()[0]))
            for k in range(3):
                grid_shape[k] = abs(int(lines[3 + k].split()[0]))
            z_to_sym = {v["z"]: k for k, v in ELEMENTS.items()}
            for row in lines[6:6 + n_atoms]:
                parts = row.split()
                if len(parts) >= 5:
                    z_num = int(parts[0])
                    sym = z_to_sym.get(z_num, "X")
                    x, y, z = (float(parts[c]) * BOHR_TO_ANGSTROM for c in (2, 3, 4))
                    atoms.append({"symbol": sym, "x": x, "y": y, "z": z})
        except (ValueError, IndexError):
            pass
    return {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "cube",
        "n_atoms": len(atoms),
        "geometry": atoms,
        "frames": [{"atoms": atoms}] if atoms else [],
        "cube_path": str(p),
        "cube_grid_shape": grid_shape,
        "task": "surface",
        "is_opt": False,
        "is_ts": False,
        "is_irc": False,
        "is_md": False,
    }
