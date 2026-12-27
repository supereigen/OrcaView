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
    """解析单帧或多帧结构文件（.xyz / .sdf / .pdb / .mol2 / 全量 3D 格式）-> [{"comment": str, "atoms": [...]}]。"""
    from .structure_formats import parse_structure_file
    try:
        return list(parse_structure_file(path).get("frames") or [])
    except ValueError:
        return []


def parse_xyz(path: str | Path) -> dict:
    from .structure_formats import parse_structure_file
    p = Path(path)
    parsed = parse_structure_file(p)
    frames = parsed.get("frames") or []
    geom = frames[-1]["atoms"] if frames else []
    is_md = len(frames) > 1 and any(
        "step" in (fr.get("comment") or "").lower() or "fs" in (fr.get("comment") or "").lower()
        for fr in frames[:3]
    )
    out = {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "structure_xyz",
        "format": parsed.get("format") or p.suffix.lower().lstrip("."),
        "n_atoms": len(geom),
        "geometry": geom,
        "frames": frames,
        "bonds": parsed.get("bonds"),
        "cell": parsed.get("cell"),
        "is_opt": len(frames) > 1 and not is_md,
        "is_ts": False,
        "is_irc": False,
        "is_md": is_md,
        "task": "md" if is_md else ("traj" if len(frames) > 1 else "structure"),
    }
    for key in ("charge", "multiplicity", "program", "jobs", "job"):
        if key in parsed and parsed[key] is not None:
            out[key] = parsed[key]
    return out


def parse_inp(path: str | Path, *, step=1, replacement=None) -> dict:
    from core.orca_coordinates import NEW_JOB, INPUT_HEADER, read_centers, input_meta, attributes
    from core.orca_syntax import uncomment
    p=Path(path)
    sections=NEW_JOB.split(_read_text_auto(p).lstrip("\ufeff"))
    if not 1<=step<=len(sections):
        raise ValueError(step)
    text=uncomment(sections[step-1])
    meta=input_meta(text)
    route=meta.get("route")
    charge,mult=meta["charge"],meta["multiplicity"]
    header=INPUT_HEADER.search(text)
    centers=[]
    if header and (header[1].lower()!="xyzfile" or (header[4] or "").strip()):
        centers=read_centers(text,p.parent,replacement=replacement)
    atoms=[dict(symbol=c.symbol,**dict(zip("xyz",c.xyz))) for c in centers]
    nprocs=maxcore=None
    for part in sections[:step]:
        code=uncomment(part)
        procs=re.search(r"(?is)%pal\b(?:(?!\bend\b).)*?\bnprocs\s*=?\s*(\d+)",code)
        procs=procs or re.search(r"\bPAL(\d+)\b",input_meta(code)["route"],re.I)
        if procs:
            nprocs=int(procs[1])
        if memory:=re.search(r"(?im)^\s*%maxcore\s+(\d+)",code):
            maxcore=float(memory[1])

    return {
        "schema_version": 2,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "orca_inp", "job":step, **attributes(centers),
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

    from core.molden_records import read_atoms, metadata
    if re.search(r"\[atoms\]", text, re.I):
        atoms = [dict(symbol=a.symbol, x=a.x, y=a.y, z=a.z) for a in read_atoms(text)]
    cur = None
    for mm in re.finditer(r"(?im)^\s*\[mo\]", text):
        end = text.find("[", mm.end())
        for raw in text[mm.end():end if end >= 0 else None].splitlines():
            if "=" not in raw:
                continue
            field, value = metadata(raw)
            key = "occup" if field == "occupation" else field
            if cur is None or key in cur:
                cur = {"index": len(orbitals_meta)}
                orbitals_meta.append(cur)
            cur[key] = value
        cur = None
    for mo in orbitals_meta:
        for k, v in (("sym", ""), ("energy", 0.), ("occup", 0.), ("spin", "Alpha")):
            mo.setdefault(k, v)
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
