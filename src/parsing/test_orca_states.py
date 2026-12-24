# -*- coding: utf-8 -*-
"""orca_states / hess / sniff / textio 单元测试（无真实样例的格式用 ORCA 手册格式片段）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import parsing
from core import sniff
from core.textio import decode_bytes, detect_encoding, file_contains
from parsing.orca_states import (parse_nevpt2, parse_phosphorescence, parse_soc_absorption,
                                 parse_solvation, split_jobs)

_DATA = Path(__file__).resolve().parents[2] / "tests" / "data"

_MULTI = """
                                 *****************
                                 * O   R   C   A *
                                 *****************
Program Version 6.1.1
|  1> ! B3LYP def2-SVP Opt
|  5> $new_job
|  6> ! B3LYP def2-TZVP
GEOMETRY OPTIMIZATION CYCLE   1
FINAL SINGLE POINT ENERGY       -76.300000000000
FINAL SINGLE POINT ENERGY       -76.310000000000

                         $$$$$$$$$$$$$$$$  JOB NUMBER  2 $$$$$$$$$$$$$$

FINAL SINGLE POINT ENERGY       -76.420000000000
ORCA TERMINATED NORMALLY
"""

_SOC = """
----------------------------------------------------------------------------------------------------
                SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
----------------------------------------------------------------------------------------------------
     Transition      Energy     Energy  Wavelength fosc(D2)      D2        DX        DY        DZ
                      (eV)      (cm-1)    (nm)                 (au**2)    (au)      (au)      (au)
----------------------------------------------------------------------------------------------------
  0-1A  ->  1-1A    3.512345   28329.1   353.0   0.000012345   0.00014   0.00010   0.00005   0.00002
  0-1A  ->  2-1A    4.100000   33068.7   302.4   0.123400000   1.22870   1.10000   0.10000   0.00000

Timings for individual modules:
"""

_PHOSP = """
                          *********************************
                          *  PHOSPHORESCENCE  RATE (ESD)  *
                          *********************************
IRoot 1
The calculated phosphorescence rate constant is 1.234500e+02 s-1
IRoot 2
The calculated phosphorescence rate constant is 2.345600e+02 s-1
IRoot 3
The calculated phosphorescence rate constant is 3.456700e+02 s-1
"""

_NEVPT2 = """
---------------------------------------------------
NEVPT2 Results
---------------------------------------------------
MULT 1, ROOT 0
  Total Energy Correction : dE = -0.21000000
  Total Energy (E0+dE)    : E  = -76.13000000
MULT 1, ROOT 1
  Total Energy Correction : dE = -0.20500000
  Total Energy (E0+dE)    : E  = -75.90000000
"""

_SMD = """
CPCM SOLVATION MODEL
CPCM parameters:
  Epsilon                                         ...      78.3550
  Refrac                                          ...       1.3330
Solvent:                                          ... WATER
SMD-CDS solvent descriptors:
Total Energy       :       -76.40000000000000 Eh
CPCM Dielectric    :         -0.00900000000000 Eh              -0.24490 eV
SMD CDS (Gcds)     :          0.00100000000000 Eh               0.02721 eV
"""


class OrcaStatesTests(unittest.TestCase):
    def test_multi_job_split(self):
        jobs = split_jobs(_MULTI)
        self.assertEqual([j["job"] for j in jobs], [1, 2])
        self.assertAlmostEqual(jobs[0]["final_energy"], -76.31)
        self.assertEqual(jobs[0]["n_energies"], 2)
        self.assertIn("opt", jobs[0]["contains"])
        self.assertAlmostEqual(jobs[1]["final_energy"], -76.42)
        self.assertEqual(split_jobs("FINAL SINGLE POINT ENERGY  -1.0"), [])

    def test_soc_phosp_nevpt2_smd(self):
        soc = parse_soc_absorption(_SOC)
        self.assertEqual(len(soc), 2)
        self.assertAlmostEqual(soc[1]["fosc"], 0.1234)
        self.assertAlmostEqual(soc[0]["wavelength_nm"], 353.0)
        ph = parse_phosphorescence(_PHOSP)
        self.assertEqual(len(ph["rates_s"]), 3)
        self.assertAlmostEqual(ph["average_rate_s"], (123.45 + 234.56 + 345.67) / 3)
        nev = parse_nevpt2(_NEVPT2)
        self.assertEqual([(r["mult"], r["root"]) for r in nev["roots"]], [(1, 0), (1, 1)])
        self.assertAlmostEqual(nev["roots"][1]["energy_eh"], -75.9)
        self.assertAlmostEqual(nev["roots"][0]["correction_eh"], -0.21)
        solv = parse_solvation(_SMD)
        self.assertEqual(solv["model"], "SMD")
        self.assertEqual(solv["solvent"], "WATER")
        self.assertAlmostEqual(solv["solvation_energy_eh"], -0.008)

    def test_uvvis_ignores_soc_block(self):
        from parsing.orca_out import _uvvis_from_text
        plain = _SOC.replace("SOC CORRECTED ABSORPTION", "ABSORPTION").replace("0.123400000", "0.555000000")
        text = plain + _SOC   # 普通吸收谱在前、SOC 校正谱在后
        uv = _uvvis_from_text(text)
        self.assertAlmostEqual(uv[1]["fosc"], 0.555)

    def test_hess_file(self):
        p = _DATA / "water_raman.hess"
        self.assertEqual(sniff.sniff(str(p)), sniff.KIND_ORCA_HESS)
        d = parsing.parse_file(p, write_json=False)
        ref = parsing.parse_file(_DATA / "water_raman.out", write_json=False)
        self.assertEqual(d["file_kind"], "orca_hess")
        self.assertEqual(d["n_atoms"], 3)
        self.assertEqual([round(f["freq"], 2) for f in d["frequencies"]],
                         [round(f["freq"], 2) for f in ref["frequencies"]])
        for a, b in zip(d["geometry"], ref["geometry"]):
            for k in "xyz":
                self.assertAlmostEqual(a[k], b[k], places=5)
        m_h = {m["mode"]: m["vectors"] for m in d["normal_modes"]}
        for m in ref["normal_modes"]:
            for va, vb in zip(m_h[m["mode"]], m["vectors"]):
                for x, y in zip(va, vb):
                    self.assertAlmostEqual(x, y, places=6)
        vib = [f for f in d["frequencies"] if f["kind"] == "vibration"]
        self.assertTrue(all(f["intensity"] is not None for f in vib))

    def test_sniff_tightened(self):
        with tempfile.TemporaryDirectory() as td:
            one = Path(td) / "note.txt"
            one.write_text("run log\nC 1 2 3\nsome other text\nmore text\nand more\n", encoding="utf-8")
            self.assertEqual(sniff.sniff(str(one)), sniff.KIND_UNKNOWN)
            bare = Path(td) / "mol.txt"
            bare.write_text("O 0 0 0\nH 0 0.76 0.59\nH 0 -0.76 0.59\n", encoding="utf-8")
            self.assertEqual(sniff.sniff(str(bare)), sniff.KIND_STRUCTURE_XYZ)
            other = Path(td) / "other.log"
            other.write_text("Some Program\nProgram Version 2.1\nresult 1.0\n", encoding="utf-8")
            self.assertEqual(sniff.sniff(str(other)), sniff.KIND_UNKNOWN)

    def test_textio_utf16_variants(self):
        text = "  * O   R   C   A *\nProgram Version 6.1.1\nCARTESIAN COORDINATES (ANGSTROEM)\n"
        for raw, enc in ((text.encode("utf-16"), "utf-16"), (text.encode("utf-16-le"), "utf-16"),
                         (text.encode("utf-16-be"), "utf-16"), (text.encode("utf-8-sig"), "utf-8-sig"),
                         (text.encode("utf-8"), "utf-8")):
            got, rep = decode_bytes(raw)
            self.assertEqual(got.lstrip("\ufeff"), text)
            self.assertEqual(rep, enc)
        self.assertEqual(detect_encoding(text.encode("utf-16-le"))[1], "utf-16-le")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.out"
            p.write_bytes(text.encode("utf-16-le"))
            self.assertTrue(file_contains(p, ["CARTESIAN COORDINATES (ANGSTROEM)"]))
            self.assertEqual(sniff.sniff(str(p)), sniff.KIND_ORCA_OUT)
            from parsing.orca_out import parse_orca_out
            src = (_DATA / "water_raman.out")
            body, _ = decode_bytes(src.read_bytes())
            q = Path(td) / "w.out"
            q.write_bytes(body.encode("utf-16-le"))     # 无 BOM 的 UTF-16（小文件路径）
            d = parse_orca_out(q)
            self.assertEqual(d["n_atoms"], 3)
            self.assertEqual(len(d["frequencies"]), 9)


class ReviewRegressionTests(unittest.TestCase):
    """交叉审阅发现的格式边界。"""

    def test_soc_separated_labels_and_qd_nevpt2(self):
        soc = parse_soc_absorption(
            "SOC CORRECTED ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS\n"
            "  0-1.0 A  ->  1-3.0 A    2.100000   16937.6   590.4   0.000001234   0.00001\n"
            "  0-1.0 A  ->  2-1.0 A    3.000000   24196.6   413.3   0.012000000   0.10000\n")
        self.assertEqual([s["transition"] for s in soc], ["0-1.0 A -> 1-3.0 A", "0-1.0 A -> 2-1.0 A"])
        nev = parse_nevpt2("NEVPT2 Results\nMULT 1,\n  ROOT = 0\n  Total Energy Correction : dE = -0.2\n"
                           "  Total Energy (E0+dE)    : E  = -76.1\n  ROOT = 1\n"
                           "  Total Energy (E0+dE)    : E  = -75.9\n")
        self.assertEqual([(r["mult"], r["root"]) for r in nev["roots"]], [(1, 0), (1, 1)])
        self.assertAlmostEqual(nev["roots"][0]["correction_eh"], -0.2)

    def test_single_phosphorescence_sublevel_is_not_a_mean(self):
        ph = parse_phosphorescence("PHOSPHORESCENCE\nThe calculated phosphorescence rate constant is 1.0e+02 s-1\n")
        self.assertEqual(ph["rates_s"], [100.0])
        self.assertIsNone(ph["average_rate_s"])

    def test_solvation_scoped_to_last_calculation(self):
        text = (_SMD + "\n" + _SMD.replace("WATER", "ACETONITRILE").replace("78.3550", "36.7630")
                .replace("SMD CDS (Gcds)     :          0.00100000000000 Eh               0.02721 eV\n", "")
                .replace("SMD-CDS solvent descriptors:\n", ""))
        solv = parse_solvation(text)
        self.assertEqual(solv["solvent"], "ACETONITRILE")
        self.assertIsNone(solv["cds_energy_eh"])     # 前一作业的 SMD 项不得串入
        self.assertEqual(solv["model"], "CPCM")

    def test_ecd_not_confused_with_vcd(self):
        from parsing.orca_out import _ecd_from_text
        text = ("CD SPECTRUM\n State   Energy  Wavelength   R\n    1   30000.0   333.3   12.5\n"
                "    2   35000.0   285.7   -4.0\n\nVCD SPECTRUM\n  6:   1000.0   0.5\n")
        ecd = _ecd_from_text(text)
        self.assertEqual([e["state"] for e in ecd], [1, 2])

    def test_jobs_parity_between_paths(self):
        from parsing.orca_out import _parse_large
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "multi.out"
            p.write_bytes(_MULTI.encode("utf-8"))   # 保持 LF，两条路径偏移可直接比较
            big = _parse_large(p)["jobs"]
        small = split_jobs(_MULTI.replace("\r\n", "\n"))
        self.assertEqual([(j["job"], j["offset"], j["contains"], j["final_energy"]) for j in big],
                         [(j["job"], j["offset"], j["contains"], j["final_energy"]) for j in small])

    def test_hess_six_column_ir_and_multiplicity(self):
        from parsing.hess import parse_hess
        text = ("$orca_hessian_file\n$multiplicity\n  3\n$vibrational_frequencies\n6\n"
                "    0 0.0\n    1 0.0\n    2 0.0\n    3 0.0\n    4 0.0\n    5 1580.25\n"
                "$atoms\n2\n O 15.99900 0.0 0.0 0.0\n O 17.99900 0.0 0.0 2.28\n"
                "$ir_spectrum\n6\n 0.00 0.0 0.0 0.0 0.0 0.0\n 0.00 0.0 0.0 0.0 0.0 0.0\n"
                " 0.00 0.0 0.0 0.0 0.0 0.0\n 0.00 0.0 0.0 0.0 0.0 0.0\n 0.00 0.0 0.0 0.0 0.0 0.0\n"
                " 1580.25 0.0125 63.2 0.1 0.2 0.3\n$end\n")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "o2.hess"
            p.write_text(text, encoding="utf-8")
            d = parse_hess(p)
        self.assertEqual(d["multiplicity"], 3)
        self.assertAlmostEqual(d["frequencies"][5]["intensity"], 63.2)
        self.assertEqual(d["atomic_masses"], [15.999, 17.999])
        self.assertEqual(d["schema_version"], 2)


if __name__ == "__main__":
    unittest.main()
