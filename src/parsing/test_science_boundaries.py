"""Numerical and provenance regressions. No private samples or network access."""

from pathlib import Path
import tempfile
import unittest

from core.dynamics import frame_links
from parsing.composite import detect_composite_pairs
from parsing.hess import parse_hess
from parsing.orca_extras import (
    parse_bond_orders_extra,
    parse_hirshfeld,
    parse_fluorescence,
    parse_xas_xps,
    parse_md_out,
)
from parsing.orca_states import parse_phosphorescence
from parsing.orca_out import _read_text, _parse_large, parse_orca_out, quick_peek_orca_out
from parsing.structure_formats import parse_structure_text, UnsupportedElement

DATA = Path(__file__).resolve().parents[2] / "tests/data"


class RunBoundaries(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.dir / "model.out"
        self.water = _read_text(DATA / "water_raman.out")[0].replace("\r", "")

    def test_restart_does_not_inherit_state(self):
        tail = "\nProgram Version 7.0.0\nCARTESIAN COORDINATES (ANGSTROEM)\n---\nHe 1.000 0.000 0.000\n\nFINAL SINGLE POINT ENERGY -2.113\nERROR TERMINATION\n"
        for codec in ("utf-8", "utf-16", "utf-16-be"):
            self.file.write_bytes((self.water + tail).encode(codec))
            for parse in (parse_orca_out, _parse_large, quick_peek_orca_out):
                with self.subTest(codec=codec, reader=parse.__name__):
                    d = parse(self.file)
                    self.assertEqual(d["orca_version"], "7.0.0")
                    self.assertEqual(d["geometry"][0]["symbol"], "He")
                    self.assertEqual(d["final_energy"], -2.113)
                    self.assertFalse(d.get("frequencies"))
                    self.assertFalse(d.get("thermochemistry"))
                    self.assertFalse(d.get("terminated_normally"))
                    self.assertIsNone(d.get("multiplicity"))
                    self.assertIsNone(d.get("charge"))

    def test_same_elements_new_geometry_and_unfinished_hessian(self):
        tail = "\nCARTESIAN COORDINATES (ANGSTROEM)\n---\nO 0.1 0.2 0.4\nH .2 0.1 0.2\nH 1.0 .1 0.2\n\nFINAL SINGLE POINT ENERGY -74.1\nVIBRATIONAL FREQUENCIES\n0: 0.00 cm**-1\n1: 0.00 cm**-1\n"
        for parse in (parse_orca_out, _parse_large):
            self.file.write_text(self.water + tail, encoding="utf-8")
            d = parse(self.file)
            self.assertFalse(d["terminated_normally"])
            self.assertTrue(d["vibration_pending"])
            self.assertFalse(d["frequencies"] or d["thermochemistry"] or d["normal_modes"])
            self.assertEqual(d["final_energy"], -74.1)
            self.assertEqual(len(d["previous_vibration"]["geometry"]), 3)
            self.assertEqual(len(d["previous_vibration"]["frequencies"]), 9)
            self.assertNotEqual(d["previous_vibration"]["geometry"], d["geometry"])

    def test_legacy_cd_uses_the_electric_table_even_when_velocity_follows(self):
        p = DATA / "orca_5.0.4_sp.out"
        rows = parse_orca_out(p)["ecd"]
        self.assertEqual(rows, _parse_large(p)["ecd"])
        self.assertEqual(len(rows), 5)
        self.assertAlmostEqual(rows[0]["fosc"], 0.440043847, places=9)
        self.assertEqual(rows[0]["state"], 1)

    def test_flags_and_termination_in_composite(self):
        low = parse_orca_out(DATA / "water_raman.out")
        high = dict(
            low,
            thermochemistry=[],
            frequencies=[],
            source_file="sp.out",
            task="sp",
            is_opt=False,
            final_energy=-75.0,
            route="DLPNO-CCSD(T) def2-QZVP",
        )
        for change in (
            dict(terminated_normally=False),
            dict(charge=1),
            dict(multiplicity=3),
            dict(final_energy=float("nan")),
            dict(route="HF STO-3G"),
            dict(geometry=[dict(a, x=a["x"] + i) for i, a in enumerate(low["geometry"])]),
        ):
            self.assertFalse(
                detect_composite_pairs([dict(low), dict(high, **change)], single_point_only=True),
                change,
            )
        comp = detect_composite_pairs([low, high], single_point_only=True)
        self.assertEqual(len(comp), 1)
        self.assertAlmostEqual(
            comp[0]["composite_gibbs_eh"], -75.0 + low["thermochemistry"][-1]["gibbs_corr_eh"]
        )
        self.assertEqual(comp[0]["temperature_k"], 298.15)

    def test_three_orca_thermochemistry_reports(self):
        for name in ("water_raman", "two_imag_freq", "orca6/h2o_opt_freq_b3lyp"):
            for parse in (parse_orca_out, _parse_large):
                d = parse(DATA / (name + ".out"))
                t = d["thermochemistry"][-1]
                self.assertTrue(t["qrrho"] and t["frequency_scale_applied"])
                self.assertEqual(t["qrrho_reference_cm"], 100)
                self.assertEqual(t["cutoff_cm"], 1.0)
                self.assertEqual(t["frequency_scale"], 1.0)

    def test_spin_populations_and_long_hirshfeld(self):
        for parse in (parse_orca_out, _parse_large):
            d = parse(DATA / "orca_6.0.0_sp.out")
            self.assertAlmostEqual(d["charges"]["mulliken"][0]["spin"], 0.213760)
            self.assertAlmostEqual(d["charges"]["loewdin"][0]["spin"], 0.203855)
        block = "HIRSHFELD ANALYSIS\nATOM CHARGE SPIN\n" + "".join(
            f"{i:6d} H 0.000000000000 0.00000000000\n" for i in range(2000)
        )
        rows = parse_hirshfeld(block + "TOTAL 0.0 0.0\nMISCELLANEOUS\n2000 H 0.0 0.0\n")
        self.assertEqual(len(rows), 2000)
        self.assertEqual(rows[-1]["index"], 1999)
        self.assertFalse(parse_hirshfeld(block + "TOTAL 3.0 0.0\n"))

    def test_old_ir_and_unrelated_tables(self):
        p = self.dir / "model.hess"
        p.write_text(
            "$orca_hessian_file\n$atoms\n1\nH 1 0 0 0\n$vibrational_frequencies\n1\n0 100.0\n$ir_spectrum\n1\n100.0 0.001 0.0 0.0 0.0\n$end\n"
        )
        d = parse_hess(p)["frequencies"][0]
        self.assertEqual(d["ir_t2"], 0.001)
        self.assertIsNone(d["intensity"])
        tail = "\nother data\n0 12.4 2.5\n"
        self.assertFalse(parse_fluorescence("ORCA EXCITED STATE DYNAMICS" + tail))
        self.assertFalse(parse_phosphorescence("PHOSPHORESCENCE" + tail))
        self.assertFalse(parse_xas_xps("IONIZATION POTENTIALS" + tail)[1])
        valid = "\nEnergy (cm-1) Wavelength (nm) Intensity\n20000.0 500.0 0.32\n" + tail
        self.assertEqual(len(parse_fluorescence("FLUORESCENCE SPECTRUM" + valid)), 1)
        self.assertEqual(len(parse_phosphorescence("PHOSPHORESCENCE SPECTRUM" + valid)["peaks"]), 1)
        xps = parse_xas_xps("XPS SPECTRUM\nLabel Binding Energy (eV) Intensity\nO1s 510.3 1\n" + tail)[
            1
        ]
        self.assertEqual([r["binding_ev"] for r in xps], [510.3])
        atoms = "B( 0-O , 1-H ) : "
        tables = parse_bond_orders_extra(
            "LOEWDIN BOND ORDERS\n" + atoms + "0.92\nMayer bond orders larger than\n" + atoms + "0.83\n"
        )
        self.assertEqual([r["order"] for r in tables["loewdin"]], [0.92])

    def test_md_end_on_text_and_mapping(self):
        header = "Program Version 6.1.1\nORCA MOLECULAR DYNAMICS\nStarting MD loop for 5999 steps\n"
        columns = "Step | Sim. Time | Iter | t_Ener | t_Grad | Temp | E_Kin | E_Pot | E_Tot\n | [fs] | | [s] | [s] | [K] | [Hartree] | [Hartree] | [Hartree]\n"
        text = (
            header
            + columns
            + "".join(
                f"{n} | {n * 0.5} | 4 | 0.53 | 0.32 | 310.65 | 0.001300000000 | -74.937600000000 | -74.936300000000\n"
                + (columns if n == 4211 else "")
                for n in range(6000)
            )
            + "Finished MD run\n"
        )
        for codec in ("utf-8", "utf-16"):
            self.file.write_bytes(text.encode(codec))
            for parse in (parse_orca_out, _parse_large):
                d = parse(self.file)
                self.assertTrue(d["md_complete"])
                rows = d["md_steps"]
                self.assertEqual(len(rows), 6000)
                self.assertEqual(rows[-1]["time_fs"], 2999.5)
                self.assertEqual(rows[-1]["step"], 5999)
                self.assertAlmostEqual(rows[-1]["e_tot_eh"], -74.9363)
                self.assertEqual(rows[-1]["e_pot_eh"], -74.9376)
                self.assertEqual(rows[-1]["e_kin_eh"], 0.0013)

    def test_md_different_intervals_and_units(self):
        for energy, unit in (
            (1.0, "Eh"),
            (27.211386245988, "eV"),
            (627.5094740631, "kcal/mol"),
            (2625.49963948, "kJ/mol"),
        ):
            text = (
                f"ORCA MOLECULAR DYNAMICS\nMD STEP 100\nTIME: 0.05 ps\nTOTAL ENERGY: -{energy} {unit}\n"
            )
            row = parse_md_out(text)[1][0]
            self.assertAlmostEqual(row["time_fs"], 50.0)
            self.assertAlmostEqual(row["e_tot_eh"], -1.0)
        point = parse_md_out("MD STEP 3\nTOTAL ENERGY: -88 mystery\n")[1][0]
        self.assertIsNone(point["time_fs"])
        self.assertIsNone(point["e_tot_eh"])
        rows = [dict(step=i, segment=k) for k in (0, 1) for i in range(21)]
        frames = [dict(comment=f"MD step {n}") for n in (0, 10, 20, 0, 10, 20)]
        self.assertEqual(frame_links(rows, frames), {0: 0, 10: 1, 20: 2, 21: 3, 31: 4, 41: 5})
        self.assertFalse(frame_links(rows, frames[:3]))
        self.assertFalse(frame_links(rows, [dict(comment="unknown")]))
        self.assertEqual(frame_links(rows[:21], frames[1:3]), {10: 0, 20: 1})

    def test_formats(self):
        gjf = parse_structure_text("#p hf Units=Bohr\n\ntitle\n\n-1 2\nH 0 0 0\nH 2 0 0\n", ".gjf")
        self.assertEqual((gjf["charge"], gjf["multiplicity"]), (-1, 2))
        self.assertAlmostEqual(gjf["frames"][0]["atoms"][1]["x"], 1.058354421806)
        pdb = parse_structure_text(
            "ATOM      1  CA  ALA A   1       1.050  16.502  20.580  1.00  0.00\n", ".pdb"
        )
        self.assertEqual(pdb["frames"][0]["atoms"][0]["symbol"], "C")
        mol2 = parse_structure_text(
            "@<TRIPOS>MOLECULE\ntest\n@<TRIPOS>ATOM\n1 C 0 0 0 C.2\n2 N 1 0 0 N.am\n3 C 2 0 0 C.ar\n@<TRIPOS>BOND\n1 1 2 am\n2 2 3 ar\n",
            ".mol2",
        )
        self.assertEqual(mol2["bonds"], [(0, 1, 1), (1, 2, 4)])
        for code, other in [(3, ""), (0, "M  CHG  1   1   1\n")]:
            sdf = parse_structure_text(
                f"test\ninfo\n\n  1  0  0  0  0  0            999 V2000\n    0.0000    0.0000    0.0000 Na  0  {code}\n{other}M  END\n$$$$\n",
                ".sdf",
            )
            self.assertEqual(sdf["charge"], 1)
        for el in ("Bk", "Cf", "Og"):
            with self.assertRaises(UnsupportedElement):
                parse_structure_text(f"1\nsample\n{el} 0 0 0\n", ".xyz")
