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
            d._btn_to_form.click()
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
            self.assertFalse(d.summary_edit.issues)
            self.assertTrue(d._sync_preview_to_form())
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
