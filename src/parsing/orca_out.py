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

import re
from pathlib import Path
from typing import Callable

from core.elements import ELEMENTS
from core.textio import char_width, detect_encoding, read_text
from .orca_extras import (
    parse_bond_orders_extra,
    parse_compute_resources,
    parse_fluorescence,
    parse_hirshfeld,
    parse_irc_summary,
    parse_md_out,
    parse_nmr_2d,
    parse_orbital_energies,
    parse_vcd,
    parse_xas_xps,
)
from .thermochemistry import parse_thermochemistry, parse_thermochemistry_mmap
from .orca_states import JOB_MARKER_RE, parse_all as parse_states, split_jobs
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
    for m in re.finditer(r"^\s*\|\s*\d+>\s?(.*)$", text_head, re.M):
        lines.append(m.group(1).rstrip())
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
        atoms = _parse_geometry_block(text[m.start():end], False)
        if atoms:
            label = m.group(0).split("(")[0].strip()
            frames.append({"atoms": atoms, "label": label})
    return frames


def _frames_from_text(text: str) -> list[dict]:
    frames: list[dict] = []
    positions = []
    for m in re.finditer(r"CARTESIAN COORDINATES \(ANGSTROEM\)", text):
        end = min(len(text), m.start() + 1_000_000)
        atoms = _parse_geometry_block(text[m.start():end], False)
        if atoms:
            frames.append({"atoms": atoms})
            positions.append(m.start())
    if not frames:
        for m in re.finditer(r"CARTESIAN COORDINATES \(A\.U\.\)", text):
            end = min(len(text), m.start() + 1_000_000)
            atoms = _parse_geometry_block(text[m.start():end], True)
            if atoms:
                frames.append({"atoms": atoms})
                positions.append(m.start())
    if frames:
        _mark_cycle_frames(frames, positions, (
            m.start() for m in re.finditer("GEOMETRY OPTIMIZATION CYCLE", text)))
    if not frames:
        frames = _neb_frames_from_text(text)
    return frames


def _mark_cycle_frames(frames, positions, cycles) -> None:
    """Use the first geometry printed in each cycle, including repeated cycle numbers."""
    starts = iter(cycles)
    next_start = next(starts, None)
    cycle = 0
    for frame, pos in zip(frames, positions):
        first_in_cycle = False
        while next_start is not None and next_start < pos:
            cycle += 1
            next_start = next(starts, None)
            first_in_cycle = True
        if first_in_cycle:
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
    i = text.find("CHEMICAL SHIELDING SUMMARY")
    if i >= 0:
        out: list[dict] = []
        for line in text[i:i + 8000].splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[0].isdigit() and parts[1] in _ELM:
                try:
                    iso = float(parts[2].replace("D", "E"))
                    aniso = float(parts[3].replace("D", "E"))
                except ValueError:
                    continue
                out.append({"index": int(parts[0]), "element": parts[1],
                            "isotropic": iso, "anisotropy": aniso})
        if out:
            return out
    # ORCA 3.x 兼容：CHEMICAL SHIFTS -> Nucleus 0C : ... Total s1 s2 s3 iso= val（无量纲 × 1e6 = ppm）
    j = text.find("CHEMICAL SHIFTS")
    if j < 0:
        return []
    out3: list[dict] = []
    cur_idx = None
    cur_el = None
    for line in text[j:j + 80_000].splitlines():
        nm = re.match(r"^\s*Nucleus\s+(\d+)\s*([A-Za-z]{1,2})\s*:", line)
        if nm and nm.group(2) in _ELM:
            cur_idx = int(nm.group(1))
            cur_el = nm.group(2)
            continue
        if cur_idx is not None and line.lstrip().startswith("Total"):
            tm = re.search(
                r"Total\s+([-+\d.EeDd]+)\s+([-+\d.EeDd]+)\s+([-+\d.EeDd]+)\s+iso=\s*([-+\d.EeDd]+)",
                line,
            )
            if tm:
                try:
                    s1, s2, s3, iso = (float(tm.group(k).replace("D", "E")) for k in (1, 2, 3, 4))
                    scale = 1e6 if abs(iso) < 0.05 and max(abs(s1), abs(s2), abs(s3)) < 0.05 else 1.0
                    iso_ppm = iso * scale
                    aniso_ppm = (max(s1, s2, s3) - min(s1, s2, s3)) * scale
                    out3.append({
                        "index": cur_idx, "element": cur_el,
                        "isotropic": round(iso_ppm, 4),
                        "anisotropy": round(aniso_ppm, 4),
                    })
                except ValueError:
                    pass
                cur_idx = None
                cur_el = None
    return out3


def _raman_from_text(text: str) -> list[dict]:
    i = text.find("RAMAN SPECTRUM")
    if i < 0:
        return []
    out: list[dict] = []
    end = min(len(text), i + 30_000)
    for marker in ("The first frequency considered", "THERMOCHEMISTRY"):
        k = text.find(marker, i)
        if k != -1:
            end = min(end, k)
    for line in text[i:end].splitlines():
        m = re.match(r"^\s*(\d+):\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)", line)
        if not m:
            continue
        try:
            out.append({"mode": int(m.group(1)),
                        "freq": float(m.group(2).replace("D", "E")),
                        "activity": float(m.group(3).replace("D", "E")),
                        "depolarization": float(m.group(4).replace("D", "E"))})
        except ValueError:
            continue
    return out


def _tddft_state_transitions(text: str, before_pos: int) -> dict[int, str]:
    """提取 ABSORPTION SPECTRUM 之前的 TD-DFT/CIS STATE 主轨道跃迁（如 3a→5a (94.7%)）。

    只在上一个吸收谱标题之后查找，避免多点扫描中把前一几何的跃迁归属到当前谱线。
    """
    start = max(0, before_pos - 160_000)
    prev = text.rfind("ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS", start, max(0, before_pos - 1))
    if prev != -1:
        start = prev + 10
    chunk = text[start:before_pos]
    by_state: dict[int, list[tuple[float, str]]] = {}
    cur_state: int | None = None
    for line in chunk.splitlines():
        ms = re.match(r"^\s*STATE\s+(\d+)\s*:", line)
        if ms:
            cur_state = int(ms.group(1))
            by_state.setdefault(cur_state, [])
            continue
        if cur_state is not None:
            mt = re.match(r"^\s*(\d+[ab]?)\s*->\s*(\d+[ab]?)\s*:\s*([-+\d.]+)", line)
            if mt:
                try:
                    wt = float(mt.group(3))
                except ValueError:
                    continue
                by_state[cur_state].append((wt, f"{mt.group(1)}→{mt.group(2)}"))
            elif not line.strip():
                cur_state = None
    out: dict[int, str] = {}
    for st, items in by_state.items():
        if not items:
            continue
        items.sort(key=lambda pair: -pair[0])
        top = items[0]
        parts = [f"{top[1]} ({top[0] * 100:.1f}%)"]
        if len(items) > 1 and items[1][0] >= 0.10:
            parts.append(f"{items[1][1]} ({items[1][0] * 100:.1f}%)")
        out[st] = ", ".join(parts)
    return out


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


def _uvvis_from_text(text: str) -> list[dict]:
    i = _rfind_plain(text, "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS")
    if i < 0:
        return []
    dom_by_state = _tddft_state_transitions(text, i)
    end = min(len(text), i + 60_000)
    for marker in ("ABSORPTION SPECTRUM VIA TRANSITION VELOCITY",
                   "CD SPECTRUM", "SOC CORRECTED", "Timings"):
        k = text.find(marker, i + 10)
        if k != -1:
            end = min(end, k)
    out: list[dict] = []
    for line in text[i:end].splitlines():
        if "->" in line:
            m = re.match(r"^\s*(\S+)\s*->\s*(\S+)\s+(.+)$", line)
            if not m:
                continue
            nums = re.findall(r"[-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?", m.group(3))
            if len(nums) < 4:
                continue
            try:
                ev, cm, wl, fosc = (float(x.replace("D", "E").replace("d", "e"))
                                    for x in nums[:4])
            except ValueError:
                continue
            trans = f"{m.group(1)} -> {m.group(2)}"
            entry = {"transition": trans, "energy_ev": ev, "energy_cm": cm,
                     "wavelength_nm": wl, "fosc": fosc}
            st = _state_from_transition(trans)
            if st is not None and st in dom_by_state:
                entry["dominant"] = dom_by_state[st]
            out.append(entry)
            continue
        m = re.match(r"^\s*(\d+)\s+([-+\d.]+)\s+([-+\d.]+)\s+(.+)$", line)
        if not m:
            continue
        try:
            cm = float(m.group(2).replace("D", "E"))
            wl = float(m.group(3).replace("D", "E"))
        except ValueError:
            continue
        rest = m.group(4)
        fosc = None
        if "spin forbidden" not in rest:
            fm = re.match(r"\s*([-+\d.]+)", rest)
            if fm:
                fosc = float(fm.group(1).replace("D", "E"))
        trans = f"0 -> {m.group(1)}"
        entry = {"transition": trans,
                 "energy_ev": cm / 8065.544, "energy_cm": cm,
                 "wavelength_nm": wl, "fosc": fosc}
        st = _state_from_transition(trans)
        if st is not None and st in dom_by_state:
            entry["dominant"] = dom_by_state[st]
        out.append(entry)
    return out


def _state_from_transition(transition: str) -> int | None:
    if not transition:
        return None
    rhs = transition.split("->")[-1].strip()
    m = re.match(r"(\d+)", rhs)
    return int(m.group(1)) if m else None


def _ecd_from_text(text: str) -> list[dict]:
    out: list[dict] = []
    i = _rfind_plain(text, "CD SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS")
    trans_fmt = i >= 0
    if i < 0:
        i = _rfind_plain(text, "CD SPECTRUM")
    if i < 0:
        return []
    end = min(len(text), i + 120_000)
    for marker in ("CD SPECTRUM VIA TRANSITION VELOCITY",
                   "Total run time", "ORCA-CIS/TD-DFT FINISHED"):
        k = text.find(marker, i + 1)
        if k != -1:
            end = min(end, k)

    fosc_by_state: dict[int, float] = {}
    for u in _uvvis_from_text(text):
        s = _state_from_transition(u.get("transition", ""))
        if s is not None and u.get("fosc") is not None:
            fosc_by_state.setdefault(s, u["fosc"])

    for line in text[i:end].splitlines():
        if trans_fmt:
            m = re.match(
                r"^\s*(\S+)\s*->\s*(\S+)\s+([-+\d.]+)\s+([-+\d.]+)\s+"
                r"([-+\d.]+)\s+([-+\d.]+)", line)
            if not m:
                continue
            state = _state_from_transition(m.group(2))
            try:
                energy_ev = float(m.group(3).replace("D", "E"))
                wavelength_nm = float(m.group(5).replace("D", "E"))
                rot = float(m.group(6).replace("D", "E"))
            except ValueError:
                continue
        else:
            m = re.match(r"^\s*(\d+)\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)", line)
            if not m:
                continue
            state = int(m.group(1))
            try:
                cm = float(m.group(2).replace("D", "E"))
                wavelength_nm = float(m.group(3).replace("D", "E"))
                rot = float(m.group(4).replace("D", "E"))
            except ValueError:
                continue
            energy_ev = cm / 8065.544
        out.append({"state": state, "energy_ev": energy_ev,
                    "wavelength_nm": wavelength_nm,
                    "fosc": fosc_by_state.get(state) if state is not None else None,
                    "rot_strength": rot})
    return out


def _frequencies_from_text(text: str) -> list[dict]:
    ir_int: dict[int, float] = {}
    ir_pos = text.find("IR SPECTRUM")
    if ir_pos >= 0:
        ir_end = min(len(text), ir_pos + 60_000)
        for marker in ("The first frequency considered", "THERMOCHEMISTRY", "RAMAN SPECTRUM"):
            k = text.find(marker, ir_pos)
            if k != -1:
                ir_end = min(ir_end, k)
        for line in text[ir_pos:ir_end].splitlines():
            m = re.match(r"^\s*(\d+):\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)", line)
            if m:
                try:
                    ir_int[int(m.group(1))] = float(m.group(4).replace("D", "E"))
                except ValueError:
                    pass

    vf_pos = text.find("VIBRATIONAL FREQUENCIES")
    if vf_pos >= 0:
        vf_end = min(len(text), vf_pos + 60_000)
        for marker in ("NORMAL MODES", "IR SPECTRUM"):
            k = text.find(marker, vf_pos)
            if k != -1:
                vf_end = min(vf_end, k)
        raw: list[tuple[int, float]] = []
        for line in text[vf_pos:vf_end].splitlines():
            m = re.match(r"^\s*(\d+):\s+([-+\d.]+)\s+cm\*\*-1", line)
            if m:
                try:
                    raw.append((int(m.group(1)), float(m.group(2).replace("D", "E"))))
                except ValueError:
                    pass
        if raw:
            zeros = [idx for idx, f in raw if abs(f) < 1e-3]
            out: list[dict] = []
            for idx, freq in raw:
                if abs(freq) < 1e-3:
                    pos_in_z = zeros.index(idx)
                    kind = "translation" if pos_in_z < 3 else "rotation"
                else:
                    kind = "vibration"
                out.append({
                    "mode": idx,
                    "freq": freq,
                    "intensity": ir_int.get(idx),
                    "imaginary": freq < -1e-3,
                    "kind": kind,
                })
            return out

    # 兜底：仅有 IR SPECTRUM
    out = []
    if ir_pos >= 0:
        for line in text[ir_pos:ir_pos + 60_000].splitlines():
            m = re.match(r"^\s*(\d+):\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)", line)
            if m:
                f = float(m.group(2).replace("D", "E"))
                out.append({"mode": int(m.group(1)), "freq": f,
                            "intensity": float(m.group(4).replace("D", "E")),
                            "imaginary": f < -1e-3, "kind": "vibration"})
    return out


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
    cur_cols: list[int] = []
    for line in text[i:end].splitlines():
        parts = line.split()
        if not parts:
            continue
        if all(p.isdigit() for p in parts):
            cur_cols = [int(p) for p in parts]
            for c in cur_cols:
                cols_map.setdefault(c, [0.0] * n_dof)
            continue
        if cur_cols and parts[0].isdigit() and len(parts) == len(cur_cols) + 1:
            row_idx = int(parts[0])
            if 0 <= row_idx < n_dof:
                try:
                    vals = [float(x.replace("D", "E")) for x in parts[1:]]
                except ValueError:
                    continue
                for c, v in zip(cur_cols, vals):
                    cols_map[c][row_idx] = v
    out: dict[int, list[list[float]]] = {}
    for mode_idx, vec in cols_map.items():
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
        for line in text[i:i + 20000].splitlines()[1:]:
            m = re.match(r"^\s*(\d+)\s+([A-Za-z]{1,2})\s*:\s*([-+\d.]+)", line)
            if m:
                out[key].append({"index": int(m.group(1)), "element": m.group(2),
                                 "charge": float(m.group(3))})
            elif out[key] and (not line.strip() or line.strip().startswith("Sum of atomic charges")
                               or line.strip().startswith("---")):
                break
    i = text.rfind("MBIS ANALYSIS")
    if i >= 0:
        j = text.find("ATOM     CHARGE    POPULATION     SPIN", i)
        if j >= 0:
            for line in text[j:j + 8000].splitlines()[1:]:
                m = re.match(r"^\s*(\d+)\s+([A-Za-z]{1,2})\s+([-+\d.]+)"
                             r"\s+([-+\d.]+)\s+([-+\d.]+)", line)
                if m:
                    out["mbis"].append({"index": int(m.group(1)),
                                        "element": m.group(2),
                                        "charge": float(m.group(3)),
                                        "population": float(m.group(4)),
                                        "spin": float(m.group(5))})
                elif out["mbis"] and not line.strip():
                    break
    out["hirshfeld"] = parse_hirshfeld(text)
    return out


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
    i = text.find("STATIC POLARIZABILITY TENSOR")
    if i < 0:
        i = text.find("THE POLARIZABILITY TENSOR")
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
    i = text.find("MAGNETIZABILITY")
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
    i = text.find("ELECTRIC AND MAGNETIC HYPERFINE STRUCTURE")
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
    i = text.find("ELECTRONIC G-MATRIX")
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
    i = text.find("Summary of Natural Population Analysis")
    if i >= 0:
        for line in text[i:i + 200_000].splitlines():
            m = re.match(r"^\s*([A-Za-z]{1,2})\s+(\d+)\s+([-+]?\d+\.\d+)", line)
            if m and m.group(1) in _ELM:
                out["charges"].append({"index": int(m.group(2)),
                                       "element": m.group(1),
                                       "charge": float(m.group(3).replace("D", "E"))})
            if line.strip().startswith("* Total *"):
                break
    j = text.find("SECOND ORDER PERTURBATION THEORY ANALYSIS OF FOCK MATRIX IN NBO BASIS")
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


def _parse_geometry_block(block: str, bohr: bool) -> list[dict]:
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
    while True:
        pos = mm.find(needle, start)
        if pos == -1:
            return positions
        positions.append(pos)
        start = pos + 1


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
        end = (positions[i + 1] if i + 1 < len(positions)
               else min(len(mm), pos + 4 * 1024 * 1024))
        atoms = _parse_geometry_block(mm[pos:end].decode(enc, errors="replace"), bohr)
        if atoms:
            frames.append({"atoms": atoms})
            parsed_positions.append(pos)
    _mark_cycle_frames(frames, parsed_positions,
                       _find_all(mm, "GEOMETRY OPTIMIZATION CYCLE".encode(enc)))
    return frames


def _parse_text(text: str, encoding: str, path: Path,
                progress: Callable[[int, str], None] | None = None) -> dict:
    if progress:
        progress(25, "嗅探 ORCA 版本与基本元信息")
    head = text[:65536]
    major = sniff_version(head)
    mver = re.search(r"Program Version\s+(\S+)", head)
    rule = rule_for(major)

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

    if progress:
        progress(50, "解析几何帧、电荷与光谱数据")
    meta = _meta_from_head(text[:200_000])
    input_echo = _input_echo_from_text(text[:200_000])
    frames = _frames_from_text(text)
    if not atoms and frames:
        # NEB-TS 等无标准 CARTESIAN COORDINATES 块时优先取 SADDLE POINT，否则末帧
        saddle = [f for f in frames if f.get("label") == "SADDLE POINT"]
        atoms = (saddle[-1] if saddle else frames[-1])["atoms"]
    freqs = _frequencies_from_text(text)
    modes = _normal_modes_from_text(text, len(atoms))
    charges = _charges_from_text(text)
    nbo = _nbo_from_text(text)
    if nbo["charges"] and not charges.get("nbo"):
        charges["nbo"] = nbo["charges"]
    mayer = _bond_orders_from_text(text)
    bo_extra = parse_bond_orders_extra(text)
    bond_orders_by_type = {"mayer": mayer, "loewdin": bo_extra["loewdin"], "wiberg": bo_extra["wiberg"]}

    if progress:
        progress(75, "解析热化学、资源与扩展性质")
    memory = _memory_from_text(text)
    res = parse_compute_resources(text)
    xas, xps = parse_xas_xps(text)
    is_md, md_steps, md_frames = parse_md_out(text, path)
    if md_frames and len(md_frames) > len(frames):
        frames = md_frames
    if is_md and final_energy is None and md_steps:
        for st in reversed(md_steps):
            if st.get("e_tot_eh") is not None:
                final_energy = st["e_tot_eh"]
                break
    irc_points = parse_irc_summary(text)

    nmr = _nmr_from_text(text)
    uvvis = _uvvis_from_text(text)
    epr = _epr_from_text(text)

    if not (meta["is_ts"] or meta["is_irc"] or meta["is_scan"] or meta["is_neb"] or is_md):
        if any(f.get("opt_cycle") is not None for f in frames) or _OPT_CYCLE_BODY_RE.search(text):
            meta["is_opt"] = True

    inferred_task = meta["task"]
    if inferred_task == "sp" and meta["is_opt"]:
        inferred_task = "opt"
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
        elif nmr:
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
        "encoding": encoding,
        "orca_version": mver.group(1) if mver else None,
        "orca_major": major,
        "final_energy": final_energy,
        "n_energy_lines": len(energies),
        "converged": "THE OPTIMIZATION HAS CONVERGED" in text or "HURRAY" in text,
        "terminated_normally": "ORCA TERMINATED NORMALLY" in text,
        "n_atoms": len(atoms),
        "geometry": atoms,
        "charge": meta["charge"],
        "multiplicity": meta["multiplicity"],
        "route": meta["route"],
        "input_echo": input_echo,
        "task": "md" if is_md else inferred_task,
        "is_opt": meta["is_opt"],
        "is_ts": meta["is_ts"],
        "is_irc": meta["is_irc"],
        "is_scan": meta["is_scan"],
        "is_neb": meta["is_neb"],
        "is_md": is_md,
        "frames": frames,
        "irc_points": irc_points,
        "md_steps": md_steps,
        "nmr": nmr,
        "nmr_2d": parse_nmr_2d(text),
        "frequencies": freqs,
        "normal_modes": _assemble_normal_modes(freqs, modes, len(atoms)),
        "raman": _raman_from_text(text),
        "uvvis": uvvis,
        "ecd": _ecd_from_text(text),
        "vcd": parse_vcd(text),
        "fluorescence": parse_fluorescence(text),
        "xas": xas,
        "xps": xps,
        "dipole": _dipole_from_text(text),
        "charges": charges,
        "spin_population": [{"index": c["index"], "element": c["element"], "spin": c["spin"]}
                            for c in charges["mbis"]],
        "bond_orders": mayer,
        "bond_orders_by_type": bond_orders_by_type,
        "nbo": nbo,
        "polarizability": _polarizability_from_text(text),
        "magnetizability": _magnetizability_from_text(text),
        "epr": epr,
        "thermochemistry": parse_thermochemistry(text),
        "memory_mb": memory["memory_mb"],
        "memory_modules": memory["memory_modules"],
        "nprocs": res["nprocs"],
        "maxcore_mb": res["maxcore_mb"],
        "timings": res["timings"],
        "detailed_timings": res["detailed_timings"],
        "total_seconds": res["total_seconds"],
        "orbital_energies": parse_orbital_energies(text),
        "jobs": split_jobs(text),
        **parse_states(text),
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
        if progress:
            progress(20, "大文件 mmap 扫描头部与版本")
        head = mm[:W(65536)].decode(enc, errors="replace")
        major = sniff_version(head)
        mver = re.search(r"Program Version\s+(\S+)", head)
        rule = rule_for(major)

        marker = "FINAL SINGLE POINT ENERGY"
        if marker not in rule.energy_re:
            text, _ = _read_text(path)
            return _parse_text(text, report_enc, path, progress)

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
        terminated = mm.find(eb("ORCA TERMINATED NORMALLY")) != -1

        head200 = mm[:W(200_000)].decode(enc, errors="replace")
        meta = _meta_from_head(head200)
        input_echo = _input_echo_from_text(head200)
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
        spin_pop = []
        if mbis != -1:
            charges["mbis"] = _charges_from_text(mm[mbis:mbis + chg_win].decode(search_enc, errors="replace"))["mbis"]
            spin_pop = [{"index": c["index"], "element": c["element"], "spin": c["spin"]} for c in charges["mbis"]]
        hir = mm.rfind(eb("HIRSHFELD ANALYSIS"))
        if hir != -1:
            charges["hirshfeld"] = parse_hirshfeld(mm[hir:hir + cw * max(40_000, chg_win)].decode(search_enc, errors="replace"))

        freqs: list[dict] = []
        vf = mm.rfind(eb("VIBRATIONAL FREQUENCIES"))
        ir = mm.rfind(eb("IR SPECTRUM"))
        starts = [x for x in (vf, ir) if x != -1]
        if starts:
            s0 = min(starts)
            e0 = min(len(mm), max(vf, ir) + cw * max(80_000, n_at * 400))
            freqs = _frequencies_from_text(mm[s0:e0].decode(search_enc, errors="replace"))

        normal_modes = []
        nm = mm.rfind(eb("NORMAL MODES"))
        if nm != -1:
            e0 = mm.find(eb("IR SPECTRUM"), nm)
            if e0 == -1 or e0 > nm + 50_000_000:
                e0 = min(len(mm), nm + W(50_000_000))
            m_dict = _normal_modes_from_text(mm[nm:e0].decode(search_enc, errors="replace"), n_at)
            normal_modes = _assemble_normal_modes(freqs, m_dict, n_at)

        nmr = []
        p = mm.rfind(eb("CHEMICAL SHIELDING SUMMARY"))
        if p != -1:
            nmr = _nmr_from_text(mm[p:p + cw * max(16_000, n_at * 180)].decode(search_enc, errors="replace"))
        if not nmr:
            p = mm.rfind(eb("CHEMICAL SHIFTS"))
            if p != -1:
                nmr = _nmr_from_text(mm[p:p + cw * max(80_000, n_at * 400)].decode(search_enc, errors="replace"))
        nmr_2d = []
        p = mm.rfind(eb("SUMMARY OF ISOTROPIC COUPLING CONSTANTS"))
        if p == -1:
            p = mm.rfind(eb("NMR SPIN-SPIN COUPLING CONSTANTS"))
        if p != -1:
            nmr_2d = parse_nmr_2d(mm[p:p + W(80_000)].decode(search_enc, errors="replace"))
        raman = []
        p = mm.rfind(eb("RAMAN SPECTRUM"))
        if p != -1:
            raman = _raman_from_text(mm[p:p + W(40_000)].decode(search_enc, errors="replace"))
        uvvis = []
        p_abs = _rfind_plain_mm(mm, eb("ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"), eb("CORRECTED"), search_enc)
        if p_abs != -1:
            uv_start = max(0, p_abs - W(160_000))
            uvvis = _uvvis_from_text(mm[uv_start:p_abs + W(80_000)].decode(search_enc, errors="replace"))
        ecd = []
        cd = _rfind_plain_mm(mm, eb("CD SPECTRUM"), eb("CORRECTED"), search_enc)
        if cd != -1:
            s0 = p_abs if (p_abs != -1 and p_abs < cd and cd - p_abs < 500_000) else cd
            ecd = _ecd_from_text(mm[s0:min(len(mm), cd + W(120_000))].decode(search_enc, errors="replace"))
        vcd = []
        p = mm.rfind(eb("VCD SPECTRUM"))
        if p != -1:
            vcd = parse_vcd(mm[p:p + W(40_000)].decode(search_enc, errors="replace"))
        fluor = []
        p = mm.rfind(eb("FLUORESCENCE SPECTRUM"))
        if p != -1:
            fluor = parse_fluorescence(mm[p:p + W(60_000)].decode(search_enc, errors="replace"))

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

        # 大文件 AIMD 识别与轨迹/热力学步提取
        is_md = False
        md_steps: list[dict] = []
        head_u = head200.upper()
        md_loop_pos = mm.find(eb("Starting MD loop for"))
        md_step_hits = (
            _find_all(mm, eb("AB INITIO MOLECULAR DYNAMICS STEP"))
            if ("AB INITIO MOLECULAR DYNAMICS" in head_u or "ORCA MOLECULAR DYNAMICS" in head_u or "%MD" in head_u[:100_000])
            else []
        )
        if (
            "AB INITIO MOLECULAR DYNAMICS" in head_u
            or "ORCA MOLECULAR DYNAMICS" in head_u
            or "%MD" in head_u[:100_000]
            or md_loop_pos != -1
        ):
            md_chunks = [head200[:120_000]]
            if md_loop_pos != -1:
                md_chunks.append(mm[md_loop_pos:min(len(mm), md_loop_pos + W(2_000_000))].decode(search_enc, errors="replace"))
            elif md_step_hits:
                for pos_s in md_step_hits[:5000]:
                    md_chunks.append(mm[pos_s:min(len(mm), pos_s + W(1200))].decode(search_enc, errors="replace"))
            is_md, md_steps, md_frames = parse_md_out("\n".join(md_chunks), path)
            if md_frames and len(md_frames) > len(frames):
                frames = md_frames
            if is_md and final_energy is None and md_steps:
                for st_m in reversed(md_steps):
                    if st_m.get("e_tot_eh") is not None:
                        final_energy = st_m["e_tot_eh"]
                        break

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

        if progress:
            progress(80, "解析内存与热化学")
        memory = _memory_from_mmap(mm, search_enc)
        thermo = parse_thermochemistry_mmap(mm, search_enc)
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
                mm[p_mo:min(len(mm), p_mo + W(300_000))].decode(search_enc, errors="replace")
            )

        states, jobs = _states_from_mmap(mm, enc, search_enc, cw)

        if not (meta["is_ts"] or meta["is_irc"] or meta["is_scan"] or meta["is_neb"] or is_md):
            if any(f.get("opt_cycle") is not None for f in frames) or mm.find(eb("GEOMETRY OPTIMIZATION CYCLE ")) != -1:
                meta["is_opt"] = True

        inferred_task = meta["task"]
        if inferred_task == "sp" and meta["is_opt"]:
            inferred_task = "opt"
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
            elif nmr:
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
        "task": "md" if is_md else inferred_task,
        "is_opt": meta["is_opt"],
        "is_ts": meta["is_ts"],
        "is_irc": meta["is_irc"],
        "is_scan": meta["is_scan"],
        "is_neb": meta["is_neb"],
        "is_md": is_md,
        "frames": frames,
        "irc_points": irc_pts,
        "md_steps": md_steps,
        "nmr": nmr,
        "nmr_2d": nmr_2d,
        "frequencies": freqs,
        "normal_modes": normal_modes,
        "raman": raman,
        "uvvis": uvvis,
        "ecd": ecd,
        "vcd": vcd,
        "fluorescence": fluor,
        "xas": xas,
        "xps": xps,
        "dipole": dipole,
        "charges": charges,
        "spin_population": spin_pop,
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
        parts.append(dec(ls - 4000 * cw, ls))
        parts.append(dec(ls, p + 400_000 * cw))
    for mk, win in (("NEVPT2 Results", 200_000), ("NEVPT2 RESULTS", 200_000),
                    ("PHOSPHORESCENCE", 200_000)):
        p = mm.rfind(eb(mk)) if "PHOSP" not in mk else mm.find(eb(mk))
        if p != -1:
            parts.append(dec(p, p + win * cw))
    # SOC：先定位电偶极吸收谱的完整标题（速度规范表共享前缀，不能用前缀 rfind）
    p = mm.rfind(eb("SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS"))
    if p == -1:
        p = mm.rfind(eb("SPIN ORBIT CORRECTED ABSORPTION SPECTRUM"))
    if p != -1:
        parts.append(dec(p, p + 80_000 * cw))
    states = parse_states("\n".join(parts)) if parts else parse_states("")

    jobs: list[dict] = []
    marks = []
    for pos in _find_all(mm, eb("JOB NUMBER")):
        w0 = max(0, pos - 80 * cw)
        m = JOB_MARKER_RE.search(dec(w0, pos + 80 * cw))
        if m:
            marks.append((w0 + m.start() * cw, int(m.group(1))))   # 与 split_jobs 一致：从分隔线首个 $ 起算
    if marks:
        from .orca_states import JOB_FLAGS
        e_pos = _find_all(mm, eb("FINAL SINGLE POINT ENERGY"))
        bounds = [(0, 1)] + marks
        for k, (start, num) in enumerate(bounds):
            end = bounds[k + 1][0] if k + 1 < len(bounds) else len(mm)
            inside = [q for q in e_pos if start <= q < end]
            fe = None
            if inside:
                mm_e = re.search(r"FINAL SINGLE POINT ENERGY\s+([-+]?\d+\.\d+)", dec(inside[-1], inside[-1] + 120 * cw))
                fe = float(mm_e.group(1)) if mm_e else None
            flags = [key for key, pat in JOB_FLAGS if mm.find(eb(pat), start, end) != -1]
            jobs.append({"job": num, "offset": start // cw, "length": (end - start) // cw,
                         "final_energy": fe, "n_energies": len(inside), "contains": flags})
    return states, jobs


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
        head = mm[:min(len(mm), W(65536))].decode(enc, errors="replace")
        major = sniff_version(head)
        mver = re.search(r"Program Version\s+(\S+)", head)
        rule = rule_for(major)
        meta = _meta_from_head(head)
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
        "_quick_preview": True,
    }


def parse_orca_out(path: str | Path, *,
                   progress: Callable[[int, str], None] | None = None) -> dict:
    p = Path(path)
    if p.stat().st_size > 5 * 1024 * 1024:
        return _parse_large(p, progress=progress)
    if progress:
        progress(10, "读取 ORCA 输出文件")
    text, encoding = _read_text(p)
    return _parse_text(text, encoding, p, progress=progress)
