"""End-to-end wavefunction convention checks, without external calculations."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core.gaussian_basis import inspect_basis
from core.molden import BOHR_TO_ANG, parse_molden, parse_molden_text
from core.test_molden import ambiguous, wave
from vendor.orcaview import iso_native
from vendor.orcaview.gaussian_field import GaussianField
from .basis import MOEvaluator, make_grid


DATA = Path(__file__).resolve().parents[3]/"tests/data"


class Conventions(unittest.TestCase):
    def test_source_title_is_not_a_normalization_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"manual.molden"
            for name in ("water", "water_631g_star", "water_def2tzvpp", "caffeine"):
                text = (DATA/(name+".molden")).read_text()
                _, title = text.split("[Title]",1)
                section = "[Title]"+title.split("[Atoms]",1)[0]
                for replacement in (section, "", "[Title]\nPSI4\n"):
                    path.write_text(text.replace(section, replacement))
                    for lazy in (False, True):
                        m = parse_molden(path, lazy=lazy)
                        loaded = [o.is_loaded for o in m.orbitals]
                        result = inspect_basis(m).require()
                        self.assertEqual(loaded, [o.is_loaded for o in m.orbitals])
                        self.assertLess(result.error, 1.e-6)
                        self.assertEqual(result.convention, "orca")
                        self.assertEqual(result.checked, len(m.orbitals))

    def test_orca_f_components_and_density(self):
        m = parse_molden(DATA/"water_def2tzvpp.molden")
        ev = MOEvaluator(m)
        grid = make_grid(m.coords, padding=4., step=.1)
        for i in (48, 50, 51):
            self.assertAlmostEqual(ev.grid_integral(i, grid), 1., delta=1.e-3)
        if iso_native.available():
            field = GaussianField(m, m.coords/BOHR_TO_ANG, [8,1,1])
            self.addCleanup(field.close)
            origin = np.array([-1.4,-1.6,-1.8])
            pts = (origin + .4*np.indices((9,9,9)).reshape(3,-1).T)*BOHR_TO_ANG
            density = sum(o.occupation*ev.values_at_points(o.index, pts)**2
                          for o in m.orbitals if o.occupation)
            np.testing.assert_allclose(density, field.grid(origin,.4,(9,9,9)).ravel(), atol=1.e-6)

    def test_phase_ambiguity_blocks_both_engines_until_confirmed(self):
        m = parse_molden_text(ambiguous())
        pt = np.array([[BOHR_TO_ANG,0.,0.]])
        with self.assertRaises(ValueError):
            MOEvaluator(m).values_at_points(0,pt)
        if not iso_native.available():
            return
        with self.assertRaises(ValueError):
            GaussianField(m,m.coords,[1])
        values = []
        for name in ("standard","orca"):
            with patch("core.gaussian_basis.preferred", return_value=name):
                ev = MOEvaluator(m)
                g = GaussianField(m,m.coords,[1])
                self.addCleanup(g.close)
                rho = ev.values_at_points(0,pt)[0]**2
                self.assertAlmostEqual(rho,g.grid(np.array([1.,0,0]),.25,(2,2,2))[0,0,0],places=8)
                values.append((rho,g.esp(np.array([[1.,0,0]]))[0]))
        np.testing.assert_allclose(sorted(v[0] for v in values), [.003135,.05664], atol=.00001)
        np.testing.assert_allclose(sorted(v[1] for v in values), [.22308,.26300], atol=.00001)

    def test_quartic_grids_gradients_and_batch(self):
        for flags, count in (("[9G]",9),("",15)):
            form = wave("g 1\n1 1","1 1",flags)
            if flags:
                # Include all nine real harmonics in one orthogonal expansion.
                for j in range(2,count+1):
                    form += f"Ene={j}\nSpin=Alpha\nOccup=0\n{j} 1\n"
            m = parse_molden_text(form)
            ev = MOEvaluator(m)
            grid = make_grid(m.coords, padding=2., step=.14)
            pts = np.array([[.3,-.4,.5],[.2,.3,-.5],[-.7,.11,.24]])
            idx = [0,5,8] if flags else [0]
            grids = ev.values_on_grid_batch(idx,grid)
            for i in idx:
                gradient = ev.gradients_at_points(i,pts)
                numeric = np.array([(ev.values_at_points(i,pts+e)-ev.values_at_points(i,pts-e))
                                    /2.e-5 for e in 1.e-5*np.eye(3)]).T
                np.testing.assert_allclose(gradient,numeric,atol=1.e-7)
                with patch("vendor.orcaview.iso_native.eval_mo_grid_native",return_value=None):
                    slow = ev.values_on_grid(i,grid)
                np.testing.assert_allclose(grids[i],slow,atol=1.e-6)
            if iso_native.available():
                g = GaussianField(m,m.coords,[1])
                self.addCleanup(g.close)
                self.assertAlmostEqual(g.integral,1.,places=9)
