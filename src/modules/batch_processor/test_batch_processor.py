# -*- coding: utf-8 -*-
from __future__ import annotations
import tempfile
import unittest
from pathlib import Path
from . import batch_rewrite_inputs


class BatchProcessorTests(unittest.TestCase):
    def test_batch_rewrite_inp(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "in.inp"
            src.write_text("! B3LYP def2-SVP\n%pal nprocs 4 end\n%maxcore 1000\n* xyz 0 1\nO 0 0 0\n*\n",
                           encoding="utf-8")
            out_dir = Path(td) / "out"
            res = batch_rewrite_inputs([src], nprocs=12, maxcore_mb=2500,
                                       replace_from="def2-SVP", replace_to="def2-TZVP",
                                       output_dir=out_dir)
            self.assertTrue(res[0].ok)
            txt = Path(res[0].path).read_text(encoding="utf-8")
            self.assertIn("def2-TZVP", txt)
            self.assertIn("nprocs 12", txt)
            self.assertIn("%maxcore 2500", txt)


if __name__ == "__main__":
    unittest.main()
