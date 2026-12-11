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
    i = text.find("HIRSHFELD ANALYSIS")
    if i < 0:
        return []
    out: list[dict] = []
    for line in text[i:i + 40_000].splitlines():
        m = re.match(
            rf"^\s*(\d+)\s+([A-Za-z]{{1,2}})\s+({_NUM})\s+({_NUM})",
            line,
        )
        if m and m.group(2).capitalize() in ELEMENTS:
            out.append({
                "index": int(m.group(1)),
                "element": m.group(2).capitalize(),
                "charge": _f(m.group(3)),
                "spin": _f(m.group(4)),
            })
        elif out and line.strip().startswith("TOTAL"):
            break
    return out


# ---------------------------------------------------------------- 多种键级（Wiberg / Löwdin）

def parse_bond_orders_extra(text: str) -> dict[str, list[dict]]:
    """提取 Löwdin 与 Wiberg/NBO 键级表。"""
    res: dict[str, list[dict]] = {"loewdin": [], "wiberg": []}

    # Löwdin bond orders（格式类似 B( 0-O , 1-H ) : 0.92）
    i = text.find("LOEWDIN BOND ORDERS")
    if i < 0:
        i = text.find("Loewdin bond orders")
    if i >= 0:
        for line in text[i:i + 30_000].splitlines():
            for m in re.finditer(
                r"B\(\s*(\d+)-[A-Za-z]{1,2}\s*,\s*(\d+)-[A-Za-z]{1,2}\s*\)\s*:\s*" + f"({_NUM})",
                line,
            ):
                res["loewdin"].append({
                    "i": int(m.group(1)), "j": int(m.group(2)),
                    "order": _f(m.group(3)),
                })

    # Wiberg bond index matrix in the NAO basis（NBO 输出）
    w = text.find("Wiberg bond index matrix in the NAO basis")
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
    head = text[:120_000]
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
    seg = text[pos:pos + 300_000]
    orbitals: list[dict] = []
    spin = "Alpha"
    started = False
    for line in seg.splitlines()[1:]:
        s = line.strip()
        if not s:
            if started and orbitals and len(orbitals) > 0:
                continue
            continue
        up = s.upper()
        if "SPIN UP ORBITALS" in up:
            spin = "Alpha"
            continue
        if "SPIN DOWN ORBITALS" in up:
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
                "spin": spin,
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
    """解析 ORCA ESD 荧光发射谱（如存在光谱峰表或 0-0 跃迁摘要）。"""
    out: list[dict] = []
    i = text.find("FLUORESCENCE SPECTRUM")
    if i < 0:
        i = text.find("ORCA EXCITED STATE DYNAMICS")
    if i < 0:
        return []
    seg = text[i:i + 60_000]
    for line in seg.splitlines():
        # 兼容 Energy(cm-1/eV) Wavelength(nm) Intensity 格式
        m = re.match(rf"^\s*({_NUM})\s+({_NUM})\s+({_NUM})\s*$", line)
        if m:
            x1, x2, inten = _f(m.group(1)), _f(m.group(2)), _f(m.group(3))
            if inten > 0:
                out.append({"energy_cm": x1, "wavelength_nm": x2, "intensity": inten})
    return out


def parse_xas_xps(text: str) -> tuple[list[dict], list[dict]]:
    """解析 XAS（核心激发吸收，能量 ≥ 50 eV 或 ORBWIN 核心窗口）与 XPS（结合能）。"""
    xas: list[dict] = []
    xps: list[dict] = []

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

    # XPS：Core ionization / binding energy 块或 ΔSCF / Core-IP 表
    for marker in ("XPS SPECTRUM", "CORE IONIZATION ENERGIES", "IONIZATION POTENTIALS"):
        p = text.find(marker)
        if p >= 0:
            for line in text[p:p + 30_000].splitlines():
                m = re.match(rf"^\s*(\S+)\s+({_NUM})\s+({_NUM})", line)
                if m:
                    try:
                        be = _f(m.group(2))
                        inten = _f(m.group(3))
                        if be > 5.0:
                            xps.append({"label": m.group(1), "binding_ev": be, "intensity": inten})
                    except ValueError:
                        continue
            if xps:
                break
    return xas, xps


def parse_nmr_2d(text: str) -> list[dict]:
    """解析 NMR 自旋-自旋耦合常数（兼容 ORCA 6 汇总矩阵与逐对块，用于 2D NMR / COSY 交叉峰展示）。"""
    out: list[dict] = []
    # 1. ORCA 5/6 标准汇总矩阵：SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
    s_pos = text.rfind("SUMMARY OF ISOTROPIC COUPLING CONSTANTS")
    if s_pos >= 0:
        seg = text[s_pos:s_pos + 80_000]
        cols: list[tuple[int, str]] = []
        seen: set[tuple[int, int]] = set()
        for line in seg.splitlines()[1:]:
            s = line.strip()
            if not s or set(s) <= {"-", "="}:
                if out and not s:
                    break
                continue
            if s.startswith("NMR spin-spin") or s.startswith("Maximum memory"):
                break
            # 列头行：如 "0 C        2 H        3 H        4 H        5 H"
            hdr_pairs = re.findall(r"(\d+)\s+([A-Za-z]{1,2})\b", line)
            rm = re.match(r"^\s*(\d+)\s+([A-Za-z]{1,2})\s+([-+\d.].+)$", line)
            if rm and cols:
                ra = int(rm.group(1))
                ea = rm.group(2).capitalize()
                vals = re.findall(_NUM, rm.group(3))
                for (cb, eb), v in zip(cols, vals):
                    if cb > ra and (ra, cb) not in seen:
                        jv = _f(v)
                        if abs(jv) > 1e-6:
                            seen.add((ra, cb))
                            out.append({
                                "atom_a": ra,
                                "element_a": ea,
                                "atom_b": cb,
                                "element_b": eb,
                                "j_hz": jv,
                            })
            elif len(hdr_pairs) >= 2:
                cols = [(int(idx), el.capitalize()) for idx, el in hdr_pairs]
        if out:
            return out

    # 2. 逐对详细块兜底
    i = text.find("NMR SPIN-SPIN COUPLING CONSTANTS")
    if i < 0:
        return []
    seg = text[i:i + 80_000]
    pat = re.compile(
        r"NUCLEUS\s+A\s*=\s*(\d+)\s*([A-Za-z]{1,2}).*?NUCLEUS\s+B\s*=\s*(\d+)\s*([A-Za-z]{1,2})",
        re.S,
    )
    matches = list(pat.finditer(seg))
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(seg)
        sub = seg[m.start():end]
        jm = re.search(rf"Total\s+J\s+coupling.*?iso\s*=\s*({_NUM})", sub, re.I)
        if not jm:
            jm = re.search(rf"Total\s+iso\s*=\s*({_NUM})", sub, re.I)
        if jm:
            out.append({
                "atom_a": int(m.group(1)),
                "element_a": m.group(2).capitalize(),
                "atom_b": int(m.group(3)),
                "element_b": m.group(4).capitalize(),
                "j_hz": _f(jm.group(1)),
            })
    return out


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

def parse_md_out(text: str, source_path: str | Path | None = None) -> tuple[bool, list[dict], list[dict]]:
    """解析 ORCA AIMD 输出中的时间步热力学记录与伴随轨迹文件。

    返回 (is_md, md_steps, md_frames)。
    """
    is_md = (
        "AB INITIO MOLECULAR DYNAMICS" in text.upper()
        or "ORCA MOLECULAR DYNAMICS" in text.upper()
        or "%MD" in text[:100_000].upper()
    )
    if not is_md:
        return False, [], []

    steps: list[dict] = []
    # 兼容两种常见 ORCA MD 块格式
    blocks = list(re.finditer(
        r"(?:AB INITIO MOLECULAR DYNAMICS STEP|MD\s+STEP)\s+(\d+)",
        text, re.I,
    ))
    for k, m in enumerate(blocks):
        end = blocks[k + 1].start() if k + 1 < len(blocks) else min(len(text), m.end() + 4000)
        seg = text[m.start():end]
        step_num = int(m.group(1))
        tm = re.search(rf"(?:Current simulation time|Time)\s*:\s*({_NUM})\s*fs", seg, re.I)
        ep = re.search(rf"Potential Energy.*?:\s*({_NUM})", seg, re.I)
        ek = re.search(rf"Kinetic Energy.*?:\s*({_NUM})", seg, re.I)
        et = re.search(rf"Total Energy.*?:\s*({_NUM})", seg, re.I)
        temp = re.search(rf"(?:System )?Temperature\s*:\s*({_NUM})\s*K", seg, re.I)
        steps.append({
            "step": step_num,
            "time_fs": _f(tm.group(1)) if tm else float(step_num),
            "e_pot_eh": _f(ep.group(1)) if ep else None,
            "e_kin_eh": _f(ek.group(1)) if ek else None,
            "e_tot_eh": _f(et.group(1)) if et else None,
            "temperature_k": _f(temp.group(1)) if temp else None,
        })

    # 2. ORCA 6.x 表格格式：Step | Sim. Time | Iter | t_Ener | t_Grad | Temp | E_Kin | E_Pot | E_Tot ...
    if not steps:
        m_start = re.search(r"Starting MD loop for\s+\d+\s+steps", text)
        if m_start:
            seg = text[m_start.end():m_start.end() + 500_000]
            end_m = seg.find("Finished MD run")
            if end_m > 0:
                seg = seg[:end_m]
            for line in seg.splitlines():
                parts = line.split()
                # Step, Sim.Time, Iter, t_Ener, [t_Grad], Temp, E_Kin, E_Pot, E_Tot, ...
                if len(parts) >= 8 and parts[0].isdigit():
                    try:
                        step_num = int(parts[0])
                        t_fs = float(parts[1])
                        # 第 0 步 t_Grad 列为空，共 8 列；后续步共 10~11 列
                        if len(parts) >= 9:
                            temp_k = float(parts[5])
                            e_kin = float(parts[6])
                            e_pot = float(parts[7])
                            e_tot = float(parts[8])
                        else:
                            temp_k = float(parts[4])
                            e_kin = float(parts[5])
                            e_pot = float(parts[6])
                            e_tot = float(parts[7])
                        steps.append({
                            "step": step_num,
                            "time_fs": t_fs,
                            "e_pot_eh": e_pot,
                            "e_kin_eh": e_kin,
                            "e_tot_eh": e_tot,
                            "temperature_k": temp_k,
                        })
                    except ValueError:
                        continue

    # 3. 伴随 *-md-ener.csv 兜底（ORCA 6.x 自动生成分号分隔能量/温度表）
    if not steps and source_path is not None:
        src = Path(source_path)
        csv_cand = src.with_name(src.stem + "-md-ener.csv")
        if csv_cand.is_file():
            for raw in csv_cand.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = raw.strip()
                if not ln or ln.startswith("#"):
                    continue
                cols = [c.strip() for c in ln.split(";")]
                if len(cols) >= 9 and cols[0].isdigit():
                    try:
                        steps.append({
                            "step": int(cols[0]),
                            "time_fs": float(cols[1]),
                            "temperature_k": float(cols[5]) if cols[5] else None,
                            "e_kin_eh": float(cols[6]) if cols[6] else None,
                            "e_pot_eh": float(cols[7]) if cols[7] else None,
                            "e_tot_eh": float(cols[8]) if cols[8] else None,
                        })
                    except ValueError:
                        continue

    # 查找伴随的轨迹 xyz 文件
    frames: list[dict] = []
    if source_path is not None:
        src = Path(source_path)
        traj_candidates: list[Path] = []
        # 从输出文本里读 dump filename
        for fm in re.finditer(r'(?:filename|written to)\s*:?\s*"?([^\s"\r\n]+\.xyz)"?', text[:120_000], re.I):
            traj_candidates.append(src.parent / fm.group(1))
        traj_candidates.extend([
            src.with_name(src.stem + "-postrj-all.xyz"),
            src.with_name(src.stem + "_trj.xyz"),
            src.with_name(src.stem + "_md.xyz"),
            src.parent / "trajectory.xyz",
            src.parent / "md.xyz",
        ])
        for cand in traj_candidates:
            if cand.is_file():
                from .formats import parse_xyz_frames
                frames = parse_xyz_frames(cand)
                if frames:
                    break
    return True, steps, frames
