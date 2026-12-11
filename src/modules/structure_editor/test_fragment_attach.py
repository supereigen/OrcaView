"""Unit tests for site selection and rigid fragment attachment."""
import json
import math
import unittest
from unittest.mock import patch

import numpy as np

from . import fragment_attach
from .fragment_attach import (
    FragmentSite, RingSite, build_attachment, build_ring_attachment, default_eta_distance,
    normalize_site, parse_site, planar_rings, resolve_hydrogen, ring_geometry, site_candidates, site_to_json,
)
from .model import Atom, Structure, covalent_radius
from .ring_library import get_ready_structure


def _methane():
    r = 1.09 / math.sqrt(3)
    frag = Structure([
        Atom("C", 0, 0, 0),
        Atom("H", r, r, r),
        Atom("H", r, -r, -r),
        Atom("H", -r, r, -r),
        Atom("H", -r, -r, r),
    ])
    for hydrogen in range(1, 5):
        frag.add_bond(0, hydrogen)
    return frag


def _methanol():
    methyl_z = 0.515 * math.sqrt(3)
    frag = Structure([
        Atom("C", 0, 0, 0),
        Atom("O", 1.43, 0, 0),
        Atom("H", -0.36, 1.03, 0),
        Atom("H", -0.36, -0.515, methyl_z),
        Atom("H", -0.36, -0.515, -methyl_z),
        Atom("H", 1.74, 0.91, 0),
    ])
    for i, j in [(0, 1), (0, 2), (0, 3), (0, 4), (1, 5)]:
        frag.add_bond(i, j)
    return frag


def _benzene():
    ring = [(math.cos(math.tau * i / 6), math.sin(math.tau * i / 6)) for i in range(6)]
    frag = Structure([
        Atom(symbol, radius * x, radius * y, 0)
        for symbol, radius in [("C", 1.40), ("H", 2.48)]
        for x, y in ring
    ])
    for i in range(6):
        frag.add_bond(i, (i + 1) % 6, 15)
        frag.add_bond(i, i + 6)
    return frag


def _torsion_fragment():
    frag = Structure([Atom("C", 0, 0, 0), Atom("H", 0, 0, 1), Atom("C", 1.4, 0, 0)])
    frag.add_bond(0, 1)
    frag.add_bond(0, 2)
    return frag


class FragmentAttachTests(unittest.TestCase):
    def test_site_candidates_and_normalization(self):
        frag = _methanol()
        self.assertEqual(site_candidates(frag), [0, 1])
        self.assertEqual(site_candidates(_methane()), [0])
        self.assertEqual(site_candidates(_benzene()), list(range(6)))
        self.assertEqual(site_candidates(Structure()), [])
        cases = [
            (1, FragmentSite(1, None)),
            ((1, 5), FragmentSite(1, 5)),
            (5, FragmentSite(1, 5)),
            (FragmentSite(2, None), FragmentSite(0, 2)),
            ((1, 2), FragmentSite(1, None)),
            ((1, 0), FragmentSite(1, None)),
            ((1, 50), FragmentSite(1, None)),
            (None, FragmentSite(0, None)),
            (50, FragmentSite(0, None)),
            ((1,), FragmentSite(0, None)),
        ]
        for requested, expected in cases:
            with self.subTest(requested=requested):
                self.assertEqual(normalize_site(frag, requested), expected)

        uncapped = Structure([Atom("C", 0, 0, 0)])
        self.assertEqual(site_candidates(uncapped), [])
        self.assertEqual(normalize_site(uncapped, None), FragmentSite(0, None))

    def test_resolve_hydrogen_prefers_explicit_and_breaks_ties_by_index(self):
        frag = _methane()
        self.assertEqual(resolve_hydrogen(frag, FragmentSite(0, None)), 1)
        self.assertEqual(resolve_hydrogen(frag, FragmentSite(0, 4)), 4)
        self.assertEqual(resolve_hydrogen(frag, FragmentSite(0, 99)), 1)
        self.assertEqual(resolve_hydrogen(_methanol(), FragmentSite(0, None)), 2)

    def test_resolve_hydrogen_uses_direction_from_heavy_centroid(self):
        frag = Structure([
            Atom("C", 0, 0, 0), Atom("C", -1.5, 0, 0),
            Atom("H", 1.0, 1.0, 0), Atom("H", 0.9, 0, 0),
        ])
        for i in range(1, 4):
            frag.add_bond(0, i)
        self.assertEqual(resolve_hydrogen(frag, FragmentSite(0, None)), 3)

    def test_oxygen_attachment_preserves_bonds_and_template(self):
        frag = _methanol()
        original = frag.to_dict()
        base = np.array([3.5, -2.0, 1.0])
        direction = np.array([0.0, 3.0, 4.0])
        placed, site = build_attachment(frag, (1, 5), base_pos=base, direction=direction, bond_length=1.4)

        self.assertEqual(site, 1)
        self.assertEqual(placed.symbol(site), "O")
        self.assertEqual(placed.n_atoms, frag.n_atoms - 1)
        self.assertEqual(placed.neighbors(site), [0])
        np.testing.assert_allclose(placed.atoms[site].position, base + 1.4 * direction / 5, rtol=0, atol=1e-14)
        before_bonds = {(b.i, b.j, b.order): b.length for b in frag.bonds() if 5 not in (b.i, b.j)}
        after_bonds = {(b.i, b.j, b.order): b.length for b in placed.bonds()}
        self.assertEqual(before_bonds.keys(), after_bonds.keys())
        for key, length in before_bonds.items():
            self.assertAlmostEqual(length, after_bonds[key], places=12)

        before = np.asarray(frag.atoms[0].position) - frag.atoms[1].position
        original_direction = np.asarray(frag.atoms[5].position) - frag.atoms[1].position
        after = np.asarray(placed.atoms[0].position) - placed.atoms[1].position
        self.assertAlmostEqual(
            after @ (-direction / 5), before @ (original_direction / np.linalg.norm(original_direction)),
        )
        self.assertEqual(frag.to_dict(), original)

    def test_methanol_carbon_points_away_from_anchor(self):
        direction = np.array([1.0, 0.0, 0.0])
        placed, site = build_attachment(
            _methanol(), (1, 5), base_pos=(0, 0, 0), direction=direction, bond_length=1.5,
        )

        oxygen_to_carbon = np.asarray(placed.atoms[0].position) - placed.atoms[site].position
        self.assertGreater(oxygen_to_carbon @ direction, 0.0)

    def test_benzene_ring_points_away_from_anchor(self):
        frag = get_ready_structure("c1ccccc1")
        self.assertIsNotNone(frag)
        base = np.zeros(3)
        placed, site = build_attachment(frag, 0, base_pos=base, direction=(1, 0, 0), bond_length=1.5)

        self.assertEqual(placed.symbol(site), "C")
        np.testing.assert_allclose(placed.atoms[site].position, [1.5, 0, 0], atol=1e-14)
        other_atoms = [atom for i, atom in enumerate(placed.atoms) if i != site]
        self.assertGreater(min(atom.x for atom in other_atoms if atom.symbol != "H"), 1.5 + 0.3)
        self.assertGreater(min(np.linalg.norm(atom.position - base) for atom in other_atoms), 2.0)

    def test_removing_earlier_hydrogen_remaps_site_and_bonds(self):
        frag = Structure([Atom("H", -0.96, 0, 0), Atom("O", 0, 0, 0), Atom("H", 0, 0.96, 0)])
        frag.add_bond(0, 1)
        frag.add_bond(1, 2)
        placed, site = build_attachment(frag, 0, base_pos=(0, 0, 0), direction=(1, 0, 0), bond_length=1.5)

        self.assertEqual(site, 0)
        self.assertEqual([atom.symbol for atom in placed.atoms], ["O", "H"])
        self.assertEqual(placed.neighbors(site), [1])
        np.testing.assert_allclose(placed.atoms[site].position, [1.5, 0, 0], atol=1e-14)
        np.testing.assert_allclose(placed.atoms[1].position, [1.5, 0.96, 0], atol=1e-14)

    def test_antiparallel_alignment_is_a_rigid_rotation(self):
        frag = Structure([Atom("C", 0, 0, 0), Atom("H", 1, 0, 0), Atom("C", -1.4, 0, 0)])
        frag.add_bond(0, 1)
        frag.add_bond(0, 2)
        frag.add_open_valences(2, [(-1, 0, 0)])
        placed, site = build_attachment(frag, 0, base_pos=(-2, 0, 0), direction=(2, 0, 0), bond_length=2)

        np.testing.assert_allclose(placed.atoms[site].position, [0, 0, 0], atol=1e-14)
        np.testing.assert_allclose(placed.atoms[1].position, [1.4, 0, 0], atol=1e-14)
        self.assertEqual(placed.bond_sites, [(1, (1, 0, 0), 1)])
        self.assertEqual(frag.bond_sites, [(2, (-1, 0, 0), 1)])

    def test_torsion_scan_increases_clearance_and_ignores_selected_existing_atoms(self):
        frag = _torsion_fragment()
        options = dict(base_pos=(0, 0, -1.5), direction=(0, 0, 1), bond_length=1.5)
        angle_zero, _ = build_attachment(frag, None, **options)
        obstacle = np.asarray(angle_zero.atoms[1].position) + [0.0, 0.08, 0.0]
        placed, site = build_attachment(
            frag, None, existing_coords=[(-1.4, 0, 0), obstacle], ignore_existing=(0,), **options,
        )
        obstacle_only, _ = build_attachment(frag, None, existing_coords=[obstacle], **options)
        distance_zero = np.linalg.norm(angle_zero.atoms[1].position - obstacle)
        distance_placed = np.linalg.norm(placed.atoms[1].position - obstacle)
        self.assertGreater(distance_placed, distance_zero + 1.0)
        self.assertAlmostEqual(placed.distance(site, 1), 1.4, places=12)
        np.testing.assert_allclose(placed.atoms[1].position, obstacle_only.atoms[1].position, atol=1e-14)
        for coords, ignored in [([], ()), ([obstacle], (0,))]:
            with self.subTest(coords=coords, ignored=ignored):
                same, _ = build_attachment(frag, None, existing_coords=coords, ignore_existing=ignored, **options)
                np.testing.assert_allclose(same.atoms[1].position, angle_zero.atoms[1].position, atol=1e-14)

    def test_torsion_uses_repulsion_for_ties_then_keeps_first_orientation(self):
        frag = _torsion_fragment()
        options = dict(base_pos=(0, 0, 1.5), direction=(0, 0, -1), bond_length=1.5, torsion_steps=2)
        tied, _ = build_attachment(frag, 0, existing_coords=[(0, 0, 0)], **options)
        # The second obstacle changes repulsion while the first still sets minimum clearance.
        less_repulsion, _ = build_attachment(frag, 0, existing_coords=[(0, 0, 0), (1.4, 0, 2)], **options)

        np.testing.assert_allclose(tied.atoms[1].position, [1.4, 0, 0], atol=1e-14)
        np.testing.assert_allclose(less_repulsion.atoms[1].position, [-1.4, 0, 0], atol=1e-14)

    def test_far_existing_atoms_do_not_change_torsion(self):
        frag = _torsion_fragment()
        options = dict(base_pos=(0, 0, 1.5), direction=(0, 0, -1), bond_length=1.5, torsion_steps=2)
        baseline, _ = build_attachment(frag, 0, **options)
        # The distant obstacle would favor rotating away from +X if it were scored.
        placed, _ = build_attachment(frag, 0, existing_coords=[(500, 0, 0)], **options)

        np.testing.assert_allclose(
            [atom.position for atom in placed.atoms], [atom.position for atom in baseline.atoms], atol=1e-14,
        )

    def test_no_hydrogen_site_aligns_from_heavy_centroid(self):
        frag = _benzene()
        frag.remove_atom(6)
        self.assertNotIn(0, site_candidates(frag))
        self.assertIsNone(resolve_hydrogen(frag, FragmentSite(0, None)))
        placed, site = build_attachment(frag, 0, base_pos=(0, 0, 0), direction=(0, 0, 1), bond_length=1.5)

        self.assertEqual(placed.n_atoms, frag.n_atoms)
        self.assertEqual(site, 0)
        heavy_centroid = np.mean([atom.position for atom in placed.atoms if atom.symbol != "H"], axis=0)
        np.testing.assert_allclose(placed.atoms[site].position - heavy_centroid, [0, 0, -1.4], atol=1e-14)

    def test_invalid_inputs_raise_chinese_value_errors(self):
        frag = _methane()
        options = dict(base_pos=(0, 0, 0), direction=(1, 0, 0), bond_length=1.5)
        with self.assertRaisesRegex(ValueError, "片段模板"):
            build_attachment(Structure(), None, **options)
        for site in [-1, (5, None), FragmentSite(20, 1)]:
            with self.subTest(site=site), self.assertRaisesRegex(ValueError, "原子索引"):
                build_attachment(frag, site, **options)
        with self.assertRaisesRegex(ValueError, "连接方向"):
            build_attachment(frag, None, **(options | {"direction": (0, 0, 0)}))
        for length in [0, -1, math.nan]:
            with self.subTest(length=length), self.assertRaisesRegex(ValueError, "连接键长"):
                build_attachment(frag, None, **(options | {"bond_length": length}))


class RingAttachTests(unittest.TestCase):
    def test_planar_ring_detection_and_ordering(self):
        examples = [
            ("c1ccccc1", [6]),
            ("C1CCCCC1", []),
            ("c1ccc2ccccc2c1", [6, 6]),
            ("c1ccc2c(c1)cc[nH]2", [5, 6]),
        ]
        for smiles, sizes in examples:
            with self.subTest(smiles=smiles):
                frag = get_ready_structure(smiles)
                self.assertIsNotNone(frag)
                rings = planar_rings(frag)
                self.assertEqual([len(ring) for ring in rings], sizes)
                self.assertEqual(rings, planar_rings(frag.copy()))
                self.assertEqual(rings, sorted(rings, key=lambda ring: (len(ring), sorted(ring))))
                bonds = {frozenset((bond.i, bond.j)) for bond in frag.bonds()}
                for ring in rings:
                    self.assertEqual(ring[0], min(ring))
                    self.assertEqual(len(ring), len(set(ring)))
                    self.assertTrue(all(frag.symbol(i) != "H" for i in ring))
                    self.assertTrue(all(frozenset(pair) in bonds for pair in zip(ring, ring[1:] + ring[:1])))
                if len(rings) == 2:
                    self.assertEqual(len(set(rings[0]).intersection(rings[1])), 2)
        self.assertEqual([len(ring) for ring in planar_rings(get_ready_structure("C1CCCCC1"), tol=0.5)], [6])

    def test_small_fused_perimeter_is_excluded(self):
        frag = Structure([Atom("C", x, y, 0) for x, y in [
            (0, 0), (1.4, 0), (1.4, 1.4), (0, 1.4), (2.8, 0), (2.8, 1.4),
        ]])
        self.assertEqual(planar_rings(frag), [(0, 1, 2, 3), (1, 2, 5, 4)])

    def test_ring_attachment_centres_benzene_rigidly_and_preserves_hydrogens(self):
        frag = get_ready_structure("c1ccccc1")
        original = frag.to_dict()
        placed, ring = build_ring_attachment(
            frag, RingSite(0), base_pos=(0, 0, 0), direction=(0, 0, 1), distance=1.62,
        )

        self.assertEqual(ring, planar_rings(frag)[0])
        self.assertEqual(placed.n_atoms, 12)
        self.assertEqual([atom.symbol for atom in placed.atoms], [atom.symbol for atom in frag.atoms])
        self.assertEqual(sum(atom.symbol == "H" for atom in placed.atoms), 6)
        centroid, normal = ring_geometry(placed, ring)
        np.testing.assert_allclose(centroid, [0, 0, 1.62], rtol=0, atol=1e-6)
        self.assertAlmostEqual(np.linalg.norm(normal), 1.0)
        self.assertAlmostEqual(abs(normal[2]), 1.0, places=6)
        np.testing.assert_allclose([placed.atoms[i].z for i in ring], 1.62, rtol=0, atol=0.05)
        metal_distances = [np.linalg.norm(placed.atoms[i].position) for i in ring]
        self.assertLess(max(metal_distances) - min(metal_distances), 0.02)
        for i in range(frag.n_atoms):
            for j in range(i):
                self.assertAlmostEqual(placed.distance(i, j), frag.distance(i, j), places=12)
        self.assertEqual(placed.bond_overrides(), frag.bond_overrides())
        self.assertEqual(frag.to_dict(), original)

    def test_ring_attachment_faces_off_plane_substituent_away_from_anchor(self):
        frag = _benzene()
        _, normal = ring_geometry(frag, planar_rings(frag)[0])
        substituent = frag.add_atom("C", *(frag.atoms[0].position - 1.5 * normal))
        frag.add_bond(0, substituent)
        frag.add_open_valences(substituent, [-normal])
        base = np.array([-3.0, 1.0, 2.0])
        axis = np.array([0.0, 0.6, 0.8])
        placed, ring = build_ring_attachment(frag, 0, base_pos=base, direction=5 * axis, anchor_symbol="Cr")

        centroid, _ = ring_geometry(placed, ring)
        orig_cen, _ = ring_geometry(frag, ring)
        r_ring = float(np.mean([np.linalg.norm(np.asarray(frag.atoms[i].position) - orig_cen) for i in ring]))
        np.testing.assert_allclose(
            centroid, base + default_eta_distance("Cr", 6, ring_radius=r_ring) * axis, atol=1e-12,
        )
        self.assertAlmostEqual((placed.atoms[substituent].position - centroid) @ axis, 1.5)
        self.assertEqual(placed.bond_sites[0][0], substituent)
        np.testing.assert_allclose(placed.bond_sites[0][1], axis, atol=1e-12)

    def test_ring_torsion_increases_clearance_and_respects_obstacle_filters(self):
        frag = _benzene()
        options = dict(base_pos=(0, 0, -1.62), direction=(0, 0, 1), distance=1.62)
        baseline, _ = build_ring_attachment(frag, 0, **options)
        obstacle = np.asarray(baseline.atoms[6].position) + [0, 0, 0.08]
        ignored = baseline.atoms[7].position
        distant = (500, 0, 0)
        placed, _ = build_ring_attachment(frag, 0, existing_coords=[obstacle], **options)
        filtered, _ = build_ring_attachment(
            frag, 0, existing_coords=[ignored, obstacle, distant], ignore_existing=(0,), **options,
        )
        self.assertGreater(min(np.linalg.norm(atom.position - obstacle) for atom in placed.atoms), 0.5)
        np.testing.assert_allclose(
            [atom.position for atom in filtered.atoms], [atom.position for atom in placed.atoms], atol=1e-12,
        )

    def test_default_eta_distances_and_clamps(self):
        # 过渡金属遵循 η 配位几何（如 Fe–Cp ≈ 1.65 Å、Cr–苯 ≈ 1.70 Å、Ru–Cp ≈ 1.83 Å）
        self.assertAlmostEqual(default_eta_distance("Fe", 5), 1.655, places=2)
        self.assertAlmostEqual(default_eta_distance("Fe", 6), 1.614, places=2)
        self.assertTrue(1.60 <= default_eta_distance("Cr", 6) <= 1.75)
        self.assertAlmostEqual(default_eta_distance("cr", 6), default_eta_distance("Cr", 6))
        self.assertTrue(1.78 <= default_eta_distance("Ru", 5) <= 1.88)
        # 非金属不形成 1.3 Å 级金属有机 η 键，而是按 X···π 范德华接触高度放置（无近距假键）
        self.assertAlmostEqual(default_eta_distance("C", 6), 3.40, places=2)
        self.assertAlmostEqual(default_eta_distance("H", 6), 2.90, places=2)
        self.assertAlmostEqual(default_eta_distance("N", 6), 3.25, places=2)
        # 极大金属半径应受上限 2.80 Å 约束
        with patch.object(fragment_attach, "_is_metal_anchor", return_value=True), \
             patch.object(fragment_attach, "covalent_radius", side_effect=lambda symbol: (
                 4.0 if symbol == "X" else covalent_radius(symbol)
             )):
            self.assertEqual(default_eta_distance("X", 6), 2.8)

    def test_parse_and_serialize_atom_and_ring_sites(self):
        frag = _benzene()
        for raw, expected in [
            (FragmentSite(2, 8), FragmentSite(2, 8)),
            (2, FragmentSite(2, None)),
            ((2, 8), FragmentSite(2, 8)),
            (RingSite(0), RingSite(0)),
            (["ring", 0], RingSite(0)),
            (("ring", 0), RingSite(0)),
            ({"ring": 0}, RingSite(0)),
        ]:
            with self.subTest(raw=raw):
                self.assertEqual(parse_site(frag, raw), expected)
                self.assertEqual(parse_site(frag, json.loads(json.dumps(site_to_json(expected)))), expected)
        self.assertEqual(site_to_json(FragmentSite(2, None)), [2, None])
        self.assertEqual(site_to_json(FragmentSite(2, 8)), [2, 8])
        self.assertEqual(site_to_json(RingSite(0)), ["ring", 0])
        for raw in [RingSite(-1), ["ring", 99], ("ring", 1), {"ring": "0"}]:
            with self.subTest(raw=raw):
                self.assertEqual(parse_site(frag, raw), normalize_site(frag, None))

    def test_invalid_ring_attachment_inputs_raise_chinese_value_errors(self):
        frag = _benzene()
        options = dict(base_pos=(0, 0, 0), direction=(0, 0, 1), distance=1.62)
        with self.assertRaisesRegex(ValueError, "片段模板"):
            build_ring_attachment(Structure(), 0, **options)
        for ring in (-1, RingSite(1), 0.5):
            with self.subTest(ring=ring), self.assertRaisesRegex(ValueError, "环索引"):
                build_ring_attachment(frag, ring, **options)
        with self.assertRaisesRegex(ValueError, "环索引"):
            build_ring_attachment(_methane(), 0, **options)
        with self.assertRaisesRegex(ValueError, "连接方向"):
            build_ring_attachment(frag, 0, **(options | {"direction": (0, 0, 0)}))
        for distance in (0, -1, math.nan):
            with self.subTest(distance=distance), self.assertRaisesRegex(ValueError, "配位距离"):
                build_ring_attachment(frag, 0, **(options | {"distance": distance}))


if __name__ == "__main__":
    unittest.main()
