# -*- coding: utf-8 -*-
"""ORCA 6 真实输出回归测试：关键解析结果与黄金快照逐项比对。

- ``tests/data/orca6/``：CC BY 4.0 授权、随仓库分发的真实输出（见 ATTRIBUTION.md）；
- ``tests/data/external/ORCA-Database/``：本地扩展数据集（不入库），存在时追加回归，缺失时跳过。

更新快照（确认解析变化符合预期后）：
    set ORCAVIEW_UPDATE_GOLDEN=1 && python -m unittest parsing.test_orca6_regression
"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

import parsing
from core import sniff

_ROOT = Path(__file__).resolve().parents[2] / "tests" / "data"
_BUNDLED = _ROOT / "orca6"
_EXTERNAL = _ROOT / "external" / "ORCA-Database" / "data"
_GOLDEN = _ROOT / "golden_orca6.json"


def _r(v, nd=6):
    return None if v is None else round(float(v), nd)


def summarize(d: dict) -> dict:
    """把解析结果压缩为稳定、可比较的指纹（数量 + 关键数值）。"""
    freqs = d.get("frequencies") or []
    vib = [f for f in freqs if f.get("kind") == "vibration"]
    uv = d.get("uvvis") or []
    thermo = (d.get("thermochemistry") or [None])[0] or {}
    sc = d.get("spin_contamination") or {}
    solv = d.get("solvation") or {}
    cas = d.get("casscf") or {}
    ch = d.get("charges") or {}
    dip = d.get("dipole") or {}
    return {
        "orca_version": d.get("orca_version"),
        "task": d.get("task"),
        "n_atoms": d.get("n_atoms"),
        "multiplicity": d.get("multiplicity"),
        "final_energy": _r(d.get("final_energy"), 8),
        "terminated_normally": d.get("terminated_normally"),
        "n_frames": len(d.get("frames") or []),
        "n_freqs": len(freqs),
        "n_imag": sum(1 for f in freqs if f.get("imaginary")),
        "first_vib": _r(vib[0]["freq"], 2) if vib else None,
        "last_vib": _r(vib[-1]["freq"], 2) if vib else None,
        "n_normal_modes": len(d.get("normal_modes") or []),
        "n_nmr": len(d.get("nmr") or []),
        "n_uvvis": len(uv),
        "first_uv_nm": _r(uv[0]["wavelength_nm"], 2) if uv else None,
        "max_fosc": _r(max((u.get("fosc") or 0.0) for u in uv), 6) if uv else None,
        "n_ecd": len(d.get("ecd") or []),
        "n_irc": len(d.get("irc_points") or []),
        "g_corr": _r(thermo.get("gibbs_corr_eh"), 8),
        "point_group": thermo.get("point_group"),
        "s2": _r(sc.get("s2"), 6),
        "solvent": solv.get("solvent"),
        "solv_e": _r(solv.get("solvation_energy_eh"), 10),
        "cas_e": _r(cas.get("final_energy_eh"), 8),
        "cas_states": len(cas.get("states") or []),
        "n_jobs": len(d.get("jobs") or []),
        "n_mulliken": len(ch.get("mulliken") or []),
        "dipole_debye": _r(dip.get("magnitude_debye"), 5),
        "n_orbital_energies": len(d.get("orbital_energies") or []),
    }


def _cases() -> dict[str, Path]:
    cases = {f"bundled/{p.name}": p for p in sorted(_BUNDLED.glob("*.out"))}
    if _EXTERNAL.is_dir():
        seen: set[int] = set()
        for p in sorted(_EXTERNAL.rglob("output.out")):
            if not p.parent.parent.parent.name.startswith("ORCA_6"):
                continue
            size = p.stat().st_size
            if size in seen:        # 同一案例在多个任务目录中的副本
                continue
            seen.add(size)
            cases[f"external/{p.parent.parent.parent.name}/{p.parent.name}"] = p
    return cases


class Orca6RegressionTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        cls.golden = json.loads(_GOLDEN.read_text(encoding="utf-8")) if _GOLDEN.exists() else {}

    def test_snapshots(self):
        update = bool(os.environ.get("ORCAVIEW_UPDATE_GOLDEN"))
        produced = {}
        for key, path in _cases().items():
            with self.subTest(case=key):
                self.assertEqual(sniff.sniff(str(path)), sniff.KIND_ORCA_OUT)
                got = summarize(parsing.parse_file(path, write_json=False))
                produced[key] = got
                if not update:
                    if key not in self.golden:
                        self.fail(f"缺少黄金快照：{key}（设置 ORCAVIEW_UPDATE_GOLDEN=1 生成）")
                    self.assertEqual(got, self.golden[key])
        if update:
            merged = dict(self.golden)
            merged.update(produced)
            _GOLDEN.write_text(json.dumps(merged, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                               encoding="utf-8")

    def test_bundled_known_values(self):
        h2o = parsing.parse_file(_BUNDLED / "h2o_opt_freq_b3lyp.out", write_json=False)
        self.assertEqual(h2o["orca_version"], "6.1.1")
        self.assertTrue(h2o["converged"])
        self.assertEqual(len(h2o["frequencies"]), 9)
        self.assertEqual(sum(f["imaginary"] for f in h2o["frequencies"]), 0)
        self.assertEqual(h2o["thermochemistry"][0]["symmetry_number"], 2)
        tpe = parsing.parse_file(_BUNDLED / "tpe_meta_cn_tda_camb3lyp.out", write_json=False)
        self.assertEqual(tpe["task"], "tddft")
        self.assertEqual(len(tpe["uvvis"]), len(tpe["ecd"]))
        self.assertGreater(len(tpe["uvvis"]), 5)
        self.assertTrue(all(u["wavelength_nm"] > 100 for u in tpe["uvvis"]))

    @unittest.skipUnless(_EXTERNAL.is_dir(), "本地扩展数据集不存在")
    def test_external_new_sections(self):
        o2 = parsing.parse_file(_EXTERNAL / "ORCA_6.1.1/FREQ/dioxygen_7c8ced194a/output.out",
                                write_json=False)
        self.assertAlmostEqual(o2["spin_contamination"]["s2"], 2.007028, places=6)
        self.assertAlmostEqual(o2["spin_contamination"]["ideal"], 2.0)
        self.assertFalse(o2["spin_contamination"]["contaminated"])
        nmr = parsing.parse_file(_EXTERNAL / "ORCA_6.0.0/NMR/C4H12Si_37db998463/output.out",
                                 write_json=False)
        self.assertEqual(nmr["solvation"]["solvent"], "ACETONITRILE")
        self.assertAlmostEqual(nmr["solvation"]["epsilon"], 36.763)
        self.assertAlmostEqual(nmr["solvation"]["dielectric_energy_eh"], -0.00176508695492)
        cas = parsing.parse_file(_EXTERNAL / "ORCA_6.0.0/SCAN/water_48f9a9bb51/output.out",
                                 write_json=False)["casscf"]
        self.assertEqual([(s["mult"], s["root"]) for s in cas["states"]], [(3, 0), (1, 0), (1, 1)])
        self.assertEqual(cas["n_results"], 122)
        self.assertEqual(len(cas["active_occupations"]), 5)


if __name__ == "__main__":
    unittest.main()
