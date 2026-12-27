"""Cross-entry regression checks using private, disposable inputs."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from core import i18n, settings, volume
from core.orca_coordinates import editor_metadata, read_centers
from core.orca_scheduler import patch_resources, resource_peaks
from modules.job_submit.builder import (
    build_bang_line,
    relocate_references,
    with_current_coordinates,
    zmatrix_lines,
)
from modules.job_submit.memory import parse_inp_to_jobs
from modules.job_submit.preview_validation import diagnose
from modules.structure_editor.io import preview_inp
from modules.structure_editor.model import Atom, Structure
from modules.structure_editor.viewer import ViewerCanvas
from parsing.formats import parse_inp
from parsing.orca_out import parse_orca_out
from parsing.shards import read_cached_sharded_json, write_sharded_json
from parsing.structure_formats import parse_structure_text

DATA = Path(__file__).resolve().parents[2] / "tests/data"


class FileChecks(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_cube_volts_metadata_and_reopen(self):
        path = self.root / "esp.cube"
        for units in (
            "Electrostatic Potential (Volts)",
            "ESP Units: V",
            "Electrostatic Potential (V)",
            "ESP [V]",
            "ESP (a.u.)",
        ):
            field = 1.0 if "a.u." in units else 27.211386246
            path.write_text(
                units + "\nField\n3 0 0 0\n2 1 0 0\n2 0 1 0\n2 0 0 1\n"
                "47 19 0 0 0\n79 19 0 1 0\n6 0 0 0 1\n" + " ".join([str(field)] * 8)
            )
            cube = volume.parse_cube(str(path))
            np.testing.assert_allclose(cube.datasets[0], 1.0, atol=1.0e-6)
            path.write_text(volume.as_text(cube))
            new = volume.parse_cube(str(path))
            np.testing.assert_allclose(new.atoms, cube.atoms, atol=1.0e-6)
            np.testing.assert_allclose(new.datasets[0], 1.0, atol=1.0e-6)

    def test_internal_geometry_mixed_jobs_and_comments(self):
        f = self.root / "test.inp"
        p = np.array(
            [
                [0.0, 0.0, 0.0],
                [1.05, 0.0, 0.0],
                [0.21, 0.88, 0.0],
                [0.492, 0.31, -0.865],
            ]
        )
        f.write_text(
            "! HF\n* int -1 2\n" + "\n".join(zmatrix_lines(["C"] * 4, p)) + "\n*\n"
        )
        d = parse_inp(f)
        q = np.array([[row[k] for k in "xyz"] for row in d["geometry"]])
        np.testing.assert_allclose(
            np.linalg.norm(p[:, None] - p, axis=2),
            np.linalg.norm(q[:, None] - q, axis=2),
            atol=2.0e-6,
        )
        self.assertAlmostEqual(
            np.linalg.det(p[1:] - p[0]), np.linalg.det(q[1:] - q[0]), places=5
        )
        self.assertEqual((d["charge"], d["multiplicity"]), (-1, 2))
        f.write_text(
            "! HF #Note# PAL16\n* xyz 0 1\nH(1) 0 0 0 M=2.014\nH(2) 1 0 0\n*\n"
            "$new_job\n! HF #Note# Bohrs\n* xyz 1 2\nH 0 0 0\nH 1 0 0\n*\n"
        )
        self.assertEqual(parse_inp(f)["geometry"][1]["x"], 1.0)
        self.assertEqual(parse_inp(f)["isotope_masses"][0], 2.014)
        self.assertAlmostEqual(parse_inp(f, step=2)["geometry"][1]["x"], 0.529177210903)
        self.assertEqual(resource_peaks(f.read_text()), (16, 4096, 65536))
        amended = patch_resources("! HF # PAL2 # PAL16\n", 3)
        self.assertNotIn("PAL16", amended)
        self.assertIn("# PAL2 #", amended)
        self.assertEqual(resource_peaks(amended), (3, 4096, 12288))

    def test_changed_external_xyz_and_phosphorescence_draft(self):
        src = self.root / "ref.inp"
        text = '! HF\n* xyzfile 0 1 "with #.xyz"\n'
        xyz = self.root / "with #.xyz"
        xyz.write_text("2\nH2\nH 0 0 0\nH 1 0 0\n")
        structure = dict(
            symbols=["H", "H"], coords=[[0, 0, 0], [1, 0, 0]], source_path=src
        )
        self.assertEqual(with_current_coordinates(text, structure), text)
        other = self.root / "new" / "sub.inp"
        self.assertEqual(
            len(read_centers(relocate_references(text, src, other), other.parent)), 2
        )
        structure["coords"][1][0] = 1.23
        out = with_current_coordinates(text, structure)
        self.assertNotIn("xyzfile", out)
        self.assertEqual(read_centers(out)[1].xyz[0], 1.23)
        self.assertEqual(read_centers(text, self.root)[1].xyz[0], 1)
        p = DATA / "orca611/so2_phosp.out"
        d = parse_orca_out(p)
        s = Structure(
            [Atom(a["symbol"], a["x"], a["y"], a["z"]) for a in d["geometry"]]
        )
        draft = preview_inp(s, p, d)[0]
        self.assertTrue(
            all(
                x in draft
                for x in ("%esd", "%tddft", "GSHessian", "TSHessian", "* xyz ")
            )
        )

    def test_explicit_disconnections_and_special_centers(self):
        from core.orca_coordinates import attach

        rows = read_centers("* xyz 0 1\nH(1) 0 0 0 M=2.014\nH: 2 0 0\n*\n")
        a = attach(Structure([Atom(c.symbol, *c.xyz) for c in rows]), rows)
        b = Structure()
        b.merge(a.substructure([0, 1]))
        self.assertNotEqual(b.atoms[0]._display_uid, a.atoms[0]._display_uid)
        meta = editor_metadata(b, {})
        self.assertEqual(meta["xyz_labels"], ["H(1)", "H:"])
        self.assertEqual(meta["isotope_masses"][0], 2.014)
        c = Structure([Atom("C", i * 1.54, 0, 0) for i in range(3)])
        c.remove_bond(0, 1)
        c.add_bond(1, 2, 2)
        b.merge(c.substructure([0, 1, 2]), offset=(6, 0, 0))
        self.assertIn((2, 3, 0), b.bond_overrides())
        self.assertIn((3, 4, 2), b.bond_overrides())

    def test_import_undo_and_constraint_rejection(self):
        class Harness:
            np = np
            _parse_data = {"charge": 0, "multiplicity": 1}
            _history = []
            _future = []
            _live_snapshot = None
            _selected = []
            _atom_tool = None
            _apply_imported_smiles = ViewerCanvas._apply_imported_smiles
            _mutate = ViewerCanvas._mutate
            _record_import_charge = ViewerCanvas._record_import_charge
            _restore_snapshot = ViewerCanvas._restore_snapshot

            def noop(self, *a, **k):
                pass

            _changed = _notify_symmetry_geometry_changed = _live_end = _live_cancel = (
                _finish_gimbal_drag
            ) = _fit_camera = noop

        w = Harness()
        w.struct = Structure(
            [Atom("O", 0, 0, 0), Atom("H", 1, 0, 0), Atom("H", 0, 1, 0)]
        )
        salt = Structure([Atom("Ca", 0, 0, 0)])
        salt.net_charge = 2
        w._apply_imported_smiles(salt, "Ca")
        self.assertEqual(w._parse_data["charge"], 2)
        ViewerCanvas._undo(w)
        self.assertIn("* xyz 0 1", preview_inp(w.struct, None, w._parse_data)[0])
        w._symmetry_session = SimpleNamespace(is_constraining=lambda: True)
        w._edit_with_constraint = lambda fn, before: False
        w._apply_imported_smiles(salt, "Ca")
        self.assertEqual(w._parse_data["charge"], 0)
        ViewerCanvas._redo(w)
        self.assertEqual((w.struct.n_atoms, w._parse_data["charge"]), (4, 2))

    def test_block_positions_and_basis_roles(self):
        text = "! F12-MP2 cc-pVQZ-F12 cc-pVQZ-F12-CABS VeryTightSCF"
        self.assertFalse(diagnose(text, "6.1"))
        job = parse_inp_to_jobs(text)[0]
        self.assertEqual(job["basis"], "cc-pVQZ-F12")
        self.assertEqual(job["aux_basis"], "cc-pVQZ-F12-CABS")
        self.assertNotIn("B3LYP", build_bang_line(job))
        for raw, word in [
            ("%scf MaxIter 10 nonsense 12 end", "nonsense"),
            ("%pal npr 16 end", "npr"),
            ("! HF #abc# cc-pVQZ-F12-CABSS", "cc-pVQZ-F12-CABSS"),
        ]:
            issue = diagnose(raw, "6.1")[0]
            self.assertEqual((issue.column, issue.token), (raw.index(word), word))
        self.assertTrue(diagnose("! HF #m# SmartSCF", "6.1")[0].warning)

    def test_fixed_width_alternates_and_crystal(self):
        block = (
            "M\nA\n\n101  3  0  0  0  0            999 V2000\n" + "0 0 0 C 0 0\n" * 101
        )
        mol = parse_structure_text(
            block + " 98 99  2\n 99100  2\n100101  2\nM  END\n", ext=".mol"
        )
        self.assertEqual(len(mol["bonds"]), 3)
        self.assertIn((99, 100, 2), mol["bonds"])
        text = "crystal\n2 3 4\n1 0 0\n0 1 0\n0 0 1\nH\n1\nDirect\n.5 .5 .5\n"
        atom = parse_structure_text(text, ext=".vasp")["frames"][0]["atoms"][0]
        self.assertEqual([atom[k] for k in "xyz"], [1.0, 1.5, 2.0])
        with self.assertRaises(ValueError):
            parse_structure_text(text.replace("H\n1\n", "1\n"), ext=".vasp")
        with self.assertRaises(ValueError):
            parse_structure_text(
                "data_test\nloop_\n_atom_site_label\n_atom_site_fract_x\n_atom_site_fract_y\n_atom_site_fract_z\nH 0 0 0\n",
                ext=".cif",
            )
        pdb = "".join(
            f"ATOM  {i:5d}  CA {alt}ALA A   1    {i:8.3f}{0.0:8.3f}{0.0:8.3f}  0.50 10.00           C\n"
            for i, alt in enumerate("AB", 1)
        )
        conf = parse_structure_text(pdb, ext=".pdb")["frames"]
        self.assertEqual([len(f["atoms"]) for f in conf], [1, 1])
        self.assertEqual(conf[-1]["atoms"][0]["alt"], "A")

    def test_sidecar_invalidates_cache(self):
        out = self.root / "md.out"
        out.write_bytes((DATA / "orca611/water_md.out").read_bytes())
        xyz = self.root / "md_trj.xyz"
        for x in [1.055, 1.15]:
            xyz.write_text(f"3\nStep 5\nO 0 0 0\nH {x} 0 0\nH 0 1 0\n")
            self.assertIsNone(read_cached_sharded_json(out, output_dir=self.root))
            d = parse_orca_out(out)
            self.assertAlmostEqual(d["geometry"][1]["x"], x)
            write_sharded_json(d, out, output_dir=self.root)
            self.assertIsNotNone(read_cached_sharded_json(out, output_dir=self.root))

    def test_overwrite_growth_and_incremental_hits(self):
        from modules.job_runner.log_view import HitIndex
        from modules.job_runner.parser import OutMonitor, parse_snapshot

        for encoding in ("utf8", "utf-16"):
            path = self.root / "live.out"
            raw = (
                "-" * 400
                + "\nFINAL SINGLE POINT ENERGY -12.00000\n"
                + " " * 8200
                + "\n"
            )
            path.write_text(raw, encoding=encoding)
            m = OutMonitor(str(path))
            self.assertTrue(m.read_new())
            changed = (
                raw.replace("-12.00000", "-14.12345") + "ORCA TERMINATED NORMALLY\n"
            )
            path.write_text(changed, encoding=encoding)
            self.assertTrue(m.read_new())
            self.assertEqual(m.snapshot(include_details=False)["energies"], [-14.12345])
            self.assertEqual(m.snapshot()["energies"], [-14.12345])
            self.assertEqual(m.revision, 1)
        fake = "| 1> # FATAL ERROR HURRAY ORCA TERMINATED NORMALLY\n| 2> # FINAL SINGLE POINT ENERGY -9.0\n"
        for details in (False, True):
            state = parse_snapshot(fake, include_details=details)
            self.assertFalse(
                state["energies"] or state["error_terminated"] or state["terminated"]
            )
        i = HitIndex("📌\n000en", "energy")
        i.extend("ergy", 3)
        self.assertEqual(i[0], (3, 9))
        j = HitIndex(("0" * 90 + " " * 31 + "\n") * 3900, "0")
        self.assertEqual(len(j), 351000)
        self.assertLess(j.positions.nbytes, 2 * 1024 * 1024)

    def test_reserved_files_and_saturated_queue(self):
        from unittest.mock import Mock

        from core.orca_scheduler import DynamicJobScheduler, ScheduledJob

        wave = self.root / "wave"
        wave.mkdir()
        path = wave / "source.molden"
        path.write_bytes(b"f" * 1200000)
        with patch.object(settings, "cache_root", return_value=str(self.root)):
            receipt = wave / "pending.remote"
            receipt.write_bytes(b"waiting")
            self.assertEqual(settings.enforce_cache_limit(1), (0, 0))
            settings.clear_cache()
            self.assertTrue(receipt.exists() and path.exists())
            receipt.unlink()
            owner = Mock()
            settings.hold_wave_files(owner)
            self.assertEqual(settings.enforce_cache_limit(1), (0, 0))
            settings.clear_cache()
            self.assertTrue(path.exists())
        sched = DynamicJobScheduler(max_cores=4, max_memory_mb=32768)
        sched.jobs = [ScheduledJob(self.root / f"{n}.inp", 1, 500) for n in range(104)]
        for j in sched.jobs[:4]:
            j.status = "running"
            j._proc = Mock()
            j._proc.poll.return_value = None
        with (
            patch("core.orca_scheduler.revision") as read,
            patch("core.orca_scheduler._job_key") as lookup,
        ):
            self.assertEqual(sched.tick(), [])
            read.assert_not_called()
            lookup.assert_not_called()

    def test_distributed_projection_is_not_a_list_of_somos(self):
        from modules.orbital_viewer.spin_matching import _classify

        for n, level in ((2, 0.45), (3, 0.6), (10, 0.9)):
            q = np.eye(n + 1)
            v = q[0] - np.r_[np.ones(n) / np.sqrt(n), 0.0]
            matrix = q - 2 * np.outer(v, v) / np.dot(v, v)

            def orbs(start, occ):
                return [
                    SimpleNamespace(
                        index=start + i,
                        energy=i * 0.1,
                        occupation=float(i < occ),
                        transient_coeffs=lambda i=i: q[i],
                    )
                    for i in range(n + 1)
                ]

            a, b = orbs(0, n), orbs(n + 1, 1)
            for result in [_classify(a, b, matrix), _classify(b, a, matrix.T)]:
                self.assertEqual(result.dimension, n - 1)
                self.assertAlmostEqual(sum(result.weights.values()), n - 1)
                self.assertFalse(result.assignments(level, 0.3)[0])
                self.assertFalse(result.unpaired)


class NmrChecks(unittest.TestCase):
    def test_2d_pair_identity_refresh_and_limits(self):
        from modules.spectrum_viewer.nmr import nmr_specs
        from modules.spectrum_viewer.window import SpectrumWindow, axis_label

        app = QApplication.instance() or QApplication([])
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        data = dict(
            nmr=[
                dict(index=0, element="H", isotropic=25.0),
                dict(index=1, element="C", isotropic=100.0),
            ]
        )
        pair = dict(atom_a=0, atom_b=1, element_a="H", element_b="C", j_hz=125.0)
        for invalid in [
            [dict(pair, isotope_b=14)],
            [dict(pair, computed=False)],
            [pair, dict(pair, j_hz=168.0)],
            [dict(pair, job=3)],
        ]:
            self.assertNotIn("2D NMR", nmr_specs(dict(data, nmr_2d=invalid)))
        w = SpectrumWindow(nmr_specs(data))
        w.show()
        self.addCleanup(w.close)
        app.processEvents()
        w.update_nmr(dict(data, nmr_2d=[pair]), {})
        pos = w.combo.findData("2D NMR", Qt.UserRole + 1)
        self.assertIs(w.combo.itemData(pos, Qt.UserRole + 2), True)
        w.combo.setCurrentIndex(pos)
        self.assertEqual(w.plot_2d.cross_peaks[0]["j_hz"], 125)
        plot = w.plot_2d
        plot._views = [(1, 2, 3, 4)]
        plot._xmin, plot._xmax = 6.032, 6.038
        for lang in ("en_US", "zh_CN"):
            i18n.set_language(lang, persist=False)
            self.assertEqual((plot._xmin, plot._xmax), (6.032, 6.038))
            self.assertEqual(plot._views, [(1, 2, 3, 4)])
        self.assertEqual(
            len({axis_label(v, 0.002) for v in (6.032, 6.034, 6.036, 6.038)}), 4
        )
        w.update_nmr(data, {})
        self.assertNotIn("2D NMR", w.specs)
        self.assertIn(w.current_spec_name(), w.specs)
