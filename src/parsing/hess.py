# -*- coding: utf-8 -*-
"""parsing.hess —— ORCA 解析 Hessian 文件（.hess）解析。

.hess 由频率计算生成（``$orca_hessian_file`` 开头），以 ``$关键字`` 分节：
``$act_energy``（能量）、``$atoms``（元素 质量 x y z，单位 Bohr）、``$vibrational_frequencies``、
``$normal_modes``（与输出文件 NORMAL MODES 相同的分块矩阵）、``$ir_spectrum``（ORCA 5+ 为
频率 / 摩尔吸光系数 / 强度 km·mol⁻¹ / T² / TX TY TZ，ORCA 4 无前两列之后的强度列）。

输出与 ORCA 输出文件解析结果同构（geometry / frequencies / normal_modes / final_energy），
可直接驱动振动动画、光谱与热力学重算。
"""
from __future__ import annotations

import re
from pathlib import Path

from core.elements import ELEMENTS
from core.frequencies import classify
from core.textio import read_text

SCHEMA_VERSION = 2   # 与 parsing.orca_out.SCHEMA_VERSION 一致

BOHR_TO_ANGSTROM = 0.529177210903
_NUM = r"[-+]?\d+(?:\.\d*)?(?:[EeDd][-+]?\d+)?"


def _f(s: str) -> float:
    return float(s.replace("D", "E").replace("d", "e"))


def _sections(text: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("$"):
            cur = line[1:].split()[0].lower() if len(line) > 1 else None
            if cur == "orca_hessian_file":
                out.clear()
            if cur == "vibrational_frequencies" and cur in out:
                # Do not pair a repeated frequency report with the old vectors.
                out.pop("normal_modes", None)
                out.pop("ir_spectrum", None)
            if cur:
                out[cur] = []
            continue
        if cur is not None:
            out[cur].append(raw)
    return out


def looks_like_hess(text: str) -> bool:
    return "$orca_hessian_file" in text or ("$hessian" in text and "$atoms" in text)


def _matrix(lines: list[str], n_rows: int) -> dict[int, list[float]]:
    """ORCA 分块矩阵：列号行 + 「行号 值…」数据行，返回 {列号: 长度 n_rows 的列向量}。"""
    cols: dict[int, list[float]] = {}
    cur: list[int] = []
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if all(p.isdigit() for p in parts):
            if len(parts) == 2 and not cols and not cur:
                continue   # 维度行「3N 3N」
            cur = [int(p) for p in parts]
            for c in cur:
                cols.setdefault(c, [0.0] * n_rows)
            continue
        if cur and parts[0].isdigit() and len(parts) == len(cur) + 1:
            r = int(parts[0])
            if 0 <= r < n_rows:
                try:
                    vals = [_f(x) for x in parts[1:]]
                except ValueError:
                    continue
                for c, v in zip(cur, vals):
                    cols[c][r] = v
    return cols


def parse_hess(path: str | Path) -> dict:
    p = Path(path)
    text, encoding = read_text(p)
    if not looks_like_hess(text):
        raise ValueError(f"不是 ORCA Hessian 文件：{p.name}")
    sec = _sections(text)

    atoms: list[dict] = []
    for line in sec.get("atoms", [])[1:]:
        parts = line.split()
        if len(parts) >= 5 and parts[0].capitalize() in ELEMENTS:
            try:
                x, y, z = (_f(v) * BOHR_TO_ANGSTROM for v in parts[2:5])
            except ValueError:
                continue
            atoms.append({"symbol": parts[0].capitalize(), "x": x, "y": y, "z": z,
                          "mass": _f(parts[1])})
    n_atoms = len(atoms)
    n_dof = 3 * n_atoms

    energy = None
    for line in sec.get("act_energy", []):
        m = re.search(_NUM, line)
        if m:
            energy = _f(m.group(0))
            break

    raw_freqs: list[tuple[int, float]] = []
    for line in sec.get("vibrational_frequencies", [])[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[0].isdigit():
            try:
                raw_freqs.append((int(parts[0]), _f(parts[1])))
            except ValueError:
                continue

    ir_int: dict[int, float] = {}
    raw_t2 = {}
    ir_lines = sec.get("ir_spectrum", [])[1:]
    for k, line in enumerate(ir_lines):
        parts = line.split()
        try:
            nums = [_f(x) for x in parts]
        except ValueError:
            continue
        if not nums or k >= len(raw_freqs) or abs(raw_freqs[k][1] - nums[0]) > 0.1:
            continue
        mode = raw_freqs[k][0]
        if len(nums) in (6, 7):
            ir_int[mode] = nums[2]
        elif len(nums) == 5:
            raw_t2[mode]=nums[1]

    zeros = [i for i, f in raw_freqs if abs(f) < 1e-3]
    freqs: list[dict] = []
    for idx, fr in raw_freqs:
        if abs(fr) < 1e-3:
            kind = "translation" if zeros.index(idx) < 3 else "rotation"
        else:
            kind = "vibration"
        freqs.append({"mode": idx, "freq": fr,
                      "intensity": ir_int.get(idx) if kind == "vibration" else None,
                      "ir_t2":raw_t2.get(idx),"kind":kind, **classify(fr)})

    normal_modes: list[dict] = []
    if n_dof:
        cols = _matrix(sec.get("normal_modes", []), n_dof)
        by_idx = {f["mode"]: f for f in freqs}
        for idx in sorted(cols):
            vec = cols[idx]
            f = by_idx.get(idx, {})
            normal_modes.append({
                "mode": idx, "freq": f.get("freq"), "imaginary": f.get("imaginary", False),
                "kind": f.get("kind", "vibration"),
                "vectors": [[vec[3 * a], vec[3 * a + 1], vec[3 * a + 2]] for a in range(n_atoms)],
            })

    multiplicity = None
    for line in sec.get("multiplicity", []):
        m = re.search(r"\d+", line)
        if m:
            multiplicity = int(m.group(0))
            break

    geometry = [{k: a[k] for k in ("symbol", "x", "y", "z")} for a in atoms]
    return {
        "schema_version": SCHEMA_VERSION,
        "source_path": str(p),
        "source_file": p.name,
        "file_kind": "orca_hess",
        "encoding": encoding,
        "orca_version": None,
        "final_energy": energy,
        "n_atoms": n_atoms,
        "geometry": geometry,
        "atomic_masses": [a["mass"] for a in atoms],
        "frames": [{"atoms": geometry}] if geometry else [],
        "task": "freq",
        "terminated_normally": True,
        "frequencies": freqs,
        "normal_modes": normal_modes,
        "multiplicity": multiplicity,
        "thermochemistry": [],
    }
