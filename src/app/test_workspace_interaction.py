"""在原生 Qt + OpenGL 后端验证文档、工具标签和画布选区的联动。"""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app.main import MainWindow
from core import settings


class WorkspaceInteractionTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        if self.app.platformName() in {"minimal", "offscreen"}:
            self.skipTest("此测试需要原生 Qt OpenGL 窗口")
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=state))
        self.enterContext(patch.object(settings, "_PATH", None))
        self.window = MainWindow()
        self.window.resize(940, 680)
        self.window.show()
        self.addCleanup(self.window.close)

    def open_file(self, name):
        window = self.window
        path = Path(__file__).resolve().parents[2] / "tests" / "data" / name
        window.open_file(str(path))
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.015)
            if (window._doc_by_path(None) or {}).get("loaded"):
                return window._doc_by_path(None)
        self.fail(f"文件加载超时 {name} / {window.lbl_status.text()}")

    def test_groups_share_canvas_across_modes_and_docks(self):
        w = self.window
        doc = self.open_file("water_raman.out")
        buttons = w._sidebar._buttons
        self.assertFalse(hasattr(w, "_selection_tools"))
        buttons["atom_groups"].click()
        dock = doc["group_dock"]
        group = dock.widget()
        tools = group.selection_tools
        self.assertFalse(w._editing)
        tools.tools["box"].click()
        QTest.qWait(150)
        canvas = w.canvas
        projected = canvas._screen_positions()
        xs, ys = zip(*[(x, y) for _, x, y in projected])
        start = QPoint(round(min(xs)) - 8, round(min(ys)) - 8)
        end = QPoint(round(max(xs)) + 8, round(max(ys)) + 8)
        QTest.mousePress(canvas.native, Qt.LeftButton, Qt.NoModifier, start)
        QTest.mouseMove(canvas.native, end)
        QTest.mouseRelease(canvas.native, Qt.LeftButton, Qt.NoModifier, end)
        self.assertEqual(canvas.selected, [0, 1, 2])
        self.assertEqual(tools.count.text(), "已选 3")
        group._name = lambda *_: "water"
        group.actions["新建群"].click()
        group.highlight.setChecked(True)
        group.retain_highlight.setChecked(True)
        group.actions["取消选择成员"].click()
        self.assertFalse(canvas.selected)
        self.assertEqual(canvas.group_highlights, {0, 1, 2})
        group.actions["隐藏成员"].click()
        self.assertEqual(canvas._hidden, {0, 1, 2})
        group.actions["显示成员"].click()
        group.actions["选择成员"].click()
        buttons["symmetry"].click()
        symmetry = w._structure_panels["symmetry"]
        self.assertFalse(symmetry.isHidden())
        self.assertTrue(dock.isHidden())
        buttons["atom_groups"].click()
        self.assertFalse(dock.isHidden())
        self.assertTrue(symmetry.isHidden())
        self.assertFalse(w._v2_priority_dock.isHidden())
        self.assertEqual(w._v2_priority_panel.available_tab_ids()[0], "overview")
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "overview")
        overview = w._overview_widget
        buttons["mol_info"].click()
        self.assertTrue(w._v2_priority_dock.isHidden())
        buttons["mol_info"].click()
        self.assertFalse(w._v2_priority_dock.isHidden())
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "overview")
        self.assertIs(w._overview_widget, overview)
        w._on_sidebar_action("result_bond_orders")
        self.assertIn("overview", w._v2_priority_panel.available_tab_ids())
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "bond_orders")

        buttons["editor"].click()
        editor = w._editor_vc
        self.assertEqual(editor._selected, [0, 1, 2])
        self.assertFalse(any(b.text() == "完成编辑" for b in w.findChildren(QPushButton)))
        buttons["atom_groups"].click()
        self.assertIs(group.editor, editor)
        tools.tools["lasso"].click()
        editor._builder_measure("bond")
        measure = editor.measure_panel()
        QTest.qWait(100)
        self.assertFalse(editor.builder_dock().isHidden())
        self.assertTrue(measure.isVisible())
        self.assertTrue(dock.isHidden())
        editor._toggle_builder()
        QTest.qWait(40)
        self.assertTrue(editor.builder_dock().isHidden())
        editor._toggle_builder()
        QTest.qWait(40)
        self.assertFalse(editor.builder_dock().isHidden())
        buttons["atom_groups"].click()
        self.assertIsNone(editor.measure_mode)
        self.assertEqual(editor._tool_mode, "lasso")
        buttons["editor"].click()
        self.assertFalse(w._editing)
        self.assertTrue(dock.isHidden())
        self.assertEqual(canvas._tool_mode, "lasso")
        self.assertEqual(canvas.selected, [0, 1, 2])
        self.assertEqual(doc["atom_groups"]["water"]["atoms"], [0, 1, 2])

        other_doc = self.open_file("methane.xyz")
        buttons["atom_groups"].click()
        self.assertEqual(other_doc["group_dock"].widget().names.count(), 0)
        w._tabbar.setCurrentIndex(0)
        buttons["atom_groups"].click()
        self.assertEqual(group.names.currentText(), "water")

    def test_orbital_translucent_over_molecule_and_more_sub_sidebar(self):
        """回归验证：100% 经典红蓝 -> 骨架重建 -> 调低不透明度/切半透红蓝时分子重叠区域绝不退化为 0% 透明，且『‹ 更多』抽屉零视口挤压联动。"""
        import numpy as np
        from vendor.orcaview.camera import measure_px_per_angstrom

        w = self.window
        doc = self.open_file("water.molden")
        w._show_result_tab("orbitals")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
            if doc.get("orbital_panel") is not None and w.canvas.has_orbitals:
                break
        orb_panel = doc.get("orbital_panel")
        self.assertIsNotNone(orb_panel)
        canvas = w.canvas
        self.assertTrue(canvas.has_orbitals)
        self.assertEqual(orb_panel.combo_preset.currentData(), "semi_red_blue")

        # 先抓一张纯分子无轨道的基准图，找出屏幕上由原子/化学键覆盖的像素掩码
        saved_surfs = list(canvas._last_orbital_surfaces)
        orb_panel.set_orbitals_shown(False, emit=True)
        self.app.processEvents()
        img_mol_only = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        mol_mask = np.any(img_mol_only < 246.0, axis=2)
        self.assertGreater(int(mol_mask.sum()), 120)

        # 恢复轨道并复现旧 Bug 必现路径：切 100% 经典红蓝 -> 重建骨架 -> 降不透明度至 80% / 切半透红蓝
        orb_panel.set_orbitals_shown(True, emit=False)
        canvas.set_orbital_surfaces(saved_surfs, opacity=1.0, style="vmd_classic_glossy")
        orb_panel.apply_classic_style("classic_glossy")
        self.app.processEvents()
        _ = canvas.render_high_res(320, 240, supersample=1)
        canvas._rebuild_meshes()
        self.app.processEvents()
        _ = canvas.render_high_res(320, 240, supersample=1)

        # 1) 调透明度到 80%：分子与红/蓝叶瓣重叠的像素必须呈现显著红/蓝色混色，绝不能退化回纯分子色
        orb_panel.slider_opacity.setValue(80)
        self.app.processEvents()
        img_80 = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        diff_over_mol = np.linalg.norm(img_80 - img_mol_only, axis=2)[mol_mask]
        tinted_mol_px = int((diff_over_mol > 28.0).sum())
        self.assertGreater(tinted_mol_px, 40, "80% 半透明轨道在分子重叠像素处退化为了 0% 全透明")

        # 2) 从 100% 经典红蓝切至默认「半透红蓝」(80%) 及「青绿清漆」(76%) 同样保持正常半透明混色
        orb_panel.apply_classic_style("classic_glossy")
        canvas._rebuild_meshes()
        _ = canvas.render_high_res(320, 240, supersample=1)
        orb_panel.apply_classic_style("semi_red_blue")
        self.app.processEvents()
        img_semi = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        self.assertGreater(
            int((np.linalg.norm(img_semi - img_mol_only, axis=2)[mol_mask] > 28.0).sum()),
            40,
        )
        # 同时不是 100% 死遮挡：与 100% 不透明图相比，分子重叠区域能透出内部分子亮度差异
        orb_panel.apply_classic_style("classic_glossy")
        img_100 = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
        orb_panel.apply_classic_style("semi_red_blue")
        self.assertGreater(float(np.abs(img_100 - img_semi)[mol_mask].max()), 8.0)

        # 2b) 回归验证：正负叶瓣沿视线前后重叠时（从 +红瓣正前方看向 -蓝瓣），无分子空白区必须呈现纯正红瓣（绝不被后方蓝瓣覆盖成蓝光晕）
        pos_s = next((s for s in canvas._last_orbital_surfaces if s.sign > 0), None)
        neg_s = next((s for s in canvas._last_orbital_surfaces if s.sign < 0), None)
        if pos_s is not None and neg_s is not None:
            from vendor.orcaview.camera import rotate_around_pivot, screen_axes_world
            axis_pn = pos_s.vertices.mean(axis=0) - neg_s.vertices.mean(axis=0)
            norm_pn = float(np.linalg.norm(axis_pn))
            if norm_pn > 1e-4:
                axis_pn = axis_pn / norm_pn
                # 旋转至正瓣朝向镜头前方（dot(axis_pn, u_out) > 0.92）
                pivot_c = np.mean(canvas.coords, axis=0)
                for _ in range(16):
                    u_r, u_u, u_o = screen_axes_world(canvas.view)
                    if float(np.dot(axis_pn, u_o)) > 0.94:
                        break
                    dx = float(np.dot(axis_pn, u_r))
                    dy = float(np.dot(axis_pn, u_u))
                    if abs(dx) < 0.05 and abs(dy) < 0.05 and float(np.dot(axis_pn, u_o)) < 0.0:
                        rotate_around_pivot(canvas.view, pivot_c, 60.0, 0.0)
                    else:
                        rotate_around_pivot(canvas.view, pivot_c, dx * 45.0, -dy * 45.0)
                self.assertGreater(float(np.dot(axis_pn, screen_axes_world(canvas.view)[2])), 0.90)
                self.app.processEvents()
                img_front_red = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
                img_front_mol = img_front_red.copy()
                orb_panel.set_orbitals_shown(False, emit=True)
                self.app.processEvents()
                img_front_mol = canvas.render_high_res(320, 240, supersample=1)[..., :3].astype(np.float32)
                orb_panel.set_orbitals_shown(True, emit=True)
                self.app.processEvents()
                off_mol = np.all(img_front_mol > 248.0, axis=2)
                lobe_off_mol = off_mol & np.any(img_front_red < 235.0, axis=2)
                self.assertGreater(int(lobe_off_mol.sum()), 30)
                red_dom = int(((img_front_red[..., 0] - img_front_red[..., 2])[lobe_off_mol] > 45.0).sum())
                self.assertGreater(
                    red_dom / float(lobe_off_mol.sum()),
                    0.80,
                    "正相红瓣朝前重叠负相蓝瓣时，空白区红瓣被后方蓝瓣覆盖污染",
                )

        # 3) 验证「‹ 更多」向左贴靠次级侧边栏：0px 贴齐右缘、不挤压 3D 视口，且无缝切换正交/透视投影
        vp_size_before = tuple(canvas.native.size().toTuple())
        orb_panel.btn_more.click()
        QTest.qWait(60)
        sub = w._orbital_sub_sidebar
        self.assertIsNotNone(sub)
        self.assertFalse(sub.isHidden())
        host = sub.parentWidget()
        self.assertEqual(sub.x() + sub.width(), host.width())
        self.assertEqual(tuple(canvas.native.size().toTuple()), vp_size_before)

        ppa_persp = measure_px_per_angstrom(canvas.view)
        orb_panel.btn_proj_ortho.click()
        self.app.processEvents()
        self.assertAlmostEqual(canvas.get_projection_fov(), 0.0, places=3)
        ppa_ortho = measure_px_per_angstrom(canvas.view)
        self.assertAlmostEqual(ppa_ortho / ppa_persp, 1.0, delta=0.03)
        orb_panel.btn_proj_persp.click()
        self.app.processEvents()
        self.assertAlmostEqual(canvas.get_projection_fov(), 25.0, places=2)

        # 切换离开「分子轨道」标签页或进入编辑模式时次级抽屉自动收起
        w._sidebar._buttons["mol_info"].click()
        QTest.qWait(40)
        self.assertTrue(sub.isHidden())
        self.assertFalse(orb_panel.btn_more.isChecked())

    def test_priority_order_context_menu_export_and_calc_presets(self):
        """回归验证：默认打开右侧首项为基本信息、第二项为优化曲线，非建模模式右键菜单与全格式图片导出正常，未计算项可一键预置输入。"""
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from modules.job_submit import JobSubmitDialog

        w = self.window
        doc = self.open_file("orca6/h2o_opt_freq_b3lyp.out")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
            if "opt" in w._v2_priority_panel.available_tab_ids():
                break

        tab_ids = w._v2_priority_panel.available_tab_ids()
        self.assertGreaterEqual(len(tab_ids), 2)
        self.assertEqual(tab_ids[0], "overview")
        self.assertEqual(tab_ids[1], "opt")
        self.assertEqual(w._v2_priority_panel.current_tab_id(), "overview")

        # 未进入建模模式时，三维画布右键菜单必须正常构建且无 NameError
        self.assertFalse(w._editing)
        ctx_menu = w.canvas._build_context_menu()
        self.assertGreater(len(ctx_menu.actions()), 3)

        # 图片导出落盘验证（PNG + TIFF 完整交互导出链路）
        with tempfile.TemporaryDirectory() as td:
            for fname, fmt_code, flt in (
                ("view_export.png", "png", "PNG (*.png)"),
                ("view_export.tiff", "tiff", "TIFF (*.tiff)"),
            ):
                target = str(Path(td) / fname)
                fake_opts = {
                    "format": fmt_code,
                    "width": 480,
                    "height": 360,
                    "enhance_detail": False,
                    "supersample": 1,
                    "transparent": True,
                }
                with patch("app.dialogs.ask_highres_export_options", return_value=fake_opts), \
                     patch("PySide6.QtWidgets.QFileDialog.getSaveFileName", return_value=(target, flt)):
                    w._export_view()
                self.assertTrue(Path(target).is_file())
                self.assertGreater(Path(target).stat().st_size, 512)

        # 未计算项一键跳转输入文件预置验证
        syms, coords = w._current_geometry()
        dlg = JobSubmitDialog({"symbols": syms, "coords": coords}, parent=w)
        try:
            dlg.apply_calc_preset("charge:nbo")
            self.assertIn("NPA", dlg.summary_edit.toPlainText().upper())
            dlg.apply_calc_preset("bond:wiberg")
            self.assertIn("NBO", dlg.summary_edit.toPlainText().upper())
            dlg.apply_calc_preset("em:epr")
            final_epr = dlg._final_text()
            self.assertIn("Nuclei = all O { aiso, adip }", final_epr)
            self.assertIn("Nuclei = all H { aiso, adip }", final_epr)
            self.assertGreater(final_epr.lower().find("%eprnmr"), final_epr.lower().find("* xyz"))
            dlg.apply_calc_preset("bond:loewdin")
            self.assertIn("P_BondOrder_L", dlg.summary_edit.toPlainText())
            dlg.apply_calc_preset("em:mag")
            self.assertIn("Magnetizability true", dlg.summary_edit.toPlainText())
            dlg.apply_calc_preset("spec:raman")
            self.assertIn("polar", dlg.summary_edit.toPlainText().lower())
        finally:
            dlg.close()

        # IndexedOrbitalVisual 真机 OpenGL 双相 <-> 单相 <-> 线框 <-> 清除 + 透明 FBO 离屏导出验证
        from modules.orbital_viewer.molden import parse_molden
        from modules.orbital_viewer.basis import MOEvaluator, make_grid
        from modules.orbital_viewer.surface import extract_both, apply_analytical_normals
        molden_p = Path(__file__).resolve().parents[2] / "tests" / "data" / "water_def2tzvpp.molden"
        m_orb = parse_molden(molden_p)
        ev_orb = MOEvaluator(m_orb)
        g_orb = make_grid(m_orb.coords, quality="low")
        homo_i = m_orb.homo_index()
        surfs_2 = apply_analytical_normals(extract_both(ev_orb.values_on_grid(homo_i, g_orb), g_orb, 0.05), ev_orb, homo_i)
        surfs_1 = [s for s in surfs_2 if s.sign > 0][:1]
        w.canvas.set_orbital_surfaces(surfs_2, style="vmd_semi_rb", opacity=0.78)
        self.assertEqual(len(w.canvas._orbital_slots), 2)
        s_pos, s_neg = w.canvas._orbital_slots
        self.assertTrue(s_pos.is_phase_active and s_neg.is_phase_active)
        w.canvas.set_orbital_surfaces(surfs_1)
        self.assertTrue(s_pos.is_phase_active and not s_neg.is_phase_active)
        w.canvas.set_orbital_opacity(0.65)
        self.assertFalse(s_neg._back_pass.visible)
        w.canvas.set_orbital_surfaces(surfs_2)
        rgba_fbo = w.canvas.render_high_res(320, 240, transparent=True, supersample=1, enhance_detail=False)
        self.assertEqual(rgba_fbo.shape, (240, 320, 4))
        self.assertEqual(int(rgba_fbo[0, 0, 3]), 0)
        self.assertGreater(int(rgba_fbo[..., 3].max()), 150)
        w.canvas.clear_orbital_surfaces()
        self.assertFalse(w.canvas.has_orbitals)

        # COPT 任务结果识别 + 作业监控「主窗口 / 实时同步」选步跳帧与缺帧单次同步验证
        copt_step12 = """* O   R   C   A *
Program Version 6.1.1
|  1> ! B3LYP def2-SVP COPT
         *                GEOMETRY OPTIMIZATION CYCLE   1            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.000000
  H      0.757000    0.586000    0.000000
  H     -0.757000    0.586000    0.000000

FINAL SINGLE POINT ENERGY     -76.310000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         RMS gradient        0.0120000000            0.0001000000      NO
         MAX gradient        0.0250000000            0.0003000000      NO
         RMS step            0.0300000000            0.0020000000      NO
         MAX step            0.0500000000            0.0040000000      NO
         ........................................................
         *                GEOMETRY OPTIMIZATION CYCLE   2            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.050000
  H      0.760000    0.590000    0.050000
  H     -0.760000    0.590000    0.050000

FINAL SINGLE POINT ENERGY     -76.350000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0400000000            0.0000050000      NO
         RMS gradient        0.0020000000            0.0001000000      NO
         MAX gradient        0.0040000000            0.0003000000      NO
         RMS step            0.0050000000            0.0020000000      NO
         MAX step            0.0090000000            0.0040000000      NO
         ........................................................
"""
        copt_step3_extra = """         *                GEOMETRY OPTIMIZATION CYCLE   3            *
CARTESIAN COORDINATES (ANGSTROEM)
---------------------------------
  O      0.000000    0.000000    0.120000
  H      0.758000    0.587000    0.120000
  H     -0.758000    0.587000    0.120000

FINAL SINGLE POINT ENERGY     -76.365000000000
         ----------------------|Geometry convergence|-------------------------
         Item                value                   Tolerance       Converged
         Energy change      -0.0150000000            0.0000050000      YES
         RMS gradient        0.0000400000            0.0001000000      YES
         MAX gradient        0.0000800000            0.0003000000      YES
         RMS step            0.0006000000            0.0020000000      YES
         MAX step            0.0011000000            0.0040000000      YES
         ........................................................
                    *** THE OPTIMIZATION HAS CONVERGED ***
"""
        with tempfile.TemporaryDirectory() as td_copt:
            copt_p = Path(td_copt) / "B_Fp0003_COPT.out"
            copt_p.write_text(copt_step12, encoding="utf-8")
            w._show_job_monitor(str(copt_p))
            from modules.job_runner import JobRunnerWindow
            mon_win = next(cw for cw in reversed(w._child_windows) if isinstance(cw, JobRunnerWindow))
            try:
                # 点击「主窗口」打开 COPT 结果并等待异步载入完成
                mon_win.btn_open_3d.click()
                t_wait = time.monotonic()
                while time.monotonic() - t_wait < 4.0:
                    QApplication.processEvents()
                    doc_c = w._doc_by_path(str(copt_p))
                    if doc_c and doc_c.get("loaded") and "opt" in w._v2_priority_panel.available_tab_ids():
                        break
                    time.sleep(0.02)
                self.assertIn("opt", w._sync_result_actions())
                self.assertEqual(len(w._frames), 2)

                # 在监控界面点击第 1 步 → 主窗口自动切换到帧 0
                mon_win.select_opt_step(1)
                QApplication.processEvents()
                self.assertEqual(w._frame_idx, 0)
                self.assertAlmostEqual(float(w.canvas.coords[0, 2]), 0.00, places=3)

                # 未开启实时同步时磁盘新增第 3 步：在监控界面点击尚不存在于主窗口的第 3 步 → 自动同步一次并切到第 3 步
                copt_p.write_text(copt_step12 + copt_step3_extra, encoding="utf-8")
                st_c = copt_p.stat()
                os.utime(copt_p, ns=(st_c.st_atime_ns, st_c.st_mtime_ns + 5_000_000))
                mon_win._tick()
                self.assertFalse(mon_win._live_sync)
                self.assertEqual(len(w._frames), 2)

                mon_win.select_opt_step(3)
                t_wait2 = time.monotonic()
                while time.monotonic() - t_wait2 < 4.0:
                    QApplication.processEvents()
                    doc_c = w._doc_by_path(str(copt_p))
                    if doc_c and doc_c.get("loaded") and len(w._frames) == 3:
                        break
                    time.sleep(0.02)
                self.assertEqual(len(w._frames), 3)
                self.assertEqual(w._frame_idx, 2)
                self.assertAlmostEqual(float(w.canvas.coords[0, 2]), 0.12, places=3)
            finally:
                mon_win.close()
