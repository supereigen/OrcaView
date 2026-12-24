"""Validate settings and assemble input parameters."""
from __future__ import annotations

from core.i18n import tr
from modules.job_submit.form_rules import TASK_KEYWORDS, _BAD_COMBO_QSS, _BAD_SPIN_QSS, _FREQ_TASKS, _NEB_TASKS, _OPT_TASKS, _TD_TASKS, _TS_TASKS


class InputGenerationMixin:
    def _validate_charge_mult(self) -> bool:
        from .builder import possible_spin

        ne, ok = possible_spin(
            self.structure.get("xyz_labels") or self.structure["symbols"],
            self.charge_spin.value(),
            self.mult_spin.value(),
            str(self.basis_combo.currentData() or ""),
            self._custom_basis,
        )
        if ok:
            self.charge_spin.setStyleSheet("")
            self.mult_spin.setStyleSheet("")
            self.err_label.setText("")
        else:
            self.charge_spin.setStyleSheet(_BAD_SPIN_QSS)
            self.mult_spin.setStyleSheet(_BAD_SPIN_QSS)
            self.err_label.setText(
                tr("电子数不能为负，请检查净电荷。") if ne < 0 else
                tr("{n} 个电子的多重度不能超过 {m}。", n=ne, m=ne + 1)
                if self.mult_spin.value() > ne + 1 else
                tr("{n} 个电子需使用奇数多重度。", n=ne)
                if ne % 2 == 0 else tr("{n} 个电子需使用偶数多重度。", n=ne)
            )
        self._set_submit_enabled(ok)
        return ok

    def _validate_basis_covers(self) -> bool:
        ok = self.basis_advice.refresh()
        if self._custom_basis:
            from .mixed_basis import summary,summary_error
            self.custom_label.setText(summary(self._custom_basis,self.structure["symbols"]))
            cfg=dict(custom_basis=self._custom_basis,basis=self.basis_combo.currentData(),
                     inherit_geometry=bool(getattr(self,"inherit_geom_check",None) and self.inherit_geom_check.isChecked()))
            message=summary_error(cfg,self.structure,getattr(self,"_active_job_idx",0),self.current_orca_version())
            if message:
                self.basis_advice.warning.setText(message)
                self.basis_advice.warning.show()
                ok=False
        self.basis_combo.setStyleSheet("" if ok else _BAD_COMBO_QSS)
        self._update_aux_label()
        return self._validate_charge_mult() and ok

    def _update_aux_label(self):
        from .basis_advice import auxiliary
        from core.i18n import tr
        adv = self.chk_adv_method.isChecked()
        cfg = dict(basis=self.basis_combo.currentData(), method=self.method_combo.currentData(),
                   def2j=self.def2j_check.isChecked(), ri_approx=self.ri_combo.currentData() if adv else "",
                   autoaux=adv and self.autoaux_check.isChecked(), relativistic=self.rel_combo.currentData() if adv else "")
        auto = auxiliary(cfg) if getattr(self, "_aux_auto", True) else ""
        self.aux_label.setText(self._aux_basis or (tr("自动 · {name}", name=auto)
                                                  if auto else tr("未指定")))

    # ------------------------------------------------------------ 收集设置

    def collect_settings(self) -> dict:
        task_key = self.task_combo.currentData()
        adv_task = self.chk_adv_task.isChecked()
        adv_method = self.chk_adv_method.isChecked()
        adv_solv = self.chk_adv_solv.isChecked()
        is_opt = task_key in _OPT_TASKS
        is_freq = task_key in _FREQ_TASKS
        is_ts = task_key in _TS_TASKS
        is_td = task_key in _TD_TASKS
        is_neb = task_key in _NEB_TASKS
        opt_adv = is_opt and adv_task
        freq_adv = is_freq and adv_task
        td_adv = is_td and adv_task
        irc_adv = (task_key == "irc") and adv_task
        neb_adv = is_neb and adv_task
        has_solv = bool(self.solvent_model_combo.currentData())
        active = self._jobs[self._active_job_idx] if 0 <= self._active_job_idx < len(self._jobs) else {}
        imported = {k:active[k] for k in ("tddft_block","tddft_extra") if active.get(k)}
        return {
            **imported,
            "task": task_key,
            "task_keyword": TASK_KEYWORDS.get(task_key, ""),
            "nroots": self.nroots_spin.value(),
            "tda": self.tda_check.isChecked(),
            "tddft_iroot": self.tddft_iroot_spin.value() if td_adv else 0,
            "tddft_maxdim": self.tddft_maxdim_spin.value() if td_adv else 0,
            "tddft_triplets": self.tddft_triplets_check.isChecked() if td_adv else False,
            "tddft_donto": self.tddft_donto_check.isChecked() if td_adv else False,
            "scan": self._scan if task_key in ("scan", "scants") else None,
            "nprocs": int(self.nprocs_spin.value()),
            "maxcore": self.maxcore_spin.value(),
            "charge": self.charge_spin.value(),
            "mult": self.mult_spin.value(),
            **self.method_options.params(),
            "method": str(self.method_combo.currentData() or self.method_combo.currentText()),
            "dispersion": self.dispersion_combo.currentData(),
            "ref_type": self.ref_type_combo.currentData() if adv_method else "",
            "relativistic": self.rel_combo.currentData() if adv_method else "",
            "finite_nucleus": self.finite_nuc_check.isChecked() if adv_method else False,
            "pno_level": self.pno_combo.currentData() if adv_method else "",
            "basis": "" if self._basis_hidden else self.basis_combo.currentData(),
            "ri_approx": self.ri_combo.currentData() if adv_method else "",
            "autoaux": self.autoaux_check.isChecked() if adv_method else False,
            "aux_basis": self._aux_basis,
            "aux_auto": getattr(self, "_aux_auto", True),
            "custom_basis": self._custom_basis,
            "title": self.title_edit.text(),
            "coord_mode": "int" if self.rb_int.isChecked() else "xyz",
            "symmetry": self.symmetry_combo.currentData(),
            "scf": self.scf_combo.currentData(),
            "scf_maxiter": self.scf_maxiter_spin.value() if adv_method else 0,
            "scf_strategy": self.scf_strategy_combo.currentData() if adv_method else "",
            "scf_guess": self.scf_guess_combo.currentData() if adv_method else "",
            "moinp_file": self.moinp_edit.text().strip() if adv_method else "",
            "broken_sym": self.broken_sym_edit.text().strip() if adv_method else "",
            "stability_check": self.stability_check.isChecked() if adv_method else False,
            "scf_custom": {
                "etol": self.scf_etol.value(),
                "rtol": self.scf_rtol.value(),
                "diis": self.scf_diis.value(),
                "maxiter": self.scf_maxdisk.value(),
                "extra": self.scf_extra.value(),
            },
            "opt": (self.opt_combo.currentData() or "none") if opt_adv else "none",
            "opt_custom": {
                "energy": self.opt_energy.value(),
                "maxgrad": self.opt_maxgrad.value(),
                "rmsgrad": self.opt_rmsgrad.value(),
                "maxstep": self.opt_maxstep.value(),
                "rmsstep": self.opt_rmsstep.value(),
            },
            "opt_custom_overrides": self._current_opt_overrides() if opt_adv else [],
            "geom_maxiter": (
                0 if int(self.geom_maxiter_spin.value()) == self._default_geom_maxiter
                else int(self.geom_maxiter_spin.value())
            ) if is_opt else 0,
            "_n_atoms": self.n_atoms,
            "geom_maxstep": self.geom_maxstep_spin.value() if opt_adv else 0.0,
            "geom_trust": self.geom_trust_spin.value() if opt_adv else 0.0,
            "geom_step": self.geom_step_combo.currentData() if opt_adv else "",
            "geom_update": self.geom_update_combo.currentData() if opt_adv else "",
            "geom_coordsys": self.geom_coordsys_combo.currentData() if opt_adv else "",
            "geom_inhess": self.geom_inhess_combo.currentData() if opt_adv else "",
            "geom_inhess_name": self.geom_inhess_name_edit.text().strip() if opt_adv else "",
            "geom_numhess": self.geom_numhess_check.isChecked() if opt_adv else False,
            "optimize_hydrogens": self.opt_h_check.isChecked() if opt_adv else False,
            "freeze_hydrogens": self.freeze_h_check.isChecked() if opt_adv else False,
            "hybrid_hess_atoms": self.hybrid_hess_edit.text().strip() if (opt_adv and is_ts) else "",
            "ts_mode": self.ts_mode_edit.text().strip() if (opt_adv and is_ts) else "",
            "recalc_hess": self.recalc_hess_spin.value() if opt_adv else 0,
            "freq_temp": self.freq_temp_spin.value() if is_freq else 298.15,
            "freq_pressure": self.freq_press_spin.value() if is_freq else 1.0,
            "freq_scale": self.freq_scale_spin.value() if is_freq else 1.0,
            "freq_cutoff": self.freq_cutoff_spin.value() if freq_adv else 0.0,
            "freq_qrrho": self.freq_qrrho_combo.currentData() if freq_adv else "",
            "mass2016": self.mass2016_check.isChecked() if freq_adv else False,
            "irc_maxiter": self.irc_maxiter_spin.value() if irc_adv else 0,
            "irc_direction": self.irc_dir_combo.currentData() if irc_adv else "",
            "irc_inithess": self.irc_hess_combo.currentData() if irc_adv else "",
            "neb_end_xyz": self.neb_end_edit.text().strip() if is_neb else "",
            "neb_nimages": self.neb_nimages_spin.value() if neb_adv else 0,
            "neb_preopt_ends": self.neb_preopt_check.isChecked() if neb_adv else False,
            "def2j": self.def2j_check.isChecked(),
            "grid": self.grid_combo.currentData() if adv_method else "",
            "solvent_model": self.solvent_model_combo.currentData(),
            "solvent": (
                self.solvent_combo.currentText().strip()
                if has_solv
                else ""
            ),
            "cpcm_epsilon": self.cpcm_eps_spin.value() if (has_solv and adv_solv) else 0.0,
            "cpcm_refrac": self.cpcm_refrac_spin.value() if (has_solv and adv_solv) else 0.0,
            "cpcm_draco": self.cpcm_draco_check.isChecked() if (has_solv and adv_solv) else False,
            "constraints": list(self._constraints) if is_opt else [],
            "print_level": str(self.print_level_combo.currentData() or ""),
            "extra_parameters": self._keyword_parameters(),
            "extra_keywords": self.extra_kw_edit.text(),
            "extra_blocks": self.extra_blocks_edit.toPlainText(),
            "inherit_geometry": (
                bool(self.inherit_geom_check.isChecked())
                if self._active_job_idx > 0
                else False
            ),
        }
