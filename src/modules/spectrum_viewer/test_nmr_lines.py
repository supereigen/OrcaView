"""Independent NMR acceptance cases, no ORCA or network required."""

import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from core.nmr_peaks import read_peaks
from core.nmr_reference import frequency, nucleus

from . import build_specs
from . import nmr_lines as lines
from . import nmr_spin as spin
from .nmr_controls import export_data
from .preview import _reduce, _series


def protons(xs):
    return {
        "nmr": [
            {"index": i, "element": "H", "isotropic": 31.8 - x}
            for i, x in enumerate(xs)
        ]
    }


def coupled():
    return {
        "nmr": [
            {"index": 0, "element": "C", "isotope": 13, "isotropic": 58.0},
            {"index": 1, "element": "H", "isotope": 1, "isotropic": 25.0},
            {"index": 2, "element": "F", "isotope": 19, "isotropic": 190.0},
        ],
        "nmr_2d": [
            {"atom_a": 0, "atom_b": 1, "j_hz": 148.0},
            {"atom_a": 0, "atom_b": 2, "j_hz": -21.0},
            {"atom_a": 1, "atom_b": 2, "j_hz": 6.0},
        ],
    }


class LineTests(unittest.TestCase):
    def test_units_isotopes_and_shielding_axis(self):
        for v in ("H", "1H", "¹H"):
            self.assertEqual(nucleus({"element": v}), "H")
            self.assertEqual(nucleus({"element": "H", "isotope": v}), "H")
        for v in ("C", "13C", "¹³C"):
            self.assertEqual(nucleus({"element": v}), "C")
            self.assertAlmostEqual(frequency(v, 400.0), 100.6, delta=0.05)
        self.assertEqual(nucleus({"element": "H", "isotope": "²"}), "2H")
        self.assertNotEqual(nucleus({"element": "D"}), "H")
        self.assertEqual(nucleus({"element": "C", "isotope": "12C"}), "12C")
        self.assertAlmostEqual(
            lines.widths("C", lines.settings_for("13C"))[0], 0.0199, places=4
        )
        config = lines.settings_for("H")
        width, _ = lines.widths("¹H", config)
        self.assertEqual(width, 0.0025)
        data = build_specs(protons([1.0, 8.0]), nmr_references={"1H": None})
        spec = data["NMR"]
        self.assertEqual(spec["coordinate"], "σ")
        self.assertNotEqual(lines.limits(spec, spec["peaks"], width), (0.0, 11.0))
        self.assertIsNone(lines.observed("Xe", config))
        self.assertEqual(
            lines.widths("Xe", dict(config, observed=111.0)), (1 / 111.0, 0.0)
        )

    def test_shape_half_height_and_relative_area(self):
        for width in (0.0025, 0.02):
            for components in ((width, 0.0), (0.0, width), (width, width)):
                half = 0.5 * lines.effective(components)
                heights = lines.profile([-half, 0.0, half], *components)
                np.testing.assert_allclose(
                    heights[[0, 2]] / heights[1], 0.5, atol=2.0e-4
                )
                xs = np.linspace(-400 * width, 400 * width, 40001)
                ys = lines.profile(xs, *components)
                self.assertAlmostEqual(np.sum(ys) * (xs[1] - xs[0]), 1.0, delta=0.001)
        # Unit-area Voigt centre from erfc of the imaginary argument.
        sigma = 0.8 / math.sqrt(8 * math.log(2))
        z = 0.3 / (sigma * math.sqrt(2))
        self.assertAlmostEqual(
            lines.profile(0.0, 0.6, 0.8),
            math.exp(z * z) * math.erfc(z) / (sigma * math.sqrt(2 * math.pi)),
            places=11,
        )

    def test_narrow_peaks_and_thumbnail_extrema(self):
        xs = [5.963, 5.952, 4.078, 4.676, 4.495, 3.700, 0.007, -0.260]
        spec = build_specs(protons(xs))["NMR"]
        np.testing.assert_allclose([x for x, _ in spec["peaks"]], xs)
        x, y = lines.sample(spec["peaks"], 5.94, 5.98, (0.0025, 0.0))
        maxima = np.where((y[1:-1] > y[:-2]) & (y[1:-1] > y[2:]))[0] + 1
        np.testing.assert_allclose(x[maxima], [5.952, 5.963], atol=0.00005)
        full = _series(spec, 1.0)
        self.assertEqual(_reduce(full)[1:3], (11.0, 0.0))
        self.assertGreater(max(full[1]), 250.0)
        self.assertTrue(any(abs(v - 0.007) < 0.0001 for v in full[0]))
        for n in (800, 1300):
            rx, ry = lines.reduce_columns(x, y, n)
            self.assertEqual(len(rx), len(ry))
            self.assertEqual(max(ry), max(y))
        for action in ("lines", "atoms"):
            hdr, rows, meta = export_data(spec, action)
            self.assertEqual(len(rows), 8)
            self.assertIn("ppm", " ".join(hdr))
            self.assertIn("MHz", " ".join(meta))
        _, curve, _ = export_data(spec, "curve")
        values = list(curve)
        self.assertGreater(len(values), 44000)
        self.assertLess(values[0][0], -0.26)
        self.assertGreater(values[-1][0], 11.0)

    def test_limits_do_not_drift(self):
        for nu, high in (("¹H", 11.0), ("13C", 240.0)):
            default = lines.limits(
                {"nucleus": nu, "coordinate": "δ"}, [(6.0, 1.0)], 0.0025
            )
            self.assertEqual(default, (0.0, high))
            bounds = lines.bounds(default, [(0.007, 1.0), (high / 2, 1.0)], 0.0025)
            low, top = default
            for _ in range(100):
                low, top = lines.clamp(low - 10.0, top + 10.0, bounds)
            self.assertAlmostEqual(top - low, 1.3 * high, places=10)
            self.assertAlmostEqual(low, -0.15 * high, places=10)
            left, right = lines.clamp(2.0, 2.00000001, bounds)
            self.assertAlmostEqual(right - left, 1.e-8,places=13)
            self.assertEqual(lines.clamp(8.0, 3.0, bounds), (3.0, 8.0))
        b = lines.bounds((0.0, 240.0), [(285.0, 1.0)], 0.02)
        self.assertGreater(b[1], 285.0)
        self.assertAlmostEqual(lines.clamp(1.0e8, 1.0e8 + 1, b)[1], b[1])

    def test_recorded_transitions_are_not_split(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "simulation.out"
            path.write_text(
                "NMR Spectrum simulated based on computed shieldings and coupling constants\n"
                "Simulated spectrometer frequency : 600.00 MHz\n"
                "Lines coalesce below 0.0100 Hz difference\n"
                "NMR Peaks for atom type 1, ref value 31.8000 ppm :\n"
                "Atom   shift[ppm]   rel.intensity\n   2  1.1  1.\n   2  1.2  3.\n"
            )
            spec = build_specs(read_peaks(path))["NMR"]
            self.assertTrue(spec["recorded"])
            self.assertEqual(spec["options"]["field"], 600.0)
            self.assertEqual(spec["coalescence"], 0.01)
            self.assertEqual(spec["fwhm"], 1 / 600.0)
            self.assertEqual(spec["peaks"], [(1.1, 1.0), (1.2, 3.0)])
            self.assertEqual(spec["ids"], [2, 2])
            path.write_text(path.read_text() + "2 invalid 1.\n")
            with self.assertRaises(ValueError):
                read_peaks(path)


class SpinTests(unittest.TestCase):
    def test_ethyl_binomials(self):
        data = protons([1.1] * 3 + [3.4] * 2)
        data["nmr_2d"] = [
            {"atom_a": i, "atom_b": j, "j_hz": 7.0} for i in range(3) for j in (3, 4)
        ]
        spec = build_specs(data)["NMR"]
        for field in (400.0, 600.0):
            opts = dict(
                spec["options"],
                mode="coupled",
                field=field,
                groups=(("magnetic", (0, 1, 2)), ("exchange", (3, 4))),
            )
            transitions = spin.solve(spec["system"], "H", opts)
            self.assertEqual(len(transitions), 7)
            np.testing.assert_allclose(
                [t.area for t in transitions], [0.75, 1.5, 0.75, 0.25, 0.75, 0.75, 0.25]
            )
            for section in (transitions[:3], transitions[3:]):
                np.testing.assert_allclose(
                    np.diff([t.ppm for t in section]) * field, 7.0
                )
            self.assertEqual(transitions[4].atoms, (3, 4))
        self.assertEqual(len(spec["peaks"]), 5)
        self.assertEqual(len(spin.plain(spec["system"], "H", spec["options"])), 5)

    def test_ab_shift_intensity_and_ambiguity(self):
        for field in (400.0, 600.0):
            data = protons([1.0, 1.01])
            data.update(nmr_2d=[{"atom_a": 0, "atom_b": 1, "j_hz": 7.0}])
            spec = build_specs(data)["NMR"]
            opts = dict(spec["options"], mode="coupled", field=field)
            result = spin.solve(spec["system"], "H", opts)
            d, c = math.hypot(0.01 * field, 7.0), field * 1.005
            outer, inner = (d + 7.0) / 2, (d - 7.0) / 2
            np.testing.assert_allclose(
                [r.ppm * field for r in result],
                [c - outer, c - inner, c + inner, c + outer],
                atol=1.0e-7,
            )
            a, b = (1 - 7 / d) / 2, (1 + 7 / d) / 2
            np.testing.assert_allclose(
                [r.area for r in result], [a, b, b, a], atol=1.0e-7
            )
            self.assertTrue(
                all(t.atoms == (0, 1) and t.source == "spin" for t in result)
            )
            self.assertIs(
                result, spin.solve(spec["system"], "H", dict(opts, width_hz=2.0))
            )
        with self.assertRaises(ValueError):
            spin.diagonalize([1.0] * 10, ["H"] * 10, [], "H")

    def test_carbon_proton_fluorine_and_selective_decoupling(self):
        spec = build_specs(coupled())["NMR · C"]
        opts = dict(spec["options"], mode="coupled")
        result = spin.solve(spec["system"], "C", opts)
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual(
            (result[1].ppm - result[0].ppm) * frequency("C", 400.0), 21.0
        )
        self.assertEqual(
            len(spin.solve(spec["system"], "C", dict(opts, decouple=()))), 4
        )
        hydrogen = build_specs(coupled())["NMR"]
        result = spin.solve(
            hydrogen["system"], "H", dict(hydrogen["options"], mode="coupled")
        )
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual((result[1].ppm - result[0].ppm) * 400.0, 6.0)

    def test_partial_zero_conflict_and_job_identity(self):
        data = protons([1.0, 2.0, 3.0])
        data["nmr_2d"] = [{"atom_a": 0, "atom_b": 1, "j_hz": 0.0}]
        spec = build_specs(data)["NMR"]
        self.assertEqual(spin.status(spec["system"], "H", spec["options"]), "partial")
        with self.assertRaises(ValueError):
            spin.solve(spec["system"], "H", dict(spec["options"], mode="coupled"))
        self.assertEqual(
            len(spin.solve(spec["system"], "H", dict(spec["options"], mode="partial"))),
            3,
        )
        data["nmr_2d"].append({"atom_a": 0, "atom_b": 1, "j_hz": 7.0})
        data["nmr_2d"].append({"atom_a": 1, "atom_b": 2, "j_hz": 7.0, "job": 2})
        system = build_specs(data)["NMR"]["system"]
        self.assertFalse(system.couplings)
        self.assertEqual(system.conflicts, 2)
        data = coupled()
        data["terminated_normally"] = False
        self.assertFalse(build_specs(data)["NMR"]["system"].couplings)

    def test_explicit_companion_requires_matching_geometry(self):
        data = dict(
            coupled(),
            terminated_normally=True,
            charge=0,
            multiplicity=1,
            geometry=[
                {"symbol": el, "x": v, "y": 0.0, "z": 0.0} for v, el in enumerate("CHF")
            ],
        )
        checked = spin.verified_partner(data, dict(data, route="HF"))
        self.assertEqual(checked["nmr_2d"], data["nmr_2d"])
        with self.assertRaises(ValueError):
            spin.verified_partner(data, dict(data, charge=1))
        with self.assertRaises(ValueError):
            spin.verified_partner(data, dict(data, geometry=data["geometry"][::-1]))
