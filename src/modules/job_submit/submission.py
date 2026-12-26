"""Materialize and persist validated job chains."""

from __future__ import annotations

import copy
import re
from core.i18n import tr
from .builder import build_geometry, build_multi_job_input, possible_spin, split_post_geometry_blocks
from .data import method_is_composite
from .memory import save_job_memories
from .templates import render_raw_template, strip_geometry_from_inp
from modules.job_submit.form_rules import _GEOM_PLACEHOLDER_RE


class SubmissionMixin:
    def _suggested_input(self):
        from core.save_locations import suggest

        return str(
            suggest(
                self.structure.get("suggested_input") or "job.inp",
                None if self.structure.get("transient_source") else self.structure.get("source_path"),
            )
        )

    def _input_written(self, path):
        from core.save_locations import remember

        remember(path)
        self.inputSaved.emit(str(path))

    def _final_text(self) -> str:
        self._sync_active_job()
        if self._verbatim_input and self._summary_user_edited:
            return self.summary_edit.toPlainText().rstrip("\n") + "\n"
        if self._active_raw_template is not None and self._summary_user_edited:
            return render_raw_template(self.summary_edit.toPlainText(), self._jobs[0], self.structure)
        if len(self._jobs) <= 1:
            summary = self.summary_edit.toPlainText().rstrip("\n")
            if re.search(r"(?im)^[ \t]*(?:\*[ \t]*(?:xyzfile|xyz|int|gzmt)\b|%coords\b)", summary):
                return summary + "\n"
            if "# <<< TEMPLATE_GEOMETRY >>>" in summary:
                return render_raw_template(summary, self._jobs[0], self.structure)
            geom = build_geometry(self._jobs[0], self.structure)
            if re.search(r"(?im)^\s*%compound\b", summary):
                return "\n".join(geom) + "\n\n" + summary.rstrip() + "\n"
            summary = _GEOM_PLACEHOLDER_RE.sub("", summary).rstrip()
            pre_s, post_s = split_post_geometry_blocks(summary)
            assembled = pre_s + "\n\n" + "\n".join(geom)
            if post_s:
                assembled += "\n\n" + post_s
            return assembled + "\n"
        if not self._summary_user_edited:
            return build_multi_job_input(
                self._jobs, self.structure, compact=self.chk_compact.isChecked()
            )
        text = self.summary_edit.toPlainText()
        from .builder import _JOB_BOUNDARY
        parts = _JOB_BOUNDARY.split(text)
        # A later explicit step never supplies geometry to the first step.
        for step, job in enumerate(self._jobs):
            section = parts[2*step]
            marker = _GEOM_PLACEHOLDER_RE.search(section)
            if marker and int(marker.group(1)) != step+1:
                raise ValueError(tr("请在原文中调整任务和继承的坐标。"))
            if not marker and step > 0 and job.get("inherit_geometry"):
                continue
            if re.search(r"(?im)^[ \t]*(?:\*[ \t]*(?:xyzfile|xyz|int|gzmt)\b|%coords\b)", section):
                continue
            geometry = "\n".join(build_geometry(job, self.structure))
            body, post = split_post_geometry_blocks(section)
            if marker:
                body = _GEOM_PLACEHOLDER_RE.sub(lambda _: geometry, body, count=1)
            else:
                body = body.rstrip() + "\n\n" + geometry
            if post:
                body = body.rstrip() + "\n\n" + post
            parts[2*step] = body.rstrip() + "\n\n"
        return "".join(parts).rstrip() + "\n"

    def _validate_all_jobs(self, *, check_basis=True) -> bool:
        from PySide6.QtWidgets import QMessageBox

        if self.nmr_options.problem and self.task_combo.currentData() == "nmr":
            self._tabs.set_current("task", emit=True)
            self.nmr_options.pairs.setFocus()
            return False
        if getattr(self, "_echo_conflict", False):
            QMessageBox.warning(
                self, tr("请核对原文"), tr("无法保留全部原文，请在预览中编辑此项。")
            )
            return False
        self._sync_active_job()
        version = self.current_orca_version()
        if self._summary_user_edited and getattr(self, "_preview_checked", False):
            error = next((d for d in self.summary_edit.issues if not d.warning), None)
            if error:
                self.summary_edit.focus_issue(error)
                return False
            # Only relax the version floor the user has explicitly imported.
            # Chemistry, required blocks and element coverage are still checked.
            from .data import orca_version_tuple

            version = max(
                [version] + [d.required for d in self.summary_edit.issues if d.required],
                key=orca_version_tuple,
            )
        from .method_catalog import issue

        if check_basis:
            for idx, cfg in enumerate(self._jobs):
                method = cfg.get("method", "")
                from .builder import active_electrons

                electrons = active_electrons(
                    self.structure.get("xyz_labels") or self.structure["symbols"],
                    cfg.get("charge", 0),
                    cfg.get("basis") or "",
                    cfg.get("custom_basis"),
                )
                reason = issue(method, version, dict(cfg, total_electrons=electrons))
                if method == "WB97M(2)" and len(self._jobs) > 1:
                    reason = tr("请单独提交 ωB97M(2) 两步单点模板。")
                if reason:
                    QMessageBox.warning(self, tr("计算方法"), reason)
                    self._tabs.set_current("method", emit=True)
                    return False
        from .mixed_basis import summary_error

        for idx, cfg in enumerate(self._jobs):
            error = summary_error(cfg, self.structure, idx, version)
            if error:
                if idx != self._active_job_idx:
                    self._active_job_idx = idx
                    self._rebuild_job_selector()
                    self._load_job_into_controls(cfg)
                self._tabs.set_current("method", emit=True)
                QMessageBox.warning(self, tr("第 {n} 步 · 基组", n=idx + 1), error)
                self.custom_button.setFocus()
                return False
        if check_basis and self._summary_user_edited:
            from .basis_advice import input_issues

            if problem := input_issues(self._final_text(), version):
                step, detail = problem
                self._tabs.set_current("method", emit=True)
                QMessageBox.warning(self, tr("第 {n} 步 · 方法与基组", n=step), detail)
                self.summary_edit.setFocus()
                return False
            check_basis = False
        for idx, cfg in enumerate(self._jobs):
            from .keyword_parameters import inline_parameters

            if not inline_parameters(cfg.get("extra_keywords") or "")[2]:
                self._tabs.set_current("resources", emit=True)
                QMessageBox.warning(
                    self, tr("附加关键词"), tr("第 {n} 步的关键词参数无效，请检查各分量。", n=idx + 1)
                )
                return False
            q = int(cfg.get("charge") or 0)
            m = int(cfg.get("mult") or 1)
            _, possible = possible_spin(
                self.structure.get("xyz_labels") or self.structure["symbols"],
                q,
                m,
                cfg.get("basis") or "",
                cfg.get("custom_basis"),
            )
            if not possible:
                if idx != self._active_job_idx:
                    self._active_job_idx = idx
                    self._rebuild_job_selector()
                    self._load_job_into_controls(cfg)
                self._validate_charge_mult()
                return False
            basis = cfg.get("basis") or ""
            if check_basis and basis and not method_is_composite(str(cfg.get("method") or "")):
                from .basis_advice import effective, explanation, issues

                groups = effective(self.structure["symbols"], cfg.get("custom_basis"))
                errors, _ = issues(basis, groups, version)
                if errors:
                    if idx != self._active_job_idx:
                        self._active_job_idx = idx
                        self._rebuild_job_selector()
                        self._load_job_into_controls(cfg)
                    self._tabs.set_current("method", emit=True)
                    self._validate_basis_covers()
                    QMessageBox.warning(self, tr("第 {n} 步 · 基组", n=idx + 1), explanation(errors))
                    self.basis_combo.setFocus()
                    return False
        return True

    def export_memory_state(self) -> dict:
        """导出当前输入构建器完整配置快照，供同一文件下次打开时原样恢复。"""
        self._sync_active_job()
        return {
            "session_input": self.summary_edit.toPlainText() if self._verbatim_input else None,
            "n_atoms": self.n_atoms,
            "orca_version": self.current_orca_version(),
            "jobs": copy.deepcopy(self._jobs),
            "active_job_idx": self._active_job_idx,
            "compact": self.chk_compact.isChecked(),
            "summary_user_edited": bool(self._summary_user_edited),
            "raw_summary": (
                strip_geometry_from_inp(self.summary_edit.toPlainText())
                if self._summary_user_edited
                else ""
            ),
        }

    def _persist_job_memory(self, *, extra_paths: list[str] | None = None) -> dict:
        state = self.export_memory_state()
        if state.pop("session_input", None):
            # Never restore another structure's literal coordinates from disk.
            state["raw_summary"] = ""
            state["summary_user_edited"] = False
        targets: list[str] = []
        if self._memory_source_path:
            targets.append(self._memory_source_path)
        for p in extra_paths or ():
            if p:
                targets.append(p)
        store = self._memory_store_path

        identity=(tuple(targets),state)
        if getattr(self,"_persisted_memory",None)==identity:
            return state
        def persist():
            save_job_memories(targets,state,store_path=store)
        progress=getattr(self,"_launch_progress",None)
        if progress:
            progress.run(persist,phase="settings",cancellable=False)
        else:
            persist()
        self._persisted_memory=identity
        return state
