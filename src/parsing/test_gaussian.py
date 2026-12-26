"""Synthetic records for cross-format reads. No external calculation or software."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from core import sniff
from core.fchk import companion, read_fchk
from core.gaussian_basis import inspect_basis
from core.molden import parse_molden

from . import parse_file
from .structure_formats import parse_structure_text


def field(label, value, kind="I"):
    if not isinstance(value, list):
        return f"{label:<40}   {kind}     {value}\n"
    count, fmt = (6, "12d") if kind == "I" else (5, "16.8E")
    return f"{label:<40}   {kind}   N= {len(value):11d}\n" + "".join(
        "".join(format(v, fmt) for v in value[i : i + count]) + "\n"
        for i in range(0, len(value), count)
    )


def checkpoint(unrestricted=False, core=0, beta=1):
    total = 1 + beta
    return (
        "Test\nSP        "
        + ("UHF" if unrestricted else "RHF")
        + "  STO\n"
        + field("Number of atoms", 1)
        + field("Charge", 0)
        + field("Multiplicity", 2 - beta)
        + field("Number of electrons", total)
        + field("Number of alpha electrons", 1)
        + field("Number of beta electrons", beta)
        + field("Number of basis functions", 4)
        + field("Number of independent functions", 4)
        + field("Atomic numbers", [total + core])
        + field("Nuclear charges", [float(total + core)], "R")
        + field("ECP-RNFroz", [float(core)], "R")
        + field("Current cartesian coordinates", [0.0, 0.0, 0.0], "R")
        + field("Number of contracted shells", 1)
        + field("Number of primitive shells", 1)
        + field("Shell types", [-1])
        + field("Number of primitives per shell", [1])
        + field("Shell to atom map", [1])
        + field("Primitive exponents", [1.0], "R")
        + field("Contraction coefficients", [1.0], "R")
        + field("P(S=P) Contraction coefficients", [1.0], "R")
        + field("Total Energy", -2.85, "R")
        + "".join(
            field(spin + " Orbital Energies", [-0.75, 0.23, 0.25, 0.31], "R")
            + field(spin + " MO coefficients", list(np.eye(4).flat), "R")
            for spin in (["Alpha", "Beta"] if unrestricted else ["Alpha"])
        )
    )


def geom(x=0.0, z=2):
    return f""" Standard orientation:
 ---------------------------------------------------------------
 Center Atomic Atomic Coordinates (Angstroms)
 Number Number Type X Y Z
 ---------------------------------------------------------------
   1    {z}    0   {x:.6f}    0.000000   0.000000
 ---------------------------------------------------------------
"""


def output():
    return (
        """ Entering Gaussian System
 Gaussian 16, Revision C.01,
 #p HF/sto-3g
 ------
 Charge = 0 Multiplicity = 1
 1 alpha electrons 1 beta electrons
"""
        + geom()
        + """ SCF Done: E(RHF) =  -2.8500000 A.U.
 Alpha occ. eigenvalues -- -0.75000
 Alpha virt. eigenvalues -- 0.23000 0.25000 0.31000
 Mulliken charges:
    1
 1 He 0.0000
 Normal termination of Gaussian 16
"""
    )


class FileReads(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))

    def parse(self, text):
        path = self.folder / "one.log"
        path.write_text(text, encoding="utf8")
        self.assertEqual(sniff.sniff(path), sniff.KIND_GAUSSIAN_OUT)
        return parse_file(path, write_json=False, use_cache=False)

    def test_cartesian_connectivity_and_link1_no_guess(self):
        text = """%mem=1GB
#p units=bohr geom=(connectivity)

First title
with a second line

-1 2
C 0 0. 0. 0.
O -1 2. 0. 0.
N 0 0. 2. 0.

1 2 1.5 3 1.0
2
3

--Link1--
#P Geom=AllCheck guess=read

"""
        result = parse_structure_text(text, ".com")
        self.assertEqual((result["charge"], result["multiplicity"]), (-1, 2))
        self.assertAlmostEqual(result["geometry"][1]["x"], 1.058354421806)
        self.assertEqual(result["bonds"], [(0, 1, 1.5), (0, 2, 1.0)])
        self.assertFalse(result["jobs"][1]["geometry"])
        with self.assertRaises(ValueError):
            parse_structure_text("#p Geom=AllCheck\n\n", ".gjf")

    def test_zmat_named_references_negative_variable_and_dummy(self):
        text = "#p hf\n\nt\n\n0 1\nO1\nX 1 1\nH O1 R 2 A\nH 1 R X A 3 -D\n\nVariables:\nR=.958D+00\nA 52.25\nD=180\n"
        atoms = parse_structure_text(text, ".gjf")["geometry"]
        self.assertEqual([a["symbol"] for a in atoms], ["O", "H", "H"])
        a, b, c = np.array([[r[k] for k in "xyz"] for r in atoms])
        self.assertAlmostEqual(np.linalg.norm(b - a), 0.958)
        self.assertAlmostEqual(
            np.rad2deg(np.arccos((b - a) @ (c - a) / 0.958**2)), 104.5
        )
        with self.assertRaises(ValueError):
            parse_structure_text(text.replace("3 -D", "3 -UNSET"), ".gjf")

    def test_numeric_references_and_inline_z_variables(self):
        for case in ("H 1 R 2 A", "H,1,0.96,2,104.52"):
            text = f"#p hf\n\nwater\n\n0 1\nO\nH 1 0.96\n{case}\nVariables:\n R=0.96\nA 104.52\n"
            atoms = parse_structure_text(text, ".gjf")["geometry"]
            a, b, c = np.array([[v[k] for k in "xyz"] for v in atoms])
            self.assertAlmostEqual(np.linalg.norm(c - a), 0.96)
            self.assertAlmostEqual(
                np.degrees(np.arccos((b - a) @ (c - a) / 0.96**2)), 104.52
            )
        text = "#p hf\n\nmixed\n\n0 1\nC 0 0 0 0\nH 0 0 0 1\nH 1 1. 2 105.\n"
        last = parse_structure_text(text, ".com")["geometry"][-1]
        self.assertAlmostEqual(last["z"], np.cos(np.radians(105.0)))

    def test_truncated_properties_stop_at_job_boundary(self):
        first = output().split("    1\n 1 He")[0]
        second = (
            output()
            .replace(" -2.8500000", " -2.9000000")
            .replace("Normal termination", "Error termination")
        )
        result = self.parse(first + " --Link1--\n" + second)
        self.assertEqual(len(result["jobs"]), 2)
        self.assertFalse(result["jobs"][0]["terminated_normally"])
        self.assertFalse(result["terminated_normally"])
        self.assertAlmostEqual(result["final_energy"], -2.9)
        self.assertFalse(result["job_results"][0]["charges"])

    def test_last_geometry_and_separate_spin(self):
        text = output().split(" Normal termination")[0]
        text += " Mulliken atomic spin densities:\n   1\n 1 He 0.1\n"
        result = self.parse(text)
        self.assertEqual(result["charges"]["mulliken"][0]["charge"], 0.0)
        self.assertEqual(result["spin_population"]["mulliken"][0]["spin"], 0.1)
        result = self.parse(text + geom(0.5) + " Error termination\n")
        self.assertFalse(result["charges"])
        self.assertFalse(result["spin_population"])
        self.assertFalse(result["orbital_energies"])
        self.assertIsNone(result["final_energy"])

    def test_unrestricted_sp_core_and_deferred_change(self):
        path = self.folder / "ion.FCHK"
        path.write_text(checkpoint(True, 2, 0), encoding="ascii")
        self.assertEqual(sniff.sniff(path), sniff.KIND_FCHK)
        m = read_fchk(path, frontier_below=0, frontier_above=0)
        self.assertTrue(m.is_unrestricted)
        self.assertEqual(m.symbols, ["Li"])
        self.assertEqual(m.atoms[0].atomic_number, 1)
        self.assertEqual(m.nbf, 4)
        self.assertEqual(sum(o.occupation for o in m.orbitals), 1)
        self.assertLess(inspect_basis(m).require().error, 1.0e-8)
        lazy = next(o for o in m.orbitals if not o.is_loaded)
        path.write_text("changed", encoding="ascii")
        with self.assertRaises(ValueError):
            lazy.transient_coeffs()
        path.write_text(
            checkpoint().replace("P(S=P) Contraction coefficients", "missing"),
            encoding="ascii",
        )
        with self.assertRaises(ValueError):
            parse_molden(path)
        path.write_text(
            checkpoint().replace(field("Charge", 0), field("Charge", 1)),
            encoding="ascii",
        )
        with self.assertRaises(ValueError):
            read_fchk(path)

    def test_companion_rechecks_state_coordinates_and_energy(self):
        data = self.parse(output())
        self.assertFalse(data["is_opt"])
        self.assertAlmostEqual(data["final_energy"], -2.85)
        self.assertEqual(len(data["orbital_energies"]), 4)
        self.assertNotIn("route", data)
        path = self.folder / "one.fch"
        path.write_text(checkpoint(), encoding="ascii")
        self.assertIsNotNone(companion(data["source_path"], data))
        for change in (
            {"multiplicity": 3},
            {"charge": 2},
            {"final_energy": -2.0},
            {"geometry": [{"symbol": "He", "x": 0.5, "y": 0, "z": 0}]},
        ):
            self.assertIsNone(companion(data["source_path"], dict(data, **change)))
        self.assertIsNone(companion(self.folder / "different.log", data))
        self.assertEqual(sniff.sniff(path), sniff.KIND_FCHK)

    def test_frequency_not_an_optimization_and_last_job_boundary(self):
        first = output()
        second = (
            " Link1: Proceeding to internal job step number 2.\n #p freq\n --------\n Charge = 0 Multiplicity = 1\n"
            + geom()
            + """
 SCF Done: E(RHF) =  -2.8499900 A.U.
     1
     A
 Frequencies -- -12.5000
 IR Inten    -- 2.40
 Raman Activ -- 3.50
 Atom  AN   X    Y    Z
 1     2    .21 .35  .76
 Item   Value    Threshold    Converged?
 Maximum Force   0.00000 0.00045 YES
 Optimization completed.
 Temperature   298.150 Kelvin.  Pressure    1.00000 Atm.
 Zero-point correction= 0.02
 Thermal correction to Gibbs Free Energy= 0.01
 Sum of electronic and thermal Enthalpies= -2.80
 Sum of electronic and thermal Free Energies= -2.84
 Error termination
"""
        )
        result = self.parse(first + second)
        self.assertFalse(result["is_opt"])
        self.assertFalse(result["terminated_normally"])
        self.assertTrue(result["jobs"][0]["terminated_normally"])
        self.assertFalse(result["orbital_energies"])
        self.assertEqual(result["charges"], {})
        self.assertEqual(result["frequencies"][0]["intensity"], 2.4)
        self.assertTrue(result["frequencies"][0]["imaginary"])
        self.assertEqual(result["normal_modes"][0]["vectors"], [[0.21, 0.35, 0.76]])
        self.assertEqual(result["raman"][0]["activity"], 3.5)
        self.assertEqual(result["thermochemistry"][0]["gibbs_eh"], -2.84)

    def test_opt_uv_and_nmr(self):
        text = output().replace("#p HF", "#p opt HF").split(" Normal termination")[0]
        table = """ Item   Value   Threshold Converged?
 Maximum Force  .0001 .0003 YES
 RMS Force .00005 .0002 YES
"""
        result = self.parse(
            text
            + table
            + geom(0.1)
            + " SCF Done: E(RHF) = -2.9 A.U.\n"
            + table
            + """
 Optimization completed.
 1 He Isotropic = 58.42 Anisotropy = 10.25
 Excited State   1:   Singlet-A  4.00 eV  310.0 nm  f=0.300 <S**2>=0.000
 Normal termination of Gaussian
"""
        )
        self.assertEqual(len(result["frames"]), 2)
        self.assertEqual(result["opt_curve"]["steps"][1]["energy"], -2.9)
        self.assertEqual(result["uvvis"][0]["fosc"], 0.3)
        self.assertEqual(result["nmr"][0]["isotropic"], 58.42)
