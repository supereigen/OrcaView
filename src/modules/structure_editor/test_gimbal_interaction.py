"""Regression tests for the editor's W shortcut and transform previews."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QFocusEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget
from vispy.visuals.transforms import NullTransform

from . import gimbal
from .model import Atom, Structure
from .viewer import ViewerCanvas


def make_editor():
    editor = object.__new__(ViewerCanvas)
    editor.canvas = SimpleNamespace(native=QWidget(), update=Mock())
    editor._closed = False
    editor.struct = Structure([Atom("C", 1, 1, 0), Atom("H", 3, 1, 0), Atom("O", 8, 6, 0)])
    editor.np = np
    editor._sync()
    editor._selected = [0, 1]
    editor._hidden = set()
    editor._tool_mode = "box"
    editor._place_mode = editor._atom_tool = editor.measure_mode = None
    editor.measure_picks = []
    editor._gimbal_drag = editor._live_snapshot = None
    editor._history, editor._future = [], []
    editor._marks = []
    editor._status = Mock()
    editor._update_gimbal = Mock()
    editor._refresh_builder = Mock()
    editor._refresh_atom_groups = Mock()
    editor._recenter = Mock()
    editor._rebuild = Mock()
    editor._draw_gimbal = Mock()
    return editor


class GimbalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_short_taps_and_long_press_restore_the_previous_mode(self):
        editor = make_editor()
        canvas = editor.canvas.native
        editor._setup_gimbal_shortcut()

        with patch.object(gimbal, "monotonic", side_effect=[1.0, 1.1, 2.0, 2.1]):
            QTest.keyClick(canvas, Qt.Key_W)
            self.assertTrue(editor.gimbal_active())
            QTest.keyClick(canvas, Qt.Key_W)
            self.assertFalse(editor.gimbal_active())
        self.assertEqual(editor._tool_mode, "box")

        editor._place_mode = "ring"
        with patch.object(gimbal, "monotonic", side_effect=[3.0, 3.4]):
            QTest.keyPress(canvas, Qt.Key_W)
            self.assertTrue(editor.gimbal_active())
            for kind in (QEvent.KeyRelease, QEvent.KeyPress):
                QApplication.sendEvent(canvas, QKeyEvent(kind, Qt.Key_W, Qt.NoModifier, "w", True))
                self.assertTrue(editor.gimbal_active())
            QTest.keyRelease(canvas, Qt.Key_W)
        self.assertFalse(editor.gimbal_active())
        self.assertEqual(editor._place_mode, "ring")
        self.assertEqual(editor._selected, [0, 1])

        editor._activate_gimbal()
        with patch.object(gimbal, "monotonic", side_effect=[4.0, 4.4]):
            QTest.keyPress(canvas, Qt.Key_W)
            self.assertTrue(editor.gimbal_active())
            QTest.keyRelease(canvas, Qt.Key_W)
        self.assertTrue(editor.gimbal_active())

    def test_focus_loss_releases_momentary_mode(self):
        editor = make_editor()
        canvas = editor.canvas.native
        editor._setup_gimbal_shortcut()
        QTest.keyPress(canvas, Qt.Key_W, Qt.ControlModifier)
        QTest.keyRelease(canvas, Qt.Key_W, Qt.ControlModifier)
        self.assertFalse(editor.gimbal_active())
        QTest.keyPress(canvas, Qt.Key_W)
        self.assertTrue(editor.gimbal_active())
        QApplication.sendEvent(canvas, QFocusEvent(QEvent.FocusOut))
        QTest.keyRelease(canvas, Qt.Key_W)
        self.assertFalse(editor.gimbal_active())
        self.assertEqual(editor._tool_mode, "box")

    def test_rigid_drag_reuses_mesh_and_commits_once(self):
        editor = make_editor()
        editor._selected = []
        editor._activate_gimbal()
        mesh = SimpleNamespace(transform=NullTransform())
        editor._molecule_meshes = lambda: [mesh]
        editor._gimbal_pick = lambda _: ("translate", 0, np.array([4.0, 0]))
        before = editor._coords.copy()

        with patch.object(editor.struct, "bonds", wraps=editor.struct.bonds) as bonds:
            for total_translation in (2, 4):
                editor._gimbal_geometry = editor._coords.mean(axis=0), 1, editor.struct.n_atoms
                editor._gimbal_press((0, 0))
                editor._gimbal_move((4, 0))
                editor._gimbal_move((8, 0))
                self.assertEqual(len(editor._history), total_translation // 2 - 1)
                np.testing.assert_allclose([a.position for a in editor.struct.atoms], editor._coords)
                editor._gimbal_release()
                np.testing.assert_allclose(editor._coords, before + [total_translation, 0, 0])
                np.testing.assert_allclose(mesh.transform.map(before)[:, :3], editor._coords)
            bonds.assert_not_called()
        editor._rebuild.assert_not_called()
        self.assertEqual(editor._selected, [])
        self.assertEqual(len(editor._history), 2)
        editor._undo()
        np.testing.assert_allclose(editor._coords, before + [2, 0, 0])

    def test_subset_rotation_commits_coordinates_and_guides_together(self):
        editor = make_editor()
        editor._activate_gimbal()
        mesh = SimpleNamespace(visible=True)
        editor._molecule_meshes = lambda: [mesh]
        editor._display_bonds = editor.struct.bonds()
        editor.struct.add_open_valences(0, [(1, 0, 0)])
        editor._gimbal_geometry = editor._coords[:2].mean(axis=0), 1, 2
        editor._gimbal_pick = lambda _: ("rotate", 2, np.array([1.0, 0]))
        editor.scene = SimpleNamespace(visuals=SimpleNamespace(Markers=lambda **_: Mock(), Line=lambda **_: Mock()))
        editor.view = SimpleNamespace(scene=object())
        before = editor._coords.copy()

        editor._gimbal_press((0, 0))
        editor._gimbal_move((np.pi / 2, 0))
        self.assertFalse(mesh.visible)
        self.assertEqual(editor.struct.bond_sites[0][1], (1, 0, 0))
        np.testing.assert_allclose([a.position for a in editor.struct.atoms], before)
        editor._rebuild.assert_not_called()

        editor._gimbal_release()
        self.assertTrue(mesh.visible)
        editor._rebuild.assert_called_once()
        self.assertEqual(len(editor._history), 1)
        np.testing.assert_allclose(editor._coords, [[2, 0, 0], [2, 2, 0], before[2]], atol=1e-12)
        np.testing.assert_allclose(editor.struct.bond_sites[0][1], [0, 1, 0], atol=1e-12)


class ModifierMouseTests(unittest.TestCase):
    """GaussView 6 风格鼠标修饰键回归测试（Shift 平移 / Ctrl Z轴旋转缩放 / Alt 单片段操作）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_two_frag_editor(self):
        editor = make_editor()
        # 两个未成键片段：frag A = 原子 0,1 (C-H @ x=0..1.1)，frag B = 原子 2,3 (O-H @ x=10..11)
        editor.struct = Structure([
            Atom("C", 0.0, 0.0, 0.0),
            Atom("H", 1.1, 0.0, 0.0),
            Atom("O", 10.0, 0.0, 0.0),
            Atom("H", 11.0, 0.0, 0.0),
        ])
        editor._sync()
        editor._display_bonds = editor.struct.bonds()
        editor._selected = []
        editor._tool_mode = "rotate"
        editor._drag_kind = editor._drag_last = editor._press_pos = editor._press_button = None
        editor._press_ctrl = editor._press_alt = False
        editor._frag_state = None
        editor._gimbal_preview = None
        editor._grabbed = False
        editor.canvas = SimpleNamespace(native=QWidget(), size=(800, 600), update=Mock())
        editor._clear_hover = Mock()
        editor._update_hover = Mock()
        editor._gimbal_hover = Mock(return_value=False)
        editor._click_select = Mock()
        editor._pan = Mock()
        editor._rotate = Mock()
        editor._roll = Mock()
        editor._zoom_at = Mock()
        editor._notify_symmetry_geometry_changed = Mock()
        editor._molecule_meshes = lambda: [SimpleNamespace(visible=True)]
        editor.scene = SimpleNamespace(visuals=SimpleNamespace(Markers=lambda **_: Mock(), Line=lambda **_: Mock()))
        editor.view = SimpleNamespace(scene=object())
        editor._draw_sel_overlay = Mock()
        editor._clear_sel_overlay = Mock()
        editor._draw_selection = Mock()
        editor._describe_selection = Mock()
        editor._sel_mode = None
        editor._sel_rect = None
        editor._sel_lasso = []
        editor._mesh_atoms = None
        # 映射：frag A 靠近 (100, 100)，frag B 靠近 (500, 100)
        editor._screen_positions = lambda: [(0, 100.0, 100.0), (1, 130.0, 100.0), (2, 500.0, 100.0), (3, 530.0, 100.0)]
        return editor

    def test_shift_left_drag_pans_even_in_box_mode(self):
        editor = self._make_two_frag_editor()
        editor._tool_mode = "box"
        # 1) 空白处无选区：即使在框选模式下，Shift+左键仍平移整体视图
        editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Shift",)))
        self.assertEqual(editor._drag_kind, "pan")
        editor._on_mouse_move(SimpleNamespace(pos=(340, 320), buttons=[1], modifiers=("Shift",)))
        editor._pan.assert_called_once_with((340, 320), (300, 300))
        editor._on_mouse_release(SimpleNamespace(button=1, pos=(340, 320), modifiers=("Shift",)))
        self.assertIsNone(editor._drag_kind)

        # 2) 光标直接指到 frag A (100, 100)：Shift+左键仅平移孤立分子 frag A（frag B 不动）
        before = editor._coords.copy()
        with patch("vendor.orcaview.camera.screen_to_world_delta", return_value=np.array([1.5, -0.5, 0.0])):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(102, 100), modifiers=("Shift",)))
            self.assertEqual(editor._drag_kind, "frag_translate")
            editor._on_mouse_move(SimpleNamespace(pos=(142, 120), buttons=[1], modifiers=("Shift",)))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(142, 120), modifiers=("Shift",)))
        np.testing.assert_allclose(editor._coords[:2], before[:2] + [1.5, -0.5, 0.0], atol=1e-12)
        np.testing.assert_allclose(editor._coords[2:], before[2:], atol=1e-12)
        editor._undo()
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

        # 3) 选中原子 2（frag B）并在空白处 Shift+左键：仅平移所属孤立分子 frag B
        editor._selected = [2]
        with patch("vendor.orcaview.camera.screen_to_world_delta", return_value=np.array([-2.0, 1.0, 0.0])):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Shift",)))
            self.assertEqual(editor._drag_kind, "frag_translate")
            editor._on_mouse_move(SimpleNamespace(pos=(260, 280), buttons=[1], modifiers=("Shift",)))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(260, 280), modifiers=("Shift",)))
        np.testing.assert_allclose(editor._coords[:2], before[:2], atol=1e-12)
        np.testing.assert_allclose(editor._coords[2:], before[2:] + [-2.0, 1.0, 0.0], atol=1e-12)

    def test_ctrl_left_clicks_select_and_horizontal_drag_rolls_without_zoom(self):
        self.assertFalse(hasattr(ViewerCanvas, "_roll_and_zoom"), "ViewerCanvas 不得残留废弃的 _roll_and_zoom")

        editor = self._make_two_frag_editor()
        # Ctrl + 单击（位移 <= 7px）保留多选
        editor._on_mouse_press(SimpleNamespace(button=1, pos=(100, 100), modifiers=("Control",)))
        editor._on_mouse_move(SimpleNamespace(pos=(102, 101), buttons=[1], modifiers=("Control",)))
        editor._on_mouse_release(SimpleNamespace(button=1, pos=(102, 101), modifiers=("Control",)))
        editor._click_select.assert_called_once()
        editor._zoom_at.assert_not_called()
        editor._rotate.assert_not_called()
        editor._roll.assert_not_called()

        # 空白处无选区时 Ctrl + 鼠标左右拖动：整体视图 2D 滚转（严格禁用上下缩放）
        editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Control",)))
        editor._on_mouse_move(SimpleNamespace(pos=(340, 330), buttons=[1], modifiers=("Control",)))
        self.assertEqual(editor._drag_kind, "ctrl_roll")
        editor._roll.assert_called_once_with(40)
        editor._zoom_at.assert_not_called()
        editor._rotate.assert_not_called()
        # 纯上下移动（dx=0, dy=60）：既不缩放也不滚转
        editor._roll.reset_mock()
        editor._on_mouse_move(SimpleNamespace(pos=(340, 390), buttons=[1], modifiers=("Control",)))
        editor._roll.assert_not_called()
        editor._zoom_at.assert_not_called()
        editor._on_mouse_release(SimpleNamespace(button=1, pos=(340, 390), modifiers=("Control",)))
        editor._zoom_at.assert_not_called()

        # 光标直接指到 frag A (100, 100) 时 Ctrl+左键拖动：仅平面内滚转 frag A（frag B 不动）
        before = editor._coords.copy()
        axes = (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))
        with patch("vendor.orcaview.camera.screen_axes_world", return_value=axes):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(100, 100), modifiers=("Control",)))
            editor._on_mouse_move(SimpleNamespace(pos=(140, 130), buttons=[1], modifiers=("Control",)))
            self.assertEqual(editor._drag_kind, "frag_roll")
            mid = editor._coords.copy()
            # 确认触发 frag_roll 提交后 frag A 旋转且 frag B 不变
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(140, 130), modifiers=("Control",)))
        np.testing.assert_allclose(editor._coords[2:], before[2:], atol=1e-12)
        self.assertGreater(float(np.linalg.norm(editor._coords[:2] - before[:2])), 0.1)
        editor._undo()
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

        # 选中原子 2（frag B）并在空白处 Ctrl+左键拖动：仅滚转所属孤立分子 frag B
        editor._selected = [2]
        with patch("vendor.orcaview.camera.screen_axes_world", return_value=axes):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Control",)))
            editor._on_mouse_move(SimpleNamespace(pos=(340, 300), buttons=[1], modifiers=("Control",)))
            self.assertEqual(editor._drag_kind, "frag_roll")
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(340, 300), modifiers=("Control",)))
        np.testing.assert_allclose(editor._coords[:2], before[:2], atol=1e-12)
        self.assertGreater(float(np.linalg.norm(editor._coords[2:] - before[2:])), 0.1)

        # 单独按 Alt + 左键（非 Ctrl+Alt 也非 Alt+Shift）不得旋转片段或移动原子
        before = editor._coords.copy()
        editor._on_mouse_press(SimpleNamespace(button=1, pos=(515, 100), modifiers=("Alt",)))
        self.assertIsNone(editor._drag_kind)
        self.assertIsNone(editor._frag_state)
        editor._on_mouse_move(SimpleNamespace(pos=(575, 120), buttons=[1], modifiers=("Alt",)))
        editor._on_mouse_release(SimpleNamespace(button=1, pos=(575, 120), modifiers=("Alt",)))
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

    def test_alt_shift_drag_moves_single_atom_only_when_directly_on_atom(self):
        editor = self._make_two_frag_editor()
        before = editor._coords.copy()
        # 1) 空白处 Alt+Shift+左键：必须完全无效果（不移动原子，也不平移画布）
        editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Alt", "Shift")))
        self.assertIsNone(editor._drag_kind)
        self.assertIsNone(editor._frag_state)
        editor._on_mouse_move(SimpleNamespace(pos=(340, 320), buttons=[1], modifiers=("Alt", "Shift")))
        editor._on_mouse_release(SimpleNamespace(button=1, pos=(340, 320), modifiers=("Alt", "Shift")))
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)
        editor._pan.assert_not_called()

        # 2) 正对原子 0 (100, 100) 时 Alt+Shift+左键拖动：仅移动原子 0，同片段原子 1 与其他分子纹丝不动
        with patch("vendor.orcaview.camera.screen_to_world_delta", return_value=np.array([2.0, -1.0, 0.0])):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(102, 100), modifiers=("Alt", "Shift")))
            self.assertEqual(editor._drag_kind, "atom_translate")
            editor._on_mouse_move(SimpleNamespace(pos=(142, 120), buttons=[1], modifiers=("Alt", "Shift")))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(142, 120), modifiers=("Alt", "Shift")))

        np.testing.assert_allclose(editor._coords[0], before[0] + [2.0, -1.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(editor._coords[1:], before[1:], atol=1e-12)
        self.assertEqual(len(editor._history), 1)
        editor._undo()
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

    def test_ctrl_alt_drag_rotates_only_isolated_molecule_in_region(self):
        editor = self._make_two_frag_editor()
        before = editor._coords.copy()
        axes = (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))

        # 1) 空白区域 Ctrl+Alt+左键拖动：无效果
        with patch("vendor.orcaview.camera.screen_axes_world", return_value=axes):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(300, 300), modifiers=("Alt", "Control")))
            self.assertIsNone(editor._drag_kind)
            self.assertIsNone(editor._frag_state)
            editor._on_mouse_move(SimpleNamespace(pos=(360, 300), buttons=[1], modifiers=("Alt", "Control")))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(360, 300), modifiers=("Alt", "Control")))
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

        # 2) 光标落在 frag B (500..530, 100) 区域内：Ctrl+Alt+左键单独 3D 旋转整个孤立分子 frag B
        with patch("vendor.orcaview.camera.screen_axes_world", return_value=axes):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(515, 100), modifiers=("Alt", "Control")))
            self.assertEqual(editor._drag_kind, "frag_rotate")
            editor._on_mouse_move(SimpleNamespace(pos=(575, 120), buttons=[1], modifiers=("Alt", "Control")))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(575, 120), modifiers=("Alt", "Control")))
        np.testing.assert_allclose(editor._coords[:2], before[:2], atol=1e-12)
        self.assertGreater(float(np.linalg.norm(editor._coords[2:] - before[2:])), 0.1)

        # 3) 光标落在 frag A 区域内：Ctrl+Alt+左键仅旋转 frag A，frag B 保持不变
        mid = editor._coords.copy()
        with patch("vendor.orcaview.camera.screen_axes_world", return_value=axes):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(115, 100), modifiers=("Alt", "Control")))
            self.assertEqual(editor._drag_kind, "frag_rotate")
            editor._on_mouse_move(SimpleNamespace(pos=(175, 115), buttons=[1], modifiers=("Alt", "Control")))
            editor._on_mouse_release(SimpleNamespace(button=1, pos=(175, 115), modifiers=("Alt", "Control")))
        np.testing.assert_allclose(editor._coords[2:], mid[2:], atol=1e-12)
        self.assertGreater(float(np.linalg.norm(editor._coords[:2] - mid[:2])), 0.1)

    def test_roll_around_pivot_keeps_pivot_screen_position_fixed(self):
        import vispy
        vispy.use("pyside6")
        from vispy import scene
        from vendor.orcaview.camera import QuatTurntableCamera, roll_around_pivot

        c = scene.SceneCanvas(size=(400, 400), show=False)
        v = c.central_widget.add_view()
        v.camera = QuatTurntableCamera(fov=0.0)
        v.camera.center = (1.5, -0.8, 0.4)
        v.camera.scale_factor = 12.0
        pivot = np.array([2.2, 0.5, -0.3])
        q0 = v.scene.transform.map(pivot)
        px0 = q0[:2] / q0[3]
        roll_around_pivot(v, pivot, -25.0)
        q1 = v.scene.transform.map(pivot)
        px1 = q1[:2] / q1[3]
        np.testing.assert_allclose(px1, px0, atol=1e-3)
        c.close()

    def test_tiny_scale_screen_axes_and_perspective_pivot_accuracy(self):
        import vispy
        vispy.use("pyside6")
        from vispy import scene
        from vendor.orcaview.camera import QuatTurntableCamera, rotate_around_pivot, screen_axes_world

        c = scene.SceneCanvas(size=(400, 300), show=False)
        v = c.central_widget.add_view()
        v.camera = QuatTurntableCamera(fov=0.0, yaw=40.0, pitch=-20.0)
        v.camera.scale_factor = 10.0
        r_ref, u_ref, o_ref = screen_axes_world(v)
        # 极小 scale_factor 下仍应给出完全一致的正交屏幕基，无 1e-12 奇点退化
        v.camera.scale_factor = 1e-15
        r_tiny, u_tiny, o_tiny = screen_axes_world(v)
        np.testing.assert_allclose(r_tiny, r_ref, atol=1e-12)
        np.testing.assert_allclose(u_tiny, u_ref, atol=1e-12)
        np.testing.assert_allclose(o_tiny, o_ref, atol=1e-12)

        # 透视相机下绕枢轴旋转，枢轴屏幕坐标保持不变
        v2 = c.central_widget.add_view()
        v2.camera = QuatTurntableCamera(fov=25.0, yaw=30.0, pitch=-15.0)
        v2.camera.center = (1.0, -0.5, 0.2)
        v2.camera.scale_factor = 12.0
        pivot = np.array([1.6, 0.4, -0.2])
        q0 = v2.scene.transform.map(pivot)
        px0 = q0[:2] / q0[3]
        rotate_around_pivot(v2, pivot, -18.0, 10.0)
        q1 = v2.scene.transform.map(pivot)
        px1 = q1[:2] / q1[3]
        np.testing.assert_allclose(px1, px0, atol=1e-2)
        c.close()

    def test_frag_drag_aborted_on_undo_secondary_button_ignored_and_live_snapshot_cleared(self):
        editor = self._make_two_frag_editor()
        editor._end_drag = Mock()
        editor._release_grab = Mock()
        editor._measure_panel = None
        before = editor._coords.copy()

        # 1) Alt 片段拖拽途中触发 Ctrl+Z（或 FocusOut）：必须中止 _frag_state 而不越界崩溃
        with patch("vendor.orcaview.camera.screen_to_world_delta", return_value=np.array([1.0, 0.0, 0.0])):
            editor._on_mouse_press(SimpleNamespace(button=1, pos=(105, 100), modifiers=("Alt", "Shift")))
            self.assertIsNotNone(editor._frag_state)
            # 拖拽中松开右键（次要按钮）：不应打断或提交片段拖拽
            editor._on_mouse_release(SimpleNamespace(button=2, pos=(120, 100), modifiers=()))
            self.assertIsNotNone(editor._frag_state)
            # 此时按撤销：中止拖拽并清掉 _frag_state
            editor._undo()
            self.assertIsNone(editor._frag_state)
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)

        # 2) _mutate 前先落盘 _live_snapshot，且 _load_path 清空 _live_snapshot
        editor._live_snapshot = editor.struct.copy()
        editor._live_was_dirty = False
        editor._mutate("测试编辑", lambda: editor.struct.set_position(0, 0.5, 0.0, 0.0))
        self.assertIsNone(editor._live_snapshot)
        self.assertEqual(len(editor._history), 2)

        # 3) 对称约束激活时，整分子万向节释放必须强制 rebuild=True
        editor._selected = []
        editor._activate_gimbal()
        mesh = SimpleNamespace(transform=NullTransform())
        editor._molecule_meshes = lambda: [mesh]
        editor._gimbal_pick = lambda _: ("translate", 0, np.array([4.0, 0]))
        editor._gimbal_geometry = editor._coords.mean(axis=0), 1, editor.struct.n_atoms
        editor._symmetry_session = SimpleNamespace(
            is_constraining=lambda: True,
            constrain_coords=lambda _s, _o, new: new,
        )
        editor._rebuild.reset_mock()
        editor._gimbal_press((0, 0))
        editor._gimbal_move((4, 0))
        editor._gimbal_release()
        editor._rebuild.assert_called_once()

    def test_gimbal_math_frames_pivots_planar_and_angular_sweep(self):
        from . import gimbal_math as gm

        # 1) 屏幕尺寸自适应半径（缩放不变性）与离屏兜底
        pts = np.array([[0.0, 0.0, 0.0], [1.5, 0.0, 0.0], [0.0, 2.0, 0.0]])
        r_close = gm.compute_gizmo_radius(pts, pts.mean(axis=0), px_per_ang=160.0, target_px=80.0)
        r_far = gm.compute_gizmo_radius(pts, pts.mean(axis=0), px_per_ang=20.0, target_px=80.0)
        self.assertAlmostEqual(r_close, 0.5, places=6)
        self.assertAlmostEqual(r_far, 4.0, places=6)

        # 2) 局部坐标系（单原子成键 / 双原子键轴 / 三原子 PCA 右手正交基）
        b2 = gm.compute_frame_basis(pts, [0, 1], frame="local")
        np.testing.assert_allclose(b2[0], [1.0, 0.0, 0.0], atol=1e-12)
        self.assertAlmostEqual(float(np.linalg.det(b2)), 1.0, places=12)

        b1 = gm.compute_frame_basis(pts, [0], bonds=[(0, 2)], frame="local")
        np.testing.assert_allclose(b1[0], [0.0, 1.0, 0.0], atol=1e-12)
        self.assertAlmostEqual(float(np.linalg.det(b1)), 1.0, places=12)

        b3 = gm.compute_frame_basis(pts, [0, 1, 2], frame="local")
        np.testing.assert_allclose(b3 @ b3.T, np.eye(3), atol=1e-12)
        self.assertAlmostEqual(float(np.linalg.det(b3)), 1.0, places=12)

        # 3) 平面 2x2 解算 + 侧视奇异保护
        du, dv = gm.solve_planar_delta(np.array([30.0, -20.0]), np.array([10.0, 0.0]), np.array([0.0, -10.0]))
        self.assertAlmostEqual(du, 3.0, places=9)
        self.assertAlmostEqual(dv, 2.0, places=9)
        self.assertEqual(gm.solve_planar_delta(np.array([10.0, 0.0]), np.array([10.0, 0.0]), np.array([10.0, 0.1])), (0.0, 0.0))

        # 4) 连续角扫描（跨越 180° 不跳变，含屏幕 Y-down 右手系符号）+ 侧视切向回退
        center_px = np.array([100.0, 100.0])
        axis_z = np.array([0.0, 0.0, 1.0])
        total, ang = gm.compute_ring_rotation_step(center_px + [40.0, 0.0], center_px, None, 0.0, axis_z, axis_z)
        self.assertAlmostEqual(total, 0.0, places=9)
        for deg_target in (60.0, 120.0, 180.0, 240.0):
            rad = np.radians(deg_target)
            pos = center_px + np.array([40.0 * np.cos(rad), -40.0 * np.sin(rad)])
            total, ang = gm.compute_ring_rotation_step(pos, center_px, ang, total, axis_z, axis_z)
            self.assertAlmostEqual(total, deg_target, places=6)

        # 侧视回退（axis 垂直于 view_out）
        g_deg, g_ang = gm.compute_ring_rotation_step(
            np.array([120.0, 100.0]), center_px, None, 0.0,
            np.array([1.0, 0.0, 0.0]), axis_z,
            start_px=np.array([100.0, 100.0]), tangent_px=np.array([20.0 / (np.pi / 2), 0.0]),
        )
        self.assertAlmostEqual(g_deg, 90.0, places=6)
        self.assertIsNone(g_ang)

        # 5) 圆锥 / 平面块 / 扇形几何尺寸校验
        cv, cf = gm.build_cone_mesh(np.array([0, 0, 1.0]), np.array([0, 0, 0.0]), 0.2, segments=12)
        self.assertEqual(cv.shape, (14, 3))
        self.assertEqual(cf.shape, (24, 3))
        sv, sf, sr = gm.build_rotation_sector(np.zeros(3), 1.0, np.eye(3), 2, np.array([1, 0, 0.0]), 90.0)
        self.assertGreater(len(sf), 0)
        self.assertEqual(sv.shape[1], 3)
        self.assertEqual(sr.shape[1], 3)

    def test_gimbal_plane_drag_snap_angular_sweep_and_panel_apply(self):
        from . import gimbal_math as gm
        from .triad_popover import TriadInlinePopover

        editor = make_editor()
        editor._selected = [0, 1]
        editor._display_bonds = editor.struct.bonds()
        editor._activate_gimbal()
        mesh = SimpleNamespace(visible=True, transform=NullTransform())
        editor._molecule_meshes = lambda: [mesh]
        editor.scene = SimpleNamespace(visuals=SimpleNamespace(Markers=lambda **_: Mock(), Line=lambda **_: Mock()))
        editor.view = SimpleNamespace(scene=object())

        # 1) 化学键对齐：局部 Z 轴严格对齐键向量，原点位于键中点
        self.assertTrue(editor.align_gimbal_to_bond(0, 1))
        np.testing.assert_allclose(editor._gimbal_custom_pivot, [2.0, 1.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(editor._gimbal_custom_basis[2], [1.0, 0.0, 0.0], atol=1e-12)
        self.assertAlmostEqual(float(np.linalg.det(editor._gimbal_custom_basis)), 1.0, places=12)

        # 2) Alt+单击原子核吸附：仅移枢轴，不改变选区或原子坐标
        before = editor._coords.copy()
        self.assertTrue(editor.align_gimbal_to_atom(2))
        np.testing.assert_allclose(editor._gimbal_custom_pivot, [8.0, 6.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)
        self.assertEqual(editor._selected, [0, 1])
        editor.reset_gimbal_anchor()

        # 3) 离轨无级 vs 在轨磁吸（无需快捷键）
        v_free, s_free, _ = gm.evaluate_linear_snap(1.427, dist_px=25.0, px_per_ang=80.0)
        v_snap, s_snap, _ = gm.evaluate_linear_snap(1.427, dist_px=10.0, px_per_ang=80.0)
        self.assertFalse(s_free)
        self.assertAlmostEqual(v_free, 1.427, places=6)
        self.assertTrue(s_snap)
        self.assertAlmostEqual(v_snap, 1.4, places=6)
        # 30 px/Å 时标尺最小刻度为 0.2 Å，磁吸步进必须与可见刻度严格一致
        v_30, s_30, step_30 = gm.evaluate_linear_snap(0.55, dist_px=8.0, px_per_ang=30.0)
        self.assertTrue(s_30)
        self.assertAlmostEqual(step_30, 0.2, places=6)
        self.assertAlmostEqual(v_30, 0.6, places=6)

        a_free, as_free, _ = gm.evaluate_angular_snap(43.7, dist_px=30.0, ring_radius_px=76.0)
        a_snap, as_snap, _ = gm.evaluate_angular_snap(43.7, dist_px=8.0, ring_radius_px=76.0)
        self.assertFalse(as_free)
        self.assertAlmostEqual(a_free, 43.7, places=6)
        self.assertTrue(as_snap)
        self.assertAlmostEqual(a_snap, 45.0, places=6)

        # 4) 4px 拖拽死区：位移 < 4px 绝不改坐标、不产生 Undo
        editor._gimbal_geometry = editor._coords[:2].mean(axis=0), 1.0, 2
        editor._gimbal_basis = np.eye(3)
        editor._gimbal_pick = lambda _: ("translate", 0, {
            "vec": np.array([100.0, 0.0]), "center_px": np.array([100.0, 100.0]), "tip_px": np.array([170.0, 100.0]),
        })
        editor._gimbal_press((120.0, 100.0))
        editor._gimbal_move((122.5, 100.5))  # < 4 px deadzone
        editor._gimbal_release()
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)
        self.assertEqual(len(editor._history), 0)

        # 5) 280ms 窗口内双击同一子部件 -> 取消预备拖拽，原位弹出 TriadInlinePopover（相对/绝对/实时预览/Esc回滚/Enter单步撤销）
        editor._gimbal_last_click = None
        editor._gimbal_press((120.0, 100.0))
        editor._gimbal_release()
        res = editor._gimbal_press((121.0, 100.0))
        self.assertEqual(res, "popover")
        pop = editor._gimbal_popover
        self.assertIsInstance(pop, TriadInlinePopover)
        # 刚打开原位浮窗尚未输入时，原始分子网格必须保持可见（绝不闪烁消失）
        self.assertTrue(mesh.visible)
        # 预览非累加：先输 1.0 再改 1.5 -> Enter 提交严格 +1.5 Å
        pop._edits[0].setText("1.0")
        pop._edits[0].setText("1.5")
        pop.commit()
        np.testing.assert_allclose(editor._coords[:2], before[:2] + [1.5, 0.0, 0.0], atol=1e-12)
        np.testing.assert_allclose(editor._coords[2], before[2], atol=1e-12)
        self.assertEqual(len(editor._history), 1)

        # 6) 中心球原位输入：绝对坐标模式移动枢轴质心至 (0.0, 0.0, 3.20)，及 Esc 取消零污染
        mid = editor._coords.copy()
        editor._gimbal_geometry = editor._coords[:2].mean(axis=0), 1.0, 2
        pop2 = editor._open_triad_popover(("free", -1, {}), (100.0, 100.0))
        pop2.set_abs_mode(True)
        pop2._edits[0].setText("0.0")
        pop2._edits[1].setText("0.0")
        pop2._edits[2].setText("3.2")
        pop2.cancel()  # Esc 取消必须完整回滚，不写 Undo
        np.testing.assert_allclose(editor._coords, mid, atol=1e-12)
        self.assertEqual(len(editor._history), 1)

        pop3 = editor._open_triad_popover(("free", -1, {}), (100.0, 100.0))
        pop3.set_abs_mode(True)
        pop3._edits[0].setText("0.0")
        pop3._edits[1].setText("0.0")
        pop3._edits[2].setText("3.2")
        pop3.commit()
        np.testing.assert_allclose(editor._coords[:2].mean(axis=0), [0.0, 0.0, 3.2], atol=1e-9)
        self.assertEqual(len(editor._history), 2)

        # 7) Alt+拖拽仅移动万向节参考系，不改原子坐标、不写 Undo
        after_abs = editor._coords.copy()
        editor._gimbal_geometry = editor._coords[:2].mean(axis=0), 1.0, 2
        editor._gimbal_pick = lambda _: ("translate", 0, {
            "vec": np.array([10.0, 0.0]), "center_px": np.array([100.0, 100.0]), "tip_px": np.array([170.0, 100.0]),
        })
        editor._gimbal_press((120.0, 100.0), alt=True)
        editor._gimbal_move((150.0, 100.0))  # 30 px -> +3.0 Å (off-track: 24px from ruler)
        editor._gimbal_release()
        np.testing.assert_allclose(editor._coords, after_abs, atol=1e-12)
        self.assertEqual(len(editor._history), 2)
        self.assertIsNotNone(editor._gimbal_custom_pivot)
        np.testing.assert_allclose(editor._gimbal_custom_pivot, [3.0, 0.0, 3.2], atol=1e-6)

    def test_editor_external_pick_session_ordered_and_multi_restores_state(self):
        editor = self._make_two_frag_editor()
        editor._selected = [3]
        seen = []
        editor.begin_external_pick("ordered", 3, [], on_change=lambda lst: seen.append(list(lst)))
        self.assertEqual(editor._selected, [])

        # 点选顺序 2 -> 0 -> 1
        editor._pick = lambda pos, **kw: {100: 0, 130: 1, 500: 2}.get(int(pos[0]))
        ViewerCanvas._click_select(editor, (500, 100), ())
        ViewerCanvas._click_select(editor, (100, 100), ())
        ViewerCanvas._click_select(editor, (130, 100), ())
        self.assertEqual(seen[-1], [2, 0, 1])

        # 再点已选原子 0 取消
        ViewerCanvas._click_select(editor, (100, 100), ())
        self.assertEqual(seen[-1], [2, 1])

        # 结束会话后恢复原选区 [3]
        editor.end_external_pick()
        self.assertEqual(editor._selected, [3])

        # 多选模式支持框选追加
        seen.clear()
        editor.begin_external_pick("multi", None, [2], on_change=lambda lst: seen.append(list(lst)))
        editor._sel_rect = (90, 90, 140, 110)
        editor._select_box(())
        self.assertEqual(seen[-1], [2, 0, 1])
        editor.end_external_pick()
        self.assertEqual(editor._selected, [3])

        # 万向节激活期间进入/退出外部点选，退出万向节后仍恢复原工具模式 ("box")
        editor._tool_mode = "box"
        editor._activate_gimbal()
        self.assertTrue(editor.gimbal_active())
        editor.begin_external_pick("ordered", 2, [])
        self.assertFalse(editor.gimbal_active())
        editor.end_external_pick()
        self.assertTrue(editor.gimbal_active())
        editor._deactivate_gimbal(restore_mode=True)
        self.assertEqual(editor._tool_mode, "box")


class TriadUpgradeTests(unittest.TestCase):
    """覆盖万向节升级 4 项核心改动（三色轴、单击聚焦+键盘滚轮直键、按需外环+18/22°迟滞接管、守轴与方向一致）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _make_projected_editor(self, *, view_axes=None):
        """构造带线性正交投影与真实 TriadOverlay 的测试编辑器。"""
        editor = make_editor()
        editor.struct = Structure([
            Atom("C", 0.0, 0.0, 0.0),
            Atom("H", 0.0, 1.5, 0.0),
            Atom("O", 0.0, 0.0, 2.0),
        ])
        editor._sync()
        editor._display_bonds = editor.struct.bonds()
        editor._selected = []
        editor._hovered_atom = None
        editor._zoom_at = Mock()
        editor._draw_selection = Mock()
        editor._describe_selection = Mock()
        editor._clear_hover = Mock()
        editor._update_hover = Mock()
        editor._molecule_meshes = lambda: [SimpleNamespace(transform=NullTransform(), visible=True)]
        editor.canvas = SimpleNamespace(native=QWidget(), size=(600, 600), update=Mock())
        editor.canvas.native.resize(600, 600)
        # 还原真实 _update_gimbal / _draw_gimbal 以测试完整 Overlay 状态流
        editor._update_gimbal = ViewerCanvas._update_gimbal.__get__(editor, ViewerCanvas)
        editor._draw_gimbal = ViewerCanvas._draw_gimbal.__get__(editor, ViewerCanvas)

        va_box = [view_axes or (
            np.array([1.0, 0.0, 0.0]),
            np.array([0.0, 1.0, 0.0]),
            np.array([0.0, 0.0, 1.0]),
        )]
        editor._test_va_box = va_box
        editor._gimbal_view_axes = lambda: va_box[0]

        def _proj(pts):
            vr, vu, vo = va_box[0]
            arr = np.asarray(pts, dtype=np.float64)
            single = (arr.ndim == 1)
            if single:
                arr = arr[None, :]
            ppa = 50.0
            sx = 300.0 + (arr @ vr) * ppa
            sy = 300.0 - (arr @ vu) * ppa
            sz = -(arr @ vo) * ppa
            out = np.column_stack((sx, sy, sz))
            return out[0] if single else out

        editor._gimbal_project_3d = _proj
        return editor

    def test_mod1_tricolor_palette_and_overlay_paint_all_states(self):
        from PySide6.QtGui import QImage, QPainter
        from . import triad_overlay as tov

        self.assertEqual(tov.AXIS_PALETTE[0]["idle"].name().upper(), "#E5484D")
        self.assertEqual(tov.AXIS_PALETTE[0]["hi"].name().upper(), "#FF6369")
        self.assertEqual(tov.AXIS_PALETTE[1]["idle"].name().upper(), "#30A46C")
        self.assertEqual(tov.AXIS_PALETTE[1]["hi"].name().upper(), "#3DD68C")
        self.assertEqual(tov.AXIS_PALETTE[2]["idle"].name().upper(), "#0090FF")
        self.assertEqual(tov.AXIS_PALETTE[2]["hi"].name().upper(), "#52A9FF")
        self.assertEqual(tov.COLOR_OUTER_NEUTRAL.name().upper(), "#E2E8F0")
        self.assertAlmostEqual(tov.TRIAD_FOCUS_DIM_ALPHA, 0.18, places=6)

        editor = self._make_projected_editor()
        editor._activate_gimbal()
        ov = editor._triad_overlay
        self.assertIsNotNone(ov)

        # 离屏 QImage 实绘：验证常态（无外环）、分支 A 聚焦 3D 环、分支 B 同色代理外环+0°切线箭头均无异常
        for sel_part, va in (
            (None, (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))),
            (("rotate", 2), (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))),
            (("rotate", 0), (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))),
            (("plane", 2), (np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0]))),
        ):
            editor._test_va_box[0] = va
            editor._gimbal_selected_part = sel_part
            editor._gimbal_proxy_axis = None
            editor._gimbal_proxy_mode = None
            editor._update_gimbal()
            img = QImage(600, 600, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(0)
            p = QPainter(img)
            try:
                ov._paint_triad(p, ov._state)
            finally:
                p.end()

    def test_mod2_single_click_focus_keyboard_wheel_and_digit_popover(self):
        from vispy import keys
        from .triad_popover import TriadInlinePopover

        editor = self._make_projected_editor()
        editor._activate_gimbal()
        before = editor._coords.copy()
        layout = editor._triad_cache
        x_tip = layout["arrows"][0]["tip_px"]
        x_mid = 0.5 * (layout["center_px"] + x_tip)

        # 1) 单击 X 轴箭头（< 4px）：仅聚焦 selected_part=("translate", 0)，不改坐标不写 Undo
        with patch.object(gimbal, "monotonic", side_effect=[1.0, 1.05]):
            editor._gimbal_press(tuple(x_mid))
            editor._gimbal_release()
        self.assertEqual(editor._gimbal_selected_part, ("translate", 0))
        self.assertEqual(editor._triad_overlay._state["selected"], ("translate", 0))
        np.testing.assert_allclose(editor._coords, before, atol=1e-12)
        self.assertEqual(len(editor._history), 0)

        # 2) Up -> +0.1 Å，Shift+Down -> -0.01 Å，写入 Undo 且保持聚焦
        ViewerCanvas._on_key(editor, SimpleNamespace(key=keys.UP, text="", modifiers=()))
        np.testing.assert_allclose(editor._coords, before + [0.1, 0.0, 0.0], atol=1e-12)
        self.assertEqual(len(editor._history), 1)
        self.assertEqual(editor._gimbal_selected_part, ("translate", 0))

        ViewerCanvas._on_key(editor, SimpleNamespace(key=keys.DOWN, text="", modifiers=("Shift",)))
        np.testing.assert_allclose(editor._coords, before + [0.09, 0.0, 0.0], atol=1e-12)
        self.assertEqual(len(editor._history), 2)

        # 3) Alt + 滚轮（含 Qt 6 Windows 水平分量互换 delta=(1.0, 0.0)）-> +0.1 Å，且不触发视图缩放
        ViewerCanvas._on_wheel(editor, SimpleNamespace(delta=(1.0, 0.0), pos=(300, 300), modifiers=("Alt",)))
        np.testing.assert_allclose(editor._coords, before + [0.19, 0.0, 0.0], atol=1e-12)
        editor._zoom_at.assert_not_called()

        # 4) Alt + Shift + 滚轮：验证高精度滚轮/触控板分数累加（4 次 0.25 格 = 1 次 -0.01 Å）与多格步进
        for _ in range(3):
            ViewerCanvas._on_wheel(editor, SimpleNamespace(delta=(0.0, -0.25), pos=(300, 300), modifiers=("Alt", "Shift")))
        np.testing.assert_allclose(editor._coords, before + [0.19, 0.0, 0.0], atol=1e-12)
        ViewerCanvas._on_wheel(editor, SimpleNamespace(delta=(0.0, -0.25), pos=(300, 300), modifiers=("Alt", "Shift")))
        np.testing.assert_allclose(editor._coords, before + [0.18, 0.0, 0.0], atol=1e-12)

        # 5) 聚焦期直接敲击 "-" 唤起原位输入框，追加 "2" -> -2.0 Å 精确提交
        #    同时验证浮窗打开期间 Alt+滚轮不会篡改底层坐标或写入脏撤销记录
        mid_coords = editor._coords.copy()
        hist_before_pop = len(editor._history)
        ViewerCanvas._on_key(editor, SimpleNamespace(key=None, text="-", modifiers=()))
        pop = editor._gimbal_popover
        self.assertIsInstance(pop, TriadInlinePopover)
        self.assertEqual(pop._edits[0].text(), "-")
        self.assertEqual(pop._edits[0].selectedText(), "")
        ViewerCanvas._on_wheel(editor, SimpleNamespace(delta=(0.0, 1.0), pos=(300, 300), modifiers=("Alt",)))
        np.testing.assert_allclose(editor._coords, mid_coords, atol=1e-12)
        self.assertEqual(len(editor._history), hist_before_pop)
        pop._edits[0].insert("2")
        self.assertEqual(pop._edits[0].text(), "-2")
        pop.commit()
        np.testing.assert_allclose(editor._coords, mid_coords + [-2.0, 0.0, 0.0], atol=1e-9)

        # 5b) 直接键入非零数字 "3"：万向节覆盖层中心必须立即同步到预览平移位置（不滞留原枢轴）
        cpx_before_digit = np.array(editor._triad_overlay._state["center_px"], dtype=float)
        ViewerCanvas._on_key(editor, SimpleNamespace(key=None, text="3", modifiers=()))
        cpx_after_digit = np.array(editor._triad_overlay._state["center_px"], dtype=float)
        self.assertGreater(float(np.linalg.norm(cpx_after_digit - cpx_before_digit)), 100.0)
        editor._gimbal_popover.cancel()

        # 6) 第一次按 Esc 仅清空 selected_part，万向节保持激活；第二次按 Esc 才退出万向节
        ViewerCanvas._on_key(editor, SimpleNamespace(key=keys.ESCAPE, text="", modifiers=()))
        self.assertTrue(editor.gimbal_active())
        self.assertIsNone(editor._gimbal_selected_part)

        # 7) 聚焦后点空白区域清空 selected_part（不清空原子选区）
        editor._gimbal_selected_part = ("translate", 1)
        editor._pick = lambda *_a, **_kw: None
        ViewerCanvas._click_select(editor, (20.0, 20.0), ())
        self.assertIsNone(editor._gimbal_selected_part)
        self.assertTrue(editor.gimbal_active())

        # 8) 再次按 Esc 退出万向节
        ViewerCanvas._on_key(editor, SimpleNamespace(key=keys.ESCAPE, text="", modifiers=()))
        self.assertFalse(editor.gimbal_active())

        # 9) 再次单击同一部件（超过 280ms 窗口）切换取消聚焦
        editor._activate_gimbal()
        layout = editor._triad_cache
        x_mid = 0.5 * (layout["center_px"] + layout["arrows"][0]["tip_px"])
        with patch.object(gimbal, "monotonic", side_effect=[1.0, 1.05, 2.0, 2.05]):
            editor._gimbal_press(tuple(x_mid))
            editor._gimbal_release()
            self.assertEqual(editor._gimbal_selected_part, ("translate", 0))
            editor._gimbal_press(tuple(x_mid))
            editor._gimbal_release()
            self.assertIsNone(editor._gimbal_selected_part)

    def test_mod3_outer_ring_on_demand_and_hysteresis_branch_a_b(self):
        from . import gimbal_math as gm
        from .triad_popover import TriadInlinePopover

        # 1) 掠射角公式与 18°/22° 迟滞双阈值数学验证
        self.assertAlmostEqual(gm.grazing_angle_deg([1, 0, 0], [0, 0, 1]), 0.0, places=9)
        self.assertAlmostEqual(gm.grazing_angle_deg([0, 0, 1], [0, 0, 1]), 90.0, places=9)
        ang20 = np.radians(20.0)
        self.assertAlmostEqual(
            gm.grazing_angle_deg([np.cos(ang20), 0.0, np.sin(ang20)], [0, 0, 1]), 20.0, places=6,
        )
        # 初判阈值 20°
        self.assertTrue(gm.update_proxy_hysteresis(19.9, None))
        self.assertFalse(gm.update_proxy_hysteresis(20.0, None))
        # 迟滞防抖：代理态需 > 22° 才退出；平面态需 < 18° 才进入
        self.assertTrue(gm.update_proxy_hysteresis(21.8, True))
        self.assertFalse(gm.update_proxy_hysteresis(22.1, True))
        self.assertFalse(gm.update_proxy_hysteresis(18.2, False))
        self.assertTrue(gm.update_proxy_hysteresis(17.9, False))

        # 2) 常态外环默认隐藏；鼠标移入外环拾取区才以中性银白浮现
        editor = self._make_projected_editor()
        editor._activate_gimbal()
        st = editor._triad_overlay._state
        self.assertFalse(st["show_outer_ring"])
        self.assertIsNone(st["outer_ring_proxy_axis"])

        cpx = editor._triad_cache["center_px"]
        outer_r = float(editor._triad_cache["outer_r_px"])
        self.assertAlmostEqual(outer_r, 114.0, places=6)
        outer_pt = (float(cpx[0] - outer_r), float(cpx[1]))
        self.assertTrue(editor._gimbal_hover(outer_pt))
        st_hov = editor._triad_overlay._state
        self.assertTrue(st_hov["show_outer_ring"])
        self.assertIsNone(st_hov["outer_ring_proxy_axis"])
        self.assertEqual(st_hov["hovered"], ("view_rotate", -1))

        # 移回空白区域 -> 外环重新隐藏
        self.assertFalse(editor._gimbal_hover((10.0, 10.0)))
        self.assertFalse(editor._triad_overlay._state["show_outer_ring"])

        # 3) 分支 A：选中 Z 旋转环（此时相机沿 +Z，alpha = 90° >= 20°）-> 隐藏外环 + 延展 3D 完整环
        editor._gimbal_selected_part = ("rotate", 2)
        editor._update_gimbal()
        st_a = editor._triad_overlay._state
        self.assertFalse(st_a["show_outer_ring"])
        self.assertIsNone(st_a["outer_ring_proxy_axis"])
        self.assertEqual(st_a["focused_ring_axis"], 2)
        self.assertIsNotNone(st_a["focused_ring_px"])
        # 分支 A 隐藏外环期间，外环处不误拾取 view_rotate
        self.assertIsNone(editor._gimbal_pick(outer_pt))

        # 4) 相机旋转使 Z 环掠射角落入 19°（仍在 18°–22° 迟滞带内）：维持分支 A 不闪烁
        a19 = np.radians(19.0)
        editor._test_va_box[0] = (
            np.array([0.0, 1.0, 0.0]),
            np.array([-np.sin(a19), 0.0, np.cos(a19)]),
            np.array([np.cos(a19), 0.0, np.sin(a19)]),
        )
        editor._gimbal_refresh_on_view_change()
        self.assertFalse(editor._triad_overlay._state["show_outer_ring"])

        # 5) 相机继续旋转使 alpha = 15° (< 18°)：自动切入分支 B（外环染 Z 轴钴天蓝 + 0° 正向提示）
        a15 = np.radians(15.0)
        editor._test_va_box[0] = (
            np.array([0.0, 1.0, 0.0]),
            np.array([-np.sin(a15), 0.0, np.cos(a15)]),
            np.array([np.cos(a15), 0.0, np.sin(a15)]),
        )
        editor._gimbal_refresh_on_view_change()
        st_b = editor._triad_overlay._state
        self.assertTrue(st_b["show_outer_ring"])
        self.assertEqual(st_b["outer_ring_proxy_axis"], 2)
        self.assertIsNotNone(st_b["proxy_zero_angle"])
        self.assertIsNone(st_b["focused_ring_px"])

        # 6) 分支 B 拾取接管：外环命中目标为 ("rotate", 2, via_proxy=True) 而非 view_rotate；双击弹出绕 Z 输入框
        cpx_b = editor._triad_cache["center_px"]
        proxy_pt = (float(cpx_b[0]), float(cpx_b[1] - float(editor._triad_cache["outer_r_px"])))
        hit = editor._gimbal_pick(proxy_pt)
        self.assertIsNotNone(hit)
        self.assertEqual((hit[0], hit[1]), ("rotate", 2))
        self.assertTrue(hit[2].get("via_proxy"))

        # 验证原生双击窗口（0.40s，介于 280ms 与 550ms 之间）同样命中原代理旋转环而不误退回选分子
        with patch.object(gimbal, "monotonic", side_effect=[10.0, 10.04, 10.44, 10.44]):
            editor._gimbal_press(proxy_pt)
            editor._gimbal_release()
            self.assertTrue(editor._gimbal_has_pending_double_click(proxy_pt))
            res = editor._gimbal_press(proxy_pt, is_double_click=True)
        self.assertEqual(res, "popover")
        self.assertIsInstance(editor._gimbal_popover, TriadInlinePopover)
        self.assertEqual((editor._gimbal_popover._kind, editor._gimbal_popover._axis), ("rotate", 2))
        editor._gimbal_popover.cancel()

        # 7) 相机回转至 21°（仍在 18°–22° 迟滞带内）：维持分支 B 不抖动；转至 25° (> 22°)：平滑退回分支 A
        a21 = np.radians(21.0)
        editor._test_va_box[0] = (
            np.array([0.0, 1.0, 0.0]),
            np.array([-np.sin(a21), 0.0, np.cos(a21)]),
            np.array([np.cos(a21), 0.0, np.sin(a21)]),
        )
        editor._gimbal_refresh_on_view_change()
        self.assertTrue(editor._triad_overlay._state["show_outer_ring"])
        a25 = np.radians(25.0)
        editor._test_va_box[0] = (
            np.array([0.0, 1.0, 0.0]),
            np.array([-np.sin(a25), 0.0, np.cos(a25)]),
            np.array([np.cos(a25), 0.0, np.sin(a25)]),
        )
        editor._gimbal_refresh_on_view_change()
        self.assertFalse(editor._triad_overlay._state["show_outer_ring"])

    def test_mod4_proxy_preserves_physical_local_axis_and_sign_consistency(self):
        from . import gimbal_math as gm

        # 1) 右手螺旋定则正负号与死区防跳变验证
        vr, vu, vo = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])
        self.assertEqual(gm.proxy_ring_direction_sign([0.0, 0.0, 1.0], vr, vu, vo), -1.0)
        self.assertEqual(gm.proxy_ring_direction_sign([0.0, 0.0, -1.0], vr, vu, vo), 1.0)
        # 在 |dot| < 0.02 死区内传入 prev_sign 必须维持符号不跳变
        self.assertEqual(gm.proxy_ring_direction_sign([1.0, 0.0, -0.005], vr, vu, vo, prev_sign=-1.0), -1.0)
        self.assertEqual(gm.proxy_ring_direction_sign([1.0, 0.0, 0.005], vr, vu, vo, prev_sign=1.0), 1.0)

        # 2) 严格侧视（view_out = +Z，聚焦绕局部 X 轴，alpha = 0° -> 分支 B 同色珊瑚红外环接管）
        editor = self._make_projected_editor(view_axes=(vr, vu, vo))
        editor._activate_gimbal()
        before = editor._coords.copy()
        pivot = before.mean(axis=0)
        editor._gimbal_selected_part = ("rotate", 0)
        editor._update_gimbal()
        st = editor._triad_overlay._state
        self.assertTrue(st["show_outer_ring"])
        self.assertEqual(st["outer_ring_proxy_axis"], 0)
        sign = st["proxy_sign"]

        # 在同色外环（R = outer_r_px）上沿正向切线拨动 +90°（在轨 0px 偏差触发 5° 磁吸 -> 严格 +90.0°）
        cpx = editor._triad_cache["center_px"]
        R = float(editor._triad_cache["outer_r_px"])
        a0 = 0.0
        p0 = (float(cpx[0] + R * np.cos(a0)), float(cpx[1] + R * np.sin(a0)))
        a_mid = a0 + sign * np.radians(45.0)
        p_mid = (float(cpx[0] + R * np.cos(a_mid)), float(cpx[1] + R * np.sin(a_mid)))
        a_end = a0 + sign * np.radians(90.0)
        p_end = (float(cpx[0] + R * np.cos(a_end)), float(cpx[1] + R * np.sin(a_end)))

        res = editor._gimbal_press(p0)
        self.assertEqual(res, "drag")
        self.assertTrue(editor._gimbal_drag_proxy)
        editor._gimbal_move(p_mid)
        self.assertTrue(editor._gimbal_snapped)
        self.assertAlmostEqual(editor._gimbal_delta, 45.0, places=6)
        editor._gimbal_move(p_end)
        self.assertAlmostEqual(editor._gimbal_delta, 90.0, places=6)
        editor._gimbal_release()

        # 物理守轴断言：分子坐标严格绕局部 X 轴 [1,0,0] 旋转 +90°，绝非绕视线 Z 轴 [0,0,1]！
        R_x90 = gm.rotation_matrix(np.array([1.0, 0.0, 0.0]), 90.0)
        expected_x = (before - pivot) @ R_x90.T + pivot
        R_z90 = gm.rotation_matrix(np.array([0.0, 0.0, 1.0]), 90.0)
        wrong_z = (before - pivot) @ R_z90.T + pivot

        np.testing.assert_allclose(editor._coords, expected_x, atol=1e-9)
        self.assertGreater(float(np.linalg.norm(editor._coords - wrong_z)), 1.0)
        self.assertEqual(len(editor._history), 1)
        # 绕局部 X 轴旋转后，所有原子的 X 坐标分量严格守恒
        np.testing.assert_allclose(editor._coords[:, 0], before[:, 0], atol=1e-12)

        # 3) 小掠射角（alpha = 16° < 18°，处于分支 B 代理态且弧中点避开三根平移箭头）直接拖动原局部 X 旋转弧本身（via_proxy=False）：
        #    使用投影切向平滑产生非零旋转，同时显示同色视轴代理量角器并严格守轴
        a16 = np.radians(16.0)
        vr_16 = np.array([np.cos(a16), 0.0, -np.sin(a16)])
        vu_16 = np.array([0.0, 1.0, 0.0])
        vo_16 = np.array([np.sin(a16), 0.0, np.cos(a16)])
        editor2 = self._make_projected_editor(view_axes=(vr_16, vu_16, vo_16))
        editor2._activate_gimbal()
        before2 = editor2._coords.copy()
        arc0_pts = editor2._triad_cache["arcs"][0]["pts_px"]
        arc_mid = arc0_pts[len(arc0_pts) // 2]
        tangent_dir = arc0_pts[len(arc0_pts) // 2 + 1] - arc0_pts[len(arc0_pts) // 2]
        tangent_dir = tangent_dir / max(1e-9, float(np.linalg.norm(tangent_dir)))
        editor2._gimbal_selected_part = None
        res2 = editor2._gimbal_press(tuple(arc_mid))
        self.assertEqual(res2, "drag")
        self.assertEqual((editor2._gimbal_drag[0], editor2._gimbal_drag[1]), ("rotate", 0))
        self.assertTrue(editor2._gimbal_drag_proxy)
        self.assertFalse(editor2._gimbal_drag_via_proxy)
        editor2._gimbal_move(tuple(arc_mid + tangent_dir * 30.0))
        self.assertGreater(abs(editor2._gimbal_delta), 10.0)
        editor2._gimbal_release()
        self.assertGreater(float(np.linalg.norm(editor2._coords - before2)), 0.1)
        np.testing.assert_allclose(editor2._coords[:, 0], before2[:, 0], atol=1e-12)

        # 4) 相邻部件边界（< 4px 且 280ms 内先后点到不同部件）：不得误弹出首个部件的双击浮窗
        editor3 = self._make_projected_editor(view_axes=(vr, vu, vo))
        editor3._activate_gimbal()
        picks = [
            ("translate", 0, {"vec": np.array([50.0, 0.0]), "center_px": np.array([300.0, 300.0]), "tip_px": np.array([370.0, 300.0])}),
            ("translate", 1, {"vec": np.array([0.0, -50.0]), "center_px": np.array([300.0, 300.0]), "tip_px": np.array([300.0, 230.0])}),
        ]
        editor3._gimbal_pick = lambda _p: picks.pop(0)
        with patch.object(gimbal, "monotonic", side_effect=[1.0, 1.05, 1.15]):
            editor3._gimbal_press((305.0, 295.0))
            editor3._gimbal_release()
            res3 = editor3._gimbal_press((306.0, 295.0))
        self.assertEqual(res3, "drag")
        self.assertIsNone(getattr(editor3, "_gimbal_popover", None))
        self.assertEqual(editor3._gimbal_drag[1], 1)

    def test_triad_scale_setting_adjusts_outer_radius(self):
        from core import settings
        old_val = settings.get("triad_scale", 1.0)
        try:
            settings.set("triad_scale", 1.0)
            self.assertAlmostEqual(gimbal.get_triad_outer_radius_px(), 114.0, places=6)
            settings.set("triad_scale", 0.5)
            self.assertAlmostEqual(gimbal.get_triad_outer_radius_px(), 57.0, places=6)
            settings.set("triad_scale", 1.5)
            self.assertAlmostEqual(gimbal.get_triad_outer_radius_px(), 171.0, places=6)
        finally:
            settings.set("triad_scale", old_val)
