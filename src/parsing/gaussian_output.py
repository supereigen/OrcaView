"""Streaming Gaussian results with explicit per-job and per-orientation boundaries."""

from __future__ import annotations

import math
import re
from collections import deque
from pathlib import Path

from core import optimization, textio
from core.cancellation import parsing_checkpoint
from core.i18n import tr
from core.orca_coordinates import BOHR

from .structure_formats import _el_from_z

_F = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][+-]?\d+)?"
_NUMBERS = re.compile(_F)
_CHARGE = re.compile(
    r"Charge\s*=\s*([+-]?\d+)\s+Multiplicity\s*=\s*(\d+)", re.IGNORECASE
)
_VERSION = re.compile(
    r"Gaussian\s+(\d+)\s*(?:,\s*Revision\s+|:\s*\S*?Rev)([\w.]+)", re.IGNORECASE
)
_ORIENT = re.compile(r"^(Standard|Input|Z-Matrix) orientation\s*:", re.IGNORECASE)
_GEOM = re.compile(rf"(\d+)\s+(-?\d+)\s+(?:-?\d+\s+)?({_F})\s+({_F})\s+({_F})\s*$")
_ORB = re.compile(
    r"(?:([Aa]lpha|[Bb]eta)\s+)?(occ|virt)\.\s+eigenvalues\s+--\s*(.*)", re.IGNORECASE
)
_ATOM = re.compile(rf"(\d+)\s+([a-zA-Z]{{1,2}})\s+({_F})(?:\s+({_F}))?(?:\s+.*)?$")
_NBO = re.compile(rf"([a-zA-Z]{{1,2}})\s+(\d+)\s+({_F})(?:\s+.*)?$")
_SIGMA = re.compile(
    rf"(\d+)\s+([A-Za-z]{{1,2}})\s+Isotropic\s*=\s*({_F})(?:\s+Anisotropy\s*=\s*({_F}))?",
    re.IGNORECASE,
)
_UV = re.compile(
    rf"Excited State\s+(\d+)\s*:\s*(.*?)\s+({_F})\s+eV\s+({_F})\s+nm\s+f=\s*({_F})",
    re.IGNORECASE,
)
_FREQ = re.compile(r"Frequencies\s+(-{2,3})\s+(.+)$")
_ENERGY = re.compile(
    rf"^(?:SCF Done:\s+E\(.+?\)\s*=|.*?\b(?:EUMP[2345]|E\(CORR\)|E\(MP2\)|CCSD\(T\)|E\(R?CCSD\)|E\(U?CCSD\))\s*=|ONIOM:\s+extrapolated energy\s*=|Total Energy,\s+E\(TD-HF/TD-DFT\)\s*=)\s*({_F})",
    re.IGNORECASE,
)
_THERMO = {
    "Zero-point correction": "zpe_eh",
    "Thermal correction to Energy": "energy_corr_eh",
    "Thermal correction to Enthalpy": "enthalpy_corr_eh",
    "Thermal correction to Gibbs Free Energy": "gibbs_corr_eh",
    "Sum of electronic and zero-point Energies": "energy_zpe_eh",
    "Sum of electronic and thermal Energies": "inner_energy_eh",
    "Sum of electronic and thermal Enthalpies": "enthalpy_eh",
    "Sum of electronic and thermal Free Energies": "gibbs_eh",
}


def _numbers(line):
    return [optimization.number(token) for token in _NUMBERS.findall(line)]


def _matches_geometry(left, right, atol=0.0001):
    return (
        bool(left)
        and len(left) == len(right)
        and all(
            a["symbol"] == b["symbol"] and all(abs(a[k] - b[k]) <= atol for k in "xyz")
            for a, b in zip(left, right)
        )
    )


def _orbitals(lines, population):
    channels = {"Alpha": [], "Beta": []}
    for line in lines:
        m = _ORB.match(line)
        key = (m[1] or "Alpha").title()
        if "*" in m[3]:
            return []
        channels[key].extend((e, m[2].lower() == "occ") for e in _numbers(m[3]))
    separate = bool(channels["Beta"])
    if (
        not channels["Alpha"]
        or separate
        and len(channels["Alpha"]) != len(channels["Beta"])
    ):
        return []
    output = []
    for k, (spin, energy) in enumerate(channels.items()):
        if not energy:
            continue
        occupied = sum(occ for _, occ in energy)
        if (
            population
            and population[k] != occupied
            or any(occ != (i < occupied) for i, (_, occ) in enumerate(energy))
        ):
            return []
        for idx, (e, occ) in enumerate(energy):
            count = int(occ)
            if not separate:
                count += int(idx < population[1]) if population else int(occ)
            output.append(
                {
                    "index": idx,
                    "occ": float(count),
                    "energy_eh": e,
                    "energy_ev": e * 27.211386245988,
                    "spin": spin,
                    "spin_resolved": separate,
                }
            )
    return output


def _modes(table, count):
    if not table:
        return [], [], []
    frequencies, modes, raman = [], [], []
    for idx, record in sorted(table.items()):
        freq = record["freq"]
        vector = record["vectors"]
        if len(vector) == count and all(
            (i, k) in vector for i in range(count) for k in (0,)
        ):
            rows = [vector[i, 0] for i in range(count)]
        elif len(vector) == count * 3 and all(
            (i, k) in vector for i in range(count) for k in range(3)
        ):
            rows = [[vector[i, k] for k in range(3)] for i in range(count)]
        else:
            rows = []
        if rows and isinstance(rows[0], list):
            modes.append({"mode": idx, "freq": freq, "vectors": rows})
        frequencies.append(
            {
                "mode": idx,
                "freq": freq,
                "kind": "vibration",
                "intensity": record.get("ir"),
                "negative": freq < 0,
                "imaginary": freq < -1.0,
                "reduced_mass": record.get("mass"),
                "force_constant": record.get("force"),
            }
        )
        if "raman" in record:
            raman.append(
                {
                    "mode": idx,
                    "freq": freq,
                    "activity": record["raman"],
                    "depolarization": record.get("depol"),
                }
            )
    return frequencies, modes, raman


class _Job:
    def __init__(self, index, version):
        self.index = index
        self.version = version
        self.route = ""
        self.charge = self.mult = self.population = None
        self.energy = None
        self.normal = self.failed = self.converged = False
        self.count = 0
        self.atoms = []
        self.standard = False
        self.steps, self.trajectory = [], []
        self.modes = {}
        self.shield, self.pairs, self.uvvis = {}, {}, []
        self.charges, self.spins = {}, {}
        self.thermo = []
        self.current_thermo = {}
        self.orbitals = []
        self.vibration_geometry = []
        self.expect_geometry = 0

    def _geometry(self, lines, typ):
        bohr = False
        table = []
        dividers = 0
        for _, text in lines:
            line = text.strip()
            if line.startswith("-----"):
                dividers += 1
                if dividers == 3:
                    break
            elif dividers == 1:
                bohr |= bool(
                    re.search(r"Coordinates\s*\((?:Bohr|A\.U\.)\)", line, re.IGNORECASE)
                )
            elif dividers == 2:
                m = _GEOM.fullmatch(line)
                if not m or int(m[1]) != len(table) + 1:
                    return
                atomic = int(m[2])
                symbol = _el_from_z(atomic) if atomic > 0 else None
                factor = BOHR if bohr else 1.0
                x, y, z = [optimization.number(v) * factor for v in m.groups()[2:]]
                table.append(
                    {"symbol": symbol, "x": x, "y": y, "z": z, "center": int(m[1]) - 1}
                )
            elif not line or dividers == 0:
                if not dividers:
                    return
        if dividers != 3 or not table or any(not r["symbol"] for r in table):
            return
        if self.expect_geometry and self.expect_geometry != len(table):
            return
        if typ == "standard" or not self.standard:
            if typ == "standard":
                self.standard = True
            if self.atoms and not _matches_geometry(self.atoms, table, atol=1.0e-6):
                # Population and other results are bound to the geometry they describe.
                # Keep the trajectory history, never paste the previous step onto a new one.
                self.charges.clear()
                self.spins.clear()
                self.orbitals = []
                self.uvvis.clear()
                self.shield.clear()
                self.pairs.clear()
                self.modes.clear()
                self.thermo.clear()
                self.current_thermo = {}
                self.energy = None
            self.atoms = table

    def _property(self, scheme, lines, spin=False, cm5=False, *, spin_only=False):
        if not spin_only:
            self.charges.pop(scheme, None)
        self.spins.pop(scheme, None)
        if cm5:
            self.charges.pop("cm5", None)
        coupled = []
        data = []
        spin_values = []
        for _ in range(len(self.atoms) + 9):
            item = next(lines, None)
            if item is None:
                break
            text = item[1].strip()
            if scheme == "nbo":
                m = _NBO.match(text)
                if m:
                    symbol, index, charge = (
                        m[1].capitalize(),
                        int(m[2]) - 1,
                        optimization.number(m[3]),
                    )
            else:
                m = _ATOM.match(text)
                if m:
                    index, symbol, charge = (
                        int(m[1]) - 1,
                        m[2].capitalize(),
                        optimization.number(m[3]),
                    )
            if not m:
                if data:
                    return
                continue
            if (
                not 0 <= index < len(self.atoms)
                or index != len(data)
                or symbol != self.atoms[index]["symbol"]
            ):
                return
            data.append(
                {
                    "index": index,
                    "element": symbol,
                    "charge": charge,
                    "normalized": True,
                }
            )
            if cm5 and re.fullmatch(_F, text.split()[-1]):
                coupled.append(
                    {
                        "index": index,
                        "element": symbol,
                        "charge": optimization.number(text.split()[-1]),
                    }
                )
            if spin_only:
                spin_values.append(
                    {
                        "index": index,
                        "element": symbol,
                        "spin": charge,
                        "scheme": scheme,
                    }
                )
            elif spin and m[4]:
                spin_values.append(
                    {
                        "index": index,
                        "element": symbol,
                        "spin": optimization.number(m[4]),
                        "scheme": scheme,
                    }
                )
            if len(data) == len(self.atoms):
                if not spin_only:
                    self.charges[scheme] = data
                if cm5 and len(coupled) == len(data):
                    self.charges["cm5"] = coupled
                if len(spin_values) == len(data):
                    self.spins[scheme] = spin_values
                return

    def _coupling(self, lines, back):
        cols = []
        pairs = {}
        for n, text in lines:
            values = text.split()
            if values and all(x.isdigit() for x in values) and len(values) <= 6:
                cols = [int(x) - 1 for x in values]
            elif cols and len(values) > 1 and values[0].isdigit():
                i = int(values[0]) - 1
                for j, token in zip(cols, values[1:]):
                    if not re.fullmatch(_F, token) or not 0 <= j < i < len(self.atoms):
                        continue
                    pairs[j, i] = {
                        "atom_a": j,
                        "atom_b": i,
                        "element_a": self.atoms[j]["symbol"],
                        "element_b": self.atoms[i]["symbol"],
                        "j_hz": optimization.number(token),
                    }
            else:
                back.append((n, text))
                break
        self.pairs = pairs

    def _vibrations(self, m, previous, lines, back):
        high = m[1] == "---"
        freqs = _numbers(m[2])
        numbers = []
        for prior in reversed(previous):
            fields = prior.split()
            if len(fields) == len(freqs) and all(v.isdigit() for v in fields):
                numbers = list(map(int, fields))
                break
        if not numbers:
            numbers = list(range(len(self.modes) + 1, len(self.modes) + 1 + len(freqs)))
        if numbers and numbers[0] == 1 and self.modes:
            if high or not self.modes.get(1, {}).get("high"):
                self.modes.clear()
                self.thermo.clear()
        self.vibration_geometry = self.atoms
        group = []
        for number, freq in zip(numbers, freqs):
            rec = {"freq": freq, "vectors": {}, "high": high}
            old = self.modes.get(number)
            if old and old.get("high") and not high and abs(old["freq"] - freq) < 0.005:
                rec = old
            self.modes[number] = rec
            group.append(rec)
        for _ in range(16):
            item = next(lines, None)
            if item is None:
                return
            line = item[1].strip()
            if line.lower().startswith(("atom  ", "coord atom", "atom an", "coord  ")):
                break
            if "--" not in line:
                back.append(item)
                return
            parts = re.split(r"\s+-{2,3}\s*", line, 1)
            if len(parts) < 2:
                back.append(item)
                return
            label, raw = parts
            name = next(
                (
                    key
                    for word, key in (
                        ("IR Inten", "ir"),
                        ("Raman Activ", "raman"),
                        ("Depolar (P)", "depol"),
                        ("Depolar --", "depol"),
                        ("Red", "mass"),
                        ("Frc", "force"),
                        ("Force constants", "force"),
                    )
                    if label.startswith(word)
                ),
                None,
            )
            if name:
                for record, value in zip(group, raw.split()):
                    if re.fullmatch(_F, value):
                        record[name] = optimization.number(value)
        for n, line in lines:
            fields = line.split()
            if not fields or not fields[0].isdigit() or len(fields) < 3:
                back.append((n, line))
                break
            if not all(v.isdigit() for v in fields[: 3 if high else 2]):
                back.append((n, line))
                break
            if high:
                index, atom, atomic = map(int, fields[:3])
                a = atom - 1
                component = index - 1
                size = 1
                raw = fields[3:]
            else:
                a, atomic = int(fields[0]) - 1, int(fields[1])
                component = 0
                size = 3
                raw = fields[2:]
            if (
                not 0 <= component < 3
                or not 0 <= a < len(self.atoms)
                or _el_from_z(atomic) != self.atoms[a]["symbol"]
            ):
                back.append((n, line))
                break
            if len(raw) != size * len(group) or not all(
                re.fullmatch(_F, t) for t in raw
            ):
                break
            for j, record in enumerate(group):
                if not high and record.get("high"):
                    continue
                vals = [optimization.number(v) for v in raw[j * size : j * size + size]]
                record["vectors"][a, component] = vals[0] if high else vals
            if a + 1 == len(self.atoms) and (not high or component == 2):
                break

    def _curve(self, lines, back):
        step = optimization.Step(self.energy, opt_cycle=len(self.steps) + 1)
        for n, text in lines:
            parsed = optimization.parse_table_row(text)
            if not parsed:
                back.append((n, text))
                break
            key, value, target, converged = parsed
            step.values[key] = value
            step.targets[key] = target
            if converged is not None:
                step.converged[key] = converged
        if step.values and self.atoms:
            if (
                self.steps
                and self.energy is not None
                and self.steps[-1].energy is not None
            ):
                step.values["energy_change"] = self.energy - self.steps[-1].energy
            self.steps.append(step)
            self.trajectory.append(
                {
                    "atoms": self.atoms,
                    "energy": self.energy,
                    "opt_cycle": step.opt_cycle,
                }
            )

    def consume(self, line, previous, lines, back):
        def block():
            for item in lines:
                # A truncated table must not consume the first line of a later job,
                # a termination marker, or a new property block.
                raw = item[1].strip()
                if (
                    raw.startswith(
                        (
                            "Link1:",
                            "--Link1--",
                            "Entering Gaussian System",
                            "Normal termination",
                            "Error termination",
                            "#",
                            "SCF Done:",
                            "Frequencies --",
                            "Mulliken charges:",
                        )
                    )
                    or _ORIENT.match(raw)
                    or _CHARGE.match(raw)
                ):
                    back.append(item)
                    break
                yield item

        if line.startswith("#") and not self.route:
            pending = [line]
            for n, text in block():
                if text.strip().startswith("---") or not text.strip():
                    break
                if len(pending) > 200 or _CHARGE.match(text.strip()):
                    back.append((n, text))
                    break
                pending.append(text.strip())
            self.route = "".join(pending)
        elif match := _VERSION.match(line):
            self.version = f"{match[1]} Rev {match[2].rstrip('.')}"
        elif match := _CHARGE.match(line):
            if self.charge is None or "fragment" not in line.lower():
                self.charge, self.mult = int(match[1]), int(match[2])
        elif match := _ORIENT.match(line):
            self._geometry(block(), match[1].lower())
        elif line.startswith("NAtoms="):
            if match := re.search(r"NAtoms=\s*(\d+)", line):
                self.expect_geometry = int(match[1])
        elif line.startswith("Normal termination of Gaussian"):
            self.normal = True
        elif line.startswith("Error termination"):
            self.failed = True
            self.normal = False
        elif "alpha electrons" in line:
            if match := re.search(
                r"(\d+) alpha electrons\s+(\d+) beta electrons", line
            ):
                self.population = int(match[1]), int(match[2])
        elif line.startswith("Item") and "Converged?" in line:
            self._curve(lines, back)
        elif line.startswith("Optimization completed"):
            self.converged = True
        elif line.startswith(("Alpha", "Beta", "occ.", "virt.")) and _ORB.match(line):
            records = [line]
            for n, text in lines:
                if not _ORB.match(text.strip()):
                    back.append((n, text))
                    break
                records.append(text.strip())
            self.orbitals = _orbitals(records, self.population)
        elif (
            line.startswith("Mulliken")
            and "summed" not in line.lower()
            and re.match(
                r"Mulliken (?:atomic )?(?:charges|charges and spin densities)[: ]*$",
                line,
                re.IGNORECASE,
            )
        ):
            self._property("mulliken", block(), "spin" in line.lower())
        elif re.fullmatch(
            r"Mulliken (?:atomic )?spin densities:?", line, re.IGNORECASE
        ):
            self._property("mulliken", block(), spin_only=True)
        elif line.startswith("Summary of Natural Population Analysis"):
            self._property("nbo", block())
        elif (
            line.lower().startswith(("hirshfeld charges", "hirshfeld atomic charges"))
            and "summed" not in line.lower()
        ):
            self._property(
                "hirshfeld", block(), "spin" in line.lower(), "CM5" in line.upper()
            )
        elif line.startswith(("Charges from ESP fit,", "ESP charges:")):
            method = "chelpg" if "chelpg" in self.route.casefold() else "esp_fit"
            self._property(method, block())
        elif line.startswith("Total nuclear spin-spin coupling J (Hz)"):
            self._coupling(block(), back)
        elif "Isotropic" in line and (m := _SIGMA.match(line)):
            idx = int(m[1]) - 1
            if (
                0 <= idx < len(self.atoms)
                and self.atoms[idx]["symbol"] == m[2].capitalize()
            ):
                self.shield[idx] = {
                    "index": idx,
                    "element": m[2].capitalize(),
                    "isotropic": optimization.number(m[3]),
                    "anisotropy": optimization.number(m[4]) if m[4] else None,
                }
        elif line.startswith("Excited State") and (m := _UV.match(line)):
            if int(m[1]) == 1:
                self.uvvis.clear()
            self.uvvis.append(
                {
                    "transition": f"0 -> {int(m[1])}",
                    "state": int(m[1]),
                    "label": m[2],
                    "energy_ev": optimization.number(m[3]),
                    "wavelength_nm": optimization.number(m[4]),
                    "fosc": optimization.number(m[5]),
                }
            )
        elif line.startswith("Frequencies") and (m := _FREQ.match(line)):
            self._vibrations(m, previous, block(), back)
        elif line.startswith("Temperature") and "Kelvin" in line and "Pressure" in line:
            vals = _numbers(line)
            self.current_thermo = {"qrrho": False}
            if len(vals) >= 2:
                self.current_thermo.update(temperature_k=vals[0], pressure_atm=vals[1])
        elif line.startswith(
            ("Zero-point correction", "Thermal correction to", "Sum of electronic and")
        ):
            name, _, tail = line.partition("=")
            key = _THERMO.get(" ".join(name.split()))
            if key and (values := _numbers(tail)):
                self.current_thermo[key] = values[0]
                if key == "gibbs_eh":
                    t = self.current_thermo
                    if "gibbs_corr_eh" in t:
                        t["electronic_energy_eh"] = values[0] - t["gibbs_corr_eh"]
                    if "enthalpy_eh" in t and t.get("temperature_k", 0) > 0:
                        t["entropy_term_eh"] = t["enthalpy_eh"] - values[0]
                        t["entropy_j_mol_k"] = (
                            t["entropy_term_eh"] * 2625499.64 / t["temperature_k"]
                        )
                    self.thermo.append(t)
                    self.current_thermo = {}
        elif "=" in line and "\\" not in line and (match := _ENERGY.match(line)):
            if math.isfinite(value := optimization.number(match[1])):
                self.energy = value
                self.count += 1

    def finish(self, source):
        frequencies, modes, raman = _modes(self.modes, len(self.atoms))
        if frequencies and not _matches_geometry(self.vibration_geometry, self.atoms):
            modes = []
        # Gaussian's frequency driver may print a one-step stationary-point
        # check, including "Optimization completed", after all normal modes.
        requested = bool(re.search(r"(?i)\bopt(?:imize)?\b", self.route))
        opt = bool(self.steps) and (
            requested or len(self.steps) > 1 or (self.converged and not frequencies)
        )
        ts = opt and bool(re.search(r"(?i)\b(?:ts|qst2|qst3|saddle)\b", self.route))
        curve = None
        frames = []
        if opt:
            curve = optimization.Result(
                "Gaussian",
                self.version,
                self.steps,
                [f["freq"] for f in frequencies],
                self.converged,
                self.normal,
                str(source),
                kind="ts" if ts else "opt",
                is_ts=ts,
            ).to_dict()
            frames = self.trajectory
        if self.atoms and (
            not frames or not _matches_geometry(frames[-1]["atoms"], self.atoms)
        ):
            frames.append({"atoms": self.atoms, "energy": self.energy})
        task = (
            "optfreq"
            if opt and frequencies
            else "freq"
            if frequencies
            else "ts"
            if ts
            else "opt"
            if opt
            else "tddft"
            if self.uvvis
            else "nmr"
            if self.shield or self.pairs
            else "sp"
        )
        return {
            "job": self.index,
            "program": "Gaussian",
            "program_version": self.version,
            "task": task,
            "gauss_route": self.route,
            "n_atoms": len(self.atoms),
            "charge": self.charge,
            "multiplicity": self.mult,
            "geometry": self.atoms,
            "frames": frames,
            "final_energy": self.energy,
            "n_energy_lines": self.count,
            "terminated_normally": bool(self.normal and not self.failed),
            "failed": self.failed,
            "converged": bool(opt and self.converged),
            "is_opt": opt,
            "is_ts": ts,
            "is_irc": False,
            "opt_curve": curve,
            "frequencies": frequencies,
            "normal_modes": modes,
            "raman": raman,
            "thermochemistry": self.thermo,
            "nmr": list(self.shield.values()),
            "nmr_2d": list(self.pairs.values()),
            "nmr_status": {"job": self.index, "normal": self.normal},
            "charges": self.charges,
            "spin_population": self.spins,
            "orbital_energies": self.orbitals,
            "uvvis": self.uvvis,
            "origin": {"job": self.index, "run": 1},
        }


def parse_output(path, progress=None):
    p = Path(path)
    jobs = []
    size = p.stat().st_size
    with p.open("rb") as stream:
        enc = textio.detect_encoding(stream.read(8192))[0]

    def source(handle):
        offset = 0
        for idx, raw in enumerate(handle):
            offset += len(raw)
            if idx % 1024 == 0:
                parsing_checkpoint()
                if progress:
                    progress(
                        min(94, 7 + int(86 * offset / max(1, size))),
                        tr("正在解析计算结果…"),
                    )
            yield idx, raw

    def boundary(line):
        return (
            line.startswith(("Link1:", "--Link1--", "Entering Gaussian System"))
            or (job.normal or job.failed)
            and (line.startswith("#") or _VERSION.match(line))
        )

    with p.open("r", encoding=enc, errors="replace") as handle:
        job = _Job(1, "")
        previous = deque(maxlen=5)
        lines = source(handle)
        back = deque()
        while True:
            item = back.popleft() if back else next(lines, None)
            if item is None:
                break
            n, raw = item
            line = raw.strip()
            if not line:
                continue
            if boundary(line) and (
                job.atoms
                or job.count
                or job.charge is not None
                or job.failed
                or job.normal
            ):
                jobs.append(job.finish(p))
                job = _Job(len(jobs) + 1, job.version)
                previous.clear()
            job.consume(line, previous, lines, back)
            previous.append(line)
        jobs.append(job.finish(p))
    current = jobs[-1]
    if not current["geometry"]:
        raise ValueError(tr("未找到可用的分子坐标。"))
    doc = dict(
        current,
        schema_version=2,
        source_file=p.name,
        source_path=str(p.absolute()),
        encoding=enc,
        file_kind="gaussian_out",
    )
    # An automatic harmonic continuation can display its preceding optimization,
    # never borrow energy, terminations, modes or orbital levels across jobs.
    if (
        len(jobs) > 1
        and current["frequencies"]
        and not current["is_opt"]
        and re.search(r"(?i)\bgeom\s*=\s*(?:all)?check", current["gauss_route"])
    ):
        old = jobs[-2]
        if (
            old["opt_curve"]
            and old["converged"]
            and old["terminated_normally"]
            and (old["charge"], old["multiplicity"])
            == (current["charge"], current["multiplicity"])
            and _matches_geometry(old["geometry"], current["geometry"])
        ):
            doc.update(
                is_opt=True,
                is_ts=old["is_ts"],
                opt_curve=old["opt_curve"],
                frames=old["frames"],
                converged=old["converged"],
                task="optfreq",
                optimization_job=old["job"],
            )
    doc["jobs"] = [
        {
            k: entry[k]
            for k in (
                "job",
                "task",
                "charge",
                "multiplicity",
                "final_energy",
                "n_atoms",
                "converged",
                "terminated_normally",
                "failed",
            )
        }
        for entry in jobs
    ]
    if len(jobs) > 1:
        doc["job_results"] = jobs[:-1]
    if progress:
        progress(97, tr("正在解析计算结果…"))
    return doc
