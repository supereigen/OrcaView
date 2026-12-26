# -*- coding: utf-8 -*-
"""job_submit 自带测试：构建 / 校验 / 生成 .inp 文本。

运行（本项目沙箱用 DSH 基础 Python + .venv 站点包）：
    $env:PYTHONPATH = "F:\\OrcaView" + ";" + "F:\\OrcaView\\.venv\\Lib\\site-packages"
    $env:QT_QPA_PLATFORM = "offscreen"
    & "C:\\Users\\Hey my young Pro\\.dsh\\dsh-runtimes\\dsh-primary-runtime\\dependencies\\python\\python.exe" -m unittest modules.job_submit.test_job_submit -v
"""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication, QDialog

from modules.job_submit import build_dialog
from modules.job_submit.builder import (
    build_bang_line, build_input, build_summary, n_electrons, parity_ok,
    parse_route_defaults,
)

# 水：O(8) + 2H(1) = 10 电子
STRUCT = {
    "symbols": ["O", "H", "H"],
    "coords": np.array([
        [0.000000, 0.000000, 0.000000],
        [0.000000, 0.000000, 0.958400],
        [0.000000, 0.958400, -0.240000],
    ]),
    "charge": 0,
    "mult": 1,
}

_app = None


def _get_app() -> QApplication:
    global _app
    if _app is None:
        _app = QApplication.instance() or QApplication([])
    return _app


def _base_settings(**kw) -> dict:
    s = {
        "title": "", "method": "B3LYP", "basis": "def2-SVP",
        "task": "sp", "task_keyword": "", "nroots": 1, "scan": None,
        "nprocs": 0, "maxcore": 4096, "charge": 0, "mult": 1,
        "aux_basis": "", "custom_basis": [], "coord_mode": "xyz",
        "symmetry": "", "scf": "none", "scf_custom": {}, "opt": "none",
        "opt_custom": {}, "recalc_hess": None, "def2j": False, "grid": "",
        "solvent_model": "", "solvent": "", "constraints": [],
    }
    s.update(kw)
    return s


class ElectronParityTests(unittest.TestCase):
    def test_n_electrons(self):
        self.assertEqual(n_electrons(["O", "H", "H"], 0), 10)
        self.assertEqual(n_electrons(["C", "H", "H", "H", "H"], 0), 10)
        self.assertEqual(n_electrons(["O", "H", "H"], 1), 9)

    def test_parity_valid(self):
        # 10 电子（偶）→ 多重度必须为奇
        self.assertTrue(parity_ok(["O", "H", "H"], 0, 1))
        self.assertTrue(parity_ok(["O", "H", "H"], 0, 3))

    def test_parity_invalid(self):
        # 偶电子 + 偶多重度 = 非法
        self.assertFalse(parity_ok(["O", "H", "H"], 0, 2))
        # 9 电子（奇）→ 多重度必须为偶；奇多重度非法
        self.assertTrue(parity_ok(["O", "H", "H"], 1, 2))
        self.assertFalse(parity_ok(["O", "H", "H"], 1, 1))

    def test_parity_mult_below_one(self):
        self.assertFalse(parity_ok(["O", "H", "H"], 0, 0))


class BuilderTests(unittest.TestCase):
    def test_simple_inp(self):
        text = build_input(_base_settings(), STRUCT)
        self.assertIn("! B3LYP def2-SVP", text)
        self.assertIn("* xyz 0 1", text)
        # 几何块以独立 `*` 收尾
        self.assertIn("\n*\n", text)
        self.assertIn("O", text)

    def test_summary_excludes_geometry(self):
        summ = build_summary(_base_settings())
        self.assertIn("! B3LYP def2-SVP", summ)
        self.assertNotIn("* xyz", summ)

    def test_composite_method_hides_basis(self):
        line = build_bang_line(_base_settings(method="GFN2-xTB",
                                              basis="def2-SVP"))
        self.assertIn("GFN2-xTB", line)
        self.assertNotIn("def2-SVP", line)

    def test_opt_freq_task_keyword(self):
        text = build_input(_base_settings(task="optfreq", task_keyword="Opt Freq"),
                           STRUCT)
        self.assertIn("! B3LYP def2-SVP Opt Freq", text)

    def test_constraints_geom_block(self):
        text = build_input(_base_settings(constraints=["{ C 0 C }"]), STRUCT)
        self.assertIn("%geom", text)
        self.assertIn("{ C 0 C }", text)
        self.assertIn("end", text)

    def test_tddft_solvent_symmetry(self):
        text = build_input(_base_settings(
            task="tddft", task_keyword="TD-DFT", nroots=10,
            solvent_model="CPCM", solvent="Water", symmetry="UseSym"), STRUCT)
        self.assertIn("! B3LYP def2-SVP CPCM(Water) UseSym", text)
        self.assertNotIn("TD-DFT", text)
        self.assertIn("%tddft", text)
        self.assertIn("TDA false", text)
        self.assertIn("NRoots 10", text)

    def test_dispersion_keyword_preserves_named_functionals(self):
        self.assertEqual(build_bang_line(_base_settings(method="PBE0-D4")),
                         "! PBE0 def2-SVP D4")
        self.assertEqual(build_bang_line(_base_settings(method="PBE0", dispersion="D4")),
                         "! PBE0 def2-SVP D4")
        self.assertEqual(build_bang_line(_base_settings(method="WB97X-D4")),
                         "! WB97X-D4 def2-SVP")

    def test_scan_and_custom_scf(self):
        text = build_input(_base_settings(
            task="scan", task_keyword="Scan",
            scan={"kind": "D", "atoms": [0, 1, 2, 3], "start": 0.0,
                  "end": 360.0, "steps": 36},
            scf="custom",
            scf_custom={"etol": 1e-8, "rtol": 1e-9, "diis": 1e-9,
                        "maxdisk": 20000, "extra": 0.0}), STRUCT)
        self.assertIn("%geom", text)
        self.assertIn("Scan", text)
        self.assertIn("D 0 1 2 3 = 0.0, 360.0, 36", text)
        self.assertIn("%scf", text)
        self.assertIn("TolE 1e-08", text)
        self.assertIn("TolRMSP 1e-09", text)
        self.assertIn("TolG 1e-09", text)
        self.assertNotIn("TolD ", text)
        self.assertNotIn("TolT ", text)
        self.assertNotIn("MaxDisk", text)

    def test_int_coords(self):
        text = build_input(_base_settings(coord_mode="int"), STRUCT)
        self.assertIn("* int 0 1", text)
        self.assertNotIn("* xyz", text)

    def test_zmatrix_indices_angle_and_dihedral_roundtrip(self):
        from modules.job_submit.builder import zmatrix_lines

        # 1) 水分子：验证原子 3 参考索引互异且 H-O-H 键角为 ~104.06°（非错顶点 38°）
        w_lines = zmatrix_lines(STRUCT["symbols"], STRUCT["coords"])
        toks2 = w_lines[2].split()
        na, nb, nc = int(toks2[1]), int(toks2[2]), int(toks2[3])
        self.assertEqual((na, nb, nc), (1, 2, 0))
        self.assertNotEqual(na, nb)
        self.assertAlmostEqual(float(toks2[5]), 104.060, delta=0.05)

        # 2) 4 原子链 H-C-C-H：验证全部参考索引互异，且 cis=0° / trans=±180°
        cis = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [1.5, 1.0, 0.0]])
        c_lines = zmatrix_lines(["H", "C", "C", "H"], cis)
        t3 = c_lines[3].split()
        refs = (int(t3[1]), int(t3[2]), int(t3[3]))
        self.assertEqual(refs, (3, 2, 1))
        self.assertAlmostEqual(float(t3[4]), 1.0, delta=1e-4)
        self.assertAlmostEqual(float(t3[5]), 90.0, delta=1e-4)
        self.assertAlmostEqual(abs(float(t3[6])), 0.0, delta=1e-4)

        trans = np.array([[0.0, 1.0, 0.0], [0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [1.5, -1.0, 0.0]])
        tr_lines = zmatrix_lines(["H", "C", "C", "H"], trans)
        self.assertAlmostEqual(abs(float(tr_lines[3].split()[6])), 180.0, delta=1e-4)

    def test_composite_skips_def2j_and_per_atom_basis_goes_inline(self):
        # 复合方法不追加 RIJCOSX def2/J 与辅助基组
        line = build_bang_line(_base_settings(
            method="r2SCAN-3c", basis="def2-TZVP", def2j=True, aux_basis="def2/J"
        ))
        self.assertNotIn("RIJCOSX", line)
        self.assertNotIn("def2/J", line)

        # def2j=True 且 aux_basis="def2/J" 不重复写 def2/J
        line2 = build_bang_line(_base_settings(def2j=True, aux_basis="def2/J"))
        self.assertEqual(line2.count("def2/J"), 1)

        # 按原子序号自定义基组应内联到几何块对应原子行，而非写非法数字索引进 %basis
        text = build_input(_base_settings(custom_basis=[
            {"element": "O", "atom_index": 0, "basis": "def2-TZVP", "ecp": "SDD"},
            {"element": "H", "basis": "def2-SVP", "ecp": ""},
        ]), STRUCT)
        self.assertIn('NewGTO H "def2-SVP" end', text)
        self.assertNotIn('NewGTO 1 ', text)
        self.assertIn('NewGTO "def2-TZVP" end NewECP "SDD" end', text)

        # 路由解析跳过 OptTS / UKS / CPCM(Water) / PAL8
        r = parse_route_defaults("B3LYP OptTS UKS def2-SVP CPCM(Water) PAL8")
        self.assertEqual(r, {"method": "B3LYP", "basis": "def2-SVP"})


class DialogTests(unittest.TestCase):
    def test_two_way_preview_and_advanced_visibility(self):
        from PySide6.QtCore import QPoint
        app = _get_app()
        d = build_dialog(None, dict(STRUCT))
        self.addCleanup(d.close)
        d.resize(1080,680)
        d._tabs.set_current("method", emit=True)
        d.show()
        app.processEvents()
        viewport = d._stack.widget(1).viewport()
        box = d.chk_adv_method
        self.assertLessEqual(box.mapTo(viewport, QPoint()).y()+box.height(), viewport.height())
        raw = "! PBE0 def2-TZVP Opt Freq\n%pal nprocs 12 end\n%maxcore 3000\n# keep this"
        d.summary_edit.setPlainText(raw)
        self.assertFalse(d._btn_to_form.isEnabled())
        self.assertEqual(d.nprocs_spin.value(),12)
        self.assertEqual(d.maxcore_spin.value(),3000)
        self.assertEqual(d.collect_settings()["method"],"PBE0")
        self.assertEqual(d.collect_settings()["basis"],"def2-TZVP")
        self.assertEqual(d.summary_edit.toPlainText(),raw)
        d.nprocs_spin.setValue(6)
        self.assertIn("nprocs 6",d.summary_edit.toPlainText())
        self.assertIn("# keep this",d._final_text())
        self.assertEqual(d._final_text().count("* xyz"),1)
        d._btn_resync.click()
        self.assertTrue(d._summary_user_edited)
        d.maxcore_spin.setValue(4096)
        self.assertIn("4096",d.summary_edit.toPlainText())
        self.assertIn("# keep this",d._final_text())

    def test_preview_import_is_atomic_and_retains_serial_geometry(self):
        _get_app()
        d = build_dialog(None, dict(STRUCT))
        self.addCleanup(d.close)
        before = d.collect_settings()
        bad = "! HF\n%pal nprocs -3 end\n"
        d.summary_edit.setPlainText(bad)
        self.assertFalse(d._sync_preview_to_form())
        self.assertEqual(d.collect_settings(),before)
        self.assertEqual(d.summary_edit.toPlainText(),bad)
        raw = ("! B3LYP def2-SVP\n* xyz -1 2\nO 0 0 0\nH 0 0 1\nH 0 1 0\n*\n"
               "$new_job\n! PBE0 def2-TZVP\n%maxcore 3200\n# retained")
        d.summary_edit.setPlainText(raw)
        self.assertTrue(d._sync_preview_to_form())
        self.assertEqual(d.job_selector.count(),2)
        self.assertEqual(d.charge_spin.value(),-1)
        d.job_selector.setCurrentIndex(1)
        self.assertEqual(d.maxcore_spin.value(),3200)
        d.maxcore_spin.setValue(3800)
        saved = d._final_text()
        self.assertIn("# retained",saved)
        self.assertIn("3800",saved)
        self.assertEqual(saved.count("* xyz"),1)
        self.assertIn("H 0 1 0",saved)

    def test_restored_resource_patch_is_local(self):
        _get_app()
        head = "! B3LYP def2-SVP Opt NumFreq\n%scf\n  TolE 1e-9\n  TolRMSP 1e-8\nend\n"
        geom = "* xyz 0 1\nO 0 0 0\nH 0 0 1\nH 0 1 0\n*\n"
        two = "! HF STO-3G\n" + geom.replace("H 0 0 1", "H 0 0 1.85")
        d = build_dialog(None, dict(STRUCT, restored_input=head + geom + "$new_job\n" + two))
        self.addCleanup(d.close)
        self.assertEqual(d.task_combo.currentData(), "optnumfreq")
        d.nprocs_spin.setValue(7)
        self.assertIn("nprocs 7", d._final_text())
        self.assertIn("Opt NumFreq", d._final_text())
        self.assertIn("TolRMSP 1e-8", d._final_text())
        self.assertTrue(d._final_text().endswith(two))
        d.job_selector.setCurrentIndex(1)
        d.nprocs_spin.setValue(3)
        self.assertIn("nprocs 3", d._final_text().split("$new_job")[1])
        self.assertIn("1.85", d._final_text())
        reopened = build_dialog(None, dict(STRUCT, saved_job_state=d.export_memory_state()))
        self.addCleanup(reopened.close)
        self.assertEqual(d._final_text(), reopened._final_text())

    def test_xyzfile_no_inline_append(self):
        _get_app()
        d = build_dialog(None, dict(STRUCT, restored_input='! HF STO-3G\n* xyzfile 0 1 "water.xyz"\n'))
        self.addCleanup(d.close)
        d.nprocs_spin.setValue(7)
        self.assertIn("xyzfile", d._final_text())
        self.assertNotIn("* xyz ", d._final_text())

    @classmethod
    def tearDownClass(cls):
        app = QApplication.instance()
        if app is not None:
            for w in list(app.topLevelWidgets()):
                try:
                    w.close()
                    w.deleteLater()
                except RuntimeError:
                    pass
            app.processEvents()

    def test_spaced_compact_and_manual_editing(self):
        _get_app()
        dlg = build_dialog(None, STRUCT)
        self.addCleanup(dlg.close)
        dlg.nprocs_spin.setValue(8)
        dlg.maxcore_spin.setValue(3200)
        dlg._force_refresh()
        self.assertFalse(dlg.chk_compact.isChecked())
        spaced = "%pal\n  nprocs 8\nend\n\n%maxcore 3200"
        tight = "%pal nprocs 8 end\n%maxcore 3200"
        self.assertIn(spaced, dlg.summary_edit.toPlainText())
        self.assertIn(spaced, dlg._final_text())
        dlg.chk_compact.click()
        self.assertIn(tight, dlg.summary_edit.toPlainText())
        self.assertIn(tight, dlg._final_text())
        dlg._add_chained_job()
        self.assertIn("$new_job", dlg._final_text())
        self.assertEqual(dlg._final_text().count(tight), 2)
        dlg.summary_edit.appendPlainText("# manual\n%myblock\n  custom 1\nend")
        dlg.chk_compact.click()
        self.assertTrue(dlg._summary_user_edited)
        self.assertIn("# manual", dlg._final_text())
        self.assertEqual(dlg._final_text().count(spaced), 2)
        self.assertEqual(dlg._final_text().lower().count("* xyz"), 1)
        self.assertIn("%myblock\n  custom 1\nend", dlg._final_text())

    def test_restored_input_overrides_memory_and_roundtrips(self):
        _get_app()
        original = ('! B3LYP def2-SVP D4 Opt Freq AutoAux\n%pal nprocs 8 end\n%maxcore 4000\n'
                    '%basis\n  NewGTO O "def2-tzvp" end\nend\n'
                    '* xyz 0 1\n O 0 0 0\n H 0 1 0\n H 1 0 0\n*\n$new_job\n! HF STO-3G')
        dlg = build_dialog(None, dict(STRUCT, restored_input=original,
                                      saved_job_state={"jobs": [_base_settings(nprocs=2)]}))
        self.addCleanup(dlg.close)
        self.assertEqual(dlg.nprocs_spin.value(), 8)
        self.assertEqual(len(dlg._jobs), 2)
        self.assertEqual(dlg._final_text(), original + "\n")
        dlg.job_selector.setCurrentIndex(1)
        self.assertEqual(dlg._final_text(), original + "\n")
        dlg.job_selector.setCurrentIndex(0)
        dlg.summary_edit.appendPlainText("# retain")
        dlg.chk_compact.click()
        self.assertIn("# retain", dlg._final_text())
        dlg._btn_resync.click()
        self.assertTrue(dlg._verbatim_input)
        self.assertIn("# retain", dlg._final_text())
        self.assertEqual(dlg._final_text().count("$new_job"), 1)
        self.assertIn('NewGTO O "def2-tzvp" end', dlg._final_text())

    def test_output_parameters_applied_to_both_entry_points(self):
        _get_app()
        route = "wB97X-D3 UKS def2-tzvp SMD(Acetonitrile) RIJCOSX def2/J TightSCF"
        echo = "! "+route+"\n%pal\n  nprocs 32\nend\n%maxcore 3000\n* xyz 0 2\n C(1) 0 0 0\n H(1) 0 0 1.1\n*"
        for entry in ["restored_input", "source_input"]:
            d = build_dialog(None, dict(symbols=["C","H"], xyz_labels=["C(1)","H(1)"],
                                        coords=[[0,0,0],[0,0,1.1]], charge=0, mult=2, **{entry:echo}))
            self.addCleanup(d.close)
            cfg = d.collect_settings()
            for field, expected in dict(method="WB97X-D3", basis="def2-TZVP", ref_type="UKS",
                                         ri_approx="RIJCOSX", aux_basis="def2/J", scf="TightSCF",
                                         solvent_model="SMD", solvent="Acetonitrile", nprocs=32,
                                         maxcore=3000, mult=2).items():
                self.assertEqual(cfg[field], expected, (entry, field))
            d.nprocs_spin.setValue(17)
            text = d._final_text()
            self.assertIn("nprocs 17", text)
            self.assertIn("C(1)", text)
            self.assertEqual(text.count("RIJCOSX"), 1)
            self.assertEqual(text.count("def2/J"), 1)
            self.assertNotIn("def2-SVP", text)

    def test_build_dialog(self):
        _get_app()
        dlg = build_dialog(None, STRUCT)
        self.assertIsInstance(dlg, QDialog)
        self.assertEqual(dlg.n_atoms, 3)
        # 默认电荷/多重度合法，生成按钮可用
        self.assertTrue(dlg.btn_generate.isEnabled())
        dlg.close()

    def test_invalid_charge_mult_red_and_disabled(self):
        _get_app()
        dlg = build_dialog(None, STRUCT)

        # 初始合法
        self.assertTrue(dlg._validate_charge_mult())
        self.assertTrue(dlg.btn_generate.isEnabled())
        self.assertEqual(dlg.err_label.text(), "")

        # 电荷 1（9 电子，奇）+ 多重度 1（奇）→ 非法
        dlg.charge_spin.setValue(1)
        self.assertFalse(dlg._validate_charge_mult())
        self.assertFalse(dlg.btn_generate.isEnabled())
        self.assertNotEqual(dlg.err_label.text(), "")

        # 改对（多重度 2）→ 恢复
        dlg.mult_spin.setValue(2)
        self.assertTrue(dlg._validate_charge_mult())
        self.assertTrue(dlg.btn_generate.isEnabled())
        dlg.close()

    def test_parse_route_defaults(self):
        self.assertEqual(parse_route_defaults("B3LYP def2-SVP Opt Freq"),
                         {"method": "B3LYP", "basis": "def2-SVP"})
        # 色散后缀拆分
        self.assertEqual(parse_route_defaults("B3LYP-D3BJ def2-TZVP"),
                         {"method": "B3LYP", "basis": "def2-TZVP"})
        # 复合方法跳过辅助基组
        r = parse_route_defaults("F12-MP2 cc-pVQZ-F12 cc-pVQZ-F12-CABS VeryTightSCF")
        self.assertEqual(r["method"], "F12-MP2")
        self.assertEqual(r["basis"], "cc-pVQZ-F12")
        # 无基组 / 空路由
        self.assertEqual(parse_route_defaults("HF Opt"), {"method": "HF", "basis": ""})
        self.assertEqual(parse_route_defaults(None), {})

    def test_dialog_tabs_extra_keywords_and_symmetry_prefill(self):
        _get_app()
        struct = dict(
            STRUCT,
            initial_symmetry="UseSym",
            atom_groups={"freeze_h": {"atoms": [1, 2], "kind": "geometry"}},
        )
        dlg = build_dialog(None, struct)
        self.assertEqual(dlg.task_combo.currentData(), "optfreq")
        self.assertEqual(dlg.symmetry_combo.currentData(), "UseSym")
        self.assertEqual(dlg.basis_combo.currentData(), "def2-SVP")
        self.assertIn("! B3LYP def2-SVP Opt Freq UseSym", dlg.summary_edit.toPlainText())
        # 打开即自动预同步 kind="geometry" 冻结群（无需手动点击导入）
        self.assertIn("{ C 1 C }", dlg._constraints)
        self.assertIn("{ C 2 C }", dlg._constraints)

        # 切换到 OptTS 并确认冻结约束去重无重复 + 附加关键词与 % 块
        ti = dlg.task_combo.findData("optts")
        dlg.task_combo.setCurrentIndex(ti)
        dlg._import_constraints_from_groups()
        self.assertEqual(dlg._constraints.count("{ C 1 C }"), 1)
        dlg.extra_kw_edit.setText("SlowConv")
        dlg.extra_blocks_edit.setPlainText("%output\n  Print[P_Basis] 2\nend")
        txt = dlg._final_text()
        self.assertIn("OptTS", txt)
        self.assertIn("SlowConv", txt)
        self.assertIn("{ C 1 C }", txt)
        self.assertIn("{ C 2 C }", txt)
        self.assertIn("Print[P_Basis] 2", txt)
        dlg.close()

    def test_measure_internal_coord_and_3d_pick_subdialogs(self):
        from modules.job_submit.builder import measure_internal_coord
        from modules.job_submit.subdialogs import (
            ConstraintsDialog, CustomBasisDialog, ScanDialog,
        )

        _get_app()
        # 4 原子链 H-C-C-H（gauche 90°）
        coords = np.array([
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0],
            [1.5, 0.0, 0.0],
            [1.5, 0.0, 1.0],
        ], dtype=float)
        syms = ["H", "C", "C", "H"]
        self.assertAlmostEqual(measure_internal_coord(coords, "B", [1, 2]), 1.5, places=6)
        self.assertAlmostEqual(measure_internal_coord(coords, "A", [0, 1, 2]), 90.0, places=6)
        self.assertAlmostEqual(abs(measure_internal_coord(coords, "D", [0, 1, 2, 3])), 90.0, places=6)
        self.assertIsNone(measure_internal_coord(coords, "B", [1, 1]))
        self.assertIsNone(measure_internal_coord(coords, "D", [0, 1, 2]))

        # 1) ScanDialog：3D 点选保留非升序顺序 + 自动填入当前几何值
        calls = []

        def fake_pick(*, mode, count, initial, title, parent_dialogs):
            calls.append((mode, count, list(initial), title, len(parent_dialogs)))
            if mode == "ordered" and count == 3:
                return [2, 1, 0]
            if mode == "ordered" and count == 2:
                return [2, 1]
            return [0, 3]

        sdlg = ScanDialog(4, syms, None, None, coords=coords, pick_atoms=fake_pick)
        self.assertFalse(sdlg.btn_pick_3d.isHidden())
        sdlg.kind.setCurrentIndex(sdlg.kind.findData("A"))
        sdlg.btn_pick_3d.click()
        self.assertEqual(sdlg.picked, [2, 1, 0])
        self.assertAlmostEqual(sdlg.start.value(), 90.0, places=2)
        self.assertAlmostEqual(sdlg.end.value(), 120.0, places=2)
        self.assertIn("90.00°", sdlg.picked_label.text())
        sdlg._ok()
        self.assertEqual(sdlg.result()["atoms"], [2, 1, 0])
        sdlg.close()

        # 2) ConstraintsDialog：3D 多选冻结原子 + 3D 点选键长/键角约束 + 删除约束
        cdlg = ConstraintsDialog(4, syms, ["{ A 0 1 2 C }"], None, coords=coords, pick_atoms=fake_pick)
        self.assertEqual(cdlg.bond_list.count(), 1)
        cdlg.btn_pick_freeze_3d.click()
        cdlg.ic_kind.setCurrentIndex(cdlg.ic_kind.findData("B"))
        cdlg.btn_pick_ic_3d.click()
        cdlg._ok()
        res = cdlg.result()
        self.assertIn("{ C 0 C }", res)
        self.assertIn("{ C 3 C }", res)
        self.assertIn("{ A 0 1 2 C }", res)
        self.assertIn("{ B 2 1 C }", res)
        cdlg.close()

        # 3) CustomBasisDialog：按原子序号支持 3D 点选
        bdlg = CustomBasisDialog(syms, [], None, pick_atoms=fake_pick)
        bdlg._add_row({"atom_index": 1, "basis": "def2-TZVP", "ecp": ""})
        pick_btn = bdlg.pick
        pick_btn.click()
        bdlg._ok()
        entries = bdlg.entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["indices"], [0, 3])
        bdlg.close()

        # 4) build_dialog 透传 pick_atoms 与 selected_atoms
        struct_sel = dict(STRUCT, selected_atoms=[1, 0, 2])
        jdlg = build_dialog(None, struct_sel, pick_atoms=fake_pick)
        self.assertIs(jdlg._pick_atoms, fake_pick)
        self.assertEqual(jdlg._selected_atoms, [1, 0, 2])
        jdlg.close()

        # 5) 直线/近直线键角 (180°) 自动推荐非零扫描终点 (150°)，避免零步幅扫描
        linear_coords = np.array([[-1.2, 0.0, 0.0], [0.0, 0.0, 0.0], [1.2, 0.0, 0.0]])
        ldlg = ScanDialog(
            3, ["O", "C", "O"], None, None,
            coords=linear_coords, initial_atoms=[0, 1, 2],
        )
        self.assertAlmostEqual(ldlg.start.value(), 180.0, places=2)
        self.assertAlmostEqual(ldlg.end.value(), 150.0, places=2)
        ldlg.close()

        # 6) _run_pickable_dialog 在 hide()/show() 临时隐藏期间保持模态事件循环存活
        from PySide6.QtCore import QTimer
        from modules.job_submit.dialog import _run_pickable_dialog
        pdlg = QDialog()
        saw_still_open = []

        def _simulate_hide_show_accept():
            pdlg.hide()
            _get_app().processEvents()
            pdlg.show()
            _get_app().processEvents()
            saw_still_open.append(pdlg.isVisible())
            pdlg.accept()

        QTimer.singleShot(10, _simulate_hide_show_accept)
        code = _run_pickable_dialog(pdlg)
        self.assertEqual(code, QDialog.DialogCode.Accepted)
        self.assertEqual(saw_still_open, [True])

    def test_full_geom_dialog_is_non_modal(self):
        from PySide6.QtCore import Qt
        _get_app()
        jdlg = build_dialog(None, STRUCT)
        self.addCleanup(jdlg.close)
        jdlg._show_full_geometry()
        geom_dlg = getattr(jdlg, "_full_geom_dlg", None)
        self.assertIsNotNone(geom_dlg)
        self.addCleanup(geom_dlg.close)
        self.assertFalse(geom_dlg.isModal())
        self.assertEqual(geom_dlg.windowModality(), Qt.WindowModality.NonModal)

    def test_optts_freq_numfreq_and_multi_job_new_job_chaining(self):
        from modules.job_submit.builder import build_multi_job_input, build_multi_job_summary

        _get_app()
        # 1) 纯构建器：OptTS Freq + $new_job + 高精度 SP（继承构型，仅一份 * xyz 且位于 $new_job 之前）
        j1 = _base_settings(
            title="TS search", method="B3LYP", basis="def2-SVP",
            dispersion="D3BJ", task="opttsfreq", task_keyword="OptTS Freq",
            recalc_hess=5,
        )
        j2 = _base_settings(
            title="High-level SP", method="WB97X-D3", basis="def2-TZVP",
            task="sp", task_keyword="", inherit_geometry=True,
        )
        inp = build_multi_job_input([j1, j2], STRUCT)
        self.assertIn("! B3LYP def2-SVP D3BJ OptTS Freq", inp)
        self.assertIn("Recalc_Hess 5", inp)
        self.assertIn("$new_job", inp)
        self.assertIn("! WB97X-D3 def2-TZVP", inp)
        self.assertEqual(inp.count("* xyz"), 1)
        self.assertLess(inp.index("* xyz 0 1"), inp.index("$new_job"))

        # 2) 当第 2 步电荷/多重度变化时，自动补写第 2 份 * xyz
        j2_cat = dict(j2, charge=1, mult=2, inherit_geometry=True)
        inp_cat = build_multi_job_input([j1, j2_cat], STRUCT)
        self.assertIn("* xyz 0 1", inp_cat)
        self.assertIn("* xyz 1 2", inp_cat)
        self.assertGreater(inp_cat.index("* xyz 1 2"), inp_cat.index("$new_job"))

        # 3) 预览包含占位行且 NumFreq 可用
        summ = build_multi_job_summary([j1, j2], n_atoms=3)
        self.assertIn("$new_job", summ)
        self.assertIn("GEOMETRY_JOB_1", summ)
        self.assertIn("! B3LYP def2-SVP NumFreq", build_input(
            _base_settings(task="numfreq", task_keyword="NumFreq"), STRUCT
        ))

        # 4) 对话框交互：选择 OptTS Freq、添加串联任务、切换、应用多任务模板、移除回归单任务
        dlg = build_dialog(None, STRUCT)
        self.addCleanup(dlg.close)
        ti_tsf = dlg.task_combo.findData("opttsfreq")
        self.assertGreaterEqual(ti_tsf, 0)
        self.assertGreaterEqual(dlg.task_combo.findData("numfreq"), 0)
        dlg.task_combo.setCurrentIndex(ti_tsf)
        self.assertFalse(dlg._opt_section.isHidden())
        self.assertFalse(dlg._ts_hint_lbl.isHidden())
        dlg.chk_adv_task.setChecked(True)
        dlg.recalc_hess_spin.setValue(5)

        dlg._add_chained_job()
        self.assertEqual(len(dlg._jobs), 2)
        self.assertEqual(dlg._active_job_idx, 1)
        self.assertTrue(dlg.btn_remove_job.isEnabled())
        self.assertFalse(dlg._inherit_geom_row.isHidden())
        txt = dlg._final_text()
        self.assertIn("OptTS Freq", txt)
        self.assertIn("$new_job", txt)
        self.assertLess(txt.index("* xyz 0 1"), txt.index("$new_job"))

        # 切回任务 1 校验参数保留
        dlg.job_selector.setCurrentIndex(0)
        self.assertEqual(dlg.task_combo.currentData(), "opttsfreq")
        self.assertEqual(dlg.recalc_hess_spin.value(), 5)

        # 应用多任务模板（第 2 个模板：OptTS Freq -> SP）
        dlg.chain_preset_combo.setCurrentIndex(2)
        self.assertEqual(len(dlg._jobs), 2)
        txt2 = dlg._final_text()
        self.assertIn("OptTS Freq", txt2)
        self.assertIn("WB97X-D3 def2-TZVP", txt2)
        self.assertIn("$new_job", txt2)

        # 移除任务回归单任务模式
        dlg._remove_current_job()
        self.assertEqual(len(dlg._jobs), 1)
        self.assertFalse(dlg.btn_remove_job.isEnabled())
        self.assertNotIn("$new_job", dlg._final_text())
        dlg.close()
        dlg.deleteLater()
        _get_app().processEvents()

    def test_custom_user_templates_save_apply_import_and_delete(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtCore import Qt

        _get_app()
        with tempfile.TemporaryDirectory() as td:
            tpl_file = Path(td) / "job_templates.json"
            # 1) 在对话框 1 中配置 OptTS Freq -> SP 串联任务并存为个人模板
            dlg1 = build_dialog(None, STRUCT)
            dlg1._templates_path = tpl_file
            dlg1._reload_preset_combo()
            dlg1.chain_preset_combo.setCurrentIndex(2)
            self.assertTrue(dlg1._save_current_as_template(name="我的过渡态串联模板"))
            dlg1.close()

            # 2) 在全新对话框 2 中加载并一键应用个人模板（验证持久化）
            dlg2 = build_dialog(None, STRUCT)
            dlg2._templates_path = tpl_file
            dlg2._reload_preset_combo()
            idx = dlg2.preset_combo.findText("我的过渡态串联模板", Qt.MatchFlag.MatchContains)
            self.assertGreater(idx, 0)
            dlg2.preset_combo.setCurrentIndex(idx)
            self.assertEqual(len(dlg2._jobs), 2)
            txt = dlg2._final_text()
            self.assertIn("OptTS Freq", txt)
            self.assertIn("$new_job", txt)
            self.assertIn("* xyz 0 1", txt)

            # 3) 从磁盘 .inp 导入为模板，自动剥离原坐标并在生成时注入当前水分子坐标
            sample_inp = Path(td) / "custom.inp"
            sample_inp.write_text(
                "# My custom ORCA template\n"
                "! PBE0 def2-TZVP D4 TightSCF\n"
                "%pal nprocs 8 end\n\n"
                "* xyz 0 1\n"
                "  C 0.0 0.0 0.0\n"
                "  H 1.0 0.0 0.0\n"
                "*\n",
                encoding="utf-8",
            )
            self.assertTrue(dlg2._import_inp_as_template(inp_path=str(sample_inp), name="外部PBE0模板"))
            rendered = dlg2._final_text()
            self.assertIn("! PBE0 def2-TZVP D4 TightSCF", rendered)
            self.assertIn("O  0.00000000", rendered)
            self.assertNotIn("C 0.0 0.0 0.0", rendered)

            # 4) 删除模板后下拉列表不再包含该项
            dlg2._delete_user_template("外部PBE0模板")
            self.assertEqual(
                dlg2.preset_combo.findText("外部PBE0模板", Qt.MatchFlag.MatchContains), -1
            )
            dlg2.close()

    def test_pure_default_inp_and_green_run_button(self):
        from core import ui_tokens as T
        from modules.job_submit.data import TASKS
        _get_app()
        dlg = build_dialog(None, STRUCT, run_requested=lambda _p: None)
        self.addCleanup(dlg.close)

        # 任务列表按使用频率排序：SP -> Opt -> Freq -> Opt Freq -> OptTS -> OptTS Freq -> IRC -> 其余
        task_keys = [k for _lbl, _kw, k in TASKS]
        self.assertEqual(task_keys[:7], ["sp", "opt", "freq", "optfreq", "optts", "opttsfreq", "irc"])

        # 保存并运行 ORCA 按钮采用绿色强调（非蓝色、非红色）
        self.assertIsNotNone(dlg.btn_run)
        qss = dlg.btn_run.styleSheet()
        self.assertIn(T.SUCCESS, qss)
        self.assertNotIn(T.ACCENT, qss)
        self.assertNotIn(T.DANGER, qss)

        # 默认任务为最常用的几何优化+频率 Opt Freq
        self.assertEqual(dlg.task_combo.currentData(), "optfreq")

        # 6 个一级平行标签页（含任务队列与使用帮助）
        self.assertEqual(
            dlg._tab_order,
            ("task", "method", "solvent", "resources", "chain", "help"),
        )

        # 几何优化常规区默认展示优化步数（按实际默认数值填写）与几何约束；收敛判据与作业标题已移入高级设置
        self.assertFalse(dlg._opt_section.isHidden())
        self.assertTrue(dlg._opt_section.isAncestorOf(dlg.geom_maxiter_spin))
        self.assertEqual(dlg.geom_maxiter_spin.value(), 50)
        self.assertTrue(dlg._geom_adv_box.isAncestorOf(dlg.opt_combo))
        self.assertTrue(dlg._geom_adv_box.isAncestorOf(dlg.opt_custom_frame))
        self.assertTrue(dlg._task_adv_panel.isAncestorOf(dlg.title_edit))

        # 方法与基组页顶部为按任务智能推荐的「计算模板」；默认保留 RI 加速 / 辅助基组 / 混合基组
        self.assertGreater(dlg.method_template_combo.count(), 1)
        opt_first_tpl = dlg.method_template_combo.itemText(1)
        self.assertIn("r²SCAN-3c", opt_first_tpl)
        self.assertFalse(dlg.def2j_check.isHidden())
        self.assertFalse(dlg.aux_button.isHidden())
        self.assertFalse(dlg.custom_button.isHidden())

        # 切换任务类型至 TD-DFT 时，方法页「计算模板」自动切换为激发态智能推荐，且选择模板不改变当前任务
        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("tddft"))
        self.assertIn("CAM-B3LYP", dlg.method_template_combo.itemText(1))
        dlg.method_template_combo.setCurrentIndex(1)
        self.assertEqual(dlg.method_combo.currentText(), "CAM-B3LYP")
        self.assertEqual(dlg.basis_combo.currentData(), "def2-TZVP")
        self.assertEqual(dlg.task_combo.currentData(), "tddft")
        dlg._reset_defaults()
        self.assertEqual(dlg.task_combo.currentData(), "optfreq")

        # 溶剂选择框支持自由输入任意 ORCA 溶剂名
        self.assertTrue(dlg.solvent_combo.isEditable())
        dlg._on_seg_solvent_model("CPCM")
        dlg.solvent_combo.setEditText("1,4-Dioxane")
        self.assertIn("CPCM(1,4-Dioxane)", dlg._final_text())
        dlg._on_seg_solvent_model("")

        # 自定义混合基组/ECP 弹窗提供可编辑下拉选择（不再只能纯手输）
        from PySide6.QtWidgets import QCheckBox, QComboBox
        from modules.job_submit.subdialogs import CustomBasisDialog
        cb_dlg = CustomBasisDialog(STRUCT, [], None)
        self.addCleanup(cb_dlg.close)
        cb_dlg._add_row()
        w_basis, w_ecp = cb_dlg.basis, cb_dlg.ecp
        self.assertIsInstance(w_basis, QComboBox)
        self.assertTrue(w_basis.isEditable())
        self.assertGreater(w_basis.findText("def2-TZVP"), 0)
        self.assertIsInstance(w_ecp, QComboBox)
        self.assertTrue(w_ecp.isEditable())
        self.assertGreater(w_ecp.findText("def2-ECP"), 0)

        # 各页「高级设置」为低调 4 字复选框（默认不勾选），独立面板位于其正下方且默认隐藏
        for chk in (dlg.chk_adv_task, dlg.chk_adv_method, dlg.chk_adv_solv, dlg.chk_adv_res):
            self.assertIsInstance(chk, QCheckBox)
            self.assertEqual(chk.text(), "高级设置")
            self.assertFalse(chk.isChecked())
        self.assertTrue(dlg._task_adv_panel.isHidden())
        self.assertTrue(dlg._method_adv_panel.isHidden())
        self.assertTrue(dlg._solv_adv_box.isHidden())
        self.assertTrue(dlg._res_adv_box.isHidden())

        # 打开任务页高级设置后，切换任务类型自动关闭高级设置
        dlg.chk_adv_task.setChecked(True)
        self.assertFalse(dlg._task_adv_panel.isHidden())
        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("freq"))
        self.assertFalse(dlg.chk_adv_task.isChecked())
        self.assertTrue(dlg._task_adv_panel.isHidden())
        # Freq 常规区默认直接展示 T / P / 校正因子（高级热化学项仍在下方隐藏）
        self.assertFalse(dlg._freq_section.isHidden())
        self.assertTrue(dlg._freq_adv_box.isHidden() or dlg._task_adv_panel.isHidden())

        # 所有常用任务默认生成纯净版 .inp（无多余 %geom / %freq / %irc / TightOpt / TightSCF）
        for tk in ("sp", "opt", "freq", "optfreq", "optts", "opttsfreq", "irc"):
            dlg.task_combo.setCurrentIndex(dlg.task_combo.findData(tk))
            txt = dlg._final_text()
            self.assertNotIn("%geom", txt, f"{tk} should not emit %geom by default")
            self.assertNotIn("%freq", txt, f"{tk} should not emit %freq by default")
            self.assertNotIn("%irc", txt, f"{tk} should not emit %irc by default")
            self.assertNotIn("TightOpt", txt, f"{tk} should not emit TightOpt by default")
            self.assertNotIn("TightSCF", txt, f"{tk} should not emit TightSCF by default")

    def test_orca611_extended_geom_freq_scf_tddft_irc_neb_and_prop_keywords(self):
        _get_app()
        dlg = build_dialog(None, STRUCT)
        self.addCleanup(dlg.close)

        # 1) 先选定任务，再勾选各页「高级设置」复选框设置完整 ORCA 6.1.1 参数
        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("opttsfreq"))
        for chk in (dlg.chk_adv_task, dlg.chk_adv_method, dlg.chk_adv_solv, dlg.chk_adv_res):
            chk.setChecked(True)
        dlg.geom_maxiter_spin.setValue(200)
        dlg.geom_maxstep_spin.setValue(0.15)
        dlg.geom_trust_spin.setValue(-0.20)
        dlg.geom_step_combo.setCurrentIndex(dlg.geom_step_combo.findData("prfo"))
        dlg.geom_update_combo.setCurrentIndex(dlg.geom_update_combo.findData("Bofill"))
        dlg.geom_coordsys_combo.setCurrentIndex(dlg.geom_coordsys_combo.findData("cartesian"))
        dlg.geom_inhess_combo.setCurrentIndex(dlg.geom_inhess_combo.findData("calc_hess"))
        dlg.hybrid_hess_edit.setText("0 1")
        dlg.ts_mode_edit.setText("{M 0}")
        dlg.freq_temp_spin.setValue(350.0)
        dlg.freq_scale_spin.setValue(0.965)
        dlg.freq_qrrho_combo.setCurrentIndex(dlg.freq_qrrho_combo.findData("true"))
        dlg.mass2016_check.setChecked(True)
        dlg.ref_type_combo.setCurrentIndex(dlg.ref_type_combo.findData("UKS"))
        dlg.rel_combo.setCurrentIndex(dlg.rel_combo.findData("X2C"))
        dlg.finite_nuc_check.setChecked(True)
        dlg.pno_combo.setCurrentIndex(dlg.pno_combo.findData("TightPNO"))
        dlg.ri_combo.setCurrentIndex(dlg.ri_combo.findData("RIJCOSX"))
        dlg.autoaux_check.setChecked(True)
        dlg.scf_maxiter_spin.setValue(500)
        dlg.scf_strategy_combo.setCurrentIndex(dlg.scf_strategy_combo.findData("AutoTRAH"))
        dlg.scf_guess_combo.setCurrentIndex(dlg.scf_guess_combo.findData("MORead"))
        dlg.moinp_edit.setText("prev.gbw")
        dlg.broken_sym_edit.setText("1,1")
        dlg.stability_check.setChecked(True)
        dlg.print_level_combo.setCurrentIndex(dlg.print_level_combo.findData("LargePrint"))
        dlg.chk_output_aim.setChecked(True)
        dlg.chk_pop_hirshfeld.setChecked(True)
        dlg._toggle_extra_keyword("NoFrozenCore")

        txt = dlg._final_text()
        for expected in (
            "UKS", "OptTS Freq", "AutoTRAH", "MORead", "X2C", "FiniteNucleus",
            "TightPNO", "RIJCOSX", "AutoAux", "Mass2016", "STABPerform true",
            "LargePrint", "AIM", "Hirshfeld", "NoFrozenCore",
            '%moinp "prev.gbw"',
            "MaxIter 500", "BrokenSym 1,1",
            "MaxIter 200", "coordsys cartesian", "Step prfo", "Update Bofill",
            "MaxStep 0.15", "Trust -0.2", "Calc_Hess true",
            "Hybrid_Hess { 0 1 } end", "TS_Mode {M 0} end",
            "%freq", "Temp 350.00", "Scale 0.9650", "QuasiRRHO true",
        ):
            self.assertIn(expected, txt, f"Missing expected ORCA 6.1.1 syntax: {expected}")

        # 2) TD-DFT / IRC / NEB 块校验（切换任务后自动收起任务高级设置，再按需勾选）
        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("tddft"))
        self.assertFalse(dlg.chk_adv_task.isChecked())
        dlg.chk_adv_task.setChecked(True)
        dlg.tddft_iroot_spin.setValue(2)
        dlg.tddft_triplets_check.setChecked(True)
        dlg.tddft_donto_check.setChecked(True)
        td_txt = dlg._final_text()
        self.assertIn("IRoot 2", td_txt)
        self.assertIn("Triplets true", td_txt)
        self.assertIn("DoNTO true", td_txt)

        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("irc"))
        self.assertFalse(dlg.chk_adv_task.isChecked())
        dlg.chk_adv_task.setChecked(True)
        dlg.irc_maxiter_spin.setValue(40)
        dlg.irc_dir_combo.setCurrentIndex(dlg.irc_dir_combo.findData("forward"))
        dlg.irc_hess_combo.setCurrentIndex(dlg.irc_hess_combo.findData("calc_anfreq"))
        irc_txt = dlg._final_text()
        self.assertIn("%irc", irc_txt)
        self.assertIn("MaxIter 40", irc_txt)
        self.assertIn("Direction forward", irc_txt)
        self.assertIn("InitHess calc_anfreq", irc_txt)

        dlg.task_combo.setCurrentIndex(dlg.task_combo.findData("neb"))
        self.assertFalse(dlg.chk_adv_task.isChecked())
        dlg.chk_adv_task.setChecked(True)
        dlg.neb_end_edit.setText("product.xyz")
        dlg.neb_nimages_spin.setValue(12)
        dlg.neb_preopt_check.setChecked(True)
        neb_txt = dlg._final_text()
        self.assertIn("%neb", neb_txt)
        self.assertIn('NEB_End_XYZFile "product.xyz"', neb_txt)
        self.assertIn("NImages 12", neb_txt)
        self.assertIn("PreOpt_Ends true", neb_txt)

    def test_batch4_convergence_per_item_memory_last_step_solvation_queue_and_help(self):
        import tempfile
        from pathlib import Path
        from PySide6.QtWidgets import QSpinBox

        _get_app()
        # 1) I-2: 20 原子体系默认步数为 max(3*20, 50) = 60，默认步数时不写 MaxIter；5 项收敛判据支持逐项单独修改
        big_struct = {
            "symbols": ["C"] * 20,
            "coords": np.zeros((20, 3), dtype=float),
            "charge": 0,
            "mult": 1,
        }
        dlg_big = build_dialog(None, big_struct)
        self.addCleanup(dlg_big.close)
        self.assertEqual(dlg_big.geom_maxiter_spin.value(), 60)
        self.assertNotIn("MaxIter", dlg_big._final_text())
        dlg_big.chk_adv_task.setChecked(True)
        # 仅单独修改「最大梯度」一项为 1e-4，其余 4 项保持标准值不写出
        dlg_big.opt_maxgrad.setText("1e-4")
        dlg_big._on_opt_tol_edited()
        txt_tol = dlg_big._final_text()
        self.assertIn("TolMaxG 0.0001", txt_tol)
        self.assertNotIn("TolE", txt_tol)
        self.assertNotIn("TolRMSG", txt_tol)
        self.assertNotIn("TolMaxD", txt_tol)
        self.assertNotIn("TolRMSD", txt_tol)

        # 2) I-5 & I-6: 输出详略级别位于常规区（无需勾选高级设置），并行核数为 QSpinBox 直接数字输入
        self.assertFalse(dlg_big._res_adv_box.isAncestorOf(dlg_big.print_level_combo))
        self.assertFalse(dlg_big.chk_adv_res.isChecked())
        dlg_big.print_level_combo.setCurrentIndex(dlg_big.print_level_combo.findData("LargePrint"))
        self.assertIsInstance(dlg_big.nprocs_spin, QSpinBox)
        dlg_big.nprocs_spin.setValue(32)
        txt_res = dlg_big._final_text()
        self.assertIn("LargePrint", txt_res)
        self.assertIn("%pal\n  nprocs 32\nend", txt_res)

        # 3) II-1, II-3, II-4: 溶剂化卡片切换、统一任务队列（串联+动态并联）、第 6 标签页使用帮助检索与一键插入
        self.assertEqual(dlg_big._solv_body_stack.currentIndex(), 0)
        dlg_big._quick_switch_solution("SMD", "Acetonitrile")
        self.assertEqual(dlg_big._solv_body_stack.currentIndex(), 1)
        self.assertIn("SMD(Acetonitrile)", dlg_big._final_text())

        dlg_big._seg_queue_mode.set_current("parallel", emit=True)
        self.assertEqual(dlg_big._queue_mode_stack.currentIndex(), 1)

        self.assertFalse(hasattr(dlg_big,"kw_table"))
        dlg_big._tabs.set_current("help",emit=True)
        self.assertGreater(dlg_big.kw_table.rowCount(), 250)
        dlg_big.kw_search_edit.setText("SlowConv")
        self.assertGreaterEqual(dlg_big.kw_table.rowCount(), 1)
        dlg_big._insert_selected_help_keyword()
        self.assertIn("SlowConv", dlg_big._final_text())

        # 4) I-3: GaussView 式计算参数记忆（跨实例按文件路径自动恢复 + 外部 .inp 首次打开完整还原）
        with tempfile.TemporaryDirectory() as td:
            mem_store = Path(td) / "job_submit_memory.json"
            mol_xyz = Path(td) / "water.xyz"
            mol_xyz.write_text("3\nw\nO 0 0 0\nH 0 0 0.96\nH 0 0.96 0\n", encoding="utf-8")

            s_with_path = dict(STRUCT, source_path=str(mol_xyz))
            d1 = build_dialog(None, s_with_path, memory_path=mem_store)
            d1._select_method_by_name("PBE0")
            d1.dispersion_combo.setCurrentIndex(d1.dispersion_combo.findData("D4"))
            d1.nprocs_spin.setValue(24)
            d1._quick_switch_solution("CPCM", "Water")
            d1._refresh_summary()
            d1.close()

            d2 = build_dialog(None, s_with_path, memory_path=mem_store)
            self.addCleanup(d2.close)
            restored_txt = d2._final_text()
            self.assertIn("! PBE0 def2-SVP D4 Opt Freq CPCM(Water)", restored_txt)
            self.assertIn("%pal\n  nprocs 24\nend", restored_txt)

            ext_inp = Path(td) / "external_calc.inp"
            ext_inp.write_text(
                "! M062X def2-TZVP D3ZERO OptTS Freq TightSCF SMD(THF)\n"
                "%pal nprocs 12 end\n"
                "%maxcore 3200\n\n"
                "%geom\n"
                "  Constraints\n"
                "    { B 0 1 C }\n"
                "  end\n"
                "  TolMaxG 0.0001\n"
                "end\n\n"
                "* xyz 0 1\n"
                "O 0 0 0\nH 0 0 0.96\nH 0 0.96 0\n*\n",
                encoding="utf-8",
            )
            d3 = build_dialog(None, dict(STRUCT, source_path=str(ext_inp)), memory_path=mem_store)
            self.addCleanup(d3.close)
            ext_txt = d3._final_text()
            self.assertEqual(d3.task_combo.currentData(), "opttsfreq")
            self.assertEqual(d3.method_combo.currentText(), "M062X")
            self.assertEqual(d3.nprocs_spin.value(), 12)
            self.assertEqual(d3.maxcore_spin.value(), 3200)
            self.assertIn("SMD(THF)", ext_txt)
            self.assertIn("{ B 0 1 C }", ext_txt)
            self.assertIn("TolMaxG 0.0001", ext_txt)
            self.assertEqual(d3.extra_blocks_edit.toPlainText().strip(), "")

    def test_orca_version_selector_disables_sinks_and_falls_back(self):
        # 1) 建模来源（无 orca_version）默认 ORCA 7.0
        dlg_mod = build_dialog(None, STRUCT)
        self.addCleanup(dlg_mod.close)
        self.assertEqual(dlg_mod.current_orca_version(), "7.0")

        # 选中 ORCA 7 专属方法 Skala，切换为 ORCA 6.1 后应置灰沉底并自动回退
        dlg_mod._select_method_by_name("Skala")
        self.assertEqual(dlg_mod.collect_settings()["method"], "Skala")
        vi_61 = dlg_mod.orca_version_combo.findData("6.1")
        dlg_mod.orca_version_combo.setCurrentIndex(vi_61)
        self.assertEqual(dlg_mod.current_orca_version(), "6.1")
        self.assertNotEqual(dlg_mod.collect_settings()["method"], "Skala")

        # 检查不兼容方法（Skala / g-xTB / SURFF）置灰且沉至下拉列表底部
        model = dlg_mod.method_combo.model()
        skala_idx = dlg_mod.method_combo.findData("Skala")
        self.assertGreater(skala_idx, 0)
        self.assertFalse(model.item(skala_idx).isEnabled())
        self.assertIn("7.0+", dlg_mod.method_combo.itemText(skala_idx))
        # 所有启用的项均位于第一个禁用项之前
        first_disabled = next(i for i in range(dlg_mod.method_combo.count()) if not model.item(i).isEnabled())
        for j in range(first_disabled, dlg_mod.method_combo.count()):
            self.assertFalse(model.item(j).isEnabled())

        # CI-OPT 任务发出官方 CI-OPT 关键词
        ci_idx = dlg_mod.task_combo.findData("optci")
        self.assertGreaterEqual(ci_idx, 0)
        dlg_mod.task_combo.setCurrentIndex(ci_idx)
        self.assertIn("CI-OPT", dlg_mod._final_text())
        self.assertEqual(dlg_mod.export_memory_state().get("orca_version"), "6.1")

        # 2) 已载入 ORCA 6.0.1 文件默认选中 ORCA 6.0
        dlg_60 = build_dialog(None, dict(STRUCT, orca_version="6.0.1"))
        self.addCleanup(dlg_60.close)
        self.assertEqual(dlg_60.current_orca_version(), "6.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
