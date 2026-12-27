"""Shared optimization and reaction-path records for ORCA and Gaussian output."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable
from core.cancellation import checkpoint, parsing_checkpoint

FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"

METRICS = ("energy_change", "rms_gradient", "max_gradient", "rms_step", "max_step")


@dataclass
class Step:
    energy: float | None = None
    values: dict[str, float] = field(default_factory=dict)
    targets: dict[str, float] = field(default_factory=dict)
    converged: dict[str, bool] = field(default_factory=dict)
    opt_cycle: int | None = None


@dataclass
class Result:
    program: str
    version: str | None
    steps: list[Step]
    frequencies: list[float]
    converged: bool
    terminated: bool
    source: str
    kind: str = "opt"            # "opt" | "ts" | "irc"
    ts_index: int | None = None  # IRC: TS 在 steps 里的下标
    is_ts: bool = False
    memory_modules: list[dict] = field(default_factory=list)
    maxcore_mb: float | None = None
    coordinates: list[float] = field(default_factory=list)
    coordinate_label: str | None = None
    trajectory_name: str | None = None
    neb_converged: bool = False

    def to_dict(self) -> dict:
        imag = [f for f in self.frequencies if f < -5.0]
        return {
            "schema_version": 1,
            "program": self.program,
            "version": self.version,
            "source": self.source,
            "kind": self.kind,
            "is_ts": self.is_ts,
            "ts_index": self.ts_index,
            "steps": [
                {
                    "energy": s.energy,
                    "values": s.values,
                    "targets": s.targets,
                    "converged": s.converged,
                    "opt_cycle": s.opt_cycle,
                }
                for s in self.steps
            ],
            "converged": self.converged,
            "terminated": self.terminated,
            "frequencies": self.frequencies,
            "imag_frequencies": imag,
            "memory_modules": self.memory_modules,
            "maxcore_mb": self.maxcore_mb,
            "coordinates": self.coordinates,
            "coordinate_label": self.coordinate_label,
            "trajectory_name": self.trajectory_name,
            "neb_converged": self.neb_converged,
        }


def number(text: str) -> float:
    return float(text.replace("D", "E").replace("d", "e"))


def detect_program(text: str) -> tuple[str, str | None]:
    orca = re.search(r"Program Version\s+([^\s]+)", text, re.I)
    if orca or re.search(r"\*\s*O\s+R\s+C\s+A\s*\*", text):
        return "ORCA", orca.group(1) if orca else None
    gau = re.search(r"Gaussian\s+(\d+)\s*,\s*Revision\s+([^,\r\n]+)", text, re.I)
    if gau:
        return "Gaussian", f"{gau.group(1)} Rev {gau.group(2).strip()}"
    gau = re.search(r"Gaussian\s+(\d+)\s*:\s*\S*-G\d+Rev([^\s]+)", text, re.I)
    if gau:
        return "Gaussian", f"{gau.group(1)} Rev {gau.group(2).strip()}"
    gau = re.search(r"This is part of the Gaussian\(R\)\s+(\d+)\s+program", text, re.I)
    if gau or "Entering Gaussian System" in text or "Gaussian, Inc." in text:
        return "Gaussian", gau.group(1) if gau else None
    # 收敛表比扩展名更可靠
    if re.search(r"Geometry convergence", text, re.I):
        return "ORCA", None
    if re.search(r"Maximum Force\s+" + FLOAT + r"\s+" + FLOAT, text, re.I):
        return "Gaussian", None
    raise ValueError("not recognized as an ORCA or Gaussian output file")


def metric_key(label: str) -> str | None:
    s = re.sub(r"[._-]+", " ", label.lower())
    s = re.sub(r"\s+", " ", s).strip()
    if "energy" in s and ("change" in s or "delta" in s):
        return "energy_change"
    if "rms" in s and ("grad" in s or "force" in s):
        return "rms_gradient"
    if ("max" in s or "maximum" in s) and ("grad" in s or "force" in s):
        return "max_gradient"
    if "rms" in s and ("step" in s or "displacement" in s or "disp" in s):
        return "rms_step"
    if ("max" in s or "maximum" in s) and ("step" in s or "displacement" in s or "disp" in s):
        return "max_step"
    return None


def parse_table_row(line: str) -> tuple[str, float, float, bool | None] | None:
    nums = list(re.finditer(FLOAT, line))
    if len(nums) < 2:
        return None
    label = line[: nums[0].start()].strip(" .:|")
    key = metric_key(label)
    if not key:
        return None
    value, target = number(nums[0].group()), number(nums[1].group())
    tail = line[nums[1].end():].upper()
    conv = True if re.search(r"\bYES\b", tail) else False if re.search(r"\bNO\b", tail) else None
    return key, value, target, conv


def last_energy_from_line(line: str, program: str) -> float | None:
    from core.orca_syntax import ECHO, ENERGY
    if ECHO.match(line):
        return None
    patterns: Iterable[str]
    if program == "ORCA":
        patterns = (
            ENERGY,
            r"Total Energy\s*:\s*(" + FLOAT + r")\s+Eh",
        )
    else:
        patterns = (
            r"SCF Done:\s+E\([^)]*\)\s*=\s*(" + FLOAT + r")",
            r"(?:EUMP2|EUMP3|EUMP4|CCSD\(T\)|E\(CORR\))\s*=\s*(" + FLOAT + r")",
            r"ONIOM:\s+extrapolated energy\s*=\s*(" + FLOAT + r")",
        )
    for pattern in patterns:
        match = re.search(pattern, line, re.I)
        if match:
            return number(match.group(1))
    return None


def parse_irc_summary(text: str) -> tuple[list[Step], int | None]:
    """``IRC PATH SUMMARY`` → 逐点能量（Step 列表）+ TS 下标。"""
    i = text.find("IRC PATH SUMMARY")
    if i < 0:
        return [], None
    row_re = re.compile(
        r"^\s*(\d+)\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+("
        + FLOAT + r")\s+(" + FLOAT + r")")
    steps: list[Step] = []
    ts_index = None
    for line in text[i:i + 400_000].splitlines():
        m = row_re.match(line)
        if not m:
            if steps:
                break
            continue
        steps.append(Step(energy=number(m.group(2)),
                          values={"energy_change": number(m.group(3)),
                                  "max_gradient": number(m.group(4)),
                                  "rms_gradient": number(m.group(5))}))
        if "<= TS" in line:
            ts_index = len(steps) - 1
    return steps, ts_index


def _parse_path_table(text: str, kind: str) -> tuple[list[Step], list[float]]:
    if kind == "scan":
        header = re.compile(r"^[ \t]*The Calculated Surface using the 'Actual Energy'\s*$", re.M | re.I)
        row = re.compile(r"^\s*(" + FLOAT + r")\s+(" + FLOAT + r")\s*$")
    else:
        header = re.compile(r"^\s*Image\s+Dist\.\(Ang\.\)\s+E\(Eh\).*?$", re.M | re.I)
        row = re.compile(r"^\s*\d+\s+(" + FLOAT + r")\s+(" + FLOAT + r")\s+")
    headers = list(header.finditer(text))
    for match in reversed(headers):
        steps, coords = [], []
        for line in text[match.end():].splitlines():
            if found := row.match(line):
                coords.append(number(found[1]))
                markers = {"climbing_image": 1.0} if "<= CI" in line else {}
                steps.append(Step(energy=number(found[2]), values=markers))
            elif steps:
                return steps, coords
            elif line.strip():
                break
        if steps:
            return steps, coords
    return [], []


def _detect_is_ts(text: str, program: str) -> bool:
    """准确识别过渡态优化（避免被 ORCA 版权致谢栏中的 `NEB-TS` 字样误判）。"""
    if program == "ORCA":
        if re.search(
            r"^(?:\|\s*\d+>\s*)?!.*\b(?:[CZ]?OPT\s*TS|NEB-TS)\b",
            text,
            re.I | re.M,
        ):
            return True
        if re.search(
            r"^\|\s*\d+>\s*(?:TS_Mode|OptTS)\b",
            text,
            re.I | re.M,
        ):
            return True
        if re.search(r"^\s*\*+\s*TRANSITION\s+STATE\s+OPTIMIZATION\b", text, re.I | re.M):
            return True
        return False

    if re.search(
        r"^\s*#[^\r\n]*\bOpt\s*=\s*(?:\([^)]*\b(?:TS|QST2|QST3)\b|(?:TS|QST2|QST3)\b)",
        text,
        re.I | re.M,
    ):
        return True
    return False


def parse_output(text: str, source: str = "", *, orca=False) -> Result:
    if orca:
        version_match = re.search(r"Program Version\s+(\S+)", text, re.I)
        program, version = "ORCA", version_match[1] if version_match else None
    else:
        program, version = detect_program(text)
    from core.orca_syntax import runtime
    lines = runtime(text).splitlines()
    steps: list[Step] = []
    latest_energy: float | None = None
    in_table = False
    current: Step | None = None
    quiet = 0
    cycle = 0

    for ordinal, line in enumerate(lines):
        if ordinal % 1024 == 0:
            checkpoint()
        if program == "ORCA":
            upper = line.upper()
            cycle += upper.count("GEOMETRY OPTIMIZATION CYCLE")
            if not in_table and "ENERGY" not in upper and "GEOMETRY CONVERGENCE" not in upper:
                continue
        energy = last_energy_from_line(line, program) if program != "ORCA" or "ENERGY" in upper else None
        if energy is not None:
            latest_energy = energy

        header = (
            "GEOMETRY CONVERGENCE" in upper
            if program == "ORCA"
            else re.search(r"Item\s+Value\s+Threshold\s+Converged\?", line, re.I)
        )
        if header:
            if current and current.values:
                steps.append(current)
            current = Step(energy=latest_energy, opt_cycle=cycle or None)
            in_table = True
            quiet = 0
            continue

        if in_table and current is not None:
            row = parse_table_row(line)
            if row:
                key, value, target, conv = row
                current.values[key] = value
                current.targets[key] = target
                if conv is not None:
                    current.converged[key] = conv
                quiet = 0
            else:
                quiet += 1
                if quiet >= 4 and current.values:
                    steps.append(current)
                    current = None
                    in_table = False
    if current and current.values:
        steps.append(current)

    irc_steps, ts_index = parse_irc_summary(text)
    is_ts = _detect_is_ts(text, program)
    kind = "irc" if irc_steps else ("ts" if is_ts else "opt")
    if irc_steps:
        steps = irc_steps
    coordinates = []
    coordinate_label = trajectory_name = None
    if kind == "irc":
        if match := re.search(r"Storing full IRC trajectory in[^\S\r\n]*\.+[^\S\r\n]*(.+?\.xyz)\s*$", text, re.M | re.I):
            trajectory_name = match[1]
    elif program == "ORCA":
        for path_kind in ("scan", "neb"):
            if (path_kind == "scan" and "Actual Energy" not in text and "actual energy" not in text.lower()
                    or path_kind == "neb" and "dist.(ang.)" not in text.lower()):
                continue
            path_steps, positions = _parse_path_table(text, path_kind)
            if path_steps:
                kind, steps, coordinates = path_kind, path_steps, positions
                break
        if kind == "scan":
            match = re.search(r"^\s*(?:\|\s*\d+>\s*)?([BAD])\s+\d+(?:\s+\d+)+\s*=", text, re.M | re.I)
            coordinate_label = {"B": "r / Å", "A": "θ / °", "D": "φ / °"}.get(
                match[1].upper() if match else "", "q")
        elif kind == "neb":
            coordinate_label = "s / Å"
            if match := re.search(r"Current trajectory will be written to[^\S\r\n]*\.+[^\S\r\n]*(.+?\.xyz)\s*$", text, re.M | re.I):
                trajectory_name = match[1]

    if not steps:
        raise ValueError(f"{program} file contains no geometry-convergence steps")

    # ORCA 有时在收敛表之后才打印能量；用相邻步能量差补齐 energy_change
    for i, step in enumerate(steps):
        if "energy_change" not in step.values and i > 0:
            if step.energy is not None and steps[i - 1].energy is not None:
                step.values["energy_change"] = step.energy - steps[i - 1].energy
                if "energy_change" in step.targets:
                    step.converged["energy_change"] = (
                        abs(step.values["energy_change"]) <= step.targets["energy_change"]
                    )

    frequencies: list[float] = []
    if program == "ORCA":
        freq_re = re.compile(r"^\s*\d+\s*:\s*(" + FLOAT + r")\s*cm(?:\*\*|\^)?-?1", re.I)
        for line in lines:
            match = freq_re.search(line)
            if match:
                frequencies.append(number(match.group(1)))
    else:
        for line in lines:
            match = re.search(r"Frequencies\s+--\s+(.+)$", line, re.I)
            if match:
                frequencies.extend(number(x) for x in re.findall(FLOAT, match.group(1)))

    memory_modules: list[dict] = []
    maxcore_mb: float | None = None
    if program == "ORCA":
        mem_re = re.compile(
            r"Maximum memory used throughout the entire\s+(\S+?)-calculation:\s*("
            + FLOAT + r")\s*(MB|GB)", re.I)
        for m in mem_re.finditer(text):
            val = number(m.group(2))
            if m.group(3).upper() == "GB":
                val *= 1024.0
            memory_modules.append({"module": m.group(1), "mb": val})
        mc = re.search(r"MaxCore\s*=\s*(" + FLOAT + r")\s*MB", text, re.I)
        if not mc:
            mc = re.search(r"%maxcore\s+(" + FLOAT + r")", text, re.I)
        if mc:
            maxcore_mb = number(mc.group(1))

    if program == "ORCA":
        converged = bool(re.search(
            r"THE (?:OPTIMIZATION|IRC) HAS CONVERGED", text, re.I))
        terminated = bool(re.search(r"ORCA TERMINATED NORMALLY", text, re.I))
    else:
        converged = bool(re.search(r"Optimization completed", text, re.I))
        terminated = bool(re.search(r"Normal termination of Gaussian", text, re.I))
    return Result(program, version, steps, frequencies, converged, terminated,
                  source, kind=kind, ts_index=ts_index, is_ts=is_ts,
                  memory_modules=memory_modules, maxcore_mb=maxcore_mb,
                  coordinates=coordinates, coordinate_label=coordinate_label,
                  trajectory_name=trajectory_name,
                  neb_converged=bool(kind == "neb" and re.search(
                      r"THE NEB OPTIMIZATION HAS CONVERGED", text, re.I)))

# Index in bounded chunks. Scanning a whole output with an anchored re.I
# expression can hold the Python interpreter for seconds, even in a worker.
def orca_curve_text(source, encoding="utf-8", *, frequencies=True, split_jobs=False):
    """Extract complete ORCA rows for the curve parser, in original order.

    source is bytes, an mmap or a last-job window. Decode only selected ranges.
    Physical lines are never split at chunk boundaries. Merge overlapping
    ranges before decoding, so an energy or a cycle can only be counted once.
    """
    from core.textio import char_width, JOB_MARKER_RE
    width = char_width(encoding)
    newline = "\n".encode(encoding)
    total = len(source)
    markers = {
        "program version": 1, "geometry optimization cycle": 1,
        "geometry convergence": 22, "final single point energy": 1,
        "total energy": 1, "maximum memory used throughout": 1,
        "maxcore": 1, "has converged": 1, "orca terminated": 1,
        "transition state optimization": 1, "optts": 1, "opt ts": 1,
        "ts_mode": 1, "neb-ts": 1, "irc path summary": -1,
        "the calculated surface using": -1, "dist.(ang.)": -1,
        "storing full irc trajectory": 1, "current trajectory will be written": 1,
    }
    if frequencies:
        markers["vibrational frequencies"] = -1
    if split_jobs:
        markers["job number"] = 1
    words = [(k.encode(encoding), v) for k, v in markers.items()]
    step = 512 * 1024
    overlap = max(len(word) for word, _ in words)
    hits = []
    for base in range(0, total, step):
        parsing_checkpoint()
        data = source[base:base+step+overlap].lower()
        for word, count in words:
            pos = data.find(word)
            while 0 <= pos < step:
                hits.append((base+pos, count))
                pos = data.find(word, pos+len(word))
    def line_end(start):
        pos = source.find(newline, start, min(total, start+65536*width))
        return pos+width if pos >= 0 else min(total, start+65536*width)

    spans = [(0, line_end(min(total, 16384*width)))]
    job_start = 0
    for pos, count in sorted(hits):
        low = max(0, pos-4096*width)
        prev = source.rfind(newline, low, pos)
        a = prev+width if prev >= 0 else low
        b = line_end(pos)
        if split_jobs:
            line = source[a:b].decode(encoding, errors="replace")
            match = JOB_MARKER_RE.search(line)
            if match and int(match[1]) > 1:
                job_start = a
                spans = [(a, line_end(min(total, a+16384*width)))]
        if count < 0:
            # Variable length IRC, frequency and path tables. Keep the heading
            # and numeric body, stopping at the first non-table line after it.
            started = False
            for i in range(1_000_000):
                if b >= total:
                    break
                if i % 128 == 0:
                    checkpoint()
                end = line_end(b)
                row = source[b:end].decode(encoding, errors="replace").lstrip()
                if row and (row[0].isdigit() or row[0] in "+-.") and any(c.isdigit() for c in row):
                    started = True
                elif started or i > 48:
                    break
                b = end
        else:
            for _ in range(count-1):
                if b >= total:
                    break
                b = line_end(b)
        if a < job_start:
            continue
        if a <= spans[-1][1]:
            spans[-1] = spans[-1][0], max(b, spans[-1][1])
        else:
            spans.append((a,b))
    return "\n\n\n\n\n".join(source[a:b].decode(encoding, errors="replace") for a,b in spans)


def curve_for_output(source, path, meta, freqs, *, encoding=None, version=None):
    if not any(meta.get(key) for key in ("is_opt", "is_ts", "is_scan", "is_irc", "is_neb")):
        return None
    checkpoint()
    if encoding is None:
        source = source.encode("utf-8")
        encoding = "utf-8"
    text = orca_curve_text(source, encoding, frequencies=False)
    try:
        result = parse_output(text, str(path), orca=True)
    except (ValueError, IndexError, OverflowError):
        # A partial or unsupported curve must not invalidate the geometry.
        return None
    result.version = version or result.version
    result.frequencies = [float(f["freq"]) for f in freqs]
    if result.kind == "opt" and meta.get("is_ts"):
        result.is_ts = True
        result.kind = "ts"
    return result.to_dict()
