"""Broadening and display coordinates, table identity and selection."""

import unittest
import numpy as np
from PySide6.QtWidgets import QApplication

from . import build_specs
from .optical import UNITS, convert, response
from .plot import broaden

LINES = [(388.0, 0.43), (443.0, 0.105)]


class OpticalTests(unittest.TestCase):
    def test_half_height_and_two_peak_example(self):
        for u, w, center in (("eV", 0.4, 3.0), ("nm", 35.0, 388.0), ("cm⁻¹", 2000.0, 22000.0)):
            for shape in ("gaussian", "lorentzian"):
                pts = convert([center - w / 2, center, center + w / 2], u, "nm")
                np.testing.assert_allclose(
                    response([(pts[1], 1.0)], pts, width=u, fwhm=w, shape=shape),
                    [0.5, 1.0, 0.5],
                    atol=1e-10,
                )
        x = np.linspace(360.0, 480.0, 1201)
        for unit, w, expected in [("nm", 35.0, [388.0, 442.7]), ("eV", 0.40, [388.8])]:
            y = response(LINES, x, width=unit, fwhm=w)
            np.testing.assert_allclose(x[1:-1][(y[1:-1] > y[:-2]) & (y[1:-1] > y[2:])], expected)

    def test_area_and_axis_change(self):
        for shape in ("gaussian", "lorentzian"):
            x, y = broaden(LINES, 360.0, 480.0, n=1201, fwhm=35.0, shape=shape)
            np.testing.assert_allclose(
                response(LINES, x, width="nm", shape=shape, fwhm=35.0), y, rtol=1.0e-12
            )
            y = response(LINES, x, shape=shape)
            for unit in UNITS:
                lines = list(zip(convert([388, 443], "nm", unit), [0.43, 0.105]))
                z = response(lines, convert(x, "nm", unit), display=unit, shape=shape)
                np.testing.assert_allclose(y, z, rtol=1e-12)
                area = response(lines, convert(x, "nm", unit), display=unit, shape=shape, area=True)
                np.testing.assert_allclose(y / y.max(), area / area.max())
            self.assertEqual(response(LINES, [0])[0], 0.0)
        x = np.linspace(1.0, 6.0, 2001)
        from numpy import trapezoid

        self.assertAlmostEqual(trapezoid(response([(3.0, 0.43)], x, display="eV", area=True), x), 0.43)

    def test_named_tables_retain_separate_state_ids(self):
        tables = [
            {"table": i, "rows": [dict(wavelength_nm=430.0 + i, transition="0-1A -> 1-1A", fosc=i / 8)]}
            for i in (1, 2)
        ]
        specs = build_specs({"uvvis_tables": tables})
        self.assertAlmostEqual(specs["UV-Vis · #1"]["peaks"][0][1], 0.125)
        self.assertAlmostEqual(specs["UV-Vis"]["peaks"][0][1], 0.25)
        self.assertEqual(specs["UV-Vis"]["ids"], ["0-1A -> 1-1A"])

    def test_switch_display_retains_parameters_selection_and_export(self):
        from .window import SpectrumWindow

        app = QApplication.instance() or QApplication([])
        inputs = [dict(wavelength_nm=x, fosc=f) for x, f in LINES]
        specs = build_specs(dict(uvvis=inputs, uvvis_soc=inputs))
        window = SpectrumWindow(specs)
        self.addCleanup(window.close)
        window.resize(740, 560)
        window.show()
        app.processEvents()
        plot = window.plot
        plot.select_peak(1)
        self.assertEqual(plot.width_unit, "eV")
        self.assertEqual(plot.display_unit, "nm")
        window.fwhm.setValue(0.325)
        window.display_axis.setCurrentText("cm⁻¹")
        self.assertEqual(plot.selected, 1)
        self.assertEqual(plot.fwhm, 0.325)
        self.assertAlmostEqual(plot.peaks[1][0], 1.0e7 / 443.0)
        self.assertEqual(specs["UV-Vis"]["peaks"], LINES)
        window.width_axis.setCurrentText("nm")
        window.fwhm.setValue(35)
        window.width_axis.setCurrentText("eV")
        self.assertEqual(plot.fwhm, 0.325)
        window.area.setChecked(True)
        window.normalize.setChecked(True)
        self.assertGreater(plot._display_curve()[1].max(), 0.999)
        head, rows = window._optical_export(specs["UV-Vis"], False)
        self.assertIn("broadening_unit", head)
        self.assertEqual(rows[0][2:8], ["cm⁻¹", "eV", 0.325, "gaussian", "unit_area", "global_max"])
        xs, ys, _ = plot._display_curve()
        np.testing.assert_equal(ys, [r[1] for r in rows])
        _, lines = window._optical_export(specs["UV-Vis"], True)
        self.assertEqual(lines[1][5], 0.105)
        self.assertEqual(window.peak_list.table.horizontalHeaderItem(1).text(), "f")
        window.width_axis.setCurrentText("nm")
        self.assertEqual(plot.fwhm, 35)
        self.assertAlmostEqual(plot.stick_range / 1.12, 0.43)
