"""片段库目录一致性：命名、分类、零 RDKit 三维模板与默认连接位点。"""
from __future__ import annotations

import builtins
import unittest
from unittest.mock import patch

from . import fragment_catalog as fc
from . import ring_library
from .smiles_3d import _parse_smiles_native


def _block_rdkit():
    real = builtins.__import__

    def guarded(name, *args, **kwargs):
        if name == "rdkit" or name.startswith("rdkit."):
            raise ImportError("rdkit blocked for test")
        return real(name, *args, **kwargs)

    return patch.object(builtins, "__import__", side_effect=guarded)


class FragmentCatalogTests(unittest.TestCase):
    def test_categories_are_ordered_and_named(self):
        cats = fc.categories()
        self.assertEqual(cats[0].label, "常用")
        labels = [c.label for c in cats]
        self.assertEqual(len(labels), len(set(labels)))
        for cat in cats:
            self.assertTrue(cat.entries, cat.label)
            names = [e.name for e in cat.entries]
            self.assertEqual(len(names), len(set(names)), cat.label)

    def test_same_name_means_same_template_and_site(self):
        by_name: dict[str, str] = {}
        for entry in (e for c in fc.categories() for e in c.entries):
            self.assertEqual(by_name.setdefault(entry.name, entry.key), entry.key, entry.name)

    def test_every_template_is_baked_and_site_is_substitutable(self):
        ring_library._STRUCTURE_CACHE.clear()
        with _block_rdkit():
            for entry in fc.all_entries():
                with self.subTest(entry=entry.name):
                    st = ring_library.get_ready_structure(entry.smiles)
                    self.assertIsNotNone(st, entry.smiles)
                    atoms, _bonds = _parse_smiles_native(entry.smiles.replace("@", ""))
                    expect = [a["symbol"].capitalize() if len(a["symbol"]) == 1 else a["symbol"] for a in atoms]
                    heavy = [a.symbol for a in st.atoms if a.symbol != "H"]
                    self.assertEqual(heavy, expect)
                    # 重原子在前、顺序与 SMILES 一致，默认位点须为带氢的重原子
                    self.assertTrue(all(a.symbol != "H" for a in st.atoms[:len(heavy)]))
                    if isinstance(entry.site, tuple):
                        from .fragment_attach import planar_rings
                        self.assertEqual(entry.site[0], "ring")
                        self.assertLess(entry.site[1], len(planar_rings(st)), f"{entry.name} 缺少平面环")
                        continue
                    self.assertLess(entry.site, len(heavy))
                    self.assertTrue(any(st.symbol(nb) == "H" for nb in st.neighbors(entry.site)),
                                    f"{entry.name} 默认位点无可取代的氢")

    def test_search_matches_chinese_english_and_smiles(self):
        benz = fc.find_by_name("苯")
        self.assertTrue(fc.matches(benz, "苯"))
        self.assertTrue(fc.matches(benz, "BENZ"))
        self.assertTrue(fc.matches(benz, "c1cc"))
        self.assertFalse(fc.matches(benz, "噻吩"))
        self.assertEqual(fc.find_entry(benz.key), benz)


if __name__ == "__main__":
    unittest.main()
