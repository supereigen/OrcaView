"""Offline submission tests. All SSH operations are replaced by test doubles."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from dataclasses import replace
import base64
import re

from core.cluster import Cluster, submit_input
from core.esd_input import prepare, dependencies
from core.ssh_monitor import SSHProfile, SSHError


PHOS = """! PBE0 def2-SVP ESD(PHOSP)
%tddft
 NRoots 5
 IRoot 1
 DoSOC true
end
%esd
 GSHessian "gs.hess"
 TSHessian "ts.hess"
 DELE 17320
end
* xyz 0 1
H 0 0 0
H 0 0 0.74
*
"""
HESSIAN = """$orca_hessian_file
$hessian
6
$atoms
2
H 1 0 0 0
H 1 0 0 1.3984
$end
"""


class EsdInputTests(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.target = self.base / "h2.inp"
        for name in ("gs.hess", "ts.hess"):
            (self.base / name).write_text(HESSIAN, encoding="utf8")
        self.config = replace(
            Cluster.preset(SSHProfile("example.invalid", "test"), "Slurm"), orca="/opt/orca"
        )

    def test_required_fields_and_geometry(self):
        self.assertEqual(prepare(PHOS, self.target), (PHOS, ""))
        for src, dst in (
            ("DoSOC true", ""),
            ("IRoot 1", ""),
            ("DELE 17320", "# DELE 124"),
            ("ts.hess", "absent.hess"),
            ("0.74", "1.5"),
            ("H 0 0 0.74", "N 0 0 0.74"),
        ):
            with self.subTest(src=src), self.assertRaises(ValueError):
                prepare(PHOS.replace(src, dst), self.target)

    def test_vg_and_ah_have_different_dependencies(self):
        src = PHOS.replace("PHOSP", "FLUOR").replace('TSHessian "ts.hess"', "HessFlag VG")
        self.assertEqual(len(dependencies(src, self.target)[0]), 1)
        with self.assertRaises(ValueError):
            prepare(src.replace("VG", "AH"), self.target)
        changed = src.replace("VG", 'AH\n ESHessian "ts.hess"')
        self.assertEqual(prepare(changed, self.target)[0], changed)

    def test_no_implicit_local_upload_even_when_the_file_exists(self):
        with patch("core.cluster.execute") as command, self.assertRaises(ValueError):
            submit_input(self.config, PHOS, "local", target=self.target)
        command.assert_not_called()
        refs, _ = dependencies(PHOS, self.target, True)
        (self.base / "gs.hess").write_text("changed", encoding="utf8")
        with patch("core.cluster.execute") as command, self.assertRaises(ValueError):
            submit_input(self.config, PHOS, "local", target=self.target, dependencies=refs)
        command.assert_not_called()

    def test_explicit_dependencies_and_remote_checks_precede_scheduler(self):
        data = PHOS.replace("ts.hess", "/scratch/ts file.hess")
        refs, _ = dependencies(data, self.target, True)
        program, extra = prepare(data, self.target, refs)
        self.assertIn('GSHessian "ov_esd_1.hess"', program)
        self.assertIn("test -f '/scratch/ts file.hess'", extra)
        encoded = extra.split("<<'OV_HESS_END'\n")[1].partition("OV_HESS_END")[0]
        self.assertEqual(base64.b64decode(encoded), (self.base / "gs.hess").read_bytes())

        def send(_profile, text):
            self.assertLess(text.index("exit 73"), text.rindex("sbatch"))
            nonce = re.search(r"OV_DIR_(\w+)", text)[1]
            return f"OV_DIR_{nonce}\n/scratch/monitored\nSubmitted batch job 132\n"

        with patch("core.cluster.execute", side_effect=send) as command:
            job = submit_input(self.config, data, "local", target=self.target, dependencies=refs)
            self.assertEqual(job.id, "132")
            command.assert_called_once()

    def test_remote_missing_never_retries(self):
        source = PHOS.replace("gs.hess", "/scratch/gs.hess").replace("ts.hess", "/scratch/ts.hess")
        refs, _ = dependencies(source, self.target, True)
        with (
            patch("core.cluster.execute", side_effect=SSHError("test")) as command,
            self.assertRaises(SSHError),
        ):
            submit_input(self.config, source, "x", target=self.target, dependencies=refs)
        command.assert_called_once()
