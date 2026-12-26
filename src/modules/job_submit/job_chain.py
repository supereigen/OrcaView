"""Load job steps, switch the active step and apply chain presets."""
from __future__ import annotations

from core.i18n import tr
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QTableWidgetItem, QMessageBox
import copy
from .data import DEFAULT_BASIS, OPT_PRESET_THRESHOLDS, method_is_composite
from .form_rules import TASK_KEYWORDS, _OPT_TASKS


class JobChainMixin:
    def _update_chain_controls(self) -> None:
        self.btn_remove_job.setEnabled(len(self._jobs) > 1)
        self._inherit_geom_row.setVisible(self._active_job_idx > 0)

    def _load_job_into_controls(self, cfg: dict) -> None:
        """将指定任务配置字典回填到左侧 5 个标签页控件（不触发中间预览覆盖）。"""
        self._syncing_controls = True
        try:
            self._select_task_by_key(str(cfg.get("task") or "sp"))
            self.title_edit.setText(str(cfg.get("title") or ""))
            self.inherit_geom_check.setChecked(bool(cfg.get("inherit_geometry", True)))

            opt_mode = str(cfg.get("opt") or "none")
            self._opt_base_preset = opt_mode if opt_mode in OPT_PRESET_THRESHOLDS else "none"
            oi = self.opt_combo.findData(opt_mode)
            self.opt_combo.setCurrentIndex(max(0, oi))
            self._fill_opt_tolerances(OPT_PRESET_THRESHOLDS[self._opt_base_preset])
            oc = cfg.get("opt_custom") or {}
            ovr_keys = cfg.get("opt_custom_overrides")
            for k, w in self._opt_tol_widgets.items():
                if k in oc and (ovr_keys is None or k in ovr_keys):
                    w.setValue(float(oc[k]))
            active_ovr = self._sync_opt_tol_highlights()

            self.recalc_hess_spin.setValue(int(cfg.get("recalc_hess") or 0))
            mi_cfg = int(cfg.get("geom_maxiter") or 0)
            self.geom_maxiter_spin.setValue(mi_cfg if mi_cfg > 0 else self._default_geom_maxiter)
            self.geom_maxstep_spin.setValue(float(cfg.get("geom_maxstep") or 0.0))
            self.geom_trust_spin.setValue(float(cfg.get("geom_trust") or 0.0))
            self.geom_step_combo.setCurrentIndex(max(0, self.geom_step_combo.findData(cfg.get("geom_step") or "")))
            self.geom_update_combo.setCurrentIndex(max(0, self.geom_update_combo.findData(cfg.get("geom_update") or "")))
            self.geom_coordsys_combo.setCurrentIndex(max(0, self.geom_coordsys_combo.findData(cfg.get("geom_coordsys") or "")))
            ih_val = cfg.get("geom_inhess") or ""
            self.geom_inhess_combo.setCurrentIndex(max(0, self.geom_inhess_combo.findData(ih_val)))
            self.geom_inhess_name_edit.setText(str(cfg.get("geom_inhess_name") or ""))
            self._inhess_file_row.setVisible(ih_val == "Read")
            self.geom_numhess_check.setChecked(bool(cfg.get("geom_numhess", False)))
            self.opt_h_check.setChecked(bool(cfg.get("optimize_hydrogens", False)))
            self.freeze_h_check.setChecked(bool(cfg.get("freeze_hydrogens", False)))
            self.hybrid_hess_edit.setText(str(cfg.get("hybrid_hess_atoms") or ""))
            self.ts_mode_edit.setText(str(cfg.get("ts_mode") or ""))

            self.freq_temp_spin.setValue(float(cfg.get("freq_temp") or 298.15))
            self.freq_press_spin.setValue(float(cfg.get("freq_pressure") or 1.0))
            self.freq_scale_spin.setValue(float(cfg.get("freq_scale") or 1.0))
            self.freq_cutoff_spin.setValue(float(cfg.get("freq_cutoff") or 0.0))
            self.freq_qrrho_combo.setCurrentIndex(max(0, self.freq_qrrho_combo.findData(cfg.get("freq_qrrho") or "")))
            self.mass2016_check.setChecked(bool(cfg.get("mass2016", False)))

            has_task_adv = bool(
                cfg.get("title")
                or cfg.get("coord_mode") == "int"
                or cfg.get("symmetry")
                or (opt_mode not in ("", "none"))
                or bool(active_ovr)
                or int(cfg.get("recalc_hess") or 0) > 0
                or float(cfg.get("geom_maxstep") or 0.0) > 0
                or abs(float(cfg.get("geom_trust") or 0.0)) > 1e-9
                or cfg.get("geom_step") or cfg.get("geom_update")
                or cfg.get("geom_coordsys") or cfg.get("geom_inhess")
                or cfg.get("geom_numhess") or cfg.get("optimize_hydrogens") or cfg.get("freeze_hydrogens")
                or cfg.get("hybrid_hess_atoms") or cfg.get("ts_mode")
                or float(cfg.get("freq_cutoff") or 0.0) > 0
                or cfg.get("freq_qrrho") or cfg.get("mass2016")
                or int(cfg.get("tddft_iroot") or 0) > 0 or int(cfg.get("tddft_maxdim") or 0) > 0
                or cfg.get("tddft_triplets") or cfg.get("tddft_donto")
                or int(cfg.get("irc_maxiter") or 0) > 0 or cfg.get("irc_direction") or cfg.get("irc_inithess")
                or int(cfg.get("neb_nimages") or 0) > 0 or cfg.get("neb_preopt_ends")
            )
            has_method_adv = bool(
                cfg.get("ref_type") or cfg.get("relativistic") or cfg.get("finite_nucleus")
                or cfg.get("pno_level") or cfg.get("ri_approx") or cfg.get("autoaux")
                or (cfg.get("scf") not in (None, "", "none"))
                or cfg.get("grid") or int(cfg.get("scf_maxiter") or 0) > 0
                or cfg.get("scf_strategy") or cfg.get("scf_guess")
                or cfg.get("broken_sym") or cfg.get("stability_check")
            )
            has_solv_adv = bool(
                float(cfg.get("cpcm_epsilon") or 0.0) > 0
                or float(cfg.get("cpcm_refrac") or 0.0) > 0
                or cfg.get("cpcm_draco")
            )
            has_res_adv = bool(
                cfg.get("print_basis") or cfg.get("print_mos")
                or cfg.get("keep_dens") or cfg.get("output_aim")
                or cfg.get("pop_hirshfeld") or cfg.get("pop_chelpg") or cfg.get("pop_mayer") or cfg.get("pop_npa")
                or str(cfg.get("extra_keywords") or "").strip()
                or str(cfg.get("extra_blocks") or "").strip()
            )
            self.chk_adv_task.setChecked(has_task_adv)
            self._task_adv_panel.setVisible(has_task_adv)
            self.chk_adv_method.setChecked(has_method_adv)
            self._method_adv_panel.setVisible(has_method_adv)
            self.chk_adv_solv.setChecked(has_solv_adv)
            self._solv_adv_box.setVisible(has_solv_adv)
            self.chk_adv_res.setChecked(has_res_adv)
            self._res_adv_box.setVisible(has_res_adv)

            self.tddft_iroot_spin.setValue(int(cfg.get("tddft_iroot") or 0))
            self.tddft_maxdim_spin.setValue(int(cfg.get("tddft_maxdim") or 0))
            self.tddft_triplets_check.setChecked(bool(cfg.get("tddft_triplets", False)))
            self.tddft_donto_check.setChecked(bool(cfg.get("tddft_donto", False)))

            self.irc_maxiter_spin.setValue(int(cfg.get("irc_maxiter") or 0))
            self.irc_dir_combo.setCurrentIndex(max(0, self.irc_dir_combo.findData(cfg.get("irc_direction") or "")))
            self.irc_hess_combo.setCurrentIndex(max(0, self.irc_hess_combo.findData(cfg.get("irc_inithess") or "")))

            self.neb_end_edit.setText(str(cfg.get("neb_end_xyz") or ""))
            self.neb_nimages_spin.setValue(int(cfg.get("neb_nimages") or 0))
            self.neb_preopt_check.setChecked(bool(cfg.get("neb_preopt_ends", False)))

            self.ref_type_combo.setCurrentIndex(max(0, self.ref_type_combo.findData(cfg.get("ref_type") or "")))
            self.rel_combo.setCurrentIndex(max(0, self.rel_combo.findData(cfg.get("relativistic") or "")))
            self.finite_nuc_check.setChecked(bool(cfg.get("finite_nucleus", False)))
            self.pno_combo.setCurrentIndex(max(0, self.pno_combo.findData(cfg.get("pno_level") or "")))
            self.ri_combo.setCurrentIndex(max(0, self.ri_combo.findData(cfg.get("ri_approx") or "")))
            self.autoaux_check.setChecked(bool(cfg.get("autoaux", False)))

            self.cpcm_eps_spin.setValue(float(cfg.get("cpcm_epsilon") or 0.0))
            self.cpcm_refrac_spin.setValue(float(cfg.get("cpcm_refrac") or 0.0))
            self.cpcm_draco_check.setChecked(bool(cfg.get("cpcm_draco", False)))

            self.scf_maxiter_spin.setValue(int(cfg.get("scf_maxiter") or 0))
            self.scf_strategy_combo.setCurrentIndex(max(0, self.scf_strategy_combo.findData(cfg.get("scf_strategy") or "")))
            sg_val = cfg.get("scf_guess") or ""
            self.scf_guess_combo.setCurrentIndex(max(0, self.scf_guess_combo.findData(sg_val)))
            self.moinp_edit.setText(str(cfg.get("moinp_file") or ""))
            self._moinp_row.setVisible(sg_val == "MORead")
            self.broken_sym_edit.setText(str(cfg.get("broken_sym") or ""))
            self.stability_check.setChecked(bool(cfg.get("stability_check", False)))

            self.print_level_combo.setCurrentIndex(max(0, self.print_level_combo.findData(cfg.get("print_level") or "")))
            self._constraints = list(cfg.get("constraints") or [])
            self.constraints_label.setText(
                tr("已设 {n} 条约束").format(n=len(self._constraints))
                if self._constraints else tr("未设置")
            )
            self._scan = copy.deepcopy(cfg.get("scan"))
            if self._scan:
                kind = {"D": tr("二面角"), "A": tr("键角"), "B": tr("键长")}.get(
                    self._scan.get("kind", "D"), "D"
                )
                atoms = " ".join(str(a + 1) for a in self._scan.get("atoms", []))
                self.scan_label.setText(
                    tr("{kind} 原子 {atoms} · {s}→{e} × {n} 步").format(
                        kind=kind, atoms=atoms,
                        s=self._scan.get("start"), e=self._scan.get("end"),
                        n=self._scan.get("steps"),
                    )
                )
            else:
                self.scan_label.setText(tr("未定义"))

            self.nroots_spin.setValue(int(cfg.get("nroots") or 10))
            self.tda_check.setChecked(bool(cfg.get("tda", False)))

            self.charge_spin.setValue(int(cfg.get("charge") or 0))
            self.mult_spin.setValue(max(1, int(cfg.get("mult") or 1)))
            self._select_method_by_name(str(cfg.get("method") or "B3LYP"))
            self.method_options.set_config(cfg)
            di = self.dispersion_combo.findData(cfg.get("dispersion") or "")
            self.dispersion_combo.setCurrentIndex(max(0, di))

            basis = cfg.get("basis") or DEFAULT_BASIS
            if basis:
                self._select_basis_by_name(basis)
            self._refresh_version_constraints(allow_fallback=False)
            self.def2j_check.setChecked(bool(cfg.get("def2j", False)))
            self._aux_basis = str(cfg.get("aux_basis") or "")
            self._aux_auto = cfg.get("aux_auto", "aux_basis" not in cfg)
            self.aux_label.setText(self._aux_basis or tr("未指定"))
            self._custom_basis = copy.deepcopy(cfg.get("custom_basis") or [])
            from .mixed_basis import summary
            self.custom_label.setText(summary(self._custom_basis, self.structure["symbols"]))

            sm = str(cfg.get("solvent_model") or "")
            self._seg_solv_model.set_current(sm, emit=False)
            smi = self.solvent_model_combo.findData(sm)
            self.solvent_model_combo.setCurrentIndex(max(0, smi))
            if cfg.get("solvent"):
                sv_txt = str(cfg["solvent"]).strip()
                si = self.solvent_combo.findText(sv_txt)
                if si >= 0:
                    self.solvent_combo.setCurrentIndex(si)
                else:
                    self.solvent_combo.setEditText(sv_txt)
            self._sync_quick_solvent_chips()
            self._refresh_solvent_card_meta()

            scfi = self.scf_combo.findData(cfg.get("scf") or "none")
            self.scf_combo.setCurrentIndex(max(0, scfi))
            sc = cfg.get("scf_custom") or {}
            self.scf_etol.setValue(float(sc.get("etol", 1e-6)))
            self.scf_rtol.setValue(float(sc.get("rtol", 1e-7)))
            self.scf_diis.setValue(float(sc.get("diis", 1e-5)))
            self.scf_maxdisk.setValue(int(sc.get("maxiter", cfg.get("scf_maxiter") or 0)))
            self.scf_extra.setValue(float(sc.get("extra", 0)))
            gi = self.grid_combo.findData(cfg.get("grid") or "")
            self.grid_combo.setCurrentIndex(max(0, gi))

            cm = "int" if cfg.get("coord_mode") == "int" else "xyz"
            self._seg_coord.set_current(cm, emit=False)
            self.rb_int.setChecked(cm == "int")
            self.rb_none.setChecked(cm != "int")
            symi = self.symmetry_combo.findData(cfg.get("symmetry") or "")
            self.symmetry_combo.setCurrentIndex(max(0, symi))

            self.nprocs_spin.setValue(max(1, int(cfg.get("nprocs") or self._default_nprocs)))
            if cfg.get("maxcore"):
                self.maxcore_spin.setValue(int(cfg["maxcore"]))
            self._restore_keyword_options(cfg)
            self.extra_blocks_edit.setPlainText(str(cfg.get("extra_blocks") or ""))

            # 同步可见性状态
            self._refresh_task_method_templates(cfg.get("task") or "optfreq")
            self._on_method_changed()
            self._on_task_changed()
            self._on_scf_changed()
            self._on_opt_changed()
        finally:
            self._syncing_controls = False
        self._update_chain_controls()
        self._update_mol_badge()
        self._update_mem_hint()
        self._validate_basis_covers()

    def _on_job_selected(self, idx: int) -> None:
        if self._syncing_controls or idx < 0 or idx >= len(self._jobs):
            return
        if idx == self._active_job_idx:
            return
        self._sync_active_job()
        self._active_job_idx = idx
        self._parsed_controls = None
        self._load_job_into_controls(self._jobs[idx])
        if self._echo_baseline is not None:
            self._echo_baseline = self.collect_settings()
        self._refresh_summary()

    def _add_chained_job(self) -> None:
        if any(not issue.warning for issue in self.summary_edit.issues):
            return
        self._sync_active_job()
        original = self.summary_edit.toPlainText() if self._summary_user_edited else None
        prev = copy.deepcopy(self._jobs[-1])
        next_task = "sp" if prev.get("task") in _OPT_TASKS or prev.get("task") in ("freq", "numfreq") else "freq"
        prev["task"] = next_task
        prev["task_keyword"] = TASK_KEYWORDS.get(next_task, "")
        prev["title"] = f"Step {len(self._jobs) + 1}: {prev['task_keyword'] or 'SP'}"
        prev["inherit_geometry"] = True
        prev["recalc_hess"] = 0
        prev["opt"] = "none"
        prev["constraints"] = []
        prev["scan"] = None
        self._jobs.append(prev)
        self._active_job_idx = len(self._jobs) - 1
        self._rebuild_job_selector()
        self._load_job_into_controls(prev)
        if original:
            from .builder import build_multi_job_summary
            extra = build_multi_job_summary(self._jobs, self.n_atoms,
                                            compact=self.chk_compact.isChecked()).rsplit("$new_job", 1)[-1]
            self._write_preview(original.rstrip() + "\n\n$new_job" + extra)
            self._parsed_controls = None
            self._refresh_version_marks()
            self._echo_baseline = self.collect_settings()
        else:
            self._force_refresh()

    def _remove_current_job(self) -> None:
        if len(self._jobs) <= 1 or any(not issue.warning for issue in self.summary_edit.issues):
            return
        original = None
        if self._summary_user_edited:
            from .builder import _JOB_BOUNDARY, _COORD_HEADER
            parts = _JOB_BOUNDARY.split(self.summary_edit.toPlainText())
            idx = self._active_job_idx
            if (len(parts) != 2*len(self._jobs)-1
                    or (self._verbatim_input and idx == 0 and not _COORD_HEADER.search(parts[2]))):
                QMessageBox.warning(self, tr("请核对原文"), tr("请在原文中调整任务和继承的坐标。"))
                return
            if idx:
                del parts[2*idx-1:2*idx+1]
            else:
                del parts[:2]
            if not self._verbatim_input:
                import re
                for n in range(0, len(parts), 2):
                    parts[n] = re.sub(r"(?m)^# <<< GEOMETRY_JOB_\d+:",
                                      f"# <<< GEOMETRY_JOB_{n//2+1}:", parts[n])
            original = "".join(parts)
        self._jobs.pop(self._active_job_idx)
        self._active_job_idx = max(0, min(self._active_job_idx, len(self._jobs) - 1))
        self._jobs[0]["inherit_geometry"] = False
        if original and not self._verbatim_input and idx == 0:
            original = original.replace("# (Inherits final geometry, charge, and multiplicity from previous job)", "", 1)
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[self._active_job_idx])
        if original:
            self._write_preview(original)
            self._parsed_controls = None
            self._refresh_version_marks()
            self._echo_baseline = self.collect_settings()
        else:
            self._force_refresh()

    def _on_chain_preset_changed(self, _idx: int) -> None:
        preset_jobs = self.chain_preset_combo.currentData()
        if not preset_jobs:
            return
        base = self._sync_active_job()
        new_jobs: list[dict] = []
        for i, spec in enumerate(preset_jobs):
            cfg = copy.deepcopy(base)
            cfg["task"] = spec.get("task", "sp")
            cfg["task_keyword"] = TASK_KEYWORDS.get(cfg["task"], "")
            cfg["method"] = spec.get("method", cfg.get("method", "B3LYP"))
            cfg["basis"] = "" if method_is_composite(cfg["method"]) else (spec.get("basis") or DEFAULT_BASIS)
            cfg["dispersion"] = spec.get("dispersion", "")
            cfg["title"] = spec.get("title", f"Step {i + 1}")
            cfg["nroots"] = int(spec.get("nroots", cfg.get("nroots", 10)))
            cfg["recalc_hess"] = int(spec.get("recalc_hess", 0))
            cfg["inherit_geometry"] = bool(spec.get("inherit_geometry", i > 0)) if i > 0 else False
            if i > 0:
                cfg["constraints"] = []
                cfg["scan"] = None
            new_jobs.append(cfg)
        self._jobs = new_jobs
        self._active_job_idx = 0
        self.chain_preset_combo.blockSignals(True)
        self.chain_preset_combo.setCurrentIndex(0)
        self.chain_preset_combo.blockSignals(False)
        self._rebuild_job_selector()
        self._load_job_into_controls(self._jobs[0])
        self._force_refresh()
