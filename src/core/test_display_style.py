"""Display layers must be isolated from chemistry and survive the supported identity changes."""

from __future__ import annotations

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import numpy as np

from core import cluster_geometry as poly
from core import display_metadata as dm
from core import display_properties as dp
from core import display_style as ds
from core import display_views as dv
from core import spatial_groups as sp
from core.group_requests import classify, dynamic_members


def resolve(state, bonds=None, orders=None, **kw):
    n = len(state.ids)
    if bonds is None:
        bonds = [(i, i + 1) for i in range(n - 1)]
    if orders is None:
        orders = [1] * len(bonds)
    return ds.resolve(
        state,
        np.ones((n, 3)) * 0.45,
        np.ones(n) * 0.3,
        bonds,
        orders,
        bond_radius=0.06,
        **kw,
    )


class StyleTests(unittest.TestCase):
    def setUp(self):
        self.state = ds.State(["C", "O", "O", "H"], ["a", "b", "c", "d"])
        self.xyz = np.array(
            [[0.0, 0.0, 0.0], [1.0, 1.0, 0.0], [2.0, 0.0, 0.0], [3.0, 1.0, 0.0]]
        )

    def test_overrides_and_reset_are_independent(self):
        a = self.state
        a.data["palette"] = {"O": "#336699"}
        g = a.insert("same element", ["b", "c"])
        g["style"] = {"color": "#FF0000", "scale": 1.4}
        a.apply(("atom", ["b"]), {"color": "#0000FF", "radius": 0.04})
        ip = resolve(a, uniform=(0.6, 0.6, 0.6))
        self.assertEqual(ip.origin[2], "same element")
        self.assertEqual(ds.hex_color(ip.rgb[1]), "#0000FF")
        self.assertAlmostEqual(ip.radii[1], 0.42)
        self.assertAlmostEqual(ip.widths[1], 0.04)
        self.assertIsNone(ip.bond_rule(1, 2)[0])
        self.assertEqual(
            resolve(a, uniform=(0.6, 0.6, 0.6), explicit=True).bond_rule(1, 2)[0],
            (0.6,) * 3,
        )
        a.apply(("bond", ["c", "b"]), {"bond_color": "#FFCC00", "radius": 0.1})
        self.assertEqual(ds.hex_color(resolve(a).fixed[(1, 2)][0]), "#FFCC00")
        a.reset(("atom", ["b"]))
        self.assertEqual(ds.hex_color(resolve(a).rgb[1]), "#FF0000")
        self.assertAlmostEqual(resolve(a).widths[1], 0.1)
        a.reset(("structure", a.ids))
        self.assertFalse(a.data["atoms"] or a.data["bonds"])
        self.assertEqual(len(a.data["groups"]), 1)
        self.assertAlmostEqual(resolve(a).radii[1], 0.30)

    def test_overlap_visibility_scope_priority_and_history(self):
        a = self.state
        manual = a.insert("mine", ["a", "b"])
        manual["style"]["color"] = "#0099AA"
        other = a.incorporate("spatial", [{"name": "other", "indices": [1, 2]}])[0]
        self.assertEqual(resolve(a).origin[1], "mine")
        other["visible"] = False
        self.assertEqual(resolve(a).hidden, {2})
        manual["visible"] = False
        self.assertEqual(resolve(a).hidden, {0, 1, 2})
        other["visible"] = manual["visible"] = True
        before = a.snapshot()
        a.data["isolated"] = ["b", "c"]
        a.data["hidden"] = ["c"]
        self.assertEqual(resolve(a).hidden, {0, 2, 3})
        self.assertTrue(a.commit(before))
        self.assertTrue(a.undo())
        self.assertFalse(resolve(a).hidden)
        self.assertTrue(a.undo(True))
        self.assertEqual(resolve(a).hidden, {0, 2, 3})
        self.assertTrue(a.undo())
        a.data["mode"] = "element"
        a.data["property"] = dp.paint(a.ids, [0.0, 0.1, 0.2, 0.3], "test", scope=[2])
        a.data["mode"] = "property"
        self.assertNotEqual(resolve(a).origin[1], "mine")
        a.data["property"]["base"] = "group"
        self.assertEqual(resolve(a).origin[1], "mine")
        self.assertEqual(resolve(a).origin[2], "test")

    def test_manual_group_style_wins_over_generated_shared_color(self):
        a = self.state
        shell, unit = a.incorporate(
            "cluster",
            [
                {"name": "shell", "indices": [0, 1, 2], "tag": "shell"},
                {"name": "unit", "indices": [1, 2, 3], "tag": "unit"},
            ],
        )
        self.assertEqual(resolve(a).origin[1], "shell")
        a.apply(("group", [unit["uid"]]), {"color": "#AA3355"})
        self.assertEqual(resolve(a).origin[1], "unit")
        a.apply(("atom", [a.ids[1]]), {"color": "#123456"})
        self.assertEqual(ds.hex_color(resolve(a).rgb[1]), "#123456")

    def test_selected_style_and_identity(self):
        a = self.state
        a.apply(("atom", ["b"]), {"color": "#FF3333"})
        a.apply(("atom", ["d"]), {"opacity": 0.0})
        a.apply(("atom", ["c"]), {"style": "spheres"})
        self.assertEqual(resolve(a).bonds, [(0, 1)])
        a.apply(("atom", ["c"]), {"connect": True})
        self.assertEqual(resolve(a).bonds, [(0, 1), (1, 2)])
        a.reorder(["C", "O", "O", "H"], ["a", "c", "b", "d"])
        self.assertEqual(ds.hex_color(resolve(a).rgb[2]), "#FF3333")
        a.rebind(["C", "O", "O", "H"], ["a", "c", "e", "d"])
        self.assertNotEqual(ds.hex_color(resolve(a).rgb[2]), "#FF3333")
        a.rebind(["C", "O", "O", "H"], ["a", "b", "c", "d"])
        self.assertEqual(ds.hex_color(resolve(a).rgb[1]), "#FF3333")
        with self.assertRaises(ValueError):
            a.rebind(["C", "S", "O", "H"], a.ids)
        with self.assertRaises(ValueError):
            a.reorder(a.symbols, ["a", "b", "b", "d"])

    def test_property_missing_constant_live_and_fixed(self):
        a = self.state
        record = dp.paint(
            a.ids, [np.nan, 0.0, -0.3, 1.0], "q", "e", diverging=True, fixed=[-0.2, 0.2]
        )
        self.assertEqual(record["missing"], 1)
        self.assertEqual(record["clipped"], 2)
        self.assertNotEqual(record["colors"]["b"], record["colors"]["a"])
        self.assertEqual(record["values"]["b"], 0)
        self.assertIsNone(record["values"]["a"])
        with self.assertRaises(ValueError):
            dp.paint(a.ids, [np.nan] * 4, "q")
        prop = dp.paint(a.ids, [2.0] * 4, "q")
        self.assertEqual(len(set(prop["colors"].values())), 1)
        self.assertEqual(prop["bounds"], [2.0, 2.0])
        prop = dp.paint(a.ids, [0.0, 1.0, 2.0, 3.0], "r", "Å", method="radial")
        prop.update(lock=True, params={"centers": ["a"]})
        a.data.update(property=prop, mode="property")
        dp.refresh(a, self.xyz * 3, [])
        self.assertEqual(prop["bounds"], [0.0, 3.0])
        self.assertGreater(prop["clipped"], 0)
        prop["lock"] = False
        dp.refresh(a, self.xyz * 3, [])
        self.assertGreater(prop["bounds"][-1], 9.0)
        a.data.update(property=record)
        self.assertTrue(dp.refresh(a, self.xyz, []))
        self.assertTrue(a.property_hidden)

    def test_degenerate_and_rigid_distances(self):
        points = self.xyz.copy()
        points[2, 2] = 1
        rot = np.array([[0.0, 1.0, 0.0], [-1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        np.testing.assert_allclose(
            dp.aligned_displacement(points, points @ rot + 5), 0.0, atol=1e-6
        )
        forward = sp.distances(points, "plane", [0, 1, 2])
        reverse = sp.distances(points, "plane", sp.atom_list("3, 2, 1", 4))
        np.testing.assert_allclose(forward, -reverse)
        with self.assertRaises(ValueError):
            sp.distances(self.xyz, "axis", [0])
        with self.assertRaises(ValueError):
            sp.distances(self.xyz, "miller", direction=[0.13, 0, 0], cell=np.eye(3))

    def test_scheme_validation_remaps_only_exact_structure(self):
        a = self.state
        a.data["palette"] = {"H": "#464646"}
        a.apply(("atom", ["a"]), {"color": "#FF0F00"})
        a.insert("G", ["d", "a"])
        a.views.append(
            {
                "name": "one",
                "ids": list(a.ids),
                "signature": ds.signature(a.symbols, self.xyz, []),
                "camera": {"center": [0.0, 0.0, 0.0], "scale_factor": 1.2},
                "data": a.snapshot(),
            }
        )
        raw = dv.pack(a, self.xyz, [])
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "test.ovstyle.json"

            def load(obj, points=self.xyz):
                path.write_text(json.dumps(obj), encoding="utf8")
                return dv.read(path, b, points, [])

            b = ds.State(list(a.symbols))
            palette, data, views = load(raw)
            self.assertIn(b.ids[0], data["atoms"])
            self.assertEqual(views[0]["data"], data)
            self.assertEqual(load(raw, self.xyz[[0, 2, 1, 3]])[1], False)
            evil = deepcopy(raw)
            evil["display"]["groups"][0]["members"].append("missing")
            with self.assertRaises(ValueError):
                load(evil)
            evil = deepcopy(raw)
            evil["views"][0]["camera"]["scale_factor"] = float("nan")
            with self.assertRaises(ValueError):
                load(evil)
            evil = deepcopy(raw)
            evil["display"]["atoms"]["a"]["color"] = "#FF00"
            with self.assertRaises(ValueError):
                load(evil)
            for key, invalid in (
                ("groups", {}),
                ("metal", None),
                ("dim", 1),
                ("bonds", []),
                ("scope", "unknown"),
                ("scheme", "broken"),
            ):
                evil = deepcopy(raw)
                evil["display"][key] = invalid
                with self.assertRaises(ValueError):
                    load(evil)
            self.assertFalse(b.active)


class Groups(unittest.TestCase):
    def test_templates_perturbations_rigid_motion_and_permutation(self):
        counts = {
            "tetra": (6, 4),
            "bipyramid3": (9, 6),
            "pyramid4": (8, 5),
            "octa": (12, 8),
            "prism": (9, 5),
            "bipyramid5": (15, 10),
            "cube": (12, 6),
            "icosa": (30, 20),
            "cubocta": (24, 14),
            "dodeca": (30, 12),
        }
        rng = np.random.default_rng(327)
        for name, (xyz, edges, faces) in poly.templates().items():
            with self.subTest(shape=name):
                self.assertEqual((len(edges), len(faces)), counts[name])
                if name == "cube":
                    self.assertEqual({len(f) for f in faces}, {4})
                ids = rng.permutation(len(xyz))
                rotation = np.linalg.qr(rng.normal(size=(3, 3)))[0]
                rotation[:, -1] *= np.linalg.det(rotation)
                new = (
                    xyz[ids] @ rotation * 1.5
                    + [4.0, -1.0, 3.0]
                    + rng.normal(0, 0.002, xyz.shape)
                )
                result = poly.match(new, range(len(new)))
                self.assertEqual(result[0]["template"], name)
                self.assertEqual(
                    {tuple(sorted(ids[list(pair)])) for pair in result[0]["edges"]},
                    {tuple(sorted(pair)) for pair in edges},
                )
        self.assertFalse(
            poly.match(
                np.c_[np.array([[0, 0], [1, 0], [1, 1], [0, 1]]), np.zeros(4)], range(4)
            )
        )

    def test_hollow_truncated_two_centers_and_ring(self):
        ico = poly.regular()["icosa"]
        hollow = poly.identify(ico, range(12))
        self.assertFalse(any(row.get("tag") == "core" for row in hollow))
        self.assertFalse(
            any(
                row.get("shape") == "icosa"
                for row in poly.identify(ico[:-1], range(11))
            )
        )
        cluster = np.vstack(([0, 0, 0], ico))
        separate = poly.identify(np.vstack((cluster, cluster + 10)), range(26))
        self.assertEqual(sum(row.get("tag") == "core" for row in separate), 2)
        angles = np.arange(10) * np.pi / 5
        ring = np.column_stack((np.sin(angles), np.cos(angles), np.zeros(10))) * 3.0
        self.assertEqual(poly.identify(ring, range(10))[0]["tag"], "ring")

    def test_geometry_does_not_pollute_bonding_or_visible_boundaries(self):
        shell = poly.regular()["icosa"]
        xyz = np.vstack(([0.0, 0.0, 0.0], shell))
        symbols = ["Ag"] * 13
        visual = [(0, j) for j in range(1, 13)]
        original = visual.copy()
        rows = classify(
            symbols,
            xyz,
            visual,
            [1] * 12,
            {},
            {"method": "cluster", "selection": list(range(13))},
        )
        a = ds.State(symbols)
        a.incorporate("cluster", rows)
        a.data["metal"] = {"mode": "layer", "members": a.ids}
        a.data["palette_name"] = "single"
        plan = resolve(a, visual)
        self.assertEqual(len(plan.bonds), 30)
        self.assertTrue(all(0 not in e for e in plan.bonds))
        a.data["metal"]["center"] = True
        self.assertEqual(len(resolve(a, visual).bonds), 42)
        self.assertEqual(visual, original)
        a.data["metal"]["mode"] = "hidden"
        self.assertFalse(resolve(a, visual).bonds)
        a.data["metal"]["mode"] = "layer"
        bad = xyz.copy()
        bad[3] *= 2
        self.assertTrue(a.recheck_shapes(bad))
        self.assertFalse(resolve(a, visual).geometric)
        self.assertTrue(a.recheck_shapes(xyz))
        self.assertEqual(len(resolve(a, visual).geometric), 30)

    def test_fused_tetrahedra_share_three_edges(self):
        xyz = poly.regular()["bipyramid3"]
        rows = poly.identify(xyz, range(5))
        units = [row for row in rows if row.get("tag") == "unit"]
        self.assertEqual(len(units), 2)
        a = ds.State(["Cu"] * 5)
        g = a.incorporate("cluster", units)
        a.data["metal"] = {"mode": "poly", "members": a.ids, "units": [g[0]["uid"]]}
        self.assertEqual(len(resolve(a, []).bonds), 6)
        a.data["metal"]["units"].append(g[1]["uid"])
        self.assertEqual(len(resolve(a, []).bonds), 9)
        a.data["hidden"] = [a.ids[0]]
        self.assertTrue(all(0 not in pair for pair in resolve(a, []).bonds))

    def test_bridging_denticity_nonligands_and_tied_shells(self):
        syms = ["Fe", "Co", "N", "C", "Br", "H", "C", "H"]
        g = sp.graph(8, [(0, 2), (1, 2), (2, 3), (0, 4), (2, 5), (6, 7)])
        assigned = sp.ligands(syms, g, [0, 1])
        self.assertEqual(len(assigned), 3)
        self.assertEqual(assigned[0]["centers"], [0, 1])
        self.assertEqual(assigned[0]["contacts"], [(2, 0), (2, 1)])
        self.assertEqual(assigned[-1]["contacts"], [])
        steps = sp.coordination(g, [0, 1])
        self.assertEqual(steps[1]["indices"], [2, 4])
        self.assertIn("1-2", steps[1]["detail"])
        self.assertEqual(steps[2]["indices"], [3, 5])
        self.assertEqual(len(sp.molecules(syms, g)), 2)

    def test_similarity_is_not_just_formula_and_rejects_mirror(self):
        syms = ["C", "H", "Cl", "N", "O"] * 3
        net = sp.graph(len(syms), [(j, j + i) for j in (0, 5, 10) for i in range(1, 5)])
        block = np.vstack(([0.0, 0.0, 0.0], poly.regular()["tetra"]))
        xyz = np.vstack((block, block + 5.0, -block + 8.0))
        matches = sp.similar(range(5), syms, xyz, net, 0.025)
        self.assertEqual(len(matches), 2)
        net = sp.graph(6, [(0, 1), (1, 2), (3, 5), (4, 5)], [1, 1, 1, 2])
        groups = sp.ligands(["C"] * 6, net, [0, 3], by="type")
        self.assertNotEqual(groups[0]["ordinal"], groups[1]["ordinal"])

    def test_periodic_chains_and_miller_normals(self):
        cell = np.diag([10.0, 7.0, 7.0])
        points = np.array([[0.5, 0.0, 0.0], [9.1, 0.0, 0.0]])
        coherent, edges, inf = sp.unwrap(
            ["C", "C"], points, cell, [True, False, False], []
        )
        self.assertEqual(edges, [(0, 1)])
        self.assertFalse(inf)
        self.assertAlmostEqual(np.linalg.norm(coherent[0] - coherent[1]), 1.4)
        _, _, inf = sp.unwrap(
            ["C"], points[:1], np.diag([1.4, 8.0, 8.0]), [True, False, False], []
        )
        self.assertEqual(inf, {0})
        cell = np.array([[3.0, 0.0, 0.0], [1.0, 3.0, 0.0], [0.0, 0.0, 5.0]])
        projected = sp.distances(cell, "miller", direction=[1, 1, 0], cell=cell)
        self.assertAlmostEqual(projected[0], projected[1])
        self.assertNotAlmostEqual(projected[1], projected[2])

    def test_layers_hold_identity_on_ambiguous_crossings(self):
        a = ds.State(["H"] * 3)
        groups = a.incorporate(
            "spatial", [{"name": "A", "indices": [0, 1]}, {"name": "B", "indices": [2]}]
        )
        a.data["dynamic"] = {
            "params": {"variation": "radial", "center": [0, 0, 0], "tolerance": 0.4},
            "centers": [],
            "bounds": [(0, 1.2), (1.2, 2.8)],
            "groups": [g["uid"] for g in groups],
        }
        groups[1]["locked"] = True
        self.assertFalse(
            dynamic_members(
                a, np.array([[1.0, 0.0, 0.0], [1.22, 0.0, 0.0], [2.0, 0.0, 0.0]])
            )
        )
        self.assertFalse(
            dynamic_members(
                a, np.array([[1.7, 0.0, 0.0], [1.45, 0.0, 0.0], [1.0, 0.0, 0.0]])
            )
        )
        self.assertIn(groups[0]["uid"], a.review)
        self.assertEqual(groups[1]["members"], [a.ids[-1]])

    def test_declarations_and_unassigned_fragment_zero(self):
        meta = dm.declarations(
            "%geom\nConstraints { C 1 C } end\nend\n%qmmm QMAtoms {0:1} ActiveAtoms {0 2} end",
            ["C", "H", "H"],
            ["C(2)", "H(0)", "H(4)"],
        )
        self.assertEqual(meta["fragment_input"], [2, None, 4])
        self.assertEqual(
            meta["regions"], {"FROZEN": [1], "ACTIVE": [0, 2], "QM": [0, 1]}
        )
        self.assertEqual(
            [m["indices"] for m in dm.source_groups(meta, "fragment", 3)], [[0], [2]]
        )
        conflict = dm.declarations(
            "%frag\n Definition\n 1 {0 1} end\n 2 {1 2} end\n end\nend", ["C", "H", "H"]
        )
        self.assertFalse(conflict["fragment_input"])
        meta = {
            "residues": [
                {
                    "model": 1,
                    "residue_name": "GLY",
                    "residue": 1,
                    "chain": c,
                    "insertion": i,
                }
                for c, i in (("A", ""), ("B", ""), ("B", "A"))
            ]
        }
        self.assertEqual(len(dm.source_groups(meta, "residue", 3)), 3)
        self.assertEqual(len(dm.source_groups(meta, "residue", 3, "chain")), 2)
