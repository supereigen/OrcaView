"""Click-driven regressions for the generator and the local/SSH boundary."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QMessageBox
from core.cluster import Cluster, SSHProfile
from core.cluster_jobs import Job
from core.ssh_monitor import SSHError
from modules.job_submit import build_dialog
from modules.job_submit.builder import build_bang_line, build_scf_block
from modules.job_submit.memory import parse_inp_to_jobs
from modules.job_submit.test_job_submit import STRUCT, _get_app


class TargetTests(unittest.TestCase):
    def setUp(self):
        _get_app()
        self.callback = Mock()
        self.d = build_dialog(None, STRUCT, run_requested=Mock(), cluster_monitor=self.callback)
        self.addCleanup(self.d.close)

    def test_live_language_switch_preserves_input_and_manual_draft(self):
        from core import i18n
        d = self.d
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("zh_CN", persist=False)
        d._seg_solv_model._btns["SMD"].click()
        d._pick_quick_solvent("THF")
        d._keyword_buttons["EField"].click()
        d._components["EField"][0].setValue(.012)
        d.title_edit.setText("自定义小分子")
        original = d._final_text()
        values = d.collect_settings()
        i18n.set_language("en_US", persist=False)
        self.assertEqual(d.title_edit.text(), "自定义小分子")
        self.assertEqual(d._final_text(), original)
        self.assertEqual(d.collect_settings(), values)
        self.assertEqual(d.windowTitle(), "Create ORCA input")
        self.assertNotRegex(d._mol_badge.text(), "[一-鿿]")
        self.assertNotRegex(d._keyword_buttons["EField"].text(), "[一-鿿]")
        self.assertEqual(d.solvent_combo.currentText(), "THF")
        self.assertEqual(d._keyword_buttons["AutoAux"].text(), "AutoAux")
        draft = d.summary_edit.toPlainText() + "\n# 用户草稿"
        d.summary_edit.setPlainText(draft)
        i18n.set_language("zh_CN", persist=False)
        self.assertEqual(d._keyword_buttons["AutoAux"].text(), "AutoAux")
        self.assertEqual(d.summary_edit.toPlainText(), draft)
        self.assertEqual(d._components["EField"][0].value(), .012)
        self.assertEqual(d.windowTitle(), "创建 ORCA 输入文件")

    def test_incomplete_ssh_warning_switches_language_without_submission(self):
        from core import i18n
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        with patch.object(Cluster, "load", return_value=Cluster(SSHProfile())):
            i18n.set_language("zh_CN", persist=False)
            self.d.target.set_current("ssh", emit=True)
            self.d._seg_queue_mode.set_current("parallel", emit=True)
            self.assertRegex(self.d.target_note.text(), "[一-鿿]")
            i18n.set_language("en_US", persist=False)
            self.assertIn("SSH", self.d.target_note.text())
            self.assertNotRegex(self.d.target_note.text(), "[一-鿿]")
            self.assertEqual(self.d._ssh_batch_note.text(), self.d.target_note.text())
            self.assertTrue(self.d.uses_ssh)
            self.callback.assert_not_called()

    def test_keyword_help_translates_every_entry_without_changing_commands(self):
        from core import i18n
        from .keyword_help_en import KEYWORD_HELP_EN
        from .orca_keywords_help import ORCA_KEYWORDS, filter_orca_keywords

        self.assertEqual({e.keyword for e in ORCA_KEYWORDS}, set(KEYWORD_HELP_EN))
        self.addCleanup(i18n.set_language, i18n.get_language(), persist=False)
        i18n.set_language("en_US", persist=False)
        translated = filter_orca_keywords()
        self.assertEqual(len(translated), len(ORCA_KEYWORDS))
        for raw, entry in zip(ORCA_KEYWORDS, translated):
            self.assertEqual((raw.keyword, raw.insert_text, raw.category, raw.placement),
                             (entry.keyword, entry.insert_text, entry.category, entry.placement))
            self.assertNotRegex(entry.summary + entry.detail, "[一-鿿]")
        self.assertIn("OptTS", [e.keyword for e in filter_orca_keywords("saddle point")])
        self.assertIn("OptTS", [e.keyword for e in filter_orca_keywords("鞍点")])

    def test_gas_phase_click_clears_model_and_advanced_options(self):
        d = self.d
        for model in ("SMD", "CPCM"):
            d._seg_solv_model._btns[model].click()
            d.chk_adv_solv.setChecked(True)
            d.cpcm_eps_spin.setValue(18)
            self.assertIn(model, d._final_text())
            d._seg_solv_model._btns[""].click()
            self.assertEqual(d.solvent_model_combo.currentIndex(), 0)
            self.assertTrue(d._seg_solv_model._btns[""].isChecked())
            self.assertNotIn(model, d._final_text())
            self.assertNotIn("%cpcm", d._final_text().lower())

    def test_keyword_state_roundtrip_and_reset(self):
        d = self.d
        d.extra_kw_edit.setText("printbasis EField QField SmearTemp")
        d._components["EField"][1].setValue(-0.00001)
        d._components["QField"][4].setValue(.001)
        d._smear.setValue(2200)
        d._origin.setCurrentIndex(2)
        self.assertFalse(d._param_rows["EField0"].isHidden())
        self.assertTrue(d._keyword_buttons["PrintBasis"].isChecked())
        d._keyword_buttons["PrintBasis"].click()
        self.assertNotIn("printbasis", d.extra_kw_edit.text())
        output = d._final_text()
        self.assertEqual(output.count("%scf"), 1)
        self.assertNotIn("EField", build_bang_line(d.collect_settings()))
        cfg = parse_inp_to_jobs(output)[0]
        self.assertEqual(cfg["extra_parameters"], d.collect_settings()["extra_parameters"])
        d._reset_defaults()
        self.assertTrue(d._param_rows["EField0"].isHidden())
        d._load_job_into_controls(cfg)
        d._refresh_summary()
        self.assertTrue(d._keyword_buttons["EField"].isChecked())
        self.assertIn("CenterOfNucCharge", d._final_text())
        d._keyword_buttons["EField"].click()
        self.assertTrue(d._param_rows["EField0"].isHidden())
        self.assertNotIn("  EField ", d._final_text())
        self.assertIn("  QField ", d._final_text())

    def test_paste_values_without_leaking_to_simple_keywords(self):
        raw = "SmearTemp 1000 EField 0,0,0.1"
        self.assertNotIn("1000", build_bang_line({"extra_keywords": raw}))
        self.assertIn("  EField 0, 0, 0.1", build_scf_block({}, {"extra_keywords": raw}))
        self.d.extra_kw_edit.setText(raw)
        self.d.extra_kw_edit.editingFinished.emit()
        self.assertEqual(self.d._smear.value(), 1000)
        self.assertEqual(self.d._components["EField"][2].value(), .1)
        self.d.extra_kw_edit.setText("EField 0,0")
        with patch.object(QMessageBox, "warning") as warning:
            self.assertFalse(self.d._validate_all_jobs())
            warning.assert_called_once()

    def test_missing_target_warns_before_file_picker(self):
        d = self.d
        with patch("modules.job_submit.cluster_submit.find_orca_exe", return_value=None), \
                patch.object(Cluster, "load", return_value=Cluster(SSHProfile())), \
                patch.object(QMessageBox, "warning") as warn, \
                patch("PySide6.QtWidgets.QFileDialog.getSaveFileName") as save:
            for target in ("ssh", "local"):
                d.target._btns[target].click()
                self.assertFalse(d.target_note.isHidden())
                d._on_generate(run=True)
            self.assertEqual(warn.call_count, 2)
            save.assert_not_called()

    def test_remote_queue_independent_of_local_and_stops_on_failure(self):
        d = self.d
        config = replace(Cluster.preset(SSHProfile("example.invalid", "tester"), "Slurm"),
                         orca="/opt/orca")
        with tempfile.TemporaryDirectory() as folder, patch.object(Cluster, "load", return_value=config), \
                patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes), \
                patch.object(QMessageBox, "warning") as warn, patch.object(d, "_show_cluster_view"), \
                patch("modules.job_submit.cluster_submit.submit_input",
                      side_effect=[Job("1", "SUBMITTED", "orca"), SSHError("unknown")]) as submit:
            d.target._btns["ssh"].click()
            d._seg_queue_mode._btns["parallel"].click()
            self.assertEqual(d._queue_mode_stack.currentIndex(), 2)
            paths = [Path(folder) / f"{n}.inp" for n in range(3)]
            for path in paths:
                path.write_text("! HF\n$new_job\n! HF\n")
            d._append_pending(paths + paths)
            d._submit_pending()
            self.assertEqual(d._pending, paths[1:])
            self.assertEqual(submit.call_count, 2)
            self.assertIn("$new_job", submit.call_args.args[1])
            warn.assert_called_once()
            d.target._btns["local"].click()
            self.assertEqual(d._queue_mode_stack.currentIndex(), 1)
            d._run_requested.assert_not_called()

    def test_standalone_cluster_batch_without_molecule(self):
        from modules.job_submit.cluster_submit import ClusterBatchPanel
        panel = ClusterBatchPanel(self.callback)
        self.addCleanup(panel.close)
        with patch.object(Cluster, "load", return_value=Cluster(SSHProfile())), \
                patch.object(QMessageBox, "warning") as warn:
            panel._target_changed()
            panel._append_pending([Path("one.inp"), Path("two.inp")])
            panel.pending_list.setCurrentRow(1)
            panel._move_pending(-1)
            self.assertEqual(panel._pending[0].name, "two.inp")
            panel._submit_pending()
            warn.assert_called_once()

    def test_remote_submit_hands_monitor_the_id(self):
        config = replace(Cluster.preset(SSHProfile("example.invalid", "tester"), "Slurm"), orca="/opt/orca")
        with patch.object(Cluster, "load", return_value=config), \
                patch.object(QMessageBox, "exec", return_value=QMessageBox.Yes), \
                patch("modules.job_submit.cluster_submit.submit_input",
                      return_value=Job("91", "SUBMITTED", "orca", "/job", "/job/job.out")):
            self.d.target._btns["ssh"].click()
            self.d._submit_remote([(Path("one.inp"), "! HF")])
            self.callback.assert_called_once_with(config, "/job/job.out", "91")
