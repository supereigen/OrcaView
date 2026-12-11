# -*- coding: utf-8 -*-
"""parsing 单元测试：分片 JSON、组合热力学识别、Hirshfeld/VCD/XAS/XPS/2D-NMR/MD。"""
from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

import parsing


_LOW_OPT_FREQ = """
                                 *****************
                                 * O   R   C   A *
                                 *****************
Program Version 6.1.1
|  1> ! B3LYP def2-SVP Opt Freq
|  2> %pal nprocs 8 end
|  3> %maxcore 2000
|  4> * xyz 0 1
---------------------------------
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.757000    0.586000    0.000000
  H     -0.757000    0.586000    0.000000

FINAL SINGLE POINT ENERGY       -76.350000000000
---------------------------------
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.758000    0.587000    0.000000
  H     -0.758000    0.587000    0.000000

FINAL SINGLE POINT ENERGY       -76.360000000000
THE OPTIMIZATION HAS CONVERGED
HIRSHFELD ANALYSIS
  ATOM     CHARGE      SPIN
   0 O   -0.420000    0.000000
   1 H    0.210000    0.000000
   2 H    0.210000    0.000000
  TOTAL   0.000000    0.000000
THERMOCHEMISTRY AT 298.15K
Temperature         ...   298.15 K
Pressure            ...     1.00 atm
Electronic energy                ...     -76.36000000 Eh
Zero point energy                ...       0.02100000 Eh
Total thermal energy             ...     -76.33600000 Eh
Total Enthalpy                   ...     -76.33500000 Eh
Final entropy term               ...       0.02140000 Eh
Final Gibbs free energy          ...     -76.35640000 Eh
G-E(el)                          ...       0.00360000 Eh
ORCA TERMINATED NORMALLY
"""

_HIGH_SP = """
                                 *****************
                                 * O   R   C   A *
                                 *****************
Program Version 6.1.1
|  1> ! DLPNO-CCSD(T) def2-TZVP
|  2> * xyz 0 1
---------------------------------
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.759000    0.588000    0.000000
  H     -0.759000    0.588000    0.000000

FINAL SINGLE POINT ENERGY       -76.410000000000
ORCA TERMINATED NORMALLY
"""

_MD_OUT = """
                                 *****************
                                 * O   R   C   A *
                                 *****************
Program Version 6.1.1
|  1> ! B3LYP def2-SVP MD
|  2> * xyz 0 1
---------------------------------
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.757000    0.586000    0.000000
  H     -0.757000    0.586000    0.000000
--------------------------------------------------------------------------------
AB INITIO MOLECULAR DYNAMICS STEP   1
Current simulation time             :       0.500 fs
Potential Energy (E_pot)            :     -76.432100 a.u.
Kinetic Energy   (E_kin)            :       0.015400 a.u.
Total Energy     (E_tot)            :     -76.416700 a.u.
System Temperature                  :     298.45 K
AB INITIO MOLECULAR DYNAMICS STEP   2
Current simulation time             :       1.000 fs
Potential Energy (E_pot)            :     -76.431900 a.u.
Kinetic Energy   (E_kin)            :       0.015600 a.u.
Total Energy     (E_tot)            :     -76.416300 a.u.
System Temperature                  :     301.10 K
ORCA TERMINATED NORMALLY
"""


class ParsingTests(unittest.TestCase):
    def test_sharding_hirshfeld_and_composite_thermo(self):
        with tempfile.TemporaryDirectory() as td:
            p_low = Path(td) / "water_opt_freq.out"
            p_high = Path(td) / "water_dlpno_sp.out"
            p_low.write_text(_LOW_OPT_FREQ, encoding="utf-8")
            p_high.write_text(_HIGH_SP, encoding="utf-8")

            stages: list[tuple[int, str]] = []
            res = parsing.parse_files([p_low, p_high], output_dir=Path(td) / "cache",
                                      progress=lambda pct, st: stages.append((pct, st)))
            self.assertEqual(len(res["documents"]), 2)
            self.assertEqual(len(res["composite_pairs"]), 1)
            self.assertTrue(stages and stages[-1][0] == 100)

            low_doc = res["documents"][0]
            self.assertEqual(low_doc["nprocs"], 8)
            self.assertEqual(low_doc["maxcore_mb"], 2000.0)
            self.assertEqual(len(low_doc["charges"]["hirshfeld"]), 3)
            self.assertIn("opt", low_doc["shards"])
            shard_opt = parsing.load_shard(low_doc, "opt")
            self.assertEqual(len(shard_opt["frames"]), 2)

            comp = res["composite_pairs"][0]
            self.assertAlmostEqual(comp["composite_gibbs_eh"], -76.41 + 0.0036, places=6)
            self.assertAlmostEqual(comp["composite_enthalpy_eh"], -76.41 + 0.025, places=6)
            self.assertLess(comp["geometry_rmsd_ang"], 0.02)

    def test_thermochemistry_point_group_and_symmetry_number(self):
        from parsing.thermochemistry import parse_thermochemistry
        sample = Path(__file__).resolve().parents[2] / "tests" / "data" / "water_raman.out"
        rows = parsing.parse_file(sample, write_json=False)["thermochemistry"]
        self.assertTrue(rows)
        self.assertEqual(rows[0]["point_group"], "C2v")
        self.assertEqual(rows[0]["symmetry_number"], 2)
        rows = parse_thermochemistry(_LOW_OPT_FREQ)
        self.assertIsNone(rows[0]["symmetry_number"])

    def test_md_parsing_and_shard(self):
        with tempfile.TemporaryDirectory() as td:
            p_md = Path(td) / "water_md.out"
            p_md.write_text(_MD_OUT, encoding="utf-8")
            doc = parsing.parse_file(p_md, output_dir=Path(td) / "cache")
            self.assertTrue(doc["is_md"])
            self.assertEqual(len(doc["md_steps"]), 2)
            self.assertIn("md", doc["shards"])
            md_shard = parsing.load_shard(doc, "md")
            self.assertEqual(len(md_shard["md_steps"]), 2)
            self.assertAlmostEqual(md_shard["md_steps"][1]["temperature_k"], 301.10, places=2)

    def test_orca3_nmr_orca4_neb_orca6_vcd_nmr2d_xas_anisotropic_grid(self):
        import numpy as np
        from parsing.orca_extras import parse_md_out, parse_nmr_2d, parse_vcd, parse_xas_xps
        from parsing.orca_out import _nmr_from_text
        from vendor.orcaview.grid import Grid

        # 1. ORCA 3.0.1 dimensionless CHEMICAL SHIFTS -> ppm
        orca3_nmr = """
CHEMICAL SHIFTS
 Nucleus   0C :
 Total   0.0001365    0.0001365    0.0001365  iso=   0.0001365
 Nucleus   1H :
 Total   0.0000291    0.0000291    0.0000379  iso=   0.0000320
"""
        nmr3 = _nmr_from_text(orca3_nmr)
        self.assertEqual(len(nmr3), 2)
        self.assertAlmostEqual(nmr3[0]["isotropic"], 136.5, places=1)
        self.assertAlmostEqual(nmr3[1]["isotropic"], 32.0, places=1)

        # 2. ORCA 6 VCD (no colon)
        orca6_vcd = """
VCD SPECTRUM CALCULATION
------------------------
 Mode   Freq    VCD-Intensity
    6   207.0        219.57
   10  3820.7        -47.11
Maximum memory used throughout the entire PROP-calculation: 11.5 MB
"""
        vcd = parse_vcd(orca6_vcd)
        self.assertEqual(len(vcd), 2)
        self.assertAlmostEqual(vcd[1]["rot_strength"], -47.11, places=2)

        # 3. ORCA 6 2D NMR J-coupling matrix
        orca6_j = """
SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
-----------------------------------------------------------------------------
                  0 C        2 H        3 H
      0 C        0.000    197.811    183.652
      2 H      197.811      0.000    -10.481
      3 H      183.652    -10.481      0.000
NMR spin-spin coupling calculation done
"""
        j2d = parse_nmr_2d(orca6_j)
        self.assertEqual(len(j2d), 3)
        self.assertAlmostEqual(j2d[0]["j_hz"], 197.811, places=3)

        # 4. Valence TDDFT must NOT false-trigger XAS even when banner mentions ROCIS
        valence_tddft = """
  Michael Roemelt : Original ROCIS implementation
ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
  0-1A -> 1-1A   5.400   43553.0   229.6   0.08500
ABSORPTION SPECTRUM VIA TRANSITION VELOCITY DIPOLE MOMENTS
  0-1A -> 1-1A   5.400   43553.0   229.6   0.08500
"""
        xas_val, _ = parse_xas_xps(valence_tddft)
        self.assertEqual(len(xas_val), 0)

        # Core XAS (>50 eV) must parse exactly once
        core_xas = """
ABSORPTION SPECTRUM VIA TRANSITION ELECTRIC DIPOLE MOMENTS
  0-1A -> 1-1A   519.575   4190661.1   2.4   0.010935
ABSORPTION SPECTRUM VIA TRANSITION VELOCITY DIPOLE MOMENTS
  0-1A -> 1-1A   519.575   4190661.1   2.4   0.010935
"""
        xas_core, _ = parse_xas_xps(core_xas)
        self.assertEqual(len(xas_core), 1)
        self.assertAlmostEqual(xas_core[0]["energy_ev"], 519.575, places=2)

        # 5. ORCA 6 AIMD table
        orca6_md = """
| 1> ! B3LYP def2-SVP MD
%md
****    Starting MD loop for       2 steps    ****
          0          0.0      8      0.69     300.00    0.004275      -76.321120      -76.316844
          1          0.5      4      0.48      0.27     290.74    0.004143      -76.320965      -76.316822      -76.316822      0.00
Finished MD run of 2 steps.
"""
        is_md, steps, _ = parse_md_out(orca6_md)
        self.assertTrue(is_md)
        self.assertEqual(len(steps), 2)
        self.assertAlmostEqual(steps[1]["temperature_k"], 290.74, places=2)

        # 6. Anisotropic Grid (cube axes)
        axes = np.diag([0.20, 0.20, 0.10])
        g = Grid(origin=np.array([0.0, 0.0, 0.0]), step=0.20, shape=(10, 10, 10), axes=axes)
        w = g.world(np.array([[2.0, 3.0, 4.0]]))
        np.testing.assert_allclose(w[0], [0.4, 0.6, 0.4], atol=1e-9)
        idx_back = g.index(w)
        np.testing.assert_allclose(idx_back[0], [2.0, 3.0, 4.0], atol=1e-9)

    def test_large_file_mmap_rfind_final_charges_and_compact_shards(self):
        import tempfile
        from parsing.orca_out import parse_orca_out
        from parsing.shards import write_sharded_json

        filler = ("." * 100 + "\n") * 55_000  # > 5.5 MB to exercise _parse_large mmap path
        content = (
            "Program Version 6.1.1\n"
            "| 1> ! B3LYP def2-SVP Opt\n"
            "CARTESIAN COORDINATES (ANGSTROEM)\n"
            "---------------------------------\n"
            "  O  0.000000  0.000000  0.000000\n"
            "  H  0.757000  0.586000  0.000000\n"
            "  H -0.757000  0.586000  0.000000\n\n"
            "MULLIKEN ATOMIC CHARGES\n"
            "-----------------------\n"
            "   0 O :   -0.111111\n"
            "   1 H :    0.055555\n"
            "   2 H :    0.055556\n"
            "Sum of atomic charges:    0.000000\n"
            "Total Dipole Moment    :    0.10000   0.00000   0.00000\n"
            "FINAL SINGLE POINT ENERGY     -76.100000000000\n"
            + filler
            + "MULLIKEN ATOMIC CHARGES\n"
            "-----------------------\n"
            "   0 O :   -0.640000\n"
            "   1 H :    0.320000\n"
            "   2 H :    0.320000\n"
            "Sum of atomic charges:    0.000000\n"
            "Total Dipole Moment    :    0.00000   0.72000   0.00000\n"
            "FINAL SINGLE POINT ENERGY     -76.350000000000\n"
            "THE OPTIMIZATION HAS CONVERGED\n"
            "ORCA TERMINATED NORMALLY\n"
        )
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "big_opt.out"
            p.write_text(content, encoding="utf-8")
            doc = parse_orca_out(p)
            # Final geometry charges via rfind (NOT step 1's -0.111111)
            mull = doc["charges"]["mulliken"]
            self.assertEqual(len(mull), 3)
            self.assertAlmostEqual(mull[0]["charge"], -0.64, places=4)
            self.assertAlmostEqual(doc["final_energy"], -76.35, places=4)
            # Immediate Windows file delete confirms mmap handle was closed cleanly
            p.unlink()
            # Compact shard output (no pretty-print newline bloat)
            write_sharded_json(doc, p, output_dir=td)
            main_json = Path(doc["json_path"]).read_text(encoding="utf-8")
            self.assertNotIn("\n  ", main_json)

    def test_tddft_dominant_transitions(self):
        from parsing.orca_out import parse_orca_out
        p = Path(__file__).resolve().parents[2] / "tests" / "data" / "water_tddft.out"
        if not p.is_file():
            self.skipTest("missing water_tddft.out")
        doc = parse_orca_out(p)
        uv = doc.get("uvvis") or []
        self.assertGreaterEqual(len(uv), 3)
        self.assertIn("4a→5a", uv[0].get("dominant", ""))
        self.assertIn("3a→5a", uv[2].get("dominant", ""))

    def test_parse_file_sharded_cache_hit_and_mtime_invalidation(self):
        import os

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cached_opt.out"
            cache_d = Path(td) / "shards"
            p.write_text(_LOW_OPT_FREQ, encoding="utf-8")

            d1 = parsing.parse_file(p, output_dir=cache_d, write_json=True)
            self.assertFalse(d1.get("_cache_hit", False))
            self.assertEqual(len(d1["frames"]), 2)
            self.assertAlmostEqual(d1["final_energy"], -76.36, places=5)

            d2 = parsing.parse_file(p, output_dir=cache_d, write_json=True)
            self.assertTrue(d2.get("_cache_hit", False))
            self.assertEqual(len(d2["frames"]), 2)
            self.assertAlmostEqual(d2["final_energy"], -76.36, places=5)
            self.assertEqual(len(d2["charges"]["hirshfeld"]), 3)

            # Modify file & bump mtime_ns -> cache automatically invalidates and re-parses
            updated = _LOW_OPT_FREQ.replace("-76.360000000000", "-76.399900000000")
            p.write_text(updated, encoding="utf-8")
            st = p.stat()
            os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

            d3 = parsing.parse_file(p, output_dir=cache_d, write_json=True)
            self.assertFalse(d3.get("_cache_hit", False))
            self.assertAlmostEqual(d3["final_energy"], -76.3999, places=4)

    def test_copt_zopt_tightopt_recognized_as_geometry_optimization(self):
        from parsing.orca_out import parse_orca_out, quick_peek_orca_out

        for kw in ("COPT", "ZOPT", "L-Opt", "TightOpt", "GDIIS-COPT"):
            txt = _LOW_OPT_FREQ.replace("! B3LYP def2-SVP Opt Freq", f"! B3LYP def2-SVP {kw}")
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / f"mol_{kw}.out"
                p.write_text(txt, encoding="utf-8")
                doc = parse_orca_out(p)
                self.assertTrue(doc["is_opt"], msg=f"{kw} should set is_opt=True")
                self.assertEqual(doc["task"], "opt", msg=f"{kw} should set task='opt'")
                peek = quick_peek_orca_out(p)
                self.assertIsNotNone(peek)
                self.assertTrue(peek["is_opt"], msg=f"quick_peek {kw} should set is_opt=True")

    def test_orca7_version_and_ciopt_route(self):
        from parsing.orca_out import parse_orca_out
        from parsing.versions import rule_for, sniff_version

        major = sniff_version("Program Version 7.0.0  -  RELEASE   -")
        self.assertEqual(major, "7")
        rule = rule_for(major)
        self.assertEqual(rule.orca_version, "7")
        self.assertEqual(rule.display, "ORCA 7.x")

        ci_txt = re.sub(r"Program Version\s+\S+", "Program Version 7.0.0", _LOW_OPT_FREQ).replace(
            "! B3LYP def2-SVP Opt Freq", "! B3LYP def2-SVP CI-OPT"
        )
        with tempfile.TemporaryDirectory() as td:
            p_ci = Path(td) / "ci.out"
            p_ci.write_text(ci_txt, encoding="utf-8")
            doc = parse_orca_out(p_ci)
            self.assertEqual(doc["orca_version"], "7.0.0")
            self.assertEqual(doc["orca_major"], "7")
            self.assertTrue(doc["is_opt"])

    def test_broad_3d_structure_formats_and_cube_regression(self):
        import struct
        from core import sniff
        from parsing.structure_formats import parse_structure_file

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            samples = {
                "tinker.xyz": "2 water\n1 O 0.0 0.0 0.0 6 2\n2 H 0.96 0.0 0.0 5 1\n",
                "sample.cc1": "2\nO 1 0.0 0.0 0.0 6 2\nH 2 0.96 0.0 0.0 5 1\n",
                "v2.mol": (
                    "mol\n\n\n  2  1  0  0  0  0  0  0  0  0999 V2000\n"
                    "    0.0000    0.0000    0.0000 O   0  0\n"
                    "    0.9600    0.0000    0.0000 H   0  0\n"
                    "  1  2  1  0\nM  END\n"
                ),
                "multi.sdf": (
                    "f1\n\n\n  1  0  0  0  0  0  0  0  0  0999 V2000\n"
                    "    0.0000    0.0000    0.0000 C   0  0\nM  END\n$$$$\n"
                    "f2\n\n\n  2  1  0  0  0  0  0  0  0  0999 V2000\n"
                    "    0.0000    0.0000    0.0000 O   0  0\n"
                    "    0.9600    0.0000    0.0000 H   0  0\n  1  2  1  0\nM  END\n$$$$\n"
                ),
                "sample.mol2": (
                    "@<TRIPOS>MOLECULE\noh\n 2 1 0 0 0\nSMALL\n\n"
                    "@<TRIPOS>ATOM\n 1 O1 0.0 0.0 0.0 O.3 1 RES 0.0\n 2 H1 0.96 0.0 0.0 H 1 RES 0.0\n"
                    "@<TRIPOS>BOND\n 1 1 2 1\n"
                ),
                "sample.pdb": (
                    "ATOM      1  O   HOH A   1       0.000   0.000   0.000  1.00  0.00           O  \n"
                    "ATOM      2  H1  HOH A   1       0.960   0.000   0.000  1.00  0.00           H  \n"
                    "CONECT    1    2\nEND\n"
                ),
                "frac.cif": (
                    "data_cell\n_cell_length_a 10.0\n_cell_length_b 10.0\n_cell_length_c 10.0\n"
                    "_cell_angle_alpha 90\n_cell_angle_beta 90\n_cell_angle_gamma 90\n"
                    "loop_\n_atom_site_label\n_atom_site_type_symbol\n_atom_site_fract_x\n_atom_site_fract_y\n_atom_site_fract_z\n"
                    "O1 O 0.1 0.2 0.3\nH1 H 0.2 0.2 0.3\n"
                ),
                "sample.mae": (
                    "{\n s_m_m2io_version\n :::\n 1.1.0\n}\nf_m_ct {\n :::\n m_atom[2] {\n"
                    " i_m_atomic_number\n r_m_x_coord\n r_m_y_coord\n r_m_z_coord\n :::\n"
                    " 1 8 0.0 0.0 0.0\n 2 1 0.96 0.0 0.0\n :::\n }\n}\n"
                ),
                "sample.int": "\n   6\n   5   1   0.96000\n",
                "sample.mop": "\ntitle\n\n  O  0.0 0  0.0 0  0.0 0  0 0 0\n  H  0.96 1  0.0 0  0.0 0  1 0 0\n",
                "sample.gro": (
                    "water\n    2\n    1SOL     OW    1   0.000   0.000   0.000\n"
                    "    1SOL    HW1    2   0.096   0.000   0.000\n   1.0 1.0 1.0\n"
                ),
                "POSCAR": "H2O\n1.0\n10 0 0\n0 10 0\n0 0 10\nO H\n1 1\nCartesian\n0.0 0.0 0.0\n0.96 0.0 0.0\n",
                "gamess.inp": " $DATA\nwater\nC1\nO  8.0  0.0 0.0 0.0\nH  1.0  0.96 0.0 0.0\n $END\n",
            }
            for name, content in samples.items():
                p = root / name
                p.write_text(content, encoding="utf-8")
                self.assertEqual(sniff.sniff(str(p)), sniff.KIND_STRUCTURE_XYZ, msg=name)
                parsed = parse_structure_file(p)
                ats = parsed["frames"][-1]["atoms"]
                self.assertEqual(len(ats), 2, msg=name)
                if name == "multi.sdf":
                    self.assertEqual(len(parsed["frames"]), 2)
                if name == "frac.cif":
                    self.assertAlmostEqual(ats[0]["x"], 1.0, places=4)
                if name == "sample.gro":
                    self.assertAlmostEqual(ats[1]["x"], 0.96, places=4)

            # Chem3D PcDNIW 二进制 (.c3d)
            c3d = root / "bin.c3d"
            payload = (
                b"PcDNIW" + struct.pack("<HHH", 2, 1, 0) + b"\x00\x00"
                + b"traC" + struct.pack("<3d", 0.0, 0.0, 0.0) + struct.pack("<3d", 0.96, 0.0, 0.0)
                + b"bmys" + b"\x01O\x00\x00" + b"\x01H\x00\x00"
            )
            c3d.write_bytes(payload)
            self.assertEqual(sniff.sniff(str(c3d)), sniff.KIND_STRUCTURE_XYZ)
            parsed_bin = parse_structure_file(c3d)
            self.assertEqual(len(parsed_bin["frames"][0]["atoms"]), 2)


if __name__ == "__main__":
    unittest.main()
