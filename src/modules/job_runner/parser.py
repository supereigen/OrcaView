# -*- coding: utf-8 -*-
"""job_runner.parser —— ORCA 4/5/6 实时作业遥测解析器（自包含，无 Qt、无第三方依赖）。

遵循 D-10 模块隔离铁律，不 import 其他功能模块。支持：
- 增量读取与流式 UTF-8/UTF-16 解码（OutMonitor，大文件不整块重解码）；
- 几何优化每轮 5 项收敛指标（Energy change / RMS grad / MAX grad / RMS step / MAX step）
  与容差比值 `|value| / tolerance`、Trust Radius；
- 全版本 ORCA 4/5/6 动态表头 SCF 迭代解析（准确跟踪 DIIS → SOSCF / KDIIS / TRAH
  算法切换，捕获最新一轮活跃 SCF 并保留全历程每轮 SCF 统计与 `<S**2>` 自旋污染）；
- 多任务实时进度（NumFreq 位移、Analytic Freq 虚频、TD-DFT 激发态与吸收谱、
  Relaxed Surface Scan、NEB/NEB-TS、IRC）；
- 阶段流水线（Stage Pipeline）、告警流与致命错误精确定位。
"""
from __future__ import annotations

import codecs
import os
import re

FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"

_OPT_TASK_PAT = (
    r"(?<![-\w])(?:GEO_OPT|(?:GDIIS-)?[CZLH]?OPT|CI-OPT|L-OPT|"
    r"(?:SLOPPY|LOOSE|NORMAL|TIGHT|VERYTIGHT)OPT|RIGIDBODYOPT|FRAGOPT|"
    r"[CZ]?OPT\s*TS|TS)\b"
)

# 任务优先级按「监控主视角」排序
_TASK_PATTERNS = (
    ("irc", r"\bIRC\b"),
    ("neb", r"\b(?:ZOOM-)?NEB(?:-[A-Z]+)?\b"),
    ("scan", r"\bSCAN\b"),
    ("md", r"\bMD\b"),
    ("tddft", r"TD-?DFT|\bCIS\b|\bTDA\b"),
    ("opt", _OPT_TASK_PAT),
    ("freq", r"\b(?:NUMFREQ|ANFREQ|FREQ)\b"),
    ("nmr", r"\bNMR\b"),
    ("sp", r"\bSP\b"),
)

_ROUTE_RE = re.compile(r"\|\s*\d+>\s*!\s*(.+?)(?:\r?\n|$)")
_ENERGY_RE = re.compile(r"FINAL SINGLE POINT ENERGY\s+(" + FLOAT + r")")
_TOTAL_E_RE = re.compile(r"Total Energy\s*:\s*(" + FLOAT + r")\s+Eh")
_MEM_RE = re.compile(
    r"Maximum memory used throughout the entire (\S+?)-calculation:\s*([\d.]+)\s*MB"
)
_RUNTIME_RE = re.compile(r"TOTAL RUN TIME:\s*(.+)")
_MODULE_TIME_RE = re.compile(r"^\s*(.+?)\s*\.\.\.\s*([\d.]+)\s+sec")
_FREQ_RE = re.compile(
    r"^\s*(\d+)\s*:\s*(" + FLOAT + r")\s*cm(?:\*\*|\^)?-?1", re.MULTILINE
)
_STATE_RE = re.compile(
    r"STATE\s+(\d+)\s*:\s*E=\s*(" + FLOAT + r")\s+au\s+(" + FLOAT + r")\s+eV"
)
_ABS_RE = re.compile(
    r"^\s*(\d+)-(\S+)\s*->\s*(\d+)-(\S+)\s+(" + FLOAT + r")\s+(" + FLOAT
    + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")",
    re.MULTILINE,
)
_ABS_LEGACY_RE = re.compile(
    r"^\s*(\d+)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")",
    re.MULTILINE,
)

# 几何优化轮次与收敛表
_OPT_CYCLE_RE = re.compile(r"GEOMETRY OPTIMIZATION CYCLE\s+(\d+)", re.I)
_CONV_ITEM_RE = re.compile(
    r"^\s*(Energy change|RMS gradient|MAX gradient|RMS step|MAX step)\s+"
    r"(" + FLOAT + r")\s+(" + FLOAT + r")\s+(YES|NO)\s*$",
    re.I,
)
_TRUST_RE = re.compile(
    r"(?:Current\s+trust\s+radius|New\s+trust\s+radius|Trust\s+radius)\s*[.=:]+\s*(" + FLOAT + r")",
    re.I,
)

# SCF 行、收敛限与自旋污染
_SCF_ROW_RE = re.compile(r"^\s*(\d+)\s+(" + FLOAT + r")\b")
_SCF_CONV_RE = re.compile(r"SCF CONVERGED AFTER\s+(\d+)\s+CYCLES", re.I)
_S2_EXP_RE = re.compile(r"Expectation value of <S\*\*2>\s*:\s*(" + FLOAT + r")", re.I)
_S2_IDEAL_RE = re.compile(r"Ideal value S\*\(S\+1\)[^:]*:\s*(" + FLOAT + r")", re.I)
_S2_DEV_RE = re.compile(r"^\s*Deviation\s*:\s*(" + FLOAT + r")", re.I | re.M)

_SCF_TOL_PRESETS: dict[str, dict[str, float]] = {
    "SLOPPYSCF": {"tol_e": 1e-4, "tol_max_dp": 1e-3, "tol_rms_dp": 5e-5, "tol_diis": 1e-3, "tol_grad": 1e-3},
    "LOOSESCF": {"tol_e": 1e-5, "tol_max_dp": 1e-4, "tol_rms_dp": 5e-6, "tol_diis": 1e-4, "tol_grad": 3e-4},
    "NORMALSCF": {"tol_e": 1e-6, "tol_max_dp": 1e-5, "tol_rms_dp": 1e-6, "tol_diis": 1e-6, "tol_grad": 5e-5},
    "STRONGSCF": {"tol_e": 3e-7, "tol_max_dp": 3e-6, "tol_rms_dp": 3e-7, "tol_diis": 3e-6, "tol_grad": 3e-5},
    "TIGHTSCF": {"tol_e": 1e-8, "tol_max_dp": 1e-7, "tol_rms_dp": 5e-9, "tol_diis": 5e-7, "tol_grad": 1e-5},
    "VERYTIGHTSCF": {"tol_e": 1e-9, "tol_max_dp": 1e-8, "tol_rms_dp": 1e-9, "tol_diis": 1e-7, "tol_grad": 2e-6},
    "EXTREMESCF": {"tol_e": 1e-11, "tol_max_dp": 1e-10, "tol_rms_dp": 1e-11, "tol_diis": 1e-9, "tol_grad": 2e-7},
}

_SCF_TOL_PRE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tol_e", re.compile(r"^\s*(?:Energy\s+Change\s+TolE|Energy\s+convergence\s+tolerance)\b.*?(" + FLOAT + r")", re.I)),
    ("tol_max_dp", re.compile(r"^\s*Max\.?\s*Density\s+Change\s+TolMaxP\b.*?(" + FLOAT + r")", re.I)),
    ("tol_rms_dp", re.compile(r"^\s*RMS\s+Density\s+Change\s+TolRMSP\b.*?(" + FLOAT + r")", re.I)),
    ("tol_diis", re.compile(r"^\s*DIIS\s+Error\s+TolErr\b.*?(" + FLOAT + r")", re.I)),
    ("tol_grad", re.compile(r"^\s*(?:Orbital\s+Gradient\s+TolG|Converg\.\s+threshold\s+\(grad\.\s*norm\))\b.*?(" + FLOAT + r")", re.I)),
)

_SCF_TOL_POST_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tol_e", re.compile(r"^\s*Last\s+Energy\s+change\b.*?Tolerance\s*:\s*(" + FLOAT + r")", re.I)),
    ("tol_max_dp", re.compile(r"^\s*Last\s+MAX-Density\s+change\b.*?Tolerance\s*:\s*(" + FLOAT + r")", re.I)),
    ("tol_rms_dp", re.compile(r"^\s*Last\s+RMS-Density\s+change\b.*?Tolerance\s*:\s*(" + FLOAT + r")", re.I)),
    ("tol_grad", re.compile(r"^\s*Last\s+Orbital\s+Gradient\b.*?Tolerance\s*:\s*(" + FLOAT + r")", re.I)),
    ("tol_diis", re.compile(r"^\s*Last\s+DIIS\s+Error\b.*?Tolerance\s*:\s*(" + FLOAT + r")", re.I)),
)


def _extract_scf_tol_from_line(line: str, u: str, out_tols: dict[str, float]) -> str | None:
    """从 ORCA SCF 设置头或收敛摘要行提取显式收敛阈值，返回命中的字段名（未命中返回 None）。"""
    if "TOLERANCE" in u and "LAST " in u:
        for key, pat in _SCF_TOL_POST_PATTERNS:
            m = pat.search(line)
            if m:
                v = _num(m.group(1))
                if v is not None and v > 0:
                    out_tols[key] = abs(v)
                    return key
    if any(tok in u for tok in ("TOLE", "TOLMAXP", "TOLRMSP", "TOLERR", "TOLG", "CONVERG")):
        for key, pat in _SCF_TOL_PRE_PATTERNS:
            m = pat.search(line)
            if m:
                v = _num(m.group(1))
                if v is not None and v > 0:
                    out_tols[key] = abs(v)
                    return key
    return None


def resolve_scf_tolerances(
    parsed_tols: dict[str, float] | None,
    route: str | None = None,
    task: str | None = None,
) -> dict[str, float]:
    """合并输出文件显式打印的 SCF 阈值与 ORCA 关键词默认档位，确保各指标阈值完整准确。"""
    ru = (route or "").upper()
    tier = None
    for kw in ("EXTREMESCF", "VERYTIGHTSCF", "TIGHTSCF", "STRONGSCF", "LOOSESCF", "SLOPPYSCF", "NORMALSCF"):
        if re.search(rf"\b{kw}\b", ru):
            tier = kw
            break
    if tier is None and parsed_tols and parsed_tols.get("tol_e"):
        te = float(parsed_tols["tol_e"])
        tier = min(
            _SCF_TOL_PRESETS.keys(),
            key=lambda k: abs(te - _SCF_TOL_PRESETS[k]["tol_e"]) / max(1e-16, _SCF_TOL_PRESETS[k]["tol_e"]),
        )
    if tier is None:
        tier = "TIGHTSCF" if task in ("opt", "freq", "irc", "neb", "scan", "nmr") else "NORMALSCF"
    merged = dict(_SCF_TOL_PRESETS[tier])
    if parsed_tols:
        for k, v in parsed_tols.items():
            if v is not None and float(v) > 0:
                merged[k] = float(v)
    return merged

# 作业元信息
_NPROCS_PAL_RE = re.compile(r"\bPAL(\d+)\b", re.I)
_NPROCS_LINE_RE = re.compile(
    r"(?:Number of processes|parallel processes|nprocs)\s*(?:=|\.+|:)?\s*(\d+)", re.I
)
_NATOMS_RE = re.compile(r"Number of atoms\s*\.+\s*(\d+)", re.I)
_CHARGE_RE = re.compile(r"Total Charge\s+Charge\s*\.+\s*([-+]?\d+)", re.I)
_MULT_RE = re.compile(r"Multiplicity\s+Mult\s*\.+\s*(\d+)", re.I)

# 多任务进度：NumFreq / Scan / NEB / IRC
_NUMFREQ_DISP_RE = re.compile(
    r"(?:Calculating\s+gradient\s+on\s+displaced\s+geometry\s+(\d+)\s*\(\s*of\s*(\d+)\s*\)"
    r"|Displacing\s+(?:atom|coordinate)\s+(\d+)(?:\s*(?:/|of)\s*(\d+))?"
    r"|Displacement\s+(\d+)\s*(?:/|of)\s*(\d+))",
    re.I,
)
_SCAN_STEP_RE = re.compile(r"RELAXED SURFACE SCAN STEP\s+(\d+)", re.I)
_RIGID_SCAN_STEP_RE = re.compile(r"(?:TRAJECTORY\s+STEP|SURFACE\s+SCAN\s+STEP)\s+(\d+)", re.I)
_SCAN_COORD_SPEC_RE = re.compile(
    r"(Bond|Angle|Dihedral|Improper|Coord)\s*\(([^)]*)\)\s*:\s*(" + FLOAT + r")",
    re.I,
)
_SCAN_INPUT_PLAN_RE = re.compile(
    r"\b([BAD]\s+[\d\s]+)=\s*" + FLOAT + r"\s*,\s*" + FLOAT + r"\s*,\s*(\d+)",
    re.I,
)
_SCAN_SURFACE_PAIR_RE = re.compile(r"^\s*(" + FLOAT + r")\s+(" + FLOAT + r")\s*$")
_SCAN_VAL_RE = re.compile(
    r"The Calculated Surface using the 'Actual Energy'|ACTUAL ENERGY\s*:\s*(" + FLOAT + r")",
    re.I,
)
_NEB_ROW_RE = re.compile(
    r"^\s*(\d+)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")",
)
_NEB_ITER_ROW_RE = re.compile(
    r"^\s*(?:LBFGS|BFGS|FIRE|VPO|SD|CG)\s+(\d+)\s+(\d+)\s+(" + FLOAT + r")\s+("
    + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")(?:\s+(" + FLOAT + r")\s+(" + FLOAT + r"))?",
    re.I,
)
_NEB_IMAGE_ROW_RE = re.compile(
    r"^\s*(\d+)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+("
    + FLOAT + r")\s+(" + FLOAT + r")(.*)$",
)
_NEB_IMAGE_NODIST_RE = re.compile(
    r"^\s*(\d+|TS)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+("
    + FLOAT + r")\s+(" + FLOAT + r")(.*)$",
    re.I,
)
_IRC_STEP_RE = re.compile(r"IRC\s+(FORWARD|BACKWARD)\s+STEP\s+(\d+)", re.I)
_IRC_ROW_RE = re.compile(
    r"^\s*(\d+)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+(" + FLOAT + r")(.*)$",
)
_IR_ROW_RE = re.compile(
    r"^\s*(\d+)\s*:\s*(" + FLOAT + r")\s+(" + FLOAT + r")(?:\s+(" + FLOAT + r"))?(?:\s+(" + FLOAT + r"))?",
)

# 告警与致命错误
_ERROR_LINE_RE = re.compile(
    r"(?:ORCA finished by error termination|FATAL ERROR|ABORTING THE RUN|"
    r"INPUT ERROR|UNRECOGNIZED OR DUPLICATED KEYWORD|"
    r"SCF NOT CONVERGED|Error calling|error termination in|"
    r"The optimization did not converge|Cannot open|"
    r"Memory allocation failed|Calling Command:.*failed)",
    re.I,
)
_WARN_LINE_RE = re.compile(r"^\s*(?:WARNING\s*:|Warning\s*:|\*+\s*WARNING)", re.I)

# 与 optviewer 一致的换算常数：1 Eh = 627.509474 kcal/mol
KCAL = 627.509474

_CRITERION_KEY = {
    "energy change": "energy_change",
    "rms gradient": "rms_grad",
    "max gradient": "max_grad",
    "rms step": "rms_step",
    "max step": "max_step",
}

CRITERIA_LABELS = (
    ("energy_change", "能量变化 ΔE"),
    ("rms_grad", "RMS 梯度"),
    ("max_grad", "MAX 梯度"),
    ("rms_step", "RMS 步长"),
    ("max_step", "MAX 步长"),
)


def _num(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        return float(s.replace("D", "E").replace("d", "e"))
    except (ValueError, TypeError):
        return None


def extract_route(text: str) -> str | None:
    """从 .inp（`!` 行）或 .out 输入回显（`| 1> ! ...`）里取关键词行。"""
    if not text:
        return None
    lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("!") and s[1:].strip().strip("!"):
            lines.append(s[1:].strip())
    if lines:
        return " ".join(x for x in lines if x)
    matches = [
        m.group(1).strip()
        for m in _ROUTE_RE.finditer(text)
        if m.group(1).strip().strip("!")
    ]
    return " ".join(matches) if matches else None


def detect_task(route: str | None) -> str | None:
    """关键词行 → 任务类型；认不出返回 None（调用方自行兜底为 sp）。"""
    if not route:
        return None
    u = route.upper()
    for name, pat in _TASK_PATTERNS:
        if re.search(pat, u):
            return name
    return None


def detect_input_hints(text: str | None) -> str | None:
    """从 .inp 全文（关键词行 + %geom Scan / %paras / %neb / %irc / %tddft / %md 块）推断任务类型。"""
    if not text:
        return None
    head = text[:16_000]
    u = head.upper()
    if re.search(r"(?m)^\s*%IRC\b", u):
        return "irc"
    if re.search(r"(?m)^\s*%NEB\b", u):
        return "neb"
    if re.search(r"(?m)^\s*%PARAS\b", u) or (
        re.search(r"(?m)^\s*%GEOM\b", u) and re.search(r"(?m)^\s*SCAN\b", u)
    ):
        return "scan"
    if re.search(r"(?m)^\s*%MD\b", u):
        return "md"
    route = extract_route(head)
    t = detect_task(route)
    if t and t != "sp":
        return t
    if re.search(r"(?m)^\s*%(?:TDDFT|CIS)\b", u):
        return "tddft"
    return t or "sp"


def _map_scf_header(line: str) -> tuple[list[str], str]:
    """动态映射 ORCA 4/5/6 SCF 表头列顺序（返回 energy 之后的列名列表与默认算法名）。"""
    clean = re.sub(r"\([^)]*\)", "", line)
    raw_tokens = clean.split()
    cols: list[str] = []
    algo = "DIIS"
    for tok in raw_tokens:
        t = tok.strip().lower()
        if t in ("iter", "iteration", "energy", "eh"):
            continue
        if t in ("delta-e", "deltae", "de"):
            cols.append("delta_e")
        elif t in ("rmsdp", "rms-dp"):
            cols.append("rms_dp")
        elif t in ("maxdp", "max-dp"):
            cols.append("max_dp")
        elif t in ("diiserr", "diis-err", "[f,p]", "fp", "err"):
            cols.append("diis_err")
        elif t in ("maxgrad", "max-grad", "grad", "rmsgrad"):
            cols.append("max_grad")
            algo = "SOSCF"
        elif t == "damp":
            cols.append("damp")
        elif t.startswith("time"):
            cols.append("time_sec")
        else:
            cols.append(t)
    return cols, algo


def _parse_all_scf_blocks(text: str) -> list[dict]:
    """解析整份 .out 中的所有 SCF 块，兼容 DIIS → SOSCF / KDIIS / TRAH 续接。"""
    blocks: list[dict] = []
    cur_block: dict | None = None
    in_table = False
    col_map: list[str] = []
    cur_algo = "DIIS"
    opt_cycle = 0
    active_tols: dict[str, float] = {}

    def _start_block(algo_name: str = "DIIS") -> dict:
        nonlocal cur_block
        blk = {
            "index": len(blocks) + 1,
            "opt_cycle": opt_cycle or None,
            "rows": [],
            "converged": False,
            "converged_cycles": None,
            "algos": [],
            "spin_s2": None,
            "spin_ideal": None,
            "spin_dev": None,
            "tols": dict(active_tols),
        }
        blocks.append(blk)
        cur_block = blk
        return blk

    for line in text.splitlines():
        u = line.upper()
        hit_tol = _extract_scf_tol_from_line(line, u, active_tols)
        if hit_tol is not None:
            if cur_block is not None:
                cur_block["tols"][hit_tol] = active_tols[hit_tol]
            elif blocks and "LAST " in u:
                blocks[-1]["tols"][hit_tol] = active_tols[hit_tol]
            continue
        if "GEOMETRY OPTIMIZATION CYCLE" in u:
            cm = _OPT_CYCLE_RE.search(line)
            if cm:
                opt_cycle = int(cm.group(1))
            in_table = False
            continue

        if "SCF ITERATIONS" in u and "TIMING" not in u:
            in_table = False
            if cur_block is None or cur_block["rows"]:
                cur_block = None
            cur_algo = "DIIS"
            continue

        if "S-O-S-C-F" in u or "INITIALIZING SOSCF" in u:
            cur_algo = "SOSCF"
            continue
        if "K-D-I-I-S" in u:
            cur_algo = "KDIIS"
            continue
        if "T-R-A-H" in u or "TRAH-SCF" in u:
            cur_algo = "TRAH"
            continue
        if "D-I-I-S" in u or "TURNING ON AO-DIIS" in u:
            cur_algo = "DIIS"
            continue

        # 检测 SCF 表头（ORCA 4/5/6 兼容）
        if ("ITER" in u) and ("ENERGY" in u) and ("DELTA-E" in u or "DELTAE" in u):
            col_map, hdr_algo = _map_scf_header(line)
            if hdr_algo == "SOSCF":
                cur_algo = "SOSCF"
            elif "DIISErr" in line or "[F,P]" in line:
                cur_algo = "DIIS"
            in_table = True
            if cur_block is None:
                _start_block(cur_algo)
            continue

        if any(
            m in u
            for m in (
                "SCF CONVERGED AFTER",
                "TOTAL SCF ENERGY",
                "FINAL SINGLE POINT ENERGY",
                "ORBITAL ENERGIES",
                "=> NOW LEAVING",
                "SCF NOT CONVERGED",
            )
        ):
            in_table = False
            if cur_block is not None:
                m_conv = _SCF_CONV_RE.search(line)
                if m_conv:
                    cur_block["converged"] = True
                    cur_block["converged_cycles"] = int(m_conv.group(1))
            continue

        # 回填 <S**2> 到最近的 SCF 块
        if cur_block is not None and ("<S**2>" in u or "IDEAL VALUE S*(S+1)" in u or "DEVIATION" in u):
            m1 = _S2_EXP_RE.search(line)
            if m1:
                cur_block["spin_s2"] = _num(m1.group(1))
                continue
            m2 = _S2_IDEAL_RE.search(line)
            if m2:
                cur_block["spin_ideal"] = _num(m2.group(1))
                continue
            if cur_block["spin_s2"] is not None and cur_block["spin_dev"] is None:
                m3 = _S2_DEV_RE.search(line)
                if m3:
                    cur_block["spin_dev"] = _num(m3.group(1))
                    continue

        if not in_table:
            continue

        rm = _SCF_ROW_RE.match(line)
        if not rm:
            continue
        it = int(rm.group(1))
        energy = _num(rm.group(2))
        if energy is None:
            continue

        # 如果迭代号重置（例如无显式 SCF ITERATIONS 标题的合成或简化输出），新开一个 SCF 块
        if cur_block is None or (cur_block["rows"] and it <= cur_block["rows"][-1]["iter"]):
            _start_block(cur_algo)

        rest = line[rm.end():].split()
        vals: dict[str, float | None] = {}
        for col_name, raw_v in zip(col_map, rest):
            vals[col_name] = _num(raw_v)

        diis_err = vals.get("diis_err")
        max_grad = vals.get("max_grad")
        rms_dp = vals.get("rms_dp")
        max_dp = vals.get("max_dp")
        residual = diis_err if diis_err is not None else (
            max_grad if max_grad is not None else rms_dp
        )

        row = {
            "iter": it,
            "energy": energy,
            "delta_e": vals.get("delta_e"),
            "rms_dp": rms_dp,
            "max_dp": max_dp,
            "diis_err": diis_err,
            "max_grad": max_grad,
            "damp": vals.get("damp"),
            "time_sec": vals.get("time_sec"),
            "algo": cur_algo,
            "residual": residual,
        }
        assert cur_block is not None
        cur_block["rows"].append(row)
        if cur_algo not in cur_block["algos"]:
            cur_block["algos"].append(cur_algo)

    return [b for b in blocks if b["rows"]]


def _parse_conv_row_flexible(line: str) -> tuple[str, float, float, bool | None] | None:
    """兼容 ORCA 4/5/6 任意列距/点号的 Geometry convergence 行解析。"""
    nums = list(re.finditer(FLOAT, line))
    if len(nums) < 2:
        return None
    label = re.sub(r"[._-]+", " ", line[:nums[0].start()].strip(" .:|").lower())
    label = re.sub(r"\s+", " ", label).strip()
    key = None
    if "energy" in label and ("change" in label or "delta" in label):
        key = "energy_change"
    elif "rms" in label and ("grad" in label or "force" in label):
        key = "rms_grad"
    elif ("max" in label or "maximum" in label) and ("grad" in label or "force" in label):
        key = "max_grad"
    elif "rms" in label and ("step" in label or "disp" in label):
        key = "rms_step"
    elif ("max" in label or "maximum" in label) and ("step" in label or "disp" in label):
        key = "max_step"
    if key is None:
        return None
    val = _num(nums[0].group())
    tol = _num(nums[1].group())
    if val is None or tol is None:
        return None
    tail = line[nums[1].end():].upper()
    ok = True if re.search(r"\bYES\b", tail) else (False if re.search(r"\bNO\b", tail) else None)
    return key, val, tol, ok


def _parse_opt_cycles(text: str) -> list[dict]:
    """逐轮解析 GEOMETRY OPTIMIZATION CYCLE / Geometry convergence 5 项收敛指标与 Trust Radius。

    兼容：
    - 标准带 GEOMETRY OPTIMIZATION CYCLE N 头的 ORCA 4/5/6 输出；
    - 无显式 CYCLE 头（或截断输出）但含 Geometry convergence 收敛表的输出；
    - 自动用相邻步能量差补齐首轮或缺失的 energy_change。
    """
    cycles: list[dict] = []
    cur: dict | None = None
    in_conv_box = False
    quiet = 0
    latest_energy: float | None = None

    def _new_cycle(cyc_no: int | None = None) -> dict:
        no = cyc_no if cyc_no is not None else (len(cycles) + 1)
        c = {
            "cycle": no,
            "energy": latest_energy,
            "delta_e_eh": None,
            "delta_e_kcal": None,
            "trust_radius": None,
            "criteria": {},
            "converged_count": 0,
            "total_criteria": 0,
            "all_converged": False,
        }
        cycles.append(c)
        return c

    for line in text.splitlines():
        m_cyc = _OPT_CYCLE_RE.search(line)
        if m_cyc:
            cur = _new_cycle(int(m_cyc.group(1)))
            cur["energy"] = None
            in_conv_box = False
            quiet = 0
            continue

        if "FINAL SINGLE POINT ENERGY" in line:
            em = _ENERGY_RE.search(line)
            if em:
                e = _num(em.group(1))
                if e is not None:
                    latest_energy = e
                    if cur is not None:
                        cur["energy"] = e
            continue
        if "Total Energy" in line and "Eh" in line:
            tm_e = _TOTAL_E_RE.search(line)
            if tm_e:
                e = _num(tm_e.group(1))
                if e is not None:
                    latest_energy = e
                    if cur is not None and cur["energy"] is None:
                        cur["energy"] = e

        if re.search(r"Geometry convergence", line, re.I):
            if cur is None or cur["criteria"]:
                cur = _new_cycle(None)
            elif cur["energy"] is None and latest_energy is not None:
                cur["energy"] = latest_energy
            in_conv_box = True
            quiet = 0
            continue

        if in_conv_box and cur is not None:
            parsed = _parse_conv_row_flexible(line)
            if parsed is not None:
                key, val, tol, ok = parsed
                ratio = abs(val) / tol if tol > 0 else None
                conv_flag = bool(ok) if ok is not None else (abs(val) <= tol)
                cur["criteria"][key] = {
                    "value": val,
                    "tol": tol,
                    "ratio": ratio,
                    "converged": conv_flag,
                }
                cur["total_criteria"] = len(cur["criteria"])
                cur["converged_count"] = sum(
                    1 for c in cur["criteria"].values() if c["converged"]
                )
                cur["all_converged"] = (
                    cur["total_criteria"] >= 4
                    and cur["converged_count"] == cur["total_criteria"]
                )
                quiet = 0
                continue
            if line.strip().startswith(".....") or "Max(Bonds)" in line:
                in_conv_box = False
                continue
            quiet += 1
            if quiet >= 5 and cur["criteria"]:
                in_conv_box = False
                continue

        if cur is not None and "trust radius" in line.lower() and "initial trust radius" not in line.lower():
            tm = _TRUST_RE.search(line)
            if tm:
                tr = _num(tm.group(1))
                if tr is not None:
                    cur["trust_radius"] = tr

    # 计算相邻步能量差并补齐缺失的 energy_change
    prev_e: float | None = None
    last_ec_tol: float | None = None
    for cyc in cycles:
        ec = cyc["criteria"].get("energy_change")
        if ec and ec.get("tol"):
            last_ec_tol = ec["tol"]
    for cyc in cycles:
        e = cyc.get("energy")
        if e is not None and prev_e is not None:
            de = e - prev_e
            cyc["delta_e_eh"] = de
            cyc["delta_e_kcal"] = de * KCAL
            if "energy_change" not in cyc["criteria"] and last_ec_tol:
                cyc["criteria"]["energy_change"] = {
                    "value": de,
                    "tol": last_ec_tol,
                    "ratio": abs(de) / last_ec_tol,
                    "converged": abs(de) <= last_ec_tol,
                }
                cyc["total_criteria"] = len(cyc["criteria"])
                cyc["converged_count"] = sum(
                    1 for c in cyc["criteria"].values() if c["converged"]
                )
        if e is not None:
            prev_e = e

    return cycles


def _parse_freq(text: str) -> dict:
    """VIBRATIONAL FREQUENCIES 表 → 已收敛模式数 / 虚频数 / 频率列表 + NumFreq 进度。"""
    freqs: list[float] = []
    for m in _FREQ_RE.finditer(text):
        f = _num(m.group(2))
        if f is not None and abs(f) >= 1.0:
            freqs.append(f)
    imaginary = sum(1 for f in freqs if f < -0.5)
    expected = None
    em = re.search(r"The total number of vibrations considered is\s+(\d+)", text)
    if em:
        expected = int(em.group(1))

    disps_seen: set[int] = set()
    disp_total: int | None = None
    for m in _NUMFREQ_DISP_RE.finditer(text):
        d_cur = int(m.group(1) or m.group(3) or m.group(5))
        d_tot = m.group(2) or m.group(4) or m.group(6)
        disps_seen.add(d_cur)
        if d_tot:
            disp_total = int(d_tot)

    return {
        "found": len(freqs),
        "imaginary": imaginary,
        "frequencies": freqs,
        "expected": expected,
        "numfreq_done": len(disps_seen),
        "numfreq_total": disp_total,
        "ir_peaks": [],
    }


def _parse_tddft(text: str) -> list[dict]:
    """STATE 行 + 电偶极吸收表 → 激发态列表（state / eV / nm / fosc）。"""
    states: dict[int, dict] = {}
    for m in _STATE_RE.finditer(text):
        n = int(m.group(1))
        ev = _num(m.group(3))
        wl = (1239.841984 / ev) if (ev is not None and ev > 1e-6) else None
        states[n] = {
            "state": n,
            "energy_ev": ev,
            "wavelength_nm": wl,
            "fosc": None,
        }
    for m in _ABS_RE.finditer(text):
        n = int(m.group(3))
        ev = _num(m.group(5))
        wl = _num(m.group(7))
        fosc = _num(m.group(8))
        item = states.setdefault(
            n, {"state": n, "energy_ev": ev, "wavelength_nm": None, "fosc": None}
        )
        if item["energy_ev"] is None and ev is not None:
            item["energy_ev"] = ev
        item["wavelength_nm"] = wl
        item["fosc"] = fosc
    return [states[k] for k in sorted(states)]


def _parse_scan(text: str) -> list[dict]:
    """解析 RELAXED SURFACE SCAN 步序与收敛能量。"""
    steps: list[dict] = []
    cur_step: int | None = None
    last_e: float | None = None
    for line in text.splitlines():
        ms = _SCAN_STEP_RE.search(line)
        if ms:
            if cur_step is not None and last_e is not None:
                steps.append({"step": cur_step, "energy": last_e})
            cur_step = int(ms.group(1))
            last_e = None
            continue
        if cur_step is not None and "FINAL SINGLE POINT ENERGY" in line:
            em = _ENERGY_RE.search(line)
            if em:
                e = _num(em.group(1))
                if e is not None:
                    last_e = e
    if cur_step is not None and last_e is not None:
        steps.append({"step": cur_step, "energy": last_e})
    return steps


def _parse_neb(text: str) -> list[dict]:
    """解析 NEB / NEB-TS 路径优化迭代摘要（Iter / max(|Fp|) / RMS(Fp) / HEI 能量）。"""
    idx = text.rfind("Optimization Iteration")
    if idx < 0:
        idx = text.rfind("NEB-CI")
    if idx < 0:
        return []
    out: list[dict] = []
    for line in text[idx:idx + 12000].splitlines():
        m = _NEB_ROW_RE.match(line)
        if not m:
            continue
        it = int(m.group(1))
        e_or_max = _num(m.group(2))
        v3 = _num(m.group(3))
        v4 = _num(m.group(4))
        v5 = _num(m.group(5))
        if e_or_max is not None:
            out.append({"iter": it, "v1": e_or_max, "v2": v3, "v3": v4, "v4": v5})
    return out


def _parse_irc(text: str) -> list[dict]:
    """解析 IRC 前向/反向路径步数与能量。"""
    pts: list[dict] = []
    cur_dir: str | None = None
    cur_step: int | None = None
    for line in text.splitlines():
        mi = _IRC_STEP_RE.search(line)
        if mi:
            cur_dir = mi.group(1).upper()
            cur_step = int(mi.group(2))
            continue
        if cur_step is not None and "FINAL SINGLE POINT ENERGY" in line:
            em = _ENERGY_RE.search(line)
            if em:
                e = _num(em.group(1))
                if e is not None:
                    pts.append({"step": cur_step, "direction": cur_dir, "energy": e})
                    cur_step = None
    return pts


def _parse_module_times(text: str) -> list[dict]:
    i = text.rfind("Timings for individual modules:")
    if i < 0:
        return []
    out: list[dict] = []
    for line in text[i:i + 5000].splitlines():
        m = _MODULE_TIME_RE.match(line)
        if not m:
            continue
        name = m.group(1).strip()
        if name.startswith("Sum of individual times"):
            continue
        sec = _num(m.group(2))
        if sec is not None:
            out.append({"module": name, "sec": sec})
    return out


def _parse_diagnostics(
    text: str,
    freq: dict,
    spin: dict,
    opt_cycles: list[dict],
) -> tuple[list[str], list[str], bool]:
    """提取告警与致命错误，返回 (warnings, errors, error_terminated)。"""
    warnings: list[str] = []
    errors: list[str] = []
    seen_w: set[str] = set()
    seen_e: set[str] = set()
    error_terminated = False

    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if _ERROR_LINE_RE.search(s):
            low = s.lower()
            if (
                "error termination" in low
                or "fatal error" in low
                or "aborting the run" in low
                or "input error" in low
                or "unrecognized or duplicated keyword" in low
            ):
                error_terminated = True
            if s not in seen_e and len(errors) < 30:
                seen_e.add(s)
                errors.append(s)
            continue
        if _WARN_LINE_RE.match(s):
            # 过滤纯标题行 WARNINGS
            if s.upper().strip("* ") in ("WARNING", "WARNINGS"):
                continue
            if s not in seen_w and len(warnings) < 40:
                seen_w.add(s)
                warnings.append(s)

    # 衍生化学告警：虚频、显著自旋污染、Trust Radius 过小
    if freq.get("imaginary", 0) > 0:
        msg = f"检测到 {freq['imaginary']} 个虚频（最低 {min(freq['frequencies']):.1f} cm⁻¹）"
        if msg not in seen_w:
            warnings.append(msg)
    s2_dev = spin.get("deviation")
    if s2_dev is not None and abs(s2_dev) >= 0.10:
        msg = f"自旋污染偏高：<S²> = {spin['s2']:.4f}（偏差 +{s2_dev:.4f}）"
        if msg not in seen_w:
            warnings.append(msg)
    if opt_cycles:
        last_tr = opt_cycles[-1].get("trust_radius")
        if last_tr is not None and last_tr <= 0.015:
            warnings.append(f"优化信赖半径收缩至 {last_tr:.4f} Bohr，势能面可能较平坦或震荡")

    return warnings, errors, error_terminated


def _build_stages(
    task: str,
    route: str | None,
    text: str,
    scf_blocks: list[dict],
    opt_cycles: list[dict],
    freq: dict,
    tddft: list[dict],
    scan: list[dict],
    neb: list[dict],
    converged: bool,
    terminated: bool,
    error_terminated: bool,
) -> tuple[list[dict], str]:
    """根据任务类型与已观测里程碑推导阶段流水线与当前阶段标签。"""
    route_u = (route or "").upper()
    has_freq = task == "freq" or bool(re.search(r"\b(?:NUMFREQ|ANFREQ|FREQ)\b", route_u))
    has_tddft = task == "tddft" or bool(re.search(r"TD-?DFT|\bCIS\b", route_u))
    has_opt = task == "opt" or bool(opt_cycles)
    has_scan = task == "scan" or bool(scan)
    has_neb = task == "neb" or bool(neb)

    stage_defs: list[tuple[str, str]] = [("startup", "初始化")]
    stage_defs.append(("scf", "SCF 求解"))
    if has_opt:
        stage_defs.append(("opt", "几何优化"))
    if has_scan:
        stage_defs.append(("scan", "势能面扫描"))
    if has_neb:
        stage_defs.append(("neb", "NEB 路径"))
    if has_tddft:
        stage_defs.append(("tddft", "激发态求解"))
    if has_freq:
        stage_defs.append(("freq", "频率分析"))
    stage_defs.append(("finish", "完成"))

    saw_startup = bool(text.strip())
    saw_scf = bool(scf_blocks) or ("SCF ITERATIONS" in text) or ("SCF CONVERGED" in text)
    scf_done = any(b.get("converged") for b in scf_blocks) or ("SCF CONVERGED" in text)
    saw_opt = bool(opt_cycles) or ("GEOMETRY OPTIMIZATION CYCLE" in text)
    opt_done = converged or ("THE OPTIMIZATION HAS CONVERGED" in text) or ("HURRAY" in text)
    saw_scan = bool(scan) or ("RELAXED SURFACE SCAN" in text)
    saw_neb = bool(neb) or ("NEB" in text and "Optimization Iteration" in text)
    saw_tddft = bool(tddft) or ("TD-DFT" in text and "DAVIDSON" in text.upper())
    saw_freq = (
        freq.get("found", 0) > 0
        or freq.get("numfreq_done", 0) > 0
        or ("VIBRATIONAL FREQUENCIES" in text)
        or ("ORCA NUMERICAL FREQUENCIES" in text)
    )

    done_map = {
        "startup": saw_scf or saw_opt or terminated,
        "scf": scf_done or (saw_opt and len(opt_cycles) > 1) or terminated,
        "opt": opt_done or (has_freq and saw_freq) or terminated,
        "scan": ("THE RELAXED SURFACE SCAN HAS CONVERGED" in text) or terminated,
        "neb": ("NEB CONVERGED" in text.upper()) or terminated,
        "tddft": (bool(tddft) and ("ABSORPTION SPECTRUM" in text or terminated)),
        "freq": (freq.get("found", 0) > 0) or terminated,
        "finish": terminated,
    }
    started_map = {
        "startup": saw_startup,
        "scf": saw_scf,
        "opt": saw_opt,
        "scan": saw_scan,
        "neb": saw_neb,
        "tddft": saw_tddft,
        "freq": saw_freq,
        "finish": terminated or error_terminated,
    }

    stages: list[dict] = []
    active_label = "等待输出"
    for sid, label in stage_defs:
        if terminated:
            st = "done"
        elif error_terminated and sid == "finish":
            st = "error"
        elif done_map.get(sid):
            st = "done"
        elif started_map.get(sid):
            st = "active"
        else:
            st = "pending"
        stages.append({"id": sid, "label": label, "state": st})

    # 若尚未结束且没有明确 active 阶段，将最后一个 started 或首个未 done 置为 active
    if not terminated and saw_startup:
        active_stages = [s for s in stages if s["state"] == "active"]
        if active_stages:
            active_label = active_stages[-1]["label"]
            for s in active_stages[:-1]:
                s["state"] = "done"
        elif error_terminated:
            active_label = "错误终止"
        else:
            for s in stages:
                if s["state"] == "pending":
                    s["state"] = "active"
                    active_label = s["label"]
                    break
    elif terminated:
        active_label = "正常结束"
    elif error_terminated:
        active_label = "错误终止"

    return stages, active_label


def _build_milestones(
    version: str | None,
    job_meta: dict,
    opt_cycles: list[dict],
    scf_blocks: list[dict],
    freq: dict,
    tddft: list[dict],
    converged: bool,
    terminated: bool,
    error_terminated: bool,
    total_run_time: str | None,
    warnings: list[str],
    errors: list[str],
) -> list[dict]:
    """生成高信息密度关键事件流，供「总览」面板展示。"""
    events: list[dict] = []
    if version or job_meta.get("nprocs"):
        parts = []
        if version:
            parts.append(f"ORCA {version}")
        if job_meta.get("nprocs"):
            parts.append(f"{job_meta['nprocs']} 核并行")
        if job_meta.get("maxcore_mb"):
            parts.append(f"MaxCore {job_meta['maxcore_mb']:.0f} MB/核")
        if job_meta.get("n_atoms"):
            parts.append(f"{job_meta['n_atoms']} 原子")
        events.append({"kind": "info", "text": " · ".join(parts)})

    if scf_blocks:
        last_scf = scf_blocks[-1]
        algos = " → ".join(last_scf["algos"]) if last_scf["algos"] else "SCF"
        st = "已收敛" if last_scf["converged"] else "迭代中"
        events.append({
            "kind": "ok" if last_scf["converged"] else "info",
            "text": f"最新 SCF（第 {last_scf['index']} 轮 · {algos}）：{len(last_scf['rows'])} 步，{st}",
        })

    if opt_cycles:
        last_opt = opt_cycles[-1]
        c_ok = last_opt["converged_count"]
        c_tot = last_opt["total_criteria"]
        de_str = (
            f" · ΔE {last_opt['delta_e_kcal']:+.2f} kcal/mol"
            if last_opt.get("delta_e_kcal") is not None else ""
        )
        crit_str = f" · 收敛项 {c_ok}/{c_tot}" if c_tot else ""
        events.append({
            "kind": "ok" if last_opt.get("all_converged") else "info",
            "text": f"几何优化第 {last_opt['cycle']} 步{de_str}{crit_str}",
        })

    if converged:
        events.append({"kind": "ok", "text": "几何优化与路径求解已收敛"})

    if freq.get("found", 0) > 0:
        imag = freq.get("imaginary", 0)
        events.append({
            "kind": "warn" if imag > 0 else "ok",
            "text": f"频率分析完成：{freq['found']} 个振动模式（{imag} 个虚频）",
        })
    elif freq.get("numfreq_done", 0) > 0:
        tot = freq.get("numfreq_total")
        s_tot = f"/{tot}" if tot else ""
        events.append({
            "kind": "info",
            "text": f"数值频率位移进度：{freq['numfreq_done']}{s_tot}",
        })

    if tddft:
        bright = max(tddft, key=lambda x: x.get("fosc") or 0.0)
        if bright.get("fosc") is not None and bright.get("wavelength_nm") is not None:
            events.append({
                "kind": "ok",
                "text": (
                    f"TD-DFT 解析 {len(tddft)} 个激发态 · 最强跃迁 S{bright['state']} "
                    f"({bright['wavelength_nm']:.1f} nm, f={bright['fosc']:.4f})"
                ),
            })
        else:
            events.append({"kind": "info", "text": f"TD-DFT 已求得 {len(tddft)} 个激发态"})

    for e in errors[:4]:
        events.append({"kind": "error", "text": e})
    for w in warnings[:4]:
        events.append({"kind": "warn", "text": w})

    if terminated:
        rt = f" · 总耗时 {total_run_time}" if total_run_time else ""
        events.append({"kind": "ok", "text": f"ORCA 正常结束{rt}"})
    elif error_terminated:
        events.append({"kind": "error", "text": "ORCA 异常终止，请检查实时日志中的错误位置"})

    return events


def parse_snapshot(text: str, task_hint: str | None = None, *, include_details: bool = True) -> dict:
    """整段 .out 文本 → 高信息密度状态快照（统一走增量状态机解析，include_details=True 附带耗时/告警/阶段流水线）。"""
    text = text or ""
    inc = _IncrementalCoreParser()
    inc.feed(text)
    snap = inc.snapshot(task_hint=task_hint, flush_tail=True)
    if not include_details:
        return snap

    module_times = _parse_module_times(text)
    warnings, errors, error_terminated_diag = _parse_diagnostics(
        text, snap["freq"], snap["spin"], snap["opt_cycles"]
    )
    error_terminated = bool(snap["error_terminated"] or error_terminated_diag)
    stages, current_stage = _build_stages(
        snap["task"], snap["route"], text, snap["scf_blocks"], snap["opt_cycles"],
        snap["freq"], snap["tddft"], snap["scan"], snap["neb"],
        snap["converged"], snap["terminated"], error_terminated,
    )
    milestones = _build_milestones(
        snap["version"], snap["job_meta"], snap["opt_cycles"], snap["scf_blocks"],
        snap["freq"], snap["tddft"], snap["converged"], snap["terminated"],
        error_terminated, snap["total_run_time"], warnings, errors,
    )
    snap["module_times"] = module_times
    snap["error_terminated"] = error_terminated
    snap["warnings"] = warnings
    snap["errors"] = errors
    snap["stages"] = stages
    snap["current_stage"] = current_stage
    snap["milestones"] = milestones
    return snap


_MAXCORE_LINE_RE = re.compile(r"Max\s*core(?:\s*memory)?\s*(?:=|\.{2,})\s*(" + FLOAT + r")\s*MB", re.I)
_MAXCORE_PCT_RE = re.compile(r"%maxcore\s+(" + FLOAT + r")", re.I)
_VERSION_RE = re.compile(r"Program Version\s+(\S+)")
_ROUTE_LINE_RE = re.compile(r"^\s*(?:\|\s*\d+>\s*)?!\s*(.+?)\s*$")
_BLOCK_START_RE = re.compile(r"^\s*(?:\|\s*\d+>\s*)?(%[A-Za-z_]+)", re.I)
_INPUT_LINE_STRIP_RE = re.compile(r"^\s*(?:\|\s*\d+>\s*)?(.*?)\s*$")
_IRC_COORD_HDR_RE = re.compile(r"[BAD]\([^)]+\)")
_IR_HDR_RE = re.compile(r"^\s*Mode\s+freq\b", re.I)
_MD_STEP_HDR_RE = re.compile(r"(?:AB INITIO MOLECULAR DYNAMICS STEP|MD\s+STEP)\s+(\d+)", re.I)
_MD_LOOP_RE = re.compile(r"Starting MD loop for\s+(\d+)\s+steps", re.I)


class _IncrementalCoreParser:
    """单遍增量 ORCA `.out` 核心解析器（O(ΔN) 处理新增文本，全任务兼容、百兆级轨迹零卡顿）。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._line_buf = ""
        self._route_lines: list[str] = []
        self._route_locked = False
        self._input_block: str = ""
        self._has_geom_scan_kw = False
        self._has_scan_block = False
        self._has_paras_block = False
        self._has_neb_block = False
        self._has_irc_block = False
        self._has_tddft_block = False
        self._has_md_block = False
        self._scan_planned_steps: int | None = None

        self._version: str | None = None
        self._maxcore_mb: float | None = None
        self._nprocs: int | None = None
        self._n_atoms: int | None = None
        self._charge: int | None = None
        self._mult: int | None = None
        self._chars_seen = 0

        self._energies: list[float] = []
        self._total_es: list[float] = []
        self._memory: list[dict] = []
        self._memory_mb: float | None = None

        # SCF 状态机
        self._scf_blocks: list[dict] = []
        self._cur_scf_block: dict | None = None
        self._scf_in_table = False
        self._scf_col_map: list[str] = []
        self._scf_algo = "DIIS"
        self._scf_opt_cycle = 0
        self._scf_active_tols: dict[str, float] = {}
        self._fallback_s2: float | None = None
        self._fallback_s2_ideal: float | None = None
        self._fallback_s2_dev: float | None = None

        # Opt 状态机
        self._opt_cycles: list[dict] = []
        self._cur_opt: dict | None = None
        self._opt_in_conv = False
        self._opt_quiet = 0
        self._opt_latest_e: float | None = None

        # IRC 状态机
        self._irc_section: str | None = None  # "FORWARD" | "BACKWARD" | "SUMMARY"
        self._irc_in_table = False
        self._irc_direction: str | None = None
        self._irc_coord_labels: list[str] = []
        self._irc_tol_max_g: float | None = None
        self._irc_tol_rms_g: float | None = None
        self._irc_ts_energy: float | None = None
        self._irc_forward: list[dict] = []
        self._irc_backward: list[dict] = []
        self._irc_summary: list[dict] = []
        self._irc_legacy_dir: str | None = None
        self._irc_legacy_step: int | None = None
        self._irc_legacy: list[dict] = []
        self._irc_converged = False

        # Scan 状态机（兼容 Relaxed Surface Scan 与 Rigid %paras Scan）
        self._scan_mode: str = "relaxed"
        self._scan_coord_label: str | None = None
        self._scan_steps: list[dict] = []
        self._cur_scan_step: int | None = None
        self._scan_banner_rem = 0
        self._scan_in_surface_table = False
        self._scan_summary: list[dict] = []
        self._scan_done = False

        # NEB / NEB-TS 状态机
        self._neb_detected = False
        self._neb_stage = 1
        self._neb_reactant_e: float | None = None
        self._neb_product_e: float | None = None
        self._neb_ep_ctx: str | None = None  # "reactant" | "product" | "reg" | "ci"
        self._neb_tol_max_fp: float | None = None
        self._neb_tol_rms_fp: float | None = None
        self._neb_tol_max_fci: float | None = None
        self._neb_tol_rms_fci: float | None = None
        self._neb_iters: list[dict] = []
        self._neb_in_summary = False
        self._neb_images: list[dict] = []
        self._neb_converged = False

        # Freq / NumFreq / IR 状态机
        self._freq_vals: list[float] = []
        self._in_vib_freq = False
        self._freq_expected: int | None = None
        self._numfreq_seen: set[int] = set()
        self._numfreq_total: int | None = None
        self._in_ir_spec = False
        self._ir_int_col = 3  # default: mode(0), freq(1), eps(2), Int(3)
        self._ir_peaks: list[dict] = []

        # TD-DFT 状态机
        self._tddft_states: dict[int, dict] = {}
        self._in_tddft_abs = False
        self._tddft_abs_seen_row = False

        # MD 状态机
        self._md_planned_steps: int | None = None
        self._md_steps: list[dict] = []
        self._in_md_table = False
        self._cur_md_block: dict | None = None

        self._total_run_time: str | None = None
        self._converged = False
        self._terminated = False
        self._error_terminated = False

    def _start_scf_block(self) -> dict:
        blk = {
            "index": len(self._scf_blocks) + 1,
            "opt_cycle": self._scf_opt_cycle or None,
            "scan_step": self._cur_scan_step,
            "rows": [],
            "converged": False,
            "converged_cycles": None,
            "algos": [],
            "spin_s2": None,
            "spin_ideal": None,
            "spin_dev": None,
            "tols": dict(self._scf_active_tols),
        }
        self._scf_blocks.append(blk)
        self._cur_scf_block = blk
        if self._scan_steps and self._cur_scan_step is not None:
            self._scan_steps[-1]["scf_blocks"] = self._scan_steps[-1].get("scf_blocks", 0) + 1
        return blk

    def _new_opt_cycle(self, cyc_no: int | None = None) -> dict:
        no = cyc_no if cyc_no is not None else (len(self._opt_cycles) + 1)
        c = {
            "cycle": no,
            "scan_step": self._cur_scan_step,
            "energy": self._opt_latest_e,
            "delta_e_eh": None,
            "delta_e_kcal": None,
            "trust_radius": None,
            "criteria": {},
            "converged_count": 0,
            "total_criteria": 0,
            "all_converged": False,
        }
        self._opt_cycles.append(c)
        return c

    def _reset_for_next_job(self, version: str) -> None:
        self._terminated = False
        self._converged = False
        self._error_terminated = False
        self._cur_opt = None
        self._opt_in_conv = False
        self._opt_quiet = 0
        self._cur_scf_block = None
        self._scf_in_table = False
        self._scf_opt_cycle = 0
        self._route_lines = []
        self._route_locked = False
        self._input_block = ""
        self._version = version

    def _open_scan_step(self, step_no: int, mode: str) -> None:
        self._scan_mode = mode
        if self._scan_steps and self._scan_steps[-1]["energy"] is not None:
            if not self._scan_steps[-1].get("converged"):
                self._scan_steps[-1]["converged"] = True
        self._cur_scan_step = step_no
        self._scan_banner_rem = 8
        self._scf_opt_cycle = 0
        self._cur_opt = None
        self._opt_in_conv = False
        self._scan_steps.append({
            "step": step_no,
            "coord_val": None,
            "energy": None,
            "opt_cycles": 0,
            "scf_iters": 0,
            "scf_blocks": 0,
            "converged": False,
        })

    def _process_line(self, line: str) -> None:
        self._chars_seen += len(line) + 1
        u = line.upper()

        # 0. 追加/续算多作业边界：检测到新一轮 ORCA Program Version 横幅时重置作业级状态
        if "PROGRAM VERSION" in u:
            vm = _VERSION_RE.search(line)
            if vm:
                if self._version is not None:
                    self._reset_for_next_job(vm.group(1))
                else:
                    self._version = vm.group(1)

        # 1. 元信息与输入块线索（按字段是否已填充按需匹配，不受 128 KB 截断；END OF INPUT 锁定）
        if not self._route_locked:
            if "END OF INPUT" in u:
                self._route_locked = True
                self._input_block = ""
            elif "!" in line:
                rm_route = _ROUTE_LINE_RE.match(line)
                if rm_route and rm_route.group(1).strip("! "):
                    self._route_lines.append(rm_route.group(1))
            elif "%" in line or self._input_block:
                bm = _BLOCK_START_RE.match(line)
                if bm:
                    blk = bm.group(1).lower()
                    self._input_block = blk
                    if blk == "%paras":
                        self._has_paras_block = True
                        self._scan_mode = "rigid"
                    elif blk == "%neb":
                        self._has_neb_block = True
                    elif blk == "%irc":
                        self._has_irc_block = True
                    elif blk in ("%tddft", "%cis"):
                        self._has_tddft_block = True
                    elif blk == "%md":
                        self._has_md_block = True
                elif self._input_block:
                    im = _INPUT_LINE_STRIP_RE.match(line)
                    body = im.group(1) if im else line.strip()
                    bu = body.upper()
                    if bu == "END":
                        if self._has_geom_scan_kw:
                            self._has_geom_scan_kw = False
                        else:
                            self._input_block = ""
                    elif self._input_block == "%geom":
                        if bu.startswith("SCAN"):
                            self._has_scan_block = True
                            self._has_geom_scan_kw = True
                            self._scan_mode = "relaxed"
                        elif self._has_geom_scan_kw:
                            pm = _SCAN_INPUT_PLAN_RE.search(body)
                            if pm:
                                self._scan_planned_steps = int(pm.group(2))
                    elif self._input_block == "%paras" and "[" in body and "]" in body:
                        mp = re.search(r"\[\s*(\d+)\s*\]", body)
                        if mp:
                            self._scan_planned_steps = int(mp.group(1))

        if self._maxcore_mb is None and ("MAX" in u and "CORE" in u):
            mc = _MAXCORE_LINE_RE.search(line) or _MAXCORE_PCT_RE.search(line)
            if mc:
                self._maxcore_mb = _num(mc.group(1))
        if self._nprocs is None and ("PARALLEL" in u or "NPROCS" in u or "NUMBER OF PROCESSES" in u):
            mn = _NPROCS_LINE_RE.search(line)
            if mn:
                self._nprocs = int(mn.group(1))
        if self._n_atoms is None and "NUMBER OF ATOMS" in u:
            na = _NATOMS_RE.search(line)
            if na:
                self._n_atoms = int(na.group(1))
        if self._charge is None and "CHARGE" in u:
            ch = _CHARGE_RE.search(line)
            if ch:
                self._charge = int(ch.group(1))
        if self._mult is None and "MULT" in u:
            mu = _MULT_RE.search(line)
            if mu:
                self._mult = int(mu.group(1))

        # 2. 状态标志与耗时
        if not self._terminated and "ORCA TERMINATED NORMALLY" in line:
            self._terminated = True
        if "THE OPTIMIZATION HAS CONVERGED" in u or "HURRAY" in u:
            if self._scan_steps or self._has_scan_block or self._has_paras_block:
                if self._scan_steps:
                    self._scan_steps[-1]["converged"] = True
            elif self._neb_detected or self._has_neb_block or self._neb_iters:
                if "NEB" in u:
                    self._neb_converged = True
                    self._converged = True
            else:
                self._converged = True
        if "THE IRC HAS CONVERGED" in u:
            self._irc_converged = True
            self._converged = True
        if "THE NEB OPTIMIZATION HAS CONVERGED" in u:
            self._neb_converged = True
            self._converged = True
        if "RELAXED SURFACE SCAN DONE" in u or "THE RELAXED SURFACE SCAN HAS CONVERGED" in u or "SURFACE SCAN DONE" in u:
            self._scan_done = True
            self._converged = True
            if self._scan_steps:
                self._scan_steps[-1]["converged"] = True
        if not self._error_terminated and (
            "ERROR TERMINATION" in u
            or "FATAL ERROR" in u
            or "ABORTING THE RUN" in u
            or "INPUT ERROR" in u
            or "UNRECOGNIZED OR DUPLICATED KEYWORD" in u
        ):
            self._error_terminated = True
            self._route_locked = True
        if "TOTAL RUN TIME" in u:
            rt = _RUNTIME_RE.search(line)
            if rt:
                self._total_run_time = rt.group(1).strip()

        # 3. 内存峰值
        if "MAXIMUM MEMORY USED THROUGHOUT" in u:
            mm = _MEM_RE.search(line)
            if mm:
                mb = _num(mm.group(2))
                self._memory.append({"module": mm.group(1), "mb": mb})
                if mb is not None and (self._memory_mb is None or mb > self._memory_mb):
                    self._memory_mb = mb

        # 4. Scan（松弛/刚性）头部与汇总表
        if "RELAXED SURFACE SCAN STEP" in u:
            ms = _SCAN_STEP_RE.search(line)
            if ms:
                self._route_locked = True
                self._open_scan_step(int(ms.group(1)), "relaxed")
                return
        if ("TRAJECTORY STEP" in u or "SURFACE SCAN STEP" in u) and "RELAXED SURFACE SCAN STEP" not in u:
            ms2 = _RIGID_SCAN_STEP_RE.search(line)
            if ms2:
                self._route_locked = True
                self._open_scan_step(int(ms2.group(1)), "rigid")
                return
        if self._scan_banner_rem > 0:
            self._scan_banner_rem -= 1
            if self._scan_steps and ":" in line:
                cm = _SCAN_COORD_SPEC_RE.search(line)
                if cm:
                    lbl = f"{cm.group(1).strip()} ({cm.group(2).strip()})"
                    lbl = re.sub(r"\s+", " ", lbl)
                    val = _num(cm.group(3))
                    self._scan_coord_label = lbl
                    self._scan_steps[-1]["coord_val"] = val
        if "THE CALCULATED SURFACE USING THE 'ACTUAL ENERGY'" in u:
            self._scan_in_surface_table = True
            self._scan_summary = []
            return
        if self._scan_in_surface_table:
            if "SCF ENERGY" in u or not line.strip():
                self._scan_in_surface_table = False
            else:
                pm = _SCAN_SURFACE_PAIR_RE.match(line)
                if pm:
                    cv = _num(pm.group(1))
                    ev = _num(pm.group(2))
                    if cv is not None and ev is not None:
                        self._scan_summary.append({"step": len(self._scan_summary) + 1, "coord_val": cv, "energy": ev})
                return

        # 5. IRC 路径段与表
        if "DIRECTION" in u and "...." in line and self._irc_direction is None:
            self._irc_direction = line.split("....", 1)[-1].strip()
        if "FORWARD IRC" in u and "*" in line:
            self._irc_section = "FORWARD"
            self._irc_in_table = False
            return
        if "BACKWARD IRC" in u and "*" in line:
            self._irc_section = "BACKWARD"
            self._irc_in_table = False
            return
        if "IRC PATH SUMMARY" in u:
            self._irc_section = "SUMMARY"
            self._irc_in_table = False
            self._irc_summary = []
            return
        if self._irc_section is not None:
            if ("ITERATION" in u or "STEP" in u) and "E(EH)" in u:
                self._irc_in_table = True
                hdr_coords = _IRC_COORD_HDR_RE.findall(line)
                if hdr_coords:
                    self._irc_coord_labels = [re.sub(r"\s+", "", c) for c in hdr_coords]
                return
            if self._irc_in_table and "CONVERGENCE THRESHOLDS" in u:
                tvals = [_num(m.group()) for m in re.finditer(FLOAT, line)]
                tvals = [v for v in tvals if v is not None]
                if len(tvals) >= 1:
                    self._irc_tol_max_g = tvals[0]
                if len(tvals) >= 2:
                    self._irc_tol_rms_g = tvals[1]
                return
            if self._irc_in_table:
                rm_irc = _IRC_ROW_RE.match(line)
                if rm_irc:
                    st_no = int(rm_irc.group(1))
                    e_val = _num(rm_irc.group(2))
                    de_val = _num(rm_irc.group(3))
                    mg_val = _num(rm_irc.group(4))
                    rg_val = _num(rm_irc.group(5))
                    tail = rm_irc.group(6) or ""
                    if e_val is not None:
                        is_ts = "<= TS" in tail.upper() or bool(re.search(r"\bTS\b", tail.upper()))
                        tail_clean = re.sub(r"<=\s*TS.*$", "", tail, flags=re.I)
                        cvals = [_num(m.group()) for m in re.finditer(FLOAT, tail_clean)]
                        entry = {
                            "step": st_no,
                            "direction": "TS" if is_ts else self._irc_section,
                            "energy": e_val,
                            "de_kcal": de_val,
                            "max_grad": mg_val,
                            "rms_grad": rg_val,
                            "is_ts": is_ts,
                            "coords": [c for c in cvals if c is not None],
                        }
                        if self._irc_section == "FORWARD":
                            self._irc_forward.append(entry)
                            if self._irc_ts_energy is None and de_val is not None:
                                self._irc_ts_energy = e_val - de_val / KCAL
                        elif self._irc_section == "BACKWARD":
                            self._irc_backward.append(entry)
                        else:
                            self._irc_summary.append(entry)
                            if is_ts:
                                self._irc_ts_energy = e_val
                        return
                elif line.strip().startswith("---") or "TIMINGS" in u or "ORCA" in u:
                    self._irc_in_table = False
        if "IRC FORWARD STEP" in u or "IRC BACKWARD STEP" in u:
            mi = _IRC_STEP_RE.search(line)
            if mi:
                self._irc_legacy_dir = mi.group(1).upper()
                self._irc_legacy_step = int(mi.group(2))

        # 6. NEB / NEB-TS 状态机
        if "NEB SETTINGS" in u or "STARTING SECOND NEB OPTIMIZATION" in u or "NEB OPTIMIZATION" in u:
            self._neb_detected = True
        if "STARTING SECOND NEB OPTIMIZATION" in u:
            self._neb_stage = 2
        if "REACTANT:" in u:
            self._neb_ep_ctx = "reactant"
        elif "PRODUCT:" in u:
            self._neb_ep_ctx = "product"
        elif "CONVERGENCE PARAMETERS FOR REGULAR IMAGES" in u:
            self._neb_ep_ctx = "reg"
        elif "CONVERGENCE PARAMETERS FOR CLIMBING IMAGE" in u:
            self._neb_ep_ctx = "ci"
        elif self._neb_ep_ctx in ("reactant", "product") and "EH" in u and "E " in u:
            em_ep = re.search(r"E\s+\.{2,}\s*(" + FLOAT + r")", line)
            if em_ep:
                ev = _num(em_ep.group(1))
                if self._neb_ep_ctx == "reactant":
                    self._neb_reactant_e = ev
                else:
                    self._neb_product_e = ev
                self._neb_ep_ctx = None
        elif self._neb_ep_ctx in ("reg", "ci"):
            if "MAX(|FP|)" in u:
                v = _num(line.split("....")[-1].split()[0]) if "...." in line else None
                if v is not None:
                    self._neb_tol_max_fp = v
            elif "RMS(FP)" in u:
                v = _num(line.split("....")[-1].split()[0]) if "...." in line else None
                if v is not None:
                    self._neb_tol_rms_fp = v
            elif "MAX(|FCI|)" in u:
                v = _num(line.split("....")[-1].split()[0]) if "...." in line else None
                if v is not None:
                    self._neb_tol_max_fci = v
            elif "RMS(FCI)" in u:
                v = _num(line.split("....")[-1].split()[0]) if "...." in line else None
                if v is not None:
                    self._neb_tol_rms_fci = v
            elif not line.strip():
                self._neb_ep_ctx = None
        if "CONVERGENCE THRESHOLDS" in u and (self._neb_detected or self._has_neb_block):
            nums = [_num(m.group()) for m in re.finditer(FLOAT, line)]
            nums = [n for n in nums if n is not None]
            if len(nums) == 2:
                self._neb_tol_max_fci = nums[0]
                self._neb_tol_rms_fci = nums[1]
            elif len(nums) >= 4:
                self._neb_tol_max_fp, self._neb_tol_rms_fp, self._neb_tol_max_fci, self._neb_tol_rms_fci = nums[:4]
        if "LBFGS" in u or "FIRE" in u or "VPO" in u or "BFGS" in u:
            nm_it = _NEB_ITER_ROW_RE.match(line)
            if nm_it:
                self._neb_detected = True
                ed = _num(nm_it.group(3))
                self._neb_iters.append({
                    "stage": self._neb_stage,
                    "idx": len(self._neb_iters) + 1,
                    "iter": int(nm_it.group(1)),
                    "hei": int(nm_it.group(2)),
                    "e_diff_eh": ed,
                    "e_diff_kcal": (ed * KCAL) if ed is not None else None,
                    "max_fp": _num(nm_it.group(4)),
                    "rms_fp": _num(nm_it.group(5)),
                    "ds": _num(nm_it.group(6)),
                    "max_fci": _num(nm_it.group(7)),
                    "rms_fci": _num(nm_it.group(8)),
                    "is_ci": nm_it.group(7) is not None,
                })
                return
        if "PATH SUMMARY" in u and "IRC PATH SUMMARY" not in u:
            self._neb_in_summary = True
            self._neb_summary_saw_hdr = False
            return
        if self._neb_in_summary:
            if "STRAIGHT LINE DISTANCE" in u or "STATISTICS" in u or "MAXIMUM MEMORY" in u or "TIMINGS" in u:
                self._neb_in_summary = False
                return
            if "IMAGE" in u and "E(EH)" in u:
                self._neb_images = []
                self._neb_summary_has_dist = ("DIST" in u)
                self._neb_summary_saw_hdr = True
                return
            if getattr(self, "_neb_summary_saw_hdr", False) and line.strip().startswith("---"):
                self._neb_in_summary = False
                return
            if getattr(self, "_neb_summary_has_dist", True):
                im_row = _NEB_IMAGE_ROW_RE.match(line)
                if im_row:
                    e_im = _num(im_row.group(3))
                    if e_im is not None:
                        self._neb_images.append({
                            "image": int(im_row.group(1)),
                            "dist": _num(im_row.group(2)),
                            "energy": e_im,
                            "de_kcal": _num(im_row.group(4)),
                            "max_fp": _num(im_row.group(5)),
                            "rms_fp": _num(im_row.group(6)),
                            "is_ci": "CI" in (im_row.group(7) or "").upper(),
                            "is_ts": False,
                        })
                    return
            else:
                im_row2 = _NEB_IMAGE_NODIST_RE.match(line)
                if im_row2:
                    tag = im_row2.group(1).strip().upper()
                    e_im = _num(im_row2.group(2))
                    if e_im is not None:
                        is_ts = (tag == "TS") or ("<= TS" in (im_row2.group(6) or "").upper())
                        self._neb_images.append({
                            "image": len(self._neb_images) if is_ts else int(tag),
                            "label": "TS" if is_ts else tag,
                            "dist": None,
                            "energy": e_im,
                            "de_kcal": _num(im_row2.group(3)),
                            "max_fp": _num(im_row2.group(4)),
                            "rms_fp": _num(im_row2.group(5)),
                            "is_ci": "CI" in (im_row2.group(6) or "").upper(),
                            "is_ts": is_ts,
                        })
                    return

        # 7. Freq / NumFreq / IR Spectrum
        if "DISPLAC" in u and ("GRADIENT ON DISPLACED" in u or "DISPLACING" in u or "DISPLACEMENT " in u):
            dm = _NUMFREQ_DISP_RE.search(line)
            if dm:
                d_cur = int(dm.group(1) or dm.group(3) or dm.group(5))
                d_tot = dm.group(2) or dm.group(4) or dm.group(6)
                self._numfreq_seen.add(d_cur)
                if d_tot:
                    self._numfreq_total = int(d_tot)
                return
        if "VIBRATIONAL FREQUENCIES" in u and "THEORY" not in u:
            self._in_vib_freq = True
            self._freq_vals = []
            return
        if self._in_vib_freq:
            if "THE TOTAL NUMBER OF VIBRATIONS CONSIDERED IS" in u:
                em = re.search(r"considered is\s+(\d+)", line, re.I)
                if em:
                    self._freq_expected = int(em.group(1))
                self._in_vib_freq = False
                return
            if "NORMAL MODES" in u or "IR SPECTRUM" in u or "THERMOCHEMISTRY" in u:
                self._in_vib_freq = False
            else:
                fm_v = _FREQ_RE.match(line)
                if fm_v:
                    fv = _num(fm_v.group(2))
                    if fv is not None and abs(fv) >= 1.0:
                        self._freq_vals.append(fv)
                    return
        if line.strip() == "IR SPECTRUM":
            self._in_ir_spec = True
            self._ir_int_col = 3
            self._ir_peaks = []
            return
        if self._in_ir_spec:
            if _IR_HDR_RE.match(line):
                toks = [t.lower() for t in line.split()]
                if "int" in toks:
                    self._ir_int_col = toks.index("int")
                elif "t**2" in toks:
                    self._ir_int_col = toks.index("t**2")
                return
            if line.strip().startswith("*") or "RAMAN" in u or "THERMOCHEMISTRY" in u or "THE FIRST FREQUENCY" in u:
                self._in_ir_spec = False
            else:
                irm = _IR_ROW_RE.match(line)
                if irm:
                    nums = [_num(m.group()) for m in re.finditer(FLOAT, line)]
                    if len(nums) >= 3:
                        int_idx = min(self._ir_int_col, len(nums) - 1)
                        self._ir_peaks.append({
                            "mode": int(irm.group(1)),
                            "freq": nums[1],
                            "int_km": nums[int_idx],
                        })
                    return

        # 8. TD-DFT 激发态与吸收谱
        if "STATE " in u and "E=" in u and "EV" in u:
            sm_td = _STATE_RE.search(line)
            if sm_td:
                n_st = int(sm_td.group(1))
                ev = _num(sm_td.group(3))
                wl = (1239.841984 / ev) if (ev is not None and ev > 1e-6) else None
                self._tddft_states[n_st] = {
                    "state": n_st, "energy_ev": ev, "wavelength_nm": wl, "fosc": None,
                }
                return
        if "ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE" in u:
            self._in_tddft_abs = True
            self._tddft_abs_seen_row = False
            return
        if self._in_tddft_abs:
            am = _ABS_RE.match(line)
            if am:
                self._tddft_abs_seen_row = True
                n_st = int(am.group(3))
                ev = _num(am.group(5))
                wl = _num(am.group(7))
                fosc = _num(am.group(8))
                item = self._tddft_states.setdefault(
                    n_st, {"state": n_st, "energy_ev": ev, "wavelength_nm": None, "fosc": None}
                )
                if item["energy_ev"] is None and ev is not None:
                    item["energy_ev"] = ev
                item["wavelength_nm"] = wl
                item["fosc"] = fosc
                return
            if self._tddft_abs_seen_row and not line.strip():
                self._in_tddft_abs = False

        # 9. MD 轨迹监控
        if "STARTING MD LOOP FOR" in u:
            mlm = _MD_LOOP_RE.search(line)
            if mlm:
                self._md_planned_steps = int(mlm.group(1))
            self._has_md_block = True
            self._in_md_table = True
            self._md_steps = []
            return
        if "FINISHED MD RUN" in u:
            self._in_md_table = False
        elif self._in_md_table:
            parts = line.split()
            if len(parts) >= 8 and parts[0].isdigit():
                try:
                    step_num = int(parts[0])
                    t_fs = float(parts[1])
                    if len(parts) >= 9:
                        temp_k, e_kin, e_pot, e_tot = float(parts[5]), float(parts[6]), float(parts[7]), float(parts[8])
                    else:
                        temp_k, e_kin, e_pot, e_tot = float(parts[4]), float(parts[5]), float(parts[6]), float(parts[7])
                    self._md_steps.append({
                        "step": step_num, "time_fs": t_fs,
                        "temp_k": temp_k, "e_kin": e_kin, "e_pot": e_pot, "e_tot": e_tot,
                    })
                    return
                except ValueError:
                    pass
        if ("MOLECULAR DYNAMICS STEP" in u or "MD STEP" in u) and "TIME" not in u:
            mdm = _MD_STEP_HDR_RE.search(line)
            if mdm:
                self._has_md_block = True
                sn = int(mdm.group(1))
                self._cur_md_block = {
                    "step": sn, "time_fs": float(sn),
                    "temp_k": None, "e_kin": None, "e_pot": None, "e_tot": None,
                }
                self._md_steps.append(self._cur_md_block)
                return
        if self._cur_md_block is not None:
            if "TEMPERATURE" in u and ":" in line:
                v = _num(line.split(":")[-1].split()[0])
                if v is not None:
                    self._cur_md_block["temp_k"] = v
            elif "KINETIC ENERGY" in u and ":" in line:
                v = _num(line.split(":")[-1].split()[0])
                if v is not None:
                    self._cur_md_block["e_kin"] = v
            elif "POTENTIAL ENERGY" in u and ":" in line:
                v = _num(line.split(":")[-1].split()[0])
                if v is not None:
                    self._cur_md_block["e_pot"] = v
            elif "TOTAL ENERGY" in u and ":" in line and "EH" in u:
                v = _num(line.split(":")[-1].split()[0])
                if v is not None:
                    self._cur_md_block["e_tot"] = v

        # 10. 能量与 Opt 周期状态机
        opt_cyc_matched = False
        if "GEOMETRY OPTIMIZATION CYCLE" in u:
            m_cyc = _OPT_CYCLE_RE.search(line)
            if m_cyc:
                self._route_locked = True
                cyc_no = int(m_cyc.group(1))
                self._scf_opt_cycle = cyc_no
                self._scf_in_table = False
                self._cur_scf_block = None
                self._cur_opt = self._new_opt_cycle(cyc_no)
                self._cur_opt["energy"] = None
                self._opt_in_conv = False
                self._opt_quiet = 0
                if self._scan_steps and self._cur_scan_step is not None:
                    self._scan_steps[-1]["opt_cycles"] += 1
                opt_cyc_matched = True

        if not opt_cyc_matched:
            if "FINAL SINGLE POINT ENERGY" in line:
                em = _ENERGY_RE.search(line)
                if em:
                    e = _num(em.group(1))
                    if e is not None:
                        self._energies.append(e)
                        self._opt_latest_e = e
                        if self._cur_opt is not None:
                            self._cur_opt["energy"] = e
                        if self._scan_steps and self._cur_scan_step is not None:
                            self._scan_steps[-1]["energy"] = e
                        if self._irc_legacy_step is not None:
                            self._irc_legacy.append({
                                "step": self._irc_legacy_step,
                                "direction": self._irc_legacy_dir,
                                "energy": e,
                            })
                            self._irc_legacy_step = None
                        if self._irc_ts_energy is None and self._irc_section is None:
                            self._irc_ts_energy = e
            elif "Total Energy" in line and "Eh" in line:
                tm_e = _TOTAL_E_RE.search(line)
                if tm_e:
                    e = _num(tm_e.group(1))
                    if e is not None:
                        self._total_es.append(e)
                        self._opt_latest_e = e
                        if self._cur_opt is not None and self._cur_opt["energy"] is None:
                            self._cur_opt["energy"] = e

            if "GEOMETRY CONVERGENCE" in u:
                if self._cur_opt is None or self._cur_opt["criteria"]:
                    self._cur_opt = self._new_opt_cycle(None)
                    self._scf_opt_cycle = self._cur_opt["cycle"]
                    if self._scf_blocks and self._scf_blocks[-1]["opt_cycle"] is None:
                        self._scf_blocks[-1]["opt_cycle"] = self._cur_opt["cycle"]
                elif self._cur_opt["energy"] is None and self._opt_latest_e is not None:
                    self._cur_opt["energy"] = self._opt_latest_e
                self._opt_in_conv = True
                self._opt_quiet = 0
            elif self._opt_in_conv and self._cur_opt is not None:
                parsed = _parse_conv_row_flexible(line)
                if parsed is not None:
                    key, val, tol, ok = parsed
                    ratio = abs(val) / tol if tol > 0 else None
                    conv_flag = bool(ok) if ok is not None else (abs(val) <= tol)
                    self._cur_opt["criteria"][key] = {
                        "value": val,
                        "tol": tol,
                        "ratio": ratio,
                        "converged": conv_flag,
                    }
                    self._cur_opt["total_criteria"] = len(self._cur_opt["criteria"])
                    self._cur_opt["converged_count"] = sum(
                        1 for c in self._cur_opt["criteria"].values() if c["converged"]
                    )
                    self._cur_opt["all_converged"] = (
                        self._cur_opt["total_criteria"] >= 4
                        and self._cur_opt["converged_count"] == self._cur_opt["total_criteria"]
                    )
                    self._opt_quiet = 0
                elif line.strip().startswith(".....") or "Max(Bonds)" in line:
                    self._opt_in_conv = False
                else:
                    self._opt_quiet += 1
                    if self._opt_quiet >= 5 and self._cur_opt["criteria"]:
                        self._opt_in_conv = False

            if self._cur_opt is not None and "TRUST RADIUS" in u and "INITIAL TRUST RADIUS" not in u:
                tm = _TRUST_RE.search(line)
                if tm:
                    tr = _num(tm.group(1))
                    if tr is not None:
                        self._cur_opt["trust_radius"] = tr

        # 11. SCF 状态机与收敛阈值捕获
        hit_tol = _extract_scf_tol_from_line(line, u, self._scf_active_tols)
        if hit_tol is not None:
            if self._cur_scf_block is not None:
                self._cur_scf_block["tols"][hit_tol] = self._scf_active_tols[hit_tol]
            elif self._scf_blocks and "LAST " in u:
                self._scf_blocks[-1]["tols"][hit_tol] = self._scf_active_tols[hit_tol]
            return
        if opt_cyc_matched:
            return
        if "SCF ITERATIONS" in u and "TIMING" not in u:
            self._route_locked = True
            self._scf_in_table = False
            if self._cur_scf_block is None or self._cur_scf_block["rows"]:
                self._cur_scf_block = None
            self._scf_algo = "DIIS"
            return
        if "S-O-S-C-F" in u or "INITIALIZING SOSCF" in u:
            self._scf_algo = "SOSCF"
            return
        if "K-D-I-I-S" in u:
            self._scf_algo = "KDIIS"
            return
        if "T-R-A-H" in u or "TRAH-SCF" in u:
            self._scf_algo = "TRAH"
            return
        if "SMARTSCF" in u or "SMART-SCF" in u:
            self._scf_algo = "SmartSCF"
            return
        if "D-I-I-S" in u or "TURNING ON AO-DIIS" in u:
            self._scf_algo = "DIIS"
            return

        if ("ITER" in u) and ("ENERGY" in u) and ("DELTA-E" in u or "DELTAE" in u):
            col_map, hdr_algo = _map_scf_header(line)
            self._scf_col_map = col_map
            if hdr_algo == "SOSCF":
                self._scf_algo = "SOSCF"
            elif "DIISErr" in line or "[F,P]" in line:
                self._scf_algo = "DIIS"
            self._scf_in_table = True
            if self._cur_scf_block is None:
                self._start_scf_block()
            return

        if any(
            m in u
            for m in (
                "SCF CONVERGED AFTER",
                "TOTAL SCF ENERGY",
                "FINAL SINGLE POINT ENERGY",
                "ORBITAL ENERGIES",
                "=> NOW LEAVING",
                "SCF NOT CONVERGED",
            )
        ):
            self._scf_in_table = False
            if self._cur_scf_block is not None:
                m_conv = _SCF_CONV_RE.search(line)
                if m_conv:
                    self._cur_scf_block["converged"] = True
                    self._cur_scf_block["converged_cycles"] = int(m_conv.group(1))
            return

        if "<S**2>" in u or "IDEAL VALUE S*(S+1)" in u or "DEVIATION" in u:
            m1 = _S2_EXP_RE.search(line)
            if m1:
                v = _num(m1.group(1))
                self._fallback_s2 = v
                if self._cur_scf_block is not None:
                    self._cur_scf_block["spin_s2"] = v
                return
            m2 = _S2_IDEAL_RE.search(line)
            if m2:
                v = _num(m2.group(1))
                self._fallback_s2_ideal = v
                if self._cur_scf_block is not None:
                    self._cur_scf_block["spin_ideal"] = v
                return
            m3 = _S2_DEV_RE.search(line)
            if m3:
                v = _num(m3.group(1))
                self._fallback_s2_dev = v
                if self._cur_scf_block is not None and self._cur_scf_block["spin_s2"] is not None and self._cur_scf_block["spin_dev"] is None:
                    self._cur_scf_block["spin_dev"] = v
                return

        if not self._scf_in_table:
            return

        rm = _SCF_ROW_RE.match(line)
        if not rm:
            return
        it = int(rm.group(1))
        energy = _num(rm.group(2))
        if energy is None:
            return
        if self._cur_scf_block is None or (
            self._cur_scf_block["rows"] and it <= self._cur_scf_block["rows"][-1]["iter"]
        ):
            self._start_scf_block()
        rest = line[rm.end():].split()
        vals: dict[str, float | None] = {}
        for col_name, raw_v in zip(self._scf_col_map, rest):
            vals[col_name] = _num(raw_v)
        diis_err = vals.get("diis_err")
        max_grad = vals.get("max_grad")
        rms_dp = vals.get("rms_dp")
        max_dp = vals.get("max_dp")
        residual = diis_err if diis_err is not None else (
            max_grad if max_grad is not None else rms_dp
        )
        row = {
            "iter": it,
            "energy": energy,
            "delta_e": vals.get("delta_e"),
            "rms_dp": rms_dp,
            "max_dp": max_dp,
            "diis_err": diis_err,
            "max_grad": max_grad,
            "damp": vals.get("damp"),
            "time_sec": vals.get("time_sec"),
            "algo": self._scf_algo,
            "residual": residual,
        }
        assert self._cur_scf_block is not None
        self._cur_scf_block["rows"].append(row)
        if self._scan_steps and self._cur_scan_step is not None:
            self._scan_steps[-1]["scf_iters"] = self._scan_steps[-1].get("scf_iters", 0) + 1
        if self._scf_algo not in self._cur_scf_block["algos"]:
            self._cur_scf_block["algos"].append(self._scf_algo)

    def feed(self, chunk: str) -> None:
        if not chunk:
            return
        data = self._line_buf + chunk
        self._line_buf = ""
        # 若块尾恰好落在 \r 上，暂留到下一块避免 \r\n 跨块切分出虚假空行
        if data.endswith("\r"):
            self._line_buf = "\r"
            data = data[:-1]
            if not data:
                return
        lines = data.splitlines(keepends=True)
        for ln in lines:
            if ln.endswith(("\n", "\r")):
                self._process_line(ln.rstrip("\r\n"))
            else:
                self._line_buf = ln + self._line_buf

    def snapshot(self, task_hint: str | None = None, *, flush_tail: bool = False) -> dict:
        if flush_tail and self._line_buf:
            tail = self._line_buf.rstrip("\r\n")
            self._line_buf = ""
            if tail:
                self._process_line(tail)

        route = " ".join(self._route_lines).strip() or None
        route_task = detect_task(route)
        hint_task = detect_task(task_hint)
        has_irc = (
            route_task == "irc"
            or hint_task == "irc"
            or self._has_irc_block
            or bool(self._irc_forward or self._irc_backward or self._irc_summary or self._irc_legacy)
            or self._irc_converged
        )
        has_neb = (
            route_task == "neb"
            or hint_task == "neb"
            or self._has_neb_block
            or self._neb_detected
            or bool(self._neb_iters or self._neb_images)
            or self._neb_converged
        )
        has_scan = (
            route_task == "scan"
            or hint_task == "scan"
            or self._has_scan_block
            or self._has_paras_block
            or bool(self._scan_steps or self._scan_summary)
            or self._scan_done
        )
        has_md = (
            route_task == "md"
            or hint_task == "md"
            or self._has_md_block
            or bool(self._md_steps)
        )
        has_tddft = (
            route_task == "tddft"
            or hint_task == "tddft"
            or self._has_tddft_block
            or bool(self._tddft_states)
        )
        has_freq = (
            route_task == "freq"
            or hint_task == "freq"
            or bool(self._freq_vals or self._ir_peaks or self._numfreq_seen)
            or bool(route and re.search(r"\b(?:NUMFREQ|ANFREQ|FREQ)\b", route.upper()))
        )
        raw_cycles = self._opt_cycles
        if has_irc:
            task = "irc"
        elif has_neb:
            task = "neb"
        elif has_scan:
            task = "scan"
        elif has_md:
            task = "md"
        elif route_task == "opt" or hint_task == "opt" or raw_cycles:
            task = "opt"
        elif has_tddft:
            task = "tddft"
        elif has_freq:
            task = "freq"
        else:
            task = route_task or hint_task or "sp"

        nprocs = self._nprocs
        if route:
            mpal = _NPROCS_PAL_RE.search(route)
            if mpal:
                nprocs = int(mpal.group(1))
        job_meta = {
            "nprocs": nprocs,
            "maxcore_mb": self._maxcore_mb,
            "n_atoms": self._n_atoms,
            "charge": self._charge,
            "mult": self._mult,
        }

        scf_blocks = [b for b in self._scf_blocks if b["rows"]]
        scf_history = [
            {
                "index": b["index"],
                "opt_cycle": b["opt_cycle"],
                "iters": len(b["rows"]),
                "converged": b["converged"],
                "final_energy": b["rows"][-1]["energy"] if b["rows"] else None,
                "algos": list(b["algos"]),
                "spin_s2": b["spin_s2"],
            }
            for b in scf_blocks
        ]

        spin = {"s2": None, "ideal": None, "deviation": None}
        for b in reversed(scf_blocks):
            if b["spin_s2"] is not None:
                spin = {
                    "s2": b["spin_s2"],
                    "ideal": b["spin_ideal"],
                    "deviation": b["spin_dev"],
                }
                break
        if spin["s2"] is None and self._fallback_s2 is not None:
            spin = {
                "s2": self._fallback_s2,
                "ideal": self._fallback_s2_ideal,
                "deviation": self._fallback_s2_dev,
            }

        # 绝不原地修改 self._opt_cycles 内部状态，仅在快照副本上派生态能量差与 SCF 步数
        resolved_blocks: list[dict] = []
        for b in scf_blocks:
            bc = dict(b, rows=list(b["rows"]), algos=list(b["algos"]))
            bc["tols"] = resolve_scf_tolerances(b.get("tols"), route=route, task=task)
            resolved_blocks.append(bc)
        scf_blocks = resolved_blocks
        scf = scf_blocks[-1]["rows"] if scf_blocks else []
        latest_scf_block = scf_blocks[-1] if scf_blocks else None
        scf_tols = (
            dict(latest_scf_block["tols"])
            if latest_scf_block and latest_scf_block.get("tols")
            else resolve_scf_tolerances(self._scf_active_tols, route=route, task=task)
        )
        prev_e: float | None = None
        last_ec_tol: float | None = None
        for cyc in raw_cycles:
            ec = cyc["criteria"].get("energy_change")
            if ec and ec.get("tol"):
                last_ec_tol = ec["tol"]
        scf_by_cycle: dict[int, int] = {}
        for b in scf_blocks:
            oc = b["opt_cycle"]
            if oc is not None:
                scf_by_cycle[oc] = scf_by_cycle.get(oc, 0) + len(b["rows"])
        opt_cycles: list[dict] = []
        for raw in raw_cycles:
            crit = dict(raw["criteria"])
            cyc = dict(raw)
            cyc["criteria"] = crit
            e = cyc.get("energy")
            if e is not None and prev_e is not None:
                de = e - prev_e
                cyc["delta_e_eh"] = de
                cyc["delta_e_kcal"] = de * KCAL
                if "energy_change" not in crit and last_ec_tol:
                    crit["energy_change"] = {
                        "value": de,
                        "tol": last_ec_tol,
                        "ratio": abs(de) / last_ec_tol,
                        "converged": abs(de) <= last_ec_tol,
                    }
                    cyc["total_criteria"] = len(crit)
                    cyc["converged_count"] = sum(
                        1 for c in crit.values() if c["converged"]
                    )
            if e is not None:
                prev_e = e
            cyc["scf_iters"] = scf_by_cycle.get(cyc["cycle"])
            opt_cycles.append(cyc)

        # 多任务组装（IRC / Scan / NEB / Freq / TD-DFT / MD），不原地改内部状态
        if self._irc_summary:
            irc_path = [dict(p) for p in self._irc_summary]
            for i_p, pt in enumerate(irc_path, 1):
                pt["idx"] = i_p
                pt["label"] = "TS" if pt.get("is_ts") else f"#{pt['step']}"
        elif self._irc_forward or self._irc_backward:
            irc_path = []
            for pt in reversed(self._irc_backward):
                d = dict(pt)
                d["label"] = f"B{pt['step']}"
                irc_path.append(d)
            if self._irc_ts_energy is not None:
                irc_path.append({
                    "step": 0, "direction": "TS", "energy": self._irc_ts_energy,
                    "de_kcal": 0.0, "max_grad": None, "rms_grad": None,
                    "is_ts": True, "coords": [], "label": "TS",
                })
            for pt in self._irc_forward:
                d = dict(pt)
                d["label"] = f"F{pt['step']}"
                irc_path.append(d)
            for i_p, pt in enumerate(irc_path, 1):
                pt["idx"] = i_p
        else:
            irc_path = []
            for i_p, pt in enumerate(self._irc_legacy, 1):
                d = dict(pt)
                d["idx"] = i_p
                d["label"] = f"{(pt.get('direction') or 'S')[0]}{pt['step']}"
                irc_path.append(d)
        irc_data = {
            "forward": [dict(x) for x in self._irc_forward],
            "backward": [dict(x) for x in self._irc_backward],
            "summary": [dict(x) for x in self._irc_summary],
            "path": irc_path,
            "coord_labels": list(self._irc_coord_labels),
            "tol_max_g": self._irc_tol_max_g,
            "tol_rms_g": self._irc_tol_rms_g,
            "ts_energy": self._irc_ts_energy,
            "direction": self._irc_direction,
            "converged": self._irc_converged,
        }

        scan_steps_out = [dict(s) for s in self._scan_steps]
        if self._scan_summary and not scan_steps_out:
            scan_steps_out = [
                {
                    "step": s["step"],
                    "coord_val": s["coord_val"],
                    "energy": s["energy"],
                    "opt_cycles": 0,
                    "scf_iters": 0,
                    "converged": True,
                }
                for s in self._scan_summary
            ]
        elif self._scan_summary and len(self._scan_summary) == len(scan_steps_out):
            for st_d, sum_d in zip(scan_steps_out, self._scan_summary):
                if st_d.get("coord_val") is None:
                    st_d["coord_val"] = sum_d.get("coord_val")
                if sum_d.get("energy") is not None:
                    st_d["energy"] = sum_d.get("energy")
        scan_opt_by_step: dict[int, list[dict]] = {}
        for cyc in opt_cycles:
            ss = cyc.get("scan_step")
            if ss is not None:
                scan_opt_by_step.setdefault(int(ss), []).append(cyc)
        scan_data = {
            "mode": self._scan_mode,
            "coord_label": self._scan_coord_label,
            "total_steps": self._scan_planned_steps or (len(scan_steps_out) if self._scan_done else None),
            "steps": scan_steps_out,
            "summary": [dict(s) for s in self._scan_summary],
            "opt_cycles_by_step": scan_opt_by_step,
            "done": self._scan_done,
        }

        neb_data = {
            "stage": self._neb_stage,
            "reactant_e": self._neb_reactant_e,
            "product_e": self._neb_product_e,
            "tol_max_fp": self._neb_tol_max_fp,
            "tol_rms_fp": self._neb_tol_rms_fp,
            "tol_max_fci": self._neb_tol_max_fci,
            "tol_rms_fci": self._neb_tol_rms_fci,
            "iters": [dict(x) for x in self._neb_iters],
            "images": [dict(x) for x in self._neb_images],
            "converged": self._neb_converged,
        }

        freq_vals = list(self._freq_vals)
        freq_dict = {
            "found": len(freq_vals),
            "imaginary": sum(1 for f in freq_vals if f < -0.5),
            "frequencies": freq_vals,
            "expected": self._freq_expected,
            "numfreq_done": len(self._numfreq_seen),
            "numfreq_total": self._numfreq_total,
            "ir_peaks": [dict(p) for p in self._ir_peaks],
        }
        tddft_list = [dict(self._tddft_states[k]) for k in sorted(self._tddft_states)]
        md_data = {
            "steps": [dict(x) for x in self._md_steps],
            "planned_steps": self._md_planned_steps,
        }

        energies = self._energies
        energy = energies[-1] if energies else (self._total_es[-1] if self._total_es else None)
        if energy is None and scf:
            energy = scf[-1]["energy"]
        delta_e_kcal = (energies[-1] - energies[-2]) * KCAL if len(energies) >= 2 else None

        overall_converged = bool(
            self._converged
            if task != "scan"
            else (self._scan_done or (self._terminated and scan_steps_out))
        )

        return {
            "task": task,
            "has_freq": has_freq,
            "has_tddft": has_tddft,
            "route": route,
            "version": self._version,
            "energies": list(energies),
            "energy": energy,
            "delta_e_kcal": delta_e_kcal,
            "n_energy": len(energies),
            "scf_iterations": scf[-1]["iter"] if scf else 0,
            "scf": scf,
            "scf_blocks": scf_blocks,
            "scf_tols": scf_tols,
            "scf_history": scf_history,
            "scf_converged": bool(latest_scf_block and latest_scf_block["converged"]),
            "opt_cycles": opt_cycles,
            "freq": freq_dict,
            "tddft": tddft_list,
            "scan": scan_steps_out,
            "scan_data": scan_data,
            "neb": neb_data["iters"],
            "neb_data": neb_data,
            "irc": irc_path,
            "irc_data": irc_data,
            "md_data": md_data,
            "spin": spin,
            "job_meta": job_meta,
            "memory": list(self._memory),
            "memory_mb": self._memory_mb,
            "maxcore_mb": self._maxcore_mb,
            "module_times": [],
            "total_run_time": self._total_run_time,
            "converged": overall_converged,
            "terminated": self._terminated,
            "error_terminated": self._error_terminated,
            "warnings": [],
            "errors": [],
            "stages": [],
            "current_stage": "",
            "milestones": [],
        }


class OutMonitor:
    """增量读 .out：只读新增字节 + 增量流式解码 + 增量核心状态机（百兆轨迹 O(ΔN) 零卡顿）。

    每 tick 调用 read_new()（返回是否读到新数据），再用 .text / .snapshot()
    取当前内容与解析结果。支持文件截断/覆盖重置，自动探测 UTF-8 / UTF-16。
    """

    _READ_CHUNK_BYTES = 1024 * 1024  # 1 MB 分片读取，避免大积压单次分配峰值

    def __init__(self, path: str, *, tail_limit: int | None = None):
        self.path = str(path)
        self.tail_limit = tail_limit
        self._retained = 0
        self.offset = 0
        self._encoding: str | None = None
        self._decoder = None
        self._pending_bytes = b""
        self._file_id: tuple[int, int] | None = None
        self._last_mtime_ns: int = -1
        self._head_sample: bytes = b""
        self._chunks: list[str] = []
        self._text = ""
        self._text_dirty = False
        self._total_chars = 0
        self._delta_chunks: list[str] = []
        self._delta_chars = 0
        self._was_reset_log = False
        self._inc = _IncrementalCoreParser()
        self._cached_snap: dict | None = None
        self._cached_offset: int = -1
        self._cached_hint: str | None = None
        self._cached_details: bool = True

    @staticmethod
    def _detect_encoding(head: bytes) -> str:
        if head[:2] == b"\xff\xfe" or head[:2] == b"\xfe\xff":
            return "utf-16"
        odd = head[1::2]
        if odd and sum(b == 0 for b in odd) >= max(1, len(odd) // 3):
            return "utf-16-le"
        even = head[0::2]
        if even and sum(b == 0 for b in even) >= max(1, len(even) // 3):
            return "utf-16-be"
        return "utf-8"

    def reset(self) -> None:
        self.offset = 0
        self._encoding = None
        self._decoder = None
        self._pending_bytes = b""
        self._file_id = None
        self._last_mtime_ns = -1
        self._head_sample = b""
        self._chunks.clear()
        self._retained = 0
        self._text = ""
        self._text_dirty = False
        self._total_chars = 0
        self._delta_chunks.clear()
        self._delta_chars = 0
        self._was_reset_log = True
        self._inc.reset()
        self._cached_snap = None
        self._cached_offset = -1

    def read_new(self, *, cancelled=None, max_bytes=None) -> bool:
        if not os.path.isfile(self.path):
            return False
        try:
            st = os.stat(self.path)
        except OSError:
            return False
        size = st.st_size
        fid = (st.st_dev, st.st_ino)
        mtime_ns = getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))
        was_reset = False

        if size < self.offset:
            self.reset()
            was_reset = True
        elif self.offset > 0 and self._file_id is not None and fid != self._file_id:
            # 文件被同名原子替换（新 inode）
            self.reset()
            was_reset = True
        elif self.offset > 0 and self._head_sample and mtime_ns != self._last_mtime_ns:
            # 检测覆盖重写后恰巧 >= 原长度的等长/更长替换
            try:
                with open(self.path, "rb") as fh_chk:
                    cur_head = fh_chk.read(len(self._head_sample))
                if cur_head != self._head_sample:
                    self.reset()
                    was_reset = True
            except OSError:
                return False

        self._file_id = fid
        self._last_mtime_ns = mtime_ns
        if size <= self.offset:
            return was_reset

        remaining = size - self.offset
        if max_bytes is not None:
            remaining = min(remaining, max_bytes)
        read_any = False
        try:
            with open(self.path, "rb") as fh:
                fh.seek(self.offset)
                while remaining > 0:
                    if cancelled is not None and cancelled():
                        return read_any
                    chunk = fh.read(min(remaining, self._READ_CHUNK_BYTES))
                    if not chunk:
                        break
                    if self.offset == 0 and not self._head_sample:
                        self._head_sample = chunk[:256]
                    self.offset += len(chunk)
                    remaining -= len(chunk)
                    read_any = True
                    if self._encoding is None:
                        self._pending_bytes += chunk
                        # 至少等待 2 字节再判定 UTF-16 BOM，避免首包 1 字节永久误锁为 UTF-8
                        if len(self._pending_bytes) < 2:
                            continue
                        self._encoding = self._detect_encoding(self._pending_bytes[:64])
                        self._decoder = codecs.getincrementaldecoder(self._encoding)(errors="replace")
                        chunk = self._pending_bytes
                        self._pending_bytes = b""
                    decoded = self._decoder.decode(chunk, final=False)
                    if decoded:
                        self._chunks.append(decoded)
                        self._retained += len(decoded)
                        if self.tail_limit and self._retained > self.tail_limit * 2:
                            self._chunks = ["".join(self._chunks)[-self.tail_limit:]]
                            self._retained = self.tail_limit
                            self._text = ""
                        self._delta_chunks.append(decoded)
                        self._delta_chars += len(decoded)
                        if self._delta_chars > 280_000:
                            tail = "".join(self._delta_chunks)[-240_000:]
                            self._delta_chunks = [tail]
                            self._delta_chars = len(tail)
                            self._was_reset_log = True
                        self._total_chars += len(decoded)
                        self._text_dirty = True
                        self._inc.feed(decoded)
                        self._cached_snap = None
        except OSError:
            return was_reset or read_any
        return was_reset or read_any

    @property
    def total_chars(self) -> int:
        if self._total_chars == 0 and self._pending_bytes and self._pending_bytes not in (b"\xff", b"\xfe"):
            return len(self._pending_bytes.decode("utf-8", errors="replace"))
        return self._total_chars

    def consume_log_delta(self) -> tuple[str, int, bool]:
        """返回自上次消费以来的 (新增文本 delta, 当前总字符数, 是否发生过文件重置)，避免百兆全文拼接。"""
        was_rst = self._was_reset_log
        self._was_reset_log = False
        if not self._delta_chunks:
            if self._total_chars == 0 and self._pending_bytes and self._pending_bytes not in (b"\xff", b"\xfe"):
                s = self._pending_bytes.decode("utf-8", errors="replace")
                return s, len(s), was_rst
            return "", self._total_chars, was_rst
        delta = "".join(self._delta_chunks)
        self._delta_chunks.clear()
        self._delta_chars = 0
        return delta, self._total_chars, was_rst

    @property
    def tail_text(self) -> str:
        if self._text_dirty:
            self._text = "".join(self._chunks)
            self._chunks = [self._text] if self._text else []
            self._text_dirty = False
        if not self._text and self._pending_bytes:
            if self._pending_bytes in (b"\xff", b"\xfe"):
                return ""
            return self._pending_bytes.decode("utf-8", errors="replace")
        return self._text

    @property
    def text(self) -> str:
        if self._retained >= self._total_chars:
            return self.tail_text
        with open(self.path, "rb") as source:
            return source.read(self.offset).decode(self._encoding or "utf-8", errors="replace")

    def snapshot(self, task_hint: str | None = None, *, include_details: bool = True) -> dict:
        if (
            self._cached_snap is not None
            and self._cached_offset == self.offset
            and self._cached_hint == task_hint
            and (self._cached_details or not include_details)
        ):
            return self._cached_snap
        if include_details:
            snap = parse_snapshot(self.text, task_hint=task_hint, include_details=True)
        else:
            snap = self._inc.snapshot(task_hint=task_hint)
        self._cached_snap = snap
        self._cached_offset = self.offset
        self._cached_hint = task_hint
        self._cached_details = bool(include_details)
        return snap
