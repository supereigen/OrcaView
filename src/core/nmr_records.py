"""ORCA chemical shielding and signed isotropic coupling records for one job.

The incremental monitor and result reader use the same state transitions. Nothing
is inferred from matrix position, a missing value, or the magnitude of a tensor.
"""

from __future__ import annotations

import math
import re

from core.elements import ELEMENTS

_FLOAT = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EDed][+-]?\d+)?"
_SHIELD_ROW = re.compile(rf"(\d+)\s+([A-Za-z]{{1,2}})\s+({_FLOAT})(?:\s+({_FLOAT}))?(?:\s+.*)?$")
_SHIELD_ATOM = re.compile(r"NUCLEUS\s+(\d+)\s*([A-Z]{1,2})\s*:", re.I)
_ISO = re.compile(rf"\biso\s*=\s*({_FLOAT})(?:\s|$)", re.I)
_IDENT = r"(?:\d+\s*[a-zA-Z]{1,2}|[a-zA-Z]{1,2}\s*\d+)"
_PAIR = re.compile(rf"NUCLEUS\s+A\s*=\s*({_IDENT})\s+NUCLEUS\s+B\s*=\s*({_IDENT})", re.I)
_PAIR_ONE = re.compile(rf"NUCLEUS\s+([AB])\s*=\s*({_IDENT})\s*$", re.I)
_J_TOTAL = re.compile(r"^J\s*\[\s*(\d+)\s*,\s*(\d+)\s*\]\s*\(Total\)", re.I)
_HEADER = re.compile(r"(?:\d+\s*[a-zA-Z]{1,2}\s+)*\d+\s*[a-zA-Z]{1,2}$")
_COLUMN = re.compile(r"(\d+)\s*([A-Za-z]{1,2})")
_ROW = re.compile(r"(\d+)\s*([a-zA-Z]{1,2})\s+(.+)$")
_NUMBER = re.compile(_FLOAT)
_END = (
    "MAXIMUM MEMORY",
    "NMR SPIN-SPIN COUPLING CALCULATION DONE",
    "NMR SHIELDING TENSOR AND SPIN ROTATION CALCULATION DONE",
    "ORCA TERMINATED",
    "TOTAL RUN TIME",
    "TIMINGS FOR",
    "****ORCA FINISHED",
    "ORCA FINISHED",
)


def _identity(token):
    idx = int(re.search(r"\d+", token)[0])
    el = re.search(r"[A-Za-z]+", token)[0].capitalize()
    return idx, el


def _number(token):
    if not token or not _NUMBER.fullmatch(token):
        return None
    value = float(token.lower().replace("d", "e"))
    return value if math.isfinite(value) else None


def _hz(header):
    m = re.search(r"\b([KM]?)HZ\b", header)
    if not m:
        return None
    return {"": 1.0, "K": 1e3, "M": 1e6}[m[1]]


class NMRRecords:
    def __init__(self):
        self.section = ""
        self.shields = {}
        self.pairs = {}
        self._seen_elements = {}
        self._invalid_pairs = set()
        self._shield_summary = set()
        self._tensor_pairs = set()
        self._expected_pairs = None
        self._isotopes = {}
        self._masked = set()
        self._matrix_pairs = set()
        self._columns = []
        self._matrix_elements = set()
        self._matrix_columns = set()
        self._rows_seen = set()
        self._header_idx = None
        self._nucleus = self._pair = self._first = None
        self._coupling_unit = self._section_unit = None
        self._shield_unit = 1.0
        self._legacy = False
        self._matrix_bad = self._shield_bad = False
        self._matrix_started = self._summary_started = False
        self.shield_done = self.coupling_done = False
        self._tensor_total = False

    def _valid(self, item):
        idx, el = item
        return el in ELEMENTS and self._seen_elements.setdefault(idx, el) == el

    def _add_shield(self, item, iso, aniso=None, *, summary=False):
        if not self._valid(item) or iso is None or not math.isfinite(iso):
            self._shield_bad = True
            return
        index, element = item
        if summary:
            self._shield_summary.add(index)
        self.shields[index] = dict(
            index=index,
            element=element,
            isotropic=iso,
            anisotropy=aniso,
            source="summary" if summary else "tensor",
        )

    def _add_pair(self, left, right, token, unit, *, matrix=False):
        if left[0] == right[0]:
            return
        value = _number(token)
        if not unit or not self._valid(left) or not self._valid(right) or value is None:
            self._matrix_bad = True
            return
        (a, ea), (b, eb) = sorted((left, right))
        k = (a, b)
        if k in self._invalid_pairs:
            return
        value *= unit
        if not math.isfinite(value):
            self._matrix_bad = True
            return
        if matrix and k not in self._tensor_pairs and not value and self._expected_pairs is not None:
            # ORCA prints 0.000 for pairs excluded by SpinSpinAtomPairs or RThresh.
            # A genuine computed zero has a tensor, or every pair was requested.
            self._masked.add(k)
        if k in self.pairs and not (matrix and k in self._matrix_pairs):
            if not math.isclose(value, self.pairs[k]["j_hz"], abs_tol=0.001, rel_tol=1.e-7):
                self._matrix_bad = True
                self._invalid_pairs.add(k)
                self.pairs.pop(k, None)
                return
        if k in self._matrix_pairs and matrix:
            if not math.isclose(value, self.pairs[k]["j_hz"], abs_tol=1.0e-8, rel_tol=1.0e-8):
                self._matrix_bad = True
                self._invalid_pairs.add(k)
                self.pairs.pop(k, None)
            return
        if matrix:
            self._matrix_pairs.add(k)
        else:
            self._tensor_pairs.add(k)
        self.pairs[k] = dict(
            atom_a=a,
            element_a=ea,
            atom_b=b,
            element_b=eb,
            j_hz=value,
            printed_zero=value == 0.0,
            source="matrix" if matrix else "tensor",
        )

    def _finish_columns(self):
        if self._columns and (not self._rows_seen or self._rows_seen != self._matrix_elements):
            if self._columns and self._rows_seen and self._header_idx == 1:
                self._matrix_elements.update(self._rows_seen)
            if not self._rows_seen or self._rows_seen != self._matrix_elements:
                self._matrix_bad = True
        self._rows_seen.clear()
        self._columns = []

    def _matrix(self, line):
        # A second header (even a single last column) can look like an ordinary row.
        if _HEADER.fullmatch(line):
            self._finish_columns()
            self._header_idx = (self._header_idx or 0) + 1
            cols = [(int(i), s.capitalize()) for i, s in _COLUMN.findall(line)]
            if len(set(cols)) != len(cols) or not all(self._valid(c) for c in cols):
                self._matrix_bad = True
                return
            self._columns = cols
            self._matrix_elements.update(cols)
            self._matrix_columns.update(cols)
            return
        match = _ROW.fullmatch(line)
        if not self._columns or not match:
            if line[0].isdigit():
                self._matrix_bad = True
            return
        row = int(match[1]), match[2].capitalize()
        values = match[3].split()
        if len(values) != len(self._columns) or not self._valid(row) or row in self._rows_seen:
            self._matrix_bad = True
            return
        self._rows_seen.add(row)
        for column, token in zip(self._columns, values):
            if token in ("-", "—", "...", "NA", "N/A"):
                continue
            self._add_pair(row, column, token, self._coupling_unit, matrix=True)

    def _finish(self):
        if self.section == "matrix":
            self._finish_columns()
            if self._matrix_columns != self._matrix_elements:
                self._matrix_bad = True
            self.coupling_done = True
        if self.section == "summary":
            self.shield_done = True
        self.section = ""
        self._nucleus = self._pair = self._first = None

    def feed(self, line):
        """Return the property reached by an actual section marker, if any."""
        line = line.removeprefix("\ufeff").strip()
        if not line or line[0] in "#|!" or not line.strip("-= *."):
            return None
        upper = line.upper()
        if upper.startswith("CHEMICAL SHIELDING SUMMARY"):
            self._finish()
            self.section = "summary"
            if self._summary_started:
                self.shields.clear()
                self._shield_bad = False
            self._summary_started = True
            self._shield_summary.clear()
            self.shield_done = False
            return "shield"
        if re.fullmatch(r"CHEMICAL (?:SHIFTS|SHIELDINGS)(?:\s*\([^)]*\))?\s*:?", upper):
            self._finish()
            self.section = "shield"
            self._legacy = upper == "CHEMICAL SHIFTS"
            # Old dimensionless CHEMICAL SHIFTS, unless the tensor header specifies ppm.
            self._shield_unit = 1.0e6 if self._legacy else 1.0
            self.shield_done = False
            self.shields.clear()
            self._shield_summary.clear()
            self._summary_started = False
            return "shield"
        if upper.startswith("SUMMARY OF ISOTROPIC COUPLING CONSTANTS"):
            self._finish()
            self.section = "matrix"
            self._coupling_unit = _hz(upper)
            if self._matrix_started:
                self._matrix_bad = False
                self.pairs.clear()
                self._tensor_pairs.clear()
                self._invalid_pairs.clear()
            self._matrix_started = True
            self.coupling_done = False
            self._header_idx = 0
            self._matrix_elements.clear()
            self._matrix_columns.clear()
            self._matrix_pairs.clear()
            return "coupling"
        if upper.startswith("NMR SPIN-SPIN COUPLING CONSTANTS"):
            self._finish()
            self.section = "coupling"
            self._section_unit = self._coupling_unit = _hz(upper)
            self._invalid_pairs.clear()
            self._expected_pairs = None
            self._isotopes.clear()
            self._masked.clear()
            self._matrix_bad = False
            self.coupling_done = False
            self.pairs.clear()
            self._matrix_pairs.clear()
            self._tensor_pairs.clear()
            self._matrix_started = False
            return "coupling"
        if upper.strip(" *").startswith(_END):
            self._finish()
            return None
        if self.section == "matrix":
            self._matrix(line)
        elif self.section == "summary":
            if m := _SHIELD_ROW.fullmatch(line):
                self._add_shield(
                    (int(m[1]), m[2].capitalize()), _number(m[3]), _number(m[4]), summary=True
                )
            elif line[0].isdigit():
                self._shield_bad = True
        elif self.section == "shield":
            if "(PPM)" in upper or "TO PPM" in upper:
                self._shield_unit = 1.0
            if m := _SHIELD_ATOM.match(line):
                self._nucleus = int(m[1]), m[2].capitalize()
            elif self._nucleus and upper.startswith("TOTAL ") and (m := _ISO.search(line)):
                iso = _number(m[1])
                if iso is not None:
                    # Principal-value span is NOT the printed anisotropy.
                    self._add_shield(self._nucleus, round(iso * self._shield_unit, 9))
                self._nucleus = None
        elif self.section == "coupling" or upper.startswith("NUCLEUS A"):
            if upper.startswith("NUMBER OF NUCLEAR PAIRS TO CALCULATE SOMETHING"):
                count = line.partition(":")[2].strip()
                if count.isdigit() and len(count) <= 10:
                    self._expected_pairs = int(count)
                return None
            if m := _PAIR.match(line):
                self.section = "coupling"
                self._pair = _identity(m[1]), _identity(m[2])
                self._tensor_total = False
                self._coupling_unit = _hz(upper) or self._section_unit
                return "coupling"
            if m := _PAIR_ONE.match(line):
                self.section = "coupling"
                if m[1].upper() == "A":
                    self._first = _identity(m[2])
                    self._pair = None
                    self._tensor_total = False
                    self._coupling_unit = _hz(upper) or self._section_unit
                elif self._first:
                    self._pair = self._first, _identity(m[2])
                    self._first = None
                return "coupling"
            if not self._pair:
                return None
            if "GNA" in upper and "GNB" in upper:
                masses = re.findall(r"(\d+)\s*([A-Za-z]{1,2})\s+gn[AB]\s*=", line, re.I)
                if len(masses) == 2:
                    for (idx, symbol), (mass, element) in zip(self._pair, masses):
                        if element.capitalize() != symbol or self._isotopes.setdefault(idx, mass) != mass:
                            self._matrix_bad = True
                            self._invalid_pairs.add(tuple(sorted(a for a, _ in self._pair)))
                return None
            if upper.startswith(("TOTAL SPIN-SPIN COUPLING", "TOTAL J COUPLING")):
                self._coupling_unit = _hz(upper) or self._coupling_unit
                self._tensor_total = True
            total = _J_TOTAL.match(line)
            if total and {int(total[1]), int(total[2])} != {i for i, e in self._pair}:
                self._matrix_bad = True
                return None
            is_total = self._tensor_total and upper.startswith("TOTAL ")
            if (total or is_total or upper.startswith("TOTAL ISO")) and (iso := _ISO.search(line)):
                self._add_pair(*self._pair, iso[1], _hz(upper) or self._coupling_unit)
                self._pair = None
        return None

    def _unreported(self):
        if self._expected_pairs is None:
            return set()
        n = len(self._matrix_elements)
        if self._expected_pairs == n * (n - 1) // 2 and not self._tensor_pairs:
            return set()
        return self._masked - self._tensor_pairs

    def status(self):
        omitted = self._unreported()
        partial_j = (
            bool(omitted)
            or (self._expected_pairs is not None and len(self.pairs) - len(omitted) != self._expected_pairs)
            or
            self._matrix_bad
            or self._matrix_started
            and (
                not self.coupling_done
                or not self._header_idx
                or self._tensor_pairs
                and len(self._matrix_pairs) < len(self._tensor_pairs)
            )
        )
        partial_s = (
            self._shield_bad
            or self._summary_started
            and (
                not self.shield_done
                or not self._shield_summary
                or len(self._shield_summary) < len(self.shields)
            )
        )
        return dict(
            shield_count=len(self.shields),
            pair_count=len(self.pairs) - len(omitted),
            skipped_pairs=len(omitted),
            requested_pairs=self._expected_pairs,
            partial_shield=bool(partial_s),
            partial_j=bool(partial_j),
            conflicts=len(self._invalid_pairs),
        )

    def results(self):
        missing = self._unreported() | self._invalid_pairs
        rows = [dict(row, isotope=self._isotopes[i]) if i in self._isotopes else row
                for i, row in self.shields.items()]
        pairs = []
        for key in sorted(self.pairs):
            if key not in missing:
                record = self.pairs[key].copy()
                for side, num in zip(("a", "b"), key):
                    if num in self._isotopes:
                        record["isotope_" + side] = self._isotopes[num]
                pairs.append(record)
        return rows, pairs, self.status()


def read_nmr(source, encoding=None):
    """Read the current job by lines. Never copy an entire mmap or cap a result table."""
    from core.cancellation import checkpoint

    def encode(s):
        return s.encode(encoding) if encoding else s

    result = NMRRecords()
    newline = encode("\n")
    # A title can precede a very large tensor section. Skip the body of unrelated output.
    titles = [
        encode(t)
        for t in (
            "CHEMICAL SHI",
            "NMR SPIN-SPIN COUPLING CONSTANTS",
            "SUMMARY OF ISOTROPIC COUPLING CONSTANTS",
            "NUCLEUS A =",
        )
    ]
    pos = 0
    line_number = 0
    locations = [-1] * len(titles)
    while pos < len(source):
        if not result.section:
            for idx, title in enumerate(titles):
                if locations[idx] < pos:
                    p = source.find(title, pos)
                    locations[idx] = len(source) if p < 0 else p
            match = min(locations)
            if match >= len(source):
                break
            # Retain the line prefix so input echoes and comments cannot act
            # as real section banners.
            sep = source.rfind(newline, pos, match)
            if sep >= 0:
                pos = sep + len(newline)
        end = source.find(newline, pos)
        line = source[pos : end if end >= 0 else len(source)]
        if encoding:
            line = line.decode(encoding, errors="replace")
        result.feed(line)
        if end < 0:
            break
        pos = end + len(newline)
        line_number += 1
        if line_number % 2048 == 0:
            checkpoint()
    return result.results()
