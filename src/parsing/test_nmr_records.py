import tempfile
import unittest
from pathlib import Path

from core.nmr_records import NMRRecords, read_nmr
from parsing.orca_out import _nmr_from_text, _parse_large
from parsing.orca_extras import parse_nmr_2d


class NmrRecordsTests(unittest.TestCase):
    def test_one_column_tail_zeros_and_mirrored_rows(self):
        text = """SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
                 0 C    2 H
            0 C  0.0  -3.812
            2 H  -3.812   0.0
            7 H  1.376   0.0

                 7 H
            0 C  1.376
            2 H  0.000
            7 H  0.000
NMR spin-spin coupling calculation done
"""
        _, rows, stats = read_nmr(text)
        self.assertEqual([r["j_hz"] for r in rows], [-3.812, 1.376, 0.0])
        self.assertTrue(rows[2]["printed_zero"])
        self.assertFalse(stats["partial_j"])
        self.assertTrue(read_nmr(text[: text.index("            7 H  0.000")])[2]["partial_j"])
        bad = read_nmr(text.replace("-3.812   0.0", "4.0   0.0"))
        self.assertEqual(bad[2]["conflicts"], 1)
        self.assertEqual(len(bad[1]), 2)
        self.assertFalse(parse_nmr_2d(text.replace("Hz", "ppm")))
        self.assertTrue(read_nmr(text.replace("-3.812   0.0", "-3.812"))[2]["partial_j"])

    def test_totals_with_both_atom_label_orders(self):
        detail = """NMR SPIN-SPIN COUPLING CONSTANTS
NUCLEUS A = C  0 NUCLEUS B = H 6
Total spin-spin coupling tensor J (Hz):
J[0,6](FC)  0 0 0 iso=  54.4
J[0,6](Total)  0 0 0 iso= -3.82
NUCLEUS A = 6H
NUCLEUS B = 7H
Total spin-spin coupling tensor  (Hz):
ssFC 0 0 0 iso= 11.8
Total 0 0 0 iso= -1.46D-1
NUCLEUS A = 6H NUCLEUS B = 4C
ssDSO 0 0 0 iso= -11
"""
        self.assertEqual([r["j_hz"] for r in parse_nmr_2d(detail)], [-3.82, -0.146])
        missing = read_nmr(detail + "SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)\n0 C\n0 C 0.0\n")
        self.assertTrue(missing[2]["partial_j"])
        self.assertEqual(missing[1][0]["source"], "tensor")

    def test_electric_dipole_tables_and_mmap(self):
        from parsing.orca_out import parse_orca_out

        path = Path(__file__).resolve().parents[2] / "tests/data/orca611/h2_nevpt2.out"
        small = parse_orca_out(path)["uvvis_tables"]
        self.assertEqual(_parse_large(path)["uvvis_tables"], small)
        self.assertEqual([row["rows"][0]["fosc"] for row in small], [0.489095694, 0.500217396])

    def test_large_table_and_mmap(self):
        text = (
            "CHEMICAL SHIELDING SUMMARY (ppm)\n"
            + "".join(f"{i:6} C {i + 0.1:18.6f} {1.0:18.6f}\n" for i in range(300))
            + "Maximum memory used\n"
        )
        self.assertEqual(len(_nmr_from_text(text)), 300)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "out.out"
            for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be"):
                path.write_text(text, encoding=enc)
                self.assertEqual(len(_parse_large(path)["nmr"]), 300)

    def test_no_anisotropy_from_span_or_scale_from_magnitude(self):
        for header in ("CHEMICAL SHIELDINGS (ppm)", "CHEMICAL SHIFTS"):
            result = _nmr_from_text(
                header + "\nNucleus 0C :\nTotal shielding tensor (ppm):\n"
                "Total 0.001 0.002 0.003 iso= 0.002\n"
            )
            self.assertEqual(result[0]["isotropic"], 0.002)
            self.assertIsNone(result[0]["anisotropy"])

    def test_300_atom_matrix_across_80k_and_non_contiguous_indices(self):
        state = NMRRecords()
        state.feed("SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)")
        for i in range(0, 300, 5):
            state.feed(" ".join(f"{a * 2} H" for a in range(i, i + 5)))
            for j in range(300):
                state.feed(
                    f"{j * 2} H "
                    + " ".join(
                        f"{(j - a) ** 2:.3f}" if j == 1 or a == 1 else "-" for a in range(i, i + 5)
                    )
                )
        state.feed("Maximum memory used")
        _, pairs, status = state.results()
        self.assertEqual(len(pairs), 299)
        self.assertEqual(pairs[-1]["atom_b"], 598)
        self.assertFalse(status["partial_j"])


    def test_restricted_orca_pairs_distinguish_placeholders_and_measured_zero(self):
        source = """NMR SPIN-SPIN COUPLING CONSTANTS
 Number of nuclear pairs to calculate something: 2
 NUCLEUS A = C 0 NUCLEUS B = H 1
 (13C gnA = 1.405  1H gnB = 5.586)
 Total spin-spin coupling tensor J (Hz):
 J[0,1](Total) 1 1 1 iso= 7.0
 NUCLEUS A = H 1 NUCLEUS B = F 2
 (1H gnA = 5.586  19F gnB = 5.258)
 Total spin-spin coupling tensor J (Hz):
 J[1,2](Total) 0 0 0 iso= 0.000
 SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
        0 C   1 H   2 F
  0 C   0.0   7.0   0.0
  1 H   7.0   0.0   0.0
  2 F   0.0   0.0   0.0
 NMR spin-spin coupling calculation done
"""
        _, pairs, status = read_nmr(source)
        self.assertEqual([(r["atom_a"], r["atom_b"], r["j_hz"]) for r in pairs],
                         [(0, 1, 7.), (1, 2, 0.)])
        self.assertTrue(pairs[-1]["printed_zero"])
        self.assertEqual(pairs[0]["isotope_a"], "13")
        self.assertEqual(status["skipped_pairs"], 1)
        self.assertTrue(status["partial_j"])
        self.assertEqual(read_nmr(source.replace("iso= 7.0", "iso= -7.0"))[2]["conflicts"], 1)

    def test_appended_job_does_not_borrow_couplings(self):
        from parsing.orca_out import parse_orca_out
        source = """Program Version 6.1.1
JOB NUMBER  1
SUMMARY OF ISOTROPIC COUPLING CONSTANTS J (Hz)
  0 H  1 H
  0 H 0.0 7.0
  1 H 7.0 0.0
NMR spin-spin coupling calculation done
JOB NUMBER  2
CHEMICAL SHIELDING SUMMARY (ppm)
  0 H 29. 3.
  1 H 30. 2.
Maximum memory used
ORCA TERMINATED NORMALLY
"""
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)/"separate.out"
            p.write_text(source)
            for parse in (parse_orca_out, _parse_large):
                result = parse(p)
                self.assertFalse(result["nmr_2d"])
                self.assertEqual(len(result["nmr"]), 2)
                self.assertEqual(result["nmr_status"]["job"], 2)
