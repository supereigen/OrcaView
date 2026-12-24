"""Parser, angular convention and metric regressions with synthetic AO records."""
from __future__ import annotations

import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core import gaussian_basis as gb
from core.molden import BOHR_TO_ANG, MoldenError, parse_molden, parse_molden_text
from core.molden_records import read_atoms


def wave(gto="s 1\n1 1", rows="1 1.0", flags="", units="AU"):
    return ("[Molden Format]\n[Atoms] " + units + "\nH 1 1 0 0 0\n"
            "[GTO]\n1\n" + gto + "\n" + flags + "\n[MO]\n"
            "Ene=-0.5\nSpin=Alpha\nOccup=1\n" + rows + "\n")


def ambiguous():
    coeff = 1/math.sqrt(2)
    return wave(f"s 1\n{math.pi/2:.17g} 1\nf 1\n{(math.pi/32)**(1/3):.17g} 1",
                f"1 {coeff}\n7 {coeff}\nEne=0.5\nSpin=Alpha\nOccup=0\n1 {coeff}\n7 {-coeff}", "[7F]")


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.temp/"wave.molden"

    def both(self, text):
        self.path.write_bytes(text.replace("\n", "\r\n").encode())
        for lazy in (True, False):
            yield parse_molden(self.path, lazy=lazy)

    def test_angular_flags_before_and_after_gto_and_optional_metadata(self):
        for flags, nbf in [("", 31), ("[5D]", 27), ("[7F]", 28),
                           ("[5D10F]", 30), ("[5d7f]", 27), ("[5D7F]\n[9G]", 21)]:
            sample = wave("d 1\n1 1\nf 1\n1 1\ng 1\n1 1", f"{nbf} 1", flags)
            for text in (sample, sample.replace(flags+"\n[MO]", "[MO]").replace("[GTO]", flags+"\n[GTO]")):
                for m in self.both(text):
                    self.assertEqual(m.nbf, nbf)
                    self.assertTrue(m.complete)
                    self.assertFalse(m.dense)
                    self.assertEqual(m.orbitals[0].coeffs[-1], 1.)
                    self.assertFalse(m.shells[0].coeffs.flags.writeable)

    def test_joint_sp_shell_and_reordered_sparse_orbitals(self):
        sample = wave("sp 2 1.0\n2.0 1 0.3\n1.0 0.1 0.7",
                      "4 1.5D-01\n2 -1.0\nEne=0.3\nSpin=Beta\nOccup=0\n1 1")
        for m in self.both(sample):
            self.assertEqual([s.l for s in m.shells], [0, 1])
            np.testing.assert_allclose(m.shells[1].coeffs, [.3,.7])
            np.testing.assert_allclose(m.orbitals[0].coeffs, [0,-1,0,.15])
            self.assertEqual(m.orbitals[1].spin, "Beta")
            self.assertTrue(m.complete)

    def test_atom_units_and_absent_tail(self):
        for unit in ("(AU)", "a.u.", "(BoHr)", "Angs", "(Angs)", ""):
            txt = wave(units=unit).replace("H 1 1 0 0 0", "H 1 1 1 0 0")
            target = 1. if "Ang" in unit or not unit else BOHR_TO_ANG
            self.assertAlmostEqual(read_atoms(txt)[0].x, target)
            for m in self.both(txt):
                self.assertAlmostEqual(m.coords[0,0], target)

    def test_invalid_records_rejected_before_allocation(self):
        for txt in [wave(rows=r) for r in ("1 0\n1 1", "0 1", "-1 1", "1.3 0", "1 1x", "1 nan",
                   "1 1e500", "1000000000000 1", "1", "1 .5 2\n1", "")] + [
                       wave(x) for x in ("s 2\n1 1", "s 0", "s 1\n0 1", "p 1\ninf 1",
                                        "s 1\n1 nan", "sp 1\n1 1", "5\ns 1\n1 1")]:
            for lazy in (True, False):
                with self.subTest(txt=txt[-56:],lazy=lazy), self.assertRaises(MoldenError):
                    self.path.write_text(txt)
                    parse_molden(self.path,lazy=lazy)

    def test_conflicting_basis_flags_do_not_reinterpret_rows(self):
        with self.assertRaises(MoldenError):
            parse_molden_text(wave(flags="[5D]\n[6D]"))

    def test_ambiguous_phase_requires_a_source_decision(self):
        m = parse_molden_text(ambiguous())
        result = gb.inspect_basis(m)
        self.assertIsNone(result.basis)
        self.assertEqual({choice.convention for choice in result.choices}, {"standard", "orca"})
        for choice in result.choices:
            self.assertLess(choice.error, 1.e-12)
        with patch("core.gaussian_basis.preferred", return_value="orca"):
            self.assertEqual(gb.inspect_basis(m).basis.convention, "orca")
        with self.assertRaises(MoldenError):
            result.require()

    def test_standard_and_cartesian_components_are_normalized(self):
        for label, size, flags in [("s",1,""), ("p",3,""), ("d",5,"[5D]"),
                                   ("d",6,""), ("f",7,"[7F]"), ("f",10,""),
                                   ("g",9,"[9G]"), ("g",15,"")]:
            sample = wave(f"{label} 1\n1 1", "1 1", flags)
            m = parse_molden_text(sample)
            basis = gb.prepare(m,"standard",m.coords)
            s = gb.overlap_matrix(basis, m.coords)
            np.testing.assert_allclose(np.diag(s),np.ones(size),atol=1e-13)
            if flags:
                np.testing.assert_allclose(s,np.eye(size),atol=1e-13)

    def test_identity_cache_changes_on_same_length_replacement(self):
        first = wave()
        self.path.write_text(first)
        import os
        stat = self.path.stat()
        with patch("core.molden._MOLDEN_INDEX_CACHE_MIN_BYTES",0), \
                patch("core.molden._molden_index_cache_path",return_value=self.temp/"test.idx"):
            a = parse_molden(self.path)
            self.path.write_text(first.replace("-0.5","-0.6"))
            os.utime(self.path,ns=(stat.st_atime_ns,stat.st_mtime_ns))
            b = parse_molden(self.path)
        self.assertNotEqual(a.fingerprint,b.fingerprint)
        self.assertEqual(b.orbitals[0].energy,-.6)

    def test_lazy_span_protects_against_in_place_changes(self):
        import os
        from core.molden import parse_molden
        source = Path(__file__).resolve().parents[2]/"tests/data/water_def2tzvpp.molden"
        self.path.write_bytes(source.read_bytes())
        m = parse_molden(self.path)
        self.assertFalse(m.orbitals[-1].is_loaded)
        original = self.path.stat()
        data = self.path.read_bytes()
        end = len(data.rstrip())-1
        changed = data[:end] + (b"2" if data[end:end+1]!=b"2" else b"3") + data[end+1:]
        self.path.write_bytes(changed)
        os.utime(self.path,ns=(original.st_atime_ns, original.st_mtime_ns))
        with self.assertRaises(MoldenError):
            m.orbitals[-1].transient_coeffs()
