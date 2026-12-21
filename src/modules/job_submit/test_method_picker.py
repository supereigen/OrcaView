"""Method selection must be reversible and preserve the submitted keyword."""
import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from core import i18n, settings
from . import method_catalog as methods
from . import build_dialog
from .test_job_submit import STRUCT, _get_app
from .builder import build_input, build_bang_line
from .memory import parse_inp_to_jobs
from .basis_advice import input_issues


class MethodTests(unittest.TestCase):
    def test_membership_and_search_are_distinct(self):
        self.assertEqual(set(methods.NAMES), set(methods.TYPES))
        self.assertEqual(len(methods.NAMES),len(set(methods.NAMES)))
        for term, expected in (("M06-2X","M062X"),("r²scan","R2SCAN"),("ωB97X-D4","WB97X-D4"),
                               ("RIJK-MP2","RIJKMP2"),("KPR2SCAN","KPR2SCAN50")):
            self.assertEqual(methods.ranked(term)[0],expected)
        self.assertIn("M06",methods.ranked("Minnesota"))
        self.assertIn("CCSDT",methods.ranked("CCSD"))
        self.assertNotIn("CCSDT",methods.ranked(family="CCSD"))
        self.assertEqual(methods.ranked(category="composite",family="SCAN"),["R2SCAN-3C"])
        self.assertNotIn("GFN-FF",methods.ranked(family="GFN-xTB"))
        self.assertEqual(set(methods.ranked("DLPNO","multi","pert","NEVPT2")),{"DLPNO-NEVPT2"})
        self.assertEqual(methods.TYPES["Skala"],"meta-GGA")
        self.assertNotIn("EOM-CCSD",methods.ranked())
        self.assertIn("EOM-CCSD",methods.ranked(excited=True))

    def test_dropdown_filters_and_version_warnings_keep_method_details(self):
        from PySide6.QtWidgets import QComboBox, QLineEdit
        app = _get_app()
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        self.enterContext(patch.object(settings, "set"))
        i18n.set_language("zh_CN", persist=False)
        d = build_dialog(None, dict(STRUCT, orca_version="6.1"))
        self.addCleanup(d.close)
        d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("6.1"))
        self.assertFalse(d._help_button.text())
        self.assertFalse(d._help_button.icon().isNull())
        self.assertTrue(d._method_adv_panel.isAncestorOf(d.method_engine))
        self.assertIn("快速几何优化", d.method_template_combo.itemText(1))
        self.assertNotIn("推荐", d.method_template_combo.itemText(1))
        d.method_combo.showPopup()
        panel = d.method_combo.panel
        self.assertEqual(len(panel.findChildren(QLineEdit)), 1)
        self.assertTrue(all(isinstance(x, QComboBox) and not x.isEditable() for x in panel.filters.values()))
        panel.select_category("post")
        def rows():
            return [panel.results.topLevelItem(i) for i in range(panel.results.topLevelItemCount())]
        self.assertFalse(any("草稿" in x.text(1)+x.text(2) for x in rows()))
        before = d.summary_edit.toPlainText()
        item = next(x for x in rows() if x.data(0, Qt.UserRole) == "RIJKMP2")
        self.assertIn("微扰", item.text(1))
        self.assertIn("7.0", item.text(2))
        self.assertNotEqual(item.foreground(0), item.foreground(2))
        self.assertFalse(item.flags() & Qt.ItemIsSelectable)
        panel.commit(item)
        self.assertEqual(d.summary_edit.toPlainText(), before)
        combo = panel.filters["type"]
        combo.setCurrentIndex(combo.findData("pert"))
        combo.activated.emit(combo.currentIndex())
        self.assertTrue(all(methods.TYPES[x.data(0, Qt.UserRole)] == "pert" for x in rows()))
        i18n.set_language("en_US",persist=False)
        app.processEvents()
        self.assertEqual(panel.selection["type"], "pert")
        self.assertNotRegex(d._method_ver_hint.text(), "[一-鿿]")
        self.assertEqual(d.summary_edit.toPlainText(), before)
        panel.hide()

    def test_input_keywords_and_round_trip(self):
        for method,params in [("B3LYP/G",dict(libxc=True)), ("RI-RPA",dict(reference_method="PBE0")),
            ("CASSCF",dict(active_electrons=4,active_orbitals=5)),
            ("STEOM-CCSD",dict(nroots=6,task="tddft")), ("WB97M(2)",{})]:
            cfg=dict(method=method,charge=0,mult=1,basis="def2-SVP")
            cfg.update(params)
            text=build_input(cfg,STRUCT)
            parsed=parse_inp_to_jobs(text)[0]
            self.assertEqual(parsed["method"],method)
            for k,v in params.items():
                self.assertEqual(parsed[k],v)
            if method=="RI-RPA":
                self.assertIn("DFTRPAC true",text)
                self.assertIn("def2-SVP/C",text)
                self.assertNotIn(" RPAC ",text)
            if method=="WB97M(2)":
                self.assertEqual(text.count("NewStep"),2)
                self.assertIn("ReadMOs(1)",text)
                self.assertIn("NoIter CalcGuessEnergy",text)
            if method in methods.EXCITED:
                self.assertNotIn("%tddft",text)
        self.assertEqual(build_bang_line(dict(method="DSD-BLYP",extra_keywords="D3BJ")).count("D3BJ"),1)
        self.assertEqual(build_bang_line(dict(method="KPR2SCAN")),"! KPR2SCAN50")
        for key in ("KPR2SCAN50","DSD-BLYP","B2PLYP","WB2PLYP"):
            self.assertEqual(build_bang_line(dict(method=key,basis="def2-SVP")).count("def2-SVP/C"),1)
        self.assertEqual(build_bang_line(dict(method="RIJK-MP2")),"! RIJKMP2")
        self.assertIn("def2-TZVP/C",build_bang_line(dict(method="RI-MP2",basis="def2-TZVP")))
        self.assertNotIn("def2",build_bang_line(dict(method="ZINDO/S",basis="def2-SVP")))
        self.assertTrue(input_issues("! PM6\n* xyz 0 1\nHe 0 0 0\n*","7.0"))
        self.assertTrue(input_issues("! CASSCF def2-SVP\n* xyz 0 1\nHe 0 0 0\n*","7.0"))

    def test_popup_preview_filters_keyboard_and_draft(self):
        _get_app()
        saved=i18n.get_language()
        self.addCleanup(i18n.set_language,saved,persist=False)
        self.enterContext(patch.object(settings,"set"))
        d=build_dialog(None,dict(STRUCT))
        self.addCleanup(d.close)
        combo=d.method_combo
        before=d.summary_edit.toPlainText()
        QTest.keyClicks(combo,"m")
        panel=combo.panel
        self.assertEqual(panel.query.text(),"m")
        panel.query.setText("r²SCAN")
        panel.select_category("composite")
        panel.set_filter("family","SCAN")
        i18n.set_language("en_US",persist=False)
        self.assertEqual(panel.query.text(),"r²SCAN")
        self.assertEqual(panel.selection["family"],"SCAN")
        self.assertEqual(panel.results.topLevelItemCount(),1)
        self.assertEqual(before,d.summary_edit.toPlainText())
        panel.clear_filters()
        self.assertEqual(panel.query.text(),"r²SCAN")
        panel.query.setText("M06-2X")
        QTest.keyClick(panel.query, Qt.Key_Escape)
        self.assertEqual(before,d.summary_edit.toPlainText())
        combo.showPopup()
        self.assertFalse(panel.query.text())
        panel.query.setText("CASSCF")
        QTest.keyClick(panel.query,Qt.Key_Return)
        self.assertIn("%casscf",d.summary_edit.toPlainText())
        d.method_options.electrons.setValue(4)
        d.method_options.orbitals.setValue(4)
        self.assertIn("nel 4",d.summary_edit.toPlainText())
        combo.commit("PM6")
        self.assertNotIn("! PM6",d._final_text())
        self.assertTrue(d._validate_all_jobs(check_basis=False))
        with patch.object(QMessageBox,"warning") as warn:
            self.assertFalse(d._validate_all_jobs())
            warn.assert_called_once()
        combo.commit("Skala")
        if d.current_orca_version().startswith("6"):
            self.assertEqual(combo.currentData(),"Skala")
            with patch.object(QMessageBox,"warning"):
                self.assertFalse(d._validate_all_jobs())
        combo.commit("WB97M(2)")
        self.assertIn("ReadMOs(1);", d._final_text())
        self.assertEqual(d.task_combo.currentData(),"sp")
        combo.commit("PBE0")
        d.method_engine.setCurrentIndex(1)
        self.assertIn("LibXC(PBE0)", d._final_text())
        self.assertTrue(d.export_memory_state()["jobs"][0]["libxc"])
