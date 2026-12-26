"""Analytic and mock tests. Never run user programs in this suite."""

import os
from pathlib import Path
from dataclasses import replace
import tempfile
import unittest
from unittest.mock import patch
from concurrent.futures import CancelledError

import numpy as np
from core import esp
from core.cancellation import cancellation_scope
from core.volume import CubeError, parse_cube
from vendor.orcaview.grid import Grid
from vendor.orcaview import publication
from vendor.orcaview.esp_surface import density_surface, cube_grid, samples, potential, recolor
from . import esp_field as field
from .surfaces import molecular_surface, write_gaussian_cube, _extract_charge_array


class ChargeTests(unittest.TestCase):
    def test_sign_units_symmetry_and_far_field(self):
        pts = np.array([[0.0, 0.0, esp.BOHR], [1.0, 0.0, 0.0], [0.0, 1.0e6, 0.0]])
        for sign in (1.0, -1.0):
            v = esp.point_potential(pts, [[0, 0, 0]], [sign])
            np.testing.assert_allclose(v[:2], [sign, sign * esp.BOHR], atol=2.0e-12)
            self.assertAlmostEqual(v[2] * (1.0e6 / esp.BOHR), sign, places=9)
        v = esp.point_potential(pts, [[-1.0, 0, 0], [1.0, 0, 0]], [0.4, -0.4])
        self.assertAlmostEqual(v[0], 0.0, places=14)
        self.assertLess(abs(v[2] * 1.0e6), 1.0e-8)

    def test_cta_and_counterion(self):
        # Synthetic atom counts and explicit charge model. No real wavefunction is used.
        syms = ["C"] * 19 + ["H"] * 42 + ["N"]
        xyz = np.arange(186).reshape(62, 3) * 0.08
        with self.assertRaises(ValueError):
            field.empirical(syms, xyz, field.Request(net=1))
        with self.assertRaises(ValueError):
            field.empirical(syms + ["Br"], np.vstack([xyz, [20, 0, 0]]), field.Request(net=0))
        with self.assertRaises(ValueError):
            field.empirical(["Ag"], np.zeros((1, 3)), field.Request(net=0))
        with self.assertRaises(ValueError):
            field.empirical(["H"], np.zeros((1, 3)), field.Request())
        with self.assertRaises(ValueError):
            esp.charges(np.zeros(62), syms, 1)
        cta = esp.charges(np.full(62, 1 / 62), syms, 1)
        self.assertAlmostEqual(
            esp.point_potential([[1e7, 0, 0]], xyz, cta)[0] * 1.0e7 / esp.BOHR, 1.0, places=5
        )
        with self.assertRaises(ValueError):
            field.build(syms, xyz, "coarse", None, None, field.Request(mode="auto"))

    def test_complete_numbering_and_rounding(self):
        for base in (0, 1):
            data = [
                dict(index=i + base, element=s, charge=q)
                for i, (s, q) in enumerate(zip("OHH", [-0.8, 0.4, 0.4]))
            ]
            expected = [-0.8, 0.4, 0.4]
            self.assertEqual(_extract_charge_array(data, 3).tolist(), expected)
            self.assertEqual(esp.charges(data[::-1], "OHH", 0).tolist(), expected)
            for bad in (
                data[1:],
                data[1:] + [data[-1]],
                [dict(data[0], index=9)] + data[1:],
                [dict(data[0], element="N")] + data[1:],
                [dict(data[0], charge=np.nan)] + data[1:],
            ):
                with self.assertRaises(ValueError):
                    esp.charges(bad, "OHH", 0)
            data = [dict(row, decimals=3) for row in data]
            data[0]["charge"] = -0.799
            esp.charges(data, "OHH", 0)
            with self.assertRaises(ValueError):
                esp.charges(data, "OHH", 1)

    def test_esp_midtones_and_neutral_are_shared_by_the_legend(self):
        from vendor.orcaview.colormap import get_esp_lut, map_esp_range, esp_palette

        values = np.array([-.03, -.015, -.0075, 0., .0075, .015, .03])
        original = values.copy()
        scale = esp.scale(values, mode="fixed", limits=(-.03, .03))
        for key in ("bwr", "turbo"):
            colors = map_esp_range(values, scale.low, scale.high, get_esp_lut(key))
            legend = esp_palette(scale, key)
            np.testing.assert_allclose(legend[[0,64,96,128,160,192,256]], colors, atol=1.e-6)
            np.testing.assert_allclose(colors[::-1], map_esp_range(values,-.03,.03,get_esp_lut(key+"_r")))
            self.assertGreater(colors[0,0], .85)
            self.assertGreater(colors[-1,2], .85)
            self.assertGreater(np.min(colors.max(1)), .8)
            if key == "bwr":
                np.testing.assert_equal(colors[3], [1.,1.,1.])
                self.assertGreater(colors[1,0] - colors[1,2], .55)
                self.assertGreater(colors[5,2] - colors[5,0], .55)
                for half in (colors[:4], colors[3:][::-1]):
                    self.assertTrue(np.all(np.diff(half @ np.array([.2126,.7152,.0722])) > 0))
        np.testing.assert_equal(values, original)

    def test_lut_sign_range_and_noise(self):
        from vendor.orcaview.colormap import map_esp_range

        for v in (
            [0.01, 0.03, 0.07],
            [-0.02, -0.03, -0.01],
            [-0.02, 0.005, 0.008],
            [0.012] * 3,
            [1.0e-14, -1.0e-14, 0],
        ):
            s = esp.scale(v)
            rgb = map_esp_range(v, s.low, s.high)
            self.assertTrue(np.isfinite(rgb).all())
            if min(v) > 0:
                self.assertEqual(s.low, 0.0)
                self.assertTrue(np.all(rgb[:, 2] >= rgb[:, 0]))
            if max(v) < 0:
                self.assertEqual(s.high, 0.0)
                self.assertTrue(np.all(rgb[:, 0] >= rgb[:, 2]))
        self.assertTrue(esp.scale([1.0e-14, -1.0e-14]).flat)
        self.assertEqual(esp.tick(0.015), "0.015")
        self.assertEqual(esp.tick(-0.0), "0")
        np.testing.assert_equal(map_esp_range([0.0], -0.03, 0.005), [[1.0, 1.0, 1.0]])
        self.assertLess(esp.scale([-0.002, 0.004]).high, 0.015)
        self.assertAlmostEqual(esp.scale([-0.4, 0.01, 0.02], [0.001, 0.994, 0.005]).clipped, 0.006)
        self.assertAlmostEqual(esp.ISO / esp.BOHR**3, 0.00674833, places=7)


class GridTests(unittest.TestCase):
    def test_inset_bounds_signs_and_safe_contour(self):
        from vendor.orcaview.colormap import ESP_COLORMAPS, get_esp_lut, map_esp_range
        s = esp.scale([-.01235, .0, .09047], mode="inset")
        self.assertEqual((s.low, s.high), (-.012, .0878))
        for lo, hi in ((-.03, .04), (.05, .051), (-.05, -.025), (-.00001, .00002)):
            a, b = esp.inset_limits(lo, hi)
            self.assertTrue(lo < a < b < hi)
            for key in ESP_COLORMAPS:
                lut = get_esp_lut(key)
                rev = get_esp_lut(key+"_r")
                np.testing.assert_array_equal(lut, rev[::-1])
                rgb = map_esp_range([lo, a, b, hi], a, b, rev)
                np.testing.assert_allclose(rgb[[0,3]], rgb[[1,2]], atol=1.e-12)
        data = np.full((7,7,7), .0011)
        data[3,3,3] = 1.
        self.assertGreater(esp.density_level(data, automatic=True), .0011)
        self.assertEqual(esp.density_level(data, .001), .001)
        with self.assertRaises(ValueError):
            density_surface(data, Grid(np.zeros(3), .2, data.shape), .001)
        with self.assertRaises(ValueError):
            esp.density_level(np.ones((3,3,3)), automatic=True)

    def test_affine_gradient_and_coverage(self):
        axes = np.array([[0.12, 0.18, 0], [-0.17, 0.09, 0.04], [0.02, 0, -0.19]])
        shape = (35, 35, 35)
        grid = Grid(origin=-np.array([17, 17, 17]) @ axes, step=0.18, axes=axes, shape=shape)
        pts = grid.world(np.indices(shape).reshape(3, -1).T)
        density = np.exp(-np.sum(pts**2, axis=1) * 1.2).reshape(shape)
        coefs = np.array([0.1, -0.2, 0.3])
        values = (pts @ coefs).reshape(shape)
        mesh = density_surface(density, grid, 0.2)
        v = mesh["vertices"]
        self.assertGreater(np.min((mesh["vertex_normals"] * v).sum(1)), 0.95)
        np.testing.assert_allclose(samples(values, grid, v), v @ coefs, rtol=0, atol=2.0e-6)
        with self.assertRaises(ValueError):
            samples(values, grid, np.array([[100.0, 0, 1]]))
        with self.assertRaises(ValueError):
            density_surface(density, grid, 1.0e-8)
        potential(mesh, samples(values, grid, v))
        old = mesh["esp_values"].copy()
        recolor(mesh, "fixed", (-0.015, 0.015))
        np.testing.assert_array_equal(old, mesh["esp_values"])
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "rotated.cube"
            write_gaussian_cube(p, ["Ag"], [[0, 0, 0]], grid, values)
            c = parse_cube(p)
            np.testing.assert_allclose(cube_grid(c).axes, axes, atol=1e-9)
            self.assertEqual(c.role, "esp")
            with self.assertRaises(CubeError):
                c.check(["Ag"], [[0, 0, 0.1]], "esp")
            with self.assertRaises(CubeError):
                c.check(["Ag"], [[0, 0, 0]], "density")
            p.write_text(p.read_text() + " 1.0")
            with self.assertRaises(CubeError):
                parse_cube(p)

    def test_same_model_export_and_cube_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            pos = np.array([[0, 0, 0], [0.75, 0, 0.58], [-0.75, 0, 0.58]])
            w = ["O", "H", "H"]
            result = molecular_surface(
                w,
                pos,
                "esp",
                quality="coarse",
                charges={"nbo": [-0.8, 0.4, 0.4]},
                request=field.Request(mode="nbo", net=0),
            )
            p = Path(td) / "sample.cube"
            with patch.object(field, "locate", side_effect=AssertionError("No new quantum calculation")):
                field.export(result, p)
            q = parse_cube(p)
            q.check(w, pos, "esp")
            v = samples(q.datasets[0], cube_grid(q), result["vertices"])
            self.assertLess(np.max(abs(v - result["esp_values"])), 0.0015)
            self.assertFalse(result["real_density"])

    def test_real_grid_pair_and_roles(self):
        with tempfile.TemporaryDirectory() as td:
            d, p = Path(td) / "d.cube", Path(td) / "p.cube"
            for n, file in ((21, d), (32, p)):
                g = Grid(origin=np.full(3, -3.0), shape=(n, n, n), step=6 / (n - 1))
                xyz = g.world(np.indices(g.shape).reshape(3, -1).T)
                values = np.exp(-2 * np.sum(xyz**2, axis=1)) if file == d else xyz[:, 0] * 0.01
                write_gaussian_cube(
                    file,
                    ["H"],
                    [[0, 0, 0]],
                    g,
                    values,
                    comment1="Total electron density" if file == d else "Electrostatic potential",
                )
            q = field.Request(mode="cube", density=str(d), field=str(p))
            result = field.build(["H"], np.zeros((1, 3)), "coarse", {}, None, q)
            np.testing.assert_allclose(result["esp_values"], result["vertices"][:, 0] * 0.01, atol=1.0e-6)
            with self.assertRaises(CubeError):
                field.build(["H"], np.zeros((1, 3)), "coarse", {}, None, replace(q, density=str(p)))
            from .field_cache import SurfaceSession
            session = SurfaceSession()
            session.store("water", result)
            cached = session.restore("water")
            np.testing.assert_array_equal(cached["field"].datasets[0], result["field"].datasets[0])
            np.testing.assert_array_equal(cached["esp_values"], result["esp_values"])
            digest = p.stat()
            p.write_bytes(p.read_bytes().replace(b"Hydrogen", b"hydrogen")[:-1]+b" ")
            os.utime(p, ns=(digest.st_atime_ns, digest.st_mtime_ns))
            self.assertIsNone(session.restore("water"))
            session.clear()


class ToolTests(unittest.TestCase):
    def test_staging_original_names_and_vpot_guard(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            for name in (
                "mol.gbw",
                "mol.densities",
                "mol.densitiesinfo",
                "orca_plot" + (".exe" if os.name == "nt" else ""),
            ):
                (base / name).write_bytes(b"demo")
            req = field.Request(mode="quantum", tool=td)
            tool = field.locate(base / "mol.gbw", req)
            with field.staged(tool) as work:
                self.assertTrue((work / "mol.densitiesinfo").exists())
                with patch.object(field, "_checked", return_value=""):
                    (work / "values.dat").write_text("1\n0 0 1 42\n")
                    with self.assertRaises(ValueError):
                        field.vpot_points(tool, work, np.array([[0.0, 0.0, esp.BOHR]]))

                def bad(*args):
                    (work / "values.dat").write_text("1\n1 1 1 42\n")

                with patch.object(field, "_checked", side_effect=bad):
                    with self.assertRaises(ValueError):
                        field.vpot_points(tool, work, np.array([[0.0, 0.0, esp.BOHR]]))
            (base / "mol.scfp").write_bytes(b"test")
            new = field.locate(base / "mol.gbw", req)
            self.assertTrue(new.revisions[-1][0].endswith("mol.scfp"))
            (base / "mol.scfp").write_bytes(b"modified")
            with self.assertRaises(ValueError):
                with field.staged(new):
                    self.fail()
            import sys

            with self.assertRaises(ValueError):
                field._checked([sys.executable, "-c", "exit(2)"], base)
            with self.assertRaises(ValueError):
                field._checked([sys.executable, "-c", "import time;time.sleep(1)"], base, timeout=0.05)


@unittest.skipUnless(os.name == "nt", "Bundled Windows CPU renderer")
class RayTests(unittest.TestCase):
    def test_tiles_coverage_and_cancellation(self):
        v = np.array([[-0.8, -0.8, 0], [0.8, -0.8, 0], [0, 0.8, 0]])
        faces = np.array([[0, 1, 2]])
        scene = publication.Scene(
            [
                (v, faces, None, np.array([1.0, 0.0, 0.0]), 0.5, -1.0, 1.0, 0.0),
                (v + [0, 0, -0.2], faces, None, np.array([0.0, 0.0, 1.0]), 0.5, -1.0, 1.0, 0.0),
            ],
            np.array([-1, 1, 0, 2, 0, 0, 0, -2, 0, 0, 0, 2, 0, 0, 1, 0]),
            [0, 0, 1, 1],
            (1, 1, 1),
        )
        a, _ = publication.render(scene, 96, 96, 4, True, tile=16, workers=2)
        b, _ = publication.render(scene, 96, 96, 4, True, tile=37, workers=1)
        np.testing.assert_array_equal(a, b)
        self.assertEqual(int(a[48, 48, 3]), 191)
        self.assertGreater(a[48, 48, 0], a[48, 48, 2])
        self.assertEqual(a[0, 0, 3], 0)
        stop = []
        with self.assertRaises(CancelledError):
            with cancellation_scope(lambda: bool(stop)):
                publication.render(scene, 100, 100, 4, True, tile=8, workers=1, progress=stop.append)

    def test_lighting_and_adaptive_coverage_are_tile_independent(self):
        from .geometry import icosphere
        v, faces = icosphere(2)
        v = np.asarray(v, dtype=np.float32)
        f = np.asarray(faces, dtype=np.int32)
        parts = [(v*.62, f, v, np.array([.1, .3, .9]), 1., .35, 60., 8.),
                 (v*.22+[.54, .22, .51], f, v, np.array([.9, .3, .1]), .70, .25, 38., 4.)]
        scene = publication.Scene(parts, np.array([-1, 1, 0, 2, 0, 0, 0,-2,0, 0,0,60, -.4,.65,.8,0]),
                                  [0,0,1,3], (1.,1.,1.))
        updates = []
        a, _ = publication.render(scene, 112, 112, 16, True, updates.append, tile=16, workers=3)
        b, _ = publication.render(scene, 112, 112, 16, True, tile=37, workers=1)
        np.testing.assert_array_equal(a, b)
        self.assertEqual(updates, sorted(updates))
        self.assertLess(max(updates), 100.)
        self.assertGreaterEqual(max(updates), 95.)
        self.assertTrue((a[37:75, 37:75, 3] == 255).all())
        self.assertEqual(a[0, 0, 3], 0)
        self.assertTrue(((a[:,:,3] > 0) & (a[:,:,3] < 255)).any())
        self.assertGreater(np.std(a[32:80, 32:80, 2]), 3.)
        c, _ = publication.render(scene, 112, 112, 16, False, tile=33, workers=1)
        opacity = a[...,3:4].astype(float)/255.
        merged = a[...,:3]*opacity+255.*(1.-opacity)
        self.assertLessEqual(abs(merged-c[...,:3]).max(), 1.5)

    def test_illustration_alpha_and_old_renderer_guard(self):
        from unittest.mock import patch
        from .geometry import icosphere
        from vendor.orcaview.lighting import SURFACE_STYLE_PRESETS
        from vendor.orcaview.colormap import get_esp_lut
        lut = get_esp_lut("primary_r")
        np.testing.assert_allclose(lut[::128], [[0, 0, 1], [1, 1, 1], [1, 0, 0]])
        v, f = icosphere(3)
        v = np.asarray(v, dtype=np.float32)
        c = np.tile([.2, .4, .8], (len(v), 1))
        camera = np.array([-1,1,0,2,0,0,0,-2,0,0,0,60,-.4,.65,.8,0])
        for style, amount in (("esp_clear_rim", .26), ("esp_deep_glass", .7)):
            cfg = SURFACE_STYLE_PRESETS[style]
            flags = 10 | (cfg["esp_profile"] << 4)
            part = (v*.88, f, v, c, amount, .1, 75., float(flags))
            scene = publication.Scene([part], camera, [0,0,1,3], (1.,1.,1.))
            scene.materials = np.tile([1.,0.,cfg["outline"],1.], (4,1))
            with patch.object(publication, "library", return_value=object()):
                with self.assertRaises(RuntimeError):
                    publication.render(scene, 96, 96, 4, True)
            im, _ = publication.render(scene, 96, 96, 4, True, workers=1)
            self.assertEqual(im[1, 1, 3], 0)
            self.assertGreater(im[48, 48, 3], 0)
            self.assertGreater(int(im[48, 86, 3]) - int(im[48, 48, 3]), 45)
            straight = im[..., :3].astype(float)
            alpha = im[..., 3:] / 255.
            white, _ = publication.render(scene, 96, 96, 4, False, workers=1)
            self.assertLessEqual(np.abs(straight*alpha+255.*(1-alpha)-white[..., :3]).max(), 1.6)
            scene.materials[2, 3] = 0
            flat, _ = publication.render(scene, 96, 96, 4, True, workers=1)
            self.assertAlmostEqual(float(flat[48, 48, 3]), amount*255, delta=1.)
            self.assertAlmostEqual(float(flat[48, 86, 3]), amount*255, delta=1.)

    def test_esp_fill_light_and_alpha_leave_orbitals_independent(self):
        from .geometry import icosphere
        v, faces = icosphere(3)
        v = np.asarray(v,dtype=np.float32)
        f = np.asarray(faces,dtype=np.int32)
        camera = np.array([-1,1,0,2,0,0,0,-2,0,0,0,60,-.4,.65,.8,0])
        colors = np.where(v[:,0:1]<0, [.94,.04,.07], [.04,.12,.95])

        def render(flags, alpha, transparent):
            part = (v*.82,f,v,colors,alpha,.07,32.,float(flags))
            scene = publication.Scene([part],camera,[0,0,1,3],(1.,1.,1.))
            return publication.render(scene,96,96,4,transparent,workers=1)[0]

        lit = render(10,1.,True)
        left, right = lit[29:67,18:41,:3],lit[29:67,56:78,:3]
        self.assertGreater(float(left[:,:,0].mean())-float(left[:,:,2].mean()),110.)
        self.assertGreater(float(right[:,:,2].mean())-float(right[:,:,0].mean()),110.)
        self.assertGreater(np.percentile(lit[23:73,23:73,:3].max(axis=2),5),135)
        other = render(8,1.,True)
        self.assertFalse(np.array_equal(lit, other))
        front = render(10,.64,True)
        opaque_bg = render(10,.64,False)
        a = front[...,3:4].astype(float)/255.
        self.assertTrue(.55 < a[48,48,0] < .8)
        self.assertEqual(front[0,0,3],0)
        self.assertLessEqual(abs(front[...,:3]*a+255.*(1.-a)-opaque_bg[...,:3]).max(),1.5)

    def test_clipped_single_translucent_layer_preserves_unlit_color(self):
        v = np.array([[-1,-1,0],[1,-1,0],[1,1,0],[-1,1,0]], dtype="f4")
        f = np.array([[0,1,2],[0,2,3]],dtype="i")
        front = (v+[0,0,.5], f, None, np.array([.25,.5,.75]), .6, -1., 16., 11.)
        behind = (v, f, None, np.array([.9,.01,.1]), 1., -1., 16., 11.)
        scene = publication.Scene([front, behind], np.array(
            [-1,1,0,2,0,0,0,-2,0,0,0,80,0,0,1,0]), [0,0,1,1], (1.,1.,1.))
        a,_ = publication.render(scene,96,96,4,True)
        self.assertTrue((a[:,:,3] == 153).all())
        np.testing.assert_allclose(a[49,49,:3],[64,128,191],atol=1.)
        scene.plane = [0,0,1,.25]
        b,_ = publication.render(scene,96,96,4,True)
        self.assertTrue((b[:,:,3] == 255).all())
        self.assertGreater(b[49,49,0], b[49,49,2])
