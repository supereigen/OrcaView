# -*- coding: utf-8 -*-
"""molecule_info 单元测试：化学式/分子量、冗余内坐标与键长编辑。"""
from __future__ import annotations

import unittest

import numpy as np

from . import bond_length, build_redundant_internals, molecule_summary, set_bond_length


class MoleculeInfoTests(unittest.TestCase):
    def test_redundant_internals_and_edit(self):
        syms = ["O", "H", "H"]
        coords = np.array([[0.0, 0.0, 0.0], [0.96, 0.0, 0.0], [-0.24, 0.93, 0.0]])
        ric = build_redundant_internals(syms, coords)
        self.assertEqual(len(ric["bonds"]), 2)
        self.assertEqual(len(ric["angles"]), 1)
        new_c = set_bond_length(coords, 0, 1, 1.20)
        self.assertAlmostEqual(bond_length(new_c, 0, 1), 1.20, places=5)

    def test_overview_fields_and_computed_bonds_have_separate_views(self):
        from PySide6.QtWidgets import QApplication, QTableWidget
        from . import MoleculeInfoWidget, StructureOverview
        app = QApplication.instance() or QApplication([])
        doc = {"geometry": [{"symbol": "H", "x": 0.0, "y": 0, "z": 0},
                            {"symbol": "H", "x": 0.74, "y": 0, "z": 0}],
               "charge": 0, "multiplicity": 1, "final_energy": -1.175432,
               "bond_orders": [{"i": 0, "j": 1, "order": 0.997}]}
        overview = StructureOverview(doc)
        self.assertEqual(overview.values["电子总数"].text(), "2")
        self.assertEqual(overview.values["总能量"].text(), "-1.175432 Eh")
        self.assertFalse(overview.findChildren(QTableWidget))
        overview.set_document(dict(doc, charge=None))
        self.assertEqual(overview.values["电子总数"].text(), "未指定")
        bonds = MoleculeInfoWidget(doc, section="bonds")
        self.assertEqual(bonds.tbl_bo.item(0, 3).text(), "0.997")
        self.assertEqual(bonds.tbl_ric.rowCount(), 0)
        overview.close()
        bonds.close()

    def test_summary(self):
        doc = {"geometry": [{"symbol": "O", "x": 0, "y": 0, "z": 0},
                            {"symbol": "H", "x": 0.96, "y": 0, "z": 0},
                            {"symbol": "H", "x": -0.24, "y": 0.93, "z": 0}],
               "final_energy": -76.4}
        s = molecule_summary(doc)
        self.assertEqual(s["formula"], "H2O")
        self.assertAlmostEqual(s["molecular_weight"], 18.015, places=2)


if __name__ == "__main__":
    unittest.main()
