# -*- coding: utf-8 -*-
"""界面质量棘轮：未翻译中文与硬编码颜色只减不增（见 tools/ui_audit.py）。"""
from __future__ import annotations

import json
import unittest

import ui_audit


class UiAuditRatchetTests(unittest.TestCase):
    def test_no_regression_against_baseline(self):
        self.assertTrue(ui_audit.BASELINE.exists(), "缺少 tools/ui_audit_baseline.json")
        baseline = json.loads(ui_audit.BASELINE.read_text(encoding="utf-8"))
        problems = ui_audit.compare(ui_audit.collect(), baseline)
        self.assertEqual(problems, [], "\n".join(problems))

    def test_scanner_rules(self):
        import tempfile
        from pathlib import Path
        src = ('"""模块说明"""\nfrom core.i18n import tr\n'
               'a = tr("已翻译")\nb = "未翻译"\nc = {"键": 1}\nd = "#FF0000"\n')
        with tempfile.TemporaryDirectory(dir=ui_audit.SRC) as td:
            p = Path(td) / "sample_mod.py"
            p.write_text(src, encoding="utf-8")
            self.assertEqual(ui_audit.scan_file(p), (1, 1))


if __name__ == "__main__":
    unittest.main()
