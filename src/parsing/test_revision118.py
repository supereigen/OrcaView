"""Regression cases for attribution, unit conversion and missing mode columns."""

import re
import tempfile
import unittest
from pathlib import Path

from .composite import detect_composite_pairs
from .hess import parse_hess
from .orca_out import _parse_large, _parse_text, quick_peek_orca_out

DATA = Path(__file__).resolve().parents[2] / "tests/data"


class OutputRevision(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.p = self.root / "mini.out"
        self.water = (DATA / "orca6/h2o_opt_freq_b3lyp.out").read_text(
            encoding="utf8", errors="replace"
        )

    def variants(self, s):
        self.p.write_text(s, encoding="utf8")
        yield _parse_text(s, "utf8", self.p)
        yield _parse_large(self.p)

    def test_step_attribution_and_partial(self):
        s = self.water
        starts = [
            m.start() for m in re.finditer(r"CARTESIAN COORDINATES \(ANGSTROEM\)", s)
        ]
        for d in self.variants(s[: s.index("\n\n", starts[3]) + 2]):
            self.assertIsNone(d["final_energy"])
            self.assertFalse(d["charges"]["mulliken"])
            self.assertFalse(d["orbital_energies"])
            prev = {r["field"]: r["step"] for r in d["property_history"]}
            self.assertEqual(
                (prev["energy"], prev["orbitals"], prev["mulliken"]), (3, 1, 1)
            )
            self.assertIsNone(quick_peek_orca_out(self.p)["final_energy"])
        for d in self.variants(s[: s.index("\n  H", starts[-1])]):
            self.assertEqual([len(f["atoms"]) for f in d["frames"]], [3] * 4)
            self.assertTrue(d["geometry_pending"])
            self.assertFalse(d["converged"])
            self.assertEqual(quick_peek_orca_out(self.p)["n_atoms"], 3)
        for d in self.variants(s):
            self.assertAlmostEqual(d["charges"]["mulliken"][0]["charge"], -0.793726)

    def test_energy_echo_and_neb(self):
        neb = "".join(
            f"{label} (ANGSTROEM)\n----\nH 0 0 0\nH {d} 0 0\n\n"
            for label, d in zip(("REACTANT", "SADDLE POINT", "PRODUCT"), (1, 1.5, 2))
        )
        for suffix in ("D+02", "E+02"):
            for d in self.variants(
                neb
                + "| 1> # HURRAY ORCA TERMINATED NORMALLY\n| 2> FINAL SINGLE POINT ENERGY -3.0\n"
            ):
                self.assertEqual(d["geometry"][1]["x"], 1.5)
                self.assertEqual(len(d["frames"]), 3)
                self.assertFalse(d["converged"] or d["terminated_normally"])
                self.assertIsNone(d["final_energy"])
            for d in self.variants(
                "CARTESIAN COORDINATES (ANGSTROEM)\nH 0 0 0\n\nFINAL SINGLE POINT ENERGY -1.002300"
                + suffix
                + "\n"
            ):
                self.assertAlmostEqual(d["final_energy"], -100.23)
                self.assertEqual(quick_peek_orca_out(self.p)["final_energy"], -100.23)
        for enc in ("utf-8", "utf-16"):
            self.p.write_text(neb, encoding=enc)
            self.assertEqual(
                _parse_large(self.p)["geometry"],
                quick_peek_orca_out(self.p)["geometry"],
            )

    def test_mass_and_bohr(self):
        s = self.water.replace("1.008 ", "2.014 ")
        old = _parse_text(s, "utf8", self.p)
        s = re.sub(r"CARTESIAN COORDINATES \(ANGSTROEM\).*?\n\n", "", s, flags=re.S)
        for d in self.variants(s):
            self.assertEqual(d["atomic_masses"], [15.999, 2.014, 2.014])
            for a, b in zip(old["geometry"], d["geometry"]):
                for k in "xyz":
                    self.assertAlmostEqual(a[k], b[k], delta=1.0e-6)
        high = dict(
            old,
            task="sp",
            is_opt=False,
            route="DLPNO-CCSD(T) def2-QZVP",
            frequencies=[],
            thermochemistry=[],
        )
        for key in ("converged", "scf_converged"):
            self.assertFalse(detect_composite_pairs([dict(old, **{key: False}), high]))

    def test_hess_missing_row_keeps_peaks(self):
        s = (DATA / "water_raman.hess").read_text()
        before, block = s.split("$normal_modes", 1)
        matrix, tail = block.split("$", 1)
        rows = matrix.splitlines()
        i = max(i for i, l in enumerate(rows) if l.split()[:1] == ["8"])
        for change in [[], [rows[i], rows[i]]]:
            self.p.write_text(
                before
                + "$normal_modes"
                + "\n".join(rows[:i] + change + rows[i + 1 :])
                + "\n$"
                + tail
            )
            d = parse_hess(self.p)
            self.assertFalse(d["hess_complete"])
            self.assertEqual(len(d["frequencies"]), 9)
            self.assertNotIn(8, [r["mode"] for r in d["normal_modes"]])
