"""ESD results for the current invocation. A SOC absorption table is not emission."""

from __future__ import annotations

import math
import re

from core.esd import kind, read_companions
from core.absorption import number
from core.textio import JOB_MARKER_RE
from .output_scope import Scope
from .spectral_tables import emission

_NAMES = {"fluorescence": "FLUOR", "phosphorescence": "PHOSP", "absorption": "ABS"}
_NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[DEe][-+]?\d+)?"
_RATE = re.compile(
    rf"(?i)\b(fluorescence|phosphorescence)\s+rate\s+constant(?:\s+is)?[ \t:=]*"
    rf"({_NUM})\s*s(?:\^?-1|⁻¹)\b"
)
_ROOT = re.compile(r"(?i)(?<!Follow )\bIRoot\b[\s.:=]*(\d+)\b")
_PARTS = re.compile(rf"(?i)({_NUM})\s*%\s+from\s+FC\s+and\s+({_NUM})\s*%\s+from\s+HT")
_FILE = re.compile(
    r"""(?im)^\s*(?:The\s+)?(?:(fluorescence|phosphorescence|absorption)\s+)?spectrum\s+"""
    r"""(?:was |is )?(?:saved|written)\s+(?:in|to)(?:\s+file)?[\t :]+["']?(.+?\.spectrum(?:\.root\d+)?)["'.\t ]*\r?$"""
)
_SIG = re.compile(
    r"(?i)\b(GSHessian|TSHessian|ESHessian|DELE|ground state hessian|triplet state hessian|"
    r"adiabatic energy difference|temperature used|target triplet|triplet root)\b\s*[:=]?\s*"
    r'(?:"([^"\r\n]+)"|(\S+))'
)
_TYPE = re.compile(r"(?i)Requested calculation\s*:\s*\.*\s*(fluorescence|phosphorescence|absorption)")
_EMISSION = re.compile(r"(?i)\b(FLUORESCENCE|PHOSPHORESCENCE)\s+(?:EMISSION\s+)?SPECTRUM\b")


def _identity(text):
    keys = {}
    for m in _SIG.finditer(text):
        k = m[1].lower()
        k = {
            "ground state hessian": "gshessian",
            "triplet state hessian": "tshessian",
            "adiabatic energy difference": "dele",
        }.get(k, k)
        v = (m[2] or m[3]).strip()
        if not v.startswith("..."):
            keys[k] = round(number(v), 2) if number(v) is not None else v
    coords = re.findall(
        r"(?im)CARTESIAN COORDINATES \(ANGSTROEM\)\s*-+\s*\n((?:[ \t]*[A-Za-z]+[ \t]+[-+.\dEe \t]+\r?\n)+)",
        text,
    )
    if coords:
        keys["geometry"] = " ".join(coords[-1].split())
    route = re.findall(r"(?im)^\s*(?:\|\s*\d+>\s*)?!\s*([^\n]+)", text)
    if route:
        keys["route"] = " ".join(" ".join(route).lower().split())
    return keys


def _soc_states(text):
    """Only use a definite triplet parent from the printed SOC eigenvectors."""
    marker = "Eigenvectors of the SOC matrix:"
    if marker not in text:
        return {}
    tail = text.rsplit(marker, 1)[1]
    if "E(cm-1)" not in tail[:500] or "Weight" not in tail[:500]:
        return {}
    current = None
    rows = {}
    for line in tail.splitlines():
        state = re.match(r"\s*STATE\s+(\d+):\s+([-.0-9]+)", line)
        if state:
            current = int(state[1])
            rows[current] = (number(state[2]), {})
        elif current is not None:
            part = re.match(r"\s*([.\d]+)\s+[-+.\d]+\s+[-+.\d]+\s*:\s*(\d+)\s+(\d+)\s+[-+\d]+", line)
            if not part:
                if line.strip():
                    break
                continue
            if part[3] == "1" and number(part[1]) is not None:
                weights = rows[current][1]
                parent = int(part[2])
                weights[parent] = weights.get(parent, 0.0) + number(part[1])
    return {
        index: (energy, next((n for n, weight in parents.items() if weight > 0.5), None))
        for index, (energy, parents) in rows.items()
    }


def _complete_triplet(records, signatures, matrices, result):
    if len(records) != 3:
        return
    roots = [row["root"] for row in records]
    if not all(roots) or len(set(roots)) != 3:
        return
    known = {}
    for signature in signatures:
        if any(k in known and known[k] != v for k, v in signature.items()):
            return
        known.update(signature)
    if any(matrices):
        parents = {m.get(root, (None, None))[1] for m in matrices for root in roots}
        if None in parents or len(parents) != 1:
            return
        result["triplet_root"] = parents.pop()
    elif set(roots) != {1, 2, 3}:
        return
    rates_s = result["rates_s"]
    result["average_rate_s"] = sum(rates_s) / 3.0
    temperatures = {sig.get("temperature used") for sig in signatures}
    if not all(matrices) or len(temperatures) != 1:
        return
    temperature = temperatures.pop()
    if not isinstance(temperature, (float, int)) or temperature <= 0:
        return
    # Differences must come from a single matrix. The absolute excitation
    # energies of three separate calculations can differ by more than ZFS.
    energies = [matrices[-1][root][0] for root in roots]
    if None in energies:
        return
    relative = [e - min(energies) for e in energies]
    weights = [math.exp(-delta / (0.695034800486 * temperature)) for delta in relative]
    result.update(
        temperature_k=temperature,
        splitting_cm=relative,
        weighted_rate_s=sum(k * w for k, w in zip(rates_s, weights)) / sum(weights),
    )


def rates(segments, target):
    """A complete, unique triplet is required for an equal-weight rate."""
    records = []
    signatures = []
    matrices = []
    for job, text in segments:
        prev = 0
        for m in _RATE.finditer(text):
            k = _NAMES[m[1].lower()]
            before = text[prev : m.start()]
            prev = m.end()
            if k != target:
                continue
            val = number(m[2])
            if val is None or val < 0:
                continue
            roots = _ROOT.findall(before)
            root = int(roots[-1]) if roots else None
            record = dict(job=job, root=root, rate_s=val)
            saved = _FILE.search(text, m.end())
            if saved and (not saved[1] or _NAMES[saved[1].lower()] == target):
                record["spectrum"] = saved[2]
            parts = _PARTS.search(
                re.split(r"(?i)rate constant|IRoot", text[m.end() : m.end() + 180], 1)[0]
            )
            if parts:
                record.update(fc_percent=number(parts[1]), ht_percent=number(parts[2]))
            records.append(record)
            signatures.append(_identity(before))
            matrices.append(_soc_states(before) if target == "PHOSP" else {})
    if not records:
        return None
    values = [r["rate_s"] for r in records]
    result = dict(rates_s=values, levels=records, average_rate_s=None)
    if target == "PHOSP":
        _complete_triplet(records, signatures, matrices, result)
    return result


def phosphorescence(text):
    markers = list(JOB_MARKER_RE.finditer(text))
    sections = [
        (int(m[1]), text[m.start() : markers[i + 1].start() if i + 1 < len(markers) else None])
        for i, m in enumerate(markers)
    ] or [(1, text)]
    data = rates(sections, "PHOSP")
    peaks = emission(sections[-1][1], "PHOSPHORESCENCE")
    if data or peaks:
        return {**(data or {"rates_s": [], "average_rate_s": None}), "peaks": peaks}
    return None


def _section(scope, a, b):
    """Skip unrelated blocks without materializing a multi-GB mapped output."""
    from core.cancellation import parsing_checkpoint

    width = scope.width
    if b - a <= 512 * 1024 * width:
        return scope.read(a, b)
    # The first block covers echoed inputs, the last covers job completion.
    # Match headers across chunk edges, carrying through numeric peak rows.
    step = 512 * 1024 * width
    collected = []
    carry = ""
    table = False
    for pos in range(a, b, step):
        parsing_checkpoint()
        chunk = scope.read(pos, min(b, pos + step))
        folded = (carry + chunk).upper()
        marked = any(
            word in folded
            for word in (
                "ORESCENCE",
                "SPECTRUM WAS SAVED",
                "ORCA EXCITED STATE DYNAMICS",
                "EIGENVECTORS OF THE SOC MATRIX",
                "REQUESTED CALCULATION:",
            )
        )
        if pos == a or pos + step >= b or table or marked:
            collected.append(chunk)
        else:
            collected.append("\n" + chunk[-120:])
        if marked:
            table = True
        elif table:
            # Only a continuing three-column table needs another unmarked block.
            table = any(
                len(parts := line.split()) == 3 and number(parts[0]) is not None
                for line in chunk[-256:].splitlines()[-4:]
            )
        carry = chunk[-120:]
    return "".join(collected)


def read_esd(scope: Scope, jobs, echo, path):
    parts = re.split(r"(?im)^[ \t]*\$new_job\b[^\n]*", echo or "")
    segments = []
    for i, job in enumerate(jobs or [dict(job=1, offset=0, length=len(scope.source) // scope.width)]):
        a = job["offset"] * scope.width
        body = _section(scope, a, a + job["length"] * scope.width)
        if jobs and i < len(parts):
            # The first echo can include *all* subsequent $new_job inputs.
            # Its last IRoot must not be assigned to the first rate.
            body = re.sub(r"(?m)^[ \t]*\|\s*\d+>[^\n]*", "", body)
            body = parts[i] + "\n" + body
        segments.append((job["job"], body))
    current = segments[-1][1]
    upper = current.upper()
    if not any(
        mark in upper for mark in ("ORESCENCE", "ESD", "SPECTRUM WAS SAVED", "REQUESTED CALCULATION")
    ):
        return dict(fluorescence=[], phosphorescence=None)
    requested = _TYPE.findall(current)
    saved = list(_FILE.finditer(current))
    matches = list(_RATE.finditer(current))
    title = _EMISSION.search(current)
    key = _NAMES[requested[-1].lower()] if requested else kind(current)
    if matches:
        key = _NAMES[matches[-1][1].lower()]
    elif saved and saved[-1][1]:
        key = _NAMES[saved[-1][1].lower()]
    elif not key and title:
        key = _NAMES[title[1].lower()]
    result = dict(fluorescence=[], phosphorescence=None)
    if not key:
        return result
    files = [m[2] for m in saved if not m[1] or _NAMES[m[1].lower()] == key]
    status = "missing"
    if re.search(r"(?i)error termination|aborting the run", current):
        status = "failed"
    elif not files and not matches and "ORCA TERMINATED NORMALLY" not in current:
        status = "running"
    if key == "PHOSP":
        group = rates(segments, key) if matches else None
        if group and group.get("average_rate_s") is not None:
            files = (
                list(dict.fromkeys(r["spectrum"] for r in group["levels"] if r.get("spectrum"))) or files
            )
        peaks = emission(current, "PHOSPHORESCENCE")
        if group or peaks:
            result["phosphorescence"] = {
                **(group or {"rates_s": [], "average_rate_s": None}),
                "peaks": peaks,
            }
    elif key == "FLUOR":
        result["fluorescence"] = emission(current, "FLUORESCENCE")
        group = rates([segments[-1]], key)
        if group:
            result["fluorescence_rate"] = group["levels"][-1]
    if not files and matches and status != "failed":
        status = "rate"
    result["esd"] = dict(
        kind=key,
        status=status,
        files=files,
        job=segments[-1][0],
        multiroot=bool(re.search(r"(?i)Multiroot calculation\s*:\s*\.*yes|MultiRoot\s+true", current)),
    )
    if key == "PHOSP" and group:
        result["esd"]["root_files"] = {
            r["spectrum"].replace("\\", "/").rsplit("/", 1)[-1]: r["root"]
            for r in group["levels"]
            if r.get("spectrum") and r["root"]
        }
    read_companions(result, path)
    return result
