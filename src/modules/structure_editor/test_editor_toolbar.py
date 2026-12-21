"""Layout, input ownership and real placement regressions, without a GL context."""
from __future__ import annotations

import math
import os
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QContextMenuEvent, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from core import i18n, settings
from display.editor_toolbar import CHOSEN, LAYOUT_KEY, LAYOUTS, POSITIONS, ToolbarOptions, saved_positions
from . import wheel_tools as tools
from .element_bar import ElementPreferences, normalized_elements, shortcut_shapes, shortcut_values
from .site_symmetry import representative_sites
from .fragment_library import FragmentLibrary, RECENT_KEY
from .fragment_picker import remembered_site
from .test_modeling_upgrades import Structure, _app, _ethane, _make_stub_vc
from .tool_wheel import ToolWheel, polar


class EditorToolbarTests(unittest.TestCase):
    def setUp(self):
        self.app = _app()
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=home))
        self.enterContext(patch.object(settings, "_PATH", None))
        settings.set(LAYOUT_KEY, {"mode": "modern"})
        self.vc = _make_stub_vc(_ethane())
        self.host = self.vc.canvas.native
        self.host.resize(910, 680)
        self.pal = self.vc.builder_dock()
        self.pal.attach_to(self.host)
        self.host.show()
        self.pal.show()
        self.host.activateWindow()
        self.host.setFocus()
        self.app.processEvents()
        self.ctrl = self.pal.wheel
        self.addCleanup(self.close_widgets)

    def close_widgets(self):
        self.pal.detach(self.host)
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def configure(self, layout, side, mode="modern"):
        settings.set(LAYOUT_KEY, {"layout": layout, "mode": mode, "sides": {layout: side}})
        self.pal.configure()
        self.app.processEvents()

    def start_tab(self, widget):
        QTest.mouseMove(widget, widget.rect().center())
        QTest.keyPress(self.host, Qt.Key_Tab)
        self.assertIsNotNone(self.ctrl.wheel)
        return self.ctrl.wheel

    def release_tab(self):
        QTest.keyRelease(self.host, Qt.Key_Tab)
        self.assertIsNone(self.ctrl.wheel)

    def test_pin_twenty_and_use_independent_fragment_categories(self):
        self.vc._enter_place_mode("element")
        params = self.pal.parameters
        bar = params.quick
        self.assertLess(params.pick.mapTo(params, QPoint()).x(), bar.x())
        bar.add.click()
        pop = self.vc._active_popover
        self.assertTrue(pop._pinning)
        self.assertFalse(pop._tiles["C"].isEnabled())
        pop.select_symbol("Br")
        pop.commit()
        self.assertEqual(bar.buttons[6].symbol, "Br")
        self.assertTrue(bar.add.isVisible())
        names = "C N O H S F Cl Br Si P Fe Al Cu Zn Mg Se Ni Mn Ag Au I".split()
        raw = [[sym, None] for sym in names]
        self.pal._save_bar(quick_elements=normalized_elements(raw))
        self.app.processEvents()
        self.assertEqual(len(normalized_elements(raw)), 20)
        self.assertFalse(bar.add.isVisible())
        self.assertEqual(len({b.y() for b in bar.buttons}), 2)
        self.assertTrue(self.host.rect().contains(params.geometry()))
        self.vc._enter_place_mode("ring")
        self.app.processEvents()
        self.assertTrue(params.fragments.isVisible())
        from .fragment_bar import DEFAULTS
        buttons = params.fragments.buttons[:8]
        self.assertEqual(tuple(b.category.key for b in buttons), DEFAULTS)
        self.assertEqual(len({b.key for b in buttons}), len(DEFAULTS))
        self.assertTrue(params.fragments.add.isVisible())
        selected = buttons[3].key
        buttons[3].click()
        self.assertEqual(self.vc._active_ring_key, selected)
        self.assertFalse(self.vc._history)

    def test_fragment_category_shortcuts_pin_and_settings_are_independent(self):
        from .fragment_bar import DEFAULTS, PIN, FragmentBarPreferences, items
        from .fragment_library import FragmentLibrary
        from display.editor_toolbar import preferences
        library = FragmentLibrary()
        pinned = tools.DEFAULTS["ring"][5]
        wheel_slots = [tools.DEFAULTS["ring"][1]]
        self.pal._save_bar(favorites={"ring": wheel_slots})
        self.vc._enter_place_mode("ring")
        self.app.processEvents()
        bar = self.pal.parameters.fragments
        self.assertEqual(tuple(bar.config), DEFAULTS)
        self.assertEqual(items([None, "invalid", {}, PIN+"stale", "arene", "arene"], library), ["arene"])
        selected = [PIN+pinned, "arene", "functional"]
        self.pal._save_bar(fragment_bar=selected)
        self.app.processEvents()
        self.assertEqual(preferences()["favorites"]["ring"], wheel_slots)
        self.assertEqual(preferences()["fragment_bar"], selected)
        self.assertEqual(bar.buttons[0].key, pinned)
        self.assertIsNone(bar.buttons[0].category)
        bar.buttons[0].click()
        self.assertEqual(self.vc._active_ring_key, pinned)
        self.assertNotEqual(bar.buttons[2].key, pinned)
        draft = FragmentBarPreferences(selected, self.host)
        self.addCleanup(draft.deleteLater)
        draft.list.setCurrentRow(1)
        draft.up.click()
        self.assertEqual(draft.value()[0], "arene")
        draft.remove.click()
        self.assertNotIn("arene", draft.value())
        draft.reject()
        self.assertEqual(preferences()["fragment_bar"], selected)
        self.pal._save_bar(fragment_bar=[])
        self.assertTrue(bar.add.isVisible())
        self.assertTrue(all(b.isHidden() for b in bar.buttons))

    def test_fragment_family_popup_remembers_selection_and_does_not_place(self):
        from .fragment_bar import _CategoryPicker
        self.vc._enter_place_mode("ring")
        self.app.processEvents()
        bar = self.pal.parameters.fragments
        button = bar.buttons[1]
        self.assertEqual(button.category.key, "alicyclic")
        QTest.mouseDClick(button, Qt.LeftButton, pos=button.rect().center())
        self.app.processEvents()
        pop = QApplication.activePopupWidget()
        self.assertIsInstance(pop, _CategoryPicker)
        self.assertEqual({c.key for c in pop.cards}, {e.key for e in button.category.entries})
        choice = pop.cards[1].key
        pop.cards[1].click()
        self.app.processEvents()
        self.assertEqual(self.vc._active_ring_key, choice)
        self.assertEqual(button.key, choice)
        self.assertTrue(button.isChecked())
        self.assertEqual(settings.get(RECENT_KEY, [])[0], choice)
        QTest.mouseClick(button, Qt.RightButton)
        self.app.processEvents()
        pop = QApplication.activePopupWidget()
        self.assertIsInstance(pop, _CategoryPicker)
        QTest.keyClick(pop, Qt.Key_Escape)
        self.app.processEvents()
        self.assertEqual(button.key, choice)
        self.assertFalse(self.vc._history)
        bar.add.click()
        menu = QApplication.activePopupWidget()
        self.assertIsNotNone(menu)
        count = len(bar.config)
        menu.actions()[1].trigger()
        menu.close()
        self.app.processEvents()
        self.assertEqual(len(bar.config), count+1)
        self.assertFalse(self.vc._history)
        self.assertTrue(bar.add.isVisible())

    def test_cut_includes_attached_hydrogens_and_rolls_back_clipboard(self):
        from . import viewer
        from types import SimpleNamespace
        vc = self.vc
        prior = _ethane()
        self.enterContext(patch.object(viewer, "_SHARED_CLIPBOARD", prior))
        self.enterContext(patch.object(viewer, "_INTERNAL_CLIP_ACTIVE", True))
        vc._selected = [0]
        vc._symmetry_session = SimpleNamespace(
            is_constraining=lambda:True, expand_indices=lambda *_:[0,1], frame=None)
        with patch("modules.structure_editor.symmetry_edit.apply_edit",
                   side_effect=ValueError("unavailable")):
            vc._cut_selection()
        self.assertIs(vc._clipboard,prior)
        self.assertEqual(vc.struct.n_atoms,8)
        self.assertEqual(vc._selected,[0])
        self.assertFalse(vc._history)
        vc._symmetry_session = None
        vc._cut_selection()
        self.assertEqual(vc.struct.n_atoms,4)
        self.assertEqual(vc._clipboard.n_atoms,4)
        self.assertEqual(len(vc._clipboard.bonds()),3)
        self.assertEqual(len(vc._history),1)
        vc._undo()
        self.assertEqual(vc.struct.n_atoms,8)
        self.assertEqual(vc._clipboard.n_atoms,4)

    def test_edge_motion_click_and_resize(self):
        self.vc._enter_place_mode("element")
        btn = self.pal.parameters.quick.buttons[2]
        QTest.mousePress(btn, Qt.LeftButton, pos=QPoint(3, 15))
        QTest.mouseMove(btn, QPoint(-3, 15))
        QTest.mouseRelease(btn, Qt.LeftButton, pos=QPoint(-3, 15))
        self.assertEqual(self.vc._active_element, "O")
        grip = self.pal._resize_grip
        initial = self.pal.width()
        QTest.mousePress(grip, Qt.LeftButton, pos=QPoint(5,5))
        QTest.mouseMove(grip, QPoint(-110, 5))
        QTest.mouseRelease(grip, Qt.LeftButton, pos=QPoint(5,5))
        self.assertLess(self.pal.width(), initial)
        smaller = self.pal.width()
        self.pal.configure()
        self.assertEqual(self.pal.width(), smaller)
        self.pal.home.click()
        self.assertEqual(self.pal.width(), initial)
        self.assertTrue(self.host.window().testAttribute(Qt.WA_AlwaysShowToolTips))

    def test_fragment_popup_drag_and_mouse_ownership(self):
        vc = self.vc
        vc._enter_place_mode("ring")
        vc._open_ring_library()
        pop = vc._active_popover
        self.addCleanup(pop.close)
        self.app.processEvents()
        pop.move(self.host.mapToGlobal(QPoint(4,4)))
        pos = pop.pos()
        QTest.mousePress(pop._header, Qt.LeftButton, pos=QPoint(4,10))
        QTest.mouseMove(pop._header, QPoint(28,34))
        QTest.mouseRelease(pop._header, Qt.LeftButton, pos=QPoint(4,10))
        self.assertNotEqual(pos, pop.pos())
        covered = self.host.mapFromGlobal(pop._surface.mapToGlobal(QPoint(6,60)))
        self.assertTrue(vc._over_panel((covered.x(), covered.y())))
        grid = pop.grid
        point = grid.visualItemRect(grid.item(1)).center()
        with patch.object(vc, "_select_fragment_template") as place:
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=point)
            self.assertTrue(pop.isVisible())
            place.assert_not_called()
            QTest.mouseClick(grid.viewport(), Qt.LeftButton, pos=point)
            self.assertFalse(pop.isVisible())
            place.assert_called_once()
            vc._open_ring_library()
            pop2 = vc._active_popover
            self.addCleanup(pop2.close)
            self.app.processEvents()
            q = pop2.grid.visualItemRect(pop2.grid.item(1)).center()
            QTest.mouseDClick(pop2.grid.viewport(), Qt.LeftButton, pos=q)
            self.assertFalse(pop2.isVisible())
            self.assertEqual(place.call_count, 2)

    def test_element_and_amino_group_replace_oxygen_but_extend_hydrogen(self):
        from .model import Atom
        def methanol():
            s = Structure([Atom("C",0.,0.,0.), Atom("O",1.43,0.,0.), Atom("H",1.75,.91,0.)])
            s.add_bond(0,1,1)
            s.add_bond(1,2,1)
            return s
        for use_group in (True, False):
            for target in (1, 2):
                vc = self.vc
                vc.struct = methanol()
                vc._sync()
                if use_group:
                    tools.select_shortcut_fragment(vc, "氨基|N#0", None)
                else:
                    tools.choose_element(vc, "N", "pyramidal_n")
                with patch.object(vc, "_pick", return_value=target):
                    vc._click_select((10,20), ())
                if target == 1:
                    self.assertEqual(vc.struct.symbol(1), "N")
                    self.assertEqual(len(vc.struct.neighbors(1)), 3)
                    self.assertEqual(vc.struct.n_atoms, 4)
                else:
                    self.assertEqual(vc.struct.symbol(1), "O")
                    self.assertTrue(any(vc.struct.symbol(i)=="N" for i in vc.struct.neighbors(1)))
                vc._undo()
                self.assertEqual(vc.struct.to_xyz(), methanol().to_xyz())

    def test_single_hydrogen_addition_reorients_ammonia_once(self):
        import numpy as np
        from .model import Atom
        vc = self.vc
        vc.struct = Structure([Atom("N",0.,0.,0.), Atom("H",0.,1.,0.),
                               Atom("H",.94,-.33,0.), Atom("H",-.45,-.33,.83)])
        vc._sync()
        raw = vc.struct.to_xyz()
        vc._selected = [0]
        vc._refresh_builder()
        self.pal.tools["add_h"].click()
        self.assertEqual(vc.struct.n_atoms, 5)
        self.assertEqual(vc.struct.bond_order(0,4),1)
        angles = [vc.struct.angle(i,0,j) for i in range(1,5) for j in range(1,i)]
        np.testing.assert_allclose(angles, 109.47122, atol=1.e-4)
        self.assertEqual(len(vc._history), 1)
        vc._undo()
        self.assertEqual(vc.struct.to_xyz(),raw)

    def test_add_h_keeps_ring_and_frozen_positions(self):
        from . import ring_library
        from core.atom_groups import DEFAULT_FREEZE_GROUP
        import numpy as np
        vc = self.vc
        ring = ring_library.get_ready_structure("C1CCCCC1").copy()
        cap = next(i for i in ring.neighbors(0) if ring.symbol(i) == "H")
        ring.remove_atom(cap)
        fixed = next(i for i in ring.neighbors(0) if ring.symbol(i) == "H")
        ring.atom_groups = {DEFAULT_FREEZE_GROUP: {"atoms": [fixed], "kind": "geometry"}}
        vc.struct = ring
        vc._sync()
        before = vc._coords.copy()
        vc._add_one_hydrogen(0)
        np.testing.assert_allclose(vc._coords[:-1], before, atol=1.e-10)
        self.assertEqual(vc.struct.bond_order(0, len(before)), 1)
        self.assertEqual(vc.struct.symbol(len(before)), "H")

    def test_all_measurement_previews_require_apply(self):
        import numpy as np
        vc = self.vc
        for mode, indices in (("bond", [0,1]), ("angle",[2,0,1]), ("dihedral",[2,0,1,5])):
            with self.subTest(mode=mode):
                vc._selected = list(indices)
                vc._builder_measure(mode, force_open=True)
                initial = vc._coords.copy()
                panel = vc.measure_panel()
                self.assertEqual(panel._order_seg._order, ["0","0.5","1","15","2","3"])
                self.assertGreaterEqual(panel.apply_btn.width(),panel.apply_btn.sizeHint().width())
                panel._slider.setSliderDown(True)
                panel._slider.setValue(620)
                panel._slider.setSliderDown(False)
                self.assertFalse(np.allclose(vc._coords, initial))
                self.assertFalse(vc._history)
                panel.close()
                self.assertIsNone(vc._live_snapshot)
                self.assertFalse(vc._dirty)
                np.testing.assert_allclose(vc._coords, initial, atol=1.e-10)
                self.assertFalse(vc._history)

    def test_default_layout_and_saved_user_choices(self):
        for raw in ({}, {"layout": "bad", "mode": "bad", "sides": {"horizontal": "left"}}):
            settings.set(LAYOUT_KEY, raw)
            self.pal.configure()
            self.assertEqual((self.pal.kind, self.pal.side), ("horizontal", "bottom"))
            self.assertTrue(self.pal.wheel.installed)
        self.configure("horizontal", "top", "normal")
        opts = ToolbarOptions(self.host, first=True)
        self.assertEqual((opts.side.currentData(), opts.mode.currentData()), ("top", "normal"))
        self.configure("classic", "right", "normal")
        self.assertEqual((self.pal.kind, self.pal.side), ("classic", "right"))
        self.assertFalse(self.pal.wheel.installed)

    def test_common_shape_cards_and_advanced_presets_are_independent(self):
        self.assertEqual(shortcut_shapes("N"), ("pyramidal_n", "single_double_pair", "aromatic_pair",
                                                "terminal_triple", "bare"))
        self.assertEqual(shortcut_shapes("O"), ("bent_oxygen", "terminal_oxygen", "bare"))
        self.assertEqual(shortcut_shapes("H"), ("terminal", "bare"))
        self.assertNotIn("octahedral", shortcut_shapes("S"))
        self.assertIn("octahedral", shortcut_shapes("Fe"))
        for sym in tools.ELEMENTS:
            self.assertTrue(1 <= len(shortcut_shapes(sym)) <= 6, sym)
            self.assertTrue(set(shortcut_shapes(sym)).issubset(tools.element_choices(sym)))
        self.assertEqual(normalized_elements([["N", "octahedral"]]), [["N", "octahedral"]])

    def test_shortcut_double_click_and_context_menu_show_only_diagrams(self):
        tools.choose_element(self.vc, "N", "pyramidal_n")
        bar = self.pal.parameters.quick
        n = bar.buttons[3]
        hist = tools.recent_items("element")
        before = self.vc.struct.to_xyz()
        QTest.mouseDClick(n, Qt.LeftButton)
        QTest.mouseRelease(n, Qt.LeftButton)
        self.app.processEvents()
        pop = QApplication.activePopupWidget()
        self.assertIsNotNone(pop)
        self.assertEqual(tuple(c.key for c in pop.cards), shortcut_shapes("N"))
        self.assertTrue(all(not c.text() and not c.icon().isNull() and c.accessibleName() for c in pop.cards))
        self.assertTrue(pop.cards[0].isChecked())
        self.assertFalse(self.ctrl._allowed())
        QTest.keyClick(pop, Qt.Key_Escape)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual(tools.recent_items("element"), hist)
        b = bar.buttons[2]
        pt = b.rect().center()
        self.app.sendEvent(b, QContextMenuEvent(QContextMenuEvent.Mouse, pt, b.mapToGlobal(pt)))
        self.app.processEvents()
        pop = QApplication.activePopupWidget()
        self.assertEqual(tuple(c.key for c in pop.cards), shortcut_shapes("O"))
        QTest.mouseClick(pop.cards[1], Qt.LeftButton)
        self.assertIsNone(QApplication.activePopupWidget())
        self.assertEqual((self.vc._active_element, self.vc._active_fragment), ("O", "terminal_oxygen"))
        self.assertEqual(self.vc.struct.to_xyz(), before)

    def test_unselected_element_double_click_and_group_cards(self):
        from .fragment_catalog import ELEMENT_GROUPS
        from PySide6.QtWidgets import QComboBox

        self.vc._enter_place_mode("element")
        params = self.pal.parameters
        self.assertFalse(params.pick.text())
        self.assertFalse(params.pick.icon().isNull())
        self.assertFalse(params.findChildren(QComboBox))
        for symbol, index in [("O", 2), ("N", 3)]:
            self.assertNotEqual(self.vc._active_element, symbol)
            b = params.quick.buttons[index]
            QTest.mouseClick(b, Qt.LeftButton)
            QTest.mouseClick(b, Qt.LeftButton)
            self.app.processEvents()
            pop = QApplication.activePopupWidget()
            self.assertEqual([c.key for c in pop.fragments], [e.key for e in ELEMENT_GROUPS[symbol]])
            self.assertTrue(all(not c.icon().isNull() and c.accessibleName() for c in pop.fragments))
            with patch.object(self.vc, "_select_fragment_template") as select:
                QTest.mouseClick(pop.fragments[-1], Qt.LeftButton)
                self.assertEqual(select.call_count, 1)
                self.assertEqual(select.call_args.args[1], ELEMENT_GROUPS[symbol][-1].smiles)
            self.assertFalse(self.vc._history)

    def test_custom_shortcut_keys_and_explicit_empty_lists(self):
        from .fragment_catalog import ELEMENT_GROUPS
        from .element_bar import _FragmentChooser

        lib = FragmentLibrary()
        custom = lib.add_custom("自定义乙基", _ethane(), [1, 6])
        dlg = ElementPreferences(None)
        self.addCleanup(dlg.close)
        dlg.slots.setCurrentRow(3)
        self.assertEqual(dlg.fragments.count(), 3)
        dlg.frag_down.click()
        self.assertEqual(dlg.quick_fragments["N"][0], ELEMENT_GROUPS["N"][1].key)
        for _ in range(3):
            dlg.frag_remove.click()
        self.assertEqual(dlg.quick_fragments["N"], [])
        chooser = _FragmentChooser(lib, [], dlg)
        chooser.search.setText("自定义乙基")
        chooser.accept()
        self.assertEqual(chooser.key, custom)
        dlg.slots.setCurrentRow(0)
        def choose_custom(w):
            w.search.setText("自定义乙基")
            w.accept()
            return w.result()

        with patch.object(_FragmentChooser, "exec", choose_custom):
            dlg.frag_add.click()
        self.assertEqual(dlg.quick_fragments["C"], [custom])
        self.assertFalse(settings.get(LAYOUT_KEY).get("quick_fragments"))
        settings.set(LAYOUT_KEY, {"quick_fragments": dlg.quick_fragments})
        _, items = tools.detail_choices("element", "C", lib)
        self.assertEqual(items[-1].key, ("fragment", custom))
        self.assertEqual(tools.shortcut_choices("C", lib)[-1].key, ("fragment", custom))
        self.assertEqual([item.key for item in tools.shortcut_choices("N", lib)], list(shortcut_shapes("N")))
        with patch.object(self.vc, "_select_fragment_template") as select:
            tools.commit(self.vc, "element", "C", items[-1].key, None)
            select.assert_called_once_with("自定义乙基", custom, None, [1, 6])
        self.assertFalse(list(tools.shortcut_fragments("N", lib)))
        self.assertEqual(len(list(tools.shortcut_fragments("O", lib))), 2)

    def test_aromatic_guides_accept_elements_and_groups_with_undo(self):
        from .fragment_catalog import ELEMENT_GROUPS

        vc = self.vc
        for symbol, template, order in (("C", "tetrahedral", 1), ("N", "aromatic_pair", 15),
                                        ("O", "terminal_oxygen", 2), ("H", "terminal", 1)):
            vc.struct = Structure([])
            tools.choose_element(vc, "C", "single_aromatic")
            vc._place_element_at()
            before = vc.struct.copy()
            self.assertEqual([s[2] for s in before.bond_sites], [15, 15])
            tools.choose_element(vc, symbol, template)
            self.assertEqual(vc._placement_target(None, None, 0)[-1], order)
            vc._place_element_at(ov_idx=0)
            self.assertEqual(vc.struct.bond_order(0, before.n_atoms), order)
            self.assertEqual(vc.struct.bond_sites[0], before.bond_sites[1])
            vc._undo()
            self.assertEqual(vc.struct.bond_sites, before.bond_sites)
            self.assertEqual(vc.struct.to_xyz(), before.to_xyz())
        for sym, counts in [("O", [2, 4]), ("N", [3, 3, 2])]:
            for entry, added in zip(ELEMENT_GROUPS[sym], counts):
                before = vc.struct.copy()
                tools.select_shortcut_fragment(vc, entry.key, None)
                self.assertEqual(vc._place_mode, "ring")
                vc._place_ring_at(ov_idx=0)
                self.assertEqual(vc.struct.n_atoms, before.n_atoms + added, entry.key)
                self.assertEqual(vc.struct.bond_order(0, before.n_atoms), 1)
                if entry.en == "Carbonyl":
                    self.assertEqual(vc.struct.bond_order(before.n_atoms, before.n_atoms + 1), 2)
                    self.assertEqual(vc.struct.bond_sites[-1][0], before.n_atoms)
                if entry.en == "Cyano":
                    self.assertEqual(vc.struct.symbol(before.n_atoms), "C")
                    self.assertEqual(vc.struct.bond_order(before.n_atoms, before.n_atoms + 1), 3)
                vc._undo()
                self.assertEqual(vc.struct.to_xyz(), before.to_xyz())
                self.assertEqual(vc.struct.bond_sites, before.bond_sites)

    def test_only_confirmed_shapes_replace_letters_and_keep_their_ink(self):
        from .fragment_icons import element_ink, fragment_icon

        self.vc._builder_pick_element()
        bar = self.pal.parameters.quick
        c, h, o, n, s, cl = bar.buttons[:6]
        self.assertTrue(all(b.icon().isNull() for b in (c, h, o, n, s, cl)))
        self.assertEqual(element_ink("H"), element_ink("C"))
        self.assertEqual(element_ink("C").name().upper(), tools.T.TEXT)
        self.assertGreater(element_ink("O").red(), element_ink("O").blue())
        self.assertGreater(element_ink("N").blue(), element_ink("N").red())
        self.assertGreater(element_ink("S").green(), element_ink("S").blue())
        self.assertGreater(element_ink("Cl").green(), element_ink("Cl").red())
        o.click()
        self.assertTrue(o.icon().isNull())
        n._show_shapes()
        popup = QApplication.activePopupWidget()
        QTest.keyClick(popup, Qt.Key_Escape)
        self.assertTrue(n.icon().isNull())
        n._show_shapes()
        popup = QApplication.activePopupWidget()
        QTest.mouseClick(popup.cards[0], Qt.LeftButton)
        self.assertEqual(n.icon().cacheKey(), fragment_icon("N", "pyramidal_n", compact=True).cacheKey())
        tools.commit(self.vc, "element", "O", "terminal_oxygen", None)
        self.configure("double", "left")
        self.assertEqual(o.icon().cacheKey(), fragment_icon("O", "terminal_oxygen", compact=True).cacheKey())
        self.assertTrue(all(b.icon().isNull() for b in (c, h, s, cl)))
        for compact in (True, False):
            icon = fragment_icon("N", "pyramidal_n", compact=compact)
            pix = icon.pixmap(icon.availableSizes()[0]).toImage()
            self.assertTrue(any(
                pix.pixelColor(x, y).getRgb() == element_ink("N").getRgb()
                for x in range(pix.width() // 3, pix.width() * 2 // 3)
                for y in range(pix.height() // 3, pix.height() * 2 // 3)
            ))

    def test_geometry_and_wheel_language_roundtrip_preserves_history(self):
        from .editor_labels import element_name, shape_name, fragment_name
        from .fragment_library import LibraryEntry

        tools.choose_element(self.vc, "N", "pyramidal_n")
        lib = FragmentLibrary({})
        custom = LibraryEntry("custom:local", "我的片段", "alias", "", [0, None], True)
        prefs = tools.WheelPreferences({}, self.host)
        elements = ElementPreferences([["N", "pyramidal_n"]], self.host)
        initial = (tools.recent_items("element"), self.vc.struct.to_xyz(), elements.value())
        self.assertEqual(shape_name("pyramidal_n"), "三角锥")
        self.assertEqual(shape_name("bare"), "裸原子")
        self.assertEqual(shape_name("single_double_pair"), "单键＋双键")
        for language in ("en_US", "zh_CN"):
            i18n.set_language(language, persist=False)
            self.assertEqual((tools.recent_items("element"), self.vc.struct.to_xyz(), elements.value()), initial)
            self.assertEqual(fragment_name(custom), "我的片段")
            self.assertIn(shape_name("pyramidal_n"), self.pal.parameters.pick.toolTip())
            self.assertEqual(elements.shape.currentText(), shape_name("pyramidal_n"))
            if language == "en_US":
                self.assertEqual(prefs.slots[0].text(), "C")
                self.assertIn("Carbon", prefs.slots[0].toolTip())
                for sym in tools.ELEMENTS:
                    self.assertTrue(element_name(sym).isascii())
                    for key in tools.element_choices(sym):
                        self.assertNotRegex(shape_name(key), "[一-鿿]")
                for item in tools.main_choices(self.vc, "ring", lib):
                    self.assertNotRegex(item.title, "[一-鿿]")
                _, choices = tools.detail_choices("element", "N", lib)
                self.assertEqual(choices[0].title, "Pyramidal")
                self.assertTrue(all("·" not in c.title for c in choices))
                self.assertEqual(self.pal.parameters.quick.buttons[3].shape, "pyramidal_n")
        self.assertIn("三角锥", self.pal.parameters.pick.toolTip())

    def test_shortcuts_stay_put_when_first_click_changes_geometry_label(self):
        self.vc._enter_place_mode("element")
        bar = self.pal.parameters.quick
        for w in (920, 530):
            self.host.resize(w, 620)
            self.app.processEvents()
            for b in bar.buttons[:6]:
                pos = b.mapToGlobal(b.rect().center())
                QTest.mouseClick(b, Qt.LeftButton)
                self.app.processEvents()
                self.assertEqual(b.mapToGlobal(b.rect().center()), pos, b.symbol)
                self.assertEqual(b.symbol, self.vc._active_element)
                self.assertTrue(b.isChecked())

    def test_all_layouts_preserve_state_measurements_and_tools(self):
        vc, pal = self.vc, self.pal
        vc._selected = [0, 1]
        tools.invoke(vc, "order:2")
        vc._builder_measure("bond")
        vc._active_ring_site = [2, None]
        current = vc._active_fragment
        before = dict(pal.tools)
        for kind in LAYOUTS:
            horizontal = kind == "horizontal"
            for side in (("bottom", "top") if horizontal else ("right", "left")):
                self.configure(kind, side)
                self.assertEqual(pal.tools, before)
                self.assertEqual((vc._selected, vc.measure_picks), ([0, 1], [0, 1]))
                self.assertEqual((vc._active_fragment, vc._active_ring_site), (current, [2, None]))
                self.assertEqual((len(vc._history), vc.struct.bond_order(0, 1)), (1, 2))
                self.assertTrue(vc.measure_panel().isVisible())
                self.assertFalse(pal.geometry().intersects(vc.measure_panel().geometry()))
                self.assertEqual({"bottom": self.host.height()-pal.height()-pal.y(),
                                  "right": self.host.width()-pal.width()-pal.x(),
                                  "left": pal.x(), "top": pal.y()}[side], 12)
        vc._undo()
        self.assertEqual(vc.struct.bond_order(0, 1), 1)

    def test_drag_saved_separately_resize_clamp_and_home(self):
        self.configure("classic", "left")
        handle = self.pal._handle
        QTest.mousePress(handle, Qt.LeftButton, pos=QPoint(5, 5))
        QTest.mouseMove(handle, QPoint(95, 25))
        QTest.mouseRelease(handle, Qt.LeftButton, pos=QPoint(5, 5))
        pos = self.pal.pos()
        self.assertGreater(pos.x(), 12)
        self.configure("horizontal", "bottom")
        self.assertNotIn("horizontal", saved_positions())
        self.configure("classic", "left")
        self.assertEqual(self.pal.pos(), pos)
        self.host.resize(160, 270)
        self.app.processEvents()
        self.assertTrue(self.host.rect().contains(handle.mapTo(self.host, handle.rect().center())))
        self.host.resize(910, 680)
        settings.set(POSITIONS, {**saved_positions(), "vertical": [75, 32]})
        self.pal.home.click()
        self.assertEqual(self.pal.x(), 12)
        self.assertEqual(saved_positions(), {"vertical": [75, 32]})

    def test_element_bar_all_layouts_and_positioned_inward(self):
        self.vc._enter_place_mode("element")
        for kind, side in (("horizontal", "bottom"), ("vertical", "right")):
            self.configure(kind, side)
            params = self.pal.parameters
            self.assertTrue(params.isVisible())
            if side == "bottom":
                self.assertLess(params.geometry().bottom(), self.pal.y())
            else:
                self.assertLess(params.geometry().right(), self.pal.x())
            pos = params.mapTo(self.host, QPoint(2, 2))
            self.assertTrue(self.vc._over_panel((pos.x(), pos.y())))
        for kind in ("classic", "double"):
            self.configure(kind, "right")
            self.assertTrue(params.quick.isVisible())
            self.assertLess(params.geometry().right(), self.pal.x())
            self.assertEqual(self.vc._place_mode, "element")
        self.vc._cancel_place_mode()
        self.assertTrue(params.isHidden())

    def test_preferences_are_a_draft_and_only_reset_changed_layout(self):
        settings.set(POSITIONS, {"horizontal": [23, 44], "classic": [33, 55]})
        opts = ToolbarOptions(self.host)
        opts.cards["horizontal"].click()
        opts.side.setCurrentIndex(opts.side.findData("top"))
        self.assertFalse(settings.get(CHOSEN, False))
        self.assertEqual(len(saved_positions()), 2)
        self.assertEqual(opts.commit_extras(), {CHOSEN: True, POSITIONS: {"classic": [33, 55]}})
        self.assertEqual(opts.commit_extras(), {})
        self.assertEqual(opts.value()["sides"]["horizontal"], "top")

    def test_lists_swap_resize_reset_and_cancel(self):
        original = {"element": ["H", "C", "N", "O"]}
        dlg = tools.WheelPreferences(original, self.host)
        dlg.select(0)
        item = next(dlg.list.item(i) for i in range(dlg.list.count()) if dlg.list.item(i).data(Qt.UserRole) == "C")
        dlg._pick(item)
        self.assertEqual(dlg.value()["element"][:2], ["C", "H"])
        dlg.count.setCurrentIndex(dlg.count.findData(6))
        self.assertEqual(len(set(dlg.keys)), 6)
        dlg.groups.setCurrentIndex(dlg.groups.findData("bond_angle"))
        dlg.count.setCurrentIndex(dlg.count.findData(8))
        self.assertEqual(len(set(dlg.keys)), 8)
        dlg.reset_group()
        self.assertNotIn("bond_angle", dlg.value())
        self.assertEqual(len(dlg.value()["element"]), 6)
        dlg.reject()
        self.assertEqual(original, {"element": ["H", "C", "N", "O"]})
        self.assertEqual(settings.get(LAYOUT_KEY), {"mode": "modern"})
        for group in tools.group_titles():
            choices = tools.main_choices(self.vc, group, dlg.lib)
            self.assertIn(len(choices), (4, 6, 8))
            self.assertTrue(all(not c.icon.isNull() for c in choices))

    def test_short_press_drag_threshold_and_normal_mode(self):
        btn = self.pal.tools["box"]
        QTest.mouseClick(btn, Qt.LeftButton)
        self.assertEqual(self.vc._tool_mode, "box")
        self.assertFalse(self.ctrl.timer.isActive())
        QTest.mousePress(btn, Qt.LeftButton)
        self.assertTrue(self.ctrl.timer.isActive())
        QTest.mouseMove(btn, btn.rect().center()+QPoint(8, 0))
        self.assertFalse(self.ctrl.timer.isActive())
        QTest.mouseRelease(btn, Qt.LeftButton)
        self.configure("classic", "left", "normal")
        self.assertFalse(self.ctrl.installed)
        QTest.mousePress(btn, Qt.LeftButton)
        self.assertFalse(self.ctrl.timer.isActive())
        QTest.mouseRelease(btn, Qt.LeftButton)

    def test_quick_element_wheel_matches_picker_and_commits_once(self):
        from .fragment_catalog import ELEMENT_GROUPS
        self.vc._enter_place_mode("element")
        quick = self.pal.parameters.quick
        original = self.vc._active_element
        for index, symbol in enumerate(("C", "H", "O", "N", "S", "Cl")):
            wheel = self.start_tab(quick.buttons[index])
            self.assertEqual(wheel.title, symbol)
            self.assertEqual([item.key for item in wheel.choices],
                             list(shortcut_shapes(symbol)) +
                             [("fragment", e.key) for e in ELEMENT_GROUPS.get(symbol, ())])
            self.assertTrue(all(not item.icon.isNull() for item in wheel.choices))
            self.release_tab()
            self.assertEqual(self.vc._active_element, original)
        b = quick.buttons[2]
        QTest.mousePress(b, Qt.LeftButton)
        QTest.qWait(410)
        wheel = self.ctrl.wheel
        self.assertEqual(wheel.shortcut, "O")
        self.assertEqual(self.vc._active_element, original)
        pos = wheel.center + polar(wheel._angles[1], 81).toPoint()
        QTest.mouseRelease(wheel, Qt.LeftButton, pos=wheel.mapFromGlobal(pos))
        self.assertEqual(self.vc._active_element, "O")
        self.assertEqual(self.vc._active_fragment, shortcut_shapes("O")[1])
        wheel = self.start_tab(quick.buttons[3])
        wheel.track(wheel.center + polar(wheel._angles[-1], 81).toPoint())
        with patch.object(self.vc, "_select_fragment_template") as select:
            self.release_tab()
            self.assertEqual(select.call_count, 1)
            self.assertEqual(select.call_args.args[1], ELEMENT_GROUPS["N"][-1].smiles)
        self.assertFalse(self.vc._history)

    def test_hold_release_only_confirms_once_and_never_fires_short_press(self):
        btn = self.pal.tools["ring"]
        with patch.object(self.vc, "_select_fragment_template", wraps=self.vc._select_fragment_template) as select:
            QTest.mousePress(btn, Qt.LeftButton)
            QTest.qWait(400)
            wheel = self.ctrl.wheel
            self.assertIsNotNone(wheel)
            self.assertFalse(btn.isDown())
            pos = wheel.center + QPoint(80, 0)
            QTest.mouseMove(wheel, wheel.mapFromGlobal(pos))
            self.assertFalse(select.called)
            QTest.mouseRelease(self.host, Qt.LeftButton, pos=self.host.mapFromGlobal(pos))
            select.assert_called_once()
            self.assertFalse(btn._primary_timer.isActive())
            self.assertIsNone(self.ctrl.wheel)
            self.assertEqual(self.vc._active_ring_key, tools.DEFAULTS["ring"][2])
            self.assertEqual(len(self.vc._history), 0)

    def test_tab_place_once_empty_and_anchor_then_one_undo(self):
        vc = self.vc
        for struct, anchor, count in ((Structure(), None, 12), (_ethane(), 2, 18)):
            vc.struct = struct
            vc._sync()
            vc._selected = [] if anchor is None else [anchor]
            vc._cancel_place_mode()
            before = vc.struct.to_xyz()
            wheel = self.start_tab(self.pal.tools["ring"])
            QTest.mouseMove(wheel, wheel.mapFromGlobal(wheel.center-QPoint(0, 80)))
            self.assertEqual(vc.struct.to_xyz(), before)
            self.release_tab()
            self.assertEqual((vc.struct.n_atoms, len(vc._history)), (count, 1))
            vc._undo()
            self.assertEqual(vc.struct.to_xyz(), before)

    def test_context_lock_and_cancel_no_side_effects(self):
        vc = self.vc
        vc._enter_place_mode("ring")
        for reason in ("escape", "center", "outside", "blur", "changed"):
            wheel = self.start_tab(self.host)
            self.assertEqual(wheel.group, "ring")
            wheel.track(wheel.center-QPoint(0, 80))
            wheel.track(wheel.center+polar(wheel.STEP, 168).toPoint())
            self.assertEqual(wheel.selection(), (tools.DEFAULTS["ring"][0], ["ring", 0]))
            if reason == "escape":
                QTest.keyPress(wheel, Qt.Key_Escape)
            elif reason == "center":
                wheel.track(wheel.center)
            elif reason == "outside":
                wheel.track(wheel.center+QPoint(0, 163))
                self.assertIsNone(wheel.selection())
            elif reason == "blur":
                QApplication.sendEvent(self.host, QEvent(QEvent.WindowDeactivate))
            else:
                vc._topo_version += 1
            self.release_tab()
            self.assertFalse(settings.get("fragment_sites", {}))
            self.assertFalse(settings.get(RECENT_KEY, []))
            self.assertFalse(vc._history)
            self.assertEqual(vc._place_mode, "ring")

    def test_wheel_trigger_exclusions(self):
        box = QLineEdit(self.host)
        box.show()
        box.setFocus()
        self.assertFalse(self.ctrl._allowed())
        self.host.setFocus()
        self.vc._drag_kind = "rotate"
        self.assertFalse(self.ctrl._allowed())
        self.vc._drag_kind = None
        self.assertTrue(self.ctrl._allowed())
        modified = QKeyEvent(QEvent.KeyPress, Qt.Key_Tab, Qt.ControlModifier)
        self.assertFalse(self.ctrl.eventFilter(self.host, modified))

    def test_full_circle_keeps_directions_and_press_cancel_at_every_edge(self):
        rect = self.pal.screen().availableGeometry()
        for group in ("bond_len", "element", "ring"):
            reference = ToolWheel(self.pal, group, rect.center())
            self.assertEqual(reference.center, rect.center())
            rim = math.ceil(reference.MAIN_RADIUS * reference.factor)
            for x in (rect.left(), rect.center().x(), rect.right()):
                for y in (rect.top(), rect.center().y(), rect.bottom()):
                    point = QPoint(x, y)
                    with self.subTest(group=group, x=x, y=y):
                        wheel = ToolWheel(self.pal, group, point)
                        self.assertEqual(wheel.origin, point)
                        self.assertTrue(rect.contains(wheel.geometry()))
                        self.assertTrue(wheel.geometry().contains(wheel.center - QPoint(rim, rim)))
                        self.assertTrue(wheel.geometry().contains(wheel.center + QPoint(rim-1, rim-1)))
                        self.assertAlmostEqual(wheel.step * len(wheel.choices), math.tau)
                        self.assertEqual(wheel._angles, reference._angles)
                        self.assertEqual([c.key for c in wheel.choices], [c.key for c in reference.choices])
                        for i, angle in enumerate(wheel._angles):
                            hit = wheel.center + polar(angle, wheel._main_r * wheel.factor).toPoint()
                            self.assertTrue(rect.contains(hit))
                            wheel.track(hit)
                            self.assertEqual(wheel.index, i)
                        for cancel in (wheel.center, point):
                            wheel.track(cancel)
                            self.assertIsNone(wheel.selection())
                        wheel.deleteLater()
            # The outer submenu must not push an otherwise visible main circle away.
            point = QPoint(rect.center().x(), rect.bottom() + 1 - rim)
            wheel = ToolWheel(self.pal, group, point)
            self.assertEqual(wheel.center, point)
            wheel.deleteLater()
            reference.deleteLater()

    def test_corner_secondary_choices_stay_accessible_without_moving_main_circle(self):
        rect = self.pal.screen().availableGeometry()
        for point in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
            wheel = ToolWheel(self.pal, "element", point)
            center = QPoint(wheel.center)
            tested = 0
            for i, angle in enumerate(wheel._angles):
                wheel.track(center + polar(angle, wheel._main_r * wheel.factor).toPoint())
                wheel.track(center + polar(angle, (wheel.MAIN + 5) * wheel.factor).toPoint())
                self.assertEqual(wheel.center, center)
                for j in range(len(wheel.details)):
                    tested += 1
                    ray = wheel._detail_angles[j]
                    hit = center + polar(ray, wheel._outer_r * wheel.factor).toPoint()
                    self.assertTrue(wheel.geometry().contains(hit))
                    wheel.track(hit)
                    self.assertEqual((wheel.index, wheel.detail), (i, j))
                    self.assertEqual(wheel.selection(), (wheel.choices[i].key, wheel.details[j].key))
            self.assertGreater(tested, 0)
            wheel.deleteLater()

    def test_element_defaults_and_remembered_direction(self):
        vc = self.vc
        wheel = self.start_tab(self.pal.tools["element"])
        wheel.track(wheel.center-QPoint(0, 163))
        self.assertEqual(wheel.selection(), ("C", "tetrahedral"))
        wheel.track(wheel.center+polar(wheel.STEP, 168).toPoint())
        chosen = wheel.selection()[1]
        self.assertNotEqual(chosen, "tetrahedral")
        self.assertFalse(settings.get(tools.ELEMENT_MEMORY, {}))
        self.release_tab()
        self.assertEqual(vc._active_fragment, chosen)
        self.assertEqual(tools.element_default("C"), chosen)
        self.assertEqual(tools.element_default("N"), "pyramidal_n")
        wheel = self.start_tab(self.host)
        wheel.track(wheel.center-QPoint(0, 165))
        self.assertEqual(wheel.selection(), ("C", chosen))
        wheel.track(wheel.center-QPoint(0, 87))
        self.assertFalse(wheel.expanded)
        self.assertEqual(wheel.selection(), ("C", chosen))
        self.release_tab()

    def test_sites_numbering_invalid_memory_deduplication_and_revalidation(self):
        lib = FragmentLibrary()
        keys = tools.DEFAULTS["ring"]
        benzene, pyridine = keys[0], keys[6]
        settings.set("fragment_sites", {pyridine: [0, None], benzene: ["ring", 91]})
        ben_default, choices = tools.detail_choices("ring", benzene, lib)
        self.assertEqual(ben_default, [0, None])
        self.assertEqual([c.key for c in choices], [[0, None], ["ring", 0], "picker"])
        self.assertEqual(tools.site_options(lib.structure(benzene)),
                         [[i, None] for i in range(6)] + [["ring", 0]])
        pyr_default, choices = tools.detail_choices("ring", pyridine, lib)
        self.assertEqual(pyr_default, [3, None])
        self.assertNotIn([0, None], [c.key for c in choices])
        self.assertCountEqual([c.key for c in choices], [[1, None], [2, None], [3, None], ["ring", 0], "picker"])
        _, choices = tools.detail_choices("ring", keys[4], lib)
        self.assertEqual(choices[-1].key, "picker")
        self.assertNotIn(["ring", 0], [c.key for c in choices])
        with patch.object(self.vc, "_select_fragment_template") as select:
            tools.commit(self.vc, "ring", pyridine, [0, None], None)
            select.assert_not_called()
            tools.commit(self.vc, "ring", benzene, ["ring", 0], None)
            tools.commit(self.vc, "ring", keys[1], [0, 2], None)
            self.assertEqual(select.call_count, 2)
        self.assertEqual(remembered_site(benzene, None), ["ring", 0])
        self.assertEqual(remembered_site(keys[1], None), [0, 2])
        same = [e for e in lib.all_entries() if e.smiles == lib.entry(benzene).smiles and e.key != benzene]
        self.assertTrue(same)
        self.assertTrue(all(remembered_site(e.key, None) is None for e in same))

    def test_overflow_picker_uses_correct_fragment_and_cancel_discards(self):
        key = tools.DEFAULTS["ring"][4]
        tools.commit(self.vc, "ring", key, "picker", None)
        picker = self.vc._active_popover
        self.assertEqual(picker._current.key, key)
        self.assertFalse(self.ctrl._allowed())
        picker.site_view.set_site([2, 10], emit=True)
        picker.close()
        self.assertIsNone(remembered_site(key, None))
        self.assertFalse(self.vc._history)

    def test_edit_feedback_follows_active_language(self):
        from types import SimpleNamespace
        from vispy import keys
        from .chemistry import bond_order_name

        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        vc = self.vc
        for code, single in (("en_US", "Single"), ("zh_CN", "单键")):
            i18n.set_language(code, persist=False)
            vc.status_log.clear()
            vc._selected = [0]
            vc._run_add_hydrogens()
            vc._on_key(SimpleNamespace(key=keys.ESCAPE, modifiers=[], text=""))
            self.assertFalse(vc._selected)
            vc._remove_hydrogens()
            vc._run_add_hydrogens()
            vc._undo()
            vc._undo()
            self.assertEqual(vc.struct.n_atoms, 8)
            self.assertEqual(bond_order_name(1.0), single)
            self.assertGreaterEqual(len(vc.status_log), 6)
            if code == "en_US":
                self.assertNotRegex(" ".join(vc.status_log), "[一-鿿]")
                self.assertIn("Selection cleared", vc.status_log)
                self.assertIn("Aromatic", bond_order_name(1.5))
            else:
                self.assertIn("已清空选择", vc.status_log)
                self.assertEqual(bond_order_name(1.5), "芳香键")

    def test_open_fragment_picker_relabels_in_place(self):
        from .editor_labels import fragment_name

        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        key = tools.DEFAULTS["ring"][4]
        self.vc._fragment_dialog(anchor=0, entry_key=key)
        picker = self.vc._active_popover
        self.addCleanup(picker.close)
        picker.site_view.set_site([2, 10], emit=True)
        menu = picker.btn_import.menu()
        original = [a.text() for a in menu.actions()]
        for language in ("en_US", "zh_CN"):
            i18n.set_language(language, persist=False)
            self.assertEqual(picker._current.key, key)
            self.assertEqual(picker.site_view.site(), [2, 10])
            self.assertEqual(picker.search_edit.text(), fragment_name(picker._current))
            self.assertIn("C1", picker.hint_lbl.text())
            actions = [a.text() for a in menu.actions()]
            if language == "en_US":
                self.assertNotRegex(picker.hint_lbl.text() + "".join(actions), "[一-鿿]")
            else:
                self.assertEqual(actions, original)
            self.assertIsNone(remembered_site(key, None))
        picker.search_edit.setText("cyclo")
        i18n.set_language("en_US", persist=False)
        self.assertEqual(picker.search_edit.text(), "cyclo")

    def test_chair_equivalence_preserves_hydrogen_and_exact_memory(self):
        lib = FragmentLibrary()
        key = tools.DEFAULTS["ring"][4]
        st = lib.structure(key)
        all_sites = tools.site_options(st)
        self.assertEqual(len(all_sites), 18)
        for desired in ([0, None], [4, 14], [5, 17]):
            settings.set("fragment_sites", {key: desired})
            default, choices = tools.detail_choices("ring", key, lib)
            self.assertEqual(default, desired)
            self.assertEqual(choices[0].key, desired)
            self.assertEqual(choices[-1].key, "picker")
            self.assertEqual(len(choices), 3)
            hydrogens = [tools.fa.resolve_hydrogen(st, tools.fa.FragmentSite(*c.key)) for c in choices[:-1]]
            self.assertEqual({h % 2 for h in hydrogens}, {0, 1})
            with patch.object(self.vc, "_select_fragment_template") as select:
                tools.commit(self.vc, "ring", key, desired, None)
                select.assert_called_once_with(lib.entry(key).name, lib.entry(key).smiles, None, desired)
        self.assertEqual(tools.site_options(st), all_sites)

    def test_site_symmetry_checks_geometry_types_and_bond_orders(self):
        lib = FragmentLibrary()
        st = lib.structure(tools.DEFAULTS["ring"][0])
        opts = tools.site_options(st)
        self.assertEqual(len(representative_sites(st, opts, [0, None])), 2)
        st.set_bond_order(0, 1, 1)
        self.assertGreater(len(representative_sites(st, opts, [0, None])), 2)
        st = lib.structure(tools.DEFAULTS["ring"][0])
        st.atoms[1].x += .3
        self.assertGreater(len(representative_sites(st, opts, [0, None])), 2)
        _, meth = tools.detail_choices("ring", tools.DEFAULTS["ring"][1], lib)
        self.assertEqual([c.key for c in meth], [[0, None], "picker"])
        _, ben = tools.detail_choices("ring", tools.DEFAULTS["ring"][0], lib, [4, 10])
        self.assertEqual(ben[0].key, [4, 10])

    def test_all_templates_retain_default_and_bounded_menu(self):
        lib = FragmentLibrary({})
        for e in lib.all_entries():
            st = lib.structure(e.key)
            opts = tools.site_options(st)
            default = tools.site_default(e, st, opts)
            self.assertIn(default, opts, e.key)
            representatives = representative_sites(st, opts, default)
            self.assertIn(default, representatives, e.key)
            self.assertTrue(all(k in opts for k in representatives))

    def test_copy_and_quick_element_draft(self):
        opts = ToolbarOptions(self.host)
        opts.mode.setCurrentIndex(0)
        self.assertEqual(opts.hint.text(), "点击即可使用，双击或右键展开更多内容")
        opts.mode.setCurrentIndex(1)
        self.assertEqual(opts.hint.text(), "鼠标对准分子编辑工具，点击Tab或长按左键会发生一些有趣的事")
        saved = []
        dlg = ElementPreferences(saved, self.host)
        self.assertEqual([s for s, _ in dlg.value()], ["C", "H", "O", "N", "S", "Cl"])
        dlg._shape_changed(dlg.shape.findData("single_triple"))
        dlg.down.click()
        self.assertEqual(dlg.value()[1], ["C", "single_triple"])
        dlg.add.click()
        dlg._symbol_changed(dlg.symbol.findData("Fe"))
        self.assertEqual(dlg.value()[-1], ["Fe", None])
        dlg.remove.click()
        self.assertEqual(len(dlg.value()), 6)
        dlg.reject()
        self.assertFalse(saved)
        self.assertEqual(normalized_elements([["C", "garbage"], ["Xx", None], ["C", "tetrahedral"]]),
                         [["C", None]])

    def test_bar_pinned_follow_and_only_most_recent_unlisted_element(self):
        self.assertEqual(shortcut_values([])[-1], (None, None))
        self.configure("horizontal", "bottom", "normal")
        self.vc._enter_place_mode("element")
        bar = self.pal.parameters.quick
        self.assertEqual([b.text() for b in bar.buttons if b.isVisible()], ["C", "H", "O", "N", "S", "Cl"])
        tools.choose_element(self.vc, "F", "terminal")
        tools.choose_element(self.vc, "P", "tetrahedral")
        tools.choose_element(self.vc, "C", "two_double")
        self.assertEqual((bar.recent.symbol, bar.recent.shape), ("P", "tetrahedral"))
        bar.buttons[2].click()
        self.assertEqual(self.vc._active_element, "O")
        bar.buttons[0].click()
        self.assertEqual(self.vc._active_fragment, "two_double")
        bar.recent.click()
        self.assertEqual((self.vc._active_element, self.vc._active_fragment), ("P", "tetrahedral"))
        settings.set(LAYOUT_KEY, {"layout": "classic", "quick_elements": [["C", "single_triple"], ["P", None]]})
        self.pal.configure()
        self.assertEqual(bar.recent.symbol, "O")
        self.assertEqual(tools.element_default("C"), "two_double")
        bar.buttons[0].click()
        self.assertEqual(self.vc._active_fragment, "single_triple")
        self.assertFalse(self.vc._history)
        self.host.resize(460, 400)
        self.app.processEvents()
        self.assertTrue(self.host.rect().contains(self.pal.parameters.geometry()))

    def test_recent_directions_resolve_snapshots_independently_of_memory(self):
        dlg = tools.WheelPreferences({}, self.host)
        for i in (1, 2):
            dlg.select(i)
            dlg._automatic_slot(i)
        saved = dlg.value()
        self.assertEqual(saved["element"][1:3], list(tools.RECENT_SLOTS[:2]))
        self.pal.config["favorites"] = saved
        lib = FragmentLibrary()
        blank = tools.main_choices(self.vc, "element", lib)
        self.assertFalse(blank[1].active or blank[2].active)
        self.assertFalse(blank[1].icon.isNull())
        tools.remember_element("C", "single_triple")
        tools.remember_element("C", "two_double")
        tools.remember_element("C", "two_double")
        wheel = self.start_tab(self.pal.tools["element"])
        self.assertEqual([c.recent for c in wheel.choices[1:3]], [1, 2])
        wheel.track(wheel.center+polar(wheel._angles[1], wheel._main_r).toPoint())
        self.assertEqual(wheel.selection(), ("C", "two_double"))
        wheel.track(wheel.center+polar(wheel._angles[2], wheel._main_r).toPoint())
        self.assertEqual(wheel.selection(), ("C", "single_triple"))
        wheel.track(wheel.center+polar(wheel._angles[2], wheel._outer_r).toPoint())
        self.assertEqual(wheel.selection(), ("C", "single_triple"))
        self.assertEqual(tools.element_default("C"), "two_double")
        self.release_tab()
        self.assertEqual(self.vc._active_fragment, "single_triple")
        self.assertEqual(tools.recent_elements()[:2], [("C", "single_triple"), ("C", "two_double")])
        self.assertEqual(self.pal.config["favorites"], saved)
        dlg.reject()

    def test_recent_fragments_preserve_site_and_disabled_actions_keep_rank(self):
        lib = FragmentLibrary()
        key = tools.DEFAULTS["ring"][4]
        favorites = self.pal.config["favorites"]
        for group in ("ring", "rotate"):
            favorites[group] = [*tools.RECENT_SLOTS[:2], *tools.DEFAULTS[group][:2]]
        with patch.object(self.vc, "_select_fragment_template"):
            tools.commit(self.vc, "ring", key, [4, 14], None)
            tools.commit(self.vc, "ring", key, [5, 17], None)
        wheel = self.start_tab(self.pal.tools["ring"])
        wheel.track(wheel.center+polar(wheel._angles[1], wheel._main_r).toPoint())
        self.assertEqual(wheel.selection(), (key, [4, 14]))
        wheel.track(wheel.center+polar(wheel._angles[1], wheel._outer_r).toPoint())
        self.assertEqual(wheel.selection(), (key, [4, 14]))
        QTest.keyPress(wheel, Qt.Key_Escape)
        self.release_tab()
        self.assertEqual(tools.recent_items("ring")[0], [key, [5, 17]])
        self.pal.tools["box"].click()
        self.pal.tools["lasso"].click()
        self.assertEqual([c.key for c in tools.main_choices(self.vc, "rotate", lib)[:2]], ["lasso", "box"])

    def test_measurement_actions_use_real_editor_transactions(self):
        vc = self.vc
        self.assertFalse(tools.enabled(vc, "order:2"))
        vc._selected = [2, 0, 1]
        tools.invoke(vc, "angle:120")
        self.assertAlmostEqual(vc.struct.angle(2, 0, 1), 120.)
        self.assertFalse(vc._history)
        vc.measure_panel().apply_btn.click()
        self.assertEqual(len(vc._history), 1)
        vc.measure_panel().set_mode(None)
        vc._selected = [0, 1]
        vc._builder_measure("bond")
        tools.invoke(vc, "order:2")
        self.assertEqual(vc.struct.bond_order(0, 1), 2)
        vc._undo()
        self.assertEqual(vc.struct.bond_order(0, 1), 1)
