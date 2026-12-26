# -*- coding: utf-8 -*-
"""parsing.orca_out —— ORCA .out/.log 完整解析器（schema_version=2，100% 兼容 v1）。

合并原有全部能力（版本嗅探、大文件 mmap、UTF-16/UTF-8 编码自动探测、频率/虚频/平动转动、
简正模式、NMR/Raman/UV-Vis/ECD、偶极矩、Mulliken/Löwdin/MBIS/NBO 电荷、Mayer 键级、
极化率、磁化率、EPR、热化学、内存），并新增 v2 物理量：
- Hirshfeld 电荷
- Wiberg / Löwdin 键级（bond_orders_by_type）
- nprocs / maxcore_mb / timings / total_seconds（计算资源与执行详情）
- VCD / 荧光 (ESD) / XAS / XPS / 2D NMR (J 耦合)
- IRC 路径汇总 / MD 轨迹与热力学步
"""
from __future__ import annotations

from core.cancellation import checkpoint

import re
from pathlib import Path
from typing import Callable

from core.elements import ELEMENTS
from core.nmr_records import read_nmr
from core.textio import char_width, detect_encoding, read_text
from core.frequencies import classify
from .output_scope import Scope
from core.display_metadata import from_output as display_records
from .esd import read_esd
from .orca_extras import (
    parse_bond_orders_extra,
    parse_compute_resources,
    parse_hirshfeld,
    parse_irc_summary,
    parse_md_out,
    parse_orbital_energies,
    parse_vcd,
    parse_xas_xps,
)
from .thermochemistry import parse_thermochemistry, parse_thermochemistry_mmap
from core.optimization import curve_for_output
from core.cancellation import parsing_checkpoint
from .orca_states import JOB_MARKER_RE, job_bounds, parse_all as parse_states, split_jobs
from .versions import rule_for, sniff_version

SCHEMA_VERSION = 2
BOHR_TO_ANGSTROM = 0.529177210903

_ELM = set(ELEMENTS.keys())
_CHARGE_MULT_RE = re.compile(r"\*\s*xyz(?:file)?\s+([-+]?\d+)\s+(\d+)", re.I)
_ROUTE_RE = re.compile(r"\|\s*\d+>\s*!\s*(.+?)(?:\r?\n|$)")
_OPT_ROUTE_PAT = (
    r"(?<![-\w])(?:GEO_OPT|(?:GDIIS-)?[CZLH]?OPT|CI-OPT|L-OPT|"
    r"(?:SLOPPY|LOOSE|NORMAL|TIGHT|VERYTIGHT)OPT|RIGIDBODYOPT|FRAGOPT)\b"
)
_TS_ROUTE_PAT = r"(?<![-\w])(?:[CZ]?OPT\s*TS|NEB-TS)\b"
_OPT_CYCLE_BODY_RE = re.compile(r"GEOMETRY OPTIMIZATION CYCLE\s+\d+", re.I)
_TASK_PATTERNS = (
    ("nmr", r"\bNMR\b"),
    ("freq", r"\b(?:NUMFREQ|ANFREQ|FREQ)\b"),
    ("irc", r"\bIRC\b"),
    ("neb", r"\bNEB\b"),
    ("scan", r"\bSCAN\b"),
    ("opt", _OPT_ROUTE_PAT),
    ("md", r"\bMD\b"),
    ("tddft", r"TD-?DFT"),
    ("sp", r"\bSP\b"),
)


def _meta_from_head(text_head: str) -> dict:
    cm = _CHARGE_MULT_RE.search(text_head)
    charge = int(cm.group(1)) if cm else None
    multiplicity = int(cm.group(2)) if cm else None
    routes = [
        m.group(1).strip()
        for m in _ROUTE_RE.finditer(text_head)
        if m.group(1).strip().strip("!")
    ]
    route = " ".join(routes) if routes else None
    task = None
    is_opt = False
    is_ts = False
    is_irc = False
    is_scan = False
    is_neb = False
    if route:
        u = route.upper()
        for name, pat in _TASK_PATTERNS:
            if re.search(pat, u):
                task = name
                break
        is_ts = re.search(_TS_ROUTE_PAT, u) is not None
        is_irc = re.search(r"\bIRC\b", u) is not None
        is_scan = re.search(r"\bSCAN\b", u) is not None
        is_neb = re.search(r"\bNEB\b", u) is not None
        is_opt = (
            re.search(_OPT_ROUTE_PAT, u) is not None
            and not (is_ts or is_irc or is_scan or is_neb)
        )
    if not is_scan and re.search(r"^\s*\|\s*\d+>\s*Scan\b", text_head, re.I | re.M):
        is_scan = True
    if not is_neb and "NEB OPTIMIZATION" in text_head:
        is_neb = True
    if is_scan:
        is_opt = False
        if task in (None, "opt", "sp"):
            task = "scan"
    elif is_neb:
        is_opt = False
        if task in (None, "opt", "sp"):
            task = "neb"
    return {
        "charge": charge, "multiplicity": multiplicity,
        "route": route, "task": task,
        "is_opt": is_opt, "is_ts": is_ts, "is_irc": is_irc,
        "is_scan": is_scan, "is_neb": is_neb,
    }


def _input_echo_from_text(text_head: str) -> str | None:
    """从 .out 头部还原提交时的输入文件（.inp）内容。

    ORCA 6.x 把输入逐行回显为 ``| N> ...``（N 为行号）；老版本可能有
    ``INPUT FILE`` 段。去掉行号前缀后拼回完整 .inp；没有回显则返回 None。
    """
    lines: list[str] = []
    for m in re.finditer(r"^[ \t]*\|[ \t]*\d+>[ \t]?(.*)$", text_head, re.M):
        line = m.group(1).rstrip()
        # ORCA can append its banner to the last coordinate terminator,
        # or print a numbered empty line before it. Never consume the next line.
        end = re.search(r"\*{4}END OF INPUT\*{4}$", line, re.I)
        if end:
            last = line[:end.start()].rstrip()
            if last:
                lines.append("*" if last.strip() == "**" else last)
            break
        lines.append(line)
    if lines:
        return "\n".join(lines) + "\n"
    i = text_head.find("INPUT FILE")
    if i >= 0:
        seg = text_head[i:]
        j = seg.find("---", 5)
        if j >= 0:
            return seg[:j].strip() + "\n"
    return None


def _neb_frames_from_text(text: str) -> list[dict]:
    """NEB / xTB2 输出兜底几何提取（REACTANT / SADDLE POINT / PRODUCT (ANGSTROEM)）。"""
    frames: list[dict] = []
    for m in re.finditer(r"(?:REACTANT|SADDLE POINT|PRODUCT)\s*\(ANGSTROEM\)", text):
        end = min(len(text), m.start() + 200_000)
        atoms = _parse_geometry_block(_frame_text(text,m.start(),end), False)
        if atoms:
            label = m.group(0).split("(")[0].strip()
            frames.append({"atoms": atoms, "label": label})
    return frames


def _frames_from_text(text: str) -> list[dict]:
    frames: list[dict] = []
    positions = []
    for m in re.finditer(r"CARTESIAN COORDINATES \(ANGSTROEM\)", text):
        end = min(len(text), m.start() + 1_000_000)
        atoms = _parse_geometry_block(_frame_text(text,m.start(),end), False)
        if atoms:
            frames.append({"atoms": atoms})
            positions.append(m.start())
    if not frames:
        for m in re.finditer(r"CARTESIAN COORDINATES \(A\.U\.\)", text):
            end = min(len(text), m.start() + 1_000_000)
            atoms = _parse_geometry_block(_frame_text(text,m.start(),end), True)
            if atoms:
                frames.append({"atoms": atoms})
                positions.append(m.start())
    if frames:
        _mark_cycle_frames(frames, positions,
                           (m.start() for m in re.finditer("GEOMETRY OPTIMIZATION CYCLE", text)),
                           (m.start() for m in re.finditer("FINAL ENERGY EVALUATION", text)))
    if not frames:
        frames = _neb_frames_from_text(text)
    return frames


def _mark_cycle_frames(frames, positions, cycles, finals=()) -> None:
    """Use the first geometry printed in each cycle, including repeated cycle numbers."""
    starts, evaluations = iter(cycles), iter(finals)
    next_start, next_final = next(starts, None), next(evaluations, None)
    cycle = 0
    for frame, pos in zip(frames, positions):
        cycle_pos = final_pos = -1
        while next_start is not None and next_start < pos:
            cycle += 1
            cycle_pos, next_start = next_start, next(starts, None)
        while next_final is not None and next_final < pos:
            final_pos, next_final = next_final, next(evaluations, None)
        if final_pos > cycle_pos and cycle:
            # This point has its own coordinates, never the preceding cycle's criteria.
            frame["opt_final_step"] = cycle + 1
        elif cycle_pos >= 0:
            frame["opt_cycle"] = cycle


def scan_point_frames(path: str | Path, energies: list[float]) -> list[dict]:
    """提取与实际能量表逐点对应的松弛扫描结构。"""
    text, _ = _read_text(Path(path))
    markers = list(re.finditer(r"RELAXED SURFACE SCAN STEP\s+(\d+)", text, re.I))
    if len(markers) != len(energies):
        return []
    frames = []
    for i, (marker, energy) in enumerate(zip(markers, energies)):
        end = markers[i + 1].start() if i + 1 < len(markers) else len(text)
        section = text[marker.end():end]
        values = re.findall(r"FINAL SINGLE POINT ENERGY\s+([-+\d.EeDd]+)", section)
        if not values or abs(float(values[-1].replace("D", "E")) - energy) > 1e-6:
            return []
        geometries = _frames_from_text(section)
        if not geometries:
            return []
        frames.append(geometries[-1])
    return frames


def _nmr_from_text(text: str) -> list[dict]:
    return read_nmr(text)[0]


def _raman_from_text(text: str) -> list[dict]:
    i = text.find("RAMAN SPECTRUM")
    if i < 0:
        return []
    out: list[dict] = []
    end = len(text)
    for marker in ("The first frequency considered", "THERMOCHEMISTRY"):
        k = text.find(marker, i)
        if k != -1:
            end = min(end, k)
    for line in text[i:end].splitlines():
        m = re.match(r"^\s*(\d+):\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)", line)
        if not m:
            if out:
                break
            continue
        try:
            out.append({"mode": int(m.group(1)),
                        "freq": float(m.group(2).replace("D", "E")),
                        "activity": float(m.group(3).replace("D", "E")),
                        "depolarization": float(m.group(4).replace("D", "E"))})
        except ValueError:
            continue
    return out


def _tddft_state_transitions(text: str, before_pos: int):
    """Return separate contributions for every root, multiplicity and irrep."""
    from collections import defaultdict

    chunk = text[:before_pos]
    start = max(
        chunk.rfind(_ABS_TITLE),
        chunk.rfind("CARTESIAN COORDINATES (ANGSTROEM)"),
        chunk.rfind("GEOMETRY OPTIMIZATION CYCLE"),
        0,
    )
    by_state = defaultdict(list)
    current = None
    family = None
    for line in chunk[start:].splitlines():
        if "EXCITED STATES" in line.upper():
            family = next(
                (
                    i
                    for i, k in enumerate(("SINGLET", "DOUBLET", "TRIPLET", "QUARTET", "QUINTET"), 1)
                    if k in line.upper()
                ),
                None,
            )
            current = None
        ms = re.match(r"^\s*STATE\s+(\d+)\s*:\s*E\s*=", line, re.I)
        if ms:
            mult = re.search(r"\bMult(?:iplicity)?\s*[=:]?\s*(\d+)", line, re.I)
            irrep = re.search(r"\b(?:irrep|symmetry|sym)\s*[=:]?\s*([^\s,]+)", line, re.I)
            energy = re.search(r"([\d.+-]+)\s+eV\b", line)
            current = {
                "mult": int(mult[1]) if mult else family,
                "irrep": irrep[1].casefold() if irrep else None,
                "ev": float(energy[1]) if energy else None,
                "components": [],
            }
            by_state[int(ms[1])].append(current)
        elif current is not None:
            mt = re.match(
                r"^\s*(\d+[ab]?)\s*->\s*(\d+[ab]?)\s*:\s*([-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[EeDd][-+]?\d+)?)",
                line,
            )
            if mt:
                current["components"].append((float(mt[3].replace("D", "E")), f"{mt[1]}→{mt[2]}"))
            elif not line.strip():
                current = None
    return by_state


def _dominant(candidates, spin, ev):
    m = re.fullmatch(r"(\d+)(.*)", spin)
    matches = []
    for state in candidates:
        if m and state["mult"] is not None and int(m[1]) != state["mult"]:
            continue
        if m and m[2] and state["irrep"] and m[2].casefold() != state["irrep"]:
            continue
        if state["ev"] is not None and abs(state["ev"] - ev) > 0.0011:
            continue
        matches.append(state)
    if len(matches) != 1 or not matches[0]["components"]:
        return None
    items = sorted(matches[0]["components"], reverse=True)
    return ", ".join(f"{name} ({wt*100:.1f}%)" for i,(wt,name) in enumerate(items[:2]) if i==0 or wt>=0.1)


def _rfind_plain(text: str, marker: str) -> int:
    """最后一次出现且不属于「SOC CORRECTED …」等校正谱块的位置（多点扫描取末点结果）。"""
    end = len(text)
    while True:
        i = text.rfind(marker, 0, end)
        if i < 0:
            return -1
        prev = text[i - 1] if i > 0 else " "
        if "CORRECTED" not in text[max(0, i - 40):i] and not prev.isalpha():
            return i
        end = i


def _rfind_plain_mm(mm, needle: bytes, corrected: bytes, enc: str = "utf-8") -> int:
    cw = char_width(enc)
    end = len(mm)
    while True:
        i = mm.rfind(needle, 0, end)
        if i < 0:
            return -1
        prev = mm[max(0, i - cw):i].decode(enc, errors="ignore")
        if (mm.find(corrected, max(0, i - 2 * len(corrected) - 40), i) == -1
                and not (prev and prev[-1].isalpha())):
            return i
        end = i


_ABS_TITLE = "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE"


def _uv_tables(text, encoding=None):
    """Decode individual ordinary electric dipole tables without merging calculations.

    For mmap, only decode the nearby assignments and table rows. A row count or
    byte cap would cut off high-state calculations. Skip unrelated data in C.
    """
    from core.absorption import Absorption
    needle = _ABS_TITLE.encode(encoding) if encoding else _ABS_TITLE
    eol = "\n".encode(encoding) if encoding else "\n"
    width = len(eol)
    def chunk(a,b):
        return text[a:b].decode(encoding,errors="replace") if encoding else text[a:b]

    tables = []
    start = 0
    while (pos := text.find(needle,start))>=0:
        start = pos+len(needle)
        prefix = chunk(max(0,pos-80*width),pos).rsplit("\n",1)[-1]
        if "CORRECTED" in prefix or prefix[-1:].isalpha():
            continue
        decoder = Absorption()
        decoder.feed(_ABS_TITLE,_ABS_TITLE,1)
        rowpos = text.find(eol,start)
        heads = 0
        while rowpos>=0:
            rowpos += width
            end = text.find(eol,rowpos)
            line = chunk(rowpos,end if end>=0 else len(text))
            if _ABS_TITLE in line:
                break
            decoder.feed(line,line.upper(),1)
            if decoder.pending is None:
                break
            if not decoder.pending["rows"]:
                heads += 1
                if heads>18:
                    break
            rowpos = end
        decoder.finish()
        if not decoder.tables:
            continue
        before = chunk(max(0,pos-160_000*width),pos)
        assignments = _tddft_state_transitions(before,len(before))
        rows = []
        for raw in decoder.tables[0]["rows"]:
            it = raw["initial"]
            state = raw["state"]
            a,b = raw["initial_spin"], raw["final_spin"]
            transition = f"{it}-{a} -> {state}-{b}" if a and b else f"{it} -> {state}"
            entry = dict(transition=transition, energy_ev=raw["energy_ev"],
                         energy_cm=raw["wavenumber_cm"],wavelength_nm=raw["wavelength_nm"],
                         fosc=raw["fosc"],inconsistent=raw["inconsistent"])
            entry.update(initial=it, initial_spin=a, state=state, final_spin=b, table=len(tables)+1)
            if not it and (desc:=_dominant(assignments.get(state,()),b,raw["energy_ev"])):
                entry["dominant"]=desc
            rows.append(entry)
        tables.append({"table":len(tables)+1, "rows":rows})
    return tables


def _uvvis_from_text(text: str) -> list[dict]:
    tables = _uv_tables(text)
    return tables[-1]["rows"] if tables else []


def _electric_cd_offset(source,encoding=None):
    scope = Scope(source, encoding)
    limit = len(source)
    title = "CD SPECTRUM"
    while (index := scope.last(title, limit)) >= 0:
        prefix = scope.read(max(0, index - 100 * scope.width), index).rsplit("\n", 1)[-1].strip()
        line = scope.read(index, index + 120 * scope.width).splitlines()[0].strip()
        if not prefix and (
            line == title or line.startswith("CD SPECTRUM VIA TRANSITION ELECTRIC DIPOLE")
        ):
            return index
        limit = index
    return -1


def _ecd_from_text(text: str, uv_tables=None):
    """Join one ordinary CD table to its own absorption table, never SOC rows."""
    from core.absorption import Absorption, transition_key
    from collections import defaultdict

    # ORCA 5 prints the length-gauge table simply as "CD SPECTRUM".
    # An adjacent velocity-gauge, SOC or vibrational table is a separate observable.
    i=_electric_cd_offset(text)
    if i<0:
        return []
    last_uv = _rfind_plain(text, _ABS_TITLE)
    if last_uv > i:
        return []
    tables = uv_tables if uv_tables is not None else _uv_tables(text)
    table = tables[-1]["table"] if tables else 0
    lookup = defaultdict(list)
    if (
        tables
        and last_uv >= 0
        and not any(
            m in text[last_uv:i]
            for m in ("CARTESIAN COORDINATES (ANGSTROEM)", "GEOMETRY OPTIMIZATION CYCLE", "JOB NUMBER")
        )
    ):
        for uv in tables[-1]["rows"]:
            lookup[transition_key(uv)].append(uv)

    decoder = Absorption()
    decoder.feed(_ABS_TITLE, _ABS_TITLE, 1)
    has_r = False
    for n, line in enumerate(text[i:].splitlines()[1:]):
        if not decoder.pending["rows"]:
            if n > 18 or "SPECTRUM" in line.upper():
                break
            has_r |= bool(re.search(r"\bR(?:\b|\()|ROT(?:ATORY|ATIONAL)\s+STRENGTH", line, re.I))
        # For CD the first value after the unit columns is the signed rotatory
        # strength. Use the same unit and transition decoder as absorption.
        decoder.has_strength = True
        decoder.feed(line, line.upper(), 1)
        if decoder.pending is None:
            break
    decoder.finish()
    if not decoder.tables or not has_r:
        return []
    out = []
    for raw in decoder.tables[0]["rows"]:
        if raw["fosc"] is None:
            continue
        entry = {
            k: raw[k]
            for k in ("initial", "initial_spin", "state", "final_spin", "energy_ev", "wavelength_nm")
        }
        entry.update(table=table, rot_strength=raw["fosc"], fosc=None)
        key = transition_key(entry)
        candidates = lookup[key]
        if len(candidates) == 1 and abs(candidates[0]["energy_ev"] - entry["energy_ev"]) < 0.0011:
            entry["fosc"] = candidates[0]["fosc"]
            entry["transition"] = candidates[0]["transition"]
        out.append(entry)
    return out


_FREQ_ROW = re.compile(
    r"^\s*(\d+)\s*:\s*([-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?)\s*cm(?:\*\*|\^)?-1\b"
)
_IR_ROW = re.compile(r"^\s*(\d+)\s*:\s*(.*)")


def _frequency_rows(block: str) -> list[tuple[int, float]]:
    rows = []
    for line in block.splitlines():
        m = _FREQ_ROW.match(line)
        if m:
            rows.append((int(m[1]), float(m[2].upper().replace("D", "E"))))
        elif rows and line.strip():
            break
    return rows


def _ir_rows(block: str) -> dict[int, tuple[float, float | None, float | None]]:
    rows = {}
    column = 3
    is_t2 = False
    for line in block.splitlines():
        header = line.lower().split()
        if header and header[0] == "mode":
            # ORCA 5/6: freq eps Int T**2. Older outputs may omit eps.
            if "int" in header:
                column = header.index("int")
            elif "t**2" in header:
                column = header.index("t**2")
                is_t2 = True
            continue
        m = _IR_ROW.match(line)
        if not m:
            if rows:
                break
            continue
        fields = m[2].upper().replace("D", "E").split()
        try:
            raw=float(fields[column-1])
            rows[int(m[1])] = (float(fields[0]),None if is_t2 else raw,raw if is_t2 else None)
        except (IndexError, ValueError):
            continue
    return rows


def _vibration_result(source, n_atoms: int, encoding: str | None = None, *, provenance=None, geometry=None, energy=None):
    """Select one frequency report for both plain text and mapped ORCA output.

    An optimization may recompute its Hessian several times. All mode numbers
    restart in each report. Never fill a missing spectrum from an earlier one.
    Offsets stay in source units so a mapped normal-mode matrix is decoded once.
    """
    width = char_width(encoding) if encoding else 1

    def token(name):
        return name.encode(encoding) if encoding else name

    def read(a, b):
        if a < 0:
            return ""
        part = source[a:b]
        return part.decode(encoding, errors="replace") if encoding else part

    def heading(name, start, stop):
        needle = token(name)
        pos = source.rfind(needle, start, stop)
        while pos >= start:
            # Skip quoted input, titles in diagnostics and longer section names.
            prefix = read(max(start, pos - 96 * width), pos).rsplit("\n", 1)[-1]
            suffix = read(pos + len(needle), min(stop, pos + 96 * width)).split("\n", 1)[0]
            if not prefix.strip("\ufeff \t\r") and not suffix.strip():
                break
            pos = source.rfind(needle, start, pos)
        return pos

    stop = len(source)
    start = heading("VIBRATIONAL FREQUENCIES", 0, stop)
    latest=start
    marked=set()
    incomplete = False
    rows = []
    while start >= 0:
        checkpoint()
        report = read(start, min(stop, start + width * max(60_000, n_atoms * 240)))
        rows = _frequency_rows(report)
        marked = {
            int(m[1])
            for line in report.splitlines()
            if "imaginary mode" in line.lower() and (m := _FREQ_ROW.match(line))
        }
        # A live output may end halfway through a zero-based 3N table.
        short = rows and rows[0][0] == 0 and len(rows) < n_atoms * 3
        if rows and (not short or any(source.find(token(m), start, stop) >= 0
                                     for m in ("NORMAL MODES", "IR SPECTRUM", "THERMOCHEMISTRY"))):
            break
        incomplete=True
        previous = heading("VIBRATIONAL FREQUENCIES", 0, start)
        if previous < 0:
            if provenance is not None:
                provenance["vibration_pending"]=True
                return [],[],[],[],[]
            break
        start, stop = previous, start

    if start < 0:
        # An abbreviated report can consist solely of the last IR spectrum.
        # Only use it as a boundary if a preceding IR report exists too.
        ir_start = heading("IR SPECTRUM", 0, stop)
        if ir_start > 0 and heading("IR SPECTRUM", 0, ir_start) >= 0:
            start = ir_start
    start = max(0, start)
    if rows:
        for marker in ("ORCA TERMINATED", "$$$$ JOB NUMBER"):
            boundary = source.find(token(marker), start, stop)
            if boundary >= 0:
                stop = boundary

    def section(name, limit, *ends):
        pos = heading(name, start, stop)
        if pos < 0:
            return ""
        end = min(stop, pos + width * limit)
        for marker in ends:
            p = source.find(token(marker), pos, end)
            if p >= 0:
                end = p
        return read(pos, end)

    ir = _ir_rows(section("IR SPECTRUM", max(80_000, n_atoms * 480),
                          "RAMAN SPECTRUM", "THERMOCHEMISTRY", "VCD SPECTRUM"))
    if not rows:
        rows = [(mode, value[0]) for mode, value in ir.items()]
    freqs = []
    zeros = 0
    for mode, freq in rows:
        kind = "vibration"
        if abs(freq) < 1e-3:
            kind = "translation" if zeros < 3 else "rotation"
            zeros += 1
        signal = ir.get(mode)
        if signal and abs(signal[0] - freq) > 0.1:
            signal = None
        freqs.append(
            {
                "mode": mode,
                "freq": freq,
                "intensity": signal[1] if signal else None,
                "ir_t2": signal[2] if signal else None,
                **classify(freq, mode in marked if marked else None),
                "kind": kind,
            }
        )

    normal = section("NORMAL MODES", 50_000_000, "IR SPECTRUM", "RAMAN SPECTRUM",
                     "VCD SPECTRUM", "THERMOCHEMISTRY") if n_atoms else ""
    vectors = _normal_modes_from_text(normal, n_atoms)
    raman = _raman_from_text(section("RAMAN SPECTRUM", max(40_000, n_atoms * 240),
                                    "VCD SPECTRUM", "THERMOCHEMISTRY"))
    vcd = parse_vcd(section("VCD SPECTRUM CALCULATION", 40_000) or section("VCD SPECTRUM", 40_000))
    thermo = (parse_thermochemistry_mmap(source, encoding, start, stop) if encoding
              else parse_thermochemistry(source[start:stop]))
    if thermo:
        # ORCA reports its scale immediately before the vibrational heading.
        scale_segment = read(max(0, start - 2400 * width), min(stop, start + 350 * width))
        matches = list(
            re.finditer(r"(?i)Scaling factor for frequencies\s*=\s*([0-9.]+)([^\r\n]*)", scale_segment)
        )
        for row in thermo:
            row["frequency_scale"] = float(matches[-1][1]) if matches else None
            row["frequency_scale_applied"] = (
                ("already applied" in matches[-1][2].lower()) if matches else None
            )
    modes = _assemble_normal_modes(freqs, vectors, n_atoms)
    if provenance is not None and latest >= 0:
        scope = Scope(source, encoding)

        def read_atoms(position, limit, bohr):
            block = _frame_text(source, position, limit, encoding)
            return _parse_geometry_block(block, bohr)

        source_info, old_atoms = scope.report(
            start, stop, {"geometry": geometry, "energy": energy}, read_atoms
        )
        origin = provenance["vibration_source"]
        origin.update(source_info)
        if incomplete:
            provenance["vibration_pending"] = True
        if not source_info["same_geometry"]:
            provenance["previous_vibration"] = dict(
                geometry=old_atoms,
                frequencies=freqs,
                normal_modes=modes,
                raman=raman,
                vcd=vcd,
                thermochemistry=thermo,
                source=source_info,
            )
            return [], [], [], [], []
    return freqs,modes,raman,vcd,thermo


def _normal_modes_from_text(text: str, n_atoms: int) -> dict[int, list[list[float]]]:
    if n_atoms <= 0:
        return {}
    i = text.find("NORMAL MODES")
    if i < 0:
        return {}
    end = text.find("IR SPECTRUM", i)
    if end < 0:
        end = min(len(text), i + 50_000_000)
    n_dof = 3 * n_atoms
    cols_map: dict[int, list[float]] = {}
    filled: dict[int, int] = {}
    cur_cols: list[int] = []
    for line in text[i:end].splitlines():
        parts = line.split()
        if not parts:
            continue
        if all(p.isdigit() for p in parts):
            cur_cols = [int(p) for p in parts]
            for c in cur_cols:
                if c < n_dof:
                    cols_map.setdefault(c, [0.0] * n_dof)
                    filled.setdefault(c, 0)
            continue
        if cur_cols and parts[0].isdigit() and len(parts) == len(cur_cols) + 1:
            row_idx = int(parts[0])
            if 0 <= row_idx < n_dof:
                try:
                    vals = [float(x.replace("D", "E")) for x in parts[1:]]
                except ValueError:
                    continue
                for c, v in zip(cur_cols, vals):
                    if c in cols_map and filled[c] == row_idx:
                        cols_map[c][row_idx] = v
                        filled[c] += 1
    out: dict[int, list[list[float]]] = {}
    for mode_idx, vec in cols_map.items():
        if filled[mode_idx] != n_dof:
            continue
        out[mode_idx] = [[vec[3 * a], vec[3 * a + 1], vec[3 * a + 2]] for a in range(n_atoms)]
    return out


def _assemble_normal_modes(freqs: list[dict], modes: dict[int, list[list[float]]],
                           n_atoms: int) -> list[dict]:
    if not modes:
        return []
    freq_by_mode = {f["mode"]: f for f in freqs}
    out: list[dict] = []
    for m_idx in sorted(modes.keys()):
        vecs = modes[m_idx]
        if len(vecs) != n_atoms:
            continue
        fi = freq_by_mode.get(m_idx)
        out.append({
            "mode": m_idx,
            "freq": fi["freq"] if fi else 0.0,
            "vectors": vecs,
        })
    return out


def _dipole_from_text(text: str) -> dict | None:
    i = text.rfind("Total Dipole Moment")   # 与大文件路径一致：取最终结构的偶极
    if i < 0:
        return None
    m = re.search(
        r"Total Dipole Moment\s*:\s*([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)",
        text[i:i + 200])
    if not m:
        return None
    x, y, z = (float(m.group(k)) for k in (1, 2, 3))
    mag = None
    j = text.find("Magnitude (Debye)", i)
    if j != -1:
        mm = re.search(r"Magnitude \(Debye\)\s*:\s*([-+\d.]+)", text[j:j + 100])
        if mm:
            mag = float(mm.group(1))
    return {"x": x, "y": y, "z": z,
            "magnitude_au": (x * x + y * y + z * z) ** 0.5,
            "magnitude_debye": mag}


def _charges_from_text(text: str) -> dict:
    out: dict = {"mulliken": [], "loewdin": [], "mbis": [], "hirshfeld": []}
    for key, marker in (("mulliken", "MULLIKEN ATOMIC CHARGES"),
                        ("loewdin", "LOEWDIN ATOMIC CHARGES")):
        i = text.rfind(marker)
        if i < 0:
            continue
        header = text[i : text.find("\n", i)]
        spin_column = "SPIN POPULATION" in header.upper()
        row_pattern = re.compile(
            r"^\s*(\d+)\s+([A-Za-z]{1,2})\s*:\s*([-+.\dEeDd]+)(?:\s+([-+.\dEeDd]+))?\s*$"
        )
        from io import StringIO

        stream = StringIO(text)
        stream.seek(i)
        next(stream, None)
        for offset, line in enumerate(stream):
            m = row_pattern.match(line)
            if m:
                if int(m[1]) != len(out[key]) or spin_column and not m[4]:
                    out[key] = []
                    break
                row = dict(
                    index=int(m[1]),
                    element=m[2].capitalize(),
                    charge=float(m[3].replace("D", "E")),
                    decimals=len(m[3].partition(".")[2]),
                )
                if spin_column:
                    row["spin"] = float(m[4].replace("D", "E"))
                out[key].append(row)
            elif out[key]:
                total = re.match(r"(?i)^\s*sum of atomic charges\s*:\s*([-+.\d]+)", line)
                if total and abs(sum(c["charge"] for c in out[key]) - float(total[1])) > max(
                    1.0e-4, len(out[key]) * 1.0e-6
                ):
                    out[key] = []
                break
            elif offset>8:
                break
    i = text.rfind("MBIS ANALYSIS")
    if i >= 0:
        j = text.find("ATOM     CHARGE    POPULATION     SPIN", i)
        if j >= 0:
            for line in text[j:j + 4_000_000].splitlines()[1:]:
                m = re.match(r"^\s*(\d+)\s+([A-Za-z]{1,2})\s+([-+\d.]+)"
                             r"\s+([-+\d.]+)\s+([-+\d.]+)", line)
                if m:
                    out["mbis"].append({"index": int(m.group(1)),
                                        "element": m.group(2),
                                        "charge": float(m.group(3)), "decimals":len(m[3].partition(".")[2]),
                                        "population": float(m.group(4)),
                                        "spin": float(m.group(5))})
                elif out["mbis"] and not line.strip():
                    break
    out["hirshfeld"] = parse_hirshfeld(text)
    marker = list(re.finditer(r"(?im)^\s*CHELPG Charges\s*$",text))
    if marker:
        rows=[]
        for line in text[marker[-1].end():].splitlines():
            hit = re.match(r"^\s*(\d+)\s+([A-Za-z]{1,2})\s*:\s*([-+\d.]+)",line)
            if hit:
                rows.append(dict(index=int(hit[1]),element=hit[2],charge=float(hit[3]),
                                 decimals=len(hit[3].partition(".")[2])))
            elif rows:
                break
        if rows:
            out["chelpg"]=rows
    return out


def _checked_populations(charges, atoms, charge):
    """Do not let a partial, displaced or differently ordered table color the molecule."""
    rejected = {}
    for key, rows in charges.items():
        if not rows or not atoms:
            continue
        indexed = sorted(rows, key=lambda r: r.get("index", -1))
        base = indexed[0].get("index") if key == "nbo" else 0
        valid = (
            base in (0, 1)
            and len(indexed) == len(atoms)
            and all(
                row.get("index") == i + base and row.get("element", "").capitalize() == a["symbol"]
                for i, (row, a) in enumerate(zip(indexed, atoms))
            )
        )
        if valid and charge is not None and key not in ("nbo",):
            tolerance = max(0.02, sum(0.5 * 10 ** (-r.get("decimals", 5)) for r in indexed))
            valid = abs(sum(r["charge"] for r in indexed) - charge) <= tolerance
        if not valid:
            rejected[key] = len(rows)
            charges[key] = []
        else:
            charges[key] = indexed
    spin = []
    for key in ("mbis", "mulliken", "loewdin", "hirshfeld"):
        rows = charges.get(key)
        if rows and all(r.get("spin") is not None for r in rows):
            spin = [
                dict(index=r["index"], element=r["element"], spin=r["spin"], scheme=key) for r in rows
            ]
            break
    return spin,rejected


def _bond_orders_from_text(text: str) -> list:
    i = text.rfind("Mayer bond orders larger than")
    if i < 0:
        return []
    out: list = []
    for line in text[i:].splitlines():
        if out and "B(" not in line:
            break
        for m in re.finditer(
                r"B\(\s*(\d+)-[A-Za-z]{1,2}\s*,\s*(\d+)-[A-Za-z]{1,2}\s*\)"
                r"\s*:\s*([-+\d.]+)", line):
            out.append({"i": int(m.group(1)), "j": int(m.group(2)),
                        "order": float(m.group(3))})
    return out


def _tensor_rows(text: str, marker_pos: int) -> list[list[float]] | None:
    rows: list[list[float]] = []
    for line in text[marker_pos:marker_pos + 2000].splitlines()[1:]:
        nums = re.findall(r"[-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?", line)
        if len(nums) >= 3:
            try:
                rows.append([float(x.replace("D", "E").replace("d", "e")) for x in nums[:3]])
            except ValueError:
                continue
            if len(rows) == 3:
                return rows
    return rows if len(rows) == 3 else None


def _polarizability_from_text(text: str) -> dict | None:
    i = text.rfind("STATIC POLARIZABILITY TENSOR")
    if i < 0:
        i = text.rfind("THE POLARIZABILITY TENSOR")
    if i < 0:
        return None
    j = text.find("The raw cartesian tensor", i)
    if j < 0:
        return None
    tensor = _tensor_rows(text, j)
    if tensor is None:
        return None
    iso = None
    m = re.search(r"Isotropic polarizability\s*:\s*([-+]?\d+\.\d+)", text[i:i + 4000])
    if m:
        iso = float(m.group(1).replace("D", "E"))
    return {"tensor": tensor, "isotropic": iso}


def _magnetizability_from_text(text: str) -> dict | None:
    i = text.rfind("MAGNETIZABILITY")
    if i < 0:
        return None
    m = re.search(r"[Mm]agnetizability tensor", text[i:i + 2000])
    if not m:
        return None
    tensor = _tensor_rows(text, i + m.start())
    if tensor is None:
        return None
    iso = None
    mm = re.search(r"[Ii]sotropic magnetizability\s*:\s*([-+]?\d+\.\d+)", text[i:i + 4000])
    if mm:
        iso = float(mm.group(1).replace("D", "E"))
    return {"tensor": tensor, "isotropic": iso}


def _hfc_from_text(text: str) -> list[dict]:
    i = text.rfind("ELECTRIC AND MAGNETIC HYPERFINE STRUCTURE")
    if i < 0:
        return []
    end = text.find("ORCA EULER ANGLE PROGRAM", i)
    if end < 0:
        end = len(text)
    section = text[i:end]
    out: list[dict] = []
    headers = list(re.finditer(r"Nucleus\s+(\d+)\s*([A-Za-z]{1,2})\s*:\s*A:ISTP", section))
    for k, hm in enumerate(headers):
        seg_end = headers[k + 1].start() if k + 1 < len(headers) else len(section)
        seg = section[hm.start():seg_end]
        raw = seg.find("Raw HFC matrix")
        if raw < 0:
            continue
        tensor = _tensor_rows(seg, raw)
        if tensor is None:
            continue
        aiso = None
        am = re.search(r"A\(Tot\).*?A\(iso\)=\s*([-+\d.]+)", seg)
        if am:
            aiso = float(am.group(1).replace("D", "E"))
        out.append({"index": int(hm.group(1)), "element": hm.group(2),
                    "a_iso": aiso, "a_tensor": tensor})
    return out


def _epr_from_text(text: str) -> dict | None:
    g_tensor = None
    g_iso = None
    i = text.rfind("ELECTRONIC G-MATRIX")
    if i >= 0:
        j = text.find("The g-matrix:", i)
        if j >= 0:
            g_tensor = _tensor_rows(text, j)
        m = re.search(r"g\(tot\)\s+.*?iso=\s*([-+\d.]+)", text[i:i + 4000])
        if m:
            g_iso = float(m.group(1).replace("D", "E"))
    hfc = _hfc_from_text(text)
    if g_tensor is None and g_iso is None and not hfc:
        return None
    return {"g_tensor": g_tensor, "g_iso": g_iso, "hfc": hfc}


def _nbo_from_text(text: str) -> dict:
    out: dict = {"charges": [], "e2": []}
    i = text.rfind("Summary of Natural Population Analysis")
    if i >= 0:
        for line in text[i:i + 200_000].splitlines():
            m = re.match(r"^\s*([A-Za-z]{1,2})\s+(\d+)\s+([-+]?\d+\.\d+)", line)
            if m and m.group(1) in _ELM:
                out["charges"].append({"index": int(m.group(2)),
                                       "element": m.group(1),
                                       "charge": float(m.group(3).replace("D", "E")), "decimals":len(m[3].partition(".")[2])})
            if line.strip().startswith("* Total *"):
                break
    j = text.rfind("SECOND ORDER PERTURBATION THEORY ANALYSIS OF FOCK MATRIX IN NBO BASIS")
    if j >= 0:
        seg_end = len(text)
        for marker in ("NATURAL BOND ORBITALS (Summary)", "Summary of Natural Bond"):
            k = text.find(marker, j)
            if k != -1:
                seg_end = min(seg_end, k)
        for line in text[j:seg_end].splitlines():
            if "/" not in line:
                continue
            left, right = line.split("/", 1)
            m = re.match(
                r"^(.*)\s+([-+]?\d+\.\d+)\s+([-+]?\d+\.\d+)\s+([-+]?\d+\.\d+)\s*$",
                right)
            if not m:
                continue
            try:
                energy_kcal = float(m.group(2).replace("D", "E"))
            except ValueError:
                continue
            out["e2"].append({"donor": left.strip(),
                              "acceptor": m.group(1).strip(),
                              "energy_kcal": energy_kcal})
    return out


def _memory_from_text(text: str) -> dict:
    modules = []
    for m in re.finditer(
            r"Maximum memory used throughout the entire (\S+?)-calculation:\s*([\d.]+)\s*MB",
            text):
        modules.append({"module": m.group(1), "mb": float(m.group(2))})
    peak = max((x["mb"] for x in modules), default=None)
    return {"memory_mb": peak, "memory_modules": modules}


def _read_text(path: str | Path) -> tuple[str, str]:
    """统一编码读取（含无 BOM 的 UTF-16-LE/BE），见 core.textio。"""
    return read_text(path)


def _detect_encoding(head: bytes) -> tuple[str, str, str]:
    return detect_encoding(head)


from functools import lru_cache


@lru_cache(maxsize=160)
def _known_geometry(block,bohr):
    return tuple(_parse_frame_atoms(block,bohr))


def _parse_geometry_block(block: str, bohr: bool) -> list[dict]:
    # Reuse only an identical, complete geometry, never infer unchanged
    # coordinates from the frame ordinal or from an output path.
    if len(block)>65536:
        return _parse_frame_atoms(block,bohr)
    return [dict(a) for a in _known_geometry(block,bohr)]


def _frame_text(source, start, stop, encoding=None):
    # Keep all of a long geometry but never decode the following SCF history.
    chunk=8192
    while True:
        end=min(stop,start+chunk)
        text=source[start:end]
        if encoding:
            text=text.decode(encoding,errors="replace")
        boundary=re.search(r"\r?\n[ \t]*\r?\n",text)
        if boundary and any(row.split() and row.split()[0].capitalize() in _ELM
                            and len(row.split())>=4 for row in text[:boundary.start()].splitlines()[:12]):
            return text[:boundary.start()]
        if end>=stop:
            return text
        chunk*=2


def _parse_frame_atoms(block: str, bohr: bool) -> list[dict]:
    factor = BOHR_TO_ANGSTROM if bohr else 1.0
    atoms, started = [], False
    for line in block.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].capitalize() in _ELM:
            try:
                x, y, z = (float(parts[i].replace("D", "E")) for i in (1, 2, 3))
            except ValueError:
                break
            atoms.append({"symbol": parts[0].capitalize(),
                          "x": x * factor, "y": y * factor, "z": z * factor})
            started = True
        elif started:
            break
    return atoms


def _find_all(mm, needle: bytes) -> list[int]:
    positions: list[int] = []
    start = 0
    # Bound each scan even for missing markers in multi-GB outputs. Search an
    # overlap so a UTF-16 or ASCII marker crossing a window is still found once.
    while start < len(mm):
        checkpoint()
        end = min(len(mm), start + 8 * 1024 * 1024)
        pos = mm.find(needle, start, min(len(mm), end + len(needle) - 1))
        if pos == -1:
            start = end
        else:
            positions.append(pos)
            start = pos + 1
    return positions


def _frames_from_mmap(mm, enc: str) -> list[dict]:
    ang = "CARTESIAN COORDINATES (ANGSTROEM)".encode(enc)
    positions = _find_all(mm, ang)
    bohr = False
    if not positions:
        positions = _find_all(mm, "CARTESIAN COORDINATES (A.U.)".encode(enc))
        bohr = True
    frames: list[dict] = []
    parsed_positions = []
    for i, pos in enumerate(positions):
        checkpoint()
        end = (positions[i + 1] if i + 1 < len(positions)
               else min(len(mm), pos + 4 * 1024 * 1024))
        atoms = _parse_geometry_block(_frame_text(mm,pos,end,enc), bohr)
        if atoms:
            frames.append({"atoms": atoms})
            parsed_positions.append(pos)
    starts = _find_all(mm, "GEOMETRY OPTIMIZATION CYCLE".encode(enc))
    _mark_cycle_frames(frames, parsed_positions, starts,
                       _find_all(mm, "FINAL ENERGY EVALUATION".encode(enc)) if starts else ())
    return frames


class _JobWindow:
    """Bound existing mmap scanners to a single calculation without copying its text."""
    def __init__(self, source, start, size):
        self.source, self.start, self.size = source, start, size

    def __len__(self):
        return self.size

    def __getitem__(self, key):
        if isinstance(key, slice):
            a, b, step = key.indices(self.size)
            return self.source[self.start+a:self.start+b:step]
        if not -self.size <= key < self.size:
            raise IndexError
        return self.source[self.start + key % self.size]

    def _locate(self, needle, start, stop, reverse):
        # mmap.find/rfind may hold the GIL for the whole search on Windows.
        # Keep work bounded even when a marker is absent in a multi-GB file.
        a, b, _ = slice(start, stop).indices(self.size)
        search = self.source.rfind if reverse else self.source.find
        step = 2 * 1024 * 1024
        overlap = max(0, len(needle)-1)
        while b-a >= len(needle):
            parsing_checkpoint()
            lo = max(a, b-step-overlap) if reverse else a
            hi = b if reverse else min(b, a+step+overlap)
            pos = search(needle, self.start+lo, self.start+hi)
            if pos >= 0:
                return pos-self.start
            if reverse:
                b -= step
            else:
                a += step
        return -1

    def find(self, needle, start=0, end=None):
        return self._locate(needle, start, end, False)

    def rfind(self, needle, start=0, end=None):
        return self._locate(needle, start, end, True)


def _job_metadata(jobs, echo, read_head):
    sections = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*", echo or "")
    charge = mult = None
    for i, job in enumerate(jobs):
        section = sections[i] if i < len(sections) else ""
        head = read_head(job)
        info = _meta_from_head("\n".join("| 1> " + line for line in section.splitlines()))
        q = re.search(r"(?im)^\s*Total Charge\s+Charge\s+\.+\s*([+-]?\d+)", head)
        m = re.search(r"(?im)^\s*Multiplicity\s+Mult\s+\.+\s*(\d+)", head)
        charge = int(q[1]) if q else info["charge"] if info["charge"] is not None else charge
        mult = int(m[1]) if m else info["multiplicity"] or mult
        info.update(charge=charge, multiplicity=mult)
        if info["task"] in (None,"sp") and "nmr" in job["contains"]:
            info["task"] = "nmr"
        job.update(charge=charge, multiplicity=mult, route=info["route"], task=info["task"])
    return info


def _parse_text(text: str, encoding: str, path: Path,
                progress: Callable[[int, str], None] | None = None) -> dict:
    checkpoint()
    if progress:
        progress(25, "嗅探 ORCA 版本与基本元信息")
    run_start, run_number = Scope(text).last_run()
    text = text[run_start:]
    head = text[:65536]
    major = sniff_version(head)
    mver = re.search(r"Program Version\s+(\S+)", head)
    rule = rule_for(major)

    jobs = split_jobs(text)
    input_echo = _input_echo_from_text(text[:200_000])
    emission = read_esd(Scope(text), jobs, input_echo, path)
    if jobs:
        meta = _job_metadata(jobs, input_echo, lambda j: text[j["offset"]:j["offset"]+min(j["length"],200_000)])
        text = text[jobs[-1]["offset"]:]
    else:
        meta = _meta_from_head(text[:200_000])
    origin = Scope(text).metadata(run_number,run_start+(jobs[-1]["offset"] if jobs else 0),
                                  jobs[-1]["job"] if jobs else 1)
    energies = re.findall(rule.energy_re, text)
    final_energy = float(energies[-1]) if energies else None

    atoms: list[dict] = []
    marker_positions = [m.start() for m in re.finditer(re.escape(rule.geometry_marker), text)]
    if not marker_positions:
        marker_positions = [m.start() for m in re.finditer(r"CARTESIAN COORDINATES \(A\.U\.\)", text)]
        bohr = True
    else:
        bohr = False
    if marker_positions:
        atoms = _parse_geometry_block(text[marker_positions[-1]:], bohr)

    checkpoint()
    if progress:
        progress(50, "解析几何帧、电荷与光谱数据")
    frames = _frames_from_text(text)
    if not atoms and frames:
        # NEB-TS 等无标准 CARTESIAN COORDINATES 块时优先取 SADDLE POINT，否则末帧
        saddle = [f for f in frames if f.get("label") == "SADDLE POINT"]
        atoms = (saddle[-1] if saddle else frames[-1])["atoms"]
    vibration_meta={"vibration_source":{"run":run_number,"job":origin["job"]}}
    freqs, modes, raman, vcd, thermo = _vibration_result(text, len(atoms),provenance=vibration_meta,
                                                          geometry=atoms,energy=final_energy)
    charges = _charges_from_text(text)
    nbo = _nbo_from_text(text)
    if nbo["charges"] and not charges.get("nbo"):
        charges["nbo"] = nbo["charges"]
    spin_pop,invalid_charges = _checked_populations(charges,atoms,meta.get("charge"))
    if "nbo" in invalid_charges:
        nbo["charges"]=[]
    mayer = _bond_orders_from_text(text)
    bo_extra = parse_bond_orders_extra(text)
    bond_orders_by_type = {"mayer": mayer, "loewdin": bo_extra["loewdin"], "wiberg": bo_extra["wiberg"]}

    checkpoint()
    if progress:
        progress(75, "解析热化学、资源与扩展性质")
    memory = _memory_from_text(text)
    res = parse_compute_resources(text)
    xas, xps = parse_xas_xps(text)
    is_md, md_steps, md_frames = parse_md_out(
        text, path, elements=[a["symbol"] for a in atoms], job=origin["job"]
    )
    if md_frames:
        frames = md_frames
        if not atoms:
            atoms=frames[-1]["atoms"]
    if is_md and final_energy is None and md_steps:
        final_energy=md_steps[-1].get("e_tot_eh")
    md_complete = bool(is_md and ("FINISHED MD RUN" in text.upper() or Scope(text).normal()))
    irc_points = parse_irc_summary(text)

    visual_meta = display_records(Scope(text), atoms, input_echo, origin["job"])
    nmr,nmr_2d,nmr_status = read_nmr(text)
    nmr_status.update(job=origin["job"], run=run_number, normal=Scope(text).normal())
    uvvis_tables = _uv_tables(text)
    uvvis = uvvis_tables[-1]["rows"] if uvvis_tables else []
    epr = _epr_from_text(text)

    if not (meta["is_ts"] or meta["is_irc"] or meta["is_scan"] or meta["is_neb"] or is_md):
        if any(f.get("opt_cycle") is not None for f in frames) or _OPT_CYCLE_BODY_RE.search(text):
            meta["is_opt"] = True

    states = parse_states(text, include_emission=False)
    states.update(emission)
    inferred_task = meta["task"]
    if inferred_task == "sp" and meta["is_opt"]:
        inferred_task = "opt"
    if inferred_task in (None, "sp", "tddft") and not meta["is_opt"]:
        if states.get("nevpt2"):
            inferred_task = "nevpt2"
        elif states.get("phosphorescence"):
            inferred_task = "phosphorescence"
        elif states.get("casscf") and not inferred_task:
            inferred_task = "casscf"
    if inferred_task in ("sp",None) and (nmr or nmr_2d) and not meta["is_opt"]:
        inferred_task = "nmr"
    if not inferred_task:
        if is_md:
            inferred_task = "md"
        elif meta["is_irc"]:
            inferred_task = "irc"
        elif meta["is_neb"]:
            inferred_task = "neb"
        elif meta["is_scan"]:
            inferred_task = "scan"
        elif meta["is_ts"]:
            inferred_task = "ts"
        elif meta["is_opt"]:
            inferred_task = "opt"
        elif freqs:
            inferred_task = "freq"
        elif nmr or nmr_2d:
            inferred_task = "nmr"
        elif uvvis:
            inferred_task = "tddft"
        elif epr:
            inferred_task = "epr"
        else:
            inferred_task = "sp"

    return {
        "schema_version": SCHEMA_VERSION,
        "source_path": str(path),
        "source_file": path.name,
        "file_kind": "orca_out",
        "origin": origin, **vibration_meta, **visual_meta,
        "encoding": encoding,
        "opt_curve": curve_for_output(text, path, meta, freqs, version=mver[1] if mver else None),
        "orca_version": mver.group(1) if mver else None,
        "orca_major": major,
        "final_energy": final_energy,
        "n_energy_lines": len(energies),
        "converged": "THE OPTIMIZATION HAS CONVERGED" in text or "HURRAY" in text,
        "terminated_normally": Scope(text).normal(),
        "n_atoms": len(atoms),
        "geometry": atoms,
        "charge": meta["charge"],
        "multiplicity": meta["multiplicity"],
        "route": meta["route"],
        "input_echo": input_echo,
        "task": "md" if is_md else {"ABS":"esd_abs", "FLUOR":"fluorescence", "PHOSP":"phosphorescence"}.get(
            states.get("esd", {}).get("kind"), inferred_task),
        "is_opt": meta["is_opt"],
        "is_ts": meta["is_ts"],
        "is_irc": meta["is_irc"],
        "is_scan": meta["is_scan"],
        "is_neb": meta["is_neb"],
        "is_md": is_md,
        "frames": frames,
        "irc_points": irc_points,
        "md_steps": md_steps,
        "md_complete":md_complete,
        "nmr": nmr,
        "nmr_2d": nmr_2d,
        "nmr_status": nmr_status,
        "frequencies": freqs,
        "normal_modes": modes,
        "raman": raman,
        "uvvis": uvvis,
        "uvvis_tables": uvvis_tables if len(uvvis_tables)>1 else [],
        "ecd": _ecd_from_text(text,uvvis_tables),
        "vcd": vcd,
        "xas": xas,
        "xps": xps,
        "dipole": _dipole_from_text(text),
        "charges": charges,
        "spin_population": spin_pop,
        "incomplete_charges": invalid_charges,
        "bond_orders": mayer,
        "bond_orders_by_type": bond_orders_by_type,
        "nbo": nbo,
        "polarizability": _polarizability_from_text(text),
        "magnetizability": _magnetizability_from_text(text),
        "epr": epr,
        "thermochemistry": thermo,
        "memory_mb": memory["memory_mb"],
        "memory_modules": memory["memory_modules"],
        "nprocs": res["nprocs"],
        "maxcore_mb": res["maxcore_mb"],
        "timings": res["timings"],
        "detailed_timings": res["detailed_timings"],
        "total_seconds": res["total_seconds"],
        "orbital_energies": parse_orbital_energies(text),
        "jobs": jobs,
        **states,
    }


def _memory_from_mmap(mm, enc: str) -> dict:
    needle = "Maximum memory used throughout the entire ".encode(enc)
    modules = []
    start = 0
    pat = re.compile(r"Maximum memory used throughout the entire (\S+?)-calculation:\s*([\d.]+)\s*MB")
    while True:
        pos = mm.find(needle, start)
        if pos == -1:
            break
        chunk = mm[pos:pos + 160].decode(enc, errors="replace")
        m = pat.match(chunk)
        if m:
            modules.append({"module": m.group(1), "mb": float(m.group(2))})
        start = pos + 1
    peak = max((x["mb"] for x in modules), default=None)
    return {"memory_mb": peak, "memory_modules": modules}


def _parse_large(path: Path, progress: Callable[[int, str], None] | None = None) -> dict:
    import mmap

    with open(path, "rb") as f:
        head_b = f.read(4096)
    enc, search_enc, report_enc = _detect_encoding(head_b)

    def eb(s: str) -> bytes:
        return s.encode(search_enc)

    cw = char_width(search_enc)   # UTF-16 每字符 2 字节：所有固定字节窗口按字符宽度换算

    def W(n: int) -> int:
        return n * cw

    with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        checkpoint()
        if progress:
            progress(20, "大文件 mmap 扫描头部与版本")
        mm = _JobWindow(mm, 0, len(mm))
        run_start, run_number = Scope(mm, search_enc).last_run()
        if run_start:
            mm = _JobWindow(mm.source, run_start, len(mm) - run_start)
            enc = search_enc
        head = mm[:W(65536)].decode(enc, errors="replace")
        major = sniff_version(head)
        mver = re.search(r"Program Version\s+(\S+)", head)
        rule = rule_for(major)

        marker = "FINAL SINGLE POINT ENERGY"
        if marker not in rule.energy_re:
            text, _ = _read_text(path)
            return _parse_text(text, report_enc, path, progress)

        input_echo = _input_echo_from_text(mm[:W(200_000)].decode(enc, errors="replace"))
        jobs = _mapped_jobs(mm, search_enc, cw)
        emission = read_esd(Scope(mm, search_enc), jobs, input_echo, path)
        if jobs:
            def job_head(j):
                pos = W(j["offset"])
                return mm[pos:pos + W(min(j["length"], 200_000))].decode(search_enc, errors="replace")
            meta = _job_metadata(jobs, input_echo, job_head)
            start = W(jobs[-1]["offset"])
            mm = _JobWindow(mm.source, mm.start+start, len(mm)-start)
        origin=Scope(mm,search_enc).metadata(run_number,mm.start,jobs[-1]["job"] if jobs else 1)
        ep = mm.rfind(eb(marker))
        final_energy = None
        if ep != -1:
            m = re.search(rule.energy_re, mm[ep:ep + W(256)].decode(enc, errors="replace"))
            final_energy = float(m.group(1)) if m else None

        n_energy = len(_find_all(mm, eb(marker)))

        gp = mm.rfind(eb("CARTESIAN COORDINATES (ANGSTROEM)"))
        bohr = False
        if gp == -1:
            gp = mm.rfind(eb("CARTESIAN COORDINATES (A.U.)"))
            bohr = True
        atoms: list[dict] = []
        if gp != -1:
            atoms = _parse_geometry_block(
                mm[gp:gp + W(4 * 1024 * 1024)].decode(enc, errors="replace"), bohr)

        converged = (mm.find(eb("THE OPTIMIZATION HAS CONVERGED")) != -1
                     or mm.find(eb("HURRAY")) != -1)
        terminated = Scope(mm,search_enc).normal()

        head200 = mm[:W(200_000)].decode(enc, errors="replace")
        if not jobs:
            meta = _meta_from_head(head200)
        checkpoint()
        if progress:
            progress(45, "提取轨迹帧与光谱块")
        frames = _frames_from_mmap(mm, search_enc)

        # 按原子数动态扩展局部窗口并使用 rfind 获取最终构型的电荷/偶极/键级（零整文件 decode）
        n_at = len(atoms)
        chg_win = W(max(24_000, n_at * 180))
        bo_win = W(max(40_000, n_at * 320))
        charges = {"mulliken": [], "loewdin": [], "mbis": [], "hirshfeld": []}
        for key, mk in (("mulliken", "MULLIKEN ATOMIC CHARGES"), ("loewdin", "LOEWDIN ATOMIC CHARGES")):
            p = mm.rfind(eb(mk))
            if p != -1:
                charges[key] = _charges_from_text(mm[p:p + chg_win].decode(search_enc, errors="replace"))[key]
        mbis = mm.rfind(eb("MBIS ANALYSIS"))
        if mbis != -1:
            charges["mbis"] = _charges_from_text(mm[mbis:mbis + chg_win].decode(search_enc, errors="replace"))["mbis"]
        hir = mm.rfind(eb("HIRSHFELD ANALYSIS"))
        if hir != -1:
            end = mm.find(eb("TOTAL"), hir)
            size = max(W(40_000), chg_win)
            if end >= 0:
                size = max(size, end - hir + W(140))
            charges["hirshfeld"] = parse_hirshfeld(mm[hir:hir+size].decode(search_enc,errors="replace"))

        chelpg = max(mm.rfind(eb("CHELPG Charges")),mm.rfind(eb("CHELPG CHARGES")))
        if chelpg >= 0:
            charges["chelpg"] = _charges_from_text(mm[chelpg:chelpg+chg_win].decode(search_enc,errors="replace")).get("chelpg",[])
        vibration_meta={"vibration_source":{"run":run_number,"job":origin["job"]}}
        freqs, normal_modes, raman, vcd, thermo = _vibration_result(mm, n_at, search_enc, provenance=vibration_meta,
                                                                    geometry=atoms,energy=final_energy)

        visual_meta = display_records(Scope(mm,search_enc), atoms, input_echo, origin["job"])
        nmr,nmr_2d,nmr_status = read_nmr(mm,search_enc)
        nmr_status.update(job=origin["job"], run=run_number, normal=Scope(mm, search_enc).normal())
        uvvis_tables = _uv_tables(mm,search_enc)
        uvvis = uvvis_tables[-1]["rows"] if uvvis_tables else []
        p_abs = _rfind_plain_mm(mm, eb(_ABS_TITLE), eb("CORRECTED"), search_enc)
        ecd = []
        cd = _electric_cd_offset(mm,search_enc)
        if cd != -1:
            s0 = p_abs if (p_abs != -1 and p_abs < cd) else cd
            if p_abs <= cd:
                end = mm.find(eb("CD SPECTRUM VIA TRANSITION VELOCITY"), cd)
                if end < 0:
                    end = min(len(mm), cd + W(max(120_000, len(uvvis) * 256)))
                ecd = _ecd_from_text(mm[s0:end].decode(search_enc,errors="replace"),uvvis_tables)
        # XAS / XPS 大文件窗口解析
        xas: list[dict] = []
        xps: list[dict] = []
        xas_parts: list[str] = [head200[:60_000]]
        p_comb = mm.rfind(eb("COMBINED ELECTRIC DIPOLE + MAGNETIC DIPOLE + ELECTRIC QUADRUPOLE SPECTRUM"))
        p_xas = p_comb if p_comb != -1 else p_abs
        if p_xas != -1:
            xas_parts.append(mm[p_xas:min(len(mm), p_xas + W(80_000))].decode(search_enc, errors="replace"))
        for xps_mk in ("XPS SPECTRUM", "CORE IONIZATION ENERGIES", "IONIZATION POTENTIALS"):
            px = mm.rfind(eb(xps_mk))
            if px != -1:
                xas_parts.append(mm[px:min(len(mm), px + W(30_000))].decode(search_enc, errors="replace"))
                break
        if len(xas_parts) > 1:
            xas, xps = parse_xas_xps("\n".join(xas_parts))

        is_md, md_steps, md_frames = parse_md_out(
            mm, path, encoding=search_enc, elements=[a["symbol"] for a in atoms], job=origin["job"]
        )
        if md_frames:
            frames = md_frames
            if not atoms:
                atoms = frames[-1]["atoms"]
        if is_md and final_energy is None and md_steps:
            final_energy = md_steps[-1].get("e_tot_eh")
        md_complete=bool(is_md and (mm.rfind(eb("Finished MD run"))>=0 or terminated))

        dipole = None
        dip = mm.rfind(eb("Total Dipole Moment"))
        if dip != -1:
            dipole = _dipole_from_text(mm[max(0, dip - W(200)):dip + W(400)].decode(search_enc, errors="replace"))
        mayer = []
        p = mm.rfind(eb("Mayer bond orders larger than"))
        if p != -1:
            mayer = _bond_orders_from_text(mm[p:p + bo_win].decode(search_enc, errors="replace"))
        bo_extra = {"loewdin": [], "wiberg": []}
        for mk in ("LOEWDIN BOND ORDERS", "Wiberg bond index matrix in the NAO basis"):
            p = mm.rfind(eb(mk))
            if p != -1:
                got = parse_bond_orders_extra(mm[p:p + cw * max(80_000, n_at * 400)].decode(search_enc, errors="replace"))
                bo_extra["loewdin"].extend(got["loewdin"])
                bo_extra["wiberg"].extend(got["wiberg"])

        nbo = {"charges": [], "e2": []}
        npa = mm.rfind(eb("Summary of Natural Population Analysis"))
        e2 = mm.rfind(eb("SECOND ORDER PERTURBATION THEORY ANALYSIS OF FOCK MATRIX IN NBO BASIS"))
        if npa != -1 or e2 != -1:
            st = [x for x in (npa, e2) if x != -1]
            nbo = _nbo_from_text(mm[min(st):min(len(mm), max(st) + W(300_000))].decode(search_enc, errors="replace"))
            if nbo["charges"]:
                charges["nbo"] = nbo["charges"]

        spin_pop,invalid_charges=_checked_populations(charges,atoms,meta.get("charge"))
        if "nbo" in invalid_charges:
            nbo["charges"]=[]
        pol = None
        p = mm.rfind(eb("STATIC POLARIZABILITY TENSOR"))
        if p == -1:
            p = mm.rfind(eb("THE POLARIZABILITY TENSOR"))
        if p != -1:
            pol = _polarizability_from_text(mm[p:p + W(4000)].decode(search_enc, errors="replace"))
        mag = None
        p = mm.rfind(eb("MAGNETIZABILITY"))
        if p != -1:
            mag = _magnetizability_from_text(mm[p:p + W(4000)].decode(search_enc, errors="replace"))
        epr = None
        gm = mm.rfind(eb("ELECTRONIC G-MATRIX"))
        hfc = mm.rfind(eb("ELECTRIC AND MAGNETIC HYPERFINE STRUCTURE"))
        if gm != -1 or hfc != -1:
            st = [x for x in (gm, hfc) if x != -1]
            epr = _epr_from_text(mm[min(st):min(len(mm), max(st) + W(200_000))].decode(search_enc, errors="replace"))

        irc_pts = []
        p = mm.rfind(eb("IRC PATH SUMMARY"))
        if p != -1:
            irc_pts = parse_irc_summary(mm[p:p + W(40_000)].decode(search_enc, errors="replace"))

        checkpoint()
        if progress:
            progress(80, "解析内存与热化学")
        memory = _memory_from_mmap(mm, search_enc)
        # Merge the byte windows before decoding. A timing line must be counted
        # exactly once, including when the output is complete or the windows overlap.
        ranges = [(0, W(200_000)), (max(0, len(mm) - W(64_000)), len(mm))]
        for mk in ("Total SCF time:", "Total SCF gradient time", "Total time"):
            offsets = _find_all(mm, eb(mk))
            if mk == "Total time":
                offsets = offsets[-1:]
            for pos in offsets:
                ranges.append((max(0, pos - W(400)), pos + W(3500 if mk == "Total time" else 160)))
        res_chunks = []
        start, end = 0, 0
        for left, right in sorted(ranges):
            checkpoint()
            if left > end:
                res_chunks.append(mm[start:end].decode(search_enc, errors="replace"))
                start = left
            end = max(end, right)
        res_chunks.append(mm[start:end].decode(search_enc, errors="replace"))
        res = parse_compute_resources("\n".join(res_chunks))
        orb_e_large: list[dict] = []
        p_mo = mm.rfind(eb("ORBITAL ENERGIES"))
        if p_mo != -1:
            orb_e_large = parse_orbital_energies(
                mm[p_mo:min(len(mm), p_mo + W(16_000_000))].decode(search_enc, errors="replace")
            )

        states, _ = _states_from_mmap(mm, enc, search_enc, cw)
        states.update(emission)

        if not (meta["is_ts"] or meta["is_irc"] or meta["is_scan"] or meta["is_neb"] or is_md):
            if any(f.get("opt_cycle") is not None for f in frames) or mm.find(eb("GEOMETRY OPTIMIZATION CYCLE ")) != -1:
                meta["is_opt"] = True

        inferred_task = meta["task"]
        if inferred_task == "sp" and meta["is_opt"]:
            inferred_task = "opt"
        if inferred_task in (None, "sp", "tddft") and not meta["is_opt"]:
            if states.get("nevpt2"):
                inferred_task = "nevpt2"
            elif states.get("phosphorescence"):
                inferred_task = "phosphorescence"
            elif states.get("casscf") and not inferred_task:
                inferred_task = "casscf"
        if inferred_task in ("sp",None) and (nmr or nmr_2d) and not meta["is_opt"]:
            inferred_task = "nmr"
        if not inferred_task:
            if is_md:
                inferred_task = "md"
            elif meta["is_irc"]:
                inferred_task = "irc"
            elif meta["is_neb"]:
                inferred_task = "neb"
            elif meta["is_scan"]:
                inferred_task = "scan"
            elif meta["is_ts"]:
                inferred_task = "ts"
            elif meta["is_opt"]:
                inferred_task = "opt"
            elif freqs:
                inferred_task = "freq"
            elif nmr or nmr_2d:
                inferred_task = "nmr"
            elif uvvis:
                inferred_task = "tddft"
            elif epr:
                inferred_task = "epr"
            else:
                inferred_task = "sp"

        curve = curve_for_output(mm, path, meta, freqs, encoding=search_enc,
                                 version=mver[1] if mver else None)

    return {
        "schema_version": SCHEMA_VERSION,
        "source_path": str(path),
        "source_file": path.name,
        "file_kind": "orca_out",
        "origin": origin, **vibration_meta, **visual_meta,
        "opt_curve": curve,
        "encoding": report_enc,
        "orca_version": mver.group(1) if mver else None,
        "orca_major": major,
        "final_energy": final_energy,
        "n_energy_lines": n_energy,
        "converged": converged,
        "terminated_normally": terminated,
        "n_atoms": len(atoms),
        "geometry": atoms,
        "charge": meta["charge"],
        "multiplicity": meta["multiplicity"],
        "route": meta["route"],
        "input_echo": input_echo,
        "task": "md" if is_md else {"ABS":"esd_abs", "FLUOR":"fluorescence", "PHOSP":"phosphorescence"}.get(
            states.get("esd", {}).get("kind"), inferred_task),
        "is_opt": meta["is_opt"],
        "is_ts": meta["is_ts"],
        "is_irc": meta["is_irc"],
        "is_scan": meta["is_scan"],
        "is_neb": meta["is_neb"],
        "is_md": is_md,
        "frames": frames,
        "irc_points": irc_pts,
        "md_steps": md_steps,
        "md_complete":md_complete,
        "nmr": nmr,
        "nmr_2d": nmr_2d,
        "nmr_status": nmr_status,
        "frequencies": freqs,
        "normal_modes": normal_modes,
        "raman": raman,
        "uvvis": uvvis,
        "uvvis_tables": uvvis_tables if len(uvvis_tables)>1 else [],
        "ecd": ecd,
        "vcd": vcd,
        "xas": xas,
        "xps": xps,
        "dipole": dipole,
        "charges": charges,
        "spin_population": spin_pop,
        "incomplete_charges": invalid_charges,
        "bond_orders": mayer,
        "bond_orders_by_type": {"mayer": mayer, "loewdin": bo_extra["loewdin"], "wiberg": bo_extra["wiberg"]},
        "nbo": nbo,
        "polarizability": pol,
        "magnetizability": mag,
        "epr": epr,
        "thermochemistry": thermo,
        "memory_mb": memory["memory_mb"],
        "memory_modules": memory["memory_modules"],
        "nprocs": res["nprocs"],
        "maxcore_mb": res["maxcore_mb"],
        "timings": res["timings"],
        "detailed_timings": res["detailed_timings"],
        "total_seconds": res["total_seconds"],
        "orbital_energies": orb_e_large,
        "jobs": jobs,
        **states,
    }


def _states_from_mmap(mm, enc: str, search_enc: str, cw: int) -> tuple[dict, list[dict]]:
    """大文件：只解码附加信息标记附近的窗口，拼接后复用小文件解析函数（零整文件 decode）。"""
    def eb(t: str) -> bytes:
        return t.encode(search_enc)

    def dec(a: int, b: int) -> str:
        return mm[max(0, a):min(len(mm), b)].decode(search_enc, errors="replace")

    parts: list[str] = []
    for pos in _find_all(mm, eb("Expectation value of <S**2>"))[-4000:]:
        parts.append(dec(pos, pos + 120 * cw) + dec(pos + 120 * cw, pos + 400 * cw))
    p_solv = mm.rfind(eb("CPCM SOLVATION MODEL"))
    if p_solv != -1:
        parts.append(dec(p_solv, p_solv + 4000 * cw))
    for mk in ("CPCM Dielectric", "SMD CDS"):
        p = mm.rfind(eb(mk))
        if p != -1 and p > p_solv:   # 能量项须属于最后一次 CPCM 计算（多作业不串用）
            parts.append(dec(p, p + 200 * cw))
    p = mm.rfind(eb("CASSCF RESULTS"))
    for pos in _find_all(mm, eb("Final CASSCF energy"))[-5000:]:
        if p == -1 or pos < p:   # 末次结果的能量行包含在主窗口中，避免重复计数
            parts.append(dec(pos, pos + 100 * cw))
    if p != -1:
        nl = eb("\n")
        line_start = mm.rfind(nl, 0, p)
        ls = line_start + len(nl) if line_start != -1 else p
        last_occ = mm.rfind(eb("N(occ)"), 0, ls)
        previous = mm.rfind(eb("CASSCF RESULTS"), 0, ls)
        if last_occ > previous:
            left = max(previous + len(eb("CASSCF RESULTS")) if previous >= 0 else 0, ls - 4_000 * cw)
            for label in ("Number of active electrons", "Number of active orbitals"):
                loc = mm.rfind(eb(label), 0, last_occ)
                if previous < loc < left:
                    parts.append(dec(loc, min(left, loc + 120 * cw)))
            parts.append(dec(min(left,last_occ),ls))
        parts.append(dec(ls, p + 400_000 * cw))
    for mk in ("NEVPT2 Results", "NEVPT2 RESULTS"):
        p = mm.rfind(eb(mk))
        if p != -1:
            parts.append(dec(p, p + 200_000 * cw))
    # SOC：先定位电偶极吸收谱的完整标题（速度规范表共享前缀，不能用前缀 rfind）
    p = mm.rfind(eb("SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"))
    if p == -1:
        p = mm.rfind(eb("SPIN ORBIT CORRECTED ABSORPTION SPECTRUM"))
    if p != -1:
        parts.append(dec(p, p + 80_000 * cw))
    states = parse_states("\n".join(parts), include_emission=False)
    return states, []


def _mapped_jobs(mm, search_enc, cw):
    def eb(s):
        return s.encode(search_enc)

    def dec(start, end):
        return mm[start:end].decode(search_enc, errors="replace")

    jobs: list[dict] = []
    marks = []
    for pos in _find_all(mm, eb("JOB NUMBER")):
        ep = mm.find(eb("\n"),pos,min(len(mm),pos+512*cw))
        if ep<0:
            ep = min(len(mm),pos+512*cw)
        sep = mm.rfind(eb("\n"),max(0,pos-512*cw),pos)
        w0 = sep+cw if sep>=0 else max(0,pos-512*cw)
        m = JOB_MARKER_RE.fullmatch(dec(w0,ep).removeprefix("\ufeff"))
        if m:
            marks.append((w0,int(m[1])))
    if marks:
        from .orca_states import JOB_FLAGS
        e_pos = _find_all(mm, eb("FINAL SINGLE POINT ENERGY"))
        bounds = job_bounds(marks)
        for k, (start, num) in enumerate(bounds):
            end = bounds[k + 1][0] if k + 1 < len(bounds) else len(mm)
            inside = [q for q in e_pos if start <= q < end]
            fe = None
            if inside:
                mm_e = re.search(r"FINAL SINGLE POINT ENERGY\s+([-+]?\d+\.\d+)", dec(inside[-1], inside[-1] + 120 * cw))
                fe = float(mm_e.group(1)) if mm_e else None
            flags = list(dict.fromkeys(key for key,pat in JOB_FLAGS if mm.find(eb(pat),start,end)!=-1))
            jobs.append({"job": num, "offset": start // cw, "length": (end - start) // cw,
                         "final_energy": fe, "n_energies": len(inside), "contains": flags})
    return jobs


def quick_peek_orca_out(path: str | Path) -> dict | None:
    """极速预览 ORCA .out/.log 最终几何与基础头部元信息（毫秒级，零全文件扫描与分片写盘）。

    用于在打开大输出文件时立即秒开三维分子，完整物理量/轨道/光谱/耗时由后台全量解析补齐。
    """
    import mmap

    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return None
    if size <= 0:
        return None

    with open(p, "rb") as f:
        head_b = f.read(4096)
    enc, search_enc, report_enc = _detect_encoding(head_b)
    cw = char_width(search_enc)

    def eb(s: str) -> bytes:
        return s.encode(search_enc)

    def W(n: int) -> int:
        return n * cw

    atoms: list[dict] = []
    final_energy: float | None = None
    with open(p, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        mm = _JobWindow(mm, 0, len(mm))
        run_start, run_number = Scope(mm, search_enc).last_run()
        if run_start:
            mm = _JobWindow(mm.source, run_start, len(mm) - run_start)
            enc = search_enc
        head = mm[: min(len(mm), W(65536))].decode(enc, errors="replace")
        major = sniff_version(head)
        mver = re.search(r"Program Version\s+(\S+)", head)
        rule = rule_for(major)
        meta = _meta_from_head(head)
        if mm.rfind(eb("JOB NUMBER")) >= 0:
            jobs = _mapped_jobs(mm, search_enc, cw)
            if jobs:

                def job_head(j):
                    left = W(j["offset"])
                    return mm[left : left + W(min(200_000, j["length"]))].decode(
                        search_enc, errors="replace"
                    )

                meta = _job_metadata(jobs, _input_echo_from_text(head), job_head)
                start = W(jobs[-1]["offset"])
                mm = _JobWindow(mm.source,mm.start+start,len(mm)-start)
        if not (meta["is_ts"] or meta["is_irc"] or meta["is_scan"] or meta["is_neb"]):
            if mm.find(eb("GEOMETRY OPTIMIZATION CYCLE ")) != -1:
                meta["is_opt"] = True
                if meta["task"] in (None, "sp"):
                    meta["task"] = "opt"

        gp = mm.rfind(eb("CARTESIAN COORDINATES (ANGSTROEM)"))
        bohr = False
        if gp == -1:
            gp = mm.rfind(eb("CARTESIAN COORDINATES (A.U.)"))
            bohr = True
        if gp != -1:
            atoms = _parse_geometry_block(
                mm[gp:min(len(mm), gp + W(1_024_000))].decode(search_enc, errors="replace"),
                bohr,
            )
        if not atoms:
            for mk_neb in ("SADDLE POINT (ANGSTROEM)", "PRODUCT (ANGSTROEM)", "REACTANT (ANGSTROEM)"):
                np_pos = mm.rfind(eb(mk_neb))
                if np_pos != -1:
                    atoms = _parse_geometry_block(
                        mm[np_pos:min(len(mm), np_pos + W(256_000))].decode(search_enc, errors="replace"),
                        False,
                    )
                    if atoms:
                        break
        if not atoms:
            return None

        marker = "FINAL SINGLE POINT ENERGY"
        if marker in rule.energy_re:
            ep = mm.rfind(eb(marker))
            if ep != -1:
                m_e = re.search(
                    rule.energy_re,
                    mm[ep:min(len(mm), ep + W(256))].decode(search_enc, errors="replace"),
                )
                if m_e:
                    try:
                        final_energy = float(m_e.group(1))
                    except ValueError:
                        final_energy = None

    return {
        "schema_version": SCHEMA_VERSION,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "orca_out",
        "encoding": report_enc,
        "orca_version": mver.group(1) if mver else None,
        "orca_major": major,
        "final_energy": final_energy,
        "n_atoms": len(atoms),
        "geometry": atoms,
        "charge": meta["charge"],
        "multiplicity": meta["multiplicity"],
        "route": meta["route"],
        "task": meta["task"],
        "is_opt": meta["is_opt"],
        "is_ts": meta["is_ts"],
        "is_irc": meta["is_irc"],
        "is_scan": meta["is_scan"],
        "is_neb": meta["is_neb"],
        "_quick_preview": True,"run":run_number,
    }


def parse_orca_out(path: str | Path, *,
                   progress: Callable[[int, str], None] | None = None) -> dict:
    p = Path(path)
    if p.stat().st_size > 5 * 1024 * 1024:
        return _parse_large(p, progress=progress)
    checkpoint()
    if progress:
        progress(10, "读取 ORCA 输出文件")
    text, encoding = _read_text(p)
    return _parse_text(text, encoding, p, progress=progress)
