"""Bound properties to the current invocation and job, on streams of either width."""

from __future__ import annotations

import re
from core.cancellation import parsing_checkpoint
from core.textio import char_width


class Scope:
    def __init__(self, source, encoding=None):
        self.source = source
        self.encoding = encoding
        self.width = char_width(encoding) if encoding else 1

    def key(self, word):
        return word.encode(self.encoding) if self.encoding else word

    def read(self, left, right):
        chunk = self.source[left:right]
        return chunk.decode(self.encoding, errors="replace") if self.encoding else chunk

    def last(self, marker, limit=None):
        return self.source.rfind(self.key(marker), 0, len(self.source) if limit is None else limit)

    def last_run(self):
        # Ignore quoted keywords and banner text in program diagnostics.
        marker = self.key("Program Version")
        pos = 0
        heads = []
        while (i := self.source.find(marker, pos)) >= 0:
            parsing_checkpoint()
            pos = i + len(marker)
            line = self.read(max(0, i - 96 * self.width), i).rsplit("\n", 1)[-1]
            if line.strip("\ufeff \t\r"):
                continue
            if re.match(r"\s+\d+(?:\.\d+)*\b", self.read(pos, pos + 64 * self.width)):
                heads.append(i)
        if not heads:
            return 0, 1
        if len(heads) == 1 and not any(
            self.last(m, heads[0]) >= 0
            for m in ("ORCA TERMINATED", "FINAL SINGLE POINT ENERGY", "ERROR TERMINATION")
        ):
            return 0, 1
        return heads[-1], max(2, len(heads))

    def normal(self):
        normal = self.last("ORCA TERMINATED NORMALLY")
        if normal < 0:
            return False
        return not any(
            self.source.find(self.key(mark), normal) >= 0
            for mark in (
                "ORCA finished by error termination",
                "ERROR TERMINATION",
                "ORCA TERMINATED ABNORMALLY",
                "VIBRATIONAL FREQUENCIES",
                "FINAL SINGLE POINT ENERGY",
                "CARTESIAN COORDINATES (ANGSTROEM)",
            )
        )

    def energy(self, stop):
        offset = self.last("FINAL SINGLE POINT ENERGY", stop)
        if offset < 0:
            return None
        match = re.search(r"ENERGY\s+([-+.\dEDed]+)", self.read(offset, offset + 140 * self.width))
        if match:
            try:
                return float(match[1].upper().replace("D", "E"))
            except ValueError:
                return None

    def metadata(self, run, offset, job=1):
        return {
            "run": run,
            "job": job,
            "offset": offset,
            "end": offset + len(self.source),
            "offset_unit": "byte" if self.encoding else "character",
        }

    def report(self, start, end, active, read_atoms):
        """Capture the source geometry and energy for a selected complete frequency block."""
        geometry_marker = "CARTESIAN COORDINATES (ANGSTROEM)"
        position = self.last(geometry_marker, start)
        bohr = position < 0
        if bohr:
            position = self.last("CARTESIAN COORDINATES (A.U.)", start)
        atoms = read_atoms(position, start, bohr) if position >= 0 else []
        energy = self.energy(start)
        latest_energy = active.get("energy")
        latest_geometry = active.get("geometry")
        match = not (atoms and latest_geometry and atoms != latest_geometry)
        if energy is not None and latest_energy is not None and abs(energy - latest_energy) > 1.0e-7:
            match = False
        if position < 0 and latest_geometry and self.last(geometry_marker) > start:
            match = False
        if end < len(self.source) and any(
            self.source.find(self.key(m), end) >= 0
            for m in ("GEOMETRY OPTIMIZATION CYCLE", "FINAL SINGLE POINT ENERGY", geometry_marker)
        ):
            match = False
        return dict(
            start=start, end=end, geometry_offset=position, energy=energy, same_geometry=match
        ), atoms
