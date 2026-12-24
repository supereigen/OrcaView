"""ESD fixtures contain synthetic values and the repository's ORCA output only."""

from pathlib import Path
import os
import tempfile
import unittest

from core.esd import read_spectrum, curve_points
from core.sniff import sniff, KIND_ESD
from parsing.orca_out import parse_orca_out, _parse_large
from parsing.orca_states import parse_phosphorescence
from parsing.shards import read_cached_sharded_json, write_sharded_json

DATA = Path(__file__).resolve().parents[2] / "tests/data"
TABLE = """Energy TotalSpectrum IntensityFC IntensityHT
18000 0.2 0.15 0.05
20000 1.0 0.8 0.2
25000 0.2 0.2 0
"""
EMIT = """Program Version 6.1.1
| 1> ! HF ESD(FLUOR)
| 2> %TDDFT IRoot 1 end
ORCA EXCITED STATE DYNAMICS
The calculated fluorescence rate constant is 1.65D+05 s-1*
with 80.00% from FC and 20.00% from HT
The fluorescence spectrum was saved in  original.spectrum
****ORCA TERMINATED NORMALLY****
"""


def levels(rows):
    return (
        "Program Version 6.1.1\n"
        + "".join(
            f'JOB NUMBER {i}\n! HF ESD(PHOSP)\nIRoot {root}\nTSHessian "{name}.hess"\n'
            f"The calculated phosphorescence rate constant is {val} s-1\n"
            for i, (root, name, val) in enumerate(rows, 1)
        )
        + "****ORCA TERMINATED NORMALLY****\n"
    )


class EsdRecords(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "job.out"
        self.output.write_text(EMIT)
        self.trace = self.root / "original.spectrum"

    def both(self):
        data = parse_orca_out(self.output)
        mapped = _parse_large(self.output)
        for name in (
            "task",
            "esd",
            "esd_curves",
            "phosphorescence",
            "fluorescence",
            "fluorescence_rate",
        ):
            self.assertEqual(data.get(name), mapped.get(name), name)
        return data

    def test_file_order_rates_and_stale(self):
        self.output.with_suffix(".spectrum").write_text(TABLE)
        self.trace.write_text(TABLE.replace("1.0 0.8", "2.0 1.8"))
        result = self.both()
        self.assertEqual(result["esd_curves"][0]["components"]["total"][1], 2.0)
        self.assertEqual(result["fluorescence_rate"]["rate_s"], 165000.0)
        self.assertEqual(result["fluorescence_rate"]["ht_percent"], 20.0)
        self.assertEqual(result["esd"]["state"], "ready")
        os.utime(self.trace, (1, 1))
        self.assertEqual(self.both()["esd"]["state"], "mismatch")
        self.trace.unlink()
        self.assertEqual(self.both()["esd_curves"][0]["file"], "job.spectrum")
        self.output.write_text(EMIT.split("The calculated")[0])
        self.assertEqual(self.both()["esd"]["state"], "running")
        self.assertNotIn("esd_curves", self.both())

    def test_real_so2_rate_and_late_arriving_curve(self):
        self.output.write_bytes((DATA / "orca611/so2_phosp.out").read_bytes())
        doc = self.both()
        self.assertEqual(doc["phosphorescence"]["levels"][0]["root"], 1)
        self.assertEqual(doc["phosphorescence"]["rates_s"], [18.26715])
        self.assertIsNone(doc["phosphorescence"]["average_rate_s"])
        self.assertEqual(doc["esd"]["state"], "missing")
        write_sharded_json(doc, self.output, output_dir=self.root)
        path = self.root / "so2_phosp.spectrum"
        path.write_text(TABLE)
        self.assertEqual(
            read_cached_sharded_json(self.output, output_dir=self.root)["esd"]["state"], "ready"
        )
        path.unlink()
        self.assertEqual(
            read_cached_sharded_json(self.output, output_dir=self.root)["esd"]["state"], "missing"
        )

    def test_separate_jobs_and_repeated_levels(self):
        triples = [(1, "A", 10), (2, "A", 20), (3, "A", 30)]
        self.output.write_text(levels(triples))
        result = self.both()["phosphorescence"]
        self.assertEqual(result["average_rate_s"], 20)
        self.assertEqual([r["root"] for r in result["levels"]], [1, 2, 3])
        for rows in (triples[:1], triples[:1] * 3, [*triples[:2], (3, "B", 30)], triples + triples[:1]):
            self.assertIsNone(parse_phosphorescence(levels(rows))["average_rate_s"])
        self.assertIsNone(
            parse_phosphorescence(levels(triples).replace("IRoot", "State"))["average_rate_s"]
        )
        self.output.write_text(levels(triples) + "Program Version 6.1.1\n! HF\nORCA TERMINATED NORMALLY")
        self.assertIsNone(self.both().get("phosphorescence"))

    def test_weighted_rate_requires_one_identifiable_parent_and_temperature(self):
        soc = """Eigenvectors of the SOC matrix:
 E(cm-1) Weight Real Imag : Root Spin Ms
 STATE 1: 15300.0
  0.92 1.0 0.0 : 1 1 -1
 STATE 2: 15303.0
  0.98 0.0 1.0 : 1 1 0
 STATE 3: 15311.0
  0.97 1.0 0.0 : 1 1 1
 Temperature used: 298.15 K
"""
        text = levels([(1, "H", 10), (2, "H", 20), (3, "H", 30)]).replace("IRoot", soc + "IRoot")
        self.output.write_text(text)
        ph = self.both()["phosphorescence"]
        self.assertEqual(ph["average_rate_s"], 20.0)
        self.assertEqual(ph["splitting_cm"], [0.0, 3.0, 11.0])
        self.assertTrue(19.5 < ph["weighted_rate_s"] < 20.0)
        changed = parse_phosphorescence(text.replace("0.0 : 1 1 1", "0.0 : 2 1 1", 1))
        self.assertIsNone(changed["average_rate_s"])
        no_zfs = parse_phosphorescence(levels([(1, "H", 10), (2, "H", 20), (3, "H", 30)]))
        self.assertNotIn("weighted_rate_s", no_zfs)

    def test_column_order_root_units_and_incomplete_data(self):
        for n in (12, 2):
            path = self.root / f"original.spectrum.root{n}"
            path.write_text("Energy (eV) IntensityHT TotalSpectrum IntensityFC\n1 0 2 2\n2 1 3 2\n")
            self.assertEqual(sniff(path), KIND_ESD)
        doc = self.both()
        self.assertEqual([c["root"] for c in doc["esd_curves"]], [2, 12])
        self.assertEqual(doc["esd_curves"][0]["components"]["HT"], [0, 1])
        self.assertEqual(doc["esd_curves"][1]["unit"], "eV")
        self.trace.write_text(TABLE)
        self.assertAlmostEqual(curve_points(read_spectrum(self.trace), "FC", "nm")[1][0], 500.0)
        for invalid in (
            "1 2 3 4\n",
            TABLE + "27000 nan 1 1\n",
            TABLE + "0 1 2\n",
            TABLE + "23000 2 1 1\n",
        ):
            self.trace.write_text(invalid)
            with self.assertRaises(ValueError):
                read_spectrum(self.trace)

    def test_soc_absorption_is_not_emission(self):
        self.output.write_bytes((DATA / "orca611/so2_soc.out").read_bytes())
        self.output.with_suffix(".spectrum").write_text(TABLE)
        self.assertNotIn("esd", self.both())
        self.assertIsNone(self.both().get("phosphorescence"))

    def test_inline_emission_is_not_limited_by_window_size(self):
        for name in ("FLUORESCENCE", "PHOSPHORESCENCE"):
            content = f"{name} EMISSION SPECTRUM\nEnergy (cm-1) Wavelength (nm) Intensity\n"
            content += "20000.000000   500.000    1.0000000\n" * 3000
            content += "UNRELATED TABLE\n22000 454.545 1\n"
            self.output.write_text(content)
            doc = self.both()
            rows = doc["fluorescence"] if name == "FLUORESCENCE" else doc["phosphorescence"]["peaks"]
            self.assertEqual(len(rows), 3000)
