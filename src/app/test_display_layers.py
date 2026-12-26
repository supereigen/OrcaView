"""Interaction and export checks for document-scoped styles, using synthetic molecules."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.style_session import Session
from app.style_tracking import Binding, apply_reload, capture_reload
from core import display_style as ds
from core import i18n, settings
from modules.job_submit.builder import build_input
from modules.structure_editor import geometry as editor_geometry
from modules.structure_viewer import geometry as viewer_geometry
from vendor.orcaview import camera, svg_export


class MeshTests(unittest.TestCase):
    def test_summary_excludes_empty_steps_and_switches_termination(self):
        from PySide6.QtWidgets import QComboBox, QTextEdit

        from modules.molecule_info import StructureOverview

        app = QApplication.instance() or QApplication([])
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        base = {
            "program": "Gaussian",
            "geometry": [{"symbol": "He", "x": 0.0, "y": 0.0, "z": 0.0}],
            "charge": 0,
            "multiplicity": 1,
        }
        panel = StructureOverview({**base, "format": "gjf", "jobs": [{"job": 1}]})
        self.addCleanup(panel.close)
        self.assertIsNone(panel.findChild(QComboBox))
        panel.set_document(
            {
                **base,
                "gauss_route": "# second",
                "jobs": [
                    {"job": 1, "terminated_normally": True},
                    {"job": 2, "failed": True, "terminated_normally": False},
                ],
                "job_results": [{"gauss_route": "# first"}],
            }
        )
        box = panel.findChild(QComboBox)

        def labels():
            app.processEvents()
            return [w.toPlainText() for w in panel.findChildren(QTextEdit)]

        self.assertIn("# second\nFailed", labels())
        box.setCurrentIndex(0)
        self.assertIn("# first\nNormal termination", labels())
        i18n.set_language("zh_CN", persist=False)
        self.assertIn("# first\n正常结束", labels())

    def test_bond_halves_on_all_draw_paths(self):
        xyz = np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0]])
        state = ds.State(["C", "H"])
        for order in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
            with self.subTest(order=order):
                plan = ds.resolve(
                    state,
                    [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]],
                    [0.55, 0.14],
                    [(0, 1)],
                    [order],
                    bond_radius=0.08,
                )
                v = viewer_geometry.build_bond_mesh(
                    state.symbols,
                    xyz,
                    plan.bonds,
                    8,
                    0.08,
                    bond_orders=[order],
                    plan=plan,
                )
                e = editor_geometry.build_bond_mesh(
                    xyz,
                    state.symbols,
                    plan.bonds,
                    8,
                    0.08,
                    bond_orders=[order],
                    plan=plan,
                )
                for mesh in (e, v):
                    left, right = mesh["colors"][:, 0] > 0.9, mesh["colors"][:, 2] > 0.9
                    self.assertTrue(np.all(left ^ right))
                    self.assertLessEqual(mesh["vertices"][left, 0].max(), 1.0 + 1.0e-6)
                    self.assertGreaterEqual(
                        mesh["vertices"][right, 0].min(), 1.0 - 1.0e-6
                    )
                fast, _ = viewer_geometry.build_bond_fast_buffers(
                    xyz, plan.bonds, [order], 8, 0.08, state.symbols, plan=plan
                )
                np.testing.assert_allclose(
                    fast, v["vertices"][v["faces"].ravel()], atol=1e-6
                )
                p = {
                    "x1": 0.0,
                    "y1": 0.0,
                    "x2": 10.0,
                    "y2": 0.0,
                    "order": order,
                    "w": 1.0,
                    "c1": (255, 0, 0),
                    "c2": (0, 0, 255),
                    "mid": (4.0, 0.0),
                }
                lines = svg_export._bond_elements(p, 1.0, float, float)
                for line in lines:
                    self.assertIn('x1="4.000"', line)
                    self.assertTrue("#FF0000" in line or "#0000FF" in line)
                self.assertEqual(
                    any("dasharray" in line for line in lines), order in (0.5, 1.5, 2.5)
                )

    def test_widths_survive_partial_model_update(self):
        xyz = np.array([[0.0, 0.0, 0.0], [1.4, 0.0, 0.0], [2.7, 1.0, 0.0]])
        state = ds.State(["C", "N", "O"])
        state.apply(("bond", state.ids[1:]), {"radius": 0.03})
        state.apply(("atom", [state.ids[-1]]), {"scale": 1.4})
        plan = ds.resolve(
            state,
            np.ones((3, 3)),
            [0.25] * 3,
            [(0, 1), (1, 2)],
            [1.0, 1.5],
            bond_radius=0.08,
        )

        def mesh():
            return editor_geometry.build_bond_mesh(
                xyz,
                state.symbols,
                plan.bonds,
                8,
                0.08,
                bond_orders=plan.orders,
                plan=plan,
            )

        before = mesh()
        xyz[2, 1] += 0.2
        editor_geometry.update_bonds_in_place(
            xyz,
            state.symbols,
            plan.bonds,
            plan.orders,
            before["bond_slices"],
            [1],
            before["face_verts"],
            before["normals"],
            radial=8,
            radius=0.08,
            atom_scale=1.0,
            plan=plan,
        )
        np.testing.assert_allclose(
            before["face_verts"], mesh()["face_verts"], atol=1e-6
        )

    def test_binding_requires_trustworthy_ids(self):
        xyz = np.array([[1.0, 0.0, 0.0], [-1.0, 0.0, 0.0]])
        state = ds.State(["O", "O"])
        atoms = [{"symbol": "O", "x": x, "y": 0.0, "z": 0.0} for x in (1.0, -1.0)]
        b = Binding.make(state, xyz, [{"atoms": atoms}], 0, {})
        self.assertIsNone(b.match(atoms[::-1], 1))
        for i, row in enumerate(atoms):
            row["atom_id"] = str(i)
        b = Binding.make(state, xyz, [{"atoms": atoms}], 0, {})
        self.assertEqual(b.match(atoms[::-1], 1), state.ids[::-1])
        atoms[0]["atom_id"] = atoms[1]["atom_id"]
        self.assertIsNone(b.match(atoms, 1))


XYZ = """3
Properties=species:S:1:pos:R:3:id:I:1
O 2.0 0. 0. 4
C 1.3 0. 0. 6
O -0.1 0. 0. 2
3
Properties=species:S:1:pos:R:3:id:I:1
O 0. 0. 0. 2
C 1.3 0. 0. 6
O 2.6 0. 0. 4
"""


class LayerTests(unittest.TestCase):
    def setUp(self):
        from app.main import MainWindow

        self.app = QApplication.instance() or QApplication([])
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.tmp)))
        self.enterContext(patch.object(settings, "_PATH", None))
        settings.update(
            {
                "confirm_unsaved_on_close": False,
                "auto_molden": "",
                "auto_show_results_on_open": False,
                "editor_toolbar_chosen": True,
                "check_update_on_startup": False,
                "file_watch": False,
            }
        )
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        self.win = MainWindow()
        self.addCleanup(self.win.close)
        self.win.setAttribute(Qt.WA_ShowWithoutActivating)
        self.win.show()
        self.doc = self.load("sample")
        self.canvas = self.win.canvas
        self.session = Session(self.win, self.doc, self.canvas)
        self.state = self.session.state

    def until(self, fn):
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline and not fn():
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(fn())
        self.app.processEvents()

    def load(self, name):
        path = self.tmp / (name + ".xyz")
        path.write_text(XYZ, encoding="utf8")
        self.win.open_file(str(path))
        self.until(
            lambda: (
                bool(self.win._doc_by_path(str(path)))
                and self.win._doc_by_path(str(path)).get("loaded")
            )
        )
        return self.win._doc_by_path(str(path))

    def test_scope_and_cancel_apply_language_and_undo(self):
        state, c = self.state, self.canvas
        self.assertEqual(self.session.target(None)[0], "structure")
        c.selected = [0, 1]
        self.assertEqual(self.session.target((800, 700)), ("selection", state.ids[:2]))
        menu = c._build_context_menu()
        entries = [a.menu() for a in menu.actions() if a.text() == i18n.tr("显示设置")]
        self.assertEqual(len(entries), 1)
        self.assertTrue(
            all(
                not any("\u4e00" <= v <= "\u9fff" for v in a.text())
                for a in entries[0].actions()
            )
        )
        entries[0].actions()[0].trigger()
        panel = self.win._appearance_dlg
        self.assertEqual(panel._target, ("selection", state.ids[:2]))
        with (
            patch.object(
                type(c), "_rebuild_meshes", side_effect=AssertionError("mesh")
            ),
            patch.object(
                type(c), "_current_bonds", side_effect=AssertionError("bonds")
            ),
        ):
            panel._color("#EC1734")
            self.assertEqual(ds.hex_color(c._display_plan.rgb[0]), "#EC1734")
            self.assertNotEqual(ds.hex_color(c._display_plan.rgb[2]), "#EC1734")
            self.assertTrue(panel.apply())
            panel._color("#0000FF")
            panel.reject()
        self.assertEqual(ds.hex_color(c._display_plan.rgb[1]), "#EC1734")
        self.assertEqual(len(state.history), 1)
        session = Session(self.win, self.doc, c)
        dlg = session.open("full", session.target(None))
        self.assertEqual(dlg.groups.method.currentData(), "custom")
        dlg._undo(False)
        self.assertFalse(state.data["atoms"])
        dlg._undo(True)
        dlg.tabs.setCurrentIndex(1)
        g = dlg.groups
        g.method.setCurrentIndex(g.method.findData("coordination"))
        g.range.setText("2")
        i18n.set_language("zh_CN", persist=False)
        self.app.processEvents()
        self.assertEqual(g.range.text(), "2")
        self.assertEqual(g.method.currentData(), "coordination")
        g.start()
        self.until(lambda: g.token is None)
        self.assertEqual(g.table.rowCount(), 2)
        state.insert("我的样本", state.ids[:1])
        i18n.set_language("en_US", persist=False)
        self.app.processEvents()
        self.assertEqual(g.table.item(0, 2).text(), "我的样本")
        self.assertIn("Coordination", g.table.item(1, 2).text())
        state.data["groups"].pop(0)
        g.refresh()
        g.double(0, 2)
        self.assertEqual(len(c.display_hidden()), 2)
        g.double(0, 2)
        self.assertFalse(c.display_hidden())
        dlg.reject()
        self.assertFalse(state.data["groups"])

    def test_edit_undo_and_generated_input_unchanged(self):
        c, state = self.canvas, self.state
        c.selected = [0]

        def inp():
            return build_input(
                {"nprocs": 4, "maxcore": 1500, "charge": 0, "mult": 1},
                {"symbols": c.symbols, "coords": c.coords.tolist()},
            )

        first = inp()
        bonds = deepcopy(c._current_bonds())
        uid = state.ids[0]
        state.insert("own", [uid])
        state.apply(("atom", [uid]), {"color": "#1122FF", "scale": 1.32})
        self.session.preview()
        self.session.commit()
        self.assertEqual(c._current_bonds(), bonds)
        self.assertEqual(first, inp())
        self.assertFalse(self.doc.get("atom_groups"))
        self.win._enter_edit_mode()
        self.app.processEvents()
        editor = self.win._editor_vc
        self.assertIs(editor.display_state, state)
        self.assertEqual(editor.display_ids()[0], uid)
        self.assertEqual(ds.hex_color(editor._display_plan.rgb[0]), "#1122FF")
        editor._mutate("swap", lambda: editor.struct.set_element(0, "N"))
        self.assertNotIn(uid, state.ids)
        self.assertNotEqual(ds.hex_color(editor._display_plan.rgb[0]), "#1122FF")
        editor._undo()
        self.assertEqual(state.ids[0], uid)
        self.assertEqual(ds.hex_color(editor._display_plan.rgb[0]), "#1122FF")
        editor._redo()
        self.assertNotIn(uid, state.ids)
        editor._undo()
        self.win._exit_edit_mode()
        self.assertEqual(first, inp())

    def test_styles_follow_explicit_ids_and_refuse_unrelated_reload(self):
        state = self.state
        state.apply(("atom", state.ids[:1]), {"color": "#AA0011"})
        state.insert("a", state.ids[:1])
        self.session.preview()
        self.session.commit()
        self.win._goto_frame(0)
        self.assertEqual(ds.hex_color(self.canvas._display_plan.rgb[2]), "#AA0011")
        self.win._goto_frame(1)
        self.assertEqual(ds.hex_color(self.canvas._display_plan.rgb[0]), "#AA0011")
        self.doc["_reload_display"] = capture_reload(self.canvas, self.doc)
        self.canvas.coords = self.canvas.coords[::-1].copy()
        apply_reload(self.win, self.doc)
        self.assertFalse(self.canvas.display_state.data["atoms"])
        self.assertFalse(self.canvas.display_state.data["groups"][0]["members"])

    def test_attributes_legend_views_and_camera(self):
        state, c = self.state, self.canvas
        c.selected = [0, 1]
        self.session.align("axis")
        self.app.processEvents()
        direction = camera.screen_axes_world(c.view)[2]
        self.assertAlmostEqual(abs(direction[0]), 1.0, places=5)
        panel = self.session.open("full", self.session.target(None), page="property")
        props = panel.properties
        props.source.setCurrentIndex(props.source.findData("radial"))
        props.origin.clear()
        props.calculate()
        self.app.processEvents()
        limits = state.data["property"]["bounds"].copy()
        self.assertTrue(c.native._style_key.isVisible())
        rgb = c._display_plan.rgb.copy()
        c.set_attribute_colors(np.zeros((3, 3)))
        self.assertFalse(c.native._style_key.isVisible())
        c.set_attribute_colors(None)
        np.testing.assert_allclose(c._display_plan.rgb, rgb)
        self.assertTrue(c.native._style_key.isVisible())
        self.session.create_view("test")
        snap = self.session.snapshot()
        c.view.camera.set_view(24.0, 53.0)
        self.session.restore_view(0)
        self.assertEqual(snap, self.session.snapshot())
        panel.accept()
        session = Session(self.win, self.doc, c)
        again = session.open("full", session.target(None))
        self.assertEqual(again.properties.source.currentData(), "radial")
        self.assertTrue(again.properties.lock.isChecked())
        again.accept()
        self.win._goto_frame(0)
        self.assertEqual(state.data["property"]["bounds"], limits)
        self.assertNotEqual(state.data["property"]["actual"], limits)
        self.win._goto_frame(1)
        np.testing.assert_allclose(state.data["property"]["actual"], limits)

    def test_vector_opacity_escaping_and_hidden(self):
        state, c = self.state, self.canvas
        state.insert("C & <G>", state.ids[:1])
        state.apply(("atom", state.ids[:1]), {"color": "#FF0000", "opacity": 0.62})
        state.apply(("atom", state.ids[1:2]), {"color": "#0000FF"})
        state.apply(("atom", state.ids[-1:]), {"visible": False})
        self.session.preview()
        path = self.tmp / "scene.svg"
        c.export_svg(path)
        xml = ElementTree.parse(path)
        edges = xml.findall(".//{*}line")
        self.assertEqual({line.get("stroke") for line in edges}, {"#FF0000", "#0000FF"})
        self.assertTrue(
            all(abs(float(line.get("opacity")) - 0.62) < 1.0e-5 for line in edges)
        )
        self.assertEqual(len(xml.findall(".//{*}circle")), 3)
        self.assertIn("C & <G>", list(xml.getroot().itertext()))

    def test_view_batch_preserves_existing_images_and_manifests(self):
        session = self.session
        state = self.state
        session.create_view("front")
        state.apply(("atom", state.ids[:1]), {"color": "#107E40"})
        session.create_view("front")
        state.apply(("atom", state.ids[:1]), {"color": "#203070"})
        session.preview()
        before = state.snapshot()
        camera_before = session.snapshot()
        dlg = session.open("full", session.target(None), page="views")
        self.app.processEvents()
        pixels = np.zeros((160, 240, 4), dtype="u1")
        pixels[:, :, 3] = 255
        with (
            patch(
                "PySide6.QtWidgets.QFileDialog.getExistingDirectory",
                return_value=str(self.tmp),
            ),
            patch.object(session, "render", return_value=pixels),
        ):
            dlg.views.export()
            self.until(lambda: not dlg.views.active)
            initial = self.tmp / "views.json"
            first = initial.read_bytes()
            records = json.loads(first)
            self.assertEqual(len(records), 2)
            images = {r["file"]: (self.tmp / r["file"]).read_bytes() for r in records}
            self.assertEqual(len(images), 2)
            self.assertNotIn(str(self.tmp), first.decode("utf-8"))
            pixels[:, :, 0] = 228
            dlg.views.export()
            self.until(lambda: not dlg.views.active)
        self.assertEqual(initial.read_bytes(), first)
        entries = json.loads((self.tmp / "views_2.json").read_text(encoding="utf8"))
        self.assertEqual(len(entries), 2)
        for row in entries:
            self.assertNotIn(row["file"], images)
            self.assertTrue((self.tmp / row["file"]).is_file())
        for name, content in images.items():
            self.assertEqual((self.tmp / name).read_bytes(), content)
        self.assertEqual(state.data, before)
        self.assertEqual(session.snapshot(), camera_before)
        dlg.reject()

    def test_discard_cancelled_and_stale_proposals(self):
        session = self.session
        panel = session.open("full", session.target(None), page="group")
        groups = panel.groups
        groups.method.setCurrentIndex(groups.method.findData("coordination"))
        groups.range.setText("2")
        with patch("display.group_panel.run_in_background") as run:
            groups.start()
            token = groups.token
            done = run.call_args.kwargs["on_done"]
            groups.cancel()
            self.assertTrue(token.cancelled())
            self.assertIsNone(groups.relay)
            done([{"name": "old", "indices": [0]}], None)
            self.assertFalse(self.state.data["groups"])
            groups.start()
            groups.range.setText("3")
            done = run.call_args.kwargs["on_done"]
            done([{"name": "outdated", "indices": [0]}], None)
            self.assertIn("changed", panel.status.text().lower())
            self.assertFalse(self.state.data["groups"])
        panel.reject()

    def test_existing_group_is_linked_but_not_edited(self):
        groups = {"A": {"atoms": [0, 1], "frozen": True}}
        self.doc["atom_groups"] = deepcopy(groups)
        session = Session(self.win, self.doc, self.canvas)
        a = session.state
        a.insert("A", list(a.ids[:2]), source="reference", reference="A")
        session.preview()
        a.apply(("group", [a.data["groups"][0]["uid"]]), {"opacity": 0.61})
        session.preview()
        self.assertEqual(self.doc["atom_groups"], groups)
        self.assertAlmostEqual(
            float(self.canvas._display_plan.opacity[1]), 0.61, places=5
        )
        self.doc["atom_groups"]["A"]["atoms"] = [0]
        session.preview()
        self.assertEqual(self.canvas._display_plan.opacity[1], 1.0)
        session.cancel()
        self.assertEqual(self.doc["atom_groups"]["A"]["atoms"], [0])

    def test_color_spans_match_complete_buffer(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from vispy.geometry import MeshData

        from vendor.orcaview.style_layers import paint

        # Two equal triangle packets per repeated object. No graphics context is needed.
        xy = np.array(
            [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]]
        )
        vv = np.vstack([xy + i for i in range(9)])
        triangles = np.vstack(
            [np.array([[0, 1, 2], [0, 2, 3]]) + i * 4 for i in range(9)]
        )
        md = MeshData(
            vertices=vv,
            faces=triangles,
            vertex_colors=np.ones((len(vv), 4), dtype="f4"),
        )
        vbo = Mock()
        vbo.size = triangles.size
        mesh = SimpleNamespace(
            mesh_data=md,
            _data_changed=False,
            shared_program=SimpleNamespace(vert={"base_color": vbo}),
            update=Mock(),
            mesh_data_changed=Mock(),
        )
        colors = np.ones((9, 3), dtype="f4")
        colors[4] = [1.0, 0.0, 0.0]
        paint(mesh, colors)
        vbo.set_subdata.assert_called_once()
        self.assertEqual(vbo.set_subdata.call_args.kwargs["offset"], 24)
        self.assertFalse(vbo.set_data.called)
        expected = np.repeat(colors, 4, axis=0)
        np.testing.assert_allclose(md.get_vertex_colors()[:, :3], expected)
        np.testing.assert_allclose(
            md.get_vertex_colors("faces")[:, :, :3], expected[triangles]
        )

    def test_tab_change_rolls_back_preview_not_new_document(self):
        state = self.state
        panel = self.session.open("color", ("atom", state.ids[:1]))
        panel._color("#ABCDEF")
        self.assertTrue(state.active)
        settings.set("display_palette", {"O": "#114488"})
        self.load("second")
        self.assertFalse(state.active)
        self.assertEqual(ds.hex_color(self.win.canvas._display_plan.rgb[0]), "#114488")
        self.assertFalse(self.session.valid())
