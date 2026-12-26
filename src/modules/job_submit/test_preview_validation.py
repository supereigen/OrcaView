"""Round trips and diagnostics for the manual INP editor."""

import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QMessageBox

from core import i18n
from .dialog import build_dialog
from .orca_keywords_help import ORCA_KEYWORDS
from .preview_validation import diagnose


class PreviewChecks(unittest.TestCase):
    def test_all_built_in_examples_and_nested_blocks(self):
        for entry in ORCA_KEYWORDS:
            text = ("! " if entry.placement == "bang" else "") + entry.insert_text
            self.assertEqual(diagnose(text, "7.0"), [], entry.keyword)
        text = (
            "! HF 6-31G(d,p) CPCM(Dichloromethane)\n%pal nprocs 4 end\n"
            '%moinp "path #1/old.gbw"\n$NEW_JOB\n! PBE0 def2-TZVP\n'
            "%pal nprocs_world 8 nprocs_group 2 end\n%maxcore 1200\n"
            '%basis NewGTO Fe "def2-TZVP" end\nNewECP Ag "def2-ECP" end\nend'
        )
        self.assertFalse(diagnose(text, "6.1"))
        self.assertFalse(diagnose("! HF\n% rocis\n NRoots 3\nend", "6.1"))

    def test_scoped_typo_detection(self):
        for text in [
            "! HF BogusName",
            "%bogus abc end",
            "%pal npr 3 end",
            "%pal nprocs 8",
            "%pal nprocs 0 end",
            "%scf MaxIter -3 end",
            "%scf InvalidWord 8 end",
            "%tddft NRoot 5 end",
            "%maxcore 1000foo",
            "foo",
            "%pal nprocs 1 end\n%pal npr 2 end",
        ]:
            problems = diagnose(text, "7.0")
            self.assertTrue(any(not d.warning for d in problems), text)

    def test_dialog_marks_tokens_and_keeps_running_with_version_warning(self):
        app = QApplication.instance() or QApplication([])
        initial = i18n.get_language()
        self.addCleanup(i18n.set_language, initial, persist=False)
        for language in ("zh_CN", "en_US"):
            i18n.set_language(language, persist=False)
            d = build_dialog(None, dict(symbols=["He"], coords=[[0.0, 0.0, 0.0]], charge=0, mult=1))
            self.addCleanup(d.close)
            self.addCleanup(d.deleteLater)
            d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("6.1"))
            d.show()
            app.processEvents()
            original = d.collect_settings()
            text = "! HF def2-SVP\n%pal nprocs 2 end\n%pal\n  npr 16\nend"
            d.summary_edit.setPlainText(text)
            app.processEvents()
            self.assertEqual(d.collect_settings(), original)
            self.assertEqual(d.summary_edit.toPlainText(), text)
            self.assertEqual(d.summary_edit.lines[4][0].token, "npr")
            self.assertIn("nprocs", d.summary_edit.lines[4][0].message)
            self.assertTrue(d.summary_edit.margin.isVisible())
            self.assertEqual(len(d.summary_edit.extraSelections()), 2)
            self.assertTrue(list(d.summary_edit.margin.rows()))
            if language == "en_US":
                self.assertNotRegex(d._sync_badge.toolTip(), r"[\u4e00-\u9fff]")
            corrected = (
                "! PBE0 def2-SVP SmartSCF\n%pal nprocs_world 8 nprocs_group 2 end\n%maxcore 1600"
            )
            d.summary_edit.setPlainText(corrected)
            self.assertTrue(d.summary_edit.issues)
            self.assertTrue(d.summary_edit.issues[0].warning)
            self.assertEqual(d.nprocs_spin.value(), 8)
            self.assertEqual(d.collect_settings()["scf_strategy"], "SmartSCF")
            self.assertIn("SmartSCF", d._method_ver_hint.text())
            self.assertTrue(all(issue.warning for issue in d.summary_edit.issues))
            self.assertEqual(d.summary_edit.toPlainText(), corrected)
            with patch.object(QMessageBox, "warning") as warning:
                self.assertTrue(d._validate_all_jobs(), warning.call_args)
            d.nprocs_spin.setValue(10)
            self.assertIn("nprocs_world 10 nprocs_group 2", d._final_text())
            self.assertIn("SmartSCF", d._final_text())
            d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("7.0"))
            self.assertFalse(d.summary_edit.issues)
            self.assertIn("nprocs_group 2", d._final_text())
            d.close()


    def test_one_diagnosis_per_edit_no_polling_and_direction(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QTextCursor
        from PySide6.QtTest import QTest

        app = QApplication.instance() or QApplication([])
        d = build_dialog(None, dict(symbols=["He"], coords=[[0., 0., 0.]], charge=0, mult=1))
        self.addCleanup(d.close)
        d.show()
        app.processEvents()
        d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("6.1"))
        e = d.summary_edit
        e.setFocus()
        with patch("modules.job_submit.preview_validation.diagnose", wraps=diagnose) as probe:
            e.setPlainText("! PBE0 def2-TZVP SmartSCF\n%pal nprocs 4 end\n# retained")
            self.assertEqual(probe.call_count, 1)
            self.assertTrue(d._btn_to_form.pulse.isActive())
            self.assertEqual(d.nprocs_spin.value(), 4)
            e.moveCursor(QTextCursor.End)
            QTest.keyClicks(e, "aaa")
            QTest.keyClick(e, Qt.Key_Backspace)
            self.assertEqual(probe.call_count, 5)
            d.nprocs_spin.setValue(7)
            self.assertTrue(d._btn_resync.pulse.isActive())
            self.assertFalse(d._btn_to_form.pulse.isActive())
            self.assertIn("nprocs 7", e.toPlainText())
            self.assertIn("# retainedaa", e.toPlainText())
            self.assertTrue(d._validate_all_jobs(check_basis=False))
            for _ in range(80):
                if not d._btn_resync.pulse.isActive():
                    break
                QTest.qWait(20)
            self.assertFalse(d._btn_resync.pulse.isActive())
            self.assertEqual(probe.call_count, 5)
            e.undo()
            self.assertEqual(d.nprocs_spin.value(), 4)
            self.assertEqual(probe.call_count, 6)
            e.selectAll()
            e.insertPlainText("! HF BADTOKEN\n%pal nprocs 3 end")
            self.assertEqual(probe.call_count, 7)
            self.assertEqual(d.nprocs_spin.value(), 4)
            self.assertFalse(d._validate_all_jobs())
            self.assertEqual(probe.call_count, 7)
            self.assertTrue(e.issues)
            e.selectAll()
            e.insertPlainText("! HF")
            self.assertEqual(probe.call_count, 8)
            self.assertFalse(e.issues)
            d.basis_combo.setCurrentText("def2-TZVP")
            d.title_edit.setText("Example")
            self.assertIn("def2-TZVP", e.toPlainText())
            self.assertIn("# Example", e.toPlainText())
            self.assertFalse(d._echo_conflict)
            self.assertEqual(probe.call_count, 8)


    def test_coupling_controls_and_geometry_order(self):
        from PySide6.QtTest import QTest
        from .nmr_options import parse_pairs
        app = QApplication.instance() or QApplication([])
        d = build_dialog(None, dict(symbols=["C","H","H"], coords=[[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]], charge=0, mult=1))
        self.addCleanup(d.close)
        d.show()
        d.summary_edit.setPlainText("! HF def2-SVP NMR\n%maxcore 640")
        app.processEvents()
        options = d.nmr_options
        self.assertTrue(options.check.isVisible())
        self.assertFalse(options.check.isChecked())
        self.assertNotIn("ssall",d._final_text())
        options.check.click()
        self.assertIn("all H { shift, ssall, ist=1 }", d._final_text())
        options.actions["C"].trigger()
        QTest.keyClicks(options.pairs, "1-2, 2-3")
        options.radius.setValue(1.1)
        self.assertIn("1", options.notice.text())
        text = d._final_text()
        self.assertIn("SpinSpinAtomPairs {0 1} {1 2}", text)
        self.assertIn("SpinSpinRThresh 1.1", text)
        self.assertGreater(text.index("%eprnmr"),text.index("* xyz"))
        d.summary_edit.setPlainText(text.replace("{1 2}","{0 2}"))
        self.assertEqual(options.pairs.text(), "1-2, 1-3")
        options.radius.setValue(8.)
        self.assertIn("SpinSpinRThresh 8", d._final_text())
        self.assertEqual(d._final_text().count("%eprnmr"), 1)
        with self.assertRaises(ValueError):
            parse_pairs("1-2", ["C","H"], ["H"])
        with self.assertRaises(ValueError):
            parse_pairs("2-2", ["C","H"], ["C","H"])


    def test_nmr_serial_edit_keeps_post_geometry_directive(self):
        app = QApplication.instance() or QApplication([])
        d = build_dialog(None, dict(symbols=["H", "H"], coords=[[0.,0.,0.],[0.,0.,.74]], charge=0, mult=1))
        self.addCleanup(d.close)
        d.show()
        editor = d.summary_edit
        editor.setPlainText("! HF STO-3G NMR\n%eprnmr\n Nuclei = all H { shift, ssall }\n"
                            " SpinSpinAtomPairs {0 1}\nend\n$new_job\n! HF STO-3G\n# keep")
        self.assertFalse(editor.issues)
        first, second = d._final_text().split("$new_job")
        self.assertEqual(first.count("* xyz"), 1)
        self.assertGreater(first.index("%eprnmr"), first.index("* xyz"))
        self.assertIn("# keep", second)
        original = d.collect_settings()
        editor.setPlainText(editor.toPlainText().replace("{0 1}", "{1 2}"))
        self.assertTrue(editor.issues)
        self.assertEqual(d.collect_settings(), original)
        self.assertFalse(d._validate_all_jobs())
        app.processEvents()
