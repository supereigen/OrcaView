# -*- coding: utf-8 -*-
"""parsing.orca_extras —— ORCA 扩展物理量解析。

涵盖：
- Hirshfeld 电荷（HIRSHFELD ANALYSIS）
- 多种键级（Wiberg/NBO、Löwdin 键级）
- 计算资源与执行详情（nprocs / MaxCore / 各模块耗时 / 总耗时）
- VCD / 荧光 (ESD) / XAS / XPS / 2D NMR (J 耦合)
- IRC 路径汇总（IRC PATH SUMMARY）
- 分子动力学（ORCA AIMD 步能量/温度/时间 + 伴随多帧 .xyz）
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from core.elements import ELEMENTS

_NUM = r"[-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?"


def _f(s: str) -> float:
    return float(s.replace("D", "E").replace("d", "e"))


# ---------------------------------------------------------------- Hirshfeld 电荷

def parse_hirshfeld(text: str) -> list[dict]:
    """解析 HIRSHFELD ANALYSIS 原子电荷与自旋。"""
    i = text.rfind("HIRSHFELD ANALYSIS")
    if i < 0:
        return []
    out: list[dict] = []
    from io import StringIO

    stream = StringIO(text)
    stream.seek(i)
    for offset, line in enumerate(stream):
        if offset > 40 and not out:
            break
        m = re.match(
            rf"^\s*(\d+)\s+([A-Za-z]{{1,2}})\s+({_NUM})\s+({_NUM})\s*$",
            line,
        )
        if m and m.group(2).capitalize() in ELEMENTS:
            out.append({
                "index": int(m.group(1)),
                "element": m.group(2).capitalize(),
                "charge": _f(m.group(3)), "decimals":len(m[3].partition(".")[2]),
                "spin": _f(m.group(4)),
            })
        elif out:
            if line.strip().upper().startswith("TOTAL"):
                values = re.findall(_NUM, line)
                if values and abs(sum(r["charge"] for r in out) - _f(values[0])) > max(
                    0.002, len(out) * 1.0e-5
                ):
                    return []
            break
    if any(v["index"]!=i for i,v in enumerate(out)):
        return []
    return out


# ---------------------------------------------------------------- 多种键级（Wiberg / Löwdin）

def parse_bond_orders_extra(text: str) -> dict[str, list[dict]]:
    """提取 Löwdin 与 Wiberg/NBO 键级表。"""
    res: dict[str, list[dict]] = {"loewdin": [], "wiberg": []}

    # Löwdin bond orders（格式类似 B( 0-O , 1-H ) : 0.92）
    i = text.rfind("LOEWDIN BOND ORDERS")
    if i < 0:
        i = text.rfind("Loewdin bond orders")
    if i >= 0:
        for line in text[i:].splitlines()[1:]:
            if re.search(r"(?i)MAYER|WIBERG|BOND ORDERS|ANALYSIS|SPECTRUM",line) or (res["loewdin"] and "B(" not in line):
                break
            for m in re.finditer(
                r"B\(\s*(\d+)-[A-Za-z]{1,2}\s*,\s*(\d+)-[A-Za-z]{1,2}\s*\)\s*:\s*" + f"({_NUM})",
                line,
            ):
                res["loewdin"].append({
                    "i": int(m.group(1)), "j": int(m.group(2)),
                    "order": _f(m.group(3)),
                })

    # Wiberg bond index matrix in the NAO basis（NBO 输出）
    w = text.rfind("Wiberg bond index matrix in the NAO basis")
    if w >= 0:
        seg = text[w:w + 60_000]
        end = seg.find("Wiberg bond index, Totals by atom")
        if end > 0:
            seg = seg[:end]
        cols: list[int] = []
        seen: set[tuple[int, int]] = set()
        for line in seg.splitlines():
            if line.strip().startswith("Atom"):
                cols = [int(x) - 1 for x in re.findall(r"\b(\d+)\b", line)]
                continue
            m = re.match(r"^\s*(\d+)\.\s*([A-Za-z]{1,2})\s+(.+)$", line)
            if m and cols:
                row_idx = int(m.group(1)) - 1
                vals = re.findall(_NUM, m.group(3))
                for c_idx, v in zip(cols, vals):
                    if c_idx > row_idx:
                        ov = _f(v)
                        if ov >= 0.05 and (row_idx, c_idx) not in seen:
                            seen.add((row_idx, c_idx))
                            res["wiberg"].append({"i": row_idx, "j": c_idx, "order": ov})
    return res


# ---------------------------------------------------------------- 计算资源与耗时

def parse_compute_resources(text: str) -> dict:
    """提取分配核数 nprocs、MaxCore (MB)、各模块耗时、详细分步耗时与总墙钟时间。"""
    from core.orca_syntax import uncomment
    head = uncomment(text[:120_000])
    nprocs = None
    m = re.search(r"PAL\s+running\s+on\s+(\d+)\s+processors", head, re.I)
    if not m:
        m = re.search(r"Number\s+of\s+procs\s*\.{2,}\s*(\d+)", head, re.I)
    if not m:
        m = re.search(r"nprocs\s+(\d+)", head, re.I)
    if not m:
        m = re.search(r"!\s*[^\r\n]*\bPAL(\d+)\b", head, re.I)
    if m:
        nprocs = int(m.group(1))

    maxcore = None
    mc = re.search(r"%maxcore\s+(\d+)", head, re.I)
    if not mc:
        mc = re.search(r"MaxCore(?:\s+memory)?\s*(?:\.+|:)\s*(\d+)\s*MB", head, re.I)
    if mc:
        maxcore = float(mc.group(1))

    # 1. 各主模块耗时（Timings for individual modules），过滤掉汇总行 Sum of individual times
    timings: list[dict] = []
    sum_modules_sec: float | None = None
    tpos = text.rfind("Timings for individual modules")
    if tpos >= 0:
        for line in text[tpos:tpos + 12_000].splitlines():
            tm = re.match(r"^\s*(.+?)\s*\.{2,}\s*([\d.]+)\s*sec", line)
            if tm:
                mod = tm.group(1).strip()
                sec = float(tm.group(2))
                if mod.lower().startswith("sum of individual"):
                    sum_modules_sec = sec
                    continue
                pm = re.search(r"([\d.]+)\s*%", line[tm.end():])
                entry = {"module": mod, "seconds": sec}
                if pm:
                    entry["percent"] = float(pm.group(1))
                timings.append(entry)

    # 2. 详细分步耗时（SCF 循环统计、梯度步统计、最后一次 SCF/Freq 内部子耗时拆解）
    detailed_timings: list[dict] = []
    scf_cycle_secs: list[float] = []
    for sm in re.finditer(
        r"Total\s+SCF\s+time:\s*(\d+)\s*days\s*(\d+)\s*hours\s*(\d+)\s*min\s*([\d.]+)\s*sec",
        text, re.I,
    ):
        scf_cycle_secs.append(
            int(sm.group(1)) * 86400 + int(sm.group(2)) * 3600
            + int(sm.group(3)) * 60 + float(sm.group(4))
        )
    if scf_cycle_secs:
        tot_s = sum(scf_cycle_secs)
        avg_s = tot_s / len(scf_cycle_secs)
        detailed_timings.append({
            "module": f"SCF 单步累计（共 {len(scf_cycle_secs)} 次，均 {avg_s:.1f} s / 最长 {max(scf_cycle_secs):.1f} s）",
            "seconds": tot_s,
            "category": "scf",
        })

    grad_secs = [
        float(gm.group(1))
        for gm in re.finditer(r"Total\s+SCF\s+gradient\s+time\s*\.{2,}\s*([\d.]+)\s*sec", text, re.I)
    ]
    if grad_secs:
        tot_g = sum(grad_secs)
        detailed_timings.append({
            "module": f"SCF 梯度累计（共 {len(grad_secs)} 次，均 {tot_g / len(grad_secs):.1f} s）",
            "seconds": tot_g,
            "category": "opt",
        })

    # 提取最后一段 TIMINGS 子块（如 Fock matrix / XC / Diagonalization / COSX / CP-SCF）
    sub_pos = text.rfind("Total time")
    if sub_pos > 0:
        # 向前定位该 TIMINGS 子块起始
        block_start = max(0, sub_pos - 400)
        block = text[block_start:sub_pos + 3500]
        seen_sub: set[str] = set()
        for line in block.splitlines():
            sm = re.match(r"^\s*([A-Za-z][A-Za-z0-9 /\-\(\)_]+?)\s*\.{2,}\s*([\d.]+)\s*sec", line)
            if not sm:
                continue
            name = sm.group(1).strip()
            low = name.lower()
            if low.startswith(("sum of individual", "total time", "total evaluation")):
                continue
            if name in seen_sub:
                continue
            seen_sub.add(name)
            detailed_timings.append({"module": name, "seconds": float(sm.group(2)), "category": "detail"})

    # 3. 总运行墙钟时间
    total_seconds = None
    tr = re.search(
        r"TOTAL RUN TIME:\s*(\d+)\s*days\s*(\d+)\s*hours\s*(\d+)\s*minutes\s*"
        r"(\d+)\s*seconds\s*(\d+)\s*msec",
        text[-8000:],
    )
    if tr:
        d, h, mn, s, ms = (int(tr.group(k)) for k in range(1, 6))
        total_seconds = d * 86400 + h * 3600 + mn * 60 + s + ms / 1000.0
    elif sum_modules_sec is not None:
        total_seconds = sum_modules_sec
    elif timings:
        total_seconds = sum(t["seconds"] for t in timings)

    return {
        "nprocs": nprocs,
        "maxcore_mb": maxcore,
        "timings": timings,
        "detailed_timings": detailed_timings,
        "total_seconds": total_seconds,
    }


def parse_orbital_energies(text: str) -> list[dict]:
    """解析 ORCA 输出中最后一段 ORBITAL ENERGIES（兼容闭壳层与开壳层 SPIN UP/DOWN）。"""
    pos = text.rfind("ORBITAL ENERGIES")
    if pos < 0:
        return []
    seg = text[pos:]
    orbitals: list[dict] = []
    resolved = False
    spin = "Alpha"
    started = False
    for match in re.finditer(r"[^\n]+", seg):
        line = match.group()
        s = line.strip()
        if not s:
            continue
        up = s.upper()
        if "SPIN UP ORBITALS" in up:
            resolved = True
            spin = "Alpha"
            continue
        if "SPIN DOWN ORBITALS" in up:
            resolved = True
            spin = "Beta"
            continue
        if up.startswith("NO") and "OCC" in up:
            started = True
            continue
        if s.startswith("---") or s.startswith("*"):
            if started and orbitals and s.startswith("*"):
                break
            continue
        m = re.match(rf"^\s*(\d+)\s+({_NUM})\s+({_NUM})\s+({_NUM})", line)
        if m:
            started = True
            orbitals.append({
                "index": int(m.group(1)),
                "occ": _f(m.group(2)),
                "energy_eh": _f(m.group(3)),
                "energy_ev": _f(m.group(4)),
                "spin": spin, "spin_resolved": resolved,
            })
        elif started and orbitals and not s.startswith("MOLECULAR"):
            break
    return orbitals


# ---------------------------------------------------------------- VCD / 荧光 / XAS / XPS / 2D NMR

def parse_vcd(text: str) -> list[dict]:
    """解析 VCD 振动圆二色谱（兼容 ORCA 6 `VCD SPECTRUM CALCULATION` 与旧版带冒号格式）。"""
    i = text.find("VCD SPECTRUM CALCULATION")
    if i < 0:
        i = text.find("VCD SPECTRUM")
    if i < 0:
        return []
    out: list[dict] = []
    seg = text[i:i + 40_000]
    for marker in ("Maximum memory used", "SUGGESTED CITATIONS", "Timings for individual"):
        k = seg.find(marker)
        if k > 0:
            seg = seg[:k]
    for line in seg.splitlines():
        m = re.match(rf"^\s*(\d+):?\s+({_NUM})\s+({_NUM})\s*$", line)
        if m:
            out.append({
                "mode": int(m.group(1)),
                "freq": _f(m.group(2)),
                "rot_strength": _f(m.group(3)),
            })
        elif out and not line.strip():
            break
    return out


def parse_fluorescence(text: str) -> list[dict]:
    from .spectral_tables import emission
    return emission(text,"FLUORESCENCE")


def parse_xas_xps(text: str) -> tuple[list[dict], list[dict]]:
    """解析 XAS（核心激发吸收，能量 ≥ 50 eV 或 ORBWIN 核心窗口）与 XPS（结合能）。"""
    xas: list[dict] = []

    # 仅看输入区与标题，避免把 ORCA 首页作者致谢里的 "ROCIS" 误判为 XAS
    head_inp = text[:60_000].upper()
    has_core_win = ("ORBWIN" in head_inp) or ("X-RAY ABSORPTION" in text.upper())
    i = text.find("COMBINED ELECTRIC DIPOLE + MAGNETIC DIPOLE + ELECTRIC QUADRUPOLE SPECTRUM")
    if i < 0:
        i = text.find("ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS")
    if i >= 0:
        end = min(len(text), i + 60_000)
        for marker in ("ABSORPTION SPECTRUM VIA TRANSITION VELOCITY", "CD SPECTRUM",
                       "SOC CORRECTED", "Maximum memory used", "Timings"):
            k = text.find(marker, i + 10)
            if k != -1:
                end = min(end, k)
        for line in text[i:end].splitlines():
            if "->" in line:
                m = re.match(r"^\s*(\S+)\s*->\s*(\S+)\s+(.+)$", line)
                if not m:
                    continue
                nums = re.findall(_NUM, m.group(3))
                if len(nums) >= 4:
                    ev = _f(nums[0])
                    if ev >= 50.0 or (has_core_win and ev >= 20.0):
                        xas.append({
                            "transition": f"{m.group(1)} -> {m.group(2)}",
                            "energy_ev": ev,
                            "fosc": _f(nums[3]),
                        })

    from .spectral_tables import core_photoemission
    return xas, core_photoemission(text)


def parse_nmr_2d(text: str) -> list[dict]:
    """Signed total isotropic couplings from all matrix blocks or pair tensors."""
    from core.nmr_records import read_nmr
    return read_nmr(text)[1]


# ---------------------------------------------------------------- IRC 汇总

def parse_irc_summary(text: str) -> list[dict]:
    """解析 IRC PATH SUMMARY 逐点能量并标记 TS 点。"""
    i = text.rfind("IRC PATH SUMMARY")
    if i < 0:
        return []
    out: list[dict] = []
    for line in text[i:i + 40_000].splitlines():
        m = re.match(rf"^\s*(\d+)\s+({_NUM})\s+({_NUM})(.*)$", line)
        if m:
            tail = m.group(4)
            out.append({
                "step": int(m.group(1)),
                "energy_eh": _f(m.group(2)),
                "delta_e": _f(m.group(3)),
                "is_ts": "<= TS" in tail or "TS" in tail.upper(),
            })
    return out


# ---------------------------------------------------------------- MD（ORCA AIMD）

def _md_names(src,header):
    names = re.findall(
        r'(?im)(?:dump\s+position\b[^\n]*?filename|dump:\s+will write position\b[^\n]*?\bto)\s*(?:=|:)?\s*["\x27]?([^"\x27\r\n]+?\.xyz)\b',
        header,
    )
    names.extend(src.stem + suffix for suffix in ("-postrj-all.xyz", "_trj.xyz", "_md.xyz"))
    return list(dict.fromkeys(names))


def md_dependencies(path,names):
    """All higher-priority candidates matter even when missing."""
    src=Path(path)
    parent=src.resolve().parent
    result={}
    for name in names:
        candidate=(parent/name).resolve()
        if not candidate.is_relative_to(parent):
            continue
        try:
            st=candidate.stat()
            result[name]=[st.st_size,st.st_mtime_ns,st.st_ino,st.st_ctime_ns]
        except OSError:
            result[name]=None
    return result


def _trajectory(path, header, elements=(), provenance=None):
    if path is None:
        return []
    from .formats import parse_xyz_frames
    src=Path(path)
    parent=src.resolve().parent
    for name in _md_names(src,header):
        candidate = (parent / name).resolve()
        if not candidate.is_relative_to(parent) or not candidate.is_file():
            continue
        frames = parse_xyz_frames(candidate)
        if not frames:
            continue
        expected = elements or [a["symbol"] for a in frames[0]["atoms"]]
        if all([a["symbol"] for a in f["atoms"]] == expected for f in frames):
            if provenance is not None:
                provenance["md_trajectory"]=name
            return frames
    return []


def _md_stats(source_path, parser, job):
    """A sidecar may supply energies only when its schema and units are identifiable."""
    source = Path(source_path)
    path = source.with_name(source.stem + "-md-ener.csv")
    if not path.is_file():
        return
    with path.open(encoding="utf-8-sig", errors="replace") as data:
        parser.in_table = True
        for line in data:
            if ";" not in line:
                continue
            values = line.strip().lstrip("# ").replace(";", "|")
            if not parser.headers and "STEP" not in values.upper():
                continue
            parser.feed(values, values.upper(), job)


def _md_lines(source, encoding):
    if not encoding:
        yield from source.splitlines()
        return
    import codecs
    from core.cancellation import parsing_checkpoint

    decode = codecs.getincrementaldecoder(encoding)(errors="replace")
    tail = ""
    for i in range(0, len(source), 262144):
        parsing_checkpoint()
        data = tail + decode.decode(source[i : i + 262144])
        rows = data.split("\n")
        tail = rows.pop()
        for row in rows:
            yield row.rstrip("\r")
    tail += decode.decode(b"", final=True)
    if tail:
        yield tail.rstrip("\r")


def parse_md_out(text, source_path=None, *, encoding=None, elements=(), job=1, provenance=None):
    """One decoder for the live monitor and plain/mapped result readers."""
    from core.dynamics import Dynamics, frame_links
    from core.cancellation import parsing_checkpoint

    if encoding:
        header = text[:240_000].decode(encoding, errors="replace")
    else:
        header = text[:120_000]
    explicit = bool(
        re.search(
            r"(?im)(?:AB INITIO|ORCA)\s+MOLECULAR DYNAMICS|^[ \t]*(?:\|[ \t]*\d+>[ \t]*)?%MD\b|STARTING MD LOOP|\bMD\s+STEP\s+\d+|!\s*[^\n]*\bMD\b",
            header,
        )
    )
    if not explicit:
        # Some ORCA versions print long basis lists before the first MD banner.
        markers = (
            "Starting MD loop for",
            "AB INITIO MOLECULAR DYNAMICS STEP",
            "ORCA MOLECULAR DYNAMICS",
            "MD STEP ",
        )
        if not any(text.find(m.encode(encoding) if encoding else m) >= 0 for m in markers):
            return False, [], []
    if provenance is not None and source_path:
        src=Path(source_path)
        names=_md_names(src,header)+[src.stem+"-md-ener.csv"]
        provenance["md_dependencies"]=md_dependencies(src,names)
    decoder = Dynamics(history=True)
    for i, line in enumerate(_md_lines(text, encoding)):
        if i % 2048 == 0:
            parsing_checkpoint()
        if not line.strip():
            continue
        if re.match(r"^\s*\|\s*\d+>", line):
            continue
        decoder.feed(line, line.upper(), job)
    if not decoder.rows and not decoder.history and source_path is not None:
        _md_stats(source_path, decoder, job)
    records = decoder.history + decoder.rows
    steps = []
    for row in records:
        steps.append(
            dict(
                step=row["step"],
                time_fs=row["time_fs"],
                time_source=row["time_source"],
                temperature_k=row["temp_k"],
                e_kin_eh=row["e_kin"],
                e_pot_eh=row["e_pot"],
                e_tot_eh=row["e_tot"],
                job=job,
                segment=row["segment"],
                raw=row["raw"],
            )
        )
    frames = _trajectory(source_path, header, elements, provenance)
    for i, k in frame_links(steps, frames).items():
        steps[i]["frame_index"] = k
        frames[k].update(
            md_step=steps[i]["step"], time_fs=steps[i]["time_fs"], segment=steps[i]["segment"], energy=steps[i]["e_tot_eh"]
        )
    if provenance is not None and frames:
        provenance["selected_frame"]=next((r["frame_index"] for r in reversed(steps) if "frame_index" in r),len(frames)-1)
    return True,steps,frames
