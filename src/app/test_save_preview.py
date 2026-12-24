"""File dialog and form handoff using isolated files, with no OS shell dependencies."""

from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow

from app.save_preview import InputPreview, SaveChoice, choose, save_current
from modules.structure_editor.model import Atom, Structure


class SavePreviewTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        w = self.owner = QMainWindow()
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        self.options = {
            "default_nprocs": 12,
            "default_maxcore_mb": 3400,
            "fixed_input_directory": str(self.root / "fixed"),
        }
        self.enterContext(patch("core.settings.get", side_effect=self.options.get))
        self.enterContext(patch("core.settings.set", side_effect=self.options.__setitem__))
        self.doc = {"dirty": True}
        w._doc_by_path = lambda _: self.doc
        w._editing = False
        w._current_path = str(self.root / "mol.out")
        w.canvas = SimpleNamespace(symbols=["H"], coords=[[0.0, 1.0, 2.0]])
        w._meta = dict(route="HF def2-SVP", charge=0, multiplicity=2)
        w._frames = []
        w.lbl_status = QLabel(w)
        w._refresh_watch_baseline = Mock()
        w._edit_save_draft = Mock()

    def test_typed_preview_is_the_inp_on_disk(self):
        path = self.root / "mol.inp"

        def edit(parent, default, initial):
            self.assertEqual(default, path)
            self.assertIn("* xyz 0 2", initial)
            self.assertIn("2.00000000", initial)
            return SaveChoice(path, initial.replace("HF", "PBE0") + "# retained\n")

        with patch("app.save_preview.choose", side_effect=edit):
            self.assertEqual(save_current(self.owner), path)
        self.assertIn("PBE0", path.read_text())
        self.assertFalse(self.doc["dirty"])
        with patch("app.save_preview.choose", return_value=None) as dialog:
            save_current(self.owner, force_dialog=True)
            self.assertIn("# retained", dialog.call_args.args[2])

    def test_cancel_and_handoff_do_not_mark_saved(self):
        w = self.owner
        with patch("app.save_preview.choose", return_value=None):
            self.assertIsNone(save_current(w))
        self.assertTrue(self.doc["dirty"])
        self.assertFalse(list(self.root.iterdir()))
        w._editing = True
        w._editor_vc = SimpleNamespace(
            source=Path(""),
            _saved_path=None,
            _dirty=True,
            _live_end=Mock(),
            struct=Structure([Atom("N", 0.0, 0.0, 0.0)]),
            _parse_data={"charge": 1},
        )
        text = "! PBE0\n* xyz 1 1\nN 0 0 0\n*\n"
        with patch(
            "app.save_preview.choose", return_value=SaveChoice(None, text, True, True)
        ) as dialog:
            self.assertIsNone(save_current(w))
            self.assertIn("* xyz 1 1", dialog.call_args.args[2])
        w._edit_save_draft.assert_called_once()
        self.assertEqual(w._edit_save_draft.call_args.args[2], text)
        self.assertTrue(w._edit_save_draft.call_args.kwargs["changed"])
        self.assertTrue(self.doc["dirty"] and w._editor_vc._dirty)
        self.assertFalse(list(self.root.iterdir()))

    def test_geometry_replacement_and_xyz_switch(self):
        w = self.owner
        p = self.root / "model.inp"
        w._current_path = str(p)
        source = "! HF STO-3G\n# comment\n* xyz 0 2\nH 1 2 3\n*\n"
        p.write_text(source)
        xyz = self.root / "coords.xyz"
        with patch("app.save_preview.choose", return_value=SaveChoice(xyz, "! different")) as dialog:
            self.assertEqual(save_current(w), xyz)
            self.assertIn("# comment", dialog.call_args.args[2])
        self.assertNotIn("different", xyz.read_text())
        self.assertEqual(p.read_text(), source)

    def test_live_edit_and_automatic_close(self):
        w = self.owner
        target = self.root / "test.inp"

        def act():
            dialog = w.findChild(QFileDialog)
            pane = dialog.findChild(InputPreview)
            pane.editor.insertPlainText("! B3LYP\n")
            pane.wizard.click()

        QTimer.singleShot(40, act)
        answer = choose(w, target, "* xyz 0 2\nH 0 0 0\n*\n", native=False)
        self.app.processEvents()
        self.assertTrue(answer.edit_in_wizard)
        self.assertIn("B3LYP", answer.text)
        self.assertFalse(any(x.isVisible() for x in w.findChildren(InputPreview)))
        self.assertFalse(target.exists())

    def test_final_evaluation_navigation_uses_an_explicit_marker(self):
        from app.main import MainWindow
        from parsing.orca_out import parse_orca_out

        sample = Path(__file__).resolve().parents[2] / "tests/data/orca6/h2o_opt_freq_b3lyp.out"
        parsed = parse_orca_out(sample)
        frames = parsed["frames"]
        self.assertEqual(MainWindow._resolve_opt_step_frame(frames, 4), 3)
        self.assertEqual(MainWindow._resolve_opt_step_frame(frames, 5), 4)
        self.assertNotIn("opt_cycle", frames[4])
        self.assertIsNone(MainWindow._resolve_opt_step_frame(frames[:4] + [{"atoms": []}], 5))

    def test_untitled_binding_and_external_file_guard(self):
        w = self.owner
        w._current_path = None
        self.doc.update(title="Untitled", kind="blank", path="")
        w._docs = [self.doc]
        w._tabbar = Mock()
        w._refresh_document_tab_names = Mock()
        target = self.root / "sample.inp"

        def accept(parent, default, initial):
            self.assertEqual(default.parent, self.root / "fixed")
            self.assertIn("nprocs 12", initial)
            self.assertIn("%maxcore 3400", initial)
            return SaveChoice(
                target,
                initial.replace("HF", "PBE0").replace("2.00000000", "4.50000000") + "# user text\n",
            )

        with patch("app.save_preview.choose", side_effect=accept) as picker:
            self.assertEqual(save_current(w), target)
            self.assertEqual(self.doc["title"], target.name)
            self.assertEqual(w._current_path, str(target))
            self.assertTrue(w.windowTitle().endswith(target.name))
            w._tabbar.setTabToolTip.assert_called_once_with(0, str(target))
            self.assertEqual(self.options["last_input_directory"], str(self.root))
            w.canvas.coords = [[8.0, 1.0, 2.0]]
            self.assertEqual(save_current(w), target)
            picker.assert_called_once()
        self.assertIn("8.000000", target.read_text())
        self.assertIn("4.50000000", target.read_text())
        self.assertIn("PBE0", target.read_text())
        self.assertIn("# user text", target.read_text())
        self.options["save_direct_when_named"] = False
        with patch("app.save_preview.choose", return_value=None) as picker:
            save_current(w)
            picker.assert_called_once()
        self.options["save_direct_when_named"] = True
        target.write_text("# another process")
        self.doc["dirty"] = True
        with patch("app.save_preview.choose", return_value=None) as picker:
            save_current(w)
            picker.assert_called_once()
        self.assertTrue(self.doc["dirty"])
        self.assertEqual(target.read_text(), "# another process")

    def test_priority_swap_preview_off_and_unavailable_folder(self):
        from core.save_locations import initial_directory
        from display.save_preferences import SavePreferences

        panel = SavePreferences()
        self.addCleanup(panel.deleteLater)
        panel.load(self.options)
        panel.combos[0].setCurrentIndex(2)
        panel.preview.setChecked(False)
        self.options.update(panel.values())
        self.assertEqual(panel.order, ("fixed", "recent", "current"))
        self.assertEqual(initial_directory(self.root / "s.inp"), self.root / "fixed")
        blocked = self.root / "file"
        blocked.touch()
        self.options["fixed_input_directory"] = str(blocked / "nested")
        self.options["last_input_directory"] = str(self.root / "missing")
        self.assertEqual(initial_directory(self.root / "s.inp"), self.root)
        with patch.object(
            QFileDialog, "getSaveFileName", return_value=(str(self.root / "result.inp"), "")
        ):
            result = choose(self.owner, self.root / "test.inp", "! HF")
        self.assertEqual(result.text, "! HF")
        self.assertFalse(self.owner.findChildren(InputPreview))

    def test_normal_input_editor_and_generated_name(self):
        from modules.job_submit import build_dialog
        from app.save_preview import bind_target
        from modules.structure_editor.io import render_inp

        draft = render_inp(Structure([Atom("He", 0.0, 0.0, 0.0)]))
        w = self.owner
        self.doc.update(kind="blank", path="")
        editor = build_dialog(w, dict(symbols=["He"], coords=[[0.0, 0.0, 0.0]], save_draft=draft))
        self.addCleanup(editor.close)
        self.assertFalse(editor._verbatim_input)
        self.assertFalse(editor._summary_user_edited)
        self.assertNotIn("* xyz", editor.summary_edit.toPlainText())
        self.assertEqual(editor.nprocs_spin.value(), 12)
        editor.nprocs_spin.setValue(8)
        path = self.root / "generated.inp"
        editor.inputSaved.connect(lambda p: bind_target(w, self.doc, p, generated=True))
        with (
            patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")),
            patch.object(editor, "_persist_job_memory"),
        ):
            editor._on_generate()
        self.assertEqual(self.doc["title"], path.name)
        self.assertIn("nprocs 8", path.read_text())
        self.assertEqual(path.read_text().count("* xyz"), 1)

    def test_repeated_single_frame_xyz_from_later_output_frame(self):
        w = self.owner
        w._frames = [{}, {}, {}]
        w._frame_idx = 2
        path = self.root / "snapshot.xyz"
        with patch("app.save_preview.choose", return_value=SaveChoice(path, "")) as dialog:
            self.assertEqual(save_current(w), path)
            w.canvas.coords = [[4.0, 1.0, 2.0]]
            self.assertEqual(save_current(w), path)
            dialog.assert_called_once()
        self.assertIn("4.000000", path.read_text())
        self.assertEqual(w._current_path, str(self.root / "mol.out"))

    def test_edited_nuclei_do_not_overwrite_unmatched_coordinates(self):
        w = self.owner
        path = self.root / "manual.inp"
        original = "! HF\n* xyz 0 1\nHe 2 3 4\n*\n"
        with patch("app.save_preview.choose", return_value=SaveChoice(path, original, changed=True)):
            self.assertEqual(save_current(w), path)
        with patch("app.save_preview.choose", return_value=None) as pick:
            self.assertIsNone(save_current(w))
            pick.assert_called_once()
            self.assertNotEqual(pick.call_args.args[1], path)
        self.assertEqual(path.read_text(), original)
