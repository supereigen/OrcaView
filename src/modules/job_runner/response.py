"""Per-job ORCA property requests and CP-SCF response histories."""

from __future__ import annotations

import re
from core.nmr_records import NMRRecords
from .units import number, PATTERN

_STEP = re.compile(
    rf"^\s*ITERATION\s+(\d+)\s*:\s*\|\|err\|\|_max\s*=\s*({PATTERN})"
    rf"\s*\(\s*({PATTERN})\s*sec\s+(\d+)\s*/\s*(\d+)\s+done\s*\)",
    re.I,
)
_SOLVED = re.compile(r"CP-SCF equations solved in\s+([\d.]+)\s*sec", re.I)
_PERTURB = re.compile(
    r"^(NUCLEAR GEOMETRIC|GEOMETRIC|ELECTRIC FIELD|QUADRUPOLAR FIELD|"
    r"MAGNETIC FIELD|NUCLEUS-ORBIT|SPIN-DIPOLE/FERMI CONTACT|"
    r"LINEAR MOMENTUM|SPIN-ORBIT COUPLING) PERTURBATIONS?"
    r"(?:\s*\([^)]*\))?\s*(?:\.{2,}|[:=])?\s*(YES|NO)\b"
)
_PROPERTY = re.compile(
    r"^(?:NMR\s+)?(CHEMICAL SHIFTS|SPIN-SPIN COUPLINGS)\s*"
    r"(?:\.{2,}|[:=])\s*(YES|NO|1|0)\b"
)
_TYPE = re.compile(
    r"^(?:PERTURBATION TYPE\s*\.{2,}\s*(\w+)|\**\s*"
    r"(REAL|IMAGINARY|TRIPLET|SOC)\s+PERTURBATIONS\s*\**)$"
)
_NMR_SHIELD = re.compile(r"\bSHIFT\b(?!\s*=?\s*(?:FALSE|NO|0)\b)")
_NMR_COUPLE = re.compile(r"\bSS(?:ALL|FC|SD|DSO|PSO)\b(?!\s*=?\s*(?:FALSE|NO|0)\b)")
_INPUT_PREFIX = re.compile(r"^\s*\|\s*\d+>\s*")
_TITLE = (
    "CHEMICAL SHIELD",
    "CHEMICAL SHIFT",
    "NMR SPIN-SPIN COUPLING CONSTANTS",
    "SUMMARY OF ISOTROPIC COUPLING",
    "NUCLEUS A ",
)


def strip_input(line):
    """Strip line numbers and comments, including #...# inline comments."""
    s = _INPUT_PREFIX.sub("", line)
    return re.sub(r'"[^"]*"|#[^#]*(?:#|$)', lambda m: m[0] if m[0][0] == '"' else " ", s).strip()


def requests(lines):
    """Return NMR operations, never inferring them from the %eprnmr container."""
    ops = set()
    block = ""
    for raw in lines:
        line = strip_input(raw).upper()
        if not line:
            continue
        if line.startswith("!") and re.search(r"\bNMR\b", line):
            ops.add("shield")
        if line.startswith("%"):
            block = line.split()[0]
        if block == "%EPRNMR":
            line = re.sub(r'"[^"]*"', "", line)
            if _NMR_SHIELD.search(line):
                ops.add("shield")
            if _NMR_COUPLE.search(line):
                ops.add("coupling")
        if re.search(r"\bEND\s*$", line):
            block = ""
    return ops


def input_steps(text):
    steps = [[]]
    for line in (text or "").splitlines():
        clean = strip_input(line)
        if "END OF INPUT" in clean.upper():
            break
        if clean.lower() == "$new_job":
            steps.append([])
        elif clean:
            steps[-1].append(clean)
    return steps


class Responses:
    def __init__(self):
        self.operations = set()
        self.observed = set()
        self.has_freq_plan = False
        self.electric_plan = False
        self.geometry = None
        self.electric = self.magnetic = False
        self.solver_type = ""
        self.activity = ""
        self.pending = ""
        self.pending_line = 0
        self.groups = []
        self.current = None
        self.records = NMRRecords()
        self.target_shield = self.target_pairs = None
        self.phase = ""
        self.last_line = self.last_nmr_line = 0
        self.freq_start = 0
        self.order = []

    def _activate(self, kind, lineno):
        if kind not in self.order:
            self.order.append(kind)
        self.activity = kind
        self.last_line = lineno
        if kind == "nmr":
            self.last_nmr_line = lineno

    def _kind(self):
        magnetic = self.solver_type in ("IMAGINARY", "TRIPLET", "SOC")
        real = self.solver_type == "REAL"
        if not magnetic:
            if self.geometry and not self.electric and (self.has_freq_plan or self.activity == "freq"):
                return "freq"
            if self.electric and not self.geometry:
                return "electric"
        if self.operations and (magnetic or self.magnetic and not real):
            return "nmr"
        if self.magnetic or magnetic:
            return "response"
        if self.electric_plan and not self.has_freq_plan and not self.operations:
            return "electric"
        if (
            self.geometry is not False
            and self.has_freq_plan
            and not self.operations
            and not self.electric_plan
        ):
            return "freq"
        if self.operations and not self.has_freq_plan and not self.electric_plan and not real:
            return "nmr"
        return "response"

    def geometry_start(self, lineno):
        self.finish("next", lineno)
        self.geometry, self.electric, self.magnetic = True, False, False
        self.solver_type = ""
        self.freq_start = len(self.groups)
        self._activate("freq", lineno)

    def finish(self, reason, lineno):
        if self.current is not None:
            self.current["end_line"] = lineno
            self.current["end_reason"] = reason
            self.current = None

    def _new(self, job, line):
        kind = self._kind()
        item = dict(
            job=job,
            index=len(self.groups) + 1,
            kind=kind,
            perturbation=self.solver_type,
            line=line,
            end_line=None,
            iterations=[],
            row_lines=[],
            solved=False,
            seconds=None,
            end_reason="",
            expected=None,
        )
        self.groups.append(item)
        self.current = item
        self._activate(kind, line)
        if kind == "nmr":
            self.phase = "response"
        return item

    def _confirm(self, kind, lineno):
        # Later explicit property output can resolve a previously ambiguous driver.
        if self.groups:
            for group in reversed(self.groups):
                if group["kind"] != "response":
                    break
                if kind == "nmr" and group["perturbation"] not in ("IMAGINARY", "TRIPLET", ""):
                    break
                if kind in ("electric", "freq") and group["perturbation"] not in ("REAL", ""):
                    break
                if kind == "freq" and self.geometry is False:
                    break
                if kind == "nmr" and not group["perturbation"] and self.electric:
                    break
                group["kind"] = kind
        self._activate(kind, lineno)

    def feed(self, line, upper, job, lineno):
        """Consume property-only records. Return True for lines not used by the ordinary SCF parser."""
        if self.pending:
            if not upper.startswith("ITERATION"):
                line = self.pending + " " + line.strip()
                upper = line.upper().strip()
                lineno = self.pending_line
            self.pending = ""
        if "PERTURBATION" in upper:
            if m := _PERTURB.match(upper):
                field, enabled = m[1], m[2] == "YES"
                if "GEOMETRIC" in field:
                    self.geometry = enabled
                elif field.startswith(("ELECTRIC", "QUADRUPOLAR")):
                    if field.startswith("ELECTRIC"):
                        self.electric = enabled
                    else:
                        self.electric |= enabled
                elif enabled:
                    self.magnetic = True
                return True
            if re.fullmatch(r"GEOMETRIC PERTURBATIONS(?:\s*\([^)]*\))?", upper):
                self.geometry_start(lineno)
                return True
            if m := _TYPE.match(upper):
                self.solver_type = m[1] or m[2]
                if self.current and not self.current["iterations"]:
                    self.current.update(perturbation=self.solver_type, kind=self._kind())
                    self._activate(self.current["kind"], lineno)
                return True
            if self.current and (m := re.match(r"NUMBER OF PERTURBATIONS\s*\.{2,}\s*(\d+)", upper)):
                self.current["expected"] = int(m[1])
                return True
        if "CP-SCF DRIVER" in upper:
            self.finish("next", lineno)
            self._new(job, lineno)
            return True
        if upper.startswith("ITERATION") and "||ERR||_MAX" in upper:
            if ")" not in upper and len(line) < 256:
                self.pending, self.pending_line = line, lineno
                return True
            m = _STEP.match(line)
            if not m:
                return True
            iteration, error, seconds, done, total = m.groups()
            i, d, n = int(iteration), int(done), int(total)
            err, secs = number(error), number(seconds)
            if (
                err is None
                or secs is None
                or not 0 <= d <= n
                or n == 0
                or not (0 <= err < 1e100 and 0 <= secs < 1e100)
            ):
                return True
            group = self.current or self._new(job, lineno)
            rows = group["iterations"]
            if rows and (i < rows[-1]["iteration"] or n != rows[-1]["total"]):
                self.finish("restart", lineno)
                group = self._new(job, lineno)
                rows = group["iterations"]
            if rows and rows[-1]["iteration"] == i:
                rows.pop()
                group["row_lines"].pop()
            rows.append(dict(iteration=i, error=err, seconds=secs, done=d, total=n))
            group["row_lines"].append(lineno)
            self._activate(group["kind"], lineno)
            return True
        if "CP-SCF EQUATIONS SOLVED" in upper:
            current = self.current or self._new(job, lineno)
            match = _SOLVED.search(line)
            current.update(solved=True, seconds=number(match[1]) if match else None)
            if current["kind"] == "nmr":
                self.phase = "solved"
                self.last_nmr_line = lineno
            self.finish("solved", lineno)
            self.last_line = lineno
            return True
        if "CHEMICAL SHIFT" in upper or "SPIN-SPIN COUPLING" in upper:
            if m := _PROPERTY.match(upper):
                if m[2] in ("YES", "1"):
                    key = "shield" if m[1] == "CHEMICAL SHIFTS" else "coupling"
                    self.operations.add(key)
                    self.observed.add(key)
                    if key == "shield" and (q := re.search(r"(\d+)\s+NUCLEI", upper)):
                        self.target_shield = int(q[1]) or None
                    if key == "coupling" and (q := re.search(r"(\d+)\s+PAIRS", upper)):
                        self.target_pairs = int(q[1]) or None
                    self._confirm("nmr", lineno)
                return True
        if upper.startswith("NUMBER OF NUCLEAR PAIRS TO CALCULATE SOMETHING"):
            if m := re.search(r":\s*(\d+)", upper):
                self.target_pairs = int(m[1]) or None
            return True
        if self.records.section or upper.startswith(_TITLE):
            before = len(self.records.shields), len(self.records.pairs)
            key = self.records.feed(line)
            if key:
                self.operations.add(key)
                self.observed.add(key)
                self.phase = key
                self._confirm("nmr", lineno)
            if before != (len(self.records.shields), len(self.records.pairs)):
                self.last_line = self.last_nmr_line = lineno
        if upper.startswith(("STATIC POLARIZABILITY TENSOR", "ELECTRIC POLARIZABILITY TENSOR")):
            self._confirm("electric", lineno)
        if upper in ("SCF HESSIAN", "VIBRATIONAL FREQUENCIES", "ORCA NUMERICAL FREQUENCIES"):
            self._confirm("freq", lineno)
            if upper == "VIBRATIONAL FREQUENCIES":
                self.geometry = None
                self.solver_type = ""
        return False

    def snapshots(self):
        return [
            dict(g, iterations=[dict(r) for r in g["iterations"]], row_lines=list(g["row_lines"]))
            for g in self.groups
        ]

    def nmr_info(self):
        status = self.records.status()
        status.update(
            shield="shield" in self.operations,
            coupling="coupling" in self.operations,
            target_shield=self.target_shield,
            target_pairs=self.target_pairs,
            observed=bool(self.observed),
            phase=self.phase,
            last_line=self.last_nmr_line,
        )
        return status

    def complete(self):
        n = self.nmr_info()
        if n["shield"] and (
            not n["shield_count"]
            or n["partial_shield"]
            or n["shield_count"] < (self.target_shield or 0)
        ):
            return False
        if n["coupling"] and (
            not n["pair_count"] or n["partial_j"] or n["pair_count"] < (self.target_pairs or 0)
        ):
            return False
        return True
