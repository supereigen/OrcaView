"""ORCA MD stream, simulation time, energy units and trajectory identity."""

from __future__ import annotations

import re

from core.absorption import HC as HC, number as number

KCAL = 627.5094740631
EV = 27.211386245988
ENERGY = {"eh": 1.0, "kcal": KCAL, "kj": KCAL * 4.184, "ev": EV}
SYMBOL = {"eh": "Eh", "kcal": "kcal/mol", "kj": "kJ/mol", "ev": "eV"}
PATTERN = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"


def _unit(unit):
    value = unit.lower().strip(" \t.:[]()").replace(".", "")
    return re.sub(r"\s+", "", value).replace("⁻¹", "-1").replace("·", "").replace("^", "")


def hartree(value, unit):
    key = _unit(unit)
    if value is None:
        return None
    if key in ("eh", "hartree", "hartrees", "au", "ha"):
        return value
    if key == "ev":
        return value / EV
    for prefix in ("kcal", "kj"):
        if key in (prefix + "/mol", prefix + "mol-1"):
            return value / ENERGY[prefix]
    return None


def femtosecond(value, unit):
    factor = {
        "fs": 1.0,
        "ps": 1000.0,
        "as": 0.001,
        "ns": 1.0e6,
        "au": 0.024188843265857,
        "a.u.": 0.024188843265857,
    }.get(_unit(unit))
    return value * factor if value is not None and factor is not None else None


_MD_LABELS = {
    "time": "time_fs",
    "simtime": "time_fs",
    "simulationtime": "time_fs",
    "temperature": "temp_k",
    "temp": "temp_k",
    "ekin": "e_kin",
    "kineticenergy": "e_kin",
    "epot": "e_pot",
    "potentialenergy": "e_pot",
    "etot": "e_tot",
    "totalenergy": "e_tot",
}
_MD_VALUE = re.compile(
    r"^\s*(?:(?:CURRENT\s+)?(?:SYSTEM|MD|SIM\.?|SIMULATION)\s+)?"
    r"(TIME|TEMPERATURE|(?:KINETIC|POTENTIAL|TOTAL) ENERGY|E_(?:KIN|POT|TOT))"
    rf"\s*(?:\[(.+?)\]|\((.+?)\))?\s*(?:[:=]|\.{{2,}})\s*({PATTERN})\s*(.*)$",
    re.I,
)
_DUR = re.compile(
    rf"\b(TIME\s*STEP|(?:INITIAL|START(?:ING)?) TIME)\s*[:=.( ]*\s*({PATTERN})\s*_?\s*(fs|ps|as|ns|a\.?u\.?)\b",
    re.I,
)
_START = re.compile(r"\b(?:INITIAL|START(?:ING)?) STEP\s*[:= ]+\s*(\d+)", re.I)
_STEP = re.compile(r"(?:AB INITIO MOLECULAR DYNAMICS STEP|MD\s+STEP)\s+(\d+)", re.I)
_LOOP = re.compile(r"Starting MD loop for\s+(\d+)\s+steps", re.I)


def _label(text):
    return re.sub(r"[^a-z]", "", text.lower())


class Dynamics:
    def __init__(self, *, history=False):
        self.history = [] if history else None
        self.finished = False
        self.rows = []
        self.total = self.current = self.dt = self.origin = None
        self.first = 0
        self.in_table = False
        self.headers, self.units, self.cuts = [], [], []
        self.run = 0

    def _new_segment(self):
        if self.history is not None:
            self.history.extend(self.rows)
        self.rows = []
        self.run += 1
        self.finished = False

    def _start(self, step, job):
        if self.rows and step <= self.rows[-1]["step"]:
            self._new_segment()
            # A restarted run needs a fresh time origin.
            if not self.in_table:
                self.origin = None
        point = dict(
            step=step,
            job=job,
            segment=self.run,
            time_fs=None,
            temp_k=None,
            e_kin=None,
            e_pot=None,
            e_tot=None,
            raw={},
            time_source="step",
        )
        if self.origin is not None and self.dt is not None and step >= self.first:
            point.update(time_fs=self.origin + (step - self.first) * self.dt, time_source="derived")
        self.rows.append(point)
        return point

    @staticmethod
    def _put(row, key, token, unit):
        value = number(token)
        if value is None:
            return
        row["raw"][key] = (value, unit)
        if key == "time_fs":
            t = femtosecond(value, unit)
            if t is not None:
                row.update(time_fs=t, time_source="reported")
        elif key == "temp_k":
            row[key] = value if unit.strip(" .()[]").lower() in ("k", "kelvin") else None
        else:
            row[key] = hartree(value, unit)

    def feed(self, line, upper, job):
        if re.search(r"\b(?:MD\s+RESTART|RESTART(?:ING)?\s+MD)\b", upper):
            self.current = self.origin = None
            self.first = 0
            self.in_table = False
            self._new_segment()
            return True
        if "TIME" in upper:
            d = _DUR.search(line)
            if d:
                t = femtosecond(number(d[2]), d[3])
                if "STEP" in d[1].upper():
                    self.dt = t if t and t > 0 else None
                else:
                    self.origin = t
                return False
        if "STEP" in upper:
            start = _START.search(line)
            if start:
                self.first = int(start[1])
        loop = _LOOP.search(line) if "STARTING MD LOOP" in upper else None
        if loop:
            self.total, self.in_table, self.current = int(loop[1]), True, None
            self.headers, self.units, self.cuts = [], [], []
            self._new_segment()
            return True
        if "FINISHED MD RUN" in upper:
            self.finished = True
            self.current = None
            self.in_table = False
            self.origin, self.first = None, 0
            return True
        if self.in_table:
            if "|" in line and "STEP" in upper:
                self.cuts = [i for i, c in enumerate(line) if c == "|"]
                self._left_bar = int(line.strip().startswith("|"))
                self.headers = [
                    _label(re.sub(r"[\[(].*?[\])]", "", x)) for x in line.strip().strip("|").split("|")
                ]
                self.units = [
                    m[1] if (m := re.search(r"[\[(]([^)\]]+)", x)) else ""
                    for x in line.strip().strip("|").split("|")
                ]
                return True
            if self.headers and "|" in line and ("[" in line or "(" in line):
                self.units = [x.strip(" ()[]") for x in line.split("|")[self._left_bar :]]
                return True
            if not self.headers and line.lstrip()[:1].isdigit():
                # A few abbreviated reports omit the unit header. Keep the
                # numeric columns raw, without inventing an energy or time unit.
                cells = line.split()
                if (
                    len(cells) in (8, 9, 10, 11)
                    and cells[0].isdecimal()
                    and all(number(x) is not None for x in cells)
                ):
                    point = self._start(int(cells[0]), job)
                    self._put(point, "time_fs", cells[1], "")
                    t = 4 if len(cells) == 8 else 5
                    self._put(point, "temp_k", cells[t], "K")
                    for field, token in zip(("e_kin", "e_pot", "e_tot"), cells[t + 1 :]):
                        self._put(point, field, token, "")
                    return True
            if self.headers and line.strip().lstrip("| ").strip()[:1].isdigit():
                if "|" in line:
                    tokens = [x.strip() for x in line.strip().strip("|").split("|")]
                else:
                    tokens = [
                        line[a + 1 : b].strip()
                        for a, b in zip([-1] + self.cuts, self.cuts + [len(line)])
                    ]
                    if not tokens[0].isdecimal() or any(" " in x for x in tokens):
                        # A compact, space-delimited row is usable only if it exactly
                        # agrees with the known column map. Missing cells stay empty.
                        tokens = line.split()
                        if len(tokens) == 8 and len(self.headers) >= 9 and self.headers[4] == "tgrad":
                            tokens.insert(4, "")
                        if not len(tokens) == len(self.headers) and not (
                            len(tokens) == 9 and len(self.headers) >= 9 and self.headers[8] == "etot"
                        ):
                            return True
                if tokens and tokens[0].isdecimal():
                    row = self._start(int(tokens[0]), job)
                    for label, token, unit in zip(self.headers, tokens, self.units):
                        key = _MD_LABELS.get(label)
                        if key:
                            self._put(row, key, token, unit)
                    return True
        md = _STEP.search(line) if "STEP" in upper else None
        if md:
            self.current = self._start(int(md[1]), job)
            time = re.search(rf"\bTIME\s*[:=]?\s*({PATTERN})\s*(\w+)", line[md.end() :], re.I)
            if time:
                self._put(self.current, "time_fs", time[1], time[2])
            return True
        if self.current is not None:
            value = _MD_VALUE.match(line)
            if value:
                kind = _MD_LABELS[_label(value[1])]
                unit = value[2] or value[3] or ""
                if not unit or _label(unit) in _MD_LABELS:
                    unit = value[5].strip()
                self._put(self.current, kind, value[4], unit)
                return True
        return False

    def snapshot(self):
        return {
            "steps": [dict(row, raw=dict(row["raw"])) for row in self.rows],
            "planned_steps": self.total,
            "segment": self.run,
            "finished": self.finished,
        }


def frame_links(rows, frames):
    """Match only unique, consistent (segment, step, time) evidence, in linear time."""
    from collections import defaultdict

    steps, times = defaultdict(list), defaultdict(list)
    segments = []
    for i, row in enumerate(rows):
        seg = row.get("segment", 0)
        if not segments or segments[-1] != seg:
            segments.append(seg)
        step = row.get("step")
        when = row.get("time_fs")
        if step is not None:
            steps[step].append(i)
        if when is not None:
            times[round(when, 6)].append(i)
    keys = []
    n = 0
    previous = None
    for f in frames:
        caption = f.get("comment", "") or ""
        step = f.get("md_step", f.get("step"))
        when = f.get("time_fs")
        if step is None and (
            match := re.search(r"\b(?:step|iter(?:ation)?)\s*[:=#]?\s*(\d+)\b", caption, re.I)
        ):
            step = int(match[1])
        if when is None and (match := re.search(rf"({PATTERN})\s*_?\s*(fs|ps|as|ns)\b", caption, re.I)):
            when = femtosecond(number(match[1]), match[2])
        if previous is not None:
            if (step is not None and previous[0] is not None and step < previous[0]) or (
                when is not None and previous[1] is not None and when < previous[1]
            ):
                n += 1
        keys.append((step, when, f.get("segment"), n))
        previous = (step, when)
    result = {}
    ambiguous = set()
    for index, (step, when, segment, part) in enumerate(keys):
        if segment is None and n and n + 1 == len(segments):
            segment = segments[part]
        matches = (
            steps.get(step, ())
            if step is not None
            else times.get(round(when, 6), ())
            if when is not None
            else ()
        )
        valid = []
        for i in matches:
            row = rows[i]
            if segment is not None and row.get("segment", 0) != segment:
                continue
            t = row.get("time_fs")
            if when is not None and t is not None and abs(when - t) > 1.0e-5:
                continue
            valid.append(i)
        if len(valid) == 1:
            i = valid[0]
            if i in result:
                ambiguous.add(i)
            result[i] = index
    return {i: k for i, k in result.items() if i not in ambiguous}
