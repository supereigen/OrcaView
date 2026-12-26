"""Regression coverage for grouped assignments, restored inputs and replacement consent."""

import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch, Mock

import numpy as np
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox
from PySide6.QtCore import QTimer

from core import i18n
from core.job_files import reserve, snapshot
from . import mixed_basis as mix
from .builder import build_custom_basis_block, build_geometry, build_multi_job_input, patch_restored
from .basis_advice import effective, issues
from .memory import parse_inp_to_jobs
from .subdialogs import CustomBasisDialog
from .templates import sanitize_jobs_for_template
from .test_job_submit import _get_app
from . import build_dialog

AG = {
    "symbols": ["Ag", "Ag", "C"],
    "coords": np.array([[0.0, 0.0, 0.0], [2.0, 0.0, 0.0], [0.0, 0.0, 3.0]]),
    "atom_groups": {"metal": {"atoms": [0, 1]}},
}


class RuleTests(unittest.TestCase):
    def test_counts_precedence_conflicts(self):
        entry = {"atom_index": 1, "basis": "def2-TZVP", "ecp": "def2-ECP"}
        groups = effective(AG["symbols"], [entry])
        self.assertEqual(sum(issues("6-31G*", groups, "6.1")[0].values()), 1)
        full = [entry, {"elements": ["Ag"], "basis": "def2-SVP", "ecp_mode": "auto"}]
        self.assertFalse(issues("6-31G*", effective(AG["symbols"], full), "6.1")[0])
        res = mix.resolve(full, AG["symbols"])
        actual = mix.materialize(res, AG["symbols"], "6-31G*")
        self.assertEqual([v[3] for v in actual], [2, 1, 0])
        shared = [entry, dict(mode="group", group="metal", indices=[0, 1], basis="def2-QZVP")]
        self.assertTrue(mix.resolve(shared, AG["symbols"], structure=AG).problems)
        self.assertEqual(len(mix.resolve([entry, entry], AG["symbols"]).atoms), 1)
        self.assertEqual(mix.numbers("1, 3, 2-3", 3), [0, 1, 2])
        for raw in ["0", "1--3", "3-2", "1,5", "x"]:
            with self.assertRaises(ValueError):
                mix.numbers(raw, 3)

    def test_ecp_modes_custom_blocks_and_template(self):
        rules = [
            dict(mode="element", elements=["Ag"], basis="def2-TZVP", ecp_mode="auto"),
            dict(mode="atom", indices=[1], members=["Ag"], basis="custom", ecp_mode="none"),
        ]
        self.assertIn('NewECP Ag "def2-ECP" end', build_custom_basis_block(rules))
        text = "\n".join(build_geometry(dict(custom_basis=rules), AG))
        self.assertEqual(text.count("DelECP"), 1)
        self.assertNotIn("NewECP", text)
        self.assertNotIn("ECP", build_custom_basis_block([dict(rules[0], ecp_mode="inherit")]))
        self.assertIn('NewECP Ag "SDD" end', build_custom_basis_block([dict(element="Ag", ecp="SDD")]))
        self.assertTrue(mix.resolve([dict(rules[0], ecp_mode="manual")]).problems)
        self.assertEqual(len(sanitize_jobs_for_template([dict(custom_basis=rules)])[0]["custom_basis"]), 1)
        bse = "Ag 0\nSP 1 1.00\n2.0D+0 .55 .1\n****"
        converted = build_custom_basis_block([dict(element="Ag", raw_basis=bse)])
        self.assertIn("S 1", converted)
        self.assertIn("P 1", converted)
        self.assertNotIn("****", converted)
        self.assertEqual(mix.definition("%basis\nNewGTO Ag\nS 1\n1 1.2 1\nend\nend", ["Ag"]), "S 1\n1 1.2 1")
        for bad in [
            "Ag 0\nK 1 1.00\n1. 1.\n****",
            "S 1\n1 -2 1",
            "D 2\n1 1 1",
            "S 1\n1 1 NaN",
            "end",
            "%basis\nfoo\nend",
        ]:
            with self.assertRaises(ValueError):
                mix.definition(bad, ["Ag"])
        with self.assertRaises(ValueError):
            mix.definition(bse, ["C"])

    def test_restore_and_chain(self):
        inp = '! HF def2-SVP\n%basis\nNewGTO Ag "def2-TZVP" end # keep\nend\n%unknown 17 end\n* xyz 0 1\nAg 0 0 0 NewGTO "other" end # atom 1\nAg 1 0 0\nC 0 0 3\n*\n$new_job\n! PBE0 def2-SVP\n'
        first, second = parse_inp_to_jobs(inp)
        self.assertEqual(len(first["custom_basis"]), 2)
        after = dict(
            first,
            custom_basis=[first["custom_basis"][0], dict(atom_index=0, basis="def2-QZVP", ecp_mode="none")],
        )
        text = patch_restored(inp, 0, first, after, 3)
        self.assertIn('Ag 0 0 0  NewGTO "def2-QZVP" end  DelECP', text)
        self.assertNotIn('"other"', text)
        self.assertIn("# keep", text)
        self.assertIn("# atom 1", text)
        self.assertIn("%unknown 17 end", text)
        self.assertTrue(text.endswith("$new_job\n! PBE0 def2-SVP\n"))
        with self.assertRaises(ValueError):
            build_multi_job_input(
                [first, dict(second, inherit_geometry=True, custom_basis=after["custom_basis"])], AG
            )
        with self.assertRaises(ValueError):
            patch_restored(inp.replace('NewGTO "other" end', "NewGTO S 1 1 0 0 end"), 0, first, after, 3)

    def test_group_identity_and_order(self):
        row = dict(mode="group", group="metal", indices=[0, 1], signature=mix.signature(AG), basis="def2-SVP")
        config = dict(custom_basis=[row])
        self.assertFalse(mix.summary_error(config, AG, 0, "6.1"))
        self.assertTrue(mix.summary_error(config, dict(AG, atom_groups={}), 0, "6.1"))
        self.assertTrue(mix.summary_error(config, dict(AG, coords=AG["coords"][[1, 0, 2]]), 0, "6.1"))

    def test_confirmation_bound_to_exact_output(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "work.inp"
            output = path.with_suffix(".out")
            output.write_text("old")
            approval = snapshot(path)
            with self.assertRaises(OSError):
                with reserve(path, approval):
                    self.assertFalse(output.exists())
                    raise OSError("launch")
            self.assertEqual(output.read_text(), "old")
            output.write_text("changed")
            with self.assertRaises(FileExistsError):
                with reserve(path, approval):
                    self.fail("stale approval")
            with reserve(path, snapshot(path)):
                output.write_text("new")
            self.assertEqual(next((Path(td) / ".OrcaView-history").rglob("work.out")).read_text(), "changed")


class WidgetTests(unittest.TestCase):
    def test_grouped_draft_pick_and_reopen(self):
        _get_app()
        structure = dict(symbols=["C"] * 40, coords=np.zeros((40, 3)))
        d = CustomBasisDialog(structure, pick_atoms=lambda **kw: None)
        self.addCleanup(d.close)
        d.segment.set_current("atom", emit=True)
        d._set_ids(list(range(20)))
        d.basis.setEditText("def2-TZVPP")
        d.pick.click()
        d.segment.set_current("element", emit=True)
        d.segment.set_current("atom", emit=True)
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        d._ok()
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(len(d.entries()), 1)
        clone = CustomBasisDialog(structure, d.entries())
        self.addCleanup(clone.close)
        self.assertEqual(clone.table.rowCount(), 2)
        self.assertEqual(clone.table.item(0, 1).text(), "20")
        self.assertEqual(clone.basis.currentText(), "def2-TZVPP")
        clone.basis.setEditText("custom")
        clone.reject()
        self.assertEqual(clone.entries()[0]["basis"], "def2-TZVPP")

    def test_edited_restored_dialog_and_saved_input_agree(self):
        _get_app()
        text = '! HF def2-SVP\n%basis\nNewGTO Ag "def2-TZVP" end # original\nend\n%unknown 17 end\n* xyz 0 1\nAg 0 0 0 NewGTO "other" end # keep\nAg 2 0 0\nC 0 0 3\n*\n'
        d = build_dialog(None, dict(AG, restored_input=text))
        self.addCleanup(d.close)

        def update(editor):
            editor._select(1)
            editor.basis.setEditText("def2-QZVP")
            editor._ok()
            return editor.result()

        with patch.object(CustomBasisDialog, "exec", update):
            d._open_custom_basis()
        final = d._final_text()
        self.assertIn('NewGTO "def2-QZVP"', final)
        self.assertIn("# keep", final)
        self.assertIn("%unknown 17 end", final)
        self.assertEqual(final.strip(), d.summary_edit.toPlainText().strip())
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.inp"
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(p), "")):
                d._on_generate()
            self.assertEqual(p.read_text(encoding="utf-8").strip(), final.strip())

    def test_confirm_and_cancel_do_not_start_jobs(self):
        app = _get_app()
        callback = Mock()
        d = build_dialog(None, AG, run_requested=callback)
        self.addCleanup(d.close)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "job.inp"
            p.write_text("previous")
            p.with_suffix(".out").write_text("old")

            # Ownership probing now continues on a worker. Respond when Qt actually
            # displays confirmation, not after an assumed number of milliseconds.
            watcher=QTimer(d)
            watcher.setInterval(12)
            choice=False
            def answer():
                yes=choice
                dialog = app.activeModalWidget()
                if isinstance(dialog, QMessageBox):
                    for btn in dialog.buttons():
                        if dialog.buttonRole(btn) == (
                            QMessageBox.AcceptRole if yes else QMessageBox.RejectRole
                        ):
                            watcher.stop()
                            btn.click()
                            return

            with (
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(p), "")),
                patch.object(d, "_target_available", return_value=True),
            ):
                watcher.timeout.connect(answer)
                watcher.start()
                d._on_generate(run=True)
                callback.assert_not_called()
                self.assertEqual(p.read_text(), "previous")
                choice=True
                watcher.start()
                d._on_generate(run=True)
                callback.assert_called_once()
                self.assertTrue(callback.call_args.kwargs["overwrite"])
