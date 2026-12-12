import unittest
from unittest.mock import patch

from . import forcefield
from .model import Atom, Structure


class OptimizationTests(unittest.TestCase):
    def setUp(self):
        self.mol = Structure([Atom("H", 0, 0, 0), Atom("H", .7, 0, 0)])

    def test_unconverged_native(self):
        with patch("vendor.orcaview.ff_native.is_available", return_value=True), \
             patch("vendor.orcaview.ff_native.optimize_native", return_value={
                 "coords": [[0, 0, 0], [.71, 0, 0]], "engine": "OV_UFF",
                 "converged": False, "iterations": 2}) as call:
            out = forcefield.optimize(self.mol, max_iters=2)
        self.assertEqual(call.call_args.kwargs["max_iterations"], 2)
        self.assertEqual(out.optimization_report, ("OV_UFF", False, 2))
        self.assertIn("OV_UFF", forcefield.optimization_status(out))
        self.assertEqual(self.mol.atoms[1].x, .7)

    def test_fallback_reports_actual_method(self):
        with patch.object(forcefield, "_optimize_ov_native", side_effect=ValueError), \
             patch.object(forcefield, "_optimize_rdkit", side_effect=ImportError):
            out = forcefield.optimize(self.mol, indices=[1], max_iters=1)
        self.assertEqual(out.optimization_report, ("HARMONIC", False, 1))
        self.assertIn("HARMONIC", forcefield.optimization_status(out))
        self.assertEqual(out.atoms[0].x, 0)
