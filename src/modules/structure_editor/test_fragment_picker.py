"""片段库窗口、用户库管理与按连接位点接入的回归测试（离屏）。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtWidgets import QApplication

from modules.structure_editor import fragment_catalog as fc
from modules.structure_editor import fragment_library, fragment_picker
from modules.structure_editor.fragment_library import FAVORITES, FragmentLibrary, structure_from_selection
from modules.structure_editor.fragment_picker import FragmentPickerPopover, attached_formula
from modules.structure_editor.model import Atom, Structure
from modules.structure_editor.test_modeling_upgrades import _ethane, _make_stub_vc


class _MemSettings:
    def __init__(self):
        self.data = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


def _patched_settings(testcase):
    mem = _MemSettings()
    for mod in (fragment_picker, fragment_library):
        p = patch.object(mod, "settings", mem)
        p.start()
        testcase.addCleanup(p.stop)
    return mem


class FragmentPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.mem = _patched_settings(self)

    def _pop(self, **kw):
        pop = FragmentPickerPopover(**kw)
        self.addCleanup(pop.deleteLater)
        pop.resize(980, 560)
        return pop

    def _goto(self, pop, label):
        labels = [pop.nav.item(i).text() for i in range(pop.nav.count())]
        pop.nav.setCurrentRow(labels.index(label))

    def test_navigation_grid_and_commit_with_custom_site(self):
        pop = self._pop()
        labels = [pop.nav.item(i).text() for i in range(pop.nav.count())]
        self.assertEqual(labels, ["常用"] + [c.label for c in fc.categories()[1:]])
        self.assertEqual(pop.grid.count(), len(fc.categories()[0].entries))
        self.assertEqual(pop.name_lbl.text(), "苯")
        self.assertEqual(pop.site_lbl.text(), "C1")

        self._goto(pop, "官能团")
        key = fc.find_by_name("甲氧基").key
        pop._select_key(key)
        self.assertEqual(pop.name_lbl.text(), "甲氧基")
        self.assertEqual(pop.site_lbl.text(), "O1")
        self.assertFalse(pop.btn_reset_site.isEnabled())
        pop.site_view.pick(1)
        self.assertEqual(pop.site_lbl.text(), "C2")
        self.assertTrue(pop.btn_reset_site.isEnabled())
        self.assertEqual(self.mem.data["fragment_sites"][key], [1, None])

        got = []
        pop.selected.connect(lambda *a: got.append(a))
        pop.grid.itemActivated.emit(pop.grid.currentItem())
        pop.grid.itemActivated.emit(pop.grid.currentItem())   # 仅触发一次
        self.assertEqual(got, [("甲氧基", "OC", [1, None])])
        self.assertEqual(self.mem.data["fragment_recent"][0], key)
        self.assertEqual(self.mem.data["fragment_last_category"], "functional")

        pop2 = self._pop()
        self.assertEqual(pop2.nav.item(0).text(), "最近使用")
        self.assertEqual(pop2.nav.currentItem().text(), "官能团")

    def test_pick_hydrogen_reject_and_ring_site(self):
        pop = self._pop()
        pop.search_edit.setText("叔丁基")
        st = pop._struct
        self.assertEqual(pop.site_lbl.text(), "C2")
        h = next(nb for nb in st.neighbors(0) if st.symbol(nb) == "H")
        pop.site_view.pick(h)
        self.assertEqual(pop.site_view.site(), [0, h])
        msgs = []
        pop.site_view.rejected.connect(msgs.append)
        pop.search_edit.setText("三苯基膦")
        pop.site_view.pick(0)
        self.assertTrue(msgs and "没有可取代的氢" in msgs[0])
        # 平面环提供 η 环中心位点；η⁶ 苯条目默认即为环中心
        pop.search_edit.setText("Benzene (eta6)")
        self.assertEqual(pop.site_lbl.text(), "η⁶ 环中心")
        self.assertIn("C₆H₆", pop.meta_lbl.text())      # η 配位不扣除氢
        pop.search_edit.setText("吡啶")
        self.assertEqual(len(pop.site_view.rings()), 1)
        pop.site_view.pick(("ring", 0))
        self.assertEqual(pop.site_lbl.text(), "η⁶ 环中心")

    def test_search_empty_and_alias(self):
        pop = self._pop()
        pop.search_edit.setText("苯基")
        self.assertIn("苯基", [pop.grid.item(i).text() for i in range(pop.grid.count())])
        pop.search_edit.setText("C1CCCCC1")
        self.assertEqual([pop.grid.item(i).text() for i in range(pop.grid.count())], ["环己烷"])
        pop.search_edit.setText("无此片段")
        self.assertFalse(pop.btn_place.isEnabled())
        self.assertFalse(pop.empty_lbl.isHidden())

    def test_favorites_custom_libraries_and_reordering(self):
        pop = self._pop()
        # Popover 样式仅作用于自身，不向子 QMenu 透传透明背景（防止黑底菜单）
        self.assertIn("QFrame#uiPopover", pop.styleSheet())
        self.assertIn("background:", pop.btn_import.menu().styleSheet())
        self._goto(pop, "饱和杂环")
        morph = fc.find_by_name("吗啉").key
        pop._select_key(morph)
        # 内置库禁止内部拖动排序，常用库与自定义库允许拖动排序
        self.assertFalse(pop.grid.reorder_enabled)
        # 预览区放置按钮上方提供「加入常用」与「加入库…」快捷按钮
        self.assertEqual(pop.btn_add_fav.text(), "加入常用")
        self.assertTrue(pop.btn_add_lib.isEnabled())
        pop.btn_add_fav.click()                           # 快捷按钮 → 加入常用
        self.assertTrue(pop.lib.is_favorite(morph))
        self.assertEqual(pop.btn_fav.text(), "★")
        self.assertEqual(pop.btn_add_fav.text(), "移出常用")
        # 常用库启用内部拖动重排
        self._goto(pop, "常用")
        self.assertTrue(pop.grid.reorder_enabled)

        lib_key = pop.create_library(label="我的配体")
        self.assertEqual(pop.nav.currentItem().text(), "我的配体")
        self.assertEqual(pop.grid.count(), 0)
        self.assertFalse(pop.btn_add_fav.isEnabled())
        self.assertFalse(pop.btn_add_lib.isEnabled())
        pop._add_to_category(lib_key, morph)
        pop._add_to_category(lib_key, fc.find_by_name("哌啶").key)
        self.assertEqual([pop.grid.item(i).text() for i in range(pop.grid.count())], ["吗啉", "哌啶"])
        self.assertTrue(pop.grid.reorder_enabled)
        keys = [pop.grid.item(i).data(fragment_picker._ROLE_KEY) for i in range(pop.grid.count())]
        pop._on_grid_reordered(list(reversed(keys)))
        self.assertEqual([pop.grid.item(i).text() for i in range(pop.grid.count())], ["哌啶", "吗啉"])
        # 模拟网格内部 drop 事件：自定义库允许移动，内置库拒绝
        from PySide6.QtCore import QMimeData, QPointF, Qt
        from PySide6.QtGui import QDropEvent
        md = QMimeData()
        md.setData(fragment_picker._MIME, keys[1].encode("utf-8"))  # 当前第 0 项「哌啶」拖到第 1 项右侧
        r1 = pop.grid.visualItemRect(pop.grid.item(1))
        ev = QDropEvent(QPointF(r1.right() - 1, r1.center().y()),
                        Qt.DropAction.MoveAction, md, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        with patch.object(ev, "source", return_value=pop.grid):
            pop.grid.dropEvent(ev)
        self.assertTrue(ev.isAccepted())
        self.app.processEvents()
        self.assertEqual([pop.grid.item(i).text() for i in range(pop.grid.count())], ["吗啉", "哌啶"])
        self._goto(pop, "饱和杂环")
        self.assertFalse(pop.grid.reorder_enabled)
        ev_builtin = QDropEvent(QPointF(10, 10), Qt.DropAction.MoveAction, md,
                                Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        with patch.object(ev_builtin, "source", return_value=pop.grid):
            pop.grid.dropEvent(ev_builtin)
        self.assertFalse(ev_builtin.isAccepted())

        # 拖动调整库列表顺序后持久化
        order = [pop.nav.item(i).data(fragment_picker._ROLE_KEY) for i in range(pop.nav.count())]
        order.insert(0, order.pop(order.index(lib_key)))
        pop.lib.reorder_categories(order)
        pop.lib.save()
        pop2 = self._pop()
        self.assertEqual(pop2.nav.item(0).text(), "我的配体")

        pop.delete_library(lib_key, confirm=False)
        self.assertNotIn("我的配体", [pop.nav.item(i).text() for i in range(pop.nav.count())])

    def test_custom_fragment_from_selection_and_commit(self):
        provider_struct = _ethane()
        pop = self._pop(selection_provider=lambda: (provider_struct, [0, 2, 3, 4]))
        frag, site = structure_from_selection(provider_struct, [0, 2, 3, 4])
        self.assertEqual(frag.n_atoms, 5)        # CH3 + 封端 H
        self.assertEqual(site, [0, 4])
        key = pop.add_custom_fragment("甲基（选区）", frag, site)
        self.assertTrue(key.startswith("custom:"))
        self.assertEqual(pop.name_lbl.text(), "甲基（选区）")
        self.assertIn(key, pop.lib.favorites_keys())       # 当前库为常用，新片段加入常用
        got = []
        pop.selected.connect(lambda *a: got.append(a))
        pop._commit_current()
        self.assertEqual(got[0][1], key)
        # 持久化后可被新的库实例读取三维模板
        st = FragmentLibrary(self.mem.data["fragment_library"]).structure(key)
        self.assertEqual(st.n_atoms, 5)

    def test_adaptive_columns_and_formula(self):
        grid = fragment_picker._FragmentGrid()
        self.addCleanup(grid.deleteLater)
        grid.resize(560, 300)
        grid.show()
        grid.relayout()
        self.assertGreaterEqual(grid.columns(), 4)
        grid.resize(340, 300)
        grid.relayout()
        self.assertEqual(grid.columns(), 3)
        self.assertEqual(attached_formula(["C", "H", "H", "H", "H"]), "CH₃")
        self.assertEqual(attached_formula(["C"] * 6 + ["H"] * 6, remove_h=False), "C₆H₆")


class FragmentLibraryTests(unittest.TestCase):
    def setUp(self):
        self.mem = _patched_settings(self)

    def test_export_import_roundtrip(self):
        lib = FragmentLibrary()
        k = lib.create_library("配体")
        ck = lib.add_custom("自定义 CH4", _ethane(), [0, None], library=k)
        lib.add_to(k, fc.find_by_name("吡啶").key)
        lib.add_to(FAVORITES, ck)
        payload = lib.export_payload(None)
        self.assertEqual(payload["format"], "orcaview-fragment-library")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.ovfrag.json")
            lib.export_to(path, None)
            other = FragmentLibrary({})
            n = other.import_from(path)
        self.assertGreaterEqual(n, 3)
        labels = [lbl for _k, lbl in other.custom_libraries()]
        self.assertEqual(labels, ["配体"])
        imported = [e for e in other.all_entries() if e.custom]
        self.assertEqual(len(imported), 1)
        self.assertNotEqual(imported[0].key, ck)            # 换发新键，避免冲突
        with self.assertRaises(ValueError):
            other.import_payload({"format": "unknown"})

    def test_delete_custom_removes_references(self):
        lib = FragmentLibrary()
        k = lib.create_library("A")
        ck = lib.add_custom("X", _ethane(), None, library=k)
        lib.add_to(FAVORITES, ck)
        lib.delete_custom(ck)
        self.assertIsNone(lib.entry(ck))
        self.assertNotIn(ck, lib.favorites_keys())
        self.assertEqual(next(c for c in lib.categories() if c.key == k).entries, ())

    def test_two_open_libraries_merge_instead_of_overwrite(self):
        a, b = FragmentLibrary(), FragmentLibrary()
        lib_key = a.create_library("配体")                 # 窗口 A 新建库
        b.add_to(FAVORITES, fc.find_by_name("吗啉").key)    # 窗口 B 收藏（基于旧内存状态）
        fresh = FragmentLibrary()
        self.assertIn(lib_key, [k for k, _ in fresh.custom_libraries()])
        self.assertTrue(fresh.is_favorite(fc.find_by_name("吗啉").key))

    def test_import_validation_and_effective_site_export(self):
        lib = FragmentLibrary()
        with self.assertRaises(ValueError):
            lib.import_payload({"format": "orcaview-fragment-library", "custom": [1, 2]})
        with self.assertRaises(ValueError):
            lib.import_payload({"format": "orcaview-fragment-library",
                                "custom": {"custom:x": {"atoms": [["C", 0, 0]]}}, "libraries": []})
        self.assertEqual(lib.custom_libraries(), [])        # 拒绝时模型保持不变
        ck = lib.add_custom("X", _ethane(), [0, None], library=FAVORITES)
        self.mem.data["fragment_sites"] = {ck: [1, None]}
        self.assertEqual(lib.export_payload(FAVORITES)["custom"][ck]["site"], [1, None])

    def test_selection_keeps_nonbonds_and_rejects_multiple_bond_cut(self):
        st = Structure([Atom("C", 0, 0, 0), Atom("O", 1.21, 0, 0), Atom("H", -0.55, 0.95, 0),
                        Atom("H", -0.55, -0.95, 0)])
        st.add_bond(0, 1, 2)
        with self.assertRaises(ValueError):
            structure_from_selection(st, [0, 2, 3])          # 切断 C=O 双键
        eth = _ethane()
        h = next(nb for nb in eth.neighbors(0) if eth.symbol(nb) == "H")
        eth.remove_bond(0, h)                                 # 用户显式断开 C–H（坐标未变）
        frag, _site = structure_from_selection(eth, list(range(eth.n_atoms)))
        lib = FragmentLibrary()
        key = lib.add_custom("断键片段", frag, None)
        self.assertEqual(lib.structure(key).bond_order(0, h), 0)


class EtaValenceTests(unittest.TestCase):
    def test_eta_links_do_not_count_toward_ring_valence(self):
        from modules.structure_editor.fragment_attach import build_ring_attachment
        from modules.structure_editor.modeling_ops import add_hydrogens_scoped
        from modules.structure_editor.ring_library import get_ready_structure

        fe = Structure([Atom("Fe", 0.0, 0.0, 0.0)])
        placed, ring = build_ring_attachment(get_ready_structure("c1ccccc1"), 0,
                                             base_pos=(0, 0, 0), direction=(0, 0, 1), anchor_symbol="Fe")
        idx = fe.merge(placed, offset=(0, 0, 0), infer_cross_bonds=False)
        for k in ring:
            fe.add_bond(0, idx[k], 1)
        h = next(nb for nb in fe.neighbors(idx[ring[0]]) if fe.symbol(nb) == "H")
        fe.remove_atom(h)
        out, added = add_hydrogens_scoped(fe, [idx[ring[0]]])
        self.assertEqual(added, 1)


class SiteAwarePlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _attach(self, ref, site, base=None, anchor=None, name="片段"):
        vc = _make_stub_vc(base or _ethane())
        vc._active_ring, vc._active_ring_smi, vc._active_ring_site = name, ref, site
        vc._place_mode = "ring"
        if anchor is None:
            anchor = next(nb for nb in vc.struct.neighbors(0) if vc.struct.symbol(nb) == "H")
        vc._place_ring_at(anchor_idx=anchor)
        return vc

    def _new_partner(self, vc, n_old=8):
        new = [i for i in vc.struct.neighbors(0) if i >= n_old - 1]
        self.assertEqual(len(new), 1)
        return new[0]

    def test_methoxy_attaches_through_oxygen_by_default(self):
        e = fc.find_by_name("甲氧基")
        vc = self._attach(e.smiles, e.site)
        j = self._new_partner(vc)
        self.assertEqual(vc.struct.symbol(j), "O")
        d = np.linalg.norm(np.subtract(vc.struct.atoms[0].position, vc.struct.atoms[j].position))
        self.assertAlmostEqual(float(d), vc._ideal_bond_len("C", "O"), places=3)

    def test_custom_site_changes_bonding_atom(self):
        vc = self._attach("OC", [1, None])
        self.assertEqual(vc.struct.symbol(self._new_partner(vc)), "C")

    def test_eta6_benzene_on_iron(self):
        fe = Structure([Atom("Fe", 0.0, 0.0, 0.0)])
        vc = self._attach("c1ccccc1", ["ring", 0], base=fe, anchor=0, name="苯（η⁶）")
        self.assertEqual(vc.struct.n_atoms, 13)
        # 不向环上所有原子强行添加多余共价单键
        self.assertEqual(vc.struct.neighbors(0), [])
        ring_c = [i for i in range(1, vc.struct.n_atoms) if vc.struct.symbol(i) == "C"]
        self.assertEqual(len(ring_c), 6)
        cen = np.mean([vc.struct.atoms[i].position for i in ring_c], axis=0)
        self.assertAlmostEqual(float(np.linalg.norm(cen)), 1.614, delta=0.06)

    def test_eta6_pyridine_on_carbon_uses_vdw_distance_and_no_ring_bonds(self):
        vc = self._attach("n1ccccc1", ["ring", 0], base=_ethane(), anchor=0, name="吡啶（η⁶）")
        # 锚点碳与吡啶环所有原子均不应成键
        ring_heavy = [i for i in range(8, vc.struct.n_atoms) if vc.struct.symbol(i) != "H"]
        self.assertEqual(len(ring_heavy), 6)
        for k in ring_heavy:
            self.assertEqual(vc.struct.bond_order(0, k), 0)
        cen = np.mean([vc.struct.atoms[i].position for i in ring_heavy], axis=0)
        dist_cen = float(np.linalg.norm(cen - np.asarray(vc.struct.atoms[0].position)))
        self.assertAlmostEqual(dist_cen, 3.40, delta=0.05)
        # 即使清除键覆盖（模拟导出 .xyz 后重开），距离也远大于共价判据，绝不会误判成键
        vc.struct.clear_bond_overrides()
        for k in ring_heavy:
            self.assertEqual(vc.struct.bond_order(0, k), 0)

    def test_custom_fragment_reference_is_placed(self):
        mem = _patched_settings(self)
        lib = FragmentLibrary()
        frag, site = structure_from_selection(_ethane(), [0, 2, 3, 4])
        key = lib.add_custom("甲基", frag, site)
        lib.save()
        with patch.object(fragment_library, "settings", mem):
            vc = self._attach(key, site, name="甲基")
        j = self._new_partner(vc)
        self.assertEqual(vc.struct.symbol(j), "C")


if __name__ == "__main__":
    unittest.main()
