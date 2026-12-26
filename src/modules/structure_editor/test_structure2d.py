"""二维分子导入与三维构型的无界面测试。"""
from collections import Counter
from itertools import combinations
import math
import struct
import unittest
from unittest.mock import patch

import numpy as np

from . import forcefield
from .model import Structure
from .structure2d import (
    Atom2D,
    Bond2D,
    Mol2D,
    import_2d,
    mol2d_to_structure,
    parse_any,
    parse_cdx,
    parse_cdxml,
    parse_mdlct,
    parse_molfile,
)


def _molfile(title, atoms, bonds, properties=()):
    lines = [title, "  ORCA View     2D", "", f"{len(atoms):3}{len(bonds):3}  0  0  0  0  0  0  0  0999 V2000"]
    for symbol, x, y, *options in atoms:
        mass, charge, valence = (options + [0, 0, 0])[:3]
        lines.append(f"{x:10.4f}{y:10.4f}{0:10.4f} {symbol:<3}{mass:2}{charge:3}  0  0  0{valence:3}")
    lines.extend("".join(f"{value:3}" for value in bond) for bond in bonds)
    return "\n".join([*lines, *properties, "M  END", ""])


_ETHANOL = _molfile("乙醇", [("C", 0, 0), ("C", 1, 0), ("O", 1.5, 0.866)], [(1, 2, 1, 0), (2, 3, 1, 0)])
_V3000 = """V3000
  ORCA View     2D

  0  0  0  0  0  0  0  0  0  0999 V3000
M  V30 BEGIN CTAB
M  V30 COUNTS 3 2 0 0 0
M  V30 BEGIN ATOM
M  V30 10 C 0 0 0 0 HCOUNT=3
M  V30 20 C 1 0 0 0 HCOUNT=2 MASS=-
M  V30 13
M  V30 70 O 1.5 0.866 0 0 CHG=-1 HCOUNT=-1
M  V30 END ATOM
M  V30 BEGIN BOND
M  V30 40 1 10 20 CFG=1
M  V30 90 1 20 70 -
M  V30 CFG=3
M  V30 END BOND
M  V30 END CTAB
M  END
"""


def _ring_atoms(symbols):
    return [(symbol, math.cos(i * math.tau / 6), math.sin(i * math.tau / 6))
            for i, symbol in enumerate(symbols)]


def _anisole_cdxml():
    atoms = "".join(f'<n id="{i}" p="{x} {y}"/>'
                    for i, (_, x, y) in enumerate(_ring_atoms("CCCCCC"), 1))
    bonds = "".join(f'<b B="{i}" E="{i % 6 + 1}" Order="{1 + i % 2}"/>' for i in range(1, 7))
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE CDXML SYSTEM "http://www.cambridgesoft.com/xml/cdxml.dtd">
<CDXML Name="anisole"><page><group><fragment>{atoms}{bonds}
  <n id="7" p="2 0" NodeType="Nickname"><t><s>OMe</s></t><fragment>
    <n id="11" NodeType="ExternalConnectionPoint"/>
    <n id="12" p="8 3" Element="8" NumHydrogens="0"/>
    <n id="13" p="9 3" NumHydrogens="3"/>
    <b B="11" E="12"/><b B="12" E="13"/>
  </fragment></n><b B="1" E="7"/>
</fragment></group><t><s>说明文本</s></t></page></CDXML>'''


def _cdx_property(tag, fmt, *values, extended=False):
    data = struct.pack(fmt, *values)
    header = struct.pack("<HHI", tag, 0xFFFF, len(data)) if extended else struct.pack("<HH", tag, len(data))
    return header + data


def _cdx_object(tag, id_, *contents):
    return struct.pack("<HI", tag, id_) + b"".join(contents) + b"\0\0"


def _cdx_document(*items):
    fragment = _cdx_object(0x8003, 100, *items)
    page = _cdx_object(0x8001, 101, fragment)
    return b"VjCD0100\x04\x03\x02\x01" + bytes(16) + _cdx_object(0x8000, 0, page)


def _cdx_atom(id_, x, y, z=6, *properties):
    return _cdx_object(0x8004, id_,
                       _cdx_property(0x0200, "<ii", round(y * 65536), round(x * 65536)),
                       _cdx_property(0x0402, "<h", z), *properties)


def _cdx_bond(id_, begin, end, order=1, display=0):
    return _cdx_object(0x8005, id_, _cdx_property(0x0600, "<H", order),
                       _cdx_property(0x0601, "<h", display), _cdx_property(0x0604, "<I", begin),
                       _cdx_property(0x0605, "<I", end))


def _ethanol_cdx():
    ignored = _cdx_object(0x8FFF, 500, _cdx_object(0x8006, 501, _cdx_property(0x0700, "<5s", b"Noise", extended=True)))
    return _cdx_document(_cdx_atom(10, 0, 0), ignored, _cdx_atom(20, 1, 0),
                         _cdx_atom(30, 1.5, 0.875, 8, _cdx_property(0x042B, "<H", 1)),
                         _cdx_bond(40, 10, 20), _cdx_bond(50, 20, 30))


def _volume(structure, indices=(1, 2, 3, 4)):
    points = np.array([structure.atoms[i].position for i in indices])
    return float(np.linalg.det(points[:3] - points[3]))


def _halomethane(stereo, source="molfile"):
    atoms = [Atom2D("C", 0, 0), Atom2D("F", 1, 0),
             Atom2D("Cl", -0.5, 0.866), Atom2D("Br", -0.5, -0.866)]
    if source in {"cdxml", "cdx"}:
        for atom in atoms:
            atom.y *= -1
    return Mol2D(atoms, [Bond2D(0, 1, 1, stereo), Bond2D(0, 2, 1), Bond2D(0, 3, 1)], source)


def _shared_wedge_ether(left, right, *, explicit_h=False):
    atoms = [("C", -1, 0), ("C", 1, 0), ("O", 0, 0),
             ("F", -1.5, 0.866), ("Cl", -1.5, -0.866),
             ("F", 1.5, 0.866), ("Cl", 1.5, -0.866)]
    bonds = [(1, 3, 1, left), (2, 3, 1, right), (1, 4, 1, 0),
             (1, 5, 1, 0), (2, 6, 1, 0), (2, 7, 1, 0)]
    if explicit_h:
        atoms.extend((("H", -2, 0), ("H", 2, 0)))
        bonds.extend(((1, 8, 1, 0), (2, 9, 1, 0)))
    return _molfile("chiral ether", atoms, bonds)


class Structure2DTests(unittest.TestCase):
    def test_coordinate_save_preserves_parameters_and_trajectory(self):
        import tempfile
        from pathlib import Path
        from .model import Atom
        from .io import save_structure
        struct = Structure([Atom("H", 0., 0., 0.), Atom("H", 0.74, 0., 0.)])
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp, "a.inp")
            head = b"! HF STO-3G\r\n%pal nprocs 4 end\r\n%scf MaxIter 314 end\r\n"
            p.write_bytes(head+b"* xyz 0 1\r\nH 0 0 0\r\nH 1.4 0 0\r\n*\r\n")
            save_structure(struct,p,p)
            self.assertTrue(p.read_bytes().startswith(head))
            self.assertIn("0.740",p.read_text())
            x = p.with_suffix(".xyz")
            last = "2\nsecond\nH 0 0 0\nH 1.4 0 0\n"
            x.write_text(last.replace("second","first")+last)
            save_structure(struct,x,x,frame_index=0)
            self.assertTrue(x.read_text().endswith(last))
            old = x.read_bytes()
            with patch("file_output.publish", side_effect=PermissionError("locked")):
                with self.assertRaises(OSError):
                    save_structure(struct,x,x,frame_index=1)
            self.assertEqual(x.read_bytes(),old)

    def test_cached_neighbors_change_with_topology_or_coordinates(self):
        from .model import Atom
        s = Structure([Atom("C", i*1.54, 0., 0.) for i in range(48)])
        with patch.object(s, "bonds", wraps=s.bonds) as build:
            self.assertEqual(len(s.branch_excluding(1,{0})),47)
            self.assertEqual(build.call_count,1)
        s.atoms[3].x += 1000
        self.assertNotIn(3, s.neighbors(2))
        s.add_bond(2,3)
        self.assertIn(3, s.neighbors(2))

    def assert_formula(self, structure, formula):
        self.assertEqual(Counter(a.symbol for a in structure.atoms), formula)

    def assert_geometry(self, structure):
        np.testing.assert_allclose(structure.center(), (0, 0, 0), atol=1e-10)
        for i, j in combinations(range(structure.n_atoms), 2):
            self.assertGreaterEqual(structure.distance(i, j), 0.7)
        for bond in structure.bonds():
            if {structure.symbol(bond.i), structure.symbol(bond.j)} == {"C", "H"}:
                self.assertTrue(0.95 <= bond.length <= 1.20, bond)
            if bond.order == 15 and structure.symbol(bond.i) == structure.symbol(bond.j) == "C":
                self.assertTrue(1.33 <= bond.length <= 1.45, bond)

    def test_v2000_ethanol_and_geometry(self):
        structure, mol = import_2d(_ETHANOL, filename="ethanol.mol")
        self.assertEqual((mol.title, mol.source_format), ("乙醇", "molfile"))
        self.assertEqual(mol.bonds, [Bond2D(0, 1, 1), Bond2D(1, 2, 1)])
        self.assert_formula(structure, {"C": 2, "H": 6, "O": 1})
        bonds = {(b.i, b.j, b.order) for b in structure.bonds()}
        self.assertEqual(bonds, {(0, 1, 1), (1, 2, 1), (0, 3, 1), (0, 4, 1), (0, 5, 1),
                                 (1, 6, 1), (1, 7, 1), (2, 8, 1)})
        self.assert_geometry(structure)

    def test_v2000_benzene(self):
        text = _molfile("benzene", _ring_atoms("CCCCCC"), [(i, i % 6 + 1, 4, 0) for i in range(1, 7)])
        mol = parse_molfile(text)
        self.assertEqual([bond.order for bond in mol.bonds], [15] * 6)
        structure = mol2d_to_structure(mol)
        self.assert_formula(structure, {"C": 6, "H": 6})
        self.assertEqual(sum(b.order == 15 for b in structure.bonds()), 6)
        self.assert_geometry(structure)

    def test_aromatic_nitrogen_and_charged_valences(self):
        text = _molfile("pyridine", _ring_atoms("NCCCCC"), [(i, i % 6 + 1, 4, 0) for i in range(1, 7)])
        self.assert_formula(mol2d_to_structure(parse_molfile(text)), {"C": 5, "H": 5, "N": 1})
        mol = Mol2D([Atom2D("N", -2, 0, charge=1), Atom2D("B", 2, 0, charge=-1),
                     Atom2D("C", 6, 0, charge=-1), Atom2D("Na", 10, 0, charge=1)], [])
        with patch.object(forcefield, "optimize", side_effect=lambda structure, **_: structure):
            structure = mol2d_to_structure(mol)
        self.assert_formula(structure, {"C": 1, "B": 1, "N": 1, "Na": 1, "H": 11})
        for i, expected in enumerate((4, 4, 3, 0)):
            self.assertEqual(sum(i in (b.i, b.j) for b in structure.bonds()), expected)

    def test_flat_saturated_ring_gets_deterministic_nonplanar_seed(self):
        text = _molfile("cyclohexane", _ring_atoms("CCCCCC"), [(i, i % 6 + 1, 1, 0) for i in range(1, 7)])
        mol = parse_molfile(text)
        with patch.object(forcefield, "optimize", side_effect=lambda structure, **_: structure):
            result = mol2d_to_structure(mol)
            repeated = mol2d_to_structure(mol)
        self.assertEqual(result.to_xyz(), repeated.to_xyz())
        z = np.array([atom.z for atom in result.atoms[:6]])
        self.assertTrue(np.all(np.diff(z)[::2] < -0.15))
        self.assertTrue(np.all(np.diff(z)[1::2] > 0.15))
        self.assert_geometry(mol2d_to_structure(mol))

    def test_v2000_charge_override_and_isotopes(self):
        text = _molfile("acetate", [("C", 0, 0, 1, 3), ("C", 1, 0), ("O", 1.5, 0.866), ("O", 1.5, -0.866)],
                        [(1, 2, 1, 0), (2, 3, 2, 0), (2, 4, 1, 0)], ["M  CHG  1   4  -1", "M  ISO  1   1  14"])
        mol = parse_molfile(text)
        self.assertEqual([atom.charge for atom in mol.atoms], [0, 0, 0, -1])
        self.assertEqual(mol.atoms[0].isotope, 14)
        structure = mol2d_to_structure(mol)
        self.assert_formula(structure, {"C": 2, "O": 2, "H": 3})
        self.assertEqual(structure.net_charge, -1)
        self.assertEqual(structure.copy().net_charge, -1)
        split_fields = ("isotopes\n\n\n3 2 V2000\n0 0 0 C 1 4\n1 0 0 D\n0 1 0 T\n"
                        "1 2 8 1\n1 3 1 4\nM  END")
        mol = parse_molfile(split_fields)
        self.assertEqual([(a.symbol, a.isotope, a.charge) for a in mol.atoms], [("C", 13, 0), ("H", 2, 0), ("H", 3, 0)])
        self.assertEqual(mol.bonds, [Bond2D(0, 1, 1, 1), Bond2D(0, 2, 1, 0)])

    def test_v3000_continuations_sparse_ids_and_attributes(self):
        mol = parse_molfile(_V3000)
        self.assertEqual(mol.source_format, "molfile-v3000")
        self.assertEqual([a.explicit_h for a in mol.atoms], [3, 2, 0])
        self.assertEqual(mol.atoms[1].isotope, 13)
        self.assertEqual(mol.atoms[2].charge, -1)
        self.assertEqual(mol.bonds, [Bond2D(0, 1, 1, 1), Bond2D(1, 2, 1, -1)])
        self.assert_formula(mol2d_to_structure(mol), {"C": 2, "H": 5, "O": 1})

    def test_v2000_explicit_valence(self):
        for field, valence, formula in ((0, None, {"O": 1, "H": 2}),
                                        (1, 1, {"O": 1, "H": 1}),
                                        (15, 0, {"O": 1})):
            with self.subTest(field=field):
                text = _molfile("oxygen", [("O", 0, 0, 0, 0, field)], [])
                structure, mol = import_2d(text)
                self.assertEqual(mol.atoms[0].valence, valence)
                self.assert_formula(structure, formula)

    def test_v3000_explicit_valence(self):
        for field, valence, hcount in ((0, None, 3), (2, 2, 1), (1, 1, 0), (-1, 0, 0)):
            with self.subTest(field=field):
                text = f"""explicit valence
  ORCA View     2D

  0  0  0  0  0  0  0  0  0  0999 V3000
M  V30 BEGIN CTAB
M  V30 COUNTS 3 1 0 0 0
M  V30 BEGIN ATOM
M  V30 1 F 0 0 0 0
M  V30 2 C 1 0 0 0 VAL={field}
M  V30 3 O 5 0 0 0 VAL=-1
M  V30 END ATOM
M  V30 BEGIN BOND
M  V30 1 1 1 2
M  V30 END BOND
M  V30 END CTAB
M  END
"""
                structure, mol = import_2d(text)
                self.assertEqual([a.valence for a in mol.atoms], [None, valence, 0])
                self.assertEqual(structure.n_atoms, 3 + hcount)
                self.assertEqual(structure.neighbors(2), [])

    def test_sdf_first_record_and_mdlct(self):
        sdf = _ETHANOL + ">  <Name>\nEthanol\n\n$$$$\n" + _V3000 + "$$$$\n"
        self.assertEqual(parse_any(sdf.encode(), filename="example.SDF"), parse_molfile(_ETHANOL))
        lines = _ETHANOL.encode().splitlines()
        clipboard = b"".join(bytes([len(line)]) + line for line in lines)
        expected = parse_molfile(_ETHANOL)
        expected.source_format = "mdlct"
        self.assertEqual(parse_mdlct(clipboard), expected)
        self.assertEqual(parse_any(clipboard), expected)
        self.assertEqual(parse_any(clipboard, filename="clipboard.mol"), expected)

    def test_cdxml_anisole_abbreviation(self):
        mol = parse_any(_anisole_cdxml().encode("utf-16"))
        self.assertEqual((mol.source_format, mol.title), ("cdxml", "anisole"))
        self.assertEqual(len(mol.atoms), 8)
        self.assertEqual(mol.atoms[6], Atom2D("O", 2, 0, explicit_h=0))
        self.assertIn(Bond2D(0, 6, 1), mol.bonds)
        self.assertIn(Bond2D(6, 7, 1), mol.bonds)
        structure = mol2d_to_structure(mol)
        self.assert_formula(structure, {"C": 7, "H": 8, "O": 1})
        self.assertEqual(structure.n_atoms, 16)
        self.assert_geometry(structure)

    def test_cdxml_multiple_fragments_and_attachment_order(self):
        mol = parse_cdxml('''<CDXML><page><fragment>
          <n id="1" p="-1 0"/><n id="2" p="2 0" Element="8"/>
          <n id="3" p="0 0" NodeType="Fragment" BondOrdering="6 5">
            <fragment ConnectionOrder="13 14">
              <n id="11" p="0 0" Element="7"/><n id="12" p="1 0"/>
              <n id="14" NodeType="ExternalConnectionPoint"/><n id="13" NodeType="ExternalConnectionPoint"/>
              <b B="13" E="11"/><b B="14" E="12"/><b B="11" E="12"/>
            </fragment>
          </n><b id="5" B="3" E="2"/><b id="6" B="1" E="3"/>
        </fragment><fragment><n id="21" p="9 2" Element="8"><t><s>OH</s></t></n>
          <n id="22" NodeType="Anonymous"/><b B="21" E="22"/>
        </fragment></page></CDXML>''')
        self.assertEqual([a.symbol for a in mol.atoms], ["C", "O", "N", "C", "O"])
        self.assertEqual(mol.atoms[4].explicit_h, 1)
        self.assertEqual(mol.bonds, [Bond2D(2, 3, 1), Bond2D(3, 1, 1), Bond2D(0, 2, 1)])

    def test_cdxml_wedge_displays(self):
        for display, expected in (("WedgeBegin", Bond2D(0, 1, 1, 1)), ("WedgeEnd", Bond2D(1, 0, 1, 1)),
                                  ("WedgedHashBegin", Bond2D(0, 1, 1, -1)), ("WedgedHashEnd", Bond2D(1, 0, 1, -1)),
                                  ("Hash", Bond2D(0, 1, 1, 0))):
            with self.subTest(display=display):
                mol = parse_cdxml(f'''<CDXML><page><fragment><n id="5" p="2 3"/>
                   <n id="6" p="3 2" Element="9"/><b B="5" E="6" Display="{display}"/>
                   </fragment></page></CDXML>''')
                self.assertEqual(mol.bonds, [expected])
                with patch.object(forcefield, "optimize", side_effect=lambda structure, **_: structure):
                    structure = mol2d_to_structure(mol)
                self.assertGreater(structure.atoms[1].y, structure.atoms[0].y)
                if expected.stereo:
                    dz = structure.atoms[expected.j].z - structure.atoms[expected.i].z
                    self.assertGreater(dz * expected.stereo, 0)

    def test_cdx_ethanol_and_binary_properties(self):
        mol = parse_any(_ethanol_cdx())
        self.assertEqual(mol.source_format, "cdx")
        self.assertEqual(mol.atoms[-1], Atom2D("O", 1.5, 0.875, explicit_h=1))
        self.assertEqual(mol.bonds, [Bond2D(0, 1, 1), Bond2D(1, 2, 1)])
        structure = mol2d_to_structure(mol)
        self.assert_formula(structure, {"C": 2, "H": 6, "O": 1})
        self.assert_geometry(structure)
        data = _cdx_document(_cdx_atom(1, 0, 0, 6, _cdx_property(0x0420, "<h", 13)),
                             _cdx_atom(2, 1, 2, 7, _cdx_property(0x0421, "<i", -1)),
                             _cdx_atom(3, 2, 0, 8, _cdx_property(0x0421, "<b", -1)),
                             _cdx_bond(5, 1, 2, order=0x0080), _cdx_bond(6, 1, 3, display=7))
        mol = parse_cdx(data + b"\0\0")
        self.assertEqual([a.charge for a in mol.atoms], [0, -1, -1])
        self.assertEqual(mol.atoms[0].isotope, 13)
        self.assertEqual(mol.bonds, [Bond2D(0, 1, 15), Bond2D(2, 0, 1, 1)])

    def test_cdx_abbreviation(self):
        inner = _cdx_object(0x8003, 9, _cdx_atom(10, 5, 1, 8), _cdx_atom(11, 6, 1),
                            _cdx_object(0x8004, 12, _cdx_property(0x0400, "<h", 12)),
                            _cdx_bond(13, 10, 11), _cdx_bond(14, 12, 10))
        data = _cdx_document(_cdx_atom(1, 0, 0), _cdx_atom(2, 1, 0, 6, _cdx_property(0x0400, "<h", 4), inner),
                             _cdx_bond(3, 1, 2, display=3))
        mol = parse_cdx(data)
        self.assertEqual([(a.symbol, a.x, a.y) for a in mol.atoms], [("C", 0, 0), ("O", 1, 0), ("C", 2, 0)])
        self.assertEqual(mol.bonds, [Bond2D(1, 2, 1), Bond2D(0, 1, 1, -1)])

    def test_smiles_detection_and_import(self):
        self.assertEqual(parse_any("c1ccccc1O"), "c1ccccc1O")
        self.assertEqual(parse_any(b"CCO ethanol\nC methane", filename="series.smi"), "CCO")
        self.assertEqual(parse_any("F[C@H](Cl)Br"), "F[C@H](Cl)Br")
        structure, mol = import_2d("C")
        self.assertIsNone(mol)
        self.assert_formula(structure, {"C": 1, "H": 4})

    def test_topology_does_not_gain_bonds_during_relaxation(self):
        mol = Mol2D([Atom2D("Cl", 0, 0, explicit_h=0), Atom2D("Cl", 3, 0, explicit_h=0)], [])

        def move_close(structure, **_):
            self.assertEqual(structure.bonds(), [])
            result = structure.copy()
            result.atoms[1].x = result.atoms[0].x + 1.9
            self.assertEqual(len(result.bonds()), 1)
            return result

        with patch.object(forcefield, "optimize", side_effect=move_close):
            result = mol2d_to_structure(mol)
        self.assertAlmostEqual(result.distance(0, 1), 1.9)
        self.assertEqual(result.bonds(), [])

    def test_malformed_inputs(self):
        nested = _cdx_object(0x8006, 1000)
        for id_ in range(65):
            nested = _cdx_object(0x8FFF, id_, nested)
        bad_property = _cdx_object(0x8004, 42, struct.pack("<HHB", 0x0200, 1, 0))
        for parser, content in ((parse_any, "invalid payload"), (parse_molfile, _ETHANOL[:-50]),
                                (parse_mdlct, b"\x10small"), (parse_cdxml, "<CDXML><page>"),
                                (parse_cdx, _ethanol_cdx()[:-3]), (parse_cdx, _cdx_document(nested)),
                                (parse_cdx, b"VjCD0100" + bytes(4) + _ethanol_cdx()[12:]),
                                (parse_cdx, _cdx_document(bad_property))):
            with self.subTest(parser=parser.__name__), self.assertRaisesRegex(ValueError, "无法"):
                parser(content)
        with self.assertRaisesRegex(ValueError, "查询原子"):
            parse_molfile(_molfile("query", [("R#", 0, 0)], []))
        with self.assertRaisesRegex(ValueError, "未定义的通用基团"):
            parse_cdxml('<CDXML><page><fragment><n id="1" NodeType="GenericNickname"/></fragment></page></CDXML>')

    def test_chirality_sign_survives_real_relaxation_and_y_mirror(self):
        signs = {}
        for source in ("molfile", "cdxml", "cdx"):
            for stereo in (1, -1):
                with self.subTest(source=source, stereo=stereo):
                    initial = []
                    optimize = forcefield.optimize

                    def capture(structure, **kwargs):
                        initial.append(_volume(structure))
                        return optimize(structure, **kwargs)

                    with patch.object(forcefield, "optimize", side_effect=capture) as relaxed:
                        result = mol2d_to_structure(_halomethane(stereo, source))
                    relaxed.assert_called_once()
                    self.assertGreater(abs(initial[0]), 0.1)
                    self.assertGreater(initial[0] * _volume(result), 0)
                    self.assertGreater(stereo * (result.atoms[1].z - result.atoms[0].z), 0)
                    signs[source, stereo] = math.copysign(1, _volume(result))
                    self.assert_geometry(result)
        self.assertEqual(signs["molfile", 1], -signs["molfile", -1])
        for source in ("cdxml", "cdx"):
            self.assertEqual(signs[source, 1], signs["molfile", 1])
            self.assertEqual(signs[source, -1], signs["molfile", -1])

    def test_optimizer_inversion_is_rejected(self):
        initial = []

        def invert(structure: Structure, **_):
            initial.append(_volume(structure))
            inverted = structure.copy()
            for atom in inverted.atoms:
                atom.z *= -1
            return inverted

        with patch.object(forcefield, "optimize", side_effect=invert):
            result = mol2d_to_structure(_halomethane(1))
        self.assertAlmostEqual(_volume(result), initial[0])

    def test_opposite_wedges_with_shared_endpoint(self):
        ligands = ((2, 3, 4, 7), (2, 5, 6, 8))
        for explicit_h in (False, True):
            with self.subTest(explicit_h=explicit_h):
                first, _ = import_2d(_shared_wedge_ether(1, 6, explicit_h=explicit_h))
                reversed_, _ = import_2d(_shared_wedge_ether(6, 1, explicit_h=explicit_h))
                self.assertNotEqual(first.to_xyz(), reversed_.to_xyz())
                for indices in ligands:
                    first_volume, reversed_volume = _volume(first, indices), _volume(reversed_, indices)
                    self.assertGreater(abs(first_volume), 0.1)
                    self.assertGreater(abs(reversed_volume), 0.1)
                    self.assertLess(first_volume * reversed_volume, 0)

    def test_optimizer_inversion_is_rejected_at_either_shared_wedge_center(self):
        mol = parse_molfile(_shared_wedge_ether(1, 6))
        for i, j in ((3, 4), (5, 6)):
            with self.subTest(ligands=(i, j)):
                original = []

                def invert(structure: Structure, **_):
                    original.append(structure.copy())
                    inverted = structure.copy()
                    a, b = inverted.atoms[i], inverted.atoms[j]
                    a.x, a.y, a.z, b.x, b.y, b.z = *b.position, *a.position
                    return inverted

                with patch.object(forcefield, "optimize", side_effect=invert):
                    result = mol2d_to_structure(mol)
                seed = original[0]
                seed.translate(*(-value for value in seed.center()))
                self.assertEqual(result.to_xyz(), seed.to_xyz())

    def test_wedge_with_collinear_plain_bond_endpoints(self):
        def invert(structure: Structure, **_):
            result = structure.copy()
            for atom in result.atoms:
                atom.z *= -1
            return result

        volumes = []
        for stereo in (1, 6):
            atoms = [("C", 0, 0), ("C", 1, 0), ("C", 1, 1), ("C", 1, -1),
                     ("H", -1, 0), ("C", 2, 1), ("O", 2, -1)]
            bonds = [(1, 2, 1, 0), (1, 3, 1, 0), (1, 4, 1, 0), (1, 5, 1, stereo),
                     (3, 6, 1, 0), (6, 2, 1, 0), (2, 7, 1, 0), (7, 4, 1, 0)]
            mol = parse_molfile(_molfile("fused bicyclic structure", atoms, bonds))
            with patch.object(forcefield, "optimize", side_effect=lambda structure, **_: structure):
                seed = mol2d_to_structure(mol)
            with patch.object(forcefield, "optimize", side_effect=invert):
                result = mol2d_to_structure(mol)
            self.assertEqual(result.to_xyz(), seed.to_xyz())
            volumes.append(_volume(result))
        self.assertLess(volumes[0] * volumes[1], -0.01)

    def test_native_cdx_does_not_request_delayed_clipboard_formats(self):
        from unittest.mock import Mock
        from .structure2d import read_clipboard_structure
        clip = Mock()
        mime = clip.mimeData.return_value
        native = 'application/x-qt-windows-mime;value="ChemDraw Interchange Format"'
        mime.formats.return_value = [native, "MDLCT", "text/plain"]
        mime.data.return_value = _ethanol_cdx()
        self.assertEqual(read_clipboard_structure(clip), ("cdx", _ethanol_cdx()))
        mime.data.assert_called_once_with(native)
        mime.text.assert_not_called()

    def test_clipboard_conversion_keeps_explicit_bonds_charge_and_xyz(self):
        from .structure2d import structure_from_clipboard_payload as convert

        fragment = convert("cdxml", _anisole_cdxml().encode())
        self.assert_formula(fragment, {"C": 7, "H": 8, "O": 1})
        self.assertEqual(sum(order == 2 for _, _, order in fragment.bond_overrides()), 3)
        self.assertEqual(convert("mol2d", _V3000).net_charge, -1)
        self.assertEqual(convert("smiles", "C=C").bond_order(0, 1), 2)
        xyz = convert("xyz", "2\nCO\nC 0 0 0\nO 0.1 0.2 1.2\n")
        self.assertEqual(xyz.n_atoms, 2)
        self.assertEqual(xyz.atoms[1].position, (.1, .2, 1.2))
        self.assertFalse(xyz.bond_overrides())

    def test_clipboard_payload_detection_and_prose_rejection(self):
        from modules.structure_editor.structure2d import (
            detect_3d_molfile, parse_clipboard_payloads,
        )

        mol_2d = _molfile("2d", [("C", 0.0, 0.0), ("O", 1.5, 0.0)], [(1, 2, 1, 0)])
        mol_3d = (
            "3d\n  Test    3D\n\n  2  1  0  0  0  0  0  0  0  0999 V2000\n"
            "    0.0000    0.0000    0.0000 O   0  0\n"
            "    0.9600    0.0000    0.4500 H   0  0\n"
            "  1  2  1  0\nM  END\n"
        )
        self.assertFalse(detect_3d_molfile(mol_2d))
        self.assertTrue(detect_3d_molfile(mol_3d))

        self.assertEqual(parse_clipboard_payloads({"ChemDraw Interchange Format": b"VjCD0100test"})[0], "cdx")
        self.assertEqual(parse_clipboard_payloads({}, mol_2d)[0], "mol2d")
        self.assertEqual(parse_clipboard_payloads({}, mol_3d)[0], "mol3d")
        self.assertEqual(parse_clipboard_payloads({}, "c1ccccc1")[0], "smiles")
        self.assertEqual(parse_clipboard_payloads({}, "2\nw\nO 0 0 0\nH 0.96 0 0")[0], "xyz")

        # 拒绝普通英语单词、两字母歧义字符串、文件路径、多词文本
        for bad in ("benzene", "CN", "CO", "C:\\temp\\a.mol", "hello world", "file.py", ""):
            self.assertIsNone(parse_clipboard_payloads({}, bad), msg=f"Should reject {bad!r}")

    def test_viewer_canvas_direct_external_paste_replaces_stale_internal_clip(self):
        from PySide6.QtWidgets import QApplication
        from modules.structure_editor import viewer as viewer_mod
        from modules.structure_editor.model import Atom, Structure

        _app = QApplication.instance() or QApplication([])
        # Fake minimal canvas controller inheriting ViewerCanvas methods without GL context
        vc = object.__new__(viewer_mod.ViewerCanvas)
        vc.struct = Structure([Atom("H", 0.0, 0.0, 0.0)])
        vc._selected = [0]
        vc._clipboard = Structure([Atom("O", 0.0, 0.0, 0.0)])
        viewer_mod._INTERNAL_CLIP_ACTIVE = True
        pasted = []
        vc._apply_imported_smiles = lambda frag, label, replace=False: pasted.append((frag.n_atoms, label, replace))
        vc._status = lambda _msg: None

        # When external clipboard updated after internal copy, _paste prefers ChemDraw/SMILES payload
        QApplication.clipboard().setText("c1ccccc1")
        viewer_mod._on_system_clipboard_changed()
        self.assertFalse(viewer_mod._INTERNAL_CLIP_ACTIVE)
        vc._paste()
        self.assertEqual(len(pasted), 1)
        self.assertEqual(pasted[0][0], 12)
        self.assertEqual(pasted[0][1], "smiles")


if __name__ == "__main__":
    unittest.main()
