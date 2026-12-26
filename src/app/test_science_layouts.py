"""Native and offscreen layout checks using real widget metrics and scientific records."""

from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from PySide6.QtCore import Qt, QPoint
from PySide6.QtWidgets import QApplication, QLabel, QComboBox, QAbstractButton, QWidget
from core import i18n, settings
from modules.spectrum_viewer import build_specs
from modules.spectrum_viewer.window import SpectrumWindow
from modules.surface_viewer import SurfaceControlWidget
from modules.vibration_viewer.thermo_dialog import ThermoDialog
from modules.vibration_viewer.thermo import recompute_reference
from modules.thermochemistry import build_widget as thermochemistry
from modules.job_submit import build_dialog
from modules.md_viewer import MDViewerWidget
from modules.em_properties import EMPropertiesWidget
from modules.job_scheduler import JobSchedulerDialog
from modules.vibration_viewer.panel import VibrationPanel
from modules.vibration_viewer.model import build_modes
from modules.charge_analysis import build_widget as charge_panel
from modules.structure_viewer.panel import StructurePanel
from modules.orbital_viewer.viewer import OrbitalPanel
from modules.molecule_info import build_widget as info_panel
from modules.symmetry_analyzer import detect_point_group
from display.ui_kit import FormGrid
from parsing.orca_out import parse_orca_out
from app.setup_wizard import SetupWizard

DATA = Path(__file__).resolve().parents[2] / "tests/data"


def panel_left(widget, root):
    return widget.mapTo(root, QPoint()).x()


def untranslated(root):
    import re

    extra = []
    for child in [root, *root.findChildren(QWidget)]:
        if not child.isVisible():
            continue
        parts = [child.toolTip(), child.accessibleName()]
        if isinstance(child, (QLabel, QAbstractButton)):
            parts.append(child.text())
        if isinstance(child, QComboBox):
            parts.extend(child.itemText(i) for i in range(child.count()))
            parts.extend(child.itemData(i, Qt.ToolTipRole) for i in range(child.count()))
        extra.extend(
            p
            for p in parts
            if isinstance(p, str) and p != "简体中文" and re.search(r"[\u4e00-\u9fff]", p)
        )
    return extra


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root)))
        self.enterContext(patch.object(settings, "_PATH", None))
        settings.update({"auto_molden": "", "confirm_unsaved_on_close": False})
        i18n.set_language("zh_CN", persist=False)
        self.water = parse_orca_out(DATA / "water_raman.out")
        self.water["uvvis"] = parse_orca_out(DATA / "water_tddft.out")["uvvis"]
        self.structure = dict(
            symbols=[a["symbol"] for a in self.water["geometry"]],
            coords=[[a[k] for k in "xyz"] for a in self.water["geometry"]],
            charge=0,
            mult=1,
            orca_version="6.1",
        )

    def show(self, w, width=402, height=600):
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        w.resize(width, height)
        w.show()
        for _ in range(3):
            self.app.processEvents()
        return w

    def test_nuclear_spin_and_occupation_round_trip(self):
        from core.orca_coordinates import inline

        text = "! HF STO-3G Bohrs\n* xyz 0 2\nH(1) 0 0 0 M=2.014\nH:(2) 0 0 2\n*"
        w = self.show(
            build_dialog(
                None, dict(symbols=["H", "H"], coords=[[0, 0, 0], [0, 0, 1]], restored_input=text)
            ),
            1040,
        )
        self.assertTrue(w._validate_charge_mult())
        self.assertEqual(w.structure["xyz_labels"], ["H(1)", "H:(2)"])
        w.nprocs_spin.setValue(3)
        self.assertIn("H:(2)", w._final_text())
        w._btn_resync.click()
        rebuilt = inline(w._final_text())
        self.assertTrue(rebuilt[1].ghost)
        self.assertAlmostEqual(rebuilt[1].xyz[2], 1.058354421806, places=8)
        self.assertEqual(rebuilt[0].mass, 2.014)

    def test_input_layout_and_dynamic_warnings(self):
        d = self.show(build_dialog(None, self.structure), 1060, 670)
        d.chk_adv_task.setChecked(True)
        d.orca_version_combo.setCurrentIndex(d.orca_version_combo.findData("6.1"))
        for lang in ("en_US", "zh_CN", "en_US"):
            i18n.set_language(lang, persist=False)
            for tab in ("task", "method", "solvent", "resources", "chain"):
                d._tabs.set_current(tab, emit=True)
                self.app.processEvents()
                for form in d.findChildren(FormGrid):
                    for label in form.findChildren(QLabel):
                        if (
                            label.property("formCaption")
                            and not label.wordWrap()
                            and not label.isHidden()
                        ):
                            self.assertLessEqual(
                                label.fontMetrics().horizontalAdvance(label.text()),
                                label.width() + 1,
                                label.text(),
                            )
            self.assertTrue(d.job_selector.toolTip())
            d.summary_edit.setPlainText("! HF def2-SVP SmartSCF\n%pal nprocs 2 end")
            self.assertTrue(d._sync_preview_to_form())
            self.assertIn("7.0", d._method_ver_hint.text())
            self.assertIn("6.1", d._method_ver_hint.text())

    def test_spectrum_and_esp_columns(self):
        w = self.show(SpectrumWindow(build_specs(self.water), start="UV-Vis"), 1200, 630)
        s = self.show(SurfaceControlWidget(), 430, 614)
        s.combo_kind.setCurrentIndex(s.combo_kind.findData("esp"))
        for lang in ("zh_CN", "en_US", "zh_CN"):
            i18n.set_language(lang, persist=False)
            self.app.processEvents()
            cols = [
                panel_left(x, s)
                for x in (
                    s.combo_style,
                    s.combo_cmap,
                    s.fields.unit,
                    s.fields.level_row.layout().itemAt(1).widget(),
                )
            ]
            self.assertLessEqual(max(cols) - min(cols), 1, cols)
            for width in (1200, 584):
                w.resize(width, 650)
                for name in ("UV-Vis", "IR", "Raman"):
                    w.combo.setCurrentIndex(w.combo.findData(name, Qt.UserRole + 1))
                    for _ in range(3):
                        self.app.processEvents()
                    label, box = (
                        (w.lab_ir_mode, w.ir_mode) if name == "IR" else (w.shape_label, w.shape)
                    )
                    self.assertEqual(panel_left(w.spectrum_label, w), panel_left(label, w))
                    self.assertEqual(panel_left(w.combo, w), panel_left(box, w))

    def test_spectrum_wrap_and_manual_table_width(self):
        w = self.show(SpectrumWindow(build_specs(self.water), start="IR"), 1200, 650)
        for lang in ("en_US", "zh_CN"):
            i18n.set_language(lang, persist=False)
            for name in ("IR", "UV-Vis", "Raman"):
                w.combo.setCurrentIndex(w.combo.findData(name, Qt.UserRole + 1))
                for width in (584, 1200):
                    w.resize(width, 650)
                    for _ in range(4):
                        self.app.processEvents()
                    if name == "IR" and width == 1200:
                        self.assertTrue(w.peak_table.horizontalHeader().sectionsClickable())
                        self.assertFalse(w.peak_table.horizontalScrollBar().isVisible())
                    if w.display_axis.isVisible() and w.display_axis.y() > w.shape.y():
                        self.assertEqual(panel_left(w.display_axis, w), panel_left(w.combo, w))
                    visible = [
                        widget for group in w._profile_fields for widget in group
                        if widget.isVisible()
                    ]
                    for i, widget in enumerate(visible):
                        self.assertLessEqual(widget.geometry().right(), w.width())
                        for other in visible[i + 1:]:
                            self.assertFalse(widget.geometry().intersects(other.geometry()))

        w.split.moveSplitter(790, 1)
        self.app.processEvents()
        manual = w.split.sizes()[1]
        for name in ("IR", "Raman"):
            w.combo.setCurrentIndex(w.combo.findData(name, Qt.UserRole + 1))
            self.app.processEvents()
        self.assertEqual(w.split.sizes()[1], manual)

    def test_peak_remeasure_during_spectrum_change(self):
        w = self.show(SpectrumWindow(build_specs(self.water), start="UV-Vis"), 880, 650)
        peaks = w.peak_list
        table = w.peak_table
        set_width = peaks.setMinimumWidth

        def measure(width):
            # Reproduce native layout querying the previous spectrum while
            # Qt updates the visibility of the IR assignment controls.
            table.values.cache.clear()
            if table.rowCount():
                table.item(table.rowCount() - 1, table.columnCount() - 1)
            set_width(width)

        with patch.object(peaks, "setMinimumWidth", side_effect=measure):
            for key in ("IR", "UV-Vis", "Raman", "IR"):
                w.combo.setCurrentIndex(w.combo.findData(key, Qt.UserRole + 1))
                self.app.processEvents()
                self.assertEqual(table.rowCount(), len(w.specs[key]["peaks"]))
                self.assertEqual(table.columnCount(), 4 if key == "IR" else 3)

    def test_nmr_nucleus_and_profile_fit_the_styled_combo(self):
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox

        rows = [
            dict(index=0, element="H", isotropic=26.1),
            dict(index=1, element="C", isotope=13, isotropic=90.2),
        ]
        w = self.show(SpectrumWindow(build_specs(dict(nmr=rows)), start="NMR"), 584, 630)
        # Include the drop-down padding used in the installed application.
        w.setStyleSheet("QComboBox { padding: 4px 26px 4px 10px; }"
                        "QComboBox::drop-down { width: 24px; }")
        for lang in ("en_US", "zh_CN", "en_US"):
            i18n.set_language(lang, persist=False)
            self.app.processEvents()
            for nucleus in ("¹H", "¹³C"):
                w.combo.setCurrentIndex(w.combo.findText(nucleus + " NMR"))
                self.app.processEvents()
                self.assertEqual(w.combo.currentText(), nucleus + " NMR")
                for box in (w.combo, w.shape, w.nmr_mode):
                    opt = QStyleOptionComboBox()
                    box.initStyleOption(opt)
                    field = box.style().subControlRect(
                        QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, box
                    )
                    self.assertGreaterEqual(
                        field.width(), box.fontMetrics().horizontalAdvance(box.currentText()) + 4
                    )
            if lang == "en_US":
                self.assertFalse(untranslated(w.combo))

    def test_spectra_tables_keep_the_last_column_accessible(self):
        from app.analysis_mixin import AnalysisMixin

        owner = AnalysisMixin()
        bundle = owner._create_spectra_bundle(self.water)
        owner.uv_table = uv = bundle["uv_table"]
        owner.raman_table = raman = bundle["raman_table"]
        legacy = parse_orca_out(DATA / "orca_5.0.4_sp.out")
        owner._populate_uv_table(legacy["uvvis"], legacy["ecd"])
        owner._populate_raman_table(self.water["raman"])
        panel = self.show(bundle["body"], 402, 380)
        self.assertEqual(uv.item(0, 5).toolTip(), legacy["uvvis"][0]["dominant"])
        self.assertEqual(float(uv.item(0, 3).toolTip()), legacy["uvvis"][0]["fosc"])
        for lang in ("en_US", "zh_CN", "en_US"):
            i18n.set_language(lang, persist=False)
            for table in (uv, raman):
                bundle["tabs"].setCurrentWidget(bundle["spectrum_pages"]["uvvis" if table is uv else "raman"])
                for width in (402, 268, 850):
                    panel.resize(width, 380)
                    for _ in range(3):
                        self.app.processEvents()
                    head = table.horizontalHeader()
                    bar = table.horizontalScrollBar()
                    for col in range(table.columnCount()):
                        self.assertGreaterEqual(table.columnWidth(col), head.sectionSizeHint(col))
                    if head.length() > table.viewport().width():
                        self.assertTrue(bar.isVisible())
                        bar.setValue(bar.maximum())
                        self.app.processEvents()
                        last = table.columnCount() - 1
                        right = table.columnViewportPosition(last) + table.columnWidth(last)
                        self.assertLessEqual(right, table.viewport().width() + 1)
                    else:
                        self.assertFalse(bar.isVisible())
                        self.assertEqual(head.length(), table.viewport().width())
                if lang == "en_US":
                    self.assertFalse(untranslated(table))
                    self.assertNotIn("振动", bundle["tabs"].tabText(0))
        owner._populate_uv_table([dict(legacy["uvvis"][0], dominant="")], [])
        self.assertTrue(uv.isColumnHidden(4))
        self.assertTrue(uv.isColumnHidden(5))

    def test_thermochemical_models_and_visible_controls(self):
        ref = self.water["thermochemistry"][-1]
        w = self.show(thermochemistry(self.water, recompute=recompute_reference))
        self.assertTrue(w.chk_qrrho.isChecked())
        self.assertFalse(w.chk_qrrho.isEnabled())
        w.spin_temp.setValue(350.0)
        g = recompute_reference(self.water, ref, 350.0, 100.0)["g"]
        self.assertTrue(any(f"{g:.8f} Eh" in row for row in w._rows_cache))
        self.assertTrue(any(f"{ref['gibbs_eh']:.8f} Eh" in row for row in w._rows_cache))
        self.assertAlmostEqual(
            recompute_reference(self.water, ref, 298.15, 100.0)["g"], ref["gibbs_eh"], places=6
        )
        d = self.show(ThermoDialog(), 940, 600)
        d.set_context(
            self.structure["symbols"],
            self.structure["coords"],
            self.water["frequencies"],
            electronic_energy_eh=self.water["final_energy"],
            symmetry_number=2,
            reference=ref,
        )
        self.assertAlmostEqual(d.result().totals["G"], ref["gibbs_eh"], places=6)
        for lang in ("en_US", "zh_CN"):
            i18n.set_language(lang, persist=False)
            self.app.processEvents()
            xs = [panel_left(a, d) for a in (d.spin_freq, d.spin_t, d.spin_imag, d.spin_sigma)]
            self.assertLessEqual(max(xs) - min(xs), 1, xs)
            self.assertLess(d.minimumSizeHint().height(), 600)
            self.assertTrue(d.rect().contains(d.btn_close.mapTo(d, d.btn_close.rect().center())))
            self.assertTrue(d.rect().contains(d.btn_export.mapTo(d, d.btn_export.rect().center())))

    def test_english_sidebar_text_and_hints(self):
        i18n.set_language("en_US", persist=False)
        charge = self.show(charge_panel(self.water))
        orbital = self.show(OrbitalPanel(str(next(DATA.rglob("water.molden")))))
        surfaces = self.show(SurfaceControlWidget(), 430, 610)
        surfaces.combo_kind.setCurrentIndex(surfaces.combo_kind.findData("esp"))
        structure = self.show(StructurePanel())
        structure._toggle_advanced()
        vib = self.show(VibrationPanel())
        vib.set_modes(build_modes(self.water))
        queue = self.show(JobSchedulerDialog(shared=False), 840, 570)
        md = self.show(MDViewerWidget(parse_orca_out(DATA / "orca611/water_md.out")))
        em = self.show(EMPropertiesWidget(self.water))
        info = self.show(info_panel())
        for item in (orbital, charge, surfaces, structure, vib, md, queue, em, info):
            self.app.processEvents()
            with self.subTest(item=type(item).__name__):
                self.assertFalse(untranslated(item))
                if item not in (surfaces, queue):
                    self.assertLessEqual(item.minimumSizeHint().width(), 402)
        for label, field in [
            (charge._lbl_range, charge.spin_vmin),
            *zip(
                orbital._style_labels,
                (orbital.combo_preset, orbital.combo_isosurface, orbital.combo_skeleton, orbital.spin),
            ),
        ]:
            self.assertLessEqual(
                abs(
                    label.mapToGlobal(label.rect().center()).y()
                    - field.mapToGlobal(field.rect().center()).y()
                ),
                1,
            )
        self.assertGreater(
            md.btn_play.width(), md.btn_play.fontMetrics().horizontalAdvance(md.btn_play.text()) + 7
        )

    def test_installation_language_without_installing(self):
        w = SetupWizard()
        w._probed_once = True
        self.show(w, 850, 610)
        w.language.setCurrentIndex(w.language.findData("en_US"))
        for i in range(5):
            w._go_to(i)
            self.app.processEvents()
            with self.subTest(page=i):
                self.assertFalse(untranslated(w))
        self.assertIn("open-source", w.txt_legal.toPlainText())
        w._go_to(0)
        w.language.setCurrentIndex(0)
        self.assertIn("安装", w.windowTitle())

    def test_high_orders_are_permutation_invariant(self):
        rng = np.random.default_rng(1549)
        for n in (6, 12, 13, 14, 18, 24):
            theta = np.arange(n) * 2 * np.pi / n
            ring = np.c_[np.cos(theta), np.sin(theta), np.zeros(n)]
            rot = np.linalg.qr(rng.normal(size=(3, 3)))[0]
            points = ring[rng.permutation(n)] @ rot + np.array([1.1, -0.5, 4.0])
            result = detect_point_group(["C"] * n, points, 0.001)
            self.assertEqual(result.point_group, f"D{n}h")

    def test_sparse_md_click_only_with_exact_step(self):
        md = dict(
            md_steps=[dict(step=i, time_fs=i * 0.5, e_tot_eh=-1.0 - i * 0.01) for i in range(21)],
            frames=[{"comment": "MD Step 0"}, {"comment": "MD Step 10"}, {"comment": "MD Step 20"}],
        )
        w = self.show(MDViewerWidget(md))
        selected = []
        w.frame_selected.connect(selected.append)
        w._on_plot_clicked(1)
        self.assertEqual(selected, [])
        w._on_plot_clicked(10)
        self.assertEqual(selected, [1])
        w._on_plot_clicked(20)
        self.assertEqual(selected, [1, 2])
