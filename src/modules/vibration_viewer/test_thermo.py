"""振动热化学的数值验证与 ORCA 水分子回归测试。"""
from __future__ import annotations

import math
import unittest
from pathlib import Path

from parsing import parse_file

from .thermo import COMMON_SCALE_FACTORS, ThermoSettings, compute_thermo, scan_temperatures


DATA_DIR = Path(__file__).resolve().parents[3] / "tests" / "data"
R_J_MOL_K = 8.31446261815324
EH_J_MOL = 2_625_499.6394799


class ThermoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.water = parse_file(DATA_DIR / "water_raman.out", write_json=False)
        atoms = cls.water["geometry"]
        cls.symbols = [atom["symbol"] for atom in atoms]
        cls.coords = [[atom[axis] for axis in "xyz"] for atom in atoms]

    def compute(self, settings=None, *wavenumbers):
        frequencies = [
            {"mode": index, "freq": freq, "imaginary": freq < 0.0}
            for index, freq in enumerate(wavenumbers, start=6)
        ]
        return compute_thermo(self.symbols, self.coords, frequencies, settings)

    def test_orca_water_thermochemistry(self):
        reference, = self.water["thermochemistry"]
        # 样例的 1 cm⁻¹ 是纳入振动模式的下限；熵插值的参考频率为 100 cm⁻¹。
        # ORCA 对熵采用 Grimme 准 RRHO，对热振动能采用谐振子。
        settings = ThermoSettings(symmetry_number=2, lowfreq="grimme")
        energy = reference["electronic_energy_eh"]
        result = compute_thermo(self.symbols, self.coords, self.water["frequencies"],
                                settings, electronic_energy_eh=energy)
        self.assertEqual([mode.index for mode in result.modes], [6, 7, 8])
        self.assertFalse(result.linear)
        self.assertEqual(len(result.rot_temperatures_k), 3)
        self.assertAlmostEqual(result.zpe_eh, reference["zpe_eh"], delta=1e-6)
        # U、H 的参考校正量来自两个仅打印至 10⁻⁸ Eh 的能量之差。
        self.assertAlmostEqual(result.u_corr_eh, reference["inner_energy_eh"] - energy,
                               delta=3e-8)
        self.assertAlmostEqual(result.h_corr_eh, reference["enthalpy_corr_eh"], delta=3e-8)
        # T·S 还受坐标及原子质量的取值精度、自由转子平均惯性矩约定影响。
        self.assertAlmostEqual(result.ts_eh, reference["entropy_term_eh"], delta=1e-7)
        self.assertAlmostEqual(result.totals["G"], reference["gibbs_eh"], delta=1e-7)

    def test_frequency_and_zpe_scales(self):
        harmonic = self.compute(None, 500.0, 1500.0)
        scaled = self.compute(ThermoSettings(freq_scale=0.9), 500.0, 1500.0)
        separate = self.compute(ThermoSettings(freq_scale=0.9, zpe_scale=1.1),
                                500.0, 1500.0)
        self.assertAlmostEqual(scaled.zpe_eh, 0.9 * harmonic.zpe_eh)
        self.assertAlmostEqual(separate.zpe_eh, 1.1 * harmonic.zpe_eh)
        self.assertEqual([mode.freq_used for mode in scaled.modes], [450.0, 1350.0])
        self.assertNotEqual(scaled.u_vib, harmonic.u_vib)
        self.assertEqual((separate.u_vib, separate.s_vib, separate.cv_vib),
                         (scaled.u_vib, scaled.s_vib, scaled.cv_vib))

    def test_raise_changes_thermal_terms_and_preserves_zpe(self):
        harmonic = self.compute(ThermoSettings(freq_scale=0.8), 50.0)
        raised = self.compute(ThermoSettings(freq_scale=0.8, lowfreq="raise"), 50.0)
        at_cutoff = self.compute(None, 100.0)
        self.assertEqual(raised.modes[0].freq_used, 100.0)
        self.assertEqual(raised.modes[0].treatment, "提升至截止频率")
        self.assertEqual(raised.zpe_eh, harmonic.zpe_eh)
        self.assertLess(raised.s_vib, harmonic.s_vib)
        self.assertEqual((raised.u_vib, raised.s_vib, raised.cv_vib),
                         (at_cutoff.u_vib, at_cutoff.s_vib, at_cutoff.cv_vib))

    def test_grimme_adjusts_only_entropy(self):
        freq = 5.0
        harmonic = self.compute(None, freq)
        quasi = self.compute(ThermoSettings(lowfreq="grimme"), freq)
        weight = 1.0 / (1.0 + (100.0 / freq)**4)
        h = 6.62607015e-34
        mu = h / (8.0 * math.pi**2 * 2.99792458e10 * freq)
        mu_eff = mu * 1e-44 / (mu + 1e-44)
        q = math.sqrt(8.0 * math.pi**3 * mu_eff * 1.380649e-23 * 298.15 / h**2)
        rotor_entropy = R_J_MOL_K * (0.5 + math.log(q))
        self.assertAlmostEqual(quasi.s_vib, weight * harmonic.s_vib
                               + (1.0 - weight) * rotor_entropy, places=10)
        self.assertLess(quasi.s_vib, harmonic.s_vib)
        self.assertEqual(quasi.modes[0].treatment, "准RRHO")
        self.assertEqual((quasi.zpe_eh, quasi.u_vib, quasi.cv_vib),
                         (harmonic.zpe_eh, harmonic.u_vib, harmonic.cv_vib))

    def test_head_gordon_damps_thermal_energy_and_heat_capacity(self):
        # 参考频率处两种模型的权重各为一半。
        grimme = self.compute(ThermoSettings(lowfreq="grimme"), 100.0)
        hg = self.compute(ThermoSettings(lowfreq="grimme_hg"), 100.0)
        free_rotor_u = 0.5 * R_J_MOL_K * 298.15 / EH_J_MOL
        self.assertAlmostEqual(hg.u_vib, (grimme.u_vib + free_rotor_u) / 2.0, places=14)
        self.assertAlmostEqual(hg.cv_vib, (grimme.cv_vib + 0.5 * R_J_MOL_K) / 2.0,
                               places=12)
        self.assertEqual((hg.zpe_eh, hg.s_vib), (grimme.zpe_eh, grimme.s_vib))

    def test_imaginary_threshold_and_skipped_modes(self):
        frequencies = [
            {"mode": 0, "freq": -25.0, "imaginary": True, "kind": "translation"},
            {"mode": 1, "freq": 25.0, "imaginary": False, "kind": "rotation"},
            {"mode": 2, "freq": -0.0009, "imaginary": True},
            {"mode": 6, "freq": -10.0, "imaginary": True},
            {"mode": 7, "freq": -20.0, "imaginary": True},
            {"mode": 8, "freq": 30.0, "imaginary": True},
        ]
        result = compute_thermo(self.symbols, self.coords, frequencies,
                                ThermoSettings(imag_as_real_below=20.0, freq_scale=0.5))
        self.assertEqual([mode.index for mode in result.modes], [6, 7, 8])
        self.assertEqual(result.n_ignored_imag, 2)
        converted, *ignored = result.modes
        self.assertEqual((converted.freq_input, converted.freq_used, converted.treatment),
                         (-10.0, 5.0, "虚频按实频"))
        for mode in ignored:
            self.assertEqual(mode.treatment, "忽略（虚频）")
            self.assertEqual((mode.freq_used, mode.zpe_eh, mode.u_eh, mode.s_j_mol_k,
                              mode.cv_j_mol_k), (0.0,) * 5)
        real = self.compute(None, 5.0)
        self.assertEqual((result.zpe_eh, result.u_vib, result.s_vib, result.cv_vib),
                         (real.zpe_eh, real.u_vib, real.s_vib, real.cv_vib))
        self.assertEqual(self.compute(None, -10.0).n_ignored_imag, 1)

    def test_concentration_standard_state(self):
        gas = self.compute(None, 500.0)
        solution = self.compute(ThermoSettings(concentration_molar=1.0), 500.0)
        solution_at_2atm = self.compute(ThermoSettings(concentration_molar=1.0,
                                                      pressure_atm=2.0), 500.0)
        expected_g_shift = R_J_MOL_K * 298.15 * math.log(24.4654)
        self.assertAlmostEqual((solution.g_corr_eh - gas.g_corr_eh) * EH_J_MOL,
                               expected_g_shift, delta=0.01)
        self.assertAlmostEqual(expected_g_shift / 4184.0, 1.89, delta=0.01)
        self.assertAlmostEqual(298.15 * (gas.s_trans - solution.s_trans),
                               expected_g_shift, delta=0.01)
        self.assertEqual(solution.h_corr_eh, gas.h_corr_eh)
        self.assertEqual(solution.g_corr_eh, solution_at_2atm.g_corr_eh)

    def test_linear_molecule_and_symmetry(self):
        atoms = ["O", "C", "O"]
        # 倾斜并平移分子轴，检验主惯性矩不依赖于坐标系。
        coords = [[3.0 - 1.16, -2.0, 1.0 - 1.16], [3.0, -2.0, 1.0],
                  [3.0 + 1.16, -2.0, 1.0 + 1.16]]
        result = compute_thermo(atoms, coords, [], ThermoSettings(symmetry_number=2))
        unsymmetrized = compute_thermo(atoms, coords, [])
        self.assertTrue(result.linear)
        self.assertAlmostEqual(result.moments_amu_a2[0], 0.0, places=10)
        self.assertAlmostEqual(result.moments_amu_a2[1], 2 * 15.999 * 2 * 1.16**2)
        self.assertAlmostEqual(result.moments_amu_a2[1], result.moments_amu_a2[2])
        self.assertEqual(len(result.rot_temperatures_k), 1)
        self.assertAlmostEqual(result.u_rot, R_J_MOL_K * 298.15 / EH_J_MOL)
        self.assertAlmostEqual(result.cv_rot, R_J_MOL_K)
        self.assertAlmostEqual(unsymmetrized.s_rot - result.s_rot, R_J_MOL_K * math.log(2))
        self.assertTrue(self.compute(ThermoSettings(linear=True)).linear)

    def test_single_atom_and_spin(self):
        result = compute_thermo(["H"], [[3.0, 1.0, -2.0]], [],
                                ThermoSettings(spin_multiplicity=2), 0.0)
        self.assertAlmostEqual(result.mass_amu, 1.008)
        self.assertFalse(result.linear)
        self.assertEqual(result.moments_amu_a2, (0.0,) * 3)
        self.assertEqual(result.rot_temperatures_k, ())
        self.assertEqual((result.u_rot, result.s_rot, result.cv_rot), (0.0,) * 3)
        self.assertEqual((result.zpe_eh, result.u_vib, result.s_vib, result.cv_vib), (0.0,) * 4)
        self.assertEqual((result.u_elec, result.cv_elec), (0.0,) * 2)
        self.assertAlmostEqual(result.s_elec, R_J_MOL_K * math.log(2))
        self.assertAlmostEqual(result.h_corr_eh, 2.5 * R_J_MOL_K * 298.15 / EH_J_MOL)
        self.assertEqual(result.totals["H"], result.h_corr_eh)

    def test_temperature_scan_and_summary_rows(self):
        settings = ThermoSettings(symmetry_number=2)
        temperatures = [350.0, 250.0, 350.0]
        results = scan_temperatures(self.symbols, self.coords, self.water["frequencies"],
                                    settings, temperatures)
        self.assertEqual([result.settings.temperature for result in results], temperatures)
        self.assertEqual(settings.temperature, 298.15)
        self.assertEqual(results[0], results[2])
        self.assertGreater(results[0].h_corr_eh, results[1].h_corr_eh)
        self.assertEqual(results[0].totals, {"U": None, "H": None, "G": None})
        rows = results[0].summary_rows()
        self.assertEqual(rows[0], ("零点能 ZPE", "16.200 kcal/mol", "0.025816 Eh"))
        self.assertEqual(len(rows), 11)
        self.assertTrue(rows[-1][1].endswith("J/(mol·K)"))
        self.assertEqual(COMMON_SCALE_FACTORS[0], ("不缩放", 1.0, ""))

    def test_large_harmonic_exponent_and_invalid_settings(self):
        cold = self.compute(ThermoSettings(temperature=1.0), 3000.0)
        self.assertGreater(cold.zpe_eh, 0.0)
        self.assertEqual((cold.u_vib, cold.s_vib, cold.cv_vib), (0.0,) * 3)
        for settings, label in (
            (ThermoSettings(temperature=0.0), "温度"),
            (ThermoSettings(pressure_atm=-1.0), "压力"),
            (ThermoSettings(concentration_molar=0.0), "标准态浓度"),
            (ThermoSettings(freq_scale=float("nan")), "频率校正因子"),
            (ThermoSettings(lowfreq="unknown"), "低频处理方式"),
            (ThermoSettings(symmetry_number=0), "转动对称数"),
            (ThermoSettings(spin_multiplicity=2.5), "自旋多重度"),
        ):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, label):
                self.compute(settings, 500.0)


class IsotopeMassTests(unittest.TestCase):
    def test_explicit_masses_change_inertia_and_entropy(self):
        symbols = ["O", "H", "H"]
        coords = [[0.0, 0.0, 0.117], [0.0, 0.757, -0.468], [0.0, -0.757, -0.468]]
        freqs = [{"mode": 6, "freq": 1600.0}, {"mode": 7, "freq": 3650.0}, {"mode": 8, "freq": 3750.0}]
        h2o = compute_thermo(symbols, coords, freqs, ThermoSettings(symmetry_number=2))
        d2o = compute_thermo(symbols, coords, freqs, ThermoSettings(symmetry_number=2),
                             masses=[15.995, 2.014, 2.014])
        self.assertAlmostEqual(d2o.mass_amu, 15.995 + 2 * 2.014, places=6)
        self.assertGreater(d2o.s_rot, h2o.s_rot)
        self.assertGreater(d2o.s_trans, h2o.s_trans)


if __name__ == "__main__":
    unittest.main()
